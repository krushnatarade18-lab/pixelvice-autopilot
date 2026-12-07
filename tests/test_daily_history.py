import json
import tempfile
import unittest
from pathlib import Path

from src.daily_history import (
    already_done,
    find_entry,
    load_history,
    make_fingerprint,
    record,
)


class DailyHistoryTests(unittest.TestCase):
    def test_state_file_created_on_first_use(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            state_file = root / "state" / "daily_history.json"
            self.assertFalse(state_file.exists())
            self.assertFalse(already_done("a" * 64, root=root))
            # A read alone does not create the file; the first record does.
            self.assertFalse(state_file.exists())
            self.assertTrue(record("a" * 64, {"status": "published", "title": "Test"}, root=root))
            self.assertTrue(state_file.exists())
            payload = json.loads(state_file.read_text(encoding="utf-8"))
            self.assertEqual(len(payload["runs"]), 1)
            self.assertTrue(state_file.read_text(encoding="utf-8").endswith("\n"))

    def test_already_done_false_then_true_after_record(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            fingerprint = make_fingerprint("clip.mp4", 2.0, 8.0, "A moment")
            self.assertFalse(already_done(fingerprint, root=root))
            record(fingerprint, {"status": "published", "title": "A moment", "video_id": "vid1"}, root=root)
            self.assertTrue(already_done(fingerprint, root=root))
            self.assertFalse(already_done("b" * 64, root=root))

    def test_record_returns_false_on_duplicate_and_does_not_duplicate_entries(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            fingerprint = make_fingerprint("clip.mp4", 2.0, 8.0, "A moment")
            self.assertTrue(record(fingerprint, {"status": "published", "title": "A moment"}, root=root))
            self.assertFalse(record(fingerprint, {"status": "published", "title": "A moment"}, root=root))
            self.assertFalse(record(fingerprint, {"status": "attempted", "title": "A moment"}, root=root))
            payload = load_history(root=root)
            self.assertEqual(len(payload["runs"]), 1)
            self.assertEqual(payload["runs"][0]["status"], "published")

    def test_recorded_entry_carries_status_title_video_id_and_timestamp(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            record("c" * 64, {
                "status": "published",
                "title": "A moment",
                "video_id": "vid9",
                "recorded_at_utc": "2026-12-07T00:00:00+00:00",
            }, root=root)
            entry = find_entry("c" * 64, root=root)
            self.assertEqual(entry["content_fingerprint"], "c" * 64)
            self.assertEqual(entry["status"], "published")
            self.assertEqual(entry["title"], "A moment")
            self.assertEqual(entry["video_id"], "vid9")
            self.assertEqual(entry["recorded_at_utc"], "2026-12-07T00:00:00+00:00")

    def test_record_without_video_id_omits_it(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            record("d" * 64, {"status": "attempted", "title": "A moment"}, root=root)
            entry = find_entry("d" * 64, root=root)
            self.assertNotIn("video_id", entry)
            self.assertTrue(entry["recorded_at_utc"])

    def test_record_rejects_unknown_status(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with self.assertRaises(ValueError):
                record("e" * 64, {"status": "bogus", "title": "A moment"}, root=root)
            self.assertFalse(already_done("e" * 64, root=root))

    def test_invalid_or_corrupt_json_raises_runtime_error(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            state_file = root / "state" / "daily_history.json"
            state_file.parent.mkdir(parents=True)
            state_file.write_text("{not valid json", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "state file is invalid"):
                already_done("a" * 64, root=root)
            with self.assertRaisesRegex(RuntimeError, "state file is invalid"):
                record("a" * 64, {"status": "published", "title": "A moment"}, root=root)
            state_file.write_text('{"runs": "wrong"}', encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "state file is invalid"):
                load_history(root=root)

    def test_fingerprint_is_stable_and_changes_with_title_or_timestamps(self):
        first = make_fingerprint("clip.mp4", 2.0, 8.0, "A moment")
        self.assertEqual(len(first), 64)
        self.assertEqual(first, make_fingerprint("clip.mp4", 2.0, 8.0, "A moment"))
        # Rounding to 2 decimals: sub-centisecond differences do not change it.
        self.assertEqual(first, make_fingerprint("clip.mp4", 2.001, 8.0, "A moment"))
        self.assertNotEqual(first, make_fingerprint("clip.mp4", 2.0, 8.0, "A different moment"))
        self.assertNotEqual(first, make_fingerprint("clip.mp4", 3.0, 8.0, "A moment"))
        self.assertNotEqual(first, make_fingerprint("clip.mp4", 2.0, 9.0, "A moment"))
        self.assertNotEqual(first, make_fingerprint("other.mp4", 2.0, 8.0, "A moment"))

    def test_record_with_root_override_writes_to_given_root(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            other = Path(td) / "elsewhere"
            record("f" * 64, {"status": "skipped_duplicate", "title": "A moment"}, root=other)
            self.assertTrue((other / "state" / "daily_history.json").exists())
            self.assertFalse((root / "state" / "daily_history.json").exists())
            self.assertTrue(already_done("f" * 64, root=other))
            self.assertFalse(already_done("f" * 64, root=root))

    def test_module_imports_as_top_level_module(self):
        import sys
        src_dir = str(Path(__file__).resolve().parents[1] / "src")
        sys.path.insert(0, src_dir)
        try:
            import daily_history
            self.assertTrue(callable(daily_history.make_fingerprint))
            self.assertTrue(callable(daily_history.already_done))
            self.assertTrue(callable(daily_history.record))
        finally:
            sys.path.remove(src_dir)
            sys.modules.pop("daily_history", None)


if __name__ == "__main__":
    unittest.main()
