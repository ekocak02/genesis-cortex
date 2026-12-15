from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
from threading import Barrier
import unittest
from unittest.mock import patch

from genesis_cortex import forget, store


DATE = "2025-03-01"


def record(identifier, text, **fields):
    return {"id": identifier, "kind": "fact", "scope": "owner", "text": text,
            "date": "2025-02-01", **fields}


def markdown(*records):
    lines = ["# Example notebook", "", "````markdown", "```cortex", "````", "", "```cortex", "",
             *(json.dumps(row, ensure_ascii=False) for row in records), "```  ", "", "Unrelated text."]
    return "\r\n".join(lines) + "\r\n"


TARGET = record("remove", "Inspect the greenhouse gauge.", kind="promise", due="2025-02-01")
SHARED_VECTOR = record("keep", TARGET["text"], scope="shared")
OTHER = record("other", "Keep the seed catalog.")
SOURCE = markdown(TARGET, SHARED_VECTOR, OTHER)


class ForgetTest(unittest.TestCase):
    def test_forget_preserves_markdown_bytes_and_shared_vector_then_restores(self):
        state = forget.build_state(SOURCE.encode(), DATE)
        state = forget.attach_derivatives(state, votes={"remove": "up", "keep": "down"},
                                          vectors={"remove": [1.25, 2], "other": [3]})
        untouched = deepcopy(state)
        request = {"state": state, "id": "remove"}
        preview = forget.run("forget", request)
        self.assertEqual(set(preview), {"preview", "approval"})
        overview = preview["preview"]
        self.assertEqual((overview["id"], overview["kind"], overview["scope"]), ("remove", "promise", "owner"))
        self.assertEqual(overview["affected"], {"records": 1, "index": 4, "night": 1, "votes": 1, "vectors": 0})
        outcome = forget.run("forget", request, preview["approval"])
        self.assertEqual(state, untouched)
        reduced = outcome["state"]
        self.assertEqual(reduced["markdown"].encode(), markdown(SHARED_VECTOR, OTHER).encode())
        self.assertNotIn("remove", reduced["origins"])
        self.assertEqual(reduced["vectors"], state["vectors"])
        self.assertEqual(reduced["votes"], {state["origins"]["keep"]["vote"]: "down"})
        self.assertEqual(reduced["night"]["signals"], [])
        self.assertTrue(all("remove" not in ids for ids in reduced["index"].values()))

        restored_preview = forget.run("restore", outcome)
        self.assertNotEqual(restored_preview["approval"], preview["approval"])
        self.assertEqual(restored_preview["preview"], overview)
        with self.assertRaises(ValueError):
            forget.run("restore", outcome, preview["approval"])
        self.assertEqual(forget.run("restore", outcome, restored_preview["approval"]), untouched)

    def test_deletes_unshared_vector_and_detects_tampered_archives_and_derivatives(self):
        state = forget.attach_derivatives(forget.build_state(SOURCE, DATE), vectors={"other": [3]})
        request = {"state": state, "id": "other"}
        approved = forget.run("forget", request)
        self.assertEqual(approved["preview"]["affected"]["vectors"], 1)
        result = forget.run("forget", request, approved["approval"])
        self.assertEqual(result["state"]["vectors"], {})

        for key in ("id", "approval", "after"):
            altered = deepcopy(result)
            altered["archive"][key] = "incorrect"
            with self.subTest(key=key), self.assertRaises(ValueError):
                forget.run("restore", altered)
        altered = deepcopy(state)
        altered["index"]["extra"] = ["other"]
        with self.assertRaises(ValueError):
            forget.run("forget", {"state": altered, "id": "other"})

    def test_markdown_mode_and_state_bound_approvals(self):
        request = {"markdown": SOURCE, "date": DATE, "id": "remove"}
        approval = forget.run("forget", request)["approval"]
        for changed in (dict(request, id="other"), dict(request, date="2025-03-02"),
                        dict(request, markdown=SOURCE.replace("Unrelated text.", "An edit."))):
            with self.assertRaises(ValueError):
                forget.run("forget", changed, approval)
        with self.assertRaises(ValueError):
            forget.run("forget", request, "")
        self.assertEqual(forget.run("forget", request, approval)["state"]["markdown"], markdown(SHARED_VECTOR, OTHER))

    def test_cannot_forget_the_last_or_linked_record_or_use_multiple_blocks(self):
        linked = markdown(record("a", "One", links=["b"]), record("b", "Two"))
        for source, identifier in ((markdown(TARGET), "remove"), (linked, "a"), (linked, "b"),
                                   (SOURCE + markdown(record("extra", "Another")), "remove")):
            with self.subTest(identifier=identifier), self.assertRaises(ValueError):
                forget.run("forget", {"markdown": source, "date": DATE, "id": identifier})

    def test_byte_stable_append_requires_one_new_record(self):
        initial = forget.build_state(SOURCE, DATE)
        third = record("new", "A new seed delivery.")
        edited = markdown(TARGET, SHARED_VECTOR, OTHER, third)
        self.assertEqual(forget.append_to_state(initial, edited)["markdown"], edited)
        with self.assertRaises(ValueError):
            forget.append_to_state(initial, edited.replace("Unrelated text.", "Edited existing content."))
        with self.assertRaises(ValueError):
            forget.append_to_state(initial, SOURCE)


