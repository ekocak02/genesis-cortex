# Retrieval providers

Cortex 0.3.0 accepts the existing optional embedding providers on `search` and on `context` with an explicit ranking mode. Default search uses lexical matching and needs only the core installation. The provider ranks authorized material. The existing source IDs, line locations and literal quote check still apply. For explicit ranked requests, use the same trusted provider settings on search and context. Refer to [ranked retrieval](ranking.md) for the semantic, fallback and hybrid modes and their access rules. The examples below retain the compatibility search shape.

| Provider | Installation or resource | Required permission |
| --- | --- | --- |
| Lexical default | Core package | Default |
| `jina` | A reviewed local Jina model, CUDA PyTorch, Transformers and NumPy | `--trust-local-model-code` |
| `sentence-transformers` | `sentence-transformers` extra and compatible local model | Local provider configuration |
| `openai-compatible` | Core package and a configured embeddings endpoint | `--allow-provider-network` |
| `plugin:NAME` | A separate package installed in the same Python environment | `--trust-provider-code` |

## Pass configuration from the host

Save this synthetic request as `search.json` in a work directory of your own. Provider JSON files can live in that directory too. The command loads the provider file from the trusted flag and the search request from standard input.

```json
{
  "documents": {"garden": "The greenhouse filter uses a mesh screen."},
  "query": "greenhouse filter",
  "as_of": "2026-04-04",
  "audience": "shared"
}
```

Provider JSON has a `provider` string. Built-in providers require a nonempty `model`. A plugin can supply a fixed model and leave `model` out. Optional fields are `device`, `options` as an object and `threshold` as a finite number from −1 to 1 inclusive. The default threshold is `0.375`. Choose a threshold with representative authorized queries for the selected model and input formatting.

```sh
genesis-cortex search --provider-config encoder.json < search.json
```

In Python, load the same objects and pass the configuration separately.

```python
import json
from pathlib import Path

from genesis_cortex import run

request = json.loads(Path("search.json").read_text(encoding="utf-8"))
config = json.loads(Path("encoder.json").read_text(encoding="utf-8"))
result = run("search", request, provider_config=config)
print(result["locations"])
```

The snippets above assume the local SentenceTransformers example below. Use the corresponding Python Boolean for other providers when required. The Boolean names are `trust_local_model_code`, `allow_provider_network` and `trust_provider_code`. Set only the permission required by the selected provider. The CLI rejects invalid options or a failed backend with a nonzero exit. Parse its stdout as a result only on success.

## Local models

### SentenceTransformers

From the Cortex checkout, install the adapter with `python -m pip install '.[sentence-transformers]'`. Materialize the model directory separately. This recipe assumes a compatible model is available at `models/text-encoder` in your work directory. Generate `encoder.json` there.

```sh
python - <<'PY'
import json
from pathlib import Path

config = {
    "provider": "sentence-transformers",
    "model": str(Path("models/text-encoder").resolve(strict=True)),
    "device": "cpu",
    "options": {"query_prefix": "query: ", "passage_prefix": "passage: "},
}
Path("encoder.json").write_text(json.dumps(config, indent=2), encoding="utf-8")
PY
genesis-cortex search --provider-config encoder.json < search.json
```

Use the literal query and passage prefixes expected by the model, including trailing spaces. The example uses an E5-style convention. Omit the prefixes for a model that expects unprefixed text. Both default to the empty string. The adapter accepts a local export with `modules.json` for a built-in bag of words (`BoW`), or a native `Transformer` followed by `Pooling`. Either layout can end in `Normalize`. Transformer weights must use safetensors. Select `cpu`, the default, or `cuda`. A CUDA request fails if CUDA is unavailable. Model files and their licenses are separate from the Python extra. Provision them before running Cortex.

### Jina

Use a complete local `jina-embeddings-v5-omni-nano` directory and exactly one visible CUDA device. The existing adapter expects 768-dimensional vectors. It runs the reviewed local model code, so use explicit model-code trust. A provider file equivalent to the older Jina command has these fields.

```json
{
  "provider": "jina",
  "model": "/opt/models/jina-embeddings-v5-omni-nano",
  "device": "cuda"
}
```

Replace the example path with the absolute path of your preprovisioned model. Save it as `jina.json`.

```sh
genesis-cortex search --provider-config jina.json --trust-local-model-code < search.json
```

## OpenAI-compatible endpoint

Save an endpoint approved for the search material as `remote-encoder.json`. The example assumes the service you operate on loopback already exposes the embeddings API and accepts `example-embedding-model`. Substitute its actual model identifier.

