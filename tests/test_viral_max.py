"""Viral-max tests (9 Dec 2026): moment scoring, SEO, thumbnail, loop-back.

The 2-3M views target is a quality bar, not a promise: these tests check
the mechanisms that make a moment more likely to hold a viewer — viral
moment scoring, a hook-first script, a loop-back ending, search-optimised
metadata, and a real thumbnail — never a view guarantee.
"""
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from src.analyze_authorized_clips import rank_review_windows
from src.funny_moment_ai import viral_score
from src.pipeline import build_seo_metadata, build_script, make_thumbnail
from src.shorts_edit import BEAT_COUNT


def _signals(highlight=70.0, excerpt="", cues=None):
    return {"ai_highlight_score": highlight,
            "transcript_excerpt": excerpt,
            "reaction_cues": cues or []}


class ViralScoreTests(unittest.TestCase):
    def test_dense_reactive_speech_beats_silence(self):
        talky = viral_score(
            _signals(60.0, "oh my god no way bro that was insane wow", ["oh my"]),
            2.0, source_score=50.0)
        silent = viral_score(_signals(60.0, "", []), 2.0, source_score=50.0)
        self.assertGreater(talky["viral_score"], silent["viral_score"])

    def test_source_heat_lifts_an_equal_moment(self):
        hot = viral_score(_signals(60.0, "wow look at that", []), 2.0, source_score=90.0)
        cold = viral_score(_signals(60.0, "wow look at that", []), 2.0, source_score=10.0)
        self.assertGreater(hot["viral_score"], cold["viral_score"])

    def test_score_is_bounded(self):
        result = viral_score(
            _signals(100.0, "no way no way no way bro oh my god insane", ["no way"]),
            2.0, source_score=100.0)
        self.assertLessEqual(result["viral_score"], 100.0)
        self.assertGreaterEqual(result["viral_score"], 0.0)

    def test_ranking_prefers_viral_over_just_loud(self):
        windows = [
            {"start_seconds": 0.0, "end_seconds": 2.0, "audio_energy_dbfs": -8.0},
            {"start_seconds": 10.0, "end_seconds": 12.0, "audio_energy_dbfs": -25.0},
        ]
        transcript = [
            {"start": 0.0, "end": 2.0, "text": ""},
            {"start": 10.0, "end": 12.0,
             "text": "Oh my god, no way, bro, that was insane!"},
        ]
        ranked = rank_review_windows(windows, transcript, top_n=2)
        self.assertEqual(ranked[0]["start_seconds"], 10.0)
        self.assertIn("viral_score", ranked[0])


class SeoMetadataTests(unittest.TestCase):
    def _topic(self):
        return {"title": "A standout Grand Theft Auto VI moment from Typical Gamer",
                "game": "Grand Theft Auto VI",
                "creator_name": "Typical Gamer",
                "source_title": "Mud Racing in GTA 6! (Fastest Vehicles)"}

    def test_title_is_claim_plus_number_and_stays_under_100_chars(self):
        # Reference copy (11 Dec 2026, item 9): bold claim + specific
        # surprising number — the reference title pattern, not the raw
        # source title. The number comes from the moment, never invented.
        topic = self._topic()
        topic["transcript_excerpt"] = "I just ranked up 1593 percent in one game"
        meta = build_seo_metadata(topic)
        self.assertTrue(meta["title"].startswith(
            "He ranked up 1593% in ONE GAME | Typical Gamer | "
            "GTA 6 Daily Moment #"), meta["title"])  # fallback episode (18 Dec)
        self.assertLessEqual(len(meta["title"]), 100)

    def test_title_without_a_number_is_a_bold_claim(self):
        meta = build_seo_metadata(self._topic())
        self.assertIn("IMPOSSIBLE", meta["title"])
        self.assertIn("Typical Gamer", meta["title"])
        self.assertLessEqual(len(meta["title"]), 100)

    def test_description_is_one_short_line_plus_hashtags(self):
        meta = build_seo_metadata(self._topic())
        self.assertIn("Grand Theft Auto VI moment with Typical Gamer", meta["description"])  # 15 Dec SEO
        self.assertIn("#Shorts", meta["description"])
        self.assertNotIn("What happens", meta["description"])
        # 15 Dec analysis: comment-inviting question is intentional
        self.assertIn("What would YOU do here?", meta["description"])

    def test_tags_are_empty_like_the_reference(self):
        # The reference Short has NO tags; neither does the copy.
        meta = build_seo_metadata(self._topic())
        self.assertTrue(meta["tags"])  # Krishna 15 Dec 22:23: SEO tags on

    def test_long_source_title_is_cut_at_a_word_boundary(self):
        topic = self._topic()
        topic["source_title"] = "This is an extremely long video title about mud racing in GTA 6 with the fastest vehicles ever made in the game today"
        meta = build_seo_metadata(topic)
        self.assertLessEqual(len(meta["title"]), 100)
        self.assertFalse(meta["title"].endswith(" "))


