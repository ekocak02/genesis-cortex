import json
import unittest

from genesis_cortex import context, retrieval


DAY = "2026-12-15"


def row(identifier, kind, text, *, date="2026-12-13", scope="shared", **fields):
    return {"id": identifier, "kind": kind, "text": text, "date": date, "scope": scope, **fields}


def note(*rows, prose=""):
    return prose + "```cortex\n" + "\n".join(map(json.dumps, rows)) + "\n```\n"


class ContextTests(unittest.TestCase):
    def setUp(self):
        self.decision = row("pump", "decision", "Delay the pump", reason="Freight cost",
                            revisit=["freight-before"])
        self.before = row("freight-before", "fact", "Freight costs 100")
        self.after = row("freight-now", "fact", "Freight costs 40", date=DAY,
                         supersedes="freight-before")
        self.promise = row("order", "promise", "Order the pump", due=DAY)
        self.documents = {"records": note(self.decision, self.before, self.after, self.promise),
                          "guide": "Pump delivery is available.\n"}

    def run_command(self, command, **fields):
        return context.run(command, {"documents": self.documents, "today": DAY, **fields})

    def test_history_keeps_old_decision_without_new_evidence(self):
        past = self.run_command("context", query="pump", as_of="2026-12-14")
        current = self.run_command("context", query="pump")
        old = next(card for card in past["cards"] if card["id"] == "pump")
        now = next(card for card in current["cards"] if card["id"] == "pump")
        self.assertEqual(old["reason"], now["reason"])
        self.assertEqual(old["alerts"], [])
        self.assertEqual(past["candidates"], [])
        self.assertEqual(past["mode"], "history")
        self.assertEqual(now["alerts"], ["revisit:freight-now"])
        self.assertEqual(now["evidence"][0]["text"], "Freight costs 40")
        self.assertEqual(current["status"], "review")
        self.assertEqual([(item["source"], item["line"]) for item in current["candidates"]],
                         [("guide", 1)])

    def test_english_ascii_case_folding_preserves_historical_records(self):
        self.documents = {"My note.md": note(row("pump", "observation", "Inspect the pump"))}
        historical = self.run_command("context", query="inspect", as_of="2026-12-14")
        self.assertEqual([(card["id"], card["source"]) for card in historical["cards"]],
                         [("pump", "My note.md")])

    def test_observation_and_morning_compare_current_signals(self):
        first = self.run_command("observe")
        self.assertEqual(first["events"], [])
        self.assertEqual({item["type"] for item in first["night"]["signals"]},
                         {"due", "revisit", "superseded"})
        self.assertNotIn("Freight costs", json.dumps(first))
        self.assertEqual(self.run_command("observe", previous=first["state"])["events"], [])
        morning = self.run_command("morning", night=first["night"])
        self.assertIn("Order the pump", morning["text"])
        self.assertIn("Freight costs 40", morning["text"])
        self.assertEqual(morning["unmatched"], 0)
        finished = self.promise | {"done": True}
        self.documents["records"] = note(self.decision, self.before, self.after, finished)
        changed = self.run_command("observe", previous=first["state"])
        self.assertEqual(changed["events"], [{"type": "changed", "id": "records"}])
        updated = self.run_command("morning", night=first["night"])
        self.assertNotIn("Order the pump", updated["text"])
        self.assertEqual(updated["unmatched"], 1)
        past = self.run_command("morning", night=first["night"] | {"date": "2026-12-14"})
        self.assertEqual(past["status"], "historical")
        self.assertNotIn("Freight", past["text"])

    def test_hidden_rows_have_no_cards_signals_or_document_delta(self):
        private = row("private", "promise", "Pump private supplier", due=DAY, scope="owner")
        self.documents["records"] = note(self.promise, private)
        baseline = self.run_command("observe", audience="shared")
        self.documents["records"] = note(private | {"text": "A different private supplier"}, self.promise)
        edited = self.run_command("observe", audience="shared", previous=baseline["state"])
        self.assertEqual(edited["state"], baseline["state"])
        self.assertEqual(edited["events"], [])
        shared = self.run_command("context", query="pump", audience="shared")
        self.assertEqual([card["id"] for card in shared["cards"]], ["order"])
        self.assertNotIn("private", json.dumps(shared))
        worker = self.run_command("context", query="pump", audience="worker:garden", grants=[])
        self.assertEqual(worker["cards"], [])

    def test_worker_and_project_have_only_authorized_card_evidence(self):
        private = row("private", "fact", "Pump private price", scope="owner")
        project = row("project", "decision", "Pump for garden", reason="Budget approved",
                      scope="project:garden", links=["private", "order"])
        self.documents = {"My note.md": note(project, private, self.promise)}
        scoped = self.run_command("context", query="pump", audience="project:garden")
        card = next(card for card in scoped["cards"] if card["id"] == "project")
        self.assertEqual([item["id"] for item in card["related"]], ["order"])
        worker = self.run_command("context", query="pump", audience="worker:garden", grants=["project"])
        self.assertEqual([item["id"] for item in worker["cards"]], ["project"])
        self.assertEqual(worker["cards"][0]["related"], [])
        self.assertNotIn("Pump private price", json.dumps(scoped))
        self.assertNotIn("Pump private price", json.dumps(worker))

    def test_validation_does_not_treat_bad_history_as_empty_success(self):
        self.documents["records"] = "```cortex\nnot a record\n```\n"
        result = self.run_command("context", query="pump")
        self.assertEqual(result["status"], "review")
        self.assertIn("invalid-records", result["warnings"])
        self.assertEqual(result["candidates"][0]["source"], "guide")
        with self.assertRaises(ValueError):
            self.run_command("observe")
        with self.assertRaises(ValueError):
            self.run_command("context", query="pump", as_of="2026-12-16")
        with self.assertRaises(ValueError):
            self.run_command("morning", night={"date": DAY, "signals": [{"type": "due"}]})

    def test_literal_quote_requires_offered_line_and_never_returns_text(self):
        data = {"documents": {"garden": "Orders arrived.\nPump delivered.\n"},
                "locations": [{"source": "garden", "line": 2, "source_rank": 1}],
                "claims": [{"source": "garden", "line": 2, "quote": "Pump delivered"}]}
        self.assertEqual(context.run("verify", data),
                         {"status": "quote_verified", "locations": [["garden", 2]]})
        forged = {"source": "garden", "line": 1, "quote": "Orders arrived"}
        self.assertEqual(context.run("verify", data | {"claims": [forged]}),
                         {"status": "review", "locations": []})
        self.assertEqual(context.run("verify", data | {"claims": [], "locations": []}),
                         {"status": "no_evidence", "locations": []})
        self.assertEqual(context.run("verify", data | {"locations": data["locations"] * 2})["status"], "review")
        self.assertEqual(context.run("verify", data | {"documents": {"../garden": "secret"}})["status"], "review")

    def test_search_locations_round_trip_with_logical_name_and_physical_lines(self):
        documents = {"My note.md": "Garden\r\nPump delivered.\r\n"}
        result = retrieval.run({"documents": documents, "query": "pump", "as_of": DAY})
        result = context.run("verify", {"documents": documents, "locations": result["locations"],
                                        "claims": [{"source": "My note.md", "line": 2,
                                                    "quote": "Pump delivered"}]})
        self.assertEqual(result, {"status": "quote_verified", "locations": [["My note.md", 2]]})


if __name__ == "__main__":
    unittest.main()
