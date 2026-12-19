"""Parse scoped records from fenced Cortex notes."""

import json
import re

from . import decisions


MAX_TEXT_CHARS = 1_048_576
MAX_RECORD_CHARS = 16_384
REQUIRED = {"id", "kind", "text", "date", "scope"}
OPTIONAL = {"reason", "topic", "links", "until", "due", "conflicts", "supersedes", "done", "revisit", "alternatives", "outcome"}
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")


class InvalidRecords(ValueError):
    """Incomplete history must not be interpreted as a valid decision set."""


def _validate_scope(value, allow_projects):
    if value in ("owner", "shared"):
        return
    if allow_projects:
        try:
            decisions.scope(value)
            return
        except ValueError:
            pass
    raise InvalidRecords("Invalid Cortex scope")


def request(rows, day, *, allow_projects=False):
    decisions.day(day)
    if type(allow_projects) is not bool:
        raise InvalidRecords("Invalid project scope option")
    for row in rows:
        _validate_scope(row.get("scope") if isinstance(row, dict) else None, allow_projects)
    return dict(version=1, as_of=day, query="", records=rows, scope="owner")


def decision_view(rows, day):
    data = request(rows, day)
    try:
        return decisions.evaluate(data)
    except ValueError:
        raise InvalidRecords("Invalid Cortex history") from None


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise InvalidRecords("Duplicate JSON key")
        result[key] = value
    return result


def _invalid_constant(_):
    raise InvalidRecords("Invalid JSON constant")


def parse(text: str, source: str, *, allow_projects: bool = False) -> list[dict]:
    """Read exact Cortex fences, with one JSON object per interior line."""
    return [record for _, record in parse_numbered(text, source, allow_projects=allow_projects)]


def parse_numbered(text: str, source: str, *, allow_projects: bool = False) -> list[tuple[int, dict]]:
    """Return one-based source lines, with project scopes available by explicit opt-in."""
    if type(allow_projects) is not bool:
        raise InvalidRecords("Invalid project scope option")
    if len(text) > MAX_TEXT_CHARS:
        raise InvalidRecords("Note exceeds size limit")

    records = []
    other_fence = ""
    cortex = False
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    for number, line in enumerate(lines, 1):
        if cortex:
            if len(line) > MAX_RECORD_CHARS:
                raise InvalidRecords(f"Cortex record exceeds size limit at line {number}")
            if line.rstrip(" \t") == "```":
                cortex = False
                continue
            if not line.strip(" \t"):
                continue
            try:
                record = json.loads(line, object_pairs_hook=_object, parse_constant=_invalid_constant)
            except (ValueError, RecursionError):
                raise InvalidRecords(f"Invalid Cortex JSON at line {number}") from None
            if not isinstance(record, dict) or not REQUIRED <= record.keys() <= REQUIRED | OPTIONAL:
                raise InvalidRecords(f"Invalid Cortex fields at line {number}")
            try:
                _validate_scope(record["scope"], allow_projects)
            except InvalidRecords:
                raise InvalidRecords(f"Invalid Cortex scope at line {number}") from None
            records.append((number, dict(record, source=source)))
        elif match := FENCE.match(line):
            marker, info = match.groups()
            if other_fence:
                if marker.startswith(other_fence) and not info.strip(" \t"):
                    other_fence = ""
            elif line == "```cortex":
                cortex = True
            elif marker[0] == "~" or "`" not in info:
                other_fence = marker

    if cortex:
        raise InvalidRecords("Unclosed Cortex block")
    return records
