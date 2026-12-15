import contextlib
import io
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from tools import check_public as checker


SCRIPT = Path(checker.__file__).resolve()
OBJECT = b"1" * 40


class PublicationCheckTests(unittest.TestCase):
    def test_public_text_and_checker_source(self):
        self.assertIsNone(checker.content_issue("Cortex notes\nUTF-8: ölçüm.\n".encode()))
        for source in (SCRIPT, Path(__file__)):
            self.assertIsNone(checker.content_issue(source.read_bytes()), source.name)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workflow = root / ".github" / "workflows" / "check.yml"
            workflow.parent.mkdir(parents=True)
            workflow.write_text("name: check\n", encoding="utf-8")
            (root / ".gitignore").write_text("__pycache__/\n", encoding="utf-8")
            self.assertEqual(checker.scan(root), (False, 2, []))

    def test_text_detectors(self):
        values = [
            ("sk" + "-" + "q" * 32, "possible credential"),
            ("GH" + "P_" + "q" * 32, "possible credential"),
            ("-" * 5 + "BEGIN " + "PRIVATE " + "KEY" + "-" * 5, "possible credential"),
            ("api" + "_key = " + "q" * 12, "possible credential"),
            ("client" + '_secret: "' + "q" * 8 + '?$"', "possible credential"),
            ("bear" + "er " + "q" * 24, "possible credential"),
            ("/".join(("", "home", "x")), "absolute user path"),
            ("\\".join(("X:", "Users", "example-user", "file")), "absolute user path"),
            ("literal" + "@" + "domain" + ".invalid", "email address"),
        ]
        for text, expected in values:
            with self.subTest(issue=expected):
                self.assertEqual(checker.content_issue(text.encode()), expected)
        self.assertIsNone(checker.content_issue(b"API_KEY = $" b"{PROVIDED_KEY}\n"))
        self.assertIsNone(checker.content_issue(b'API_KEY = "your-api-key"\n'))
        self.assertIsNone(checker.content_issue("https://example.invalid/home/help".encode()))
        self.assertEqual(checker.content_issue(bytes(range(8))), "binary or non-UTF-8 file")

    def test_archive_prunes_private_generated_and_unapproved_paths(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for name in (".env.local", "nested/traces/events", "dist/published",
                         "cache/binary.gguf", ".unknown/state"):
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("fixture", encoding="utf-8")
            indexed, count, issues = checker.scan(root)
            self.assertFalse(indexed)
            self.assertEqual(count, 5)
            self.assertCountEqual([issue for _, issue in issues], [
                "private data path", "private data path", "generated artifact or binary path",
                "generated artifact or binary path", "unapproved dot path",
            ])

    def test_symlink_is_rejected_without_reading_target(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            try:
                (root / "alias").symlink_to(root / "missing")
            except OSError:
                self.skipTest("cannot create symbolic links")
            with patch.object(checker, "read_entry") as read_entry:
                self.assertEqual(checker.scan(root), (False, 1, [(1, "symbolic link")]))
            read_entry.assert_not_called()

    def test_index_reads_recorded_blobs_and_rejects_nonregular_entries(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / ".git").mkdir()
            (root / "recorded.txt").write_text("Clean working copy.\n", encoding="utf-8")
            listing = b"".join(
                mode + b" " + OBJECT + b" " + stage + b"\t" + name + b"\0"
                for mode, stage, name in (
                    (b"100644", b"0", b"recorded.txt"), (b"120000", b"0", b"alias"),
                    (b"160000", b"0", b"module"), (b"100644", b"2", b"merge"),
                )
            )
            staged = ("/".join(("", "home", "example-user")) + "\n").encode()
            with patch.object(checker, "git", side_effect=[b"\n", listing, b"19\n", staged]) as git:
                self.assertEqual(checker.scan(root), (True, 4, [
                    (1, "absolute user path"), (2, "symbolic link"), (3, "unsupported index entry"),
                    (4, "unmerged index entry"),
                ]))
                self.assertEqual(git.call_args.args, (root, "cat-file", "blob", OBJECT.decode()))
                self.assertEqual(git.call_count, 4)

    def test_bounded_read(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(checker, "MAX_BYTES", 3):
            root = Path(temp)
            (root / "long.txt").write_bytes(b"1234")
            self.assertEqual(checker.scan(root), (False, 1, [(1, "file exceeds scan size limit")]))
            with patch.object(checker, "git", return_value=b"4") as git:
                self.assertIsNone(checker.read_entry(root, OBJECT.decode(), True))
            self.assertEqual(git.call_count, 1)

    def test_cli_output_omits_detected_names_and_values(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            name = "literal" + "@" + "domain" + ".invalid"
            value = "sk" + "-" + "q" * 32
            (root / name).write_text("example", encoding="utf-8")
            (root / "example.txt").write_text(value, encoding="utf-8")
            result = subprocess.run(
                [sys.executable, "-B", str(SCRIPT), temp],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(result.returncode, 1)
            self.assertIn("failed for 2 of 2", result.stderr)
            self.assertNotIn(name, result.stdout + result.stderr)
            self.assertNotIn(value, result.stdout + result.stderr)
            self.assertNotIn(temp, result.stdout + result.stderr)

    def test_missing_or_empty_root_does_not_pass(self):
        with tempfile.TemporaryDirectory() as temp, contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(checker.main([temp]), 2)
            self.assertEqual(checker.main([str(Path(temp) / "missing")]), 2)


if __name__ == "__main__":
    unittest.main()
