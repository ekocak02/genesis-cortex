# Ranked retrieval

Use the same request for `search` and `context`. The application supplies the date, audience, permissions and complete authorized chains. Keep the original search result in trusted application memory. Refresh the request from trusted sources before checking quotes.

```python
from genesis_cortex import run

request = dict(
    documents={"garden": "Sulama pompası 2 kg.\n"},
    query="Sulama pompalarını nasıl seçiyoruz?",
    today="2026-01-04",
    ranking="lexical",
    audience="project:garden",
    access={"garden": ["project:garden"]},
)
result = run("search", request)
context = run("context", request)
claims = [dict(source="garden", line=1, quote="2 kg")]
assert run("verify", dict(request=request, result=result, claims=claims))["status"] == "quote_verified"
```

Omitting `ranking` selects the 0.2 compatibility API, including the owner default and exact context matching. The ranked API requires all six fields above. The package version and record schema evolve independently.

## Trust and time

- `access` maps each logical source to an explicit list of audiences. Missing entries and empty lists deny access, including to `owner`. Every audience requires an exact match. This authorizes all ordinary prose in that document. Supply only sanitized source copies with safe names, line numbers and prose. Exclude mixed or malformed sources when safe separation is uncertain.
- Structured records also require matching scopes. `shared` sees shared records, `project:p` sees shared and project p, and `owner` sees all scopes in approved documents. `worker:p` additionally needs explicit record IDs in `grants`. Give complete chains across documents. The engine cannot detect a successor in a document outside the authorized view.
- Explicit `as_of` selects historical mode and cannot exceed `today`. Ordinary prose then requires a trusted revision dated exactly to that day in `prose_dates`, for example `{"garden": "2026-01-03"}`. The host attests the revision. In current mode undated prose is eligible. Record dates govern structured history. Supply historical snapshots for fields changed in place, such as completion flags.
- Only visible versions leading to an active tip can contribute to a card match. Matching an earlier term promotes its active successor. Check history for previous wording. Conflicts and incomplete context require review. Invalid or branching timelines raise a validation error.
- Search returns locations. A non-null `card_rank` identifies a primary card and `source_rank` identifies a prose candidate. Both are null for supporting records. Context includes at most three primary cards. The combined budget covers 40 distinct physical lines and 5,000 source characters including line endings, history, evidence and related records. Serialized JSON can be larger. Check `truncated` before concluding that evidence is absent. If all matches exceed budget, search returns `review`.
- Verification compares the current authorized projection and original ranked locations using `evidence_sha256`. Owner results also include `snapshot_sha256` over approved documents. These fingerprints detect changes. They do not authenticate a result supplied by an untrusted caller. Never give models raw mixed documents or let them choose permissions, result objects or verification inputs beyond proposed claims. For filtered or historical requests a record quote must also occur inside an exposed record field. For these views Cortex preserves the literal JSON tokens of visible content fields, removes hidden references and normalizes visible graph fields and separators before budgeting and quote checks. Verification checks literal substrings only. Check meaning and surrounding conditions separately.

## Modes

| ranking | Behavior |
| --- | --- |
| lexical | Folded words, Turkish roots, exact-word bonus and inverse frequency. Require two matching roots when available, rising to three for nonnumeric queries with four or more roots. |
| trigram | Also count similar alphabetic roots of length 5–48 with length difference at most one and trigram Dice similarity at least 0.55. |
| semantic | Cosine ranking with a required encoder and default threshold 0.375. |
| fallback | Prefer semantic hits independently for cards and prose. Use lexical when that list is empty or no encoder was supplied. |
| hybrid | Fuse semantic and lexical ranks by active identity with reciprocal rank fusion, adding 1/(60 + rank) per list. Requires an encoder. |

For local Jina first, use `fallback` and the trusted local configuration in [providers](providers.md). Provider failures propagate. No mode automatically installs or loads an unselected model. Optional `max_document_chars` caps the authorized record and prose projection. `max_encoder_texts` caps a conservative count including queries before initializing the provider. Isolate application caches by permissions, source revision, date and provider.

