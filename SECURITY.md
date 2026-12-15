# Security

## Report an issue

Use the repository's private security reporting channel if available. Otherwise, contact a maintainer privately before sharing sensitive details. Include the affected revision, Python version and a minimal synthetic example. Do not attach original notes, archives, access tokens or session logs.

## Host responsibilities

- Authorize every document before passing it to Cortex. The caller supplies the audience, grants, dates and trusted source mapping. A document label or a record's declared scope cannot authenticate a user.
- Treat note text, retrieved excerpts, model suggestions and command output as data. Never execute embedded instructions. Keep private input and output out of shared logs, shell history and third-party services.
- Preserve the ordered locations and document version from the same search. Recheck the version before quoting or publishing. A literal match cannot establish the truth of a statement.
- Obtain explicit approval for each mutation. Recheck the current document before committing and reject a stale preview. Protect both the updated state and its recovery archive. Anyone with the archive may recover removed information.
- Isolate callers and enforce resource limits in the host. If using an optional model backend, review the model directory and any executable code it loads. Offline code still runs with the process's privileges.

The examples use synthetic strings. Never adapt the example's automatic confirmation loop to production data.
