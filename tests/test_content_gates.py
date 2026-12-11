"""Tests for the ultra-max content gates (9 Dec 2026 rebuild).

Covers all six fixes: best-quality download format is tested in
test_fetch_top_video; this module tests the relevance gate, the honest
transcript check, phrase-boundary captions, the no-repeat timeline rule,
the content QC, and the honest script builder.
"""
import unittest

from src.content_gates import (
    captions_are_complete_phrases,
    is_gta_relevant,
    split_into_phrases,
    split_narration_captions,
    timeline_has_no_repeat,
    transcript_is_usable,
    validate_content_qc,
)
from src.pipeline import build_script


def _candidate(**overrides):
    row = {"video_id": "vid1", "title": "Test video", "description": "",
           "configured_creator": "TestCreator", "duration": "PT1M30S"}
    row.update(overrides)
    return row


class RelevanceGateTests(unittest.TestCase):
    def test_gta_gameplay_title_passes(self):
        ok, _ = is_gta_relevant(_candidate(
            title="Breaking Into the SECRET PRESIDENT BUNKER in GTA 6! (Rare Weapons)"))
        self.assertTrue(ok)

    def test_gta_in_description_passes(self):
        ok, _ = is_gta_relevant(_candidate(
            title="Mud Racing! (Fastest Vehicles)",
            description="Racing through the mud in Grand Theft Auto VI."))
        self.assertTrue(ok)

    def test_super_idol_song_rejected(self):
        # 9 Dec 2026: the run's top pick. A meme song, not GTA 6.
        ok, reason = is_gta_relevant(_candidate(
            title="SUPER IDOL", description="tts donations here"))
        self.assertFalse(ok)
        self.assertIn("GTA 6", reason)

    def test_irl_stream_rejected(self):
        ok, _ = is_gta_relevant(_candidate(
            title="irl stream in China | Hangzhou (English Subtitles)",
            description="Walking around Hangzhou"))
        self.assertFalse(ok)

    def test_fortnite_video_rejected(self):
        ok, _ = is_gta_relevant(_candidate(
            title="NEW FORTNITE FIRST PERSON | w/ John & Kona",
            description="Fortnite Chapter 8 Season 1"))
        self.assertFalse(ok)

    def test_gta_song_rejected_even_with_gta_mention(self):
        ok, reason = is_gta_relevant(_candidate(
            title="GTA 6 theme song cover",
            description="My cover of the GTA 6 song"))
        self.assertFalse(ok)
        self.assertIn("non-gameplay", reason)

    def test_gta_trailer_rejected(self):
        ok, _ = is_gta_relevant(_candidate(
            title="GTA 6 Official Trailer Reaction",
            description="Watching the new GTA 6 trailer"))
        self.assertFalse(ok)

    def test_short_source_rejected(self):
        ok, reason = is_gta_relevant(_candidate(
            title="Funny GTA 6 clip", duration="PT15S"))
        self.assertFalse(ok)
        self.assertIn("15s", reason)

    def test_creator_games_do_not_pass_the_gate(self):
        # IShowSpeed lists GTA 6 in creators.json; the video itself must
        # show it. A non-GTA title from a GTA-listed creator still fails.
        ok, _ = is_gta_relevant(_candidate(
            title="I REUNITED WITH RONALDO IN SHANGHAI",
            description="Meeting Ronaldo in Shanghai"))
        self.assertFalse(ok)


class TranscriptTests(unittest.TestCase):
    def test_real_speech_passes(self):
        ok, _ = transcript_is_usable([
            {"text": "Wow, look at that stunt, he actually landed it."},
            {"text": "No way, that was insane, bro."},
            {"text": "The chat is going crazy right now."},
        ])
        self.assertTrue(ok)

    def test_repeated_lyrics_rejected(self):
        # 9 Dec 2026: Whisper heard the Super Idol song as this, on repeat.
        ok, reason = transcript_is_usable([
            {"text": "did it change in the jungle ocean?"},
            {"text": "did it change in the jungle ocean?"},
            {"text": "did it change in the jungle ocean?"},
            {"text": "did it change in the jungle ocean?"},
        ])
        self.assertFalse(ok)
        self.assertIn("lyrics-like", reason)

    def test_too_few_words_rejected(self):
        ok, _ = transcript_is_usable([{"text": "Wow. Yeah."}])
        self.assertFalse(ok)

    def test_no_speech_is_reported_not_failed(self):
        ok, reason = transcript_is_usable([])
        self.assertTrue(ok)
        self.assertEqual(reason, "no-speech")

    def test_repeated_short_phrase_rejected(self):
        ok, _ = transcript_is_usable([
            {"text": "la la la la, sing the song, la la la la"},
            {"text": "la la la la, sing the song, la la la la"},
            {"text": "la la la la, sing the song, la la la la"},
            {"text": "la la la la, sing the song, la la la la"},
            {"text": "la la la la, sing the song, la la la la"},
        ])
        self.assertFalse(ok)


