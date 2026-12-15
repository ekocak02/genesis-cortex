"""Exercise the checkout with a fixed synthetic document. No files are modified."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
DAY = "2026-04-04"


def call(command, payload, approval=None):
    args = [sys.executable, "-B", "-m", "genesis_cortex", command]
    if approval is not None:
        args.extend(["--confirm", approval])
    result = subprocess.run(args, cwd=HERE.parent, input=json.dumps(payload).encode(),
                            stdout=subprocess.PIPE, check=True, timeout=30)
    return json.loads(result.stdout)


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--simulate-approval", action="store_true",
                        help="Exercise add, forget and restore on synthetic strings in memory.")
    options = parser.parse_args()
    note = (HERE / "garden.md").read_text(encoding="utf-8")
    documents = {"garden": note}
    for day, changed in (("2026-04-02", False), (DAY, True)):
        result = call("context", dict(documents=documents, query="pump", today=DAY, as_of=day))
        card, = [card for card in result["cards"] if card["id"] == "pump"]
        revisit = "revisit:delivery-now" in card["alerts"]
        check(revisit == changed, "Unexpected decision history")
        print(day, "Review the pump decision." if revisit else "No change to the delivery estimate.")

    result = call("search", dict(documents=documents, query="greenhouse filter", as_of=DAY))
    locations = result["locations"]
    quote = "mesh screen"
    claim = next(dict(source=p["source"], line=p["line"], quote=quote) for p in locations
                 if quote in documents[p["source"]].splitlines()[p["line"] - 1])
    verification = call("verify", dict(documents=documents, locations=locations, claims=[claim]))
    check(verification["status"] == "quote_verified", "Quote did not match")
    print("Verified literal quote", repr(quote), "on line", claim["line"])

    night = call("observe", dict(documents=documents, today=DAY))["night"]
    morning = call("morning", dict(documents=documents, today=DAY, night=night))
    check(morning["shown"] > 0, "No signals found")
    print("Morning signals shown", morning["shown"])

    route = call("route", dict(markdown=note, date=DAY, event="measurement", scope="shared",
                               candidate=dict(id="temp", text="The greenhouse was 21 degrees Celsius.")))
    request = route["add"]
    draft = call("add", request)
    check(draft["draft"]["record"]["kind"] == "hypothesis", "Unexpected draft kind")
    print("Draft", draft["draft"]["record"]["text"])
    if not options.simulate_approval:
        return

    # Only this bundled example simulates review. An integration must obtain
    # separate, informed approval from an authorized person for each change.
    added = call("add", request, draft["approval"])["markdown"]
    forget = dict(markdown=added, date=DAY, id="temp")
    reduced = call("forget", forget, call("forget", forget)["approval"])
    check(reduced["state"]["markdown"] == note, "Unexpected change to the original note")
    restore = dict(state=reduced["state"], archive=reduced["archive"])
    recovered = call("restore", restore, call("restore", restore)["approval"])
    check(recovered["markdown"] == added, "Restore did not reproduce the updated note")
    print("Simulated add, forget and restore passed in memory.")


if __name__ == "__main__":
    main()
