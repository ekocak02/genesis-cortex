"""Owner-only, application-mediated transfers into a private generation store."""

from collections import Counter
from copy import deepcopy
from pathlib import Path

from . import decisions, forget, notes, store, writes
from .store import _require


def transfer_inventory(data):
    """Reconcile legacy preview membership, never infer approval from Markdown."""
    _require(type(data) is dict and data.keys() == {"markdown", "date", "previews", "skipped"})
    previews, skipped = data["previews"], data["skipped"]
    _require(type(previews) is list and type(skipped) is list
             and all(type(group) is list and 1 <= len(group) <= 20 for group in previews)
             and all(type(name) is str and name.strip() for name in skipped))
    counts = Counter()
    for group in previews:
        for key in group:
            decisions.identifier(key)
            counts[key] += 1
    rows = notes.parse(forget._markdown(data["markdown"]), "markdown", allow_projects=True)
    decisions.snapshot(notes.request(rows, data["date"], allow_projects=True))
    records = {row["id"]: dict(source=None, author=None, extractor=None, approver=None,
                               target_kind=row["kind"], effective_from=row["date"],
                               recorded_at=None, date_basis="legacy", status="draft") for row in rows}
    return dict(counts=dict(records=len(records), previews=len(previews), skipped_groups=len(skipped)),
                missing=sorted(records.keys() - counts.keys()), extra=sorted(counts.keys() - records.keys()),
                duplicates=sorted(key for key, n in counts.items() if n > 1), records=records)


_EMPTY = "```cortex\n```\n"
_FIELDS = {"proposal", "source", "first", "last", "author", "extractor", "heading_date", "text_date"}


def _core(state):
    return {k: state[k] for k in forget.STATE_FIELDS}


def _empty(date):
    return dict(markdown=_EMPTY, date=date, digest=None, index={}, votes={}, night={}, vectors={}, origins={})


class _Ledger(store._GenerationStore):
    _files = dict(store._FILES, mapping="mapping.json", removed="removed.json", schema="schema.json")

    def __init__(self, path, date, *, blocked=None):
        root = Path(path).absolute()
        _require(store.fcntl and root.resolve() == root)
        if blocked is not None or not root.exists():
            root.mkdir(mode=0o700)
            super().__init__(root, dict(_empty(date), mapping={}, removed=dict.fromkeys(blocked or ()), schema=1))
        else:
            self._paths(root)
            _require(root.is_dir() and not root.stat().st_mode & 0o077
                     and self._generations.resolve() == self._generations)
            with self._lock(store.fcntl.LOCK_SH):
                self._active()

    @staticmethod
    def _validate(state):
        mapping = state["mapping"]
        _require(state["schema"] == 1 and type(mapping) is dict and type(state["removed"]) is dict)
        if mapping:
            forget.validate_state(_core(state))
        else:
            _require(_core(state) == _empty(state["date"]))
        _require(mapping.keys() == state["origins"].keys())
        for key, entry in mapping.items():
            _require(entry["row"] == state["origins"][key]["row"]
                     and entry["seal"] == forget._digest({k: v for k, v in entry.items() if k != "seal"})
                     and forget._digest(key) not in state["removed"])


def _evidence(documents, row):
    source, first, last = row["source"], row["first"], row["last"]
    _require(type(source) is str and source.strip() and type(documents.get(source)) is str)
    text = documents[source]
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    _require(type(first) is int and type(last) is int and 1 <= first <= last <= len(lines))
    quote = "\n".join(lines[first-1:last])
    _require(quote.strip())
    return dict(source=source, first=first, last=last, revision=writes._digest(text),
                quote_digest=writes._digest(quote)), quote


def _fresh(state, documents):
    for entry in state["mapping"].values():
        evidence, _ = _evidence(documents, entry)
        _require(evidence.items() <= entry.items())


