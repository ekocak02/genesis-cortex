"""Standalone Cortex record, retrieval, and evidence APIs."""

import json


__version__ = "0.3.0"
__all__ = ["__version__", "run"]

_WRITES = ("route", "add", "batch")
_LIFECYCLE = ("forget", "restore")
_READS = ("context", "morning", "observe", "verify")
_CONFIRMABLE = ("add", "batch", *_LIFECYCLE)
_COMMANDS = (*_WRITES, *_LIFECYCLE, *_READS, "search", "transfer-inventory", "demo")


def run(command: str, data: dict, *, confirm: str | None = None, encoder=None,
        threshold: float | None = None, provider_config: dict | None = None, trust_provider_code: bool = False,
        allow_provider_network: bool = False, trust_local_model_code: bool = False) -> dict:
    """Run a Cortex command on caller-supplied data without accessing a profile."""
    if command not in _COMMANDS or not isinstance(data, dict):
        raise ValueError("Invalid command or data")
    if confirm is not None and command not in _CONFIRMABLE:
        raise ValueError("This command does not accept confirmation")
    permissions = (trust_provider_code, allow_provider_network, trust_local_model_code)
    if not all(type(flag) is bool for flag in permissions):
        raise ValueError("Encoder permissions must be booleans")
    ranked_context = command == "context" and "ranking" in data
    if command != "search" and not ranked_context and (
            encoder is not None or threshold is not None or provider_config is not None or any(permissions)):
        raise ValueError("Encoder settings require search or ranked context")

    if command in _WRITES:
        from . import writes
        return writes.run(command, data, confirm=confirm)
    if command in _LIFECYCLE:
        from . import forget
        return forget.run(command, data, confirm=confirm)
    if command in _READS:
        from . import context
        if ranked_context:
            return context.run(command, data, encoder=encoder, threshold=threshold, provider_config=provider_config,
                               trust_provider_code=trust_provider_code, allow_provider_network=allow_provider_network,
                               trust_local_model_code=trust_local_model_code)
        return context.run(command, data)
    if command == "search":
        from . import retrieval
        return retrieval.run(data, encoder=encoder, threshold=threshold, provider_config=provider_config,
                             trust_provider_code=trust_provider_code, allow_provider_network=allow_provider_network,
                             trust_local_model_code=trust_local_model_code)
    if command == "transfer-inventory":
        from .transfer import transfer_inventory
        return transfer_inventory(data)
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
