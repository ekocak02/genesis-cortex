# Command guide for 0.3.0

Use `genesis-cortex COMMAND` or `python -m genesis_cortex COMMAND`. Send one UTF-8 JSON object on stdin, up to 64 MiB. Duplicate keys and non-finite numbers are invalid. Parse stdout only on exit code 0. Exit code 2 indicates command syntax errors and 1 indicates a rejected request or failed operation. `demo` takes no input and uses synthetic data.

The equivalent Python entry point is `genesis_cortex.run(command, data, ...)`. It returns a dictionary. Pass JSON-compatible values and handle `ValueError` for invalid requests. Use `confirm` with a write preview. The `search` command and ranked `context` also accept `--provider-config FILE`, or `provider_config` in Python. The configuration and permission flags are separate from the request JSON. Existing callers can still pass a Python `encoder` or use the Jina CLI options. [Provider configuration](providers.md) · [Python and CLI example](../examples/caller.py)

## Write a note

Use one exact fenced block and one JSON object per record. Ordinary prose can appear outside the block.

````markdown
```cortex
{"id":"check","kind":"promise","text":"Inspect the filter.","scope":"shared","date":"2026-04-03","due":"2026-04-04"}
```
````

- Require `id`, `kind`, `text`, `scope` and `date`. Use unique ASCII IDs with letters, digits, underscores or hyphens. Dates use `YYYY-MM-DD`. The caller supplies the source ID separately.
- Kinds are `decision`, `fact`, `observation`, `promise` and `hypothesis`. Write scopes are `owner`, `shared` and `project:<id>`. Use the exact project name from the read audience, for example `project:garden`. The name must be nonempty and contain no whitespace, colon or NUL. A `worker:<id>` audience cannot be a write scope.
- Optional strings include `reason`, `topic` and `outcome`. Use `alternatives` for a list of strings, `until` and `due` for dates, and `done` for a boolean.
- `supersedes` names a predecessor. `links`, `conflicts` and `revisit` are lists of record IDs. The [garden note](../examples/garden.md) demonstrates a decision tied to a changing fact.

## Read and verify

Version 0.3.0 adds the explicit ranked request path for both `search` and `context`. It requires `today`, `ranking`, `audience` and source `access`, alongside documents and query. An optional `as_of` requests a past view. The host supplies the source access list; historical prose requires a dated source version. Use the [ranking guide](ranking.md) for the complete input and verification contracts.

The following table and optional search controls describe the compatibility request shapes without `ranking`.

Supply `documents` as an object mapping logical source IDs such as `garden` to Markdown strings. Use short, stable names without directory paths. Supply authorized prose only. For the first four commands, set `audience` explicitly when the default `owner` is inappropriate. Workers need explicit record `grants`.

| Command | Other inputs | Result |
| --- | --- | --- |
| `search` | `query`, `as_of` | `action` is `inspect_sources` or `no_evidence`. Each location has `source`, one-based `line`, `source_rank` and `card_rank`. An absent rank is null. When selection encounters a ranked passage containing a physical line over 5,000 characters (including its line ending), `first_oversized_source` identifies the first such skipped line by `source` and one-based `line`. This diagnostic can accompany either action. Never pass the skipped line as evidence. |
| `context` | `query`, `today`, optional `as_of` | Inspect `cards`, `candidates`, `warnings` and `status`. A skipped oversized line triggers `source-line-too-long` and `review`. Historical requests exclude current prose candidates. |
| `observe` | `today`, optional `previous` | Returns `state`, change `events` and a `night` report. Supply the prior `state` as `previous` for the next comparison. |
| `morning` | `today`, `night` from observe | Returns `status`, `text`, `shown` and `unmatched`. Keep the same audience and grants across calls. |
| `verify` | `locations` from search, `claims` with `source`, `line` and `quote` | Check `status` for `quote_verified`, `review` or `no_evidence`. Use the same document snapshot for both calls. |

### Optional search controls

For an owner search, set `pin_snapshot` to true and keep the returned `snapshot_sha256` with the original locations in the trusted host. Pass both to `verify`. A missing result field should stop a pinned workflow.

