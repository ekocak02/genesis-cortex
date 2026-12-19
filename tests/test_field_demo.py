"""End-to-end acceptance of the synthetic, two-session field example."""

import json
import os
from pathlib import Path
import subprocess
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]


class FieldDemo(unittest.TestCase):
    def run_demo(self, *options):
        env = dict(os.environ, PYTHONPATH=str(ROOT))
        process = subprocess.run(
            [sys.executable, "-B", str(ROOT / "examples" / "field_demo.py"), *options],
            cwd=ROOT, env=env, capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(process.returncode, 0, process.stderr)
        return json.loads(process.stdout)

    def test_draft_without_simulated_approval(self):
        report = self.run_demo()
        self.assertEqual(report["status"], "draft")
        self.assertEqual(report["session_one"]["draft_statuses"], ["draft", "pending"])
        self.assertEqual([item["record"]["id"] for item in report["session_one"]["preview"]],
                         ["filter-mesh", "filter-membrane"])
        self.assertEqual(report["session_one"]["records_before_approval"], 0)
        self.assertNotIn("session_two", report)

    def test_synthetic_two_session_workflow(self):
        report = self.run_demo("--simulate-approval")
        self.assertEqual(report["status"], "ok")
        first, fresh = report["session_one"], report["session_two"]
        self.assertNotEqual(first["pid"], fresh["pid"])
        self.assertEqual(first["records_before_approval"], 0)
        self.assertEqual(first["approved_records"], ["filter-mesh", "filter-membrane"])
        self.assertTrue(first["denied_without_approval"])
        self.assertTrue(first["denied_reused_approval"])
        self.assertEqual(first["added"], 2)

        self.assertEqual(fresh["query"], "mesh filter")
        current, old = fresh["current"], fresh["historical"]
        self.assertEqual((current["id"], current["date"], current["text"]), (
            "filter-membrane", "2026-04-12", "The greenhouse now uses a membrane cartridge.",
        ))
        self.assertEqual(current["reason"], "The flow test measured 3 liters per minute more capacity.")
        self.assertEqual(current["history"], ["filter-mesh"])
        self.assertEqual(current["source"], "greenhouse-decisions")
        self.assertGreater(current["line"], 0)
        self.assertEqual(current["quote"], current["text"])
        self.assertEqual(current["verified"], "quote_verified")
        self.assertEqual(current["original_evidence"], dict(source="greenhouse-log", first=2, last=2,
            quote=f"{current['date']} | {current['text']} {current['reason']}"))
        self.assertEqual((old["id"], old["date"], old["text"]), (
            "filter-mesh", "2026-04-01", "The greenhouse uses a mesh filter.",
        ))
        self.assertEqual(old["as_of"], "2026-04-05")
        self.assertEqual(old["history"], [])
        self.assertEqual(old["verified"], "quote_verified")
        self.assertNotIn("membrane", json.dumps(old))

        denied = fresh["unauthorized"]
        self.assertTrue(denied["matches_absent_source"])
        self.assertFalse(denied["context"]["cards"])
        self.assertFalse(denied["search"]["locations"])
        self.assertFalse(denied["historical_context"]["cards"])
        self.assertFalse(denied["historical_search"]["locations"])
        for private in ("filter-mesh", "filter-membrane", "membrane cartridge", "greenhouse-decisions", "greenhouse-log"):
            self.assertNotIn(private, json.dumps(denied))
        self.assertEqual(fresh["changed_evidence"], "review")
        self.assertEqual(fresh["changed_original_source"], dict(changed=1, rejected=True))
        self.assertEqual(fresh["replay"], dict(added=0, records=2, identical_snapshot=True,
                                               approval_requests=0))


if __name__ == "__main__":
    unittest.main()
