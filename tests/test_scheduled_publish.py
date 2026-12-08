import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from src import pipeline


class ScheduledPublishAtTests(unittest.TestCase):
    def test_morning_run_schedules_same_day_2200_ist(self):
        # 10:00 IST = 04:30 UTC.
        now = datetime(2026, 12, 9, 4, 30, tzinfo=timezone.utc)
        self.assertEqual(pipeline.scheduled_publish_at(now), "2026-12-09T16:30:00Z")

    def test_late_run_schedules_next_day_2200_ist(self):
        # 22:30 IST = 17:00 UTC.
        now = datetime(2026, 12, 9, 17, 0, tzinfo=timezone.utc)
        self.assertEqual(pipeline.scheduled_publish_at(now), "2026-12-10T16:30:00Z")

    def test_exactly_2200_ist_rolls_to_next_day(self):
        now = datetime(2026, 12, 9, 16, 30, tzinfo=timezone.utc)
        self.assertEqual(pipeline.scheduled_publish_at(now), "2026-12-10T16:30:00Z")

    def test_scheduled_mode_is_private_with_publish_at(self):
        with patch.object(pipeline, "PUBLISH_MODE", "scheduled"):
            status, publish_at = pipeline.upload_status()
        self.assertEqual(status["privacyStatus"], "private")
        self.assertEqual(status["publishAt"], publish_at)
        self.assertTrue(publish_at.endswith("T16:30:00Z"))
        self.assertIs(status["selfDeclaredMadeForKids"], False)

    def test_public_mode_has_no_publish_at(self):
        with patch.object(pipeline, "PUBLISH_MODE", "public"):
            status, publish_at = pipeline.upload_status()
        self.assertEqual(status["privacyStatus"], "public")
        self.assertIsNone(publish_at)
        self.assertNotIn("publishAt", status)

    def test_private_mode_has_no_publish_at(self):
        with patch.object(pipeline, "PUBLISH_MODE", "private"):
            status, publish_at = pipeline.upload_status()
        self.assertEqual(status["privacyStatus"], "private")
        self.assertIsNone(publish_at)
        self.assertNotIn("publishAt", status)


if __name__ == "__main__":
    unittest.main()
