"""Exercise the documented user-facing commands in a clean directory."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

REPO = Path(__file__).resolve().parent


class CliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.root = self.base / "demo"
        self.root.mkdir()
        self.env = {
            **os.environ,
            "PYTHONIOENCODING": "utf-8",
            "PYTHONCOERCECLOCALE": "0",
        }
        if os.name != "nt":
            self.env["LC_ALL"] = "C"

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, "-X", "utf8=0", "-X", "warn_default_encoding",
             "-W", "error::EncodingWarning", str(REPO / "ledger.py"),
             "--root", str(self.root), *map(str, args)],
            cwd=self.base, env=self.env, capture_output=True,
            encoding="utf-8", timeout=15,
        )

    def test_documented_example_preview_apply_undo(self):
        example = REPO / "examples" / "hello.json"
        expected = json.loads(example.read_bytes())["changes"][0]["content"].encode("utf-8")
        preview = self.run_cli("preview", example)
        self.assertEqual(preview.returncode, 0, preview.stderr)
        self.assertIn(expected.decode("utf-8").strip(), preview.stdout)
        self.assertEqual(list(self.root.iterdir()), [])
        denied = self.run_cli("apply", example)
        self.assertEqual(denied.returncode, 2, denied.stderr)
        self.assertEqual(list(self.root.iterdir()), [])
        applied = self.run_cli("apply", example, "--approve")
        self.assertEqual(applied.returncode, 0, applied.stderr)
        journal = Path(applied.stdout.strip())
        self.assertEqual((self.root / "hello.txt").read_bytes(), expected)
        self.assertEqual(json.loads(journal.read_bytes())["status"], "applied")
        undone = self.run_cli("undo", journal, "--approve")
        self.assertEqual(undone.returncode, 0, undone.stderr)
        self.assertFalse((self.root / "hello.txt").exists())
        self.assertEqual(json.loads(journal.read_bytes())["status"], "undone")

    def test_utf8_bom_proposal(self):
        plan = self.base / "proposal.json"
        plan.write_bytes(b"\xef\xbb\xbf" + (REPO / "examples" / "hello.json").read_bytes())
        result = self.run_cli("preview", plan)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_malformed_proposals_refuse_without_traceback_or_writes(self):
        plan = self.base / "proposal.json"
        invalid = [
            b"[]",
            b'{"version":1,"changes":[null]}',
            b'{"version":1,"changes":[{}]}',
            b'{"version":1,"changes":[{"path":"hello.txt","content":"ok"}]}',
            b'{"version":1,"changes":[{"path":"hello.txt","expected_sha256":null,"content":"\xff"}]}',
        ]
        for data in invalid:
            with self.subTest(data=data):
                plan.write_bytes(data)
                for command in ("preview", "apply"):
                    args = (command, plan) if command == "preview" else (command, plan, "--approve")
                    result = self.run_cli(*args)
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertNotIn("Traceback", result.stderr)
                    self.assertEqual(list(self.root.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
