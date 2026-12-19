import unittest
from src.retention_engine import (boss_video_filter, pattern_interrupt_times,
                                  swipe_gate_score, zoom_expression)


class RetentionEngineTests(unittest.TestCase):
    def test_interrupts_every_2s_snapped_to_words(self):
        words = [{"start": s} for s in (2.1, 4.05, 6.2, 8.0, 10.1, 12.0)]
        times = pattern_interrupt_times(20, words)
        self.assertGreaterEqual(len(times), 6)
        self.assertTrue(all(b - a >= 1.4 for a, b in zip(times, times[1:])))

    def test_short_video_no_interrupts(self):
        self.assertEqual(pattern_interrupt_times(5), [])

    def test_zoom_subtle_mature(self):
        z = zoom_expression(20, [2.0, 4.0])
        self.assertIn("exp(-pow(t/0.55,2))", z)  # cold open
        self.assertNotIn("0.14", z)  # no cartoon 14% punch

    def test_boss_filter_loop_and_grade(self):
        f = boss_video_filter(20, [2.0, 4.0], 1080, 1920)
        self.assertIn("looptail", f)
        self.assertIn("scale=1080:1920", f)
        self.assertIn("cas=0.55", f)

    def test_swipe_score_strong_beats_weak(self):
        strong = swipe_gate_score(0.95, -20, 110)
        weak = swipe_gate_score(0.1, -42, 35)
        self.assertGreater(strong, 80)
        self.assertLess(weak, 42)


if __name__ == "__main__":
    unittest.main()
