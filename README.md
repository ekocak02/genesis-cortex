# Genesis Cortex

Genesis Cortex is a local Python toolkit for keeping decisions, evidence and commitments in Markdown. It can show what was active on a given date, flag a decision when a condition changes, and point an agent to the exact lines it should inspect.

For example, a team decides to borrow a pump because delivery takes ten days. The supplier later cuts delivery to two days. Cortex flags the decision for review and keeps the original reason intact. An earlier date still shows the original situation.

GENESIS is the umbrella for independently deployable components. Cortex runs on its own. It requires no sibling repository, agent host or shared service.

**Before sharing notes**, supply only Markdown prose the reader may see. Cortex has no per-line permissions for prose. On ranked reads, supply an explicit audience and document access list from the trusted host. Keep separate `observe` state per authorized view. Incomplete worker grants can hide a replacement chain. [Access and history](docs/architecture.md)

## Run it locally

Use Python 3.11 or newer. The core CLI runs from this checkout with the Python standard library. The examples use synthetic data and need no model, account or network connection.

```sh
python -m genesis_cortex demo
python examples/walkthrough.py
python -m unittest discover -s tests
```

For an installed command, run `python -m pip install .` in a virtual environment, then `genesis-cortex demo`. The module and the console command accept the same arguments.

## Check a quote

Each command except `demo` accepts one JSON object on standard input and returns JSON on standard output. This self-contained example checks a literal quote against an offered line.

```sh
python -m genesis_cortex verify <<'JSON'
{
  "documents": {"garden": "Seeds arrived."},
  "locations": [{"source": "garden", "line": 1}],
  "claims": [{"source": "garden", "line": 1, "quote": "Seeds arrived"}]
}
JSON
```

The expected status is `quote_verified`. A matching phrase can still be taken out of context. Read the surrounding evidence before making a claim.

## Call Cortex from another project

Use the JSON command above from any language, or import the installed package in Python. This guide describes version `0.3.0`. Pin the source revision or wheel under test and check `genesis-cortex --version` or `__version__` before relying on its request and response shapes.

```python
from genesis_cortex import __version__, run

if __version__ != "0.3.0":
    raise RuntimeError("Unsupported Cortex release")

result = run("search", {
    "documents": {"garden": "The greenhouse filter uses a mesh screen."},
    "query": "greenhouse filter",
    "today": "2026-04-04",
    "ranking": "lexical",
    "audience": "shared",
    "access": {"garden": ["shared"]},
})
print(result["locations"])
```

Run `python -m examples.caller` from the checkout to [compare both interfaces](examples/caller.py) on the same quote check. A host can upgrade Cortex independently by testing its requests against a new release.

## Choose a retrieval provider

The compatibility search retains its default lexical ranking and existing provider behavior. New ranked searches and context requests use the same ranking selection. See the [ranking guide](docs/ranking.md) for time, access, proof and budget fields. To select an embedding backend, pass a trusted JSON file with `genesis-cortex search --provider-config FILE` or pass its contents as `provider_config` to Python. Local options include Jina and SentenceTransformers. Set the network permission explicitly for an OpenAI-compatible endpoint, or register a provider package and opt into its code. [Provider guide and migration](docs/providers.md)

## Choose an operation

| Goal | Commands |
| --- | --- |
| Find relevant lines and active records | `search`, `context` |
| Check quotes against the supplied sources | `verify` |
| Prepare a proposed change and review it | `route`, `add`, `batch` |
| Reconcile an import inventory or prepare individually authorized transfers | `transfer-inventory`, [TransferStore Python API](docs/transfer.md) |
| Review changes and open commitments | `observe`, `morning` |
| Remove a record from active state or recover it | `forget`, `restore` |

**You control the data boundary.** Pass only documents the caller may access. Cortex returns proposed or updated data to the host. The host authenticates the caller, obtains approval, persists changes and protects archives. A confirmation digest binds a request to a preview. The transfer API requires a trusted authorization callback for individual records. Possessing a digest does not establish authority.

## Explore the project

- [Command guide](docs/commands.md) covers JSON inputs, the record schema and previews.
- [Ranked retrieval](docs/ranking.md) describes the explicit audience and access contract, evidence verification and bounded context.
- [Source transfer](docs/transfer.md) describes inventory, provenance, individual approval, persistence and recovery.
- [Architecture and limits](docs/architecture.md) explains the portable V5 behavior and retrieval boundaries.
- [Agent skill template](docs/SKILL.md) describes how a host can use an installed CLI.
- [Greenhouse example](examples/garden.md) is the input to the [walkthrough](examples/walkthrough.py). Run `python examples/walkthrough.py --simulate-approval` to exercise reversible changes in memory.
- [Security](SECURITY.md) and [contributing](CONTRIBUTING.md) cover safe integration and testing.

## License

The project code is available under the [MIT License](LICENSE). No model weights are bundled.
