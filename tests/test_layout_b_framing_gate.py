"""Layout B framing gate (25 Dec 2026, run #106).

Layout B geometry puts gameplay at 50.6% of frame height, but the
sharp-band proxy measured 33/24/40% on real renders because smooth
gameplay rows (sky, water, dark walls) break the contiguous band.
The gate now uses the render plan geometry at the same 45% bar;
the sharp measure stays as a sanity note. Without geometry the
sharp-band fallback still rejects a strip.
"""
import unittest
from unittest.mock import patch

from src.quality_control import check_framing


class GeometryFramingGateTests(unittest.TestCase):
    def test_layout_b_geometry_passes_despite_smooth_sharp_band(self):
        with patch("src.quality_control.measure_framing_band",
                   return_value=0.33):
            ok, fraction, reason = check_framing(
                "x.mp4", geometry_fraction=0.506)
        self.assertTrue(ok)
        self.assertAlmostEqual(fraction, 0.506)
        self.assertIn("51%", reason)

    def test_strip_geometry_still_fails(self):
        with patch("src.quality_control.measure_framing_band",
                   return_value=0.32):
            ok, fraction, _ = check_framing(
                "x.mp4", geometry_fraction=0.316)
        self.assertFalse(ok)
        self.assertAlmostEqual(fraction, 0.316)

    def test_no_geometry_falls_back_to_sharp_band(self):
        with patch("src.quality_control.measure_framing_band",
                   return_value=0.32):
            ok, _, _ = check_framing("x.mp4")
        self.assertFalse(ok)
        with patch("src.quality_control.measure_framing_band",
                   return_value=0.50):
            ok, _, _ = check_framing("x.mp4")
        self.assertTrue(ok)

    def test_bad_geometry_value_falls_back(self):
        with patch("src.quality_control.measure_framing_band",
                   return_value=0.50):
            ok, fraction, _ = check_framing(
                "x.mp4", geometry_fraction="junk")
        self.assertTrue(ok)
        self.assertAlmostEqual(fraction, 0.50)


if __name__ == "__main__":
    unittest.main()