class CaptionTests(unittest.TestCase):
    def test_chunks_are_complete_phrases(self):
        script = ("Okay, this live-stream moment is worth a closer look. "
                  "A standout Grand Theft Auto VI moment from Typical Gamer. "
                  "Watch the mud race unfold, and tell us what you think. "
                  "The driver takes the corner fast, and the crowd reacts.") * 2
        chunks = split_narration_captions(script, 32)
        self.assertEqual(len(chunks), 32)
        ok, reason = captions_are_complete_phrases(script, chunks)
        self.assertTrue(ok, reason)

    def test_chunks_never_cut_mid_phrase(self):
        # The 9 Dec 2026 failure: "is worth a closer", "VI. IShowSpeed posted a".
        script = " ".join(f"word{i}" for i in range(120))
        chunks = split_narration_captions(script, 32)
        self.assertEqual(len(chunks), 32)
        # Every chunk must be a whole phrase from the script — never a
        # word-count slice that ends mid-phrase.
        phrases = set(split_into_phrases(script))
        for chunk in chunks:
            self.assertIn(chunk, phrases)
        ok, reason = captions_are_complete_phrases(script, chunks)
        self.assertTrue(ok, reason)

    def test_fragmented_captions_fail_qc(self):
        script = "Hello world, this is a test. And another phrase here!"
        ok, _ = captions_are_complete_phrases(
            script, ["Hello world, this is", "a test. And another", "phrase here!"])
        self.assertFalse(ok)

    def test_short_script_returns_no_chunks(self):
        self.assertEqual(split_narration_captions("Only a few words", 32), [])

    def test_phrases_split_at_punctuation(self):
        phrases = split_into_phrases("First sentence. Second one, with a comma! Third?")
        self.assertEqual(phrases, ["First sentence.", "Second one,", "with a comma!", "Third?"])


class NoRepeatTests(unittest.TestCase):
    def _scene(self, source, start, end):
        return {"scene": 1, "source_file": source,
                "source_in_seconds": start, "source_out_seconds": end}

    def test_contiguous_slices_pass(self):
        scenes = [self._scene("clip.mp4", i * 1.0, (i + 1) * 1.0) for i in range(28)]
        ok, _ = timeline_has_no_repeat(scenes)
        self.assertTrue(ok)

    def test_overlapping_slices_fail(self):
        # 9 Dec 2026: 15s of footage spread over 28 beats, each frame ~3x.
        scenes = [self._scene("clip.mp4", i * 0.5, i * 0.5 + 1.4) for i in range(28)]
        ok, reason = timeline_has_no_repeat(scenes)
        self.assertFalse(ok)
        self.assertIn("repeats", reason)

    def test_graphic_cards_ignored(self):
        scenes = [self._scene("clip.mp4", 0.0, 1.0),
                  {"scene": 2, "source_file": None,
                   "source_in_seconds": None, "source_out_seconds": None}]
        ok, _ = timeline_has_no_repeat(scenes)
        self.assertTrue(ok)


class ContentQcTests(unittest.TestCase):
    def _topic(self, **overrides):
        topic = {"title": "A standout Grand Theft Auto VI moment from Typical Gamer",
                 "game": "Grand Theft Auto VI",
                 "approval_mode": "AUTOMATED_TOP_VIDEO",
                 "gta_relevant": True, "transcript_usable": True,
                 "funny_moment_confirmed": True,
                 "transcript_excerpt": "Wow, look at that stunt.",
                 "transcript_reject_reason": ""}
        topic.update(overrides)
        return topic

    def _scenes(self, captions):
        return [{"scene": i + 1, "caption": c, "source_file": None,
                 "source_in_seconds": None, "source_out_seconds": None}
                for i, c in enumerate(captions)]

    def test_good_topic_passes(self):
        script = "Okay, this is a test. Watch the stunt unfold here."
        chunks = split_narration_captions(" ".join([script] * 12), 32)
        topic = self._topic()
        self.assertTrue(validate_content_qc(
            topic, " ".join([script] * 12), self._scenes(chunks)))

    def test_relevance_gate_failure_blocks_upload(self):
        topic = self._topic(gta_relevant=False)
        with self.assertRaisesRegex(RuntimeError, "relevance gate"):
            validate_content_qc(topic, "A normal script.", [])

    def test_unusable_transcript_blocks_upload(self):
        topic = self._topic(transcript_usable=False,
                            transcript_reject_reason="lyrics-like")
        with self.assertRaisesRegex(RuntimeError, "lyrics"):
            validate_content_qc(topic, "A normal script.", [])

    def test_script_claiming_gta_without_gate_fails(self):
        # A main-path topic that did not pass the gate is blocked by the
        # relevance check before any script claim is even considered.
        topic = self._topic(gta_relevant=False)
        script = "This happened in Grand Theft Auto VI, believe it."
        with self.assertRaisesRegex(RuntimeError, "relevance gate"):
            validate_content_qc(topic, script, [])

    def test_human_reviewed_topic_may_name_its_game(self):
        topic = self._topic(gta_relevant=False, approval_mode="HUMAN_REVIEW")
        script = "This happened in Grand Theft Auto VI, believe it."
        self.assertTrue(validate_content_qc(topic, script, []))

    def test_repeated_footage_blocks_upload(self):
        topic = self._topic()
        scenes = [{"scene": i + 1, "caption": "x", "source_file": "clip.mp4",
                   "source_in_seconds": i * 0.5, "source_out_seconds": i * 0.5 + 1.4}
                  for i in range(28)]
        with self.assertRaisesRegex(RuntimeError, "repeats"):
            validate_content_qc(topic, "A normal script.", scenes)


