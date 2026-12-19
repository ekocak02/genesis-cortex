"""Test the installed interface contract with synthetic requests."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import genesis_cortex


ROOT = Path(__file__).resolve().parents[1]
DAY = "2026-01-02"
LINE = "The greenhouse filter uses a mesh screen."
ROW = dict(id="filter", scope="shared", kind="decision", date="2026-01-01", text=LINE)
MARKDOWN = f"# Greenhouse\n\n{LINE}\n\n```cortex\n{json.dumps(ROW)}\n```\n"
DOCUMENTS = {"greenhouse": MARKDOWN}


class CliTest(unittest.TestCase):
    def invoke(self, *arguments, data=None, raw=b""):
        if data is not None:
            raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
        with tempfile.TemporaryDirectory() as home:
            return subprocess.run([sys.executable, "-BS", "-m", "genesis_cortex", *arguments],
                                  cwd=ROOT, env={"HOME": home}, input=raw,
                                  capture_output=True, timeout=15, check=False)

    def response(self, *arguments, data=None):
        result = self.invoke(*arguments, data=data)
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        self.assertEqual(result.stderr, b"")
        return json.loads(result.stdout)

    def assert_rejected(self, result, sensitive=b"private-fixture"):
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, b"")
        self.assertTrue(result.stderr.startswith(b"genesis-cortex:"), result.stderr)
        self.assertNotIn(sensitive, result.stderr)
        self.assertNotIn(b"Traceback", result.stderr)

    def test_demo_and_standalone_api(self):
        version = self.invoke("--version")
        self.assertEqual(version.returncode, 0)
        self.assertEqual(version.stdout.decode().strip(), f"genesis-cortex {genesis_cortex.__version__}")
        expected = {"status": "ok", "checks": dict.fromkeys(
            ("route", "add", "forget", "restore", "search", "verify"), True)}
        self.assertEqual(self.response("demo"), expected)
        self.assertEqual(genesis_cortex.run("demo", {}), expected)
        with self.assertRaises(ValueError):
            genesis_cortex.run("demo", {"unexpected": True})
        with self.assertRaises(ValueError):
            genesis_cortex.run("route", {}, confirm="0" * 64)

    def test_version_and_new_commands(self):
        self.assertEqual(genesis_cortex.__version__, "0.3.0")
        help_output = self.invoke("--help")
        self.assertEqual(help_output.returncode, 0)
        self.assertIn(b"transfer-inventory", help_output.stdout)
        context_help = self.invoke("context", "--help")
        self.assertEqual(context_help.returncode, 0)
        self.assertIn(b"--provider-config", context_help.stdout)
        self.assert_rejected(self.invoke("context", "--trust-local-model-code", data={}))
        self.assert_rejected(self.invoke("transfer-inventory", "--confirm", "0" * 64, data={}))

    def test_ranked_search_and_context_match_python_api(self):
        request = dict(documents=DOCUMENTS, query="greenhouse filter", today=DAY,
                       ranking="lexical", audience="shared", access={"greenhouse": ["shared"]})
        for command in ("search", "context"):
            with self.subTest(command=command):
                result = self.response(command, data=request)
                self.assertEqual(result, genesis_cortex.run(command, request))
                self.assertIn("truncated", result)
                missing_access = dict(request)
                del missing_access["access"]
                self.assert_rejected(self.invoke(command, data=missing_access))
        self.assert_rejected(self.invoke("context", "--provider-config", "private-fixture", data=request))
        owner_request = dict(request, audience="owner", access={"greenhouse": ["owner"]})
        found = self.response("search", data=owner_request)
        proof = dict(request=owner_request, result=found,
                     claims=[dict(source="greenhouse", line=3, quote="mesh screen")])
        self.assertEqual(self.response("verify", data=proof)["status"], "quote_verified")
        proof["request"] = dict(owner_request, documents={"greenhouse": MARKDOWN.replace("mesh", "metal")})
        self.assertEqual(self.response("verify", data=proof)["status"], "review")
        proof["request"] = dict(owner_request, access={"greenhouse": ["shared"]})
        self.assertEqual(self.response("verify", data=proof)["status"], "review")

    def test_transfer_inventory_cli_is_a_read_only_command(self):
        request = dict(markdown=MARKDOWN, date=DAY, previews=[["filter"]], skipped=[])
        result = self.response("transfer-inventory", data=request)
        self.assertEqual(result, genesis_cortex.run("transfer-inventory", request))
        self.assertEqual(result["records"]["filter"]["status"], "draft")
        self.assertIsNone(result["records"]["filter"]["approver"])
        with self.assertRaises(ValueError):
            genesis_cortex.run("transfer-inventory", request, confirm="0" * 64)

    def test_invalid_json_keys_values_and_argument_are_rejected_without_echo(self):
        inputs = (
            b"", b"[]", b'{} {}', b'{"private-fixture":"\xff"}', b'{"private-fixture":NaN}',
            b'{"private-fixture":1e400}', b'{"private-fixture":"\\ud800"}',
            b'{"documents":{},"documents":{"private-fixture":"bad"}}',
            b'{"documents":{"private-fixture":1,"private-fixture":2}}',
        )
        for raw in inputs:
            with self.subTest(raw=raw):
                self.assert_rejected(self.invoke("search", raw=raw))
        self.assert_rejected(self.invoke("private-fixture"))
        self.assert_rejected(self.invoke("add", "--confirm", "private-fixture", data={}))
        self.assert_rejected(self.invoke("add", "--confirm", "0" * 64, "--confirm", "1" * 64, data={}))
        self.assert_rejected(self.invoke("route", "--confirm", "0" * 64, data={}))

    def test_search_and_verify_use_exact_source_line_without_a_model(self):
        request = dict(documents=DOCUMENTS, query="greenhouse filter mesh screen", as_of=DAY)
        result = self.response("search", data=request)
        self.assertEqual(genesis_cortex.run("search", request), result)
        self.assertEqual(result["action"], "inspect_sources")
        self.assertIn(("greenhouse", 3), [(loc["source"], loc["line"]) for loc in result["locations"]])
        verifies = dict(documents=DOCUMENTS, locations=result["locations"],
                        claims=[dict(source="greenhouse", line=3, quote="mesh screen")])
        self.assertEqual(self.response("verify", data=verifies),
                         {"status": "quote_verified", "locations": [["greenhouse", 3]]})
        verifies["claims"][0]["quote"] = "unsupported wording"
        self.assertEqual(self.response("verify", data=verifies)["status"], "review")
        self.assert_rejected(self.invoke("search", "--jina-model", "private-fixture", data=request))
        self.assert_rejected(self.invoke("search", "--trust-local-model-code", data=request))

    def test_batch_confirmation_is_explicit_and_bound_to_the_proposal(self):
        proposal = dict(id="water-check", kind="fact", text="The greenhouse water temperature is 20 °C.")
        request = dict(markdown=MARKDOWN, candidates=[dict(proposal=proposal, date=DAY, scope="shared")], selected=[1])
        draft = self.response("batch", data=request)
        self.assertEqual(draft["selected"], [1])
        self.assertNotIn("markdown", draft)
        changed = dict(request, selected=[])
        self.assert_rejected(self.invoke("batch", "--confirm", draft["approval"], data=changed))
        applied = self.response("batch", "--confirm", draft["approval"], data=request)
        self.assertIn("water-check", applied["markdown"])
        self.assertIn("°C", applied["markdown"])

    def test_read_commands_accept_only_provided_documents_and_state(self):
        context = self.response("context", data=dict(documents=DOCUMENTS, query="greenhouse filter", today=DAY))
        self.assertEqual(context["as_of"], DAY)
        observed = self.response("observe", data=dict(documents=DOCUMENTS, today=DAY))
        self.assertIn("state", observed)
        self.assertIn("night", observed)
        morning = self.response("morning", data=dict(documents=DOCUMENTS, today=DAY, night=observed["night"]))
        self.assertEqual(morning["date"], DAY)
        self.assert_rejected(self.invoke("context", data={"path": "/private-fixture", "today": DAY}))


if __name__ == "__main__":
    unittest.main()
