"""Read-only context, observation and evidence from caller-supplied documents.

The caller authorizes the prose documents and supplies the date. Scope and grants
limit structured records. No command opens a document, stores state or schedules
work. Quote verification trusts the caller to supply locations and text from the
same search view and establishes a literal match only.
"""

from hashlib import sha256
import json
import re
from unicodedata import normalize

from . import decisions, notes, retrieval


HEX_DIGEST = re.compile(r"[0-9a-f]{64}")
MAX_LOCATIONS = 43
LABELS = {
    "due": "Promise due",
    "revisit": "Revisit decision",
    "conflict": "Conflict",
    "stale": "Expired",
    "hypothesis": "Hypothesis requires confirmation",
    "superseded": "Superseded",
}
EXCERPT_FIELDS = ("id", "date", "source", "text", "reason", "alternatives", "outcome", "kind", "scope",
                  "topic", "due", "until")


def _check_fields(data, required, optional=()):
    required = set(required)
    if not isinstance(data, dict) or not required <= data.keys() <= required.union(optional):
        raise ValueError("Invalid context input fields")


def _documents(documents):
    if not isinstance(documents, dict):
        raise ValueError("Expected explicit documents")
    snapshot = dict(documents)
    for source, body in snapshot.items():
        if (not retrieval.valid_source_name(source) or not isinstance(body, str) or "\0" in body
                or len(body) > notes.MAX_TEXT_CHARS):
            raise ValueError("Invalid document")
        decisions.string(body)
    return snapshot


def _scope(data):
    audience = data.get("audience", "owner")
    grants = data.get("grants", [])
    if not isinstance(grants, list):
        raise ValueError("Invalid audience or grants")
    grants = list(grants)
    retrieval.validate_scope(audience, grants)
    return {"audience": audience, "grants": grants}


def _digest(text):
    return sha256(text.encode("utf-8")).hexdigest()


def _matches(query, row):
    haystack = " ".join(row.get(key, "") for key in ("text", "reason", "topic"))
    return (normalize("NFC", query).casefold() in normalize("NFC", haystack).casefold()
            or decisions.fold(query) in decisions.fold(haystack))


def _cards(snapshot, positions, query):
    def excerpt(identifier):
        row = snapshot.records[identifier]
        return {key: row[key] for key in EXCERPT_FIELDS if key in row} | {"line": positions[identifier][1]}

    cards = []
    for identifier in sorted(snapshot.alerts):
        row = snapshot.records[identifier]
        if not _matches(query, row):
            continue
        history = []
        prior = snapshot.parent.get(identifier)
        while prior is not None:
            history.append(excerpt(prior))
            prior = snapshot.parent.get(prior)
        alerts = sorted(snapshot.alerts[identifier])
        cards.append(excerpt(identifier) | {
            "alerts": alerts,
            "history": history,
            "related": [excerpt(key) for key in sorted(snapshot.alerts.keys() & set(row.get("links", ())))],
            "evidence": [excerpt(alert.split(":", 1)[1]) for alert in alerts if ":" in alert],
        })
    return cards


def _plain_documents(documents):
    """Recover prose candidates without using documents with questionable records."""
    plain = {}
    for source, body in documents.items():
        try:
            if not notes.parse_numbered(body, source, allow_projects=True):
                plain[source] = body
        except notes.InvalidRecords:
            continue
    return plain


def _context(data):
    _check_fields(data, ("documents", "query", "today"), ("as_of", "audience", "grants"))
    documents = _documents(data["documents"])
    scope = _scope(data)
    today = data["today"]
    day = data.get("as_of", today)
    decisions.day(today)
    decisions.day(day)
    query = decisions.string(data["query"]).strip()
    if day > today or not query or "\0" in query or len(data["query"]) > 512:
        raise ValueError("Invalid query or date")
    historical = "as_of" in data
    warnings = []
    cards = []
    try:
        snapshot, positions = retrieval.record_snapshot(documents, day, **scope)
    except ValueError as exc:
        warnings.append("invalid-records")
        if isinstance(exc, decisions.MultipleSuccessors):
            warnings.append("multiple-successors")
        if not historical:
            documents = _plain_documents(documents)
    else:
        cards = _cards(snapshot, positions, query)
    candidates = []
    if not historical and documents:
        try:
            result = retrieval.run({"documents": documents, "query": query, "as_of": today, **scope})
            if "first_oversized_source" in result:
                warnings.append("source-line-too-long")
            candidates = [item for item in result["locations"] if item["source_rank"] is not None]
        except ValueError:
            warnings.append("source-unavailable")
    if warnings or any(card["alerts"] for card in cards):
        status = "review"
    elif cards:
        status = "recorded"
    else:
        status = "candidate" if candidates else "unknown"
    return {"version": 1, "route": "history" if historical else "record" if cards else "local",
            "as_of": day, "mode": "history" if historical else "current", "cards": cards,
            "candidates": candidates, "warnings": warnings, "status": status}