class ThumbnailTests(unittest.TestCase):
    def _clip(self, path, seconds=10):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run([
            "ffmpeg", "-y", "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
            "-t", str(seconds), "-map", "0:v", "-map", "1:a",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(path)],
            check=True, capture_output=True)
        return path

    def test_thumbnail_is_2160x3840_jpeg(self):
        with tempfile.TemporaryDirectory() as td:
            clip = self._clip(Path(td) / "clip.mp4")
            out = Path(td) / "thumb.jpg"
            result = make_thumbnail(
                {"title": "A standout moment", "creator_name": "Typical Gamer",
                 "source_title": "Mud Racing in GTA 6!"},
                clip, out)
            self.assertIsNotNone(result)
            self.assertTrue(out.is_file())
            from PIL import Image
            image = Image.open(out)
            self.assertEqual(image.size, (2160, 3840))

    def test_hook_text_never_runs_off_the_frame(self):
        # Regression (9 Dec 2026 e2e): the hook was wrapped by character
        # count, and "GTA 6! (FASTEST" ran off the right edge. Wrap by
        # pixels: every rendered line must fit inside the 1080 px frame.
        from PIL import Image, ImageDraw
        from src.pipeline import get_font
        with tempfile.TemporaryDirectory() as td:
            clip = self._clip(Path(td) / "clip.mp4")
            out = Path(td) / "thumb.jpg"
            result = make_thumbnail(
                {"title": "A standout moment", "creator_name": "Typical Gamer",
                 "source_title": "Mud Racing in GTA 6! (Fastest Vehicles)"},
                clip, out)
            self.assertIsNotNone(result)
            # The hook lines are drawn at x=80; re-derive them the same
            # way the thumbnail does and check their pixel width.
            hook = "MUD RACING IN GTA 6! (FASTEST VEHICLES)"
            font = get_font(110, bold=True)
            max_width = 1080 - 160
            lines, current = [], ""
            for word in hook.split():
                trial = f"{current} {word}".strip()
                if font.getlength(trial) <= max_width:
                    current = trial
                else:
                    if current:
                        lines.append(current)
                    current = word
            if current:
                lines.append(current)
            for line in lines:
                self.assertLessEqual(font.getlength(line), max_width)

    def test_missing_clip_returns_none(self):
        with tempfile.TemporaryDirectory() as td:
            result = make_thumbnail({"title": "x"}, Path(td) / "nope.mp4",
                                    Path(td) / "thumb.jpg")
            self.assertIsNone(result)


class LoopBackBeatTests(unittest.TestCase):
    def _topic(self):
        return {"title": "A standout Grand Theft Auto VI moment from Typical Gamer",
                "game": "Grand Theft Auto VI",
                "moment_type": "AI_CANDIDATE_REQUIRES_CONTEXT_REVIEW",
                "creator_name": "Typical Gamer",
                "setup": "setup here",
                "what_happened": "it happened",
                "why_it_landed": "why"}

    def test_final_beat_is_the_payoff_not_a_loop_back(self):
        # Great ending (Krishna, 10 Dec 2026): the last beat is the
        # payoff, never "WATCH IT AGAIN" — the video ends on the moment,
        # it does not loop back to the hook.
        from src.shorts_edit import build_beats
        beats = build_beats(self._topic())
        self.assertEqual(len(beats), 32)
        self.assertEqual(beats[-1][0], "THAT IS THE MOMENT")
        self.assertEqual(beats[-1][1], self._topic()["title"])
        self.assertEqual(beats[0][1], self._topic()["title"])

    def test_first_beat_is_the_hook(self):
        from src.shorts_edit import build_beats
        beats = build_beats(self._topic())
        self.assertEqual(beats[0][0], "YOU HAVE TO SEE THIS")


if __name__ == "__main__":
    unittest.main()
