"""MrBeast caption layer (18 Dec 2026, Krishna approved).

2-4 bold words, spoken word yellow + pop, thick black outline, safe
area, ASS burn timed to Whisper words. Replaces the small top word
captions; legacy style stays behind PIXELVICE_CAPTION_STYLE=legacy.
"""

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from src.mrbeast_captions import (
    YELLOW, ass_filter, build_ass, caption_y, group_words, write_ass,
)


def words(*specs):
    return [{"word": w, "start": s, "end": e} for w, s, e in specs]


SAMPLE = words(
    ("oh", 0.0, 0.2), ("my", 0.2, 0.4), ("god", 0.4, 0.7),
    ("he", 0.7, 0.9), ("actually", 0.9, 1.3), ("did", 1.3, 1.5),
    ("it.", 1.5, 1.9), ("no", 3.0, 3.3), ("way", 3.3, 3.7),
)


class GroupingTests(unittest.TestCase):
    def test_groups_of_at_most_four_words(self):
        groups = group_words(SAMPLE)
        self.assertTrue(all(1 <= len(g) <= 4 for g in groups))
        self.assertEqual([len(g) for g in groups], [4, 3, 2])

    def test_gap_and_punctuation_break_groups(self):
        groups = group_words(SAMPLE)
        # "it." ends its group; the 1.1s gap before "no" starts a new one.
        self.assertEqual(groups[1][-1]["word"], "it.")
        self.assertEqual(groups[2][0]["word"], "no")

    def test_long_words_break_before_overflow(self):
        long_words = words(("extraordinary", 0, .4), ("unbelievable", .4, .8),
                           ("moment", .8, 1.1))
        groups = group_words(long_words)
        self.assertTrue(all(
            sum(len(w["word"]) + 1 for w in g) <= 25 for g in groups))

    def test_empty_input(self):
        self.assertEqual(group_words([]), [])
        self.assertEqual(group_words(None), [])
        self.assertEqual(build_ass([], 1080, 1920), "")


class AssScriptTests(unittest.TestCase):
    def setUp(self):
        self.ass = build_ass(SAMPLE, 1080, 1920)
        self.events = [ln for ln in self.ass.splitlines()
                       if ln.startswith("Dialogue:")]

    def test_one_event_per_spoken_word(self):
        self.assertEqual(len(self.events), len(SAMPLE))

    def test_spoken_word_yellow_with_pop_others_white(self):
        first = self.events[0]
        self.assertIn(YELLOW, first)
        self.assertIn("\\fscx118", first)
        self.assertIn("\\t(0,120,", first)
        # Highlight moves: event 2 yellows MY, OH is plain again.
        self.assertIn("OH {\\c" + YELLOW, self.events[1])
        self.assertEqual(self.events[1].count(YELLOW), 1)

    def test_bold_thick_outline_no_box(self):
        style = [ln for ln in self.ass.splitlines()
                 if ln.startswith("Style: MrBeast")][0]
        fields = style.split(",")
        self.assertEqual(fields[7], "-1")          # Bold
        self.assertGreaterEqual(int(fields[16]), 6)  # Outline px @1920
        self.assertEqual(fields[15], "1")          # BorderStyle: outline

    def test_safe_area_position(self):
        y = caption_y(1920)
        self.assertGreater(y, int(1920 * 0.6))     # below centre words
        self.assertLess(y, int(1920 * 0.82))       # above CTA at 86%
        self.assertIn(f"\\pos(540,{y})", self.events[0])
        # Facecam layout pushes down but never into the CTA zone.
        self.assertLessEqual(caption_y(1920, facecam_zone_h=1500),
                             int(1920 * 0.78))

    def test_uppercase_and_escaping(self):
        ass = build_ass(words(("it's", 0, .3), ("{wow}", .3, .6)),
                        1080, 1920)
        self.assertIn("IT'S", ass)
        self.assertIn("\\{WOW\\}", ass)

    def test_event_timing_follows_whisper(self):
        self.assertIn("0:00:00.00,0:00:00.20", self.events[0])
        # Last word holds 0.25s past its end, never into the next group
        # (which starts at 3.0s).
        self.assertIn("0:00:01.50,0:00:02.15", self.events[6])


class FilterAndRenderTests(unittest.TestCase):
    def test_filter_escapes_path(self):
        filt = ass_filter("/tmp/a b/c:d.ass")
        self.assertIn("ass=filename='/tmp/a b/c\\:d.ass'", filt)

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg not available")
    def test_ass_burns_in_ffmpeg(self):
        with tempfile.TemporaryDirectory() as tmp:
            ass_path = write_ass(Path(tmp) / "cap.ass", SAMPLE, 540, 960)
            self.assertIsNotNone(ass_path)
            out = Path(tmp) / "out.mp4"
            proc = subprocess.run(
                ["ffmpeg", "-y", "-f", "lavfi",
                 "-i", "color=c=blue:s=540x960:d=4:r=30",
                 "-vf", ass_filter(ass_path),
                 "-c:v", "libx264", "-pix_fmt", "yuv420p", str(out)],
                capture_output=True, text=True, timeout=120)
            self.assertEqual(proc.returncode, 0, proc.stderr[-2000:])
            self.assertGreater(out.stat().st_size, 0)


if __name__ == "__main__":
    unittest.main()