@unittest.skipUnless(store.fcntl, "POSIX file locking is required")
class StoreTest(unittest.TestCase):
    def test_separate_restore_approval_and_stale_generation_rejection(self):
        with store.temporary_store(SOURCE, DATE, votes={"remove": "up"}) as repository:
            initial = repository.state()
            obsolete = repository.plan_forget("remove")
            original_version = repository.version()
            appended = markdown(TARGET, SHARED_VECTOR, OTHER, record("new", "A new entry."))
            repository.append(appended, original_version)
            with self.assertRaises(ValueError):
                repository.append(appended, original_version)
            with self.assertRaises(ValueError):
                repository.forget("remove", obsolete)

            before = repository.state()
            approval = repository.plan_forget("remove")
            reduced, receipt = repository.forget("remove", approval)
            self.assertEqual(repository.state(), reduced)
            self.assertEqual(repository.archive(), receipt)
            with self.assertRaises(ValueError):
                repository.restore(receipt, approval)
            restored = repository.restore(receipt, repository.plan_restore(receipt))
            self.assertEqual(restored, before)
            self.assertNotEqual(restored, initial)
            self.assertIsNone(repository.archive())
            with self.assertRaises(ValueError):
                repository.plan_restore(receipt)

    def test_interruption_before_pointer_update_leaves_current_generation_intact(self):
        with store.temporary_store(SOURCE, DATE) as repository:
            version, original = repository.version(), repository.state()
            confirm = repository.plan_forget("other")
            with patch.object(store.os, "replace", side_effect=OSError("synthetic interruption")):
                with self.assertRaises(OSError):
                    repository.forget("other", confirm)
            self.assertEqual((repository.version(), repository.state()), (version, original))
            self.assertEqual(set(repository._root.glob(".current-*")), set())

    def test_competing_approvals_are_serialized(self):
        with store.temporary_store(SOURCE, DATE) as repository:
            identifiers = ("remove", "other")
            approvals = [repository.plan_forget(identifier) for identifier in identifiers]
            start = Barrier(2)

            def apply(pair):
                start.wait(timeout=2)
                try:
                    repository.forget(*pair)
                except ValueError:
                    return False
                return True

            with ThreadPoolExecutor(max_workers=2) as executor:
                accepted = list(executor.map(apply, zip(identifiers, approvals, strict=True)))
            self.assertEqual(sum(accepted), 1)
            self.assertEqual(len(repository.state()["origins"]), 2)


if __name__ == "__main__":
    unittest.main()
