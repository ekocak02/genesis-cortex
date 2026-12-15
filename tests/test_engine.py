"""Synthetic tests for the Cortex v1 parser and decision engine."""

import json
import unittest

from genesis_cortex import decisions, notes


DAY = "2027-03-05"
SOURCE = "synthetic/greenhouse.md"


def record(key, kind="fact", date="2027-03-01", scope="owner", **fields):
    return dict(id=key, kind=kind, date=date, scope=scope, text=f"Example {key}.") | fields


def block(*rows):
    return "\n".join(("```cortex", *(json.dumps(row, ensure_ascii=False) for row in rows), "```"))


class NotesTests(unittest.TestCase):
    def test_numbered_parser_preserves_physical_lines_and_parse_contract(self):
        first = record("first", text="Store the seeds in a dry cabinet.")
        second = record("second", kind="observation", scope="shared")
        ignored = block(record("ignored"))
        markdown = ("# Greenhouse\n~~~markdown\n" + ignored + "\n~~~\n\n"
                    + block(first).replace("```cortex\n", "```cortex\n\t\n")
                    + "\nText between blocks.\n" + block(second))
        self.assertIs(notes.decisions, decisions)
        expected = [(10, dict(first, source=SOURCE)), (14, dict(second, source=SOURCE))]
        for separator in ("\n", "\r\n", "\r"):
            with self.subTest(separator=repr(separator)):
                text = markdown.replace("\n", separator)
                self.assertEqual(notes.parse_numbered(text, SOURCE), expected)
                self.assertEqual(notes.parse(text, SOURCE), [row for _, row in expected])
                for number, row in expected:
                    self.assertEqual(json.loads(text.splitlines()[number - 1])["id"], row["id"])

    def test_project_scope_requires_explicit_numbered_parser_opt_in(self):
        project = record("project", scope="project:greenhouse")
        text = block(project)
        with self.assertRaises(notes.InvalidRecords):
            notes.parse(text, SOURCE)
        with self.assertRaises(notes.InvalidRecords):
            notes.parse_numbered(text, SOURCE)
        self.assertEqual(notes.parse_numbered(text, SOURCE, allow_projects=True), [(2, dict(project, source=SOURCE))])
        with self.assertRaises(notes.InvalidRecords):
            notes.request([dict(project, source=SOURCE)], DAY)
        for scope in ("project:", "worker:greenhouse", "project:two words"):
            with self.subTest(scope=scope), self.assertRaises(notes.InvalidRecords):
                notes.parse_numbered(block(dict(project, scope=scope)), SOURCE, allow_projects=True)

    def test_incomplete_and_invalid_records_are_rejected(self):
        malformed = (
            "```cortex\n{",
            "```cortex\n{\"id\":\"a\",\"id\":\"b\"}\n```",
            "```cortex\n{\"value\":NaN}\n```",
            block(dict(record("a"), unknown=True)),
            block(dict(record("a"), source="untrusted.md")),
            block(record("a", text="x" * notes.MAX_RECORD_CHARS)),
            "x" * (notes.MAX_TEXT_CHARS + 1),
        )
        for text in malformed:
            with self.subTest(length=len(text)), self.assertRaises(notes.InvalidRecords):
                notes.parse_numbered(text, SOURCE)
            with self.assertRaises(notes.InvalidRecords):
                notes.parse(text, SOURCE)
        self.assertEqual(notes.parse_numbered("```cortex\n```", SOURCE), [])


class DecisionTests(unittest.TestCase):
    def test_snapshot_tracks_temporal_signals_and_card_contract(self):
        rows = notes.parse(block(
            record("old", text="Humidity is 40 percent."),
            record("new", date="2027-03-04", supersedes="old", text="Humidity is 55 percent."),
            record("decision", kind="decision", reason="Based on humidity.", revisit=["old"], links=["new"]),
            record("due", kind="promise", due=DAY),
            record("closed", kind="promise", due=DAY, done=True),
            record("draft", kind="hypothesis"),
            record("stale", until="2027-03-03"),
            record("future", date="2027-03-06"),
        ), SOURCE)
        before = decisions.snapshot(notes.request(rows, "2027-03-03"))
        self.assertIn("old", before.alerts)
        self.assertNotIn("new", before.alerts)
        self.assertEqual(before.alerts["decision"], set())
        request = notes.request(rows, DAY)
        after = decisions.snapshot(request)
        self.assertEqual(set(after.alerts), {"new", "decision", "due"})
        self.assertEqual(after.parent, {"new": "old"})
        self.assertEqual(after.alerts["decision"], {"revisit:new"})
        self.assertEqual(after.alerts["due"], {"due"})
        self.assertEqual({(signal["type"], signal["id"]) for signal in after.signals},
                         {("superseded", "old"), ("due", "due"), ("hypothesis", "draft"), ("stale", "stale")})
        self.assertEqual(notes.decision_view(rows, DAY), decisions.evaluate(request))
        self.assertEqual(decisions.evaluate(request | {"query": "humidity"})["cards"], [
            dict(id="decision", source=SOURCE, reason="Based on humidity.", history=[], related=["new"],
                 alerts=["revisit:new"], scope="owner", kind="decision"),
            dict(id="new", source=SOURCE, reason="", history=["old"], related=[], alerts=[], scope="owner", kind="fact"),
        ])

    def test_scope_projection_and_private_successor(self):
        rows = notes.parse(block(
            record("shared", kind="decision", scope="shared", reason="Shared reason.", links=["secret"],
                   conflicts=["secret"]),
            record("secret", kind="decision", text="Private revision.", reason="Private reason.", supersedes="shared"),
        ), SOURCE)
        request = notes.request(rows, DAY)
        owner, = decisions.evaluate(request)["cards"]
        shared, = decisions.evaluate(request | {"scope": "shared"})["cards"]
        self.assertEqual((owner["id"], owner["history"]), ("secret", ["shared"]))
        self.assertEqual((shared["id"], shared["history"], shared["related"], shared["alerts"]), ("shared", [], [], []))
        self.assertEqual(rows[0]["links"], ["secret"])

    def test_graph_and_request_rejections(self):
        initial = record("old")
        invalid = ((initial, initial), (record("first", supersedes="second"), record("second", supersedes="first")),
                   (initial, record("a", supersedes="old"), record("b", supersedes="old")),
                   (record("a", links=["missing"]),), (initial, record("a", kind="decision", supersedes="old")),
                   (record("a", date="2027-3-1"),))
        for rows in invalid:
            with self.subTest(rows=rows), self.assertRaisesRegex(notes.InvalidRecords, "Invalid Cortex history"):
                notes.decision_view(notes.parse(block(*rows), SOURCE), DAY)
        with self.assertRaisesRegex(ValueError, "Invalid request"):
            decisions.snapshot(dict(version=True, as_of=DAY, query="", records=[]))

    def test_legacy_unscoped_contract_and_turkish_case_folding(self):
        row = dict(id="legacy id", source=SOURCE, text="IŞIK ve İNCİR", date=DAY, kind="fact")
        request = dict(version=1, as_of=DAY, query="ışık", records=[row])
        with self.assertRaises(ValueError):
            decisions.snapshot(request)
        self.assertIn("legacy id", decisions.snapshot(request, legacy=True).alerts)
        clean = dict(row, id="record")
        card, = decisions.evaluate(request | {"records": [clean]})["cards"]
        self.assertEqual(set(card), {"id", "source", "reason", "history", "related", "alerts"})
        self.assertEqual(decisions.fold("İNCİR"), "incir")


if __name__ == "__main__":
    unittest.main()
