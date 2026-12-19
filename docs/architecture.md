# Architecture and limits

Cortex is a standalone GENESIS component. A host can run it as a short-lived process or import `run` in Python. Both paths dispatch the same command on caller-supplied data. V5 identifies the design implemented here. This guide describes package and CLI version `0.3.0`. Individual fields named `version` describe their own data formats. Check the package version separately and test upgrades with [the example caller](../examples/caller.py).

## From records to review

1. **Authorize the input.** The host chooses document IDs, content, dates, audience and grants. Ranked retrieval requires an explicit access list of allowed audiences per source. Ordinary Markdown has no per-line permissions. Only supply prose authorized for the intended reader. Use a trusted clock and preserve the original line numbering.
2. **Resolve structured history.** Cortex reads JSON records from fenced blocks. A dated view accounts for scope, supersession, validity dates and completed promises. A hypothesis stays tentative. When a decision's `revisit` condition changes, an alert points to the change. The decision remains available for human review.
3. **Find evidence.** Search ranks prose and active structured records separately. It returns up to 40 source lines within 5,000 characters and up to three cards. Decisions get the first card slots. Matching facts, observations and promises can fill the rest. Both sources and cards can appear together.
4. **Check claims.** A location identifies an offered line. The host retrieves the text from the same snapshot. `verify` checks literal substrings on offered lines. A match can omit a negation or a condition. Human or application review must still assess meaning and freshness.

`owner` can view all record scopes. `shared` sees shared records. `project:p` also sees project p. `worker:p` needs explicit record IDs in `grants` within those shared and project scopes. An incomplete grant across a replacement chain can hide the chain. The search path filters records before passing active card text to an encoder. The compatibility search date constrains records only. Ranked historical requests require a declared dated copy to include ordinary prose. [Ranked retrieval](ranking.md) describes the shared ranking and evidence contracts.

## Optional semantic search

Compatibility search uses lexical matching by default. Ranked search and context accept a selected lexical, trigram, semantic, fallback or hybrid mode. Optional providers embed the query, passages and authorized active record candidates. Cortex builds the semantic index in memory for the request and normalizes vectors for comparison. The public encoder protocol uses the prefixes `"query: "` and `"passage: "`. Compatibility card ranking falls back to lexical matching when semantic selection for that group is empty. The new ranking modes make the intended fallback explicit. If a selected provider fails, handle the search failure before deciding whether to issue a separate lexical request.

A provider and model define their embedding space. If a host keeps its own embeddings, bind them to the exact model revision, provider, input formatting and dimensions. Rebuild them when any of these change. The lifecycle store's opaque derived vectors are managed alongside record state. Search builds its own vectors from the documents supplied for the request.

Local model files are provisioned separately. The operator controls provider configuration, local code permission, plugin code permission and remote inference permission. Those choices stay outside source documents. [Provider setup, external plugin example and migration](providers.md)

## State and persistence

JSON commands return data to the caller. The new transfer store is a separate Python integration for trusted hosts to retain provenance and publish verified generations together after record-specific authorization. [Source transfer](transfer.md) A host that stores changes should authenticate the reviewer, bind the approval to the target document and revision, and commit only if that revision still matches. A digest detects changes to bound inputs. It cannot distinguish two identical documents or prove who approved a change.

Keep separate `observe` state for each authorized view. A `night` report is a value returned on request. `morning` summarizes current signals and limits older reports to historical counts. The package starts no background jobs.

`forget` removes a record from the returned active state and updates derived data. The archive includes the prior state in `archive.before`, including sensitive content. The host controls backups, audit logs and retention. The optional temporary generation store exercises file locking and atomic publication on POSIX systems. Its directory is disposable. The regular JSON commands leave persistent storage to the host.

See [command shapes](commands.md) and [security guidance](../SECURITY.md).
