import json
import tempfile
import unittest
from pathlib import Path

import ledger
import journal_status


class JournalStatusTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.a = self.root / "a.txt"
        self.a.write_text("original secret demo")
        self.journal = ledger.apply(self.root, {"version": 1, "changes": [
            {"path": "a.txt", "expected_sha256": ledger.digest(self.a.read_bytes()),
             "content": "next"},
            {"path": "new.txt", "expected_sha256": None, "content": "created"},
            {"path": "noop.txt", "expected_sha256": None, "content": None},
        ]})

    def inspect(self):
        return journal_status.inspect_journal(self.root, self.journal)

    def test_applied_and_noop(self):
        before = self.journal.read_bytes()
        report = self.inspect()
        self.assertEqual(report["recorded_status"], "applied")
        self.assertEqual(report["counts"], {"before": 0, "after": 2, "both": 1, "diverged": 0})
        self.assertNotIn("original secret demo", json.dumps(report))
        self.assertEqual(self.journal.read_bytes(), before)
        self.assertEqual(self.a.read_text(), "next")
        self.assertFalse(report["recovery_performed"])

    def test_partial_prepared_and_lock(self):
        record = json.loads(self.journal.read_bytes())
        record["status"] = "prepared"
        self.journal.write_text(json.dumps(record))
        self.a.write_text("original secret demo")
        lock = self.root / ".ledger" / "lock"
        lock.touch()
        report = self.inspect()
        self.assertEqual(report["counts"], {"before": 1, "after": 1, "both": 1, "diverged": 0})
        self.assertTrue(report["lock_present"])
        self.assertTrue(lock.exists())

    def test_human_edit(self):
        self.a.write_text("human edit")
        self.assertEqual(self.inspect()["changes"][0]["matches"], "diverged")
        self.assertEqual(self.a.read_text(), "human edit")

    def test_undo(self):
        ledger.undo(self.root, self.journal)
        report = self.inspect()
        self.assertEqual(report["recorded_status"], "undone")
        self.assertEqual(report["counts"]["before"], 2)

    def test_reject_unsafe_and_duplicate(self):
        record = json.loads(self.journal.read_bytes())
        for path in ("../escape", ".ledger/lock", "a.txt"):
            with self.subTest(path=path):
                record["changes"][1]["path"] = path
                self.journal.write_text(json.dumps(record))
                with self.assertRaises(ledger.Conflict):
                    self.inspect()

    def test_invalid_hash(self):
        record = json.loads(self.journal.read_bytes())
        record["changes"][0]["after_sha256"] = "invalid"
        self.journal.write_text(json.dumps(record))
        with self.assertRaises(ledger.Conflict):
            self.inspect()

    def test_external_journal(self):
        outside = self.root / "journal.json"
        outside.write_bytes(self.journal.read_bytes())
        with self.assertRaises(ledger.Conflict):
            journal_status.inspect_journal(self.root, outside)

    def test_oversized_current_file(self):
        self.a.write_bytes(b"x" * (journal_status.MAX_FILE_BYTES + 1))
        self.assertEqual(self.inspect()["changes"][0]["matches"], "diverged")

    def test_target_symlink(self):
        self.a.unlink()
        try:
            self.a.symlink_to(self.root / "new.txt")
        except (OSError, NotImplementedError):
            self.skipTest("symlink not available")
        with self.assertRaises(ledger.Conflict):
            self.inspect()


if __name__ == "__main__":
    unittest.main()
