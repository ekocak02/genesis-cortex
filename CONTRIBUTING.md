# Contributing

Use Python 3.11 or newer. Run these checks from the repository root.

```sh
python -m unittest discover -s tests
python -m genesis_cortex demo
python -m examples.caller
python examples/walkthrough.py --simulate-approval
```

For a behavior change, add a focused test that demonstrates the current behavior, then make the smallest change that satisfies it. Include the command and expected result in your contribution. Update the command guide when changing a JSON input, output or error condition.

Use fictional records and test dates. Keep examples reproducible without a model, personal files, network access or a persistent agent profile. For retrieval changes, use a deterministic test encoder and check what enters it as well as what comes back. For changes to visibility or writes, include a denied case and verify that unrelated records survive unchanged.

Do not submit sensitive source documents, credentials, model files or private transcripts. See the [security guidance](SECURITY.md) for reporting sensitive issues.
