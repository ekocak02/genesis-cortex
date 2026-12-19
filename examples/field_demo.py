"""Run a disposable synthetic transfer and query it from a fresh Python process."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from genesis_cortex import run
from genesis_cortex.transfer import TransferStore


TODAY = "2026-04-19"
QUERY = "mesh filter"
DOCUMENT = "greenhouse-decisions"
ORIGINAL = "greenhouse-log"
OLD_DATE = "2026-04-01"
NEW_DATE = "2026-04-12"
OLD_TEXT = "The greenhouse uses a mesh filter."
NEW_TEXT = "The greenhouse now uses a membrane cartridge."
OLD_REASON = "The initial installation was inexpensive."
NEW_REASON = "The flow test measured 3 liters per minute more capacity."


def scenario():
    sources = {ORIGINAL: f"{OLD_DATE} | {OLD_TEXT} {OLD_REASON}\n{NEW_DATE} | {NEW_TEXT} {NEW_REASON}\n"}
    records = [
        dict(id="filter-mesh", kind="decision", text=OLD_TEXT, reason=OLD_REASON, scope="owner"),
        dict(id="filter-membrane", kind="decision", text=NEW_TEXT, reason=NEW_REASON, scope="owner",
             supersedes="filter-mesh"),
    ]
    candidates = [dict(proposal=record, source=ORIGINAL, first=line, last=line,
                       author="synthetic-operator", extractor="synthetic-reader",
                       heading_date=None, text_date=date)
                  for line, (record, date) in enumerate(zip(records, (OLD_DATE, NEW_DATE)), 1)]
    return sources, candidates


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def rejects(operation):
    try:
        operation()
    except ValueError:
        return True
    return False


def initial_session(path, simulate):
    sources, candidates = scenario()
    staged_receipts = []
    approved = []

    def authority(_preview):
        # Synthetic human decisions are supplied one at a time by this host.
        # The drafting code never has access to this callback or its receipts.
        return staged_receipts.pop() if staged_receipts else None

    store = TransferStore(path, date=TODAY, sources=lambda: sources, authorize=authority)
    first, second = store.preview(candidates)
    require(first["status"] == "draft" and second["status"] == "pending" and "binding" not in second,
            "Expected draft and pending successor without an approval binding")
    before = store.snapshot()
    require(not before["mapping"], "Preview unexpectedly wrote a record")
    report = dict(pid=os.getpid(), records_before_approval=len(before["mapping"]),
                  draft_statuses=[first["status"], second["status"]],
                  preview=[dict(status=draft["status"], record=draft["record"], quote=draft["quote"])
                           for draft in (first, second)])
    if not simulate:
        return report, []

    denied = rejects(lambda: store.apply(candidates[0], first["binding"]))
    require(denied and store.snapshot() == before, "An unapproved transfer changed the store")

    # Stand-in for a human explicitly reviewing and accepting this one draft.
    receipt = dict(binding=first["binding"], approver="synthetic-human")
    staged_receipts.append(receipt)
    added = store.apply(candidates[0], first["binding"])["added"]
    require(added == 1 and not staged_receipts, "Initial approval was not used once")
    approved.append(first["record"]["id"])
    prior = store.snapshot()

    second, = store.preview([candidates[1]])
    require(second["status"] == "draft", "Expected a reviewable successor after accepting the predecessor")
    staged_receipts.append(receipt)
    reused = rejects(lambda: store.apply(candidates[1], second["binding"]))
    require(reused and not staged_receipts and store.snapshot() == prior, "A reused approval changed the store")

    # A separate stand-in decision accepts the successor and its current target revision.
    staged_receipts.append(dict(binding=second["binding"], approver="synthetic-human"))
    added += store.apply(candidates[1], second["binding"])["added"]
    approved.append(second["record"]["id"])
    snapshot = store.snapshot()
    require(added == 2 and set(snapshot["mapping"]) == set(approved) and not staged_receipts,
            "Expected two records with distinct approvals")
    require(all(entry["approver"] == "synthetic-human" for entry in snapshot["mapping"].values()),
            "Approved records lack their reviewer")
    report.update(denied_without_approval=denied, denied_reused_approval=reused,
                  approved_records=approved, added=added)
    return report, [first["binding"], second["binding"]]


def read_answer(request, snapshot, sources):
    context = run("context", request)
    require(context["status"] == "recorded" and len(context["cards"]) == 1, "Expected one recorded decision")
    card, = context["cards"]
    result = run("search", request)
    claim = dict(source=card["source"], line=card["line"], quote=card["text"])
    verification = dict(request=request, result=result, claims=[claim])
    verified = run("verify", verification)["status"]
    require(verified == "quote_verified", "Cortex did not verify the decision quote")
    entry = snapshot["mapping"][card["id"]]
    original_quote = "\n".join(sources[entry["source"]].splitlines()[entry["first"] - 1:entry["last"]])
    answer = {key: card[key] for key in ("id", "date", "text", "reason", "source", "line")}
    answer.update(as_of=context["as_of"], history=[item["id"] for item in card["history"]],
                  quote=claim["quote"], verified=verified,
                  original_evidence=dict(source=entry["source"], first=entry["first"], last=entry["last"],
                                         quote=original_quote))
    return answer, verification


def fresh_session(path, bindings):
    sources, candidates = scenario()
    approval_requests = []

    def deny(preview):
        approval_requests.append(preview)
        return None

    store = TransferStore(path, date=TODAY, sources=lambda: sources, authorize=deny)
    snapshot = store.snapshot()
    request = dict(documents={DOCUMENT: snapshot["markdown"]}, query=QUERY, today=TODAY,
                   ranking="lexical", audience="owner", access={DOCUMENT: ["owner"]})
    current, verification = read_answer(request, snapshot, sources)
    historical, _ = read_answer(dict(request, as_of="2026-04-05"), snapshot, sources)
    require(current["id"] == "filter-membrane" and current["history"] == ["filter-mesh"],
            "The old search terms did not find the current successor")
    require(historical["id"] == "filter-mesh" and not historical["history"], "Unexpected historical decision")

    # Compare the entire unprivileged API output with a world without the private document.
    denied_request = dict(request, audience="shared")
    absent_request = dict(denied_request, documents={}, access={})
    denied = {command: run(command, denied_request) for command in ("context", "search")}
    absent = {command: run(command, absent_request) for command in ("context", "search")}
    require(denied == absent, "Unauthorized retrieval revealed a private document")
    for command in ("context", "search"):
        history = run(command, dict(denied_request, as_of="2026-04-05"))
        require(history == run(command, dict(absent_request, as_of="2026-04-05")),
                "Unauthorized historical retrieval revealed a private document")
        denied[f"historical_{command}"] = history
    denied["matches_absent_source"] = True

    changed_document = snapshot["markdown"].replace("3 liters", "4 liters", 1)
    require(changed_document != snapshot["markdown"], "The synthetic revision was not changed")
    changed_request = dict(request, documents={DOCUMENT: changed_document})
    changed_evidence = run("verify", dict(verification, request=changed_request))["status"]
    require(changed_evidence == "review", "An old evidence result was accepted against changed text")

    previews = store.preview(candidates)
    require(all(item["status"] == "unchanged" for item in previews), "Replay should have no new draft")
    replayed = sum(store.apply(row, binding)["added"] for row, binding in zip(candidates, bindings))
    identical = store.snapshot() == snapshot
    require(replayed == 0 and identical and not approval_requests, "Replay changed the accepted store")
    replay = dict(added=replayed, records=len(snapshot["mapping"]), identical_snapshot=identical,
                  approval_requests=len(approval_requests))

    sources[ORIGINAL] = sources[ORIGINAL].replace("3 liters", "4 liters", 1)
    comparison = store.compare(candidates)
    rejected_source = rejects(store.snapshot)
    require(comparison["changed"] == 1 and rejected_source, "Changed original source kept its old transfer evidence")

    return dict(pid=os.getpid(), query=QUERY, current=current, historical=historical, unauthorized=denied,
                changed_evidence=changed_evidence, changed_original_source=dict(changed=comparison["changed"],
                                                                               rejected=rejected_source),
                replay=replay)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--simulate-approval", action="store_true", help="Accept each fixed synthetic draft separately.")
    parser.add_argument("--fresh-session", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.fresh_session:
        payload = json.load(sys.stdin)
        path = Path(payload["path"])
        require(path.is_dir() and len(payload["bindings"]) == 2, "Expected an existing synthetic session")
        print(json.dumps(fresh_session(path, payload["bindings"]), indent=2))
        return

    with TemporaryDirectory(prefix="cortex-field-demo-") as temporary:
        path = Path(temporary).resolve() / "transfer"
        first, bindings = initial_session(path, args.simulate_approval)
        report = dict(status="draft", session_one=first)
        if args.simulate_approval:
            # A new interpreter receives only the store location and the original retry bindings.
            # It rebuilds the fixed source documents and queries the reopened store independently.
            process = subprocess.run([sys.executable, "-B", str(Path(__file__).resolve()), "--fresh-session"],
                                     input=json.dumps(dict(path=str(path), bindings=bindings)), text=True,
                                     stdout=subprocess.PIPE, check=True, timeout=20)
            fresh = json.loads(process.stdout)
            require(fresh["pid"] != first["pid"], "Expected a different process for the query session")
            report.update(status="ok", session_two=fresh)
        print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
