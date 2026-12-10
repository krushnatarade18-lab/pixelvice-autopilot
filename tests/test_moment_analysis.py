import unittest

from src.analyze_authorized_clips import natural_moment_window, rank_review_windows
from src.funny_moment_ai import score_window


def _energy_windows(starts, hot_starts, hot_dbfs=-10.0, cold_dbfs=-30.0):
    return [
        {"start_seconds": float(s), "end_seconds": float(s + 2),
         "audio_energy_dbfs": hot_dbfs if s in hot_starts else cold_dbfs}
        for s in starts
    ]


class NaturalMomentWindowTests(unittest.TestCase):
    def test_window_follows_the_funny_part_not_a_fixed_60s(self):
        # Krishna, 10 Dec 2026: no fixed 60 s rule — the Short follows
        # the funny part's natural length (up to 3 min).
        windows = _energy_windows(range(0, 69), set(range(30, 39)))
        peak = {"start_seconds": 34.0, "end_seconds": 36.0}
        start, end = natural_moment_window(windows, [], peak)
        # Hot region is 30-40 s (10 s); the 25 s minimum expands it
        # around the peak centre (35 s).
        self.assertEqual((start, end), (22.5, 47.5))
        self.assertEqual(end - start, 25.0)

    def test_longer_funny_part_keeps_its_natural_length(self):
        windows = _energy_windows(range(0, 69), set(range(30, 69)))
        peak = {"start_seconds": 40.0, "end_seconds": 42.0}
        start, end = natural_moment_window(windows, [], peak)
        self.assertEqual((start, end), (30.0, 70.0))
        self.assertEqual(end - start, 40.0)

    def test_window_never_exceeds_three_minutes(self):
        windows = _energy_windows(range(0, 200), set(range(0, 200)))
        peak = {"start_seconds": 100.0, "end_seconds": 102.0}
        start, end = natural_moment_window(windows, [], peak)
        self.assertEqual(end - start, 180.0)
        self.assertEqual((start, end), (11.0, 191.0))

    def test_no_windows_returns_none(self):
        self.assertIsNone(natural_moment_window(
            [], [], {"start_seconds": 0.0, "end_seconds": 2.0}))


class MomentAnalysisTests(unittest.TestCase):
    def test_reaction_language_can_outrank_loud_noise_only(self):
        windows = [
            {"start_seconds": 0.0, "end_seconds": 2.0, "audio_energy_dbfs": -8.0},
            {"start_seconds": 4.0, "end_seconds": 6.0, "audio_energy_dbfs": -30.0},
        ]
        transcript = [
            {"start": 4.1, "end": 5.7, "text": "Bro, no way, lmao!"},
        ]
        ranked = rank_review_windows(windows, transcript, top_n=2)
        self.assertEqual(ranked[0]["start_seconds"], 4.0)
        self.assertGreater(ranked[0]["ai_highlight_score"], ranked[1]["ai_highlight_score"])
        self.assertIn("lmao", ranked[0]["reaction_cues"])

    def test_top_windows_are_ranked_and_adjacent_overlaps_suppressed(self):
        windows = [
            {"start_seconds": 0.0, "end_seconds": 2.0, "audio_energy_dbfs": -18.0},
            {"start_seconds": 1.0, "end_seconds": 3.0, "audio_energy_dbfs": -12.0},
            {"start_seconds": 4.0, "end_seconds": 6.0, "audio_energy_dbfs": -20.0},
        ]
        ranked = rank_review_windows(windows, [], top_n=3)
        self.assertEqual(len(ranked), 2)
        self.assertEqual(ranked[0]["start_seconds"], 1.0)
        self.assertEqual(ranked[1]["start_seconds"], 4.0)

    def test_score_window_never_claims_funny_is_confirmed(self):
        result = score_window(
            10.0, 12.0, -15.0,
            [{"start": 10.2, "end": 11.8, "text": "That was insane, bro!"}],
        )
        self.assertGreater(result["ai_highlight_score"], 0)
        self.assertFalse(result["funny_moment_confirmed"])
        self.assertTrue(result["review_required"])

    def test_transcript_outside_window_does_not_influence_score(self):
        result = score_window(
            10.0, 12.0, -30.0,
            [{"start": 20.0, "end": 22.0, "text": "LMAO no way"}],
        )
        self.assertEqual(result["reaction_cues"], [])
        self.assertEqual(result["reaction_language_score"], 0.0)


if __name__ == "__main__":
    unittest.main()
