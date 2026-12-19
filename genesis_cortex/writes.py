"""Prepare and approve Cortex Markdown edits without opening or writing files."""

from dataclasses import dataclass
from hashlib import sha256
from hmac import compare_digest
import json
import re

from . import decisions, notes, retrieval


_LINES = re.compile(r"([^\r\n]*)(\r\n|\n|\r|$)")
# JSON already escapes ASCII controls. These also split a physical line in str.splitlines().
_LINE_ESCAPES = str.maketrans({"\x85": "\\u0085", "\u2028": "\\u2028", "\u2029": "\\u2029"})
_APPROVAL = re.compile(r"[0-9a-f]{64}")
_RELATIONS = ("links", "conflicts", "revisit")
_CANDIDATE_FIELDS = {"proposal", "scope", "date"}
_MAX_CANDIDATES = 20
_EVENTS = {
    "measurement": ("observation", "observations"),
    "verification": ("fact", "facts"),
    "commitment": ("promise", "promises"),
    "declaration": ("decision", "decisions"),
}


@dataclass(frozen=True)
class _Addition:
    line: str
    origin: str
    approval: str

    def draft(self):
        record = json.loads(self.line)
        kind = record["kind"]
        if self.origin == "agent":
            record["kind"] = "hypothesis"
        return {"record": record, "target_kind": kind}


def _digest(text):
    return sha256(text.encode("utf-8")).hexdigest()


def _insertion(text):
    other_fence = ""
    opening_eol = None
    position = None
    for match in _LINES.finditer(text):
        line, eol = match.groups()
        if opening_eol is not None:
            if line.rstrip(" \t") == "```":
                position = (match.start(), opening_eol)
                opening_eol = None
        elif fence := notes.FENCE.match(line):
            marker, info = fence.groups()
            if other_fence:
                if marker.startswith(other_fence) and not info.strip(" \t"):
                    other_fence = ""
            elif line == "```cortex" and position is None:
                opening_eol = eol
            elif info.strip(" \t") == "cortex":
                raise ValueError("Exactly one canonical Cortex block is required")
            elif marker[0] == "~" or "`" not in info:
                other_fence = marker
    if position is None or opening_eol is not None:
        raise ValueError("Exactly one complete Cortex block is required")
    return position


def _verify_relations(row, before, after):
    predecessor = row.get("supersedes")
    if predecessor is not None and row["kind"] != "hypothesis" and after.parent.get(row["id"]) != predecessor:
        raise ValueError("Supersession is invalid at the specified date")
    if row["scope"] != "owner":
        hidden = {key for key, record in before.records.items()
                  if record["scope"] not in ("shared", row["scope"])}
        targets = {key for field in _RELATIONS for key in row.get(field, ())}
        if predecessor is not None and after.records[predecessor]["scope"] != row["scope"]:
            raise ValueError("A predecessor must belong to the same scope")
        if targets & hidden or any(before.alerts.get(key) != after.alerts.get(key) for key in hidden):
            raise ValueError("Proposal affects records outside its scope")


def _normalize(text):
    return " ".join(decisions.fold(text).split())


def _record_key(record):
    return record["scope"], record["kind"], decisions.fold(record.get("topic", "")), _normalize(record["text"])


def _check_duplicate(row, before):
    key = _record_key(row)
    duplicates = {old["id"] for old in before.records.values() if _record_key(old) == key}
    # Closing a promise can preserve its wording, but cannot absorb unrelated copies.
    predecessor = before.records.get(row.get("supersedes"))
    if (row["kind"] == "promise" and row.get("done") and predecessor is not None
            and not predecessor.get("done")):
        ancestor = predecessor["id"]
        while ancestor is not None:
            duplicates.discard(ancestor)
            ancestor = before.parent.get(ancestor)
    if row["id"] in before.records or duplicates:
        raise ValueError("Duplicate Cortex record")


def _prepare_add(markdown, proposal, scope, date, origin):
    if type(markdown) is not str or len(markdown) > notes.MAX_TEXT_CHARS:
        raise ValueError("Valid UTF-8 Markdown is required")
    revision = _digest(markdown)
    decisions.scope(scope)
    if origin not in ("user", "agent"):
        raise ValueError("Invalid scope or origin")
    decisions.day(date)
    if (type(proposal) is not dict or not proposal.keys() <= notes.REQUIRED | notes.OPTIONAL
            or proposal.get("scope", scope) != scope or proposal.get("date", date) != date):
        raise ValueError("Proposal fields, scope or date do not match")

    source = "cortex:add"
    rows = notes.parse(markdown, source, allow_projects=True)
    before = decisions.snapshot(notes.request(rows, date, allow_projects=True))
    position, eol = _insertion(markdown)
    row = dict(proposal, scope=scope, date=date)
    decisions.validate(dict(row, source=source), scoped=True)
    _check_duplicate(row, before)

    line = json.dumps(row, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))
    line = line.translate(_LINE_ESCAPES)
    result = markdown[:position] + line + eol + markdown[position:]
    _, _, visible = retrieval._scan(result)
    records = notes.parse_numbered(result, source, allow_projects=True)
    if records != notes.parse_numbered(visible, source, allow_projects=True):
        raise ValueError("Cortex records must be in a visible block")
    after = decisions.snapshot(notes.request([record for _, record in records], date, allow_projects=True))
    _verify_relations(row, before, after)
    binding = ["cortex-add-v1", revision, scope, date, origin, _digest(result)]
    return _Addition(line, origin, _digest(json.dumps(binding))), result