def _signals(snapshot):
    signals = {(item["type"], item["id"]) for item in snapshot.signals}
    for identifier, alerts in snapshot.alerts.items():
        signals.update(("revisit", identifier + ":" + alert) for alert in alerts if alert.startswith("revisit:"))
    return signals


def _signal_pairs(signals, *, night=False):
    if not isinstance(signals, list):
        raise ValueError("Expected a list of signals")
    expected = {"type", "id", "action"} if night else {"type", "id"}
    pairs = set()
    for item in signals:
        if (not isinstance(item, dict) or item.keys() != expected
                or not isinstance(item["type"], str) or item["type"] not in LABELS
                or not isinstance(item["id"], str) or not HEX_DIGEST.fullmatch(item["id"])
                or (night and item["action"] != "review")):
            raise ValueError("Invalid observation signal")
        pairs.add((item["type"], item["id"]))
    if len(pairs) != len(signals):
        raise ValueError("Duplicate observation signal")
    return pairs


def _signal_rows(pairs):
    return [{"type": kind, "id": identifier} for kind, identifier in sorted(pairs)]


def _document_digests(documents, snapshot, day, audience):
    if audience == "owner":
        return {source: _digest(body) for source, body in sorted(documents.items())}
    visible = {source: [] for source in documents}
    for row in snapshot.records.values():
        if row["date"] <= day:
            visible[row["source"]].append(row)
    result = {}
    for source, body in sorted(documents.items()):
        prose = [text for _, text in retrieval.visible_prose(body)]
        if prose or visible[source]:
            result[source] = _digest(json.dumps([prose, visible[source]], sort_keys=True, ensure_ascii=False))
    return result


def _observe(data):
    _check_fields(data, ("documents", "today"), ("previous", "audience", "grants"))
    documents = _documents(data["documents"])
    today = data["today"]
    decisions.day(today)
    scope = _scope(data)
    snapshot, _ = retrieval.record_snapshot(documents, today, **scope)
    hashes = _document_digests(documents, snapshot, today, scope["audience"])
    signals = {(kind, _digest(identifier)) for kind, identifier in _signals(snapshot)}
    rows = _signal_rows(signals)
    events = set()
    previous = data.get("previous")
    if previous is not None:
        _check_fields(previous, ("docs", "signals"))
        old = previous["docs"]
        if not isinstance(old, dict) or any(
            not retrieval.valid_source_name(key) or not isinstance(value, str) or not HEX_DIGEST.fullmatch(value)
            for key, value in old.items()
        ):
            raise ValueError("Invalid observation state")
        events = signals - _signal_pairs(previous["signals"])
        events.update(("added", source) for source in hashes.keys() - old.keys())
        events.update(("changed", source) for source in hashes.keys() & old.keys() if hashes[source] != old[source])
        events.update(("missing", source) for source in old.keys() - hashes.keys())
    return {"state": {"docs": hashes, "signals": rows}, "events": _signal_rows(events),
            "night": {"date": today, "signals": [row | {"action": "review"} for row in rows]}}


def _short(value):
    clean = "".join(char if char.isprintable() else " " for char in value)
    text = re.sub(r"[0-9a-fA-F]{64}", "[digest]", " ".join(clean.split()))
    return text if len(text) <= 90 else text[:89] + "…"


