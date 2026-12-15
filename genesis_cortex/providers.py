"""Validate trusted encoder selection and load only the selected provider."""

from importlib import metadata
from math import isfinite
import re


_FIELDS = {"provider", "model", "device", "threshold", "options"}
_BUILT_INS = {"jina", "sentence-transformers", "openai-compatible"}
_ENTRY_POINT_GROUP = "genesis_cortex.encoders"
_PLUGIN = re.compile(r"plugin:([A-Za-z0-9][A-Za-z0-9_.-]{0,127})")
DEFAULT_THRESHOLD = 0.375


def _name(value):
    return type(value) is str and bool(value.strip()) and "\x00" not in value


def _json_value(value):
    if type(value) is dict:
        if not all(type(key) is str for key in value):
            raise ValueError("Encoder option keys must be strings")
        return {_json_value(key): _json_value(item) for key, item in value.items()}
    if type(value) is list:
        return [_json_value(item) for item in value]
    if type(value) is str:
        value.encode("utf-8")
        return value
    if value is None or type(value) in (int, bool) or (type(value) is float and isfinite(value)):
        return value
    raise ValueError("Encoder options must be JSON values")


def validate_threshold(threshold):
    if type(threshold) not in (int, float) or not -1 <= threshold <= 1:
        raise ValueError("Encoder threshold must be a number from -1 to 1")
    return threshold


def _validate(config):
    if type(config) is not dict or not config.keys() <= _FIELDS or not _name(config.get("provider")):
        raise ValueError("Invalid encoder configuration")
    name = config["provider"]
    plugin = _PLUGIN.fullmatch(name)
    if name not in _BUILT_INS and not plugin:
        raise ValueError("Unknown encoder provider")
    if (not plugin or "model" in config) and not _name(config.get("model")):
        raise ValueError("An encoder model is required")
    if "device" in config and not _name(config["device"]):
        raise ValueError("Invalid encoder device")
    if "threshold" in config:
        validate_threshold(config["threshold"])
    if "options" in config and type(config["options"]) is not dict:
        raise ValueError("Encoder options must be an object")
    try:
        return _json_value(config), plugin
    except RecursionError:
        raise ValueError("Encoder options are nested too deeply") from None


def create(config, *, trust_provider_code=False, allow_provider_network=False, trust_local_model_code=False):
    """Return a reusable encoder and its threshold from trusted configuration."""
    config, plugin = _validate(config)
    name = config["provider"]
    permissions = (trust_provider_code, allow_provider_network, trust_local_model_code)
    required = (bool(plugin), name == "openai-compatible", name == "jina")
    if not all(type(flag) is bool for flag in permissions) or permissions != required:
        raise ValueError("Encoder provider permissions do not match the selected provider")
    threshold = config.get("threshold", DEFAULT_THRESHOLD)
    if name == "jina":
        if config.get("device", "cuda") not in {"cuda", "cuda:0"} or config.get("options"):
            raise ValueError("Jina requires CUDA and accepts no provider options")
        from .jina import GPUEncoder
        encoder = GPUEncoder(config["model"], trust_local_code=True)
    elif name == "sentence-transformers":
        from .sentence import create as create_sentence
        encoder = create_sentence(config)
    elif name == "openai-compatible":
        from .openai_compatible import create as create_openai_compatible
        encoder = create_openai_compatible(config)
    else:
        matches = [entry for entry in metadata.entry_points(group=_ENTRY_POINT_GROUP) if entry.name == plugin[1]]
        if len(matches) != 1:
            raise ValueError("Expected exactly one encoder entry point")
        factory = matches[0].load()
        if not callable(factory):
            raise ValueError("Encoder entry point must be a factory")
        encoder = factory(config)
    if not callable(getattr(encoder, "encode", None)):
        raise ValueError("Encoder must provide an encode method")
    return encoder, threshold
