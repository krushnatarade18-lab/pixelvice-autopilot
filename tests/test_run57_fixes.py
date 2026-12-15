"""Run #57 bug fixes (14 Dec 2026).

1. Description said "ARC Raiders" for a GTA 6 video (creator's first
   listed game leaked into metadata).
2. Gemini title was only on the thumbnail; the upload reused the
   source title when the AI title had no number/claim word.
3. Hook late: first strong/emphasis word >10 s into the clip.
Plus the adopted loudness true-peak gate.
"""
import unittest
from unittest import mock

from src.daily_run import detected_game_for_candidate, game_for_creator
from src.funny_moment_ai import viral_score
from src.pipeline import build_seo_metadata
from src.quality_control import check_loudness
from src.refcopy import (
    build_reference_description,
    build_reference_title,
    detected_game,
    first_strong_word_offset,
    hook_late_penalty,
    moment_confirmation,
    moment_power_score,
    moment_signals,
    trim_clip_start_for_hook,
)


def _seg(start, end, text):
    return {"start": start, "end": end, "text": text}


class WrongGameDescriptionTests(unittest.TestCase):
    def test_gta_clip_never_described_as_creators_listed_game(self):
        # The exact run #57 shape: TheBurntPeanut lists ARC Raiders
        # first, but the gated clip is GTA 6.
        topic = {"creator_name": "TheBurntPeanut", "game": "ARC Raiders",
                 "gta_relevant": True,
                 "source_title": "GTA 6 funny moments gameplay"}
        desc = build_reference_description(topic)
        self.assertIn("Grand Theft Auto VI moment with TheBurntPeanut", desc)
        self.assertNotIn("ARC Raiders", desc)
        self.assertNotIn("#ARCRaiders", desc)

    def test_source_title_gta_wins_without_gate_flag(self):
        topic = {"creator_name": "TheBurntPeanut", "game": "ARC Raiders",
                 "source_title": "Playing GTA VI with viewers"}
        self.assertEqual(detected_game(topic), "Grand Theft Auto VI")

    def test_non_gta_topic_keeps_its_own_game(self):
        topic = {"creator_name": "Typical Gamer", "game": "Fortnite",
                 "source_title": "Ranked up in Fortnite"}
        self.assertEqual(detected_game(topic), "Fortnite")
        self.assertIn("Fortnite moment",
                      build_reference_description(topic))

    def test_no_game_anywhere_is_generic_not_invented(self):
        self.assertEqual(detected_game({}), "Gaming")

    def test_detected_game_for_candidate_and_creator_helper(self):
        candidate = {"title": "GTA 6 gameplay funny moments",
                     "description": "", "tags": []}
        self.assertEqual(detected_game_for_candidate(candidate),
                         "Grand Theft Auto VI")
        # The old helper must never hand back a non-GTA listed game.
        self.assertEqual(game_for_creator("TheBurntPeanut"),
                         "Grand Theft Auto VI")


class GeminiTitleTests(unittest.TestCase):
    def test_gemini_title_is_upload_title_without_claim_word(self):
        # No number and no CLAIM_WORDS word: previously discarded for
        # the source title while the thumbnail showed this title.
        topic = {"creator_name": "TheBurntPeanut",
                 "game": "Grand Theft Auto VI", "gta_relevant": True,
                 "gemini_title": "He screamed so loud the mic broke",
                 "source_title": "GTA 6 gameplay stream highlights"}
        meta = build_seo_metadata(topic)
        self.assertIn("He screamed so loud the mic broke", meta["title"])
        self.assertNotIn("stream highlights", meta["title"])

    def test_ai_title_key_wins_in_reference_title(self):
        topic = {"creator_name": "CaseOh", "game": "GTA 6",
                 "ai_title": "The car landed on his head",
                 "source_title": "GTA 6 funny moments"}
        self.assertEqual(build_reference_title(topic),
                         "The car landed on his head in Grand Theft Auto VI | CaseOh")  # 15 Dec title hook

    def test_source_title_fallback_when_no_ai_title(self):
        topic = {"creator_name": "CaseOh", "game": "Grand Theft Auto VI",
                 "gta_relevant": True,
                 "source_title": "GTA 6 mud racing gameplay"}
        meta = build_seo_metadata(topic)
        # Claim template (no AI title): still a bold claim, not raw source.
        self.assertIn("IMPOSSIBLE", meta["title"])


