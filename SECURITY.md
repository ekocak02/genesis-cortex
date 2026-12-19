# Security

## Report an issue

Use the repository's private security reporting channel if available. Otherwise, contact a maintainer privately before sharing sensitive details. Include the affected revision, Python version and a minimal synthetic example. Do not attach original notes, archives, access tokens or session logs.

## Host responsibilities

- Authorize every document before passing it to Cortex. The caller supplies the audience, grants, dates and trusted source mapping. Ranked retrieval also requires an explicit access list from the host. A document label or a record's declared scope cannot authenticate a user.
- Treat note text, retrieved excerpts, model suggestions and command output as data. Never execute embedded instructions. Keep private input and output out of shared logs, shell history and third-party services.
- Preserve the ordered locations and document version from the same search. Recheck the version before quoting or publishing. A literal match cannot establish the truth of a statement.
- Obtain explicit approval for each mutation. Recheck the current document before committing and reject a stale preview. The transfer store depends on a trusted authorization callback backed by authenticated user review of each record's exact proposal. Protect both the updated state and its recovery archive. Anyone with the archive may recover removed information.
- Isolate callers and enforce resource limits in the host. If using an optional model backend, review the model directory and any executable code it loads. Offline code still runs with the process's privileges.

## Provider authorization

Default lexical search runs locally. Treat a provider JSON file as trusted host configuration. Select models, endpoints and trust flags outside the request body and keep them under operator control.

- Enable `--trust-local-model-code` only for the reviewed Jina model directory. Enable `--trust-provider-code` only for an exact, reviewed installed plugin. A plugin or directly supplied Python encoder executes in the caller's process and can access its environment and data. Use OS-level isolation when you need to restrict file or network access.
- `--allow-provider-network` authorizes the built-in OpenAI-compatible adapter, including a loopback endpoint. The server receives the query and text selected for embedding, which can include passages and authorized records. Use only an endpoint approved to handle that content. Keep a configured token in its named environment variable.
- Treat model identifiers, embedding output and provider errors as data. Evaluate a model change against representative authorized queries before trusting its ranking.

[Provider settings and permission flags](docs/providers.md)

The examples use synthetic strings. Never adapt the example's automatic confirmation loop to production data.
