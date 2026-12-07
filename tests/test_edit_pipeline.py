import unittest

from src.pipeline import validate_edit_timeline
from src.shorts_edit import uses_gameplay


class EditPipelineTests(unittest.TestCase):
    def test_gameplay_coverage_keeps_intro_and_outro_cards(self):
        total = 24
        footage_beats = [i for i in range(1, total + 1) if uses_gameplay(i, total, True)]
        self.assertEqual(len(footage_beats), 20)
        self.assertNotIn(1, footage_beats)
        self.assertNotIn(3, footage_beats)
        self.assertNotIn(23, footage_beats)
        self.assertNotIn(24, footage_beats)

    def test_timeline_must_have_24_scenes_and_cover_full_video(self):
        scenes = [
            {"scene": i, "start_seconds": (i - 1) * 2, "end_seconds": i * 2}
            for i in range(1, 25)
        ]
        timeline = {"scene_count": 24, "scenes": scenes}
        self.assertEqual(len(validate_edit_timeline(timeline, 48.0)), 24)

    def test_timeline_rejects_missing_scenes(self):
        timeline = {"scene_count": 23, "scenes": [
            {"start_seconds": i * 2, "end_seconds": (i + 1) * 2}
            for i in range(23)
        ]}
        with self.assertRaisesRegex(RuntimeError, "24 timed editorial scenes"):
            validate_edit_timeline(timeline, 46.0)

    def test_timeline_rejects_gaps_and_overlaps(self):
        gap = {"scene_count": 24, "scenes": [
            {"start_seconds": i * 2 + (0.2 if i else 0), "end_seconds": (i + 1) * 2 + 0.2}
            for i in range(24)
        ]}
        with self.assertRaisesRegex(RuntimeError, "invalid or overlapping"):
            validate_edit_timeline(gap, 48.2)

    def test_timeline_rejects_incomplete_video_coverage(self):
        scenes = [
            {"start_seconds": (i - 1) * 2, "end_seconds": i * 2}
            for i in range(1, 25)
        ]
        with self.assertRaisesRegex(RuntimeError, "does not cover"):
            validate_edit_timeline({"scene_count": 24, "scenes": scenes}, 52.0)


if __name__ == "__main__":
    unittest.main()
