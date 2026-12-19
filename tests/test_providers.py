"""Exercise provider configuration with local synthetic encoders."""

import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import ModuleType
import unittest
from unittest.mock import Mock, patch

from genesis_cortex import run


ROOT = Path(__file__).resolve().parents[1]
REQUEST = {"documents": {"guide": "One masked widget.\n"}, "query": "different terms", "as_of": "2026-01-02"}
EMPTY = {"action": "no_evidence", "locations": []}


class Encoder:
    def __init__(self, passage=(0, 1)):
        self.passage = passage
        self.calls = []

    def encode(self, texts, prefix):
        self.calls.append((prefix, list(texts)))
        vector = (1,) + (0,) * (len(self.passage) - 1) if prefix == "query: " else self.passage
        return [vector for _ in texts]


class ProviderTests(unittest.TestCase):
    def adapter(self, name, encoder):
        module = ModuleType(f"genesis_cortex.{name}")
        module.create = Mock(return_value=encoder)
        return module

    def test_threshold_and_vectors_are_bound_to_the_current_provider(self):
        first, second = Encoder(), Encoder((1, 0, 0))
        config = {"provider": "sentence-transformers", "model": "/fixture/one", "threshold": 0}
        module = self.adapter("sentence", first)
        with patch.dict(sys.modules, {module.__name__: module}):
            self.assertEqual(run("search", REQUEST), EMPTY)
            self.assertEqual(run("search", REQUEST, encoder=first), EMPTY)
            low = run("search", REQUEST, provider_config=config)
            self.assertEqual(low["locations"][0]["line"], 1)
            self.assertEqual(run("search", REQUEST, provider_config={**config, "threshold": 1}), EMPTY)
            module.create.return_value = second
            high = run("search", REQUEST, provider_config={**config, "model": "/fixture/two", "threshold": 1})
        self.assertEqual(high, low)
        self.assertEqual(second.calls, [("passage: ", ["One masked widget."]), ("query: ", ["different terms"])])

    def test_ranked_context_supports_the_same_provider_configuration(self):
        request = dict(REQUEST, today="2026-01-02", ranking="semantic",
                       audience="shared", access={"guide": ["shared"]})
        request.pop("as_of")
        encoder = Encoder((1, 0))
        module = self.adapter("sentence", encoder)
        config = {"provider": "sentence-transformers", "model": "/fixture/model"}
        with patch.dict(sys.modules, {module.__name__: module}):
            result = run("context", request, provider_config=config)
            self.assertTrue(result["candidates"])
            module.create.assert_called_once_with(config)
            with self.assertRaises(ValueError):
                run("context", {"documents": REQUEST["documents"], "query": REQUEST["query"],
                                "today": request["today"]}, provider_config=config)
            module.create.assert_called_once_with(config)

    def test_threshold_applies_to_both_source_and_card_semantics(self):
        record = {"id": "a", "scope": "shared", "kind": "decision", "date": "2026-01-01", "text": "A third idea"}
        data = dict(REQUEST, documents={"guide": f"One masked widget.\n```cortex\n{json.dumps(record)}\n```\n"})
        module = self.adapter("sentence", Encoder())
        config = {"provider": "sentence-transformers", "model": "/fixture/model"}
        with patch.dict(sys.modules, {module.__name__: module}):
            self.assertEqual(run("search", data, provider_config=config), EMPTY)
            result = run("search", data, provider_config={**config, "threshold": -1})
        self.assertEqual([(r["line"], r["source_rank"], r["card_rank"]) for r in result["locations"]],
                         [(1, 1, None), (3, None, 1)])

    def test_reuse_loaded_encoder_with_per_request_thresholds(self):
        from genesis_cortex.providers import create

        module = self.adapter("sentence", Encoder())
        config = {"provider": "sentence-transformers", "model": "/fixture/model"}
        with patch.dict(sys.modules, {module.__name__: module}):
            encoder, threshold = create(config)
            self.assertEqual(threshold, 0.375)
            self.assertEqual(run("search", REQUEST, encoder=encoder, threshold=threshold), EMPTY)
            self.assertEqual(run("search", REQUEST, encoder=encoder, threshold=0)["action"], "inspect_sources")
            for options in ({"threshold": 0}, {"encoder": encoder, "threshold": True},
                            {"encoder": encoder, "threshold": float("inf")},
                            {"provider_config": config, "threshold": 0}):
                with self.subTest(options=options), self.assertRaises(ValueError):
                    run("search", REQUEST, **options)
            with self.assertRaises(ValueError):
                run("demo", {}, threshold=0)
        module.create.assert_called_once_with(config)
        self.assertEqual([prefix for prefix, _ in encoder.calls], ["passage: ", "query: "] * 2)

    def test_invalid_encoder_results_fail_without_echo_or_consuming_extra_rows(self):
        consumed_third_row = []

        def extra_rows():
            yield [1, 0]
            yield [1, 0]
            consumed_third_row.append(True)
            yield [1, 0]

        invalid = ["private-fixture", {"private-fixture": 2}, ["12"], [{1: 2}], [[True, False]],
                   [["1", 0]], [[float("inf"), 0]], [[10 ** 500, 1]], extra_rows()]
        for result in invalid:
            with self.subTest(result=result), self.assertRaisesRegex(ValueError, "^Invalid encoder vectors$"):
                run("search", REQUEST, encoder=Mock(encode=lambda *args: result))
        self.assertFalse(consumed_third_row)
        encoder = Mock()
        encoder.encode.side_effect = RuntimeError("private-fixture")
        with self.assertRaisesRegex(ValueError, "^Invalid encoder vectors$"):
            run("search", REQUEST, encoder=encoder)
        encoder.encode.side_effect = [[[1, 0]], [[1, 0, 0]]]
        with self.assertRaises(ValueError):
            run("search", REQUEST, encoder=encoder)

    def test_invalid_configuration_never_calls_a_factory(self):
        module = self.adapter("sentence", Encoder())
        config = {"provider": "sentence-transformers", "model": "/fixture/model"}
        invalid = [{**config, "unknown": True}, {**config, "threshold": True}, {**config, "threshold": "0"},
                   {**config, "threshold": float("nan")}, {**config, "threshold": 1.1},
                   {**config, "threshold": -(10 ** 500)}, {**config, "options": []},
                   {**config, "options": {"fixture": object()}}, {**config, "device": ""},
                   {**config, "model": "  "}, {**config, "allow_provider_network": True},
                   {"provider": "unknown", "model": "fixture"}]
        with patch.dict(sys.modules, {module.__name__: module}):
            for candidate in invalid:
                with self.subTest(candidate=candidate), self.assertRaises(ValueError):
                    run("search", REQUEST, provider_config=candidate)
            with self.assertRaises(ValueError):
                run("search", REQUEST, provider_config=config, encoder=Encoder())
            with self.assertRaises(ValueError):
                run("demo", {}, provider_config=config)
            with self.assertRaises(ValueError):
                run("search", REQUEST, provider_config=config, trust_provider_code=1)
        module.create.assert_not_called()

    def test_permissions_are_checked_before_backend_setup(self):
        config = {"provider": "openai-compatible", "model": "fixture"}
        module = self.adapter("openai_compatible", Encoder((1, 0)))
        with patch.dict(sys.modules, {module.__name__: module}):
            for raw in (dict(REQUEST, allow_provider_network=True), dict(REQUEST, provider_config=config)):
                with self.assertRaises(ValueError):
                    run("search", raw, provider_config=config, allow_provider_network=True)
            with self.assertRaises(ValueError):
                run("search", REQUEST, provider_config=config)
            with self.assertRaises(ValueError):
                run("search", dict(REQUEST, as_of="not-a-date"), provider_config=config, allow_provider_network=True)
            module.create.assert_not_called()
            self.assertEqual(run("search", REQUEST, provider_config=config, allow_provider_network=True)["action"],
                             "inspect_sources")
        module.create.assert_called_once_with(config)

    def test_jina_uses_only_its_existing_local_encoder(self):
        config = {"provider": "jina", "model": "/fixture/model", "device": "cuda:0"}
        with patch("genesis_cortex.jina.GPUEncoder", return_value=Encoder((1, 0))) as factory:
            with self.assertRaises(ValueError):
                run("search", REQUEST, provider_config=config, trust_provider_code=True)
            with self.assertRaises(ValueError):
                run("search", REQUEST, provider_config={**config, "device": "cpu"}, trust_local_model_code=True)
            factory.assert_not_called()
            self.assertEqual(run("search", REQUEST, provider_config=config, trust_local_model_code=True)["action"],
                             "inspect_sources")
        factory.assert_called_once_with("/fixture/model", trust_local_code=True)

    def test_plugin_requires_explicit_trust_and_unique_exact_name(self):
        from genesis_cortex import providers

        config = {"provider": "plugin:fixture", "options": {"variant": [1, True, None]}}
        factory = Mock(return_value=Encoder((1, 0)))
        other = Mock(name="other")
        other.name = "Fixture"
        match = Mock()
        match.name = "fixture"
        match.load.return_value = factory
        with patch.object(providers.metadata, "entry_points", return_value=[other, match]) as discover:
            with self.assertRaises(ValueError):
                run("search", REQUEST, provider_config=config)
            discover.assert_not_called()
            self.assertEqual(run("search", REQUEST, provider_config=config, trust_provider_code=True)["action"],
                             "inspect_sources")
        discover.assert_called_once_with(group="genesis_cortex.encoders")
        match.load.assert_called_once_with()
        other.load.assert_not_called()
        factory.assert_called_once_with(config)
        match.load.reset_mock()
        for entries in ([], [other], [match, match]):
            with patch.object(providers.metadata, "entry_points", return_value=entries), self.assertRaises(ValueError):
                run("search", REQUEST, provider_config=config, trust_provider_code=True)
        match.load.assert_not_called()

    def test_cli_config_is_separate_strict_and_compatible_with_legacy_parser(self):
        def invoke(home, *args, data=REQUEST):
            return subprocess.run([sys.executable, "-BS", "-m", "genesis_cortex", *args], cwd=ROOT,
                                  env={"HOME": home, "PYTHONPATH": home}, input=json.dumps(data).encode(),
                                  capture_output=True, timeout=15, check=False)

        with TemporaryDirectory() as directory:
            local = Path(directory)
            config = local / "private-fixture.json"
            config.write_text('{"provider":"plugin:fixture","options":{"flag":1,"flag":2}}', encoding="utf-8")
            invalid = invoke(directory, "search", "--provider-config", str(config), "--trust-provider-code")
            self.assertEqual(invalid.returncode, 1)
            self.assertEqual(invalid.stdout, b"")
            self.assertNotIn(b"private-fixture", invalid.stderr)
            config.write_text('{"provider":"plugin:fixture"}', encoding="utf-8")
            metadata = local / "fake-1.0.dist-info"
            metadata.mkdir()
            (metadata / "entry_points.txt").write_text('[genesis_cortex.encoders]\nfixture = demo_encoder:create\n')
            (local / "demo_encoder.py").write_text(
                'import sys\nprint("private-fixture")\nprint("private-fixture", file=sys.stderr)\n'
                'class Encoder:\n def encode(self, texts, prefix): return [[1, 0] for _ in texts]\n'
                'def create(config): return Encoder()\n', encoding="utf-8")
            valid = invoke(directory, "search", "--provider-config", str(config), "--trust-provider-code")
            self.assertEqual(valid.returncode, 0, valid.stderr)
            self.assertEqual(valid.stderr, b"")
            self.assertEqual(json.loads(valid.stdout)["action"], "inspect_sources")
            for args in (("--provider-config", str(config)), ("--trust-provider-code",),
                         ("--provider-config", str(config), "--provider-config", str(config)),
                         ("--provider-config", str(config), "--trust-provider-code", "--trust-provider-code"),
                         ("--provider-config", str(config), "--jina-model", "/fixture/model", "--trust-local-model-code")):
                with self.subTest(args=args):
                    denied = invoke(directory, "search", *args)
                    self.assertNotEqual(denied.returncode, 0)
                    self.assertEqual(denied.stdout, b"")
                    self.assertNotIn(b"private-fixture", denied.stderr)
