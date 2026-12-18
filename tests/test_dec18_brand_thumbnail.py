"""18 Dec 2026 morning-video defects (xDG0vn3W-IQ).

1. Subscribe CTA ran off both edges ("SCRIBE FOR TOMORROW'S GTA 6 MOM"
   showed) because fontsize came from height alone. Now width-fit, and
   the text says NEXT, not TOMORROW (3 videos/day since 18 Dec).
2. Thumbnail PIXELVICE / creator text crowded each other and the hook
   could reach 4 lines into the badge. Now a clear gap, max 3 lines,
   everything inside the frame.
"""
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import shorts_edit
from src.pipeline import get_font, thumbnail_layout


def _fontsize_of(filter_str, text):
    m = re.search(re.escape(text) + r"':fontsize=(\d+)", filter_str)
    assert m, filter_str
    return int(m.group(1))


class BrandFilterWidthFit(unittest.TestCase):
    def test_cta_text_says_next_not_tomorrow(self):
        f = shorts_edit.brand_filters(21, 1080, 1920)
        self.assertIn("SUBSCRIBE FOR THE NEXT GTA 6 MOMENT", f)
        self.assertNotIn("TOMORROW", f)

    def test_cta_fits_frame_width_with_box_and_margin(self):
        for width, height in ((1080, 1920), (720, 1280)):
            f = shorts_edit.brand_filters(21, width, height)
            size = _fontsize_of(f, shorts_edit.CTA_TEXT)
            from PIL import ImageFont
            text_w = ImageFont.truetype(
                shorts_edit._caption_font(), size).getlength(shorts_edit.CTA_TEXT)
            # text + box padding (14/side) + margin (48/side) inside frame
            self.assertLessEqual(text_w + 28 + 96, width + 1)
            self.assertGreaterEqual(size, 24)  # still readable

    def test_series_pill_fits_frame_width(self):
        for width, height in ((1080, 1920), (720, 1280)):
            f = shorts_edit.brand_filters(21, width, height)
            size = _fontsize_of(f, shorts_edit.PILL_TEXT)
            from PIL import ImageFont
            text_w = ImageFont.truetype(
                shorts_edit._caption_font(), size).getlength(shorts_edit.PILL_TEXT)
            # x=36 left offset + box padding (12/side) + right margin
            self.assertLessEqual(36 + text_w + 24, width - 36 + 1)

    def test_fit_helper_never_grows_font(self):
        self.assertEqual(
            shorts_edit.fit_drawtext_fontsize("GTA 6", 40, 1080), 40)


class ThumbnailLayoutBounds(unittest.TestCase):
    CASES = [
        ("He screamed in GTA 6", "Typical Gamer"),
        ("Mud Racing in GTA 6! (Fastest Vehicles) And More Crazy "
         "Stuff Happens Here Today", "TheBurntPeanut"),
        ("SUPERCALIFRAGILISTICEXPIALIDOCIOUS MOMENT",
         "A VERY LONG CREATOR NAME HERE"),
        ("GTA 6", ""),
    ]

    def test_brand_creator_clear_gap(self):
        for hook, creator in self.CASES:
            layout = thumbnail_layout(hook, creator)
            gap = layout["creator"]["y"] - layout["brand"]["bottom"]
            self.assertGreaterEqual(gap, 24, (hook, creator))

    def test_creator_name_inside_frame(self):
        for hook, creator in self.CASES:
            layout = thumbnail_layout(hook, creator)
            if not creator:
                continue
            w = get_font(layout["creator"]["size"], bold=True).getlength(
                layout["creator"]["text"])
            self.assertLessEqual(layout["creator"]["x"] + w, 1080 - 80 + 1)

    def test_hook_max_3_lines_inside_frame_above_badge(self):
        for hook, creator in self.CASES:
            layout = thumbnail_layout(hook, creator)
            self.assertLessEqual(len(layout["hook_lines"]), 3)
            font = get_font(layout["hook_size"], bold=True)
            for line in layout["hook_lines"]:
                self.assertLessEqual(
                    layout["margin_x"] + font.getlength(line), 1080 - 80 + 1,
                    line)
            # Hook block ends clear of the GTA 6 badge.
            self.assertLessEqual(layout["hook_bottom"],
                                 layout["badge"]["y"] - 40)


if __name__ == "__main__":
    unittest.main()
