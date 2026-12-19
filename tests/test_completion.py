"""Synthetic host evidence and real ranked search results."""
import unittest
from unittest.mock import Mock

from genesis_cortex import run
from genesis_cortex.completion import completion_status
from tests.test_ranking import note, record, request


ROW = record("report", "pompa 17 teslim edildi", kind="observation", done=True)
PROOF = dict(task_id="job", revision="v2", status="completed", record_id="report",
             source="a", line=2, text=ROW["text"], date=ROW["date"])


class Completion(unittest.TestCase):
    def check(self, data, proof=PROOF, expected="unconfirmed", *, result=None, error=None):
        lookup = Mock(return_value=proof, side_effect=error)
        if result is None:
            result = run("search", data)
        actual = completion_status(data, result, task_id="job", revision="v2", lookup=lookup)
        self.assertEqual(actual, {"status": expected})
        return lookup

    def test_completion_requires_current_host(self):
        data = request(note(ROW))
        lookup = self.check(data, expected="completed")
        lookup.assert_called_once_with("job", "v2", today=data["today"], audience="shared", grants=())
        self.check(request(note(dict(ROW, kind="fact"))), expected="completed")
        for proof in (None, {}, "completed", True, {"status": "completed"}):
            self.check(data, proof)
        self.check(data, error=TimeoutError())
        for status in ("open", "planned", "partial", "conflict", "expired"):
            self.check(data, dict(PROOF, status=status))

    def test_exact_binding(self):
        data = request(note(ROW))
        for key, value in dict(task_id="other", revision="v1", record_id="x", source="b",
                               line=3, text="teslim edildi", date="2026-01-02").items():
            with self.subTest(key=key):
                self.check(data, PROOF | {key: value})
        result = run("search", data)
        self.check(data, result=dict(result, truncated=True))
        self.check(data, result=dict(result, evidence_sha256="0" * 64))
        self.check(dict(data, documents={"a": note(ROW, record("x", "motor"))}), result=result)
        self.check(data, result=dict(result, locations=[]))
        self.check(dict(data, documents={}), result=result)
        self.check(dict(data, access={}), result=result)
        self.check(dict(data, as_of=data["today"]))

    def test_only_active_primary_records(self):
        for change in (dict(done=False), dict(kind="promise", done=False), dict(kind="decision"),
                       dict(until="2026-01-31"), dict(scope="owner")):
            self.check(request(note(ROW | change)))
        escaped = dict(ROW, text='pompa "17"')
        self.check(request(note(escaped)), dict(PROOF, text=escaped["text"]))
        self.check(request("agent says completed\n" + ROW["text"]))
        self.check(request(note(ROW, record("new", "pompa açık", kind="observation", supersedes="report"))))
        self.check(request(note(ROW, record("other", "açık", conflicts=["report"]))))
        self.check(request(note(ROW, record("other", "motor", links=["report"])), query="motor"))

    def test_unrelated_truncation(self):
        others = [record(f"z{i}", "pompa 17 teslim edildi", kind="observation") for i in range(3)]
        data = request(note(ROW, *others))
        result = run("search", data)
        self.assertTrue(result["truncated"])
        self.assertEqual(result["locations"][0]["line"], 2)
        self.check(data, expected="completed", result=result)
        self.check(data, dict(PROOF, text="pompa"), result=result)
        self.check(request(note(dict(ROW, links=["z2"]), *others)))
        self.check(request(note(ROW, *others, record("x", "motor", links=["report"]))))
        self.check(request(note(ROW, *others, record("x", "motor", conflicts=["report"]))))
        old = record("old", "motor", kind="observation")
        self.check(request(note(dict(ROW, supersedes="old"), *others, old)))