def _morning(data):
    _check_fields(data, ("documents", "today", "night"), ("audience", "grants"))
    documents = _documents(data["documents"])
    scope = _scope(data)
    night = data["night"]
    _check_fields(night, ("date", "signals"))
    day, today = night["date"], data["today"]
    decisions.day(day)
    decisions.day(today)
    if day > today:
        raise ValueError("Night date is in the future")
    events = _signal_pairs(night["signals"], night=True)
    if day < today:
        return {"date": day, "status": "historical", "shown": 0, "unmatched": 0,
                "text": f"Historical night report for {day}: {len(events)} signals. Check today for current status."}
    title = f"Morning summary for {day}"
    if not events:
        return {"date": day, "status": "current", "shown": 0, "unmatched": 0,
                "text": title + "\nNo signals in the night report."}
    snapshot, _ = retrieval.record_snapshot(documents, day, **scope)
    rows = snapshot.records
    priority = {kind: index for index, kind in enumerate(LABELS)}
    ordered = sorted(_signals(snapshot), key=lambda item: (
        priority[item[0]], rows[item[1].partition(":revisit:")[0]].get("due", ""), item[1]))
    lines = []
    seen_conflicts = set()
    for kind, identifier in ordered:
        match = kind, _digest(identifier)
        if match not in events:
            continue
        events.remove(match)
        key, _, condition = identifier.partition(":revisit:")
        row = rows[key]
        text = _short(row["text"])
        if kind == "due":
            text = f"{row['due']} · {text}"
        elif kind == "revisit":
            text += " → " + _short(rows[condition]["text"])
        elif kind == "conflict":
            others = []
            for alert in sorted(snapshot.alerts[key]):
                if not alert.startswith("conflict:"):
                    continue
                other = alert.split(":", 1)[1]
                pair = frozenset((key, other))
                if pair not in seen_conflicts:
                    others.append(_short(rows[other]["text"]))
                    seen_conflicts.add(pair)
            if not others:
                continue
            text += " ↔ " + ", ".join(others[:2]) + (" …" if len(others) > 2 else "")
        lines.append(f"- {LABELS[kind]} · {text} ({_short(row['source'])}, {row['date']})")
    result = [title, "Night signals checked against the current records.", *lines[:8]]
    if len(lines) > 8:
        result.append(f"{len(lines) - 8} more items in the decision records.")
    if events:
        result.append(f"{len(events)} signals no longer match the current records.")
    return {"date": day, "status": "current", "shown": min(len(lines), 8), "unmatched": len(events),
            "text": "\n".join(result)}


def _position(row):
    if isinstance(row, dict) and retrieval.valid_source_name(row.get("source")):
        line = row.get("line")
        if type(line) is int and line > 0:
            return row["source"], line
    return None


def _verify(data):
    _check_fields(data, ("documents", "locations", "claims"), ("snapshot_sha256",))
    review = {"status": "review", "locations": []}
    try:
        documents = _documents(data["documents"])
    except ValueError:
        return review
    if "snapshot_sha256" in data and data["snapshot_sha256"] != retrieval.snapshot_sha256(documents):
        return review
    locations, claims = data["locations"], data["claims"]
    if not isinstance(locations, list) or len(locations) > MAX_LOCATIONS or not isinstance(claims, list):
        return review
    if not locations:
        return review if claims else {"status": "no_evidence", "locations": []}
    sources = {}
    offered = {}
    for item in locations:
        position = _position(item)
        if position is None or position in offered:
            return review
        source, line = position
        if source not in sources:
            if source not in documents:
                return review
            sources[source] = documents[source].replace("\r\n", "\n").replace("\r", "\n").split("\n")
        body = sources[source]
        if line > len(body) or (line == len(body) and not body[-1]):
            return review
        offered[position] = body[line - 1]
    bad = not claims
    verified = set()
    for claim in claims:
        position = _position(claim)
        if position not in offered or claim.keys() != {"source", "line", "quote"}:
            bad = True
            continue
        quote = claim["quote"]
        if not isinstance(quote, str) or not quote.strip() or quote not in offered[position]:
            bad = True
        else:
            verified.add(position)
    return {"status": "review" if bad else "quote_verified",
            "locations": [list(position) for position in offered if position in verified]}


def run(command: str, data: dict, **settings) -> dict:
    """Evaluate a context, observe, morning or verify JSON request."""
    handlers = {"context": _context, "observe": _observe, "morning": _morning, "verify": _verify}
    if not isinstance(command, str) or command not in handlers:
        raise ValueError("Unknown context command")
    if command == "context" and isinstance(data, dict) and "ranking" in data:
        from . import ranking
        return ranking.run(data, context=True, **settings)
    if command == "verify" and isinstance(data, dict) and "request" in data:
        from . import ranking
        return ranking.verify(data)
    return handlers[command](data)
