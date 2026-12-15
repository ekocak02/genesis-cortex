# Architecture and limits

Cortex is a standalone GENESIS component. A host can run it as a short-lived process or import `run` in Python. Both paths dispatch the same command on caller-supplied data. V5 identifies the design implemented here. The package and CLI release is `0.1.0`. Individual fields named `version` describe their own data formats. Check the release separately and test upgrades with [the example caller](../examples/caller.py).

## From records to review

1. **Authorize the input.** The host chooses document IDs, content, dates, audience and grants. Ordinary Markdown has no per-line permissions. Only supply prose authorized for the intended reader. Use a trusted clock and preserve the original line numbering.
2. **Resolve structured history.** Cortex reads JSON records from fenced blocks. A dated view accounts for scope, supersession, validity dates and completed promises. A hypothesis stays tentative. When a decision's `revisit` condition changes, an alert points to the change. The decision remains available for human review.
3. **Find evidence.** Search ranks prose and active structured records separately. It returns up to 40 source lines within 5,000 characters and up to three cards. Decisions get the first card slots. Matching facts, observations and promises can fill the rest. Both sources and cards can appear together.
4. **Check claims.** A location identifies an offered line. The host retrieves the text from the same snapshot. `verify` checks literal substrings on offered lines. A match can omit a negation or a condition. Human or application review must still assess meaning and freshness.

`owner` can view all record scopes. `shared` sees shared records. `project:p` also sees project p. `worker:p` needs explicit record IDs in `grants` within those shared and project scopes. An incomplete grant across a replacement chain can hide the chain. The search path filters records before passing active card text to an encoder. A historical date constrains records only. Use a historical copy for historical prose.

## Optional semantic search

Default search uses lexical matching. Python callers may supply `run("search", data, encoder=encoder)`. An encoder implements `encode(texts, prefix)` and returns one numeric vector per string. Prefixes are `"query: "` and `"passage: "`. Card ranking falls back to lexical matching when semantic selection for that group is empty.

The optional CLI adapter requires exactly one visible CUDA device, CUDA PyTorch, Transformers, NumPy and a complete, trusted local `jina-embeddings-v5-omni-nano` model directory. Supply both `--jina-model LOCAL_DIR` and `--trust-local-model-code` to `search`. Review model code first. It can run Python and see the input it encodes. The adapter expects 768-dimensional embeddings. Cortex ships no model. Review the separate terms for the model and its dependencies before use.

With the dependencies already installed and `MODEL_DIR` set to the reviewed local directory, run this offline search.

```sh
HF_HUB_OFFLINE=1 genesis-cortex search --jina-model "$MODEL_DIR" --trust-local-model-code <<'JSON'
{"documents":{"garden":"The greenhouse filter uses a mesh screen."},"query":"greenhouse filter","as_of":"2026-04-04","audience":"shared"}
JSON
```

This setting puts the model hub client in offline mode. Use host-level isolation if you need to prevent all network access by local code.

## State and persistence

Commands return data to the caller. A host that stores changes should authenticate the reviewer, bind the approval to the target document and revision, and commit only if that revision still matches. A digest detects changes to bound inputs. It cannot distinguish two identical documents or prove who approved a change.

Keep separate `observe` state for each authorized view. A `night` report is a value returned on request. `morning` summarizes current signals and limits older reports to historical counts. The package starts no background jobs.

`forget` removes a record from the returned active state and updates derived data. The archive includes the prior state in `archive.before`, including sensitive content. The host controls backups, audit logs and retention. The optional temporary generation store exercises file locking and atomic publication on POSIX systems. Its directory is disposable. The regular JSON commands leave persistent storage to the host.

See [command shapes](commands.md) and [security guidance](../SECURITY.md).