class HonestScriptTests(unittest.TestCase):
    def _topic(self, **overrides):
        topic = {"title": "A standout Grand Theft Auto VI moment from Typical Gamer",
                 "game": "Grand Theft Auto VI",
                 "moment_type": "AI_CANDIDATE_REQUIRES_CONTEXT_REVIEW",
                 "creator_name": "Typical Gamer",
                 "setup": "Typical Gamer posted a video, and this section is the moment the AI review flagged.",
                 "what_happened": "Wow, look at that stunt, he actually landed it.",
                 "why_it_landed": "AI reaction cues detected: wow",
                 "transcript_excerpt": "Wow, look at that stunt, he actually landed it.",
                 "transcript_usable": True, "gta_relevant": True,
                 "approval_mode": "AUTOMATED_TOP_VIDEO",
                 "clip_duration_seconds": 30.0}
        topic.update(overrides)
        return topic

    def test_script_claims_gta_only_after_gate(self):
        script = build_script(self._topic())
        self.assertIn("Grand Theft Auto VI", script)

    def test_script_never_claims_gta_without_gate(self):
        topic = self._topic(gta_relevant=False)
        script = build_script(topic)
        self.assertNotIn("Grand Theft Auto", script)
        self.assertIn("Typical Gamer", script)

    def test_script_never_quotes_unusable_transcript(self):
        topic = self._topic(
            transcript_usable=False,
            what_happened="did it change in the jungle ocean?",
            transcript_excerpt="did it change in the jungle ocean?")
        script = build_script(topic)
        self.assertNotIn("jungle ocean", script)
        self.assertIn("no clear speech", script)

    def test_script_fits_the_clip_length(self):
        # 30s clip -> at most ~72 words (2.4 words/second), cut at a
        # sentence boundary.
        script = build_script(self._topic(clip_duration_seconds=30.0))
        self.assertLessEqual(len(script.split()), 72)
        self.assertTrue(script.rstrip().endswith((".", "!", "?")))

    def test_script_opens_with_a_hook_and_ends_on_the_payoff(self):
        # The first line is "Wait for it" + the title (the creator's own
        # words). The ending is the payoff, never a loop-back echo
        # (Krishna, 10 Dec 2026): the video ends on the moment.
        script = build_script(self._topic(clip_duration_seconds=60.0))
        self.assertTrue(script.startswith("Wait for it."))
        self.assertIn("That is the moment — the best seconds of the whole stream.", script)
        self.assertNotIn("And here it comes again. Wait for it.", script)

    def test_excerpt_cleanup_dedupes_repeats_and_ends_on_a_sentence(self):
        # A raw transcript repeats itself and runs on without punctuation.
        # The spoken excerpt drops the repeat and ends on a sentence end.
        from src.pipeline import _clean_excerpt
        raw = ("We compete differently We compete differently "
               "We do what we got to do to win. It don't matter who gets taken out. "
               "Don't matter You see they think they're good because they're on their "
               "motorcycles. They got speed on their side. I got weight on my side.")
        cleaned = _clean_excerpt(raw)
        self.assertEqual(cleaned.count("We compete differently"), 1)
        self.assertTrue(cleaned.rstrip().endswith((".", "!", "?")))
        self.assertLessEqual(len(cleaned.split()), 50)

    def test_script_keeps_what_happened_for_a_60s_clip(self):
        # Regression (9 Dec 2026 e2e): a ~100-word transcript excerpt
        # blew the word budget and was dropped entirely, leaving 47
        # words of intro for a 60 s video. The excerpt is capped, not
        # dropped, so the script still says what happened.
        long_happened = " ".join(
            ["Typical Gamer races a monster truck through the mud and almost flips it."] * 12)
        topic = self._topic(clip_duration_seconds=60.0,
                            what_happened=long_happened,
                            transcript_excerpt=long_happened)
        script = build_script(topic)
        self.assertIn("mud", script.lower())
        self.assertGreater(len(script.split()), 80)
        self.assertLessEqual(len(script.split()), 144)

    def test_no_speech_script_says_so_plainly(self):
        topic = self._topic(transcript_usable=True, no_speech=True,
                            what_happened="", transcript_excerpt="")
        script = build_script(topic)
        self.assertIn("no commentary", script)


if __name__ == "__main__":
    unittest.main()
