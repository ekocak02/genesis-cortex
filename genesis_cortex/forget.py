"""Plan, apply, and restore a record removal without touching external files."""

from collections import defaultdict
from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
from hmac import compare_digest
import json
import math
import re

from . import decisions, notes


STATE_FIELDS = {"markdown", "date", "index", "votes", "night", "vectors", "origins", "digest"}
_RELATIONS = ("links", "conflicts", "revisit")
_LINE = re.compile(r"([^\r\n]*)(\r\n|\n|\r|$)")
_TERM = re.compile(r"[^\W_]+")
_DIGEST = re.compile(r"[a-f0-9]{64}")


@dataclass(frozen=True)
class _Document:
    records: dict
    locations: dict
    derived: dict


def _encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _digest(value):
    return sha256(_encode(value)).hexdigest()


def _matches_digest(supplied, expected):
    return type(supplied) is str and _DIGEST.fullmatch(supplied) and compare_digest(supplied, expected)


def _markdown(markdown):
    if type(markdown) is bytes:
        if len(markdown) > 4 * notes.MAX_TEXT_CHARS:
            raise ValueError("Markdown exceeds the size limit")
        markdown = markdown.decode("utf-8")
    if type(markdown) is not str or len(markdown) > notes.MAX_TEXT_CHARS:
        raise ValueError("Valid UTF-8 Markdown is required")
    markdown.encode("utf-8")
    return markdown


def _locations(text, numbered):
    identifiers = {number: row["id"] for number, row in numbered}
    locations = {}
    other_fence = ""
    opened = closed = False
    for number, match in enumerate(_LINE.finditer(text), 1):
        line = match[1]
        if number in identifiers:
            locations[identifiers[number]] = match.span()
        if opened:
            if line.rstrip(" \t") == "```":
                opened, closed = False, True
        elif fence := notes.FENCE.match(line):
            marker, info = fence.groups()
            if other_fence:
                if marker.startswith(other_fence) and not info.strip(" \t"):
                    other_fence = ""
            elif line == "```cortex" and not closed:
                opened = True
            elif info.strip(" \t") == "cortex":
                raise ValueError("A single canonical Cortex block is required")
            elif marker[0] == "~" or "`" not in info:
                other_fence = marker
    if opened or not closed:
        raise ValueError("A single complete Cortex block is required")
    return locations


def _night(view, date):
    signals = list(view.signals)
    for key, alerts in view.alerts.items():
        signals.extend({"type": "revisit", "id": key + ":" + alert}
                       for alert in sorted(alerts) if alert.startswith("revisit:"))
    return {"date": date, "signals": [
        {"type": signal["type"], "id": sha256(signal["id"].encode("utf-8")).hexdigest(), "action": "review"}
        for signal in signals
    ]}


def _document(text, date):
    if type(text) is not str or type(date) is not str:
        raise ValueError("Markdown and date must be strings")
    numbered = notes.parse_numbered(text, "markdown", allow_projects=True)
    rows = [row for _, row in numbered]
    view = decisions.snapshot(notes.request(rows, date, allow_projects=True))
    locations = _locations(text, numbered)
    if not rows:
        raise ValueError("A Cortex document must contain at least one record")

    index = defaultdict(list)
    origins = {}
    for row in rows:
        key = row["id"]
        for word in sorted(set(_TERM.findall(decisions.fold(row["text"])))):
            index[word].append(key)
        row_digest = _digest(row)
        origins[key] = {"row": row_digest,
                        "vote": _digest(["genesis-cortex:vote:v1", row_digest]),
                        "vector": _digest(["genesis-cortex:vector:v1", row["text"]])}
    return _Document(view.records, locations, {"index": dict(index), "night": _night(view, date), "origins": origins})


def _origins(document, field):
    return {row[field] for row in document.derived["origins"].values()}


def _vote(value):
    return type(value) is str and value in ("up", "down")


def _vector(value):
    return type(value) is list and bool(value) and all(
        type(item) is int or (type(item) is float and math.isfinite(item)) for item in value
    )


def _state(text, date, document, votes, vectors):
    state = dict(markdown=text, date=date, **document.derived, votes=deepcopy(votes), vectors=deepcopy(vectors))
    state["digest"] = _digest(["genesis-cortex:state:v1", state])
    return state


def _validate(state):
    if type(state) is not dict or state.keys() != STATE_FIELDS:
        raise ValueError("Invalid state fields")
    document = _document(state["markdown"], state["date"])
    if any(state[key] != value for key, value in document.derived.items()):
        raise ValueError("Derived data does not match the Markdown")
    votes, vectors = state["votes"], state["vectors"]
    if (type(votes) is not dict or not votes.keys() <= _origins(document, "vote")
            or not all(map(_vote, votes.values())) or type(vectors) is not dict
            or not vectors.keys() <= _origins(document, "vector") or not all(map(_vector, vectors.values()))):
        raise ValueError("Invalid vote or vector origin")
    content = {key: value for key, value in state.items() if key != "digest"}
    if not _matches_digest(state["digest"], _digest(["genesis-cortex:state:v1", content])):
        raise ValueError("State digest mismatch")
    return document


def build_state(markdown: str | bytes, date: str) -> dict:
    """Derive an initial state from a single Markdown document."""
    text = _markdown(markdown)
    return _state(text, date, _document(text, date), {}, {})


def validate_state(state) -> str:
    """Validate all state fields and return the recorded digest."""
    _validate(state)
    return state["digest"]


