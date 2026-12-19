import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from genesis_cortex import writes
from genesis_cortex.transfer import TransferStore, transfer_inventory

DAY = "2026-12-19"


def item(n=1, **extra):
    return dict(proposal=dict(id=f"r{n}", kind="fact", text=f"Gauge {n}", scope="owner", **extra),
                source="station", first=n, last=n, author="operator", extractor="reader",
                heading_date=DAY, text_date=None)


class TransferTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "transfer"
        self.sources = {"station": "\n".join(f"Gauge {n}" for n in range(1, 31))}
        self.calls = []
        self.authority = self.accept
        self.store = self.open()

    def open(self):
        return TransferStore(self.root, date=DAY, sources=lambda: self.sources,
                             authorize=lambda preview: self.authority(preview))

    def accept(self, preview):
        self.calls.append(preview)
        return dict(binding=preview["binding"], approver="reviewer")

    def test_inventory(self):
        rows = [dict(item(n)["proposal"], date=DAY) for n in range(268)]
        ids = [row["id"] for row in rows]
        data = dict(markdown="```cortex\n" + "\n".join(map(json.dumps, rows)) + "\n```\n",
                    previews=[ids[i:i+20] for i in range(0, 268, 20)],
                    skipped=[str(i) for i in range(42)], date=DAY)
        report = transfer_inventory(data)
        self.assertEqual(report["counts"], dict(records=268, previews=14, skipped_groups=42))
        self.assertEqual(report["missing"], [])
        self.assertIsNone(report["records"]["r0"]["approver"])
        self.assertIsNone(report["records"]["r0"]["source"])
        data["previews"][0][:2] = ["other", "r2"]
        report = transfer_inventory(data)
        self.assertEqual((report["missing"], report["extra"], report["duplicates"]),
                         (["r0", "r1"], ["other"], ["r2"]))

    def test_project_binding_and_lifecycle(self):
        row = item()
        row["proposal"]["scope"] = "project:wind"
        draft, = self.store.preview([row])
        self.assertEqual(draft["record"]["scope"], "project:wind")
        changed = dict(row, proposal=dict(row["proposal"], scope="project:rain"))
        with self.assertRaises(ValueError):
            self.store.apply(changed, draft["binding"])
        self.assertEqual(self.calls, [])
        self.authority = lambda _: None
        with self.assertRaises(ValueError):
            self.store.apply(row, draft["binding"])
        self.assertEqual(self.open().snapshot()["mapping"], {})
        self.authority = self.accept
        self.assertEqual(self.store.apply(row, draft["binding"]), {"added": 1})
        self.store.attach(votes={"r1": "up"}, vectors={"r1": [1, 2]})
        self.add(item(2))
        before = self.open().snapshot()
        inventory = transfer_inventory(dict(markdown=before["markdown"], date=DAY, previews=[], skipped=[]))
        self.assertEqual(set(inventory["records"]), {"r1", "r2"})
        self.store.forget("r1")
        self.assertEqual(set(self.open().snapshot()["mapping"]), {"r2"})
        self.store.restore("r1")
        self.assertEqual(self.open().snapshot(), before)
        self.assertEqual(self.calls[-1]["record"]["scope"], "project:wind")

    def test_individual_receipts_and_replay(self):
        drafts = self.store.preview([item(), item(2)])
        self.assertEqual(len(self.calls), 0)
        self.store.apply(item(), drafts[0]["binding"])
        self.assertEqual(len(self.calls), 1)
        with self.assertRaises(ValueError):
            self.store.apply(item(2), drafts[1]["binding"])
        second = self.store.preview([item(2)])[0]
        self.authority = lambda _: dict(binding=drafts[0]["binding"], approver="reviewer")
        with self.assertRaises(ValueError):
            self.store.apply(item(2), second["binding"])
        self.assertEqual(self.store.preview([item()])[0]["status"], "unchanged")
        self.assertEqual(self.store.apply(item(), drafts[0]["binding"]), {"added": 0})
        self.assertEqual(list(self.open().snapshot()["mapping"]), ["r1"])
        with self.assertRaises(ValueError):
            self.store.preview([item(reason="changed")])
        batch = writes.run("batch", dict(markdown=self.store.snapshot()["markdown"],
                           candidates=[dict(proposal=item(2)["proposal"], scope="owner", date=DAY)], selected=[1]))
        with self.assertRaises(ValueError):
            self.store.apply(item(2), batch["approval"])

    def add(self, row):
        preview, = self.store.preview([row])
        self.assertEqual(self.store.apply(row, preview["binding"]), {"added": 1})

    def test_authority_and_source_drift(self):
        first, = self.store.preview([item()])
        def change(preview):
            self.sources["station"] += "!"
            return self.accept(preview)
        self.authority = change
        with self.assertRaises(ValueError):
            self.store.apply(item(), first["binding"])
        self.assertEqual(self.store.snapshot()["mapping"], {})
        self.sources.clear()
        with self.assertRaises(ValueError):
            self.store.preview([item()])

    def test_batch_edges(self):
        for size in (19, 20):
            self.assertEqual(len(self.store.preview([item(n+1) for n in range(size)])), size)
        for size in (0, 21):
            with self.assertRaises(ValueError):
                self.store.preview([item(n+1) for n in range(size)])
        child = item(2, supersedes="r1")
        drafts = self.store.preview([child, item()])
        self.assertEqual(drafts[0]["status"], "blocked")
        with self.assertRaises(ValueError):
            self.store.apply(child, drafts[1]["binding"])
        self.add(item())
        self.add(child)
        self.assertEqual(len(self.calls), 2)

    def test_date_review_and_questions(self):
        row = dict(item(), heading_date=None)
        question = dict(item(2), proposal=dict(item(2)["proposal"], kind="question"))
        drafts = self.store.preview([row, dict(item(3), text_date="2026-12-01"), question])
        self.assertEqual([d["status"] for d in drafts], ["undated", "date_conflict", "question"])
        self.add(dict(row, review_today=True))
        entry = self.store.snapshot()["mapping"]["r1"]
        self.assertEqual((entry["effective_from"], entry["date_basis"], entry["recorded_at"]),
                         (DAY, "review_today", DAY))
        self.assertEqual((entry["author"], entry["extractor"], entry["approver"]),
                         ("operator", "reader", "reviewer"))

    def test_diff(self):
        self.add(item())
        self.assertEqual(self.store.compare([item(), item(2)])["added"], 1)
        self.assertEqual(self.store.compare([item(reason="edit")])["conflict"], 1)
        self.sources["station"] = "new\nGauge 1"
        self.assertEqual(self.store.compare([dict(item(), first=2, last=2)])["moved"], 1)
        with self.assertRaises(ValueError):
            self.store.snapshot()
        self.sources["station"] = "Gauge 3"
        self.assertEqual(self.store.compare([item()])["changed"], 1)
        self.sources["station"] = None
        self.assertEqual(self.store.compare([])["deleted"], 1)
        self.sources.clear()
        self.assertEqual(self.store.compare([])["revoked"], 1)

    def test_crash_and_mapping_tamper(self):
        self.add(item())
        before = self.store.snapshot()
        with patch("genesis_cortex.store.os.replace", side_effect=OSError), self.assertRaises(OSError):
            self.add(item(2))
        self.assertEqual(self.open().snapshot(), before)
        folder = self.root / "generations" / (self.root / "CURRENT").read_text().split(":")[0]
        (folder / "mapping.json").write_text("{}")
        with self.assertRaises(ValueError):
            self.store.preview([item(2)])

    def test_lifecycle(self):
        self.add(item())
        self.add(item(2))
        self.store.attach(votes={"r1": "up"}, vectors={"r1": [1.]})
        original = self.store.snapshot()
        self.store.forget("r1")
        reduced = self.open().snapshot()
        self.assertFalse(reduced["votes"] or reduced["vectors"])
        self.assertNotIn("r1", reduced["mapping"])
        self.assertEqual(self.store.preview([item()])[0]["status"], "forgotten")
        self.store.restore()
        self.assertEqual(self.open().snapshot(), original)

    def test_revision_requires_each_record_to_be_reviewed(self):
        self.add(item())
        self.add(item(2))
        self.sources["station"] = "header\nGauge 1\nGauge 2 changed"
        move = dict(item(), first=2, last=2)
        changed = dict(item(2), first=3, last=3)
        first = self.store.review(move)
        self.assertEqual(first["operation"], "rebind")
        self.store.rebind(move, first["binding"])
        with self.assertRaises(ValueError):
            self.store.snapshot()
        with self.assertRaises(ValueError):
            self.store.review(dict(changed, proposal=item(2, reason="other")["proposal"]))
        second = self.store.review(changed)
        self.store.rebind(changed, second["binding"])
        self.assertEqual(self.store.compare([move, changed])["unchanged"], 2)
        self.assertEqual(self.store.snapshot()["mapping"]["r2"]["first"], 3)
        self.assertEqual(len(self.calls), 4)

    def test_concurrent_update_invalidates_prepared_commit(self):
        def update(preview):
            self.authority = self.accept
            self.add(item(2))
            return self.accept(preview)
        self.authority = update
        with self.assertRaises(ValueError):
            self.add(item())
        self.assertEqual(list(self.store.snapshot()["mapping"]), ["r2"])

    def test_forgotten_last_and_archive_damage(self):
        self.add(item())
        previous = (self.root / "CURRENT").read_text().split(":")[0]
        self.sources.clear()
        self.store.forget("r1")
        self.assertFalse(self.store.snapshot()["mapping"])
        with self.assertRaises(ValueError):
            self.store.restore()
        self.sources["station"] = "\n".join(f"Gauge {n}" for n in range(1, 31))
        self.add(item(2))
        self.store.restore("r1")
        self.assertEqual(set(self.store.snapshot()["mapping"]), {"r1", "r2"})
        self.store.forget("r2")
        (self.root / "generations" / previous / "mapping.json").write_text("{}")
        self.store.restore("r2")
        previous = (self.root / "CURRENT").read_text().split(":")[0]
        self.store.forget("r1")
        (self.root / "generations" / previous / "votes.json").write_text("null")
        with self.assertRaises(ValueError):
            self.store.restore("r1")
        self.assertEqual(list(self.open().snapshot()["mapping"]), ["r2"])

    def test_pending_chain_validated_in_order(self):
        second = item(2, supersedes="r1")
        third = item(3, supersedes="r2")
        drafts = self.store.preview([item(), second, third])
        self.assertEqual([d["status"] for d in drafts], ["draft", "pending", "pending"])
        self.assertEqual(drafts[1]["record"]["supersedes"], "r1")
        self.assertNotIn("binding", drafts[1])
        self.assertEqual(self.store.preview([second])[0]["status"], "blocked")
        cycle = self.store.preview([item(supersedes="r2"), second])
        self.assertTrue(all(d["status"] == "blocked" for d in cycle))
        self.assertFalse(self.calls)

    def test_target_and_next_day(self):
        other = TransferStore(self.root.parent / "second", date=DAY, sources=lambda: self.sources,
                              authorize=self.accept)
        first, = self.store.preview([item()])
        with self.assertRaises(ValueError):
            other.apply(item(), first["binding"])
        self.assertFalse(self.calls)
        self.add(item())
        old, = self.store.preview([item(2)])
        self.store = TransferStore(self.root, date="2026-12-20", sources=lambda: self.sources,
                                   authorize=self.accept)
        self.assertEqual(self.store.snapshot()["date"], "2026-12-20")
        with self.assertRaises(ValueError):
            self.store.apply(item(2), old["binding"])
        self.add(item(2))
        mapping = self.store.snapshot()["mapping"]
        self.assertEqual(mapping["r1"]["recorded_at"], DAY)
        self.assertEqual(mapping["r2"]["recorded_at"], "2026-12-20")

    def test_first_approval_survives_two_reviews(self):
        self.add(item())
        original = self.store.snapshot()["mapping"]["r1"]
        for n in (2, 3):
            day = f"2026-12-2{n}"
            ledger = TransferStore(self.root, date=day, sources=lambda: self.sources,
                                   authorize=lambda p: dict(binding=p["binding"], approver=f"reviewer-{n}"))
            self.sources["station"] = f"Updated gauge {n}"
            binding = ledger.review(item())["binding"]
            ledger.rebind(item(), binding)
            current = ledger.snapshot()["mapping"]["r1"]
            self.assertEqual(current["approver"], original["approver"])
            self.assertEqual(current["binding"], original["binding"])
            self.assertEqual(current["recorded_at"], DAY)
            self.assertEqual(current["initial_evidence"]["revision"], original["revision"])
            self.assertEqual(current["reviewer"], f"reviewer-{n}")
            self.assertEqual(current["review_binding"], binding)
            self.assertEqual(current["reviewed_at"], day)

    def test_clean_store_after_revocation(self):
        self.sources["other"] = "Field 1\nField 2\nField 3\nField 4"
        self.add(item())
        child = dict(item(2, supersedes="r1"), source="other")
        self.add(child)
        forgotten = dict(item(3), source="other")
        self.add(forgotten)
        self.store.forget("r3")
        del self.sources["station"]
        previous = (self.root / "CURRENT").read_bytes()
        path = self.root.parent / "new"
        with self.assertRaises(ValueError):
            self.store.snapshot()
        self.authority = lambda _: None
        with self.assertRaises(ValueError):
            self.store.start_clean(path)
        self.assertFalse(path.exists())
        self.authority = self.accept
        self.store = self.store.start_clean(path)
        self.assertEqual(self.calls[-1]["operation"], "start_clean")
        self.assertEqual(self.store.snapshot()["mapping"], {})
        self.assertEqual(self.store.preview([child])[0]["status"], "blocked")
        self.assertEqual(self.store.preview([forgotten])[0]["status"], "forgotten")
        with self.assertRaises(ValueError):
            self.store.restore("r3")
        self.add(dict(item(4), source="other"))
        self.assertEqual(list(self.store.snapshot()["mapping"]), ["r4"])
        self.assertEqual((self.root / "CURRENT").read_bytes(), previous)
        with self.assertRaises(ValueError):
            self.store.start_clean(path)
