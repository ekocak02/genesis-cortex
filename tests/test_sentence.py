import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from genesis_cortex import sentence


def model_config(directory, modules=None):
    directory = Path(directory)
    rows = ([{"idx": 0, "name": "0", "path": "0_BoW", "type": "sentence_transformers.models.BoW"}]
            if modules is None else modules)
    (directory / "modules.json").write_text(json.dumps(rows), encoding="utf-8")
    for row in rows:
        if row["path"] in ("0_BoW", "1_Pooling"):
            (directory / row["path"]).mkdir(exist_ok=True)
    return {"provider": "sentence-transformers", "model": str(directory)}


def dependencies(device="cpu", *, available=False):
    model = Mock()
    model.device = SimpleNamespace(type=device)
    loader = Mock(return_value=model)
    torch = SimpleNamespace(cuda=SimpleNamespace(is_available=lambda: available))
    provider = SimpleNamespace(SentenceTransformer=loader, __version__="6.3.0")
    return model, loader, {"torch": torch, "sentence_transformers": provider}


def vectors(rows, device="cpu"):
    tensor = Mock()
    tensor.device = SimpleNamespace(type=device)
    tensor.detach.return_value.cpu.return_value.tolist.return_value = rows
    return tensor


class SentenceTests(unittest.TestCase):
    def test_local_cpu_loader_and_literal_prefixes(self):
        with TemporaryDirectory() as root:
            config = model_config(root)
            config["options"] = {"query_prefix": "ask: ", "passage_prefix": "index: "}
            model, loader, optional = dependencies()
            model.encode.side_effect = [vectors([[1.0, 2.0]]), vectors([[2.0, 1.0], [1.0, 1.0]])]
            with patch.dict(sys.modules, optional):
                encoder = sentence.create(config)
                self.assertEqual(encoder.encode(["water"], "query: "), [[1.0, 2.0]])
                self.assertEqual(encoder.encode(["pond", "tank"], "passage: "), [[2.0, 1.0], [1.0, 1.0]])
                self.assertEqual(encoder.encode([], "query: "), [])
            self.assertEqual(loader.call_args.args, (root,))
            args = loader.call_args.kwargs
            self.assertEqual(args["device"], "cpu")
            self.assertIs(args["trust_remote_code"], False)
            self.assertIs(args["local_files_only"], True)
            self.assertEqual(args["model_kwargs"], {"use_safetensors": True})
            self.assertEqual([(call.args, call.kwargs["prompt"]) for call in model.encode.call_args_list],
                             [((["water"],), "ask: "), ((["pond", "tank"],), "index: ")])

    def test_requires_available_explicit_cuda_and_checks_device(self):
        with TemporaryDirectory() as root:
            config = dict(model_config(root), device="cuda")
            _, loader, optional = dependencies()
            with patch.dict(sys.modules, optional), self.assertRaisesRegex(ValueError, "CUDA"):
                sentence.create(config)
            loader.assert_not_called()
            model, _, optional = dependencies(device="cpu", available=True)
            with patch.dict(sys.modules, optional), self.assertRaisesRegex(ValueError, "device"):
                sentence.create(config)
            model, loader, optional = dependencies(device="cuda", available=True)
            model.encode.return_value = vectors([[1.0]], device="cpu")
            with patch.dict(sys.modules, optional):
                encoder = sentence.create(config)
                self.assertEqual(loader.call_args.kwargs["device"], "cuda")
                with self.assertRaisesRegex(ValueError, "device"):
                    encoder.encode(["pond"], "query: ")
                model.encode.return_value = vectors([[1.0]], device="cuda")
                self.assertEqual(encoder.encode(["pond"], "passage: "), [[1.0]])

    def test_rejects_invalid_settings_before_import(self):
        with TemporaryDirectory() as root:
            config = model_config(root)
            variants = ({"model": "hub/example"}, {"model": str(Path(root) / "missing")},
                        {"options": {"query_prefix": 1}}, {"options": {"local_files_only": False}},
                        {"options": {"passage_prefix": "a\0b"}}, {"device": "cuda:1"})
            _, loader, optional = dependencies()
            with patch.dict(sys.modules, optional):
                for change in variants:
                    with self.subTest(change=change), self.assertRaises(ValueError):
                        sentence.create(dict(config, **change))
            loader.assert_not_called()

    def test_rejects_unreviewed_module_and_path_before_loading(self):
        for module, path in (("example.Custom", ""), ("sentence_transformers.models.BoW", "../other"),
                             ("sentence_transformers.models.BoW", "/other")):
            with TemporaryDirectory() as root:
                config = model_config(root, [{"idx": 0, "name": "0", "type": module, "path": path}])
                _, loader, optional = dependencies()
                with patch.dict(sys.modules, optional), self.assertRaises(ValueError):
                    sentence.create(config)
                loader.assert_not_called()

    def test_requires_safe_transformer_weights(self):
        with TemporaryDirectory() as root:
            config = model_config(root, [{"idx": 0, "name": "0", "path": "", "type": "sentence_transformers.models.Transformer"},
                                         {"idx": 1, "name": "1", "path": "1_Pooling", "type": "sentence_transformers.models.Pooling"}])
            (Path(root) / "pytorch_model.bin").write_bytes(b"unused")
            _, loader, optional = dependencies()
            with patch.dict(sys.modules, optional), self.assertRaises(ValueError):
                sentence.create(config)
            loader.assert_not_called()

    def test_supported_transformer_can_omit_stateless_normalize_directory(self):
        with TemporaryDirectory() as root:
            config = model_config(root, [
                {"idx": 0, "name": "0", "path": "", "type": "sentence_transformers.models.Transformer"},
                {"idx": 1, "name": "1", "path": "1_Pooling", "type": "sentence_transformers.models.Pooling"},
                {"idx": 2, "name": "2", "path": "2_Normalize", "type": "sentence_transformers.models.Normalize"},
            ])
            (Path(root) / "model.safetensors").write_bytes(b"mock weights")
            _, loader, optional = dependencies()
            with patch.dict(sys.modules, optional):
                sentence.create(config)
            loader.assert_called_once()

    def test_rejects_unsupported_runtime_and_bad_vectors(self):
        with TemporaryDirectory() as root:
            config = model_config(root)
            model, loader, optional = dependencies()
            optional["sentence_transformers"].__version__ = "5.5.0"
            with patch.dict(sys.modules, optional), self.assertRaisesRegex(ValueError, "6.3"):
                sentence.create(config)
            loader.assert_not_called()
            optional["sentence_transformers"].__version__ = "6.3.0"
            with patch.dict(sys.modules, optional):
                encoder = sentence.create(config)
                model.encode.return_value = vectors([[float("nan")]])
                with self.assertRaises(ValueError):
                    encoder.encode(["pond"], "passage: ")
                with self.assertRaises(ValueError):
                    encoder.encode(["pond"], "title: ")

    def test_optional_import_has_a_local_install_error(self):
        with TemporaryDirectory() as root:
            config = model_config(root)
            with patch.dict(sys.modules, {"sentence_transformers": None}):
                with self.assertRaisesRegex(ValueError, "requires"):
                    sentence.create(config)


if __name__ == "__main__":
    unittest.main()
