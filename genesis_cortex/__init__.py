"""Standalone Cortex record, retrieval, and evidence APIs."""

import json


__version__ = "0.1.0"
__all__ = ["__version__", "run"]

_WRITES = ("route", "add", "batch")
_LIFECYCLE = ("forget", "restore")
_READS = ("context", "morning", "observe", "verify")
_CONFIRMABLE = ("add", "batch", *_LIFECYCLE)
_COMMANDS = (*_WRITES, *_LIFECYCLE, *_READS, "search", "demo")


def run(command: str, data: dict, *, confirm: str | None = None, encoder=None) -> dict:
    """Run a Cortex command on caller-supplied data without accessing a profile."""
    if command not in _COMMANDS or not isinstance(data, dict):
        raise ValueError("Invalid command or data")
    if confirm is not None and command not in _CONFIRMABLE:
        raise ValueError("This command does not accept confirmation")
    if encoder is not None and command != "search":
        raise ValueError("Only search accepts an encoder")

    if command in _WRITES:
        from . import writes
        return writes.run(command, data, confirm=confirm)
    if command in _LIFECYCLE:
        from . import forget
        return forget.run(command, data, confirm=confirm)
    if command in _READS:
        from . import context
        return context.run(command, data)
    if command == "search":
        from . import retrieval
        return retrieval.run(data) if encoder is None else retrieval.run(data, encoder=encoder)
    if data:
        raise ValueError("The demo takes no input")
    return _demo()


def _demo() -> dict:
    day = "2026-01-02"
    source = "greenhouse"
    quote = "The greenhouse filter uses a mesh screen."
    row = dict(id="filter", kind="decision", text=quote, date="2026-01-01", scope="shared")
    markdown = f"# Greenhouse\n\n{quote}\n\n```cortex\n{json.dumps(row)}\n```\n"
    routed = run("route", dict(markdown=markdown, date=day, event="verification", scope="shared",
                               candidate={"id": "water-check", "text": "The water level was verified."}))
    draft = run("add", routed["add"])
    added = run("add", routed["add"], confirm=draft["approval"])["markdown"]
    forget_request = dict(markdown=added, date=day, id="water-check")
    plan = run("forget", forget_request)
    forgotten = run("forget", forget_request, confirm=plan["approval"])
    undo_request = dict(state=forgotten["state"], archive=forgotten["archive"])
    undo = run("restore", undo_request)
    restored = run("restore", undo_request, confirm=undo["approval"])

    documents = {source: restored["markdown"]}
    found = run("search", dict(documents=documents, query="greenhouse filter mesh screen", as_of=day))
    evidence = run("verify", dict(documents=documents, locations=found["locations"],
                                 claims=[dict(source=source, line=3, quote=quote)]))
    checks = dict(route=routed["approval"] == draft["approval"], add=added != markdown,
                  forget=forgotten["state"]["markdown"] == markdown,
                  restore=restored["markdown"] == added,
                  search=found["action"] == "inspect_sources",
                  verify=evidence["status"] == "quote_verified")
    if not all(checks.values()):
        raise RuntimeError("The synthetic demo did not pass")
    return {"status": "ok", "checks": checks}
