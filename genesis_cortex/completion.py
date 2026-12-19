"""Opt-in completion check for hosts holding the original ranked search result."""

from . import ranking


def completion_status(request, result, *, task_id, revision, lookup):
    """Return a fixed status for a host-selected task and revision.

    The host supplies fresh documents, permissions, date and original search
    result. Its trusted lookup(task_id, revision, *, today, audience, grants)
    must independently confirm final completion for this scope and version,
    returning exactly the fields compared below or None for any uncertainty.
    Never source lookup from agent output. Literal verification alone cannot
    establish the meaning or freshness of a record.
    """
    unknown = {"status": "unconfirmed"}
    try:
        if not all(type(value) is str and value.strip() for value in (task_id, revision)):
            return unknown
        if "as_of" in request or type(result["truncated"]) is not bool or result["action"] != "inspect_sources":
            return unknown
        _, view, positions, _, payload = ranking._prepare(request)
        proof = lookup(task_id, revision, today=payload["day"], audience=payload["audience"],
                       grants=tuple(payload["grants"]))
        if type(proof) is not dict or type(proof.get("line")) is not int:
            return unknown
        key = proof["record_id"]
        if view.alerts.get(key) != set():
            return unknown
        row = view.records[key]
        if result["truncated"]:
            # Check both directions in the full authorized graph, before ranking limits.
            edges = ("links", "conflicts", "revisit")
            if row.get("supersedes") or any(row.get(field) for field in edges):
                return unknown
            if any(other.get("supersedes") == key or any(key in other.get(field, ()) for field in edges)
                   for other in view.records.values()):
                return unknown
        source, line = positions[key]
        if row["kind"] not in ("fact", "observation") or row.get("done") is False:
            return unknown
        if proof != dict(task_id=task_id, revision=revision, status="completed", record_id=key,
                         source=source, line=line, text=row["text"], date=row["date"]):
            return unknown
        if not any(loc["card_rank"] and (loc["source"], loc["line"]) == (source, line)
                   for loc in result["locations"]):
            return unknown
        claim = dict(source=source, line=line, quote=row["text"])
        verified = ranking.verify(dict(request=request, result=result, claims=[claim]))
        if verified["status"] == "quote_verified":
            return {"status": "completed"}
    except Exception:
        # A failed host lookup or malformed evidence cannot authorize completion.
        return unknown
    return unknown
