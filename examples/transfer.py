"""One synthetic record and a local, interactive owner review in a disposable store."""

import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from genesis_cortex.transfer import TransferStore


def owner_review(preview):
    # A production app must use its authenticated owner UI and a protected store.
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        return None
    print(json.dumps(preview, indent=2, ensure_ascii=True))
    key = preview["record"]["id"]
    if input(f"Type 'approve {key}' to save this one record: ") == f"approve {key}":
        return dict(binding=preview["binding"], approver="local-owner")
    return None


def main():
    day = "2026-04-12"
    row = dict(proposal=dict(id="flow", kind="fact", text="Flow is 3 L/min.", scope="owner"),
               source="station", first=1, last=1, author="operator", extractor="reader",
               heading_date=day, text_date=None)
    with TemporaryDirectory() as folder:
        ledger = TransferStore(Path(folder) / "private", date=day,
                               sources=lambda: {"station": "Flow is 3 L/min."}, authorize=owner_review)
        draft, = ledger.preview([row])
        try:
            print(ledger.apply(row, draft["binding"]))
        except ValueError:
            print("Approval missing or invalid.")
        print("Records in temporary store:", len(ledger.snapshot()["mapping"]))


if __name__ == "__main__":
    main()