class HookLateGateTests(unittest.TestCase):
    def test_first_strong_offset_and_penalty(self):
        segments = [_seg(100.0, 102.0, "so we are driving around"),
                    _seg(114.0, 116.0, "oh my god no way")]
        self.assertEqual(
            first_strong_word_offset(segments, clip_start=100.0), 14.0)
        self.assertGreater(hook_late_penalty(14.0), 0.0)
        self.assertGreater(hook_late_penalty(10.0), 0.0)  # 15 Dec: late = >5s
        self.assertEqual(hook_late_penalty(3.0), 0.0)
        self.assertEqual(hook_late_penalty(None), 0.0)

    def test_trim_moves_start_to_two_seconds_before_hook(self):
        segments = [_seg(100.0, 102.0, "calm driving talk"),
                    _seg(114.0, 116.0, "wow look at that")]
        new_start, trimmed = trim_clip_start_for_hook(100.0, 160.0, segments)
        self.assertTrue(trimmed)
        self.assertEqual(new_start, 112.8)
        # After the trim the hook lands 2 s in.
        self.assertEqual(
            first_strong_word_offset(segments, clip_start=new_start), 1.2)

    def test_trim_refused_when_too_little_clip_remains(self):
        segments = [_seg(0.0, 2.0, "calm talk"),
                    _seg(14.0, 16.0, "oh my god")]
        new_start, trimmed = trim_clip_start_for_hook(0.0, 25.0, segments)
        self.assertFalse(trimmed)
        self.assertEqual(new_start, 0.0)

    def test_early_hook_not_trimmed(self):
        segments = [_seg(50.0, 52.0, "haha oh my god")]
        self.assertEqual(trim_clip_start_for_hook(50.0, 110.0, segments),
                         (50.0, False))

    def test_late_hook_penalises_power_and_viral_scores(self):
        early = moment_signals([_seg(0.0, 1.0, "haha oh my god wow")],
                               window_start=0.0)
        late = moment_signals(
            [_seg(0.0, 2.0, "calm driving"),
             _seg(15.0, 16.0, "haha oh my god wow")], window_start=0.0)
        self.assertTrue(late["hook_late"])
        self.assertFalse(early["hook_late"])
        self.assertLess(
            moment_power_score(late, ai_highlight_score=82.0)["power_score"],
            moment_power_score(early, ai_highlight_score=82.0)["power_score"])
        base = {"ai_highlight_score": 80.0,
                "transcript_excerpt": "haha oh my god wow no way"}
        self.assertLess(
            viral_score({**base, "hook_penalty": late["hook_penalty"]},
                        30.0)["viral_score"],
            viral_score(base, 30.0)["viral_score"])

    def test_untrimmed_late_hook_rejected_by_confirmation(self):
        moment = {"ai_highlight_score": 82.0, "clip_start_seconds": 0.0,
                  "reaction_cues": ["haha"],
                  "transcript_excerpt": "haha oh my god wow"}
        segments = [_seg(0.0, 2.0, "calm driving around town"),
                    _seg(14.0, 15.0, "haha that's insane"),
                    _seg(17.0, 18.0, "oh my god did you see that"),
                    _seg(20.0, 21.0, "wow no way impossible")]
        energies = [{"audio_energy_dbfs": e}
                    for e in (-30.0, -28.0, -22.0, -14.0, -12.0)]
        confirmed, _, signals, reasons = moment_confirmation(
            moment, segments, energies, source_score=80)
        self.assertTrue(signals["hook_late"])
        self.assertFalse(confirmed)
        self.assertTrue(any("hook late" in r for r in reasons), reasons)


class LoudnessTruePeakGateTests(unittest.TestCase):
    def test_hot_true_peak_fails_even_at_target_lufs(self):
        with mock.patch("src.quality_control.measure_loudness",
                        return_value=(-14.0, -0.2)):
            ok, lufs, reason = check_loudness("x.mp4")
        self.assertFalse(ok)
        self.assertEqual(lufs, -14.0)
        self.assertIn("true peak", reason)

    def test_target_lufs_and_safe_peak_passes(self):
        with mock.patch("src.quality_control.measure_loudness",
                        return_value=(-14.2, -1.5)):
            ok, _, reason = check_loudness("x.mp4")
        self.assertTrue(ok, reason)


if __name__ == "__main__":
    unittest.main()
