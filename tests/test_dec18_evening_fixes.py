"""18 Dec 2026 evening defects (19:30 slot video Q6SAkM9ptO0).

1. Subscribe CTA text clipped at the frame edges. The width-fit from
   the morning fix (d437bb7) must hold at every frame size, including
   narrow ones, and the text says NEXT, not TOMORROW.
2. Gemini/Groq title failure: the fallback title had no series
   episode while the description did. Fallback titles now end with
   "GTA 6 Daily Moment #N" (never truncated away by the 100 cap).
3. Thumbnail hook was the long generic "A standout ... moment from
   ..." template and truncated to "MOMENT FROM …". The generic
   template collapses to a short hook, and the layout shrinks the
   font to 50 px before dropping any word.
"""
import os
import re
import sys
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import shorts_edit
from src.pipeline import get_font, thumbnail_hook, thumbnail_layout
from src.refcopy import build_reference_title


def _fontsize_of(filter_str, text):
    m = re.search(re.escape(text) + r"':fontsize=(\d+)", filter_str)
    assert m, filter_str
    return int(m.group(1))


class CtaFitsEveryFrame(unittest.TestCase):
    def test_cta_inside_frame_at_all_sizes(self):
        from PIL import ImageFont
        for width, height in ((1080, 1920), (720, 1280), (540, 960)):
            f = shorts_edit.brand_filters(21, width, height)
            self.assertIn("SUBSCRIBE FOR THE NEXT GTA 6 MOMENT", f)
            self.assertNotIn("TOMORROW", f)
            size = _fontsize_of(f, shorts_edit.CTA_TEXT)
            text_w = ImageFont.truetype(
                shorts_edit._caption_font(), size).getlength(
                    shorts_edit.CTA_TEXT)
            # text + border (3/side) + box padding (14/side) inside frame
            self.assertLessEqual(text_w + 6 + 28, width + 1, (width, size))


class FallbackTitleSeriesEpisode(unittest.TestCase):
    TOPIC = {"creator_name": "Typical Gamer",
             "game": "Grand Theft Auto VI", "gta_relevant": True,
             "source_title": "GTA 6 gameplay stream"}

    def test_impossible_fallback_carries_episode(self):
        with patch.dict(os.environ, {"PUBLISH_SLOT_IST": "19:30"}):
            title = build_reference_title(
                dict(self.TOPIC), moment={}, today=date(2026, 12, 18))
        self.assertEqual(
            title,
            "He did the IMPOSSIBLE in Grand Theft Auto VI | "
            "Typical Gamer | GTA 6 Daily Moment #3")
        self.assertLessEqual(len(title), 100)

    def test_claim_fallback_carries_episode(self):
        with patch.dict(os.environ, {"PUBLISH_SLOT_IST": "22:30"}):
            title = build_reference_title(
                dict(self.TOPIC),
                moment={"transcript_excerpt": "I got 5 stars just now"},
                today=date(2026, 12, 18))
        self.assertTrue(
            title.endswith("| GTA 6 Daily Moment #4"), title)
        self.assertLessEqual(len(title), 100)

    def test_ai_title_path_unchanged(self):
        topic = dict(self.TOPIC, ai_title="The car landed on his head")
        title = build_reference_title(topic, moment={},
                                      today=date(2026, 12, 18))
        self.assertNotIn("Daily Moment", title)


class ThumbnailHookNotTruncated(unittest.TestCase):
    def test_generic_standout_template_collapses_short(self):
        hook = thumbnail_hook(
            {"title": "A standout Grand Theft Auto VI moment from "
                      "Typical Gamer",
             "creator_name": "Typical Gamer"})
        self.assertEqual(hook, "INSANE GTA 6 MOMENT")
        layout = thumbnail_layout(hook, "Typical Gamer")
        self.assertNotIn("…", " ".join(layout["hook_lines"]))
        self.assertGreaterEqual(layout["hook_size"], 68)

    def test_ai_title_still_wins(self):
        hook = thumbnail_hook(
            {"ai_title": "He screamed in GTA 6",
             "title": "A standout Grand Theft Auto VI moment from "
                      "Typical Gamer"})
        self.assertEqual(hook, "He screamed in GTA 6")

    def test_long_hook_shrinks_before_dropping_words(self):
        # The exact Q6SAkM9ptO0 hook: no ellipsis truncation any more.
        layout = thumbnail_layout(
            "A standout Grand Theft Auto VI moment from Typical Gamer",
            "Typical Gamer")
        joined = " ".join(layout["hook_lines"])
        self.assertNotIn("…", joined)
        self.assertIn("TYPICAL GAMER", joined)
        font = get_font(layout["hook_size"], bold=True)
        for line in layout["hook_lines"]:
            self.assertLessEqual(
                layout["margin_x"] + font.getlength(line), 1080 - 80 + 1,
                line)


if __name__ == "__main__":
    unittest.main()
