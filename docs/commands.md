# Command guide for 0.2.0

Use `genesis-cortex COMMAND` or `python -m genesis_cortex COMMAND`. Send one UTF-8 JSON object on stdin, up to 64 MiB. Duplicate keys and non-finite numbers are invalid. Parse stdout only on exit code 0. Exit code 2 indicates command syntax errors and 1 indicates a rejected request or failed operation. `demo` takes no input and uses synthetic data.

The equivalent Python entry point is `genesis_cortex.run(command, data, ...)`. It returns a dictionary. Pass JSON-compatible values and handle `ValueError` for invalid requests. Use `confirm` with a write preview. The `search` command also accepts `--provider-config FILE`, or `provider_config` in Python. The configuration and permission flags are separate from the request JSON. Existing callers can still pass a Python `encoder` or use the Jina CLI options. [Provider configuration](providers.md) · [Python and CLI example](../examples/caller.py)

## Write a note

Use one exact fenced block and one JSON object per record. Ordinary prose can appear outside the block.

````markdown
```cortex
{"id":"check","kind":"promise","text":"Inspect the filter.","scope":"shared","date":"2026-04-03","due":"2026-04-04"}
```
````

- Require `id`, `kind`, `text`, `scope` and `date`. Use unique ASCII IDs with letters, digits, underscores or hyphens. Dates use `YYYY-MM-DD`. The caller supplies the source ID separately.
- Kinds are `decision`, `fact`, `observation`, `promise` and `hypothesis`. Write operations accept `owner` and `shared` scopes. Audience-aware reads also support `project:<id>`.
- Optional strings include `reason`, `topic` and `outcome`. Use `alternatives` for a list of strings, `until` and `due` for dates, and `done` for a boolean.
- `supersedes` names a predecessor. `links`, `conflicts` and `revisit` are lists of record IDs. The [garden note](../examples/garden.md) demonstrates a decision tied to a changing fact.

## Read and verify

Supply `documents` as an object mapping logical source IDs such as `garden` to Markdown strings. Use short, stable names without directory paths. Supply authorized prose only. For the first four commands, set `audience` explicitly when the default `owner` is inappropriate. Workers need explicit record `grants`.

| Command | Other inputs | Result |
| --- | --- | --- |
| `search` | `query`, `as_of` | `action` is `inspect_sources` or `no_evidence`. Each location has `source`, one-based `line`, `source_rank` and `card_rank`. An absent rank is null. When selection encounters a ranked passage containing a physical line over 5,000 characters (including its line ending), `first_oversized_source` identifies the first such skipped line by `source` and one-based `line`. This diagnostic can accompany either action. Only pass `locations` to `verify`. |
| `context` | `query`, `today`, optional `as_of` | Inspect `cards`, `candidates`, `warnings` and `status`. A skipped oversized line triggers `source-line-too-long` and `review`. Historical requests exclude current prose candidates. |
| `observe` | `today`, optional `previous` | Returns `state`, change `events` and a `night` report. Supply the prior `state` as `previous` for the next comparison. |
| `morning` | `today`, `night` from observe | Returns `status`, `text`, `shown` and `unmatched`. Keep the same audience and grants across calls. |
| `verify` | `locations` from search, `claims` with `source`, `line` and `quote` | Check `status` for `quote_verified`, `review` or `no_evidence`. Use the same document snapshot for both calls. |

## Preview and confirm

The host chooses the exact Markdown document, date and scope. `route` takes `markdown`, `date`, `scope`, `event` and a `candidate` with `id` and `text`. An event of `measurement`, `verification`, `commitment` or `declaration` selects an observation, fact, promise or decision respectively. A declaration requires `reason`. A commitment may include `due`. Review `target` and `draft`. Pass the returned `add` object directly to `add`.

| Command | Request | Result after confirmation |
| --- | --- | --- |
| `add` | `markdown`, `proposal`, `scope`, `date`, `origin` (`user` or `agent`) | Updated `markdown` |
| `batch` | `markdown`, `candidates` (1–20 objects with `proposal`, `scope`, `date`), `selected` (distinct one-based indexes) | Updated `markdown` for the selected drafts |
| `forget` | `markdown`, `date`, `id` or an existing `state` and `id` | Reduced `state` and private `archive`. The complete prior state remains in `archive.before` for recovery. |
| `restore` | Matching `state` and `archive` from forget | The restored state itself |

First omit confirmation. Inspect the draft or preview and its `approval`. Agent drafts show a hypothesis until confirmation applies the proposed target kind. An empty batch selection has no approval. Forget rejects the last record and records with relationships. Restore requires the matching reduced state.

After independent approval, repeat the same command with the same input and `--confirm SHA256` or Python `confirm=digest`. Use the returned 64-character lowercase digest. Check that the host still has the reviewed revision before publishing. Keep a returned lifecycle state intact, including its derived fields. Rebuilding from Markdown alone loses attached metadata.
