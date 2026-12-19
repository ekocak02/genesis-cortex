# Two-session field example

This example connects the transfer, ranked context, search and evidence APIs using a fixed fictional greenhouse log. It requires Python 3.11 or later and POSIX file locking. It runs with the standard library from a source checkout and uses a private temporary generation store, which is removed at exit. No provider or network access is required.

From the checkout root, preview the synthetic transfer:

```sh
PYTHONPATH=. python3 -B examples/field_demo.py
```

The first decision is a draft, its successor is pending without an approval binding until the predecessor is accepted, and the record count is zero.

To exercise the complete workflow with explicitly simulated human decisions:

```sh
PYTHONPATH=. python3 -B examples/field_demo.py --simulate-approval
```

The JSON result contains the following checks and their observed values.

| Session | Operation | Expected result |
| --- | --- | --- |
| First | Preview the two decisions | Zero stored records |
| First | Attempt transfer without approval | Rejected and snapshot unchanged |
| First | Accept the mesh filter decision, then reuse its approval for the successor | One record accepted, reuse rejected |
| First | Separately accept the membrane cartridge decision | Two records accepted |
| Fresh | Ask `mesh filter` on April 19, 2026 | Active membrane cartridge decision dated April 12, changed following a flow test, with the predecessor and verified quote |
| Fresh | Ask the same question as of April 5, 2026 | Mesh filter decision dated April 1, with its own verified quote |
| Fresh | Search and request context as an unauthorized shared audience, both dates | Entire responses equal those for the absent document |
| Fresh | Change the measurement from 3 to 4 liters on the same record line | Former evidence rejected, even though the decision quote remains present |
| Fresh | Resubmit both already accepted transfers | Zero new records, identical snapshot, zero approval requests |
| Fresh | Change the underlying source log's measurement | Comparison detects one changed excerpt and snapshot rejects stale source evidence |

The `session_one` and `session_two` process IDs demonstrate that the latter session opens the persisted generation in a separate interpreter. Its only inputs from the first session are the temporary store location and the original synthetic retry bindings. The fresh process reconstructs the fixed source log and performs its own context and search requests. For authorized answers, the result displays the Cortex record line, verified quote and original source excerpt from the transfer provenance.

The `--simulate-approval` flag enables two separate hardcoded human stand-ins for this fictional example. A real application must obtain each record's approval from an authorized human through the host's `TransferStore` authority callback. A draft binding by itself cannot authorize a write. The selected sources and audience access map must also come from the trusted application. Keep the original search result in the application for later evidence verification and do not give unauthorized clients access to the owner-only transfer store or report.

Run the end-to-end acceptance checks:

```sh
PYTHONPATH=. python3 -B -m unittest tests.test_field_demo -v
```

This is a local integration example with synthetic input. Independent field validation with actual user questions is a separate acceptance step.