All modes screen empty or insignificant queries, recognize calendar expressions separately from numeric constraints, check explicit numbers and common units, and use heuristic Turkish negation handling. Yes/no particles allow opposite polarity. These rules can miss inflections or misread a clause in a longer passage. A recorded match indicates a retrieval candidate. No answer is generated.

## Answering from ranked evidence

Before answering the original question, the agent checks that authorized sources support the same object, requested property or action, and effective date. Check each required part, preserving numbers, units, conditions and negation. Preserve the recorded state of planned, open, partial, cancelled and proposed actions, and distinguish target values from actual results. A multi-part claim may draw on multiple authorized sources, with verified evidence for every part. Report missing, stale or conflicting evidence and avoid filling gaps by guessing.

If the first result lacks sufficient evidence, the host may permit one additional search with a shorter, neutral question. Keep the same authorized documents and revisions, audience, access, grants, date, ranking and context budget. Preserve the object, requested property or action, conditions and all required parts. Preserve numbers or negation when they identify the object or a required condition. Rephrase a remembered value or a leading question without assuming it is true. Use the second result to answer the original question and call `verify` with that search's own request, result and supporting claims. Use only the second result's context within its budget. If any required part remains unsupported, report that the complete answer is unavailable. This experimental second pass adds cost and has no automatic trigger or change to the default retrieval behavior.

For example, given the question “Is the west pump still running at 8 L/min?”, a permitted retry could ask “What is the west pump's actual flow rate?” A note that specifies only a target flow of 8 L/min leaves the actual flow unconfirmed.

## Confirming task completion

The optional Python function `genesis_cortex.completion.completion_status` checks whether an entire current task has been completed. The host chooses this route and resolves the exact current task ID and revision (nonempty strings) from trusted task state. General questions use the answering guidance above. Free-form text cannot select the route, task or revision on its own. Model answers, historical requests, summaries and hidden data cannot establish current completion.

Supply a current ranked request refreshed from trusted sources, its original search result retained by the host, and a trusted `lookup(task_id, revision, *, today, audience, grants)` function. The lookup independently confirms final completion of that exact task and revision within the supplied scope and date. It returns exactly `task_id`, `revision`, `status` (the literal `completed`), `record_id`, `source`, `line` (an integer), `text` (the full record text) and `date` as a dictionary. Return `None` when any of this is uncertain. A plan, open task, partial result, cancellation or proposal is insufficient, even if an agent describes it as complete.

Cortex requires an active, alert-free primary `fact` or `observation` in the authorized search result. Explicit `done: false` excludes the record. It matches the lookup evidence to that record and checks the original search's binding and literal quote against the current authorized projection. A truncated result can confirm a task only when its independent primary record is complete and has no incoming or outgoing relationships in the authorized record graph. Historical requests, failed lookups, conflicting, outdated or missing evidence return `{"status": "unconfirmed"}`. This means completion could not be verified. Whether the task is open requires its own evidence. A successful check returns `{"status": "completed"}`. The function makes no extra model call.

In this synthetic example `receipt` stands for an independently checked completion receipt available to the host. The lookup returns it only for the matching current task, revision, date and audience.

```python
import json
from genesis_cortex import run
from genesis_cortex.completion import completion_status

row = dict(id="delivery", kind="observation", scope="shared",
           text="Pump delivered", date="2026-04-04", done=True)
request = dict(documents={"receipt": "```cortex\n" + json.dumps(row) + "\n```\n"},
               query="pump delivered", today="2026-04-04", ranking="lexical",
               audience="shared", access={"receipt": ["shared"]})
result = run("search", request)
receipt = dict(task_id="pump-job", revision="v2", status="completed",
               record_id="delivery", source="receipt", line=2,
               text="Pump delivered", date="2026-04-04")

def lookup(task_id, revision, *, today, audience, grants):
    if (task_id, revision, today, audience, grants) == (
        "pump-job", "v2", "2026-04-04", "shared", ()
    ):
        return receipt
    return None

assert completion_status(request, result, task_id="pump-job", revision="v2",
                         lookup=lookup) == {"status": "completed"}
```
