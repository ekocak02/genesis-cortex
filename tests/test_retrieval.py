from contextlib import nullcontext
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from genesis_cortex import context, jina, retrieval


def record(key, text, *, kind="decision", scope="shared", **extra):
    return {"id": key, "text": text, "kind": kind, "scope": scope, "date": "2026-01-01", **extra}


def fenced(*records):
    return "```cortex\n" + "\n".join(json.dumps(row) for row in records) + "\n```\n"


class Encoder:
    def __init__(self, classify=lambda text: [1, 0]):
        self.classify = classify
        self.calls = []

    def encode(self, texts, prefix):
        self.calls.append((prefix, tuple(texts)))
        return [self.classify(text) for text in texts]


class RetrievalTest(unittest.TestCase):
    def search(self, docs, query="Which mesh filter fits the greenhouse?", **options):
        encoder = options.pop("encoder", None)
        return retrieval.run({"documents": docs, "query": query, "as_of": "2026-02-01", **options}, encoder=encoder)

    def test_plain_sources_and_three_cards_are_retained(self):
        docs = {"guide": "# Greenhouse\nThe greenhouse mesh filter is replaceable.\n" + fenced(
            record("z", "Replace the greenhouse mesh filter."),
            record("a", "A greenhouse mesh filter is in stock.", kind="fact"),
            record("b", "A greenhouse mesh filter was checked.", kind="observation"),
            record("c", "The greenhouse mesh filter delivery is pending.", kind="promise"))}
        result = self.search(docs)
        self.assertEqual(result["action"], "inspect_sources")
        rows = result["locations"]
        self.assertTrue(any(row["line"] == 2 and row["source_rank"] for row in rows))
        cards = sorted((row["card_rank"], row["line"]) for row in rows if row["card_rank"])
        self.assertEqual(len(cards), 3)
        self.assertEqual(cards[0], (1, 4))
        self.assertTrue(all(row["source_rank"] is None for row in rows if row["card_rank"]))
        self.assertNotIn("greenhouse", json.dumps(result).lower())

    def test_semantic_matches_and_uses_stem_fallback_when_below_threshold(self):
        docs = {"guide": "The conservatory screen is woven.\n" + fenced(
            record("lex", "A greenhouse mesh filter is replaceable."),
            record("unrelated", "Adjust the bicycle pedals.", kind="fact"))}
        encoder = Encoder(lambda text: [0, 1] if "replaceable" in text or "pedals" in text else [1, 0])
        result = self.search(docs, encoder=encoder)
        self.assertEqual([(row["line"], row["source_rank"], row["card_rank"]) for row in result["locations"]],
                         [(1, 1, None), (3, None, 1)])
        self.assertTrue(any(prefix == "passage: " for prefix, _ in encoder.calls))
        with self.assertRaises(ValueError):
            self.search(docs, encoder=Encoder(lambda text: [0, 0]))

    def test_exact_threshold_only_matches_identical_normalized_vectors(self):
        for exact, nearby in (([1, 1], [1, 1.000001]), ([1, 0], [1, 1e-10])):
            with self.subTest(exact=exact):
                encoder = Encoder(lambda text: nearby if "nearby" in text else exact)
                request = {"documents": {"one": "Exact passage.", "two": "A nearby passage."},
                           "query": "greenhouse filter", "as_of": "2026-02-01"}
                result = retrieval.run(request, encoder=encoder, threshold=1.0)
                self.assertEqual([row["source"] for row in result["locations"]], ["one"])

    def test_permissions_and_inactive_records_are_filtered_before_encoding(self):
        docs = {"guide": "Plain preauthorized text.\n" + fenced(
            record("public", "Shared mesh filter."), record("private", "Private sentinel", scope="owner"),
            record("project", "Granted mesh filter.", scope="project:p"),
            record("other", "Other project sentinel", scope="project:q"),
            record("expired", "Expired sentinel", until="2026-01-02"),
            record("future", "Future sentinel", date="2026-03-01"),
            record("draft", "Hypothesis sentinel", kind="hypothesis"))}
        encoder = Encoder()
        result = self.search(docs, "mesh filter", encoder=encoder, audience="worker:p",
                             grants=["project", "private", "other"])
        self.assertEqual([row["line"] for row in result["locations"] if row["card_rank"]], [5])
        strings = str(encoder.calls)
        self.assertIn("Granted mesh filter", strings)
        self.assertNotIn("sentinel", strings)
        self.assertNotIn("Shared mesh filter", strings)

    def test_hidden_markdown_is_never_indexed_or_parsed_as_a_card(self):
        docs = {"guide": "---\nfrontmatter sentinel\n---\n"
                         "1. ```txt\n   fenced sentinel\n   ```\n"
                         "> ~~~text\n> quoted sentinel\n> ~~~\n"
                         "<!--\n" + fenced(record("hidden", "Hidden sentinel")) + "-->\n"
                         "Actual searchable sentence.\n"}
        encoder = Encoder()
        self.search(docs, "actual searchable", encoder=encoder)
        self.assertNotIn("sentinel", str(encoder.calls))
        self.assertEqual(self.search(docs, "sentinel"), {"action": "no_evidence", "locations": []})

    def test_case_insensitive_lexical_results_verify_with_a_logical_name(self):
        docs = {"My note.md": "Unrelated heading.\nInspect the ceramic filter.\n"}
        lower = self.search(docs, "inspect")
        self.assertEqual(self.search(docs, "INSPECT"), lower)
        self.assertEqual(self.search(docs, "Inspect"), lower)
        self.assertIn({"source": "My note.md", "line": 2, "source_rank": 2, "card_rank": None},
                      lower["locations"])
        report = context.run("verify", {"documents": docs, "locations": lower["locations"],
                                      "claims": [{"source": "My note.md", "line": 2, "quote": "ceramic filter"}]})
        self.assertEqual(report, {"status": "quote_verified", "locations": [["My note.md", 2]]})

    def test_rejects_duplicate_grants_and_never_revives_a_worker_history(self):
        docs = {"Farm": fenced(record("old", "Greenhouse mesh filter.", scope="project:p"),
                               record("new", "Switch the greenhouse mesh filter.", scope="project:p",
                                      supersedes="old"))}
        self.assertEqual(self.search(docs, audience="worker:p", grants=["old"]),
                         {"action": "no_evidence", "locations": []})
        with self.assertRaises(ValueError):
            self.search(docs, audience="worker:p", grants=["old", "old"])

    def test_oversized_source_keeps_physical_position_outside_evidence(self):
        position = {"source": "guide", "line": 2}
        for size in (4900, 5000, 5001, 6000):
            with self.subTest(size=size):
                line = "mesh filter " + "x" * (size - 12)
                docs = {"guide": "\n" + line}
                result = self.search(docs, "mesh filter")
                if size <= 5000:
                    self.assertEqual(result["locations"], [dict(position, source_rank=1, card_rank=None)])
                    self.assertNotIn("first_oversized_source", result)
                else:
                    self.assertEqual(result, {"action": "no_evidence", "locations": [],
                                              "first_oversized_source": position})
                    self.assertEqual(self.search(docs, "bicycle"), {"action": "no_evidence", "locations": []})

    def test_oversized_context_warns_only_for_current_prose(self):
        request = {"documents": {"guide": "mesh filter " + "x" * 5500}, "query": "mesh", "today": "2026-02-01"}
        result = context.run("context", request)
        self.assertEqual(result["warnings"], ["source-line-too-long"])
        self.assertEqual(result["status"], "review")
        self.assertEqual(context.run("context", dict(request, as_of="2026-01-01"))["warnings"], [])

    def test_oversized_semantic_hit_does_not_hide_shorter_evidence(self):
        docs = {"guide": "mesh filter " + "x" * 5500 + "\n\nmesh screen"}
        encoder = Encoder(lambda text: [1, 0] if "mesh" in text else [0, 1])
        result = self.search(docs, "mesh", encoder=encoder)
        self.assertIn("mesh filter", encoder.calls[0][1][0])
        self.assertEqual(result["locations"], [{"source": "guide", "line": 3, "source_rank": 1, "card_rank": None}])
        self.assertEqual(result["first_oversized_source"], {"source": "guide", "line": 1})

    def test_enforces_line_character_and_card_budgets(self):
        many = {"guide": "\n".join(f"mesh filter context {index:02d}" for index in range(65))}
        self.assertEqual(len(self.search(many, "mesh filter")["locations"]), 40)
        big = {"guide": ("mesh filter " * 80 + "\n") * 20}
        locations = self.search(big, "mesh filter")["locations"]
        self.assertLessEqual(sum(len(big["guide"].splitlines(keepends=True)[row["line"] - 1])
                                 for row in locations), 5000)

    def test_local_gpu_adapter_requires_opt_in_and_existing_directory(self):
        with TemporaryDirectory() as directory:
            with self.assertRaises(ValueError):
                jina.GPUEncoder(directory)
            with self.assertRaises(ValueError):
                jina.GPUEncoder(Path(directory) / "missing", trust_local_code=True)

    def test_local_gpu_adapter_uses_v5_text_arguments_and_batching(self):
        class Tensor:
            is_cuda = True

            def __init__(self, count):
                self.shape = (count, 768)

            def float(self):
                return self

            def cpu(self):
                return self

            def numpy(self):
                return [[1.0] + [0.0] * 767 for _ in range(self.shape[0])]

        float16 = object()
        cuda = SimpleNamespace(is_available=lambda: True, device_count=lambda: 1, synchronize=Mock())
        torch = SimpleNamespace(cuda=cuda, float16=float16, inference_mode=nullcontext)
        np = SimpleNamespace(isfinite=lambda rows: SimpleNamespace(all=lambda: True),
                             allclose=lambda lengths, target, atol: lengths == [target] * len(lengths),
                             linalg=SimpleNamespace(norm=lambda rows, axis: [1] * len(rows)))
        model = Mock()
        model.eval.return_value = model
        model.half.return_value = model
        model.parameters.return_value = [SimpleNamespace(is_cuda=True, dtype=float16, is_floating_point=lambda: True)]
        model.encode.side_effect = lambda texts, **options: Tensor(len(texts))
        loader = Mock(return_value=model)
        transformers = SimpleNamespace(AutoModel=SimpleNamespace(from_pretrained=loader))
        with TemporaryDirectory() as directory, patch.dict(sys.modules, {"torch": torch, "numpy": np,
                                                                           "transformers": transformers}):
            (Path(directory) / "config.json").write_text('{"auto_map":{"AutoModel":"local.Model"}}', encoding="utf-8")
            encoder = jina.GPUEncoder(directory, trust_local_code=True)
            loader.assert_called_once_with(directory, trust_remote_code=True, local_files_only=True,
                                           task="retrieval", modality="text", dtype=float16)
            model.to.assert_called_once_with("cuda:0")
            self.assertEqual(model.tokenizer.padding_side, "right")
            self.assertEqual(len(encoder.encode(["sample"] * 5, "passage: ")), 5)
            self.assertEqual(len(encoder.encode(["question"], "query: ")), 1)
            self.assertEqual([(len(call.args[0]), call.kwargs) for call in model.encode.call_args_list],
                             [(4, {"task": "retrieval", "prompt_name": "document", "max_length": 512}),
                              (1, {"task": "retrieval", "prompt_name": "document", "max_length": 512}),
                              (1, {"task": "retrieval", "prompt_name": "query", "max_length": 512})])


if __name__ == "__main__":
    unittest.main()
