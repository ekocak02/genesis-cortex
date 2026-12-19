import json
import unittest

from genesis_cortex import notes, run, writes


DAY = "2026-12-15"
EMPTY = "# Workshop\n\n```cortex\n```\n\nKeep this footer.\n"


def proposal(identifier="next", text="Calibrate the rain gauge.", **options):
    return {"id": identifier, "kind": "decision", "text": text, **options}


def add(markdown=EMPTY, **options):
    return {"markdown": markdown, "proposal": proposal(), "scope": "owner", "date": DAY,
            "origin": "agent", **options}


def route(markdown=EMPTY, **options):
    return {"markdown": markdown, "candidate": {"id": "reading", "text": "Wind reached 12 knots."},
            "scope": "owner", "date": DAY, "event": "measurement", **options}


def note(*rows):
    return EMPTY.replace("```cortex\n", "```cortex\n" + "".join(json.dumps(row) + "\n" for row in rows))


class WriteTests(unittest.TestCase):
    def test_agent_preview_and_confirmation_preserve_original_markdown(self):
        markdown = EMPTY.replace("\n", "\r\n").replace("Workshop", "Atelier éolien")
        request = add(markdown)
        preview = writes.run("add", request)
        draft = {"id": "next", "kind": "hypothesis", "text": "Calibrate the rain gauge.",
                 "scope": "owner", "date": DAY}
        self.assertEqual(preview["draft"], {"record": draft, "target_kind": "decision"})
        self.assertEqual(set(preview), {"draft", "approval"})
        self.assertRegex(preview["approval"], r"\A[a-f0-9]{64}\Z")
        result = writes.run("add", request, confirm=preview["approval"])
        self.assertEqual(set(result), {"markdown"})
        left, right = markdown.split("```cortex\r\n")
        row = {**draft, "kind": "decision"}
        line = json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        self.assertEqual(result["markdown"], left + "```cortex\r\n" + line + "\r\n" + right)
        self.assertEqual(request["markdown"], markdown)

    def test_add_approval_binds_markdown_proposal_scope_date_and_origin(self):
        request = add()
        approval = writes.run("add", request)["approval"]
        changed = [{"markdown": EMPTY + "\n"}, {"proposal": proposal(text="Check the thermometer.")},
                   {"scope": "shared"}, {"date": "2026-12-16"}, {"origin": "user"}]
        for update in changed:
            with self.subTest(update=update), self.assertRaises(ValueError):
                writes.run("add", {**request, **update}, confirm=approval)
        for wrong in ("0" * 64, "f" * 63, "F" * 64, True):
            with self.subTest(approval=wrong), self.assertRaises(ValueError):
                writes.run("add", request, confirm=wrong)
        result = writes.run("add", request, confirm=approval)
        with self.assertRaises(ValueError):
            writes.run("add", {**request, **result}, confirm=approval)

    def test_route_uses_trusted_event_scope_and_matches_add_approval(self):
        for event, kind, area in (("measurement", "observation", "observations"),
                                  ("verification", "fact", "facts"),
                                  ("commitment", "promise", "promises"),
                                  ("declaration", "decision", "decisions")):
            candidate = {"id": "reading", "text": "Wind reached 12 knots.", "kind": "hypothesis",
                         "scope": "owner", "reason": "Workshop log."}
            with self.subTest(event=event):
                routed = writes.run("route", route(event=event, scope="shared", candidate=candidate))
                self.assertEqual(routed["target"], {"kind": kind, "scope": "shared", "area": area})
                draft = routed["draft"]["record"]
                self.assertEqual((draft["kind"], draft["scope"]), ("hypothesis", "shared"))
                preview = writes.run("add", routed["add"])
                self.assertEqual(preview, {"draft": {"record": draft, "target_kind": kind},
                                           "approval": routed["approval"]})
                result = writes.run("add", routed["add"], confirm=routed["approval"])
                self.assertEqual(notes.parse(result["markdown"], "workshop")[0]["kind"], kind)
                with self.assertRaises(ValueError):
                    writes.run("route", route(event=event, scope="shared", candidate=candidate),
                               confirm=routed["approval"])

    def test_rejects_hidden_links_and_invalid_route_inputs(self):
        private = proposal("private", "Close the shed.", scope="owner", date=DAY)
        public = proposal("public", "Open the shed.", scope="shared", date=DAY)
        markdown = note(private, public)
        candidate = {"id": "reading", "text": "Wind reached 12 knots."}
        for links in (["private"], ["future"], ["private", "public"]):
            with self.subTest(links=links), self.assertRaises(ValueError):
                writes.run("route", route(markdown, scope="shared", candidate={**candidate, "links": links}))
        routed = writes.run("route", route(markdown, scope="shared", candidate={**candidate, "links": ["public"]}))
        self.assertEqual(routed["add"]["proposal"]["links"], ["public"])
        for bad in (route(event="unknown"), route(event="declaration"), route(scope="project:"),
                    route(candidate={**candidate, "due": DAY})):
            with self.subTest(request=bad), self.assertRaises(ValueError):
                writes.run("route", bad)
        with self.assertRaises(ValueError):
            writes.run("add", add(markdown, scope="shared", proposal=proposal(links=["private"])))

    def test_project_route_batch_and_isolation(self):
        project = "project:wind"
        markdown = note(proposal("private", scope="owner", date=DAY),
                        proposal("other", scope="project:rain", date=DAY),
                        proposal("public", scope="shared", date=DAY))
        candidate = dict(route()["candidate"], scope="shared", links=["public"])
        routed = run("route", route(markdown, scope=project, candidate=candidate))
        self.assertEqual(routed["target"]["scope"], project)
        request = routed["add"]
        self.assertEqual(run("add", request)["draft"]["record"]["scope"], project)
        for scope in ("project:rain", "shared", "owner"):
            with self.subTest(scope=scope), self.assertRaises(ValueError):
                run("add", dict(request, scope=scope), confirm=routed["approval"])
        result = run("add", request, confirm=routed["approval"])
        batch = dict(result, candidates=[dict(date=DAY, scope=project,
                     proposal=proposal("later", "Breeze", links=["reading"]))], selected=[1])
        approval = run("batch", batch)["approval"]
        text = run("batch", batch, confirm=approval)["markdown"]
        rows = notes.parse(text, "wind", allow_projects=True)
        self.assertEqual([r["scope"] for r in rows], ["owner", "project:rain", "shared", project, project])
        for audience, grants, visible in [(project, [], True), ("owner", [], True),
                                          ("project:rain", [], False), ("shared", [], False),
                                          ("worker:wind", [], False), ("worker:rain", ["reading"], False),
                                          ("worker:wind", ["reading"], True)]:
            with self.subTest(audience=audience, grants=grants):
                found = run("search", dict(documents={"wind": text}, query="reached knots", as_of=DAY,
                                           audience=audience, grants=grants))
                self.assertEqual(bool(found["locations"]), visible)

    def test_project_hypothesis_cannot_claim_shared_predecessor(self):
        markdown = note(proposal("public", "Old", scope="shared", date=DAY))
        draft = proposal(kind="hypothesis", supersedes="public")
        with self.assertRaises(ValueError):
            run("add", add(markdown, scope="project:wind", proposal=draft))

    def test_project_relations_and_invalid_scopes(self):
        markdown = note(proposal("old", "Old", scope="project:wind", date=DAY),
                        proposal("private", "Private", scope="owner", date=DAY))
        for scope, target in (("shared", "old"), ("project:rain", "old"), ("project:wind", "private")):
            for field in ("links", "conflicts", "revisit", "supersedes"):
                link = target if field == "supersedes" else [target]
                with self.subTest(scope=scope, field=field), self.assertRaises(ValueError):
                    run("add", add(markdown, scope=scope, proposal=proposal(**{field: link})))
        request = add(markdown, scope="project:wind", proposal=proposal(supersedes="old"))
        self.assertIn("approval", run("add", request))
        for scope in ("project:", "project:two words", "project:a:b", "worker:a", "project:a\0", None):
            with self.subTest(scope=scope), self.assertRaises(ValueError):
                run("add", add(scope=scope))

    def test_edit_requires_one_canonical_fence_and_skips_examples(self):
        example = "~~~~markdown\n```cortex\nnot a record\n```\n~~~~\n\n"
        request = add(example + EMPTY)
        original = writes.run("add", request)
        changed = writes.run("add", request, confirm=original["approval"])["markdown"]
        self.assertTrue(changed.startswith(example))
        for markdown in (example, EMPTY + EMPTY, EMPTY.replace("```\n", "~~~\n"),
                         EMPTY.replace("```cortex\n", "   ```cortex\n")):
            with self.subTest(markdown=markdown), self.assertRaises(ValueError):
                writes.run("add", add(markdown))

    def test_hidden_write_targets_never_receive_approval(self):
        for markdown in ("<!--\n" + EMPTY + "-->", "---\n" + EMPTY, "%%\n" + EMPTY + "%%"):
            with self.subTest(markdown=markdown):
                with self.assertRaises(ValueError):
                    writes.run("add", add(markdown))
                with self.assertRaises(ValueError):
                    writes.run("route", route(markdown))
                candidate = {"proposal": proposal(), "scope": "owner", "date": DAY}
                batch = writes.run("batch", dict(markdown=markdown, candidates=[candidate], selected=[]))
                self.assertEqual(batch["drafts"], [None])
                self.assertIsNone(batch["approval"])
        request = add("---\ntitle: Garden\n---\n" + EMPTY, scope="shared")
        approval = writes.run("add", request)["approval"]
        result = writes.run("add", request, confirm=approval)
        found = run("search", dict(documents={"garden": result["markdown"]}, query="rain gauge", as_of=DAY))
        self.assertEqual(found["locations"][0]["card_rank"], 1)

    def test_unicode_breaks_round_trip_without_losing_prior_records(self):
        first = proposal("old", "Inspect thermometer", scope="shared", date=DAY)
        for separator in ("\u0085", "\u2028", "\u2029"):
            with self.subTest(separator=ascii(separator)):
                text = "Greenhouse" + separator + "filter"
                request = add(note(first), scope="shared", proposal=proposal(text=text, reason=text))
                approval = writes.run("add", request)["approval"]
                markdown = writes.run("add", request, confirm=approval)["markdown"]
                self.assertNotIn(separator, markdown)
                rows = notes.parse_numbered(markdown, "garden")
                self.assertEqual([number for number, _ in rows], [4, 5])
                self.assertEqual((rows[1][1]["text"], rows[1][1]["reason"]), (text, text))
                for query, line in (("inspect thermometer", 4), ("greenhouse filter", 5)):
                    found = run("search", dict(documents={"garden": markdown}, query=query, as_of=DAY))
                    self.assertEqual(found["locations"][0]["line"], line)

    def test_promise_completion_can_keep_text_without_allowing_duplicates(self):
        promise = proposal("check", "Inspect filter", kind="promise", date="2026-12-14", scope="shared", due=DAY)
        done = proposal("complete", promise["text"], kind="promise", supersedes="check", done=True)
        request = add(note(promise), scope="shared", proposal=done)
        approval = writes.run("add", request)["approval"]
        markdown = writes.run("add", request, confirm=approval)["markdown"]
        state = run("observe", dict(documents={"garden": markdown}, today=DAY))["state"]
        self.assertEqual([event["type"] for event in state["signals"]], ["superseded"])
        for invalid in (dict(done, done=False), dict(done, id="check"), dict(done, supersedes="missing"),
                        proposal("copy", promise["text"], kind="promise", done=True)):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                writes.run("add", dict(request, proposal=invalid))
        unrelated = dict(promise, id="other")
        with self.assertRaises(ValueError):
            writes.run("add", dict(request, markdown=note(promise, unrelated)))

    def test_batch_only_applies_selected_drafts_in_order(self):
        first = {"date": DAY, "scope": "owner", "proposal": proposal("first")}
        second = {"date": DAY, "scope": "owner", "proposal": proposal("second", "Inspect the anemometer.")}
        request = {"markdown": EMPTY, "candidates": [first, {"invalid": True}, second], "selected": []}
        preview = writes.run("batch", request)
        self.assertIsNone(preview["approval"])
        self.assertIsNone(preview["drafts"][1])
        self.assertEqual(preview["drafts"][0]["record"]["kind"], "hypothesis")
        selected = {**request, "selected": [3, 1]}
        approval = writes.run("batch", selected)["approval"]
        result = writes.run("batch", selected, confirm=approval)
        self.assertEqual([row["id"] for row in notes.parse(result["markdown"], "workshop")], ["second", "first"])
        unused = {**selected, "candidates": [first, None, second]}
        self.assertEqual(writes.run("batch", unused, confirm=approval), result)
        for order in ([1, 3], [3], []):
            with self.subTest(order=order), self.assertRaises(ValueError):
                writes.run("batch", {**selected, "selected": order}, confirm=approval)
        with self.assertRaises(ValueError):
            writes.run("batch", {**selected, "markdown": EMPTY + "\n"}, confirm=approval)

    def test_batch_rejects_bad_selections_and_conflicting_selected_records(self):
        candidate = {"date": DAY, "scope": "owner", "proposal": proposal()}
        request = {"markdown": EMPTY, "candidates": [candidate, candidate], "selected": []}
        self.assertEqual(len(writes.run("batch", request)["drafts"]), 2)
        for selection in ([True], [0], [3], [1, 1], [1, 2]):
            with self.subTest(selection=selection), self.assertRaises(ValueError):
                writes.run("batch", {**request, "selected": selection})
        with self.assertRaises(ValueError):
            writes.run("batch", {**request, "candidates": [candidate] * 21})


if __name__ == "__main__":
    unittest.main()
