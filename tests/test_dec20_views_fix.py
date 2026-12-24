"""20 Dec 2026: PixelVice views stuck 1-2k vs Vexinta 17k.

Fixes: framing zoom (no narrow strip), creator continuity bonus,
generic AI title rejection, framing QC gate.
"""
import unittest

from src.local_title import title_hook_specific
from src.quality_control import sharp_band_fraction
from src.rank_moments import creator_continuity_bonus
from src.refcopy import gameplay_framing_plan


class FramingPlanTests(unittest.TestCase):
    def test_landscape_full_frame_not_strip(self):
        plan = gameplay_framing_plan(1920, 1080, 720, 1280)
        # Layout B (24 Dec 2026): gameplay ~50.6% of frame height.
        self.assertGreaterEqual(plan["fill_fraction"], 0.50)
        self.assertLessEqual(plan["scaled_w"], int(720 * 1.60) + 2)
        self.assertEqual(plan["crop_w"], 720)

    def test_two_part_game_zone_fills(self):
        # 720x1280 Layout B: face 320 (25%), game zone 960,
        # gameplay band 648 = 50.6% of the full frame height.
        plan = gameplay_framing_plan(1920, 1080, 720, 960,
                                     {"x": 0, "y": 300, "w": 480, "h": 270})
        self.assertGreaterEqual(plan["fill_fraction"], 0.67)
        self.assertEqual(plan["crop_h"], 648)
        # Facecam on left -> gameplay crop taken from the right.
        self.assertEqual(plan["crop_x"], plan["scaled_w"] - 720)

    def test_portrait_unchanged(self):
        plan = gameplay_framing_plan(1080, 1920, 720, 1280)
        self.assertEqual(plan["scaled_w"], 720)
        self.assertEqual(plan["fill_fraction"], 1.0)


class ContinuityTests(unittest.TestCase):
    def test_proven_creators_bonus(self):
        self.assertEqual(creator_continuity_bonus("Typical Gamer"), 8.0)
        self.assertEqual(creator_continuity_bonus("TheBurntPeanut"), 4.0)
        self.assertEqual(creator_continuity_bonus("Ninja"), 0.0)
        self.assertEqual(creator_continuity_bonus(""), 0.0)


class TitleSpecificityTests(unittest.TestCase):
    def test_generic_rejected(self):
        self.assertFalse(title_hook_specific(
            "He did the IMPOSSIBLE in GTA 6 | Typical Gamer"))
        self.assertFalse(title_hook_specific("Insane moment in GTA 6"))

    def test_specific_accepted(self):
        self.assertTrue(title_hook_specific(
            "I attempted an impossible bridge jump in GTA 6"))
        self.assertTrue(title_hook_specific(
            "The GTA 6 cops would not stop chasing him"))


class FramingGateTests(unittest.TestCase):
    def test_strip_fails_full_passes(self):
        strip = [0.5] * 68 + [8.0] * 32
        full = [0.5] * 30 + [8.0] * 70
        self.assertLess(sharp_band_fraction(strip), 0.45)
        self.assertGreaterEqual(sharp_band_fraction(full), 0.45)
        self.assertEqual(sharp_band_fraction([]), 0.0)


if __name__ == "__main__":
    unittest.main()