def _draft(version, state, documents, row, date):
    _require(type(row) is dict and _FIELDS <= row.keys() <= _FIELDS | {"review_today"})
    evidence, quote = _evidence(documents, row)
    for key in ("author", "extractor"):
        _require(type(row[key]) is str and row[key].strip())
    proposal = row["proposal"]
    _require(type(proposal) is dict and notes.REQUIRED - {"date"} <= proposal.keys()
             <= (notes.REQUIRED | notes.OPTIONAL) - {"date"})
    key = proposal["id"]
    decisions.identifier(key)
    _require(type(row.get("review_today", False)) is bool)
    dates = {row[field] for field in ("text_date", "heading_date") if row[field] is not None}
    for day in dates:
        decisions.day(day)
    draft = dict(candidate=row, quote=quote, evidence=evidence)
    if forget._digest(key) in state["removed"]:
        return dict(status="forgotten"), None
    existing = state["mapping"].get(key)
    if existing:
        _require(existing["input"] == forget._digest(row))
        return dict(status="unchanged"), None
    if proposal["kind"] == "question":
        _require("due" not in proposal)
        return dict(draft, status="question"), None
    if len(dates) > 1:
        return dict(draft, status="date_conflict"), None
    if not dates and not row.get("review_today"):
        return dict(draft, status="undated"), None
    _require(not dates or not row.get("review_today"))
    effective = next(iter(dates), date)
    basis = "text" if row["text_date"] else "heading" if dates else "review_today"
    record = dict(proposal, date=effective)
    decisions.validate(dict(record, source="markdown"), scoped=True)
    if not forget._links(record) <= state["mapping"].keys():
        return dict(draft, status="blocked"), None
    _, markdown = writes._prepare_add(state["markdown"], proposal, proposal["scope"], effective, "agent")
    entry = dict(evidence, author=row["author"], extractor=row["extractor"], target_kind=proposal["kind"],
                 effective_from=effective, recorded_at=date, date_basis=basis, parser=1, input=forget._digest(row))
    draft.update(status="draft", operation="add", target=version, record=record, provenance=entry)
    return dict(draft, binding=forget._digest(draft)), markdown