def _candidate_proposal(candidate, kind):
    required = {"id", "text"}
    allowed = required | {"kind", "scope", "reason", "due", "links"}
    if type(candidate) is not dict or not required <= candidate.keys() <= allowed:
        raise ValueError("Invalid candidate fields")
    text, reason, links = candidate["text"], candidate.get("reason", ""), candidate.get("links", [])
    if (type(text) is not str or not text.strip() or "\0" in text
            or type(reason) is not str or "\0" in reason
            or type(links) is not list or len(links) > 1
            or ("due" in candidate and kind != "promise")):
        raise ValueError("Candidate does not match the event")
    if kind == "decision" and not reason.strip():
        raise ValueError("A decision candidate requires a reason")
    proposal = {key: value for key, value in candidate.items() if key not in ("kind", "scope")}
    if "links" in proposal:
        proposal["links"] = links.copy()
    return dict(proposal, kind=kind)


def _validate_route(markdown, date, scope, proposal):
    decisions.identifier(proposal["id"])
    rows = notes.parse(markdown, "cortex:route", allow_projects=True)
    request = notes.request(rows, date, allow_projects=True)
    view = decisions.snapshot(dict(request, scope=scope))
    normalized = _normalize(proposal["text"])
    if any(record["id"] == proposal["id"] or
           (record["scope"] == scope and _normalize(record["text"]) == normalized)
           for record in view.records.values()):
        raise ValueError("Duplicate Cortex candidate")

    if proposal.get("links"):
        target, = proposal["links"]
        decisions.identifier(target)
        flags = view.alerts.get(target)
        if (flags is None or any(flag.startswith("conflict:") for flag in flags)
                or (proposal["kind"] == "decision" and view.records[target]["kind"] != "decision")):
            raise ValueError("Link target must be visible, active and free of conflicts")


def _route(data):
    if data.keys() != {"markdown", "date", "event", "scope", "candidate"}:
        raise ValueError("Invalid route input")
    markdown, date, event, scope = (data[key] for key in ("markdown", "date", "event", "scope"))
    if type(markdown) is not str or type(event) is not str or event not in _EVENTS:
        raise ValueError("Invalid Markdown, event or scope")
    decisions.scope(scope)
    kind, area = _EVENTS[event]
    proposal = _candidate_proposal(data["candidate"], kind)
    _validate_route(markdown, date, scope, proposal)
    request = {"markdown": markdown, "proposal": proposal, "scope": scope, "date": date, "origin": "agent"}
    addition, _ = _prepare_add(**request)
    return {"draft": {"record": addition.draft()["record"]},
            "target": {"scope": scope, "kind": kind, "area": area}, "approval": addition.approval,
            "add": request}


def _accept(expected, supplied):
    if not compare_digest(expected, supplied):
        raise ValueError("Document, selection or approval changed")


def _add(data, confirm):
    if data.keys() != _CANDIDATE_FIELDS | {"markdown", "origin"}:
        raise ValueError("Invalid add input")
    addition, result = _prepare_add(**data)
    if confirm is None:
        return {"draft": addition.draft(), "approval": addition.approval}
    _accept(addition.approval, confirm)
    return {"markdown": result}


def _batch_drafts(markdown, candidates):
    drafts = []
    for candidate in candidates:
        addition = None
        if type(candidate) is dict and candidate.keys() == _CANDIDATE_FIELDS:
            try:
                addition, _ = _prepare_add(markdown, **candidate, origin="agent")
            except (ValueError, TypeError, KeyError, RecursionError):
                pass
        drafts.append(addition)
    return drafts


def _batch(data, confirm):
    if data.keys() != {"markdown", "candidates", "selected"}:
        raise ValueError("Invalid batch input")
    markdown, candidates, selected = (data[key] for key in ("markdown", "candidates", "selected"))
    if (type(markdown) is not str or type(candidates) is not list or not 1 <= len(candidates) <= _MAX_CANDIDATES
            or type(selected) is not list or len(selected) > len(candidates)
            or any(type(index) is not int or not 1 <= index <= len(candidates) for index in selected)
            or len(set(selected)) != len(selected)):
        raise ValueError("Batch requires 1–20 candidates and distinct, one-based selection indexes")
    drafts = _batch_drafts(markdown, candidates)
    approval = None
    result = markdown
    selected_drafts = [drafts[index - 1] for index in selected]
    if selected_drafts:
        for addition in selected_drafts:
            if addition is None:
                raise ValueError("Selected candidate has no valid draft")
            proposal = json.loads(addition.line)
            _, result = _prepare_add(result, proposal, proposal["scope"], proposal["date"], origin="agent")
        binding = ["cortex-batch-v1", _digest(markdown), [addition.approval for addition in selected_drafts], _digest(result)]
        approval = _digest(json.dumps(binding, separators=(",", ":")))
    if confirm is None:
        return {"drafts": [item.draft() if item is not None else None for item in drafts],
                "selected": selected.copy(), "approval": approval}
    if approval is None:
        raise ValueError("A batch approval requires a selection")
    _accept(approval, confirm)
    return {"markdown": result}


def run(command, data, confirm=None) -> dict:
    """Preview or approve route, add or batch operations on supplied Markdown.

    Confirmation is a separate lowercase SHA-256 receipt from a preview.
    It verifies the supplied content, not the identity of the caller.
    """
    if type(data) is not dict:
        raise ValueError("Write input must be a JSON object")
    if confirm is not None and (type(confirm) is not str or not _APPROVAL.fullmatch(confirm)):
        raise ValueError("Invalid approval digest")
    if command == "route" and confirm is None:
        return _route(data)
    if command == "add":
        return _add(data, confirm)
    if command == "batch":
        return _batch(data, confirm)
    raise ValueError("Invalid command or confirmation")
