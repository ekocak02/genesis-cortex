# Private transfers

The trusted application owns the private directory, source reader, date and approval UI. Keep them in a separate process and security context from agents. An agent that can execute Python as the owner or modify the store can bypass application policy. Digests check consistency. They cannot authenticate people or detect rollback by an administrator. Use local POSIX storage with file locking and atomic rename in a trusted parent directory. Generations contain plaintext, including confidential metadata, votes and old versions. Keep all generations and backups private.

## Legacy inventory

Run `genesis-cortex transfer-inventory` with an owner-supplied JSON object on standard input. The Python equivalent is `genesis_cortex.transfer.transfer_inventory(data)`. Supply `markdown` with the old Cortex block, ISO `date`, `previews` as an array of arrays of 1–20 record IDs and `skipped` as an array of skipped group names. Use empty arrays for missing inventory. The report includes record, preview and skipped group counts, missing records, extra preview IDs and duplicated preview IDs. Skipped groups may contain any number of records. Every historical row remains a draft with unknown source and approval. Matching IDs alone cannot establish content equality. This offline owner report contains private identifiers and accepts no confirmation.

## One record at a time

Run `PYTHONPATH=. python3 examples/transfer.py` from the source tree for a disposable, interactive example. In an application, import `TransferStore` from `genesis_cortex.transfer`. Pass a new directory path or an existing transfer directory, plus these keyword arguments.

- `date` is the application's ISO recording date. Open a fresh handle when the date changes.
- `sources()` returns a fresh dictionary of authorized document IDs and full UTF-8 text strings. Missing IDs mean revoked or unknown. An explicit null value denotes a confirmed deletion. The callback must be read-only, independent of the ledger, and stable through publication. Coordinate external edits in the host. Only provide documents authorized in full.
- `authorize(preview)` shows the complete single-operation preview in the authenticated owner UI. Return `None` on refusal. Only after explicit acceptance return exactly `dict(binding=preview["binding"], approver=authenticated_user_id)`. Keep this callback and its identity source outside agent control. A binding is public to the reviewer and grants no authority by itself. Never echo a digest automatically. Reject unknown operations.

Each candidate carries `proposal` (a Cortex record with scope, without date), `source`, inclusive one-based `first` and `last` lines, `author`, `extractor`, `heading_date` and `text_date`. The host supplies or checks authorship, extraction and date evidence. The library computes the document revision and normalized-line quote digest. It cannot determine whether the proposed summary follows from the quote.

The host checks the proposed destination against its source permissions before preview. Use `proposal.scope` of `owner`, `shared` or `project:<id>`. Verify the exact scope in the owner UI. Changing it invalidates the binding. A project write grants no access to the source, store, other projects or worker records. The private inventory and lifecycle operations accept mixed scopes.

1. Call `preview(candidates)` for 1–20 rows. Review `draft` rows individually. A missing predecessor yields `blocked`. Dependencies validated against earlier drafts yield `pending` without a binding. Approve predecessors first, then preview dependents again, including across batches. A conflicting date requires correction. For an undated current record, explicitly set `review_today=True` and review again. Keep `question` and other unresolved drafts in the host's private review queue. Questions never enter the promise schedule.
2. Call `apply(candidate, draft["binding"])`. Each write rechecks the source, target generation and reviewed candidate, calls the owner UI separately and publishes one generation. Refresh all remaining drafts after each write. Replaying identical content returns zero additions without contacting the UI. Legacy Markdown `add` and `batch` cannot publish here.
3. `snapshot()` returns an owner-only copy including `markdown`, schema version, private mapping and derivatives. Source access and evidence must still hold for every live row. Pass only permitted content to search and configure audience, access and grants separately. Never send this snapshot or owner inventory to an untrusted agent.

## Manual reconciliation and retention

`compare(candidates)` takes a complete fresh extraction for the owner and returns counts. Omissions with a revised source count as deletions, omissions from identical sources count as conflicts. It distinguishes moved lines, changed quotes, revoked documents, unchanged quotes in revised documents, conflicts, forgotten IDs and additions. Partial extractions can give misleading counts. It writes nothing.

For unchanged record content with revised evidence, call `review(candidate)` then `rebind(candidate, preview["binding"])` for each record. Verify the displayed quote still supports the approved record. A changed proposal needs a new identity and, where applicable, a supersession. The snapshot stays closed while any live citation is stale. There is no automatic synchronization.

`attach(votes=..., vectors=...)` accepts owner derivatives by record ID. `forget(id)` asks for individual approval and removes an independent record, mapping and unshared derivatives from the active generation. Linked records require separate graph resolution. Forgotten IDs stay blocked on import. `restore(id)` verifies the old private generation, current evidence and graph, then requests separate approval. Forgetting is reversible and does not erase archives or external copies. Save the private directory as a whole to retain history. Standalone Markdown lacks the provenance ledger.

The first approval retains its `approver`, `binding` and `recorded_at`. After a citation update, `initial_evidence` preserves the original source coordinates and digests. The latest review has independent `reviewer`, `review_binding` and `reviewed_at` fields. Use current evidence for verification.

## Permanent loss of access

If a revoked source blocks a linked graph, suspend writers and keep the old store private. Do not temporarily grant access to rebuild it.

1. Call `clean = ledger.start_clean(new_path)` with a fresh directory outside the old store. The owner UI must explicitly approve the `start_clean` operation. The previous store stays untouched. Only forgotten-ID hashes transfer. No rows, approval receipts, mappings, votes, vectors or archive references are copied. Inherited exclusions cannot be restored in the new store.
2. Extract again from currently authorized sources. Exclude the revoked graph and every record depending on it. Use stable IDs. Never remove relationships or change IDs to bypass an exclusion. Review and approve each independent record separately in the new store.
3. Verify `clean.snapshot()` and update the application's store selection only after checking the resulting graph. Retire the old directory from active use. The two stores do not synchronize later forget operations.
