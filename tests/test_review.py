import unittest
from unittest.mock import patch

from genesis_cortex import run
from tests.test_context import DAY, note, row


class Encoder:
    def __init__(self):
        self.inputs = []

    def encode(self, texts, prefix):
        self.inputs.extend(texts)
        return [[1] for _ in texts]


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.search = dict(query="price", as_of=DAY, documents={"memo": "price 41", "extra": "other"})

    def test_pin_checks_whole_snapshot_before_matching(self):
        found = run("search", dict(self.search, pin_snapshot=True))
        request = dict(documents=dict(reversed(self.search["documents"].items())), locations=found["locations"],
                       snapshot_sha256=found["snapshot_sha256"], claims=[dict(source="memo", line=1, quote="41")])
        self.assertEqual(run("verify", request)["status"], "quote_verified")
        review = {"status": "review", "locations": []}
        for bad in (None, "", 42, "0" * 64):
            self.assertEqual(run("verify", dict(request, snapshot_sha256=bad)), review)
        request["documents"]["extra"] += "\r\n"
        self.assertEqual(run("verify", request), review)
        request["documents"] = {"memo": "price 42", "extra": "other"}
        request["claims"][0]["quote"] = "42"
        self.assertEqual(run("verify", request), review)
        del request["snapshot_sha256"]
        self.assertEqual(run("verify", request)["status"], "quote_verified")

    def test_no_full_snapshot_digest_for_filtered_audience(self):
        for audience in ("shared", "project:x", "worker:x"):
            request = dict(self.search, audience=audience)
            self.assertNotIn("snapshot_sha256", run("search", request))
            with self.assertRaises(ValueError):
                run("search", dict(request, pin_snapshot=True))

    def test_large_line_limits_before_encoding(self):
        request = dict(self.search, documents={"memo": "x" * 100000 + "\nprice"})
        encoder = Encoder()
        for field, limit in (("max_document_chars", 100005), ("max_encoder_texts", 101)):
            with self.assertRaisesRegex(ValueError, field):
                run("search", {**request, field: limit}, encoder=encoder)
            self.assertEqual(encoder.inputs, [])
        result = run("search", dict(request, max_encoder_texts=102, max_document_chars=100006), encoder=encoder)
        self.assertEqual(len(encoder.inputs), 102)
        self.assertEqual(encoder.inputs[-2:], ["price", "price"])
        self.assertEqual(result["locations"][0]["line"], 2)

    def test_search_options_are_strict_and_preflight_precedes_provider(self):
        for field in ("max_document_chars", "max_encoder_texts"):
            for invalid in (True, None, -1, 2.0):
                with self.assertRaises(ValueError):
                    run("search", {**self.search, field: invalid})
        with self.assertRaises(ValueError):
            run("search", dict(self.search, pin_snapshot=1))
        with patch("genesis_cortex.providers.create") as create:
            with self.assertRaisesRegex(ValueError, "max_encoder_texts"):
                run("search", dict(self.search, max_encoder_texts=0), provider_config={})
            create.assert_not_called()
        self.assertEqual(run("search", dict(self.search, max_encoder_texts=0)), run("search", self.search))

    def test_budget_counts_all_visible_batches(self):
        docs = {"memo": note(row("d", "decision", "price"), row("f", "fact", "price"),
                             row("p", "fact", "secret", scope="owner"), prose="price\n")}
        request = dict(self.search, documents=docs, audience="shared")
        encoder = Encoder()
        with self.assertRaisesRegex(ValueError, "max_encoder_texts"):
            run("search", dict(request, max_encoder_texts=5), encoder=encoder)
        self.assertEqual(encoder.inputs, [])
        run("search", dict(request, max_encoder_texts=6), encoder=encoder)
        self.assertEqual(encoder.inputs, ["price"] * 6)

    def test_ambiguous_future_successors_still_block_history(self):
        rows = [row("a", "decision", "price"), row("b", "fact", "price"),
                row("c", "decision", "price", date=DAY, supersedes="a")]
        request = dict(query="price", today=DAY, as_of="2026-12-14", documents={"memo": note(*rows)})
        self.assertEqual(len(run("context", request)["cards"]), 2)
        rows.append(row("hidden", "decision", "secret", date=DAY, supersedes="a"))
        request["documents"]["memo"] = note(*rows)
        for audience in ("owner", "shared"):
            result = run("context", dict(request, audience=audience))
            self.assertEqual(result["status"], "review")
            self.assertEqual(result["cards"], [])
            self.assertEqual(result["warnings"], ["invalid-records", "multiple-successors"])
            self.assertNotIn("hidden", str(result))
        worker = run("context", dict(request, audience="worker:x", grants=["a", "b"]))
        self.assertEqual(len(worker["cards"]), 2)
        rows[-1]["scope"] = "owner"
        request["documents"]["memo"] = note(*rows)
        self.assertEqual(run("context", dict(request, audience="shared"))["warnings"], [])