class TransferStore:
    """Trusted host capability. Neither callback may be supplied by the drafting agent."""

    def __init__(self, path, *, date, sources, authorize):
        decisions.day(date)
        _require(callable(sources) and callable(authorize))
        self._sources, self._authorize, self._date = sources, authorize, date
        self._ledger = _Ledger(path, date)

    def _documents(self):
        documents = self._sources()
        _require(type(documents) is dict)
        return documents.copy()

    def _read(self, *, check=True):
        with self._ledger._lock(store.fcntl.LOCK_SH):
            version, state, _ = self._ledger._active()
        _require(self._date >= state["date"])
        if self._date != state["date"]:
            if state["mapping"]:
                document = forget._document(state["markdown"], self._date)
                state.update(forget._state(state["markdown"], self._date, document, state["votes"], state["vectors"]))
            else:
                state.update(_empty(self._date))
        documents = self._documents()
        if check:
            _fresh(state, documents)
        return version, state, documents

    def snapshot(self):
        """Owner-only detached copy. No archive or removal handles are exported."""
        _, state, _ = self._read()
        return dict(_core(state), mapping=state["mapping"], schema=state["schema"])

    def preview(self, candidates):
        _require(type(candidates) is list and 1 <= len(candidates) <= writes._MAX_CANDIDATES)
        version, state, docs = self._read()
        staged = dict(state, mapping=state["mapping"].copy())
        drafts, seen = [], set()
        for row in deepcopy(candidates):
            draft, markdown = _draft(version, state, docs, row, self._date)
            key = row["proposal"]["id"]
            _require(key not in seen)
            seen.add(key)
            if draft["status"] == "blocked":
                draft, markdown = _draft(version, staged, docs, row, self._date)
                if markdown is not None:
                    draft["status"] = "pending"
                    del draft["binding"]
            elif markdown is not None and staged["markdown"] != state["markdown"]:
                # Validate the combined result without issuing a group receipt.
                _, markdown = _draft(version, staged, docs, row, self._date)
            if markdown is not None:
                staged["markdown"] = markdown
                staged["mapping"][key] = draft["provenance"]
            drafts.append(draft)
        return drafts

    def _approval(self, preview):
        answer = self._authorize(deepcopy(preview))
        _require(type(answer) is dict and answer.keys() == {"binding", "approver"}
                 and forget._matches_digest(answer["binding"], preview["binding"])
                 and type(answer["approver"]) is str and answer["approver"].strip())
        return answer["approver"]

    def _commit(self, version, state, *, check=None):
        with self._ledger._lock(store.fcntl.LOCK_EX):
            _require(self._ledger._active()[0] == version)
            _fresh(state if check is None else {"mapping": check}, self._documents())
            self._ledger._publish(state)

    def apply(self, candidate, binding):
        version, state, docs = self._read()
        draft, markdown = _draft(version, state, docs, deepcopy(candidate), self._date)
        if draft["status"] == "unchanged":
            return {"added": 0}
        _require(markdown is not None and forget._matches_digest(binding, draft["binding"]))
        key = draft["record"]["id"]
        core = (forget.append_to_state(_core(state), markdown) if state["mapping"]
                else forget.build_state(markdown, self._date))
        approver = self._approval(draft)
        entry = dict(draft["provenance"], approver=approver, binding=binding, row=core["origins"][key]["row"])
        state["mapping"][key] = dict(entry, seal=forget._digest(entry))
        self._commit(version, state | core)
        return {"added": 1}

    def compare(self, candidates):
        """Owner counts against a complete extraction. None means a confirmed deletion."""
        _require(type(candidates) is list)
        docs = self._documents()
        state = self._ledger.state()
        report = dict(added=0, moved=0, changed=0, deleted=0, revoked=0, conflict=0,
                      unchanged=0, forgotten=0, revised=0)
        rows = {}
        for row in candidates:
            _require(type(row) is dict and _FIELDS <= row.keys() and type(row["proposal"]) is dict
                     and "id" in row["proposal"])
            key = row["proposal"]["id"]
            decisions.identifier(key)
            rows[key] = row if key not in rows else None
        for key in rows.keys() | state["mapping"].keys():
            old = state["mapping"].get(key)
            row = rows.get(key)
            if forget._digest(key) in state["removed"]:
                status = "forgotten"
            elif key in rows and row is None:
                status = "conflict"
            elif old and old["source"] not in docs:
                status = "revoked"
            elif old and docs[old["source"]] is None:
                status = "deleted"
            elif not row:
                status = "deleted" if writes._digest(docs[old["source"]]) != old["revision"] else "conflict"
            else:
                evidence, _ = _evidence(docs, row)
                if not old:
                    status = "added"
                elif old["source"] != row["source"]:
                    status = "conflict"
                elif old["quote_digest"] != evidence["quote_digest"]:
                    status = "changed"
                elif old["input"] != forget._digest(dict(row, first=old["first"], last=old["last"])):
                    status = "conflict"
                elif (old["first"], old["last"]) != (row["first"], row["last"]):
                    status = "moved"
                elif old["revision"] != evidence["revision"]:
                    status = "revised"
                else:
                    status = "unchanged"
            report[status] += 1
        return report

    def _review(self, candidate):
        version, state, docs = self._read(check=False)
        row = deepcopy(candidate)
        _require(type(row) is dict and _FIELDS <= row.keys() <= _FIELDS | {"review_today"}
                 and type(row["proposal"]) is dict)
        key = row["proposal"].get("id")
        decisions.identifier(key)
        evidence, quote = _evidence(docs, row)
        old = state["mapping"].get(key)
        _require(old and old["input"] == forget._digest(dict(row, first=old["first"], last=old["last"])))
        _require(not evidence.items() <= old.items())
        record = forget._validate(_core(state)).records[key]
        preview = dict(operation="rebind", target=version, record=record, quote=quote, evidence=evidence,
                       previous=old, reviewed_at=self._date, candidate=row)
        return state, dict(preview, binding=forget._digest(preview))

    def review(self, candidate):
        """Review a new citation for the identical approved record."""
        return self._review(candidate)[1]

    def rebind(self, candidate, binding):
        state, preview = self._review(candidate)
        _require(forget._matches_digest(binding, preview["binding"]))
        approver = self._approval(preview)
        key = preview["record"]["id"]
        previous = preview["previous"]
        initial = previous.get("initial_evidence") or {k: previous[k] for k in preview["evidence"]}
        entry = dict(previous, **preview["evidence"], input=forget._digest(preview["candidate"]),
                     initial_evidence=initial, review_binding=binding, reviewer=approver, reviewed_at=self._date)
        del entry["seal"]
        entry["seal"] = forget._digest(entry)
        state["mapping"][key] = entry
        self._commit(preview["target"], state, check={key: entry})

    def start_clean(self, path):
        """Open a separate empty ledger carrying only forgotten-ID exclusions."""
        target = Path(path).absolute()
        _require(not target.exists() and target.resolve() == target and self._ledger._root not in target.parents)
        version, state, _ = self._read(check=False)
        preview = dict(operation="start_clean", target=str(target), previous=version, date=self._date)
        self._approval(dict(preview, binding=forget._digest(preview)))
        with self._ledger._lock(store.fcntl.LOCK_SH):
            _require(self._ledger._active()[0] == version)
            _Ledger(target, self._date, blocked=state["removed"])
        return TransferStore(target, date=self._date, sources=self._sources, authorize=self._authorize)

    def attach(self, *, votes=None, vectors=None):
        version, state, _ = self._read()
        core = forget.attach_derivatives(_core(state), votes=votes, vectors=vectors)
        self._commit(version, state | core)

    def forget(self, key):
        version, state, _ = self._read(check=False)
        decisions.identifier(key)
        _require(key in state["mapping"])
        core = (forget._candidate(_core(state), key)[0] if len(state["mapping"]) > 1
                else _empty(state["date"]))
        state["mapping"].pop(key)
        state["removed"][forget._digest(key)] = version
        preview = dict(operation="forget", target=version, id=key, result=core["digest"])
        self._approval(dict(preview, binding=forget._digest(preview)))
        self._commit(version, state | core, check={})

    def restore(self, key=None):
        version, state, docs = self._read()
        if key is None:
            local = [k for k, source in state["removed"].items() if source is not None]
            _require(len(local) == 1)
            token, = local
        else:
            decisions.identifier(key)
            token = forget._digest(key)
        _require(state["removed"].get(token) is not None)
        archived, _ = self._ledger._generation(state["removed"].pop(token))
        key, = [k for k in archived["mapping"] if forget._digest(k) == token]
        entry = archived["mapping"][key]
        evidence, quote = _evidence(docs, entry)
        _require(evidence.items() <= entry.items())
        record = forget._validate(_core(archived)).records[key].copy()
        record.pop("source")
        _, markdown = writes._prepare_add(state["markdown"], record, record["scope"], record["date"], "agent")
        core = (forget.append_to_state(_core(state), markdown) if state["mapping"]
                else forget.build_state(markdown, state["date"]))
        origins = archived["origins"][key]
        votes = {key: archived["votes"][origins["vote"]]} if origins["vote"] in archived["votes"] else {}
        vectors = {key: archived["vectors"][origins["vector"]]} if origins["vector"] in archived["vectors"] else {}
        core = forget.attach_derivatives(core, votes=votes, vectors=vectors)
        state["mapping"][key] = entry
        if (state["date"] == archived["date"] and state["mapping"] == archived["mapping"]
                and core["votes"] == archived["votes"]
                and core["vectors"] == archived["vectors"]):
            core = _core(archived)
        preview = dict(operation="restore", target=version, record=record, provenance=entry,
                       quote=quote, result=core["digest"])
        self._approval(dict(preview, binding=forget._digest(preview)))
        self._commit(version, state | core)