```python
from genesis_cortex import run

docs = {"memo": "Price 41"}
found = run("search", dict(documents=docs, query="price", as_of="2026-12-15",
                           pin_snapshot=True, max_document_chars=100000, max_encoder_texts=0))
result = run("verify", dict(documents=docs, locations=found["locations"],
                            snapshot_sha256=found["snapshot_sha256"],
                            claims=[dict(source="memo", line=1, quote="41")]))
```

The digest covers all source names and exact strings including line endings, serialized as UTF-8 JSON with sorted keys, compact separators and `ensure_ascii=False`. A malformed or mismatched pin returns `review` with no locations. Without the field, verification only checks literal quotes at supplied locations. The digest does not authenticate the request, date, audience or locations. Keep it private. Filtered searches reject pinning to avoid exposing changes to hidden records. For those searches the host must retain the same immutable input.

Both search limits accept nonnegative integers. `max_document_chars` bounds the sum of document body lengths before Markdown scanning. `max_encoder_texts` reserves every passage and eligible card plus one query for each nonempty group of prose, decisions and other eligible cards. This includes the last group even if ranking might skip it. Lexical search uses zero encoder inputs. Exceeding either limit rejects the request before encoding. Neither limit measures tokens, transport retries or the size of JSON before parsing.

### Branching history

When `context` reports `review` with `invalid-records` and `multiple-successors`, all decision cards are withheld. Check for records naming the same predecessor in `supersedes`, including successors after the requested date. Review the authorized source history before correcting any records. The worker view may exclude future or ungranted records and cannot establish that the full graph is valid.

## Preview and confirm

The host chooses the exact Markdown document, date and scope. `route` takes `markdown`, `date`, `scope`, `event` and a `candidate` with `id` and `text`. An event of `measurement`, `verification`, `commitment` or `declaration` selects an observation, fact, promise or decision respectively. A declaration requires `reason`. A commitment may include `due`. Review `target` and `draft`. Pass the returned `add` object directly to `add`.

| Command | Request | Result after confirmation |
| --- | --- | --- |
| `add` | `markdown`, `proposal`, `scope`, `date`, `origin` (`user` or `agent`) | Updated `markdown` |
| `batch` | `markdown`, `candidates` (1–20 objects with `proposal`, `scope`, `date`), `selected` (distinct one-based indexes) | Updated `markdown` for the selected drafts |
| `forget` | `markdown`, `date`, `id` or an existing `state` and `id` | Reduced `state` and private `archive`. The complete prior state remains in `archive.before` for recovery. |
| `restore` | Matching `state` and `archive` from forget | The restored state itself |

For a project write, set the trusted top-level `scope` to `project:garden` in `route` or `add`, or use that scope on each applicable batch candidate. A candidate's own scope hint cannot override the route. An explicit proposal scope must match the selected scope. Changing projects requires a new preview. Project records can refer to shared records or their own project. They can replace only records in the same project. Shared writes cannot refer to project records.

Keep write inputs, results, lifecycle state and archives private to the trusted host. They include the full document across scopes. Use audience-aware reads to share results, and authorize ordinary prose separately. Python callers parsing full mixed notes with `notes.parse`, `notes.parse_numbered` or `notes.request` must opt in with `allow_projects=True`.

First omit confirmation. Inspect the draft or preview and its `approval`. Agent drafts show a hypothesis until confirmation applies the proposed target kind. An empty batch selection has no approval. Forget rejects the last record and records with relationships. Restore requires the matching reduced state.

After independent approval, repeat the same command with the same input and `--confirm SHA256` or Python `confirm=digest`. Use the returned 64-character lowercase digest. Check that the host still has the reviewed revision before publishing. Keep a returned lifecycle state intact, including its derived fields. Rebuilding from Markdown alone loses attached metadata.

## Source transfer

The JSON command `transfer-inventory` reconciles a caller-supplied legacy Markdown inventory, preview IDs and skipped group IDs. It does not publish a transfer. Use the [source transfer API guide](transfer.md) for the trusted host's file-backed workflow, provenance, record-specific authorization and recovery. The legacy preview commands remain available for their existing callers.
