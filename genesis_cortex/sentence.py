"""Optional local Sentence Transformers embeddings for Cortex retrieval."""

import json
from math import isfinite
from pathlib import Path, PurePosixPath
import re


_MODULES = {
    f"sentence_transformers.{namespace}.{kind}": kind
    for kind, location in (("BoW", "sentence_transformer.modules.bow"),
                           ("Pooling", "sentence_transformer.modules.pooling"),
                           ("Transformer", "base.modules.transformer"),
                           ("Normalize", "base.modules.normalize"))
    for namespace in ("models", "sentence_transformer.modules", location, location.rsplit(".", 1)[0])
}
_LAYOUTS = {("BoW",), ("BoW", "Normalize"), ("Transformer", "Pooling"),
            ("Transformer", "Pooling", "Normalize")}
_PREFIX_OPTIONS = {"query: ": "query_prefix", "passage: ": "passage_prefix"}
_LOADER_OVERRIDES = {"device_map", "offload_folder", "offload_state_dict", "cache_dir", "use_kernels", "kernel_config"}


def _string(value):
    if type(value) is not str or "\x00" in value:
        raise ValueError("Expected a UTF-8 string without NUL characters")
    value.encode("utf-8")
    return value


def _object(path):
    obj = json.loads(path.read_text(encoding="utf-8"))
    if type(obj) is not dict:
        raise ValueError("Expected a local JSON object")
    return obj


def _native_transformer(directory):
    if (directory / "adapter_config.json").exists():
        raise ValueError("A complete native Transformer is required")
    for name in ("config.json", "tokenizer_config.json", "processor_config.json"):
        path = directory / name
        if path.exists() and _object(path).get("auto_map"):
            raise ValueError("Custom Transformer code is unsupported")
    for path in directory.glob("sentence_*_config.json"):
        settings = _object(path)
        if settings.get("tokenizer_name_or_path") is not None:
            raise ValueError("The tokenizer must be part of the local model")
        for name in ("model_args", "model_kwargs", "config_args", "config_kwargs", "tokenizer_args", "processor_kwargs"):
            overrides = settings.get(name, {})
            if type(overrides) is not dict or overrides.keys() & _LOADER_OVERRIDES:
                raise ValueError("Local model loader overrides are unsupported")

    if (directory / "model.safetensors").is_file():
        return
    index = directory / "model.safetensors.index.json"
    if index.is_file():
        weights = _object(index).get("weight_map")
        if type(weights) is dict and weights and all(
            type(name) is str and re.fullmatch(r"[A-Za-z0-9_.-]+\.safetensors", name)
            and (directory / name).is_file() for name in weights.values()
        ):
            return
    raise ValueError("Local Transformer weights must use safetensors")


def _local_directory(value):
    try:
        directory = Path(_string(value))
        if not directory.is_absolute():
            raise ValueError("The Sentence Transformers model must be an absolute local directory")
        directory = directory.resolve(strict=True)
        modules = json.loads((directory / "modules.json").read_text(encoding="utf-8"))
        if type(modules) is not list or not modules:
            raise ValueError("A local Sentence Transformers modules.json is required")

        layout, names = [], set()
        for module in modules:
            if type(module) is not dict or module.get("type") not in _MODULES:
                raise ValueError("The local model uses an unsupported Sentence Transformers module")
            name = _string(module.get("name"))
            location = _string(module.get("path"))
            relative = PurePosixPath(location)
            if (not name or name in names or relative.is_absolute() or ".." in relative.parts or "\\" in location):
                raise ValueError("The local model has an invalid module path or name")
            names.add(name)
            kind = _MODULES[module["type"]]
            folder = (directory / location).resolve(strict=kind != "Normalize")
            if not folder.is_relative_to(directory) or (folder.exists() and not folder.is_dir()):
                raise ValueError("The local model module must belong to the model directory")
            if kind == "Transformer":
                _native_transformer(folder)
            layout.append(kind)
        if tuple(layout) not in _LAYOUTS:
            raise ValueError("The local model has an unsupported embedding layout")
        return directory
    except (OSError, TypeError, RecursionError):
        raise ValueError("A complete local Sentence Transformers directory is required") from None


class _Encoder:
    def __init__(self, model, device, prefixes):
        self._model = model
        self._device = device
        self._prefixes = prefixes

    def encode(self, texts, prefix):
        if type(texts) is not list or type(prefix) is not str or prefix not in self._prefixes:
            raise ValueError("Invalid Sentence Transformers text batch or prefix")
        if not all(_string(text).strip() for text in texts):
            raise ValueError("Sentence Transformers requires nonempty text")
        if not texts:
            return []
        try:
            tensor = self._model.encode(texts, device=self._device, prompt=self._prefixes[prefix],
                                        show_progress_bar=False, convert_to_tensor=True)
            if tensor.device.type != self._device:
                raise ValueError("Sentence Transformers embeddings left the selected device")
            rows = tensor.detach().cpu().tolist()
        except (AttributeError, OSError, RuntimeError, TypeError):
            raise ValueError("Sentence Transformers failed to encode the local text batch") from None
        if (type(rows) is not list or len(rows) != len(texts) or type(rows[0]) is not list or not rows[0]
                or any(type(row) is not list or len(row) != len(rows[0])
                       or any(type(value) not in (int, float) or not isfinite(value) for value in row) for row in rows)):
            raise ValueError("Sentence Transformers returned invalid embedding vectors")
        return rows


def create(config):
    """Load a reviewed local Sentence Transformers layout on the requested device."""
    if (type(config) is not dict or config.get("provider") != "sentence-transformers"
            or config.keys() - {"provider", "model", "device", "threshold", "options"}):
        raise ValueError("Invalid Sentence Transformers configuration")
    device = config.get("device", "cpu")
    if device not in ("cpu", "cuda"):
        raise ValueError("Sentence Transformers device must be cpu or cuda")
    options = config.get("options", {})
    if type(options) is not dict or options.keys() - _PREFIX_OPTIONS.values():
        raise ValueError("Unknown Sentence Transformers options")
    prefixes = {key: _string(options.get(name, "")) for key, name in _PREFIX_OPTIONS.items()}
    directory = _local_directory(config.get("model"))

    try:
        import torch
        from sentence_transformers import SentenceTransformer, __version__
    except (ImportError, OSError):
        raise ValueError("The Sentence Transformers provider requires a local optional installation") from None
    version = re.fullmatch(r"6\.(\d+)\.\d+(?:\+[A-Za-z0-9._-]+)?", __version__)
    if version is None or int(version[1]) < 3:
        raise ValueError("The Sentence Transformers provider requires version 6.3 or newer in the 6.x series")
    if device == "cuda" and not torch.cuda.is_available():
        raise ValueError("Sentence Transformers CUDA is unavailable")
    try:
        model = SentenceTransformer(str(directory), device=device, trust_remote_code=False, local_files_only=True,
                                    token=False, model_kwargs={"use_safetensors": True})
    except (OSError, RuntimeError, TypeError, ValueError):
        raise ValueError("Sentence Transformers could not load the local model on the selected device") from None
    if model.device.type != device:
        raise ValueError("Sentence Transformers did not load on the selected device")
    return _Encoder(model, device, prefixes)