def attach_derivatives(state, *, votes=None, vectors=None) -> dict:
    """Bind explicitly supplied votes and vectors to record identifiers."""
    document = _validate(state)
    origins = document.derived["origins"]
    votes = {} if votes is None else votes
    vectors = {} if vectors is None else vectors
    if (type(votes) is not dict or type(vectors) is not dict or not (votes.keys() | vectors.keys()) <= origins.keys()
            or not all(map(_vote, votes.values())) or not all(map(_vector, vectors.values()))):
        raise ValueError("Invalid derivative or record origin")
    next_votes = state["votes"] | {origins[key]["vote"]: value for key, value in votes.items()}
    next_vectors = state["vectors"].copy()
    for key, value in vectors.items():
        origin = origins[key]["vector"]
        if origin in next_vectors and _digest(value) != _digest(next_vectors[origin]):
            raise ValueError("A shared vector cannot have two different values")
        next_vectors[origin] = value
    return _state(state["markdown"], state["date"], document, next_votes, next_vectors)


def append_to_state(state, markdown: str | bytes) -> dict:
    """Accept a single new record while preserving every previous Markdown byte."""
    before = _validate(state)
    text = _markdown(markdown)
    after = _document(text, state["date"])
    extra = after.records.keys() - before.records.keys()
    if len(extra) != 1:
        raise ValueError("An append must add exactly one Cortex record")
    identifier, = extra
    start, stop = after.locations[identifier]
    if text[:start] + text[stop:] != state["markdown"]:
        raise ValueError("The append changed previous Markdown bytes")
    return _state(text, state["date"], after, state["votes"], state["vectors"])


def _links(row):
    targets = {target for field in _RELATIONS for target in row.get(field, ())}
    if "supersedes" in row:
        targets.add(row["supersedes"])
    return targets


def _candidate(state, identifier):
    document = _validate(state)
    if type(identifier) is not str or identifier not in document.records or len(document.records) == 1:
        raise ValueError("Unknown record or attempt to remove the last record")
    if _links(document.records[identifier]) or any(identifier in _links(row) for row in document.records.values()):
        raise ValueError("A record with relationships cannot be forgotten")
    start, stop = document.locations[identifier]
    text = state["markdown"][:start] + state["markdown"][stop:]
    after = _document(text, state["date"])
    vote_origins, vector_origins = _origins(after, "vote"), _origins(after, "vector")
    votes = {key: value for key, value in state["votes"].items() if key in vote_origins}
    vectors = {key: value for key, value in state["vectors"].items() if key in vector_origins}
    reduced = _state(text, state["date"], after, votes, vectors)
    binding = _digest(["genesis-cortex:forget:v1", state["digest"], identifier, reduced["digest"]])
    return reduced, binding, document.records[identifier]


def _archive(state, reduced, identifier, binding):
    return {"id": identifier, "before": deepcopy(state), "after": reduced["digest"], "approval": binding}


def _restore(state, archive):
    if type(archive) is not dict or archive.keys() != {"id", "before", "after", "approval"}:
        raise ValueError("Invalid restore archive")
    revision = validate_state(state)
    reduced, binding, row = _candidate(archive["before"], archive["id"])
    if (not _matches_digest(archive["after"], revision) or not _matches_digest(archive["approval"], binding)
            or state != reduced):
        raise ValueError("The archive does not match the current state")
    return deepcopy(archive["before"]), row


def _preview(before, after, row):
    def index(state):
        return {(word, identifier) for word, identifiers in state["index"].items() for identifier in identifiers}

    def night(state):
        return {_encode(signal) for signal in state["night"]["signals"]}

    counts = {"records": len(before["origins"].keys() ^ after["origins"].keys()),
              "index": len(index(before) ^ index(after)), "night": len(night(before) ^ night(after)),
              "votes": len(before["votes"].keys() ^ after["votes"].keys()),
              "vectors": len(before["vectors"].keys() ^ after["vectors"].keys())}
    return {"id": row["id"], "scope": row["scope"], "kind": row["kind"], "text": row["text"], "affected": counts}


def _approve(command, binding, preview, confirm):
    expected = _digest([f"genesis-cortex:{command}:preview:v1", binding, preview])
    if confirm is None:
        return {"preview": preview, "approval": expected}
    if not _matches_digest(confirm, expected):
        raise ValueError("Approval does not match the current preview")
    return None


def run(command, data, confirm=None) -> dict:
    """Preview a forget or restore operation, or execute it with its own approval."""
    if type(data) is not dict:
        raise ValueError("Expected a JSON object")
    if command == "forget":
        if data.keys() == {"markdown", "date", "id"} and type(data["markdown"]) is str:
            state = build_state(data["markdown"], data["date"])
        elif data.keys() == {"state", "id"}:
            state = data["state"]
        else:
            raise ValueError("Invalid forget request")
        identifier = data["id"]
        reduced, binding, row = _candidate(state, identifier)
        preview = _approve(command, binding, _preview(state, reduced, row), confirm)
        return preview if preview is not None else {"state": reduced, "archive": _archive(state, reduced, identifier, binding)}
    if command == "restore" and data.keys() == {"state", "archive"}:
        restored, row = _restore(data["state"], data["archive"])
        preview = _approve(command, data, _preview(restored, data["state"], row), confirm)
        return preview if preview is not None else restored
    raise ValueError("Invalid forget or restore request")
