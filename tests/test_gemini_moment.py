"""Gemini funny-moment detector tests (Krishna, 12 Dec 2026).

No network: parsing/validation and the no-key fallback only.
"""
import os
import unittest
from unittest import mock

from src.gemini_moment import detect_gemini_moment, parse_moment


class ParseMomentTests(unittest.TestCase):
    def test_valid_moment(self):
        moment = parse_moment(
            '{"start_seconds": 120, "end_seconds": 165, "score": 88,'
            ' "reason": "He screams as the car flips", "hook": "OH MY GOD"}',
            total_seconds=600)
        self.assertEqual(moment["clip_start_seconds"], 120)
        self.assertEqual(moment["clip_end_seconds"], 165)
        self.assertEqual(moment["score"], 88)

    def test_json_inside_prose(self):
        moment = parse_moment(
            'Here is the moment: {"start_seconds": 10, "end_seconds": 40,'
            ' "score": 75, "reason": "funny", "hook": "wait"} done',
            total_seconds=300)
        self.assertIsNotNone(moment)

    def test_weak_score_rejected(self):
        self.assertIsNone(parse_moment(
            '{"start_seconds": 10, "end_seconds": 40, "score": 45}',
            total_seconds=300))

    def test_garbage_rejected(self):
        self.assertIsNone(parse_moment("no json here", total_seconds=300))
        self.assertIsNone(parse_moment("", total_seconds=300))
        self.assertIsNone(parse_moment(
            '{"start_seconds": 50, "end_seconds": 40, "score": 90}',
            total_seconds=300))

    def test_window_clamped_to_source(self):
        moment = parse_moment(
            '{"start_seconds": 580, "end_seconds": 900, "score": 90}',
            total_seconds=600)
        self.assertLessEqual(moment["clip_end_seconds"], 600)
        self.assertGreaterEqual(
            moment["clip_end_seconds"] - moment["clip_start_seconds"], 15)

    def test_no_key_returns_none(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(detect_gemini_moment("abc123", 600))


if __name__ == "__main__":
    unittest.main()
