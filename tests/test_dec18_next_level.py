"""Next-level AI (Krishna, 18 Dec 2026): whole-video Gemini scan,
top-3 moments per window, hook-weighted scoring, 3-word thumbnail."""
import os
import unittest
from unittest import mock

from src.gemini_moment import (parse_moments, scan_windows,
                               gemini_thumbnail_hook)
from src.pipeline import short_thumbnail_hook, thumbnail_layout


class ScanWindowTests(unittest.TestCase):
    def test_short_video_one_window(self):
        self.assertEqual(scan_windows(1500), [(0.0, 1500.0)])

    def test_live_stream_four_windows_two_hours(self):
        windows = scan_windows(4 * 3600)
        self.assertEqual(len(windows), 4)
        self.assertEqual(windows[-1], (5400.0, 7200.0))

    def test_env_can_shrink_scan(self):
        with mock.patch.dict(os.environ, {"GEMINI_MAX_WINDOWS": "2"}):
            self.assertEqual(len(scan_windows(7200)), 2)


class ParseMomentsTests(unittest.TestCase):
    def test_top3_sorted_hook_weighted(self):
        text = ('[{"start_seconds": 100, "end_seconds": 130, "score": 80,'
                ' "hook_score": 95, "payoff_score": 85, "reason": "a", "hook": "wow"},'
                ' {"start_seconds": 400, "end_seconds": 430, "score": 90,'
                ' "hook_score": 60, "payoff_score": 95, "reason": "b", "hook": "oh"}]')
        moments = parse_moments(text, total_seconds=1800)
        self.assertEqual(len(moments), 2)
        # Hook king: the 95-hook moment outranks the higher raw score.
        self.assertEqual(moments[0]["clip_start_seconds"], 100)

    def test_weak_hook_rejected(self):
        text = ('[{"start_seconds": 10, "end_seconds": 40, "score": 95,'
                ' "hook_score": 40, "payoff_score": 99, "reason": "slow"}]')
        self.assertEqual(parse_moments(text, total_seconds=1800), [])

    def test_relative_timestamps_shifted_into_window(self):
        text = ('[{"start_seconds": 120, "end_seconds": 150, "score": 88,'
                ' "hook_score": 90, "payoff_score": 85, "reason": "late gem"}]')
        moments = parse_moments(text, total_seconds=7200,
                                window_start=3600, window_end=5400)
        self.assertEqual(moments[0]["clip_start_seconds"], 3720)

    def test_overlap_deduped_and_length_capped_60(self):
        text = ('[{"start_seconds": 100, "end_seconds": 300, "score": 88,'
                ' "hook_score": 90, "payoff_score": 85},'
                ' {"start_seconds": 120, "end_seconds": 150, "score": 70,'
                ' "hook_score": 80, "payoff_score": 70}]')
        moments = parse_moments(text, total_seconds=1800)
        self.assertEqual(len(moments), 1)
        self.assertLessEqual(
            moments[0]["clip_end_seconds"] - moments[0]["clip_start_seconds"], 60)


class ThumbnailHookTests(unittest.TestCase):
    def test_gemini_designed_text_capped_3_words(self):
        topic = {"thumbnail_text": "HE SCREAMED SO LOUD"}
        self.assertEqual(short_thumbnail_hook(topic), "HE SCREAMED SO")

    def test_title_derived_max_3_words_no_stopwords(self):
        topic = {"ai_title": "He screamed in the GTA 6 car"}
        hook = short_thumbnail_hook(topic)
        self.assertLessEqual(len(hook.split()), 3)
        self.assertNotIn(" THE ", f" {hook} ")

    def test_layout_scale2_fits_2160(self):
        layout = thumbnail_layout("HE SCREAMED!", "Typical Gamer", scale=2)
        self.assertLessEqual(layout["hook_bottom"], 3840)
        self.assertEqual(layout["margin_x"], 160)

    def test_gemini_thumbnail_no_key_none(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(gemini_thumbnail_hook("c", "GTA 6", "r", "h"))


if __name__ == "__main__":
    unittest.main()
