import unittest

from src.funny_moment_ai import score_window


class FunnyMomentAIScoringTests(unittest.TestCase):
    def test_reaction_language_and_audio_are_scored(self):
        result = score_window(
            10, 12, -8,
            [{"start": 10.2, "end": 11.7, "text": "Bro, no way! LMAO"}]
        )
        self.assertGreater(result["ai_highlight_score"], 50)
        self.assertIn("no way", result["reaction_cues"])
        self.assertFalse(result["funny_moment_confirmed"])
        self.assertTrue(result["review_required"])

    def test_unrelated_speech_is_not_confirmed_funny(self):
        result = score_window(
            0, 2, -30,
            [{"start": 0, "end": 1.5, "text": "The weather is nice today"}]
        )
        self.assertEqual(result["reaction_cues"], [])
        self.assertFalse(result["funny_moment_confirmed"])
        self.assertTrue(result["review_required"])

    def test_only_overlapping_transcript_segments_are_used(self):
        result = score_window(
            10, 12, -20,
            [{"start": 20, "end": 22, "text": "No way, bro!"}]
        )
        self.assertEqual(result["transcript_excerpt"], "")
        self.assertEqual(result["reaction_cues"], [])


if __name__ == "__main__":
    unittest.main()