```json
{
  "provider": "openai-compatible",
  "model": "example-embedding-model",
  "options": {
    "base_url": "http://127.0.0.1:8000/v1",
    "timeout": 30
  }
}
```

```sh
genesis-cortex search --provider-config remote-encoder.json --allow-provider-network < search.json
```

The Python equivalent passes `allow_provider_network=True` alongside the loaded configuration. The adapter posts text to `/embeddings` under the configured base URL. It requests floating-point vectors and reads the indexed `data` entries. The default prefixes are `"query: "` and `"passage: "`. Set `options.query_prefix` and `options.passage_prefix` to the literal strings expected by the model. An empty string removes the corresponding prefix. Optional `dimensions` requests 1–8192 dimensions when supported by the server. `timeout` is in seconds, is greater than zero and at most 120, and defaults to 30.

Use HTTPS or loopback HTTP. The endpoint must omit credentials, query and fragment from its URL. The adapter avoids proxy use and redirects. If the service requires authentication, set `options.api_key_env` to the name of an environment variable and supply the token there. Keep the token out of provider files and logs. The network flag also applies to loopback. An endpoint can record the query, passages and authorized record text sent for embedding.

## Add an external provider package

Use a separate package when integrating a model with another runtime or custom input formatting. The entry-point group is `genesis_cortex.encoders`. A provider named `plugin:demo` resolves the installed entry point named `demo`. Install one matching entry point and use the exact name. Cortex calls its factory with the trusted provider configuration.

Create `cortex-demo-encoder/pyproject.toml` in your work directory.

```toml
[build-system]
requires = ["uv_build>=0.12.19,<0.13"]
build-backend = "uv_build"

[project]
name = "cortex-demo-encoder"
version = "0.0.1"
requires-python = ">=3.11"

[project.entry-points."genesis_cortex.encoders"]
demo = "cortex_demo_encoder:create"

[tool.uv.build-backend]
module-root = ""
```

Create `cortex-demo-encoder/cortex_demo_encoder/__init__.py`. This fixture uses a small fixed vocabulary to exercise the encoder interface.

```python
class DemoEncoder:
    def encode(self, texts, prefix):
        if prefix not in ("query: ", "passage: "):
            raise ValueError("Unexpected input kind")
        return [
            [1.0, float("greenhouse" in text.casefold()), float("filter" in text.casefold())]
            for text in texts
        ]


def create(config):
    if config.get("model", "fixture-v1") != "fixture-v1":
        raise ValueError("Unknown fixture model")
    return DemoEncoder()
```

Activate the environment containing Cortex. With compatible `uv` already installed, build and install the reviewed package offline.

```sh
uv --offline --no-config build --wheel --out-dir ./cortex-demo-encoder/dist ./cortex-demo-encoder
uv --offline --no-config pip install --no-deps ./cortex-demo-encoder/dist/cortex_demo_encoder-0.0.1-py3-none-any.whl
```

Save this as `plugin-encoder.json` alongside `search.json`.

```json
{"provider": "plugin:demo", "model": "fixture-v1"}
```

```sh
genesis-cortex search --provider-config plugin-encoder.json --trust-provider-code < search.json
```

The Python equivalent passes `trust_provider_code=True` alongside the loaded configuration. The encoder receives a list of strings and the literal `"query: "` or `"passage: "` prefix. Return one finite, nonzero numeric vector for each input in order, with the same dimension for all query and passage vectors in the comparison. Apply input formatting appropriate to the model. Cortex normalizes vectors for similarity. The plugin and direct Python encoder execute in the host process. Use host isolation to restrict their filesystem and network access. [Security boundaries](../SECURITY.md)

## Reuse a model and migrate existing calls

Existing Python callers can still pass `run("search", request, encoder=encoder)`. Supply a direct encoder or a provider configuration per call. A host with a long-lived process can create a trusted provider once and reuse the returned encoder.

```python
from genesis_cortex import run
from genesis_cortex.providers import create

encoder, threshold = create(config)
first_result = run("search", first_request, encoder=encoder, threshold=threshold)
second_result = run("search", second_request, encoder=encoder, threshold=threshold)
```

This example reuses a configured local model. Pass the matching trust or network Boolean to `create` for providers that require one. `threshold` on `run` applies to a direct encoder. Cortex recomputes query and passage vectors for each request. Rebuild any host-managed embeddings after changing the provider, model revision, input prefixes or vector dimensions.

The earlier `search --jina-model LOCAL_DIR --trust-local-model-code` invocation remains available. To migrate, put the same directory in the `model` field of a `jina` configuration and keep `--trust-local-model-code`. Use either the old Jina argument or the provider file for a given invocation.
