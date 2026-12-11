"""ULTRA MAX profile tests (9 Dec 2026): 60 s, 1080x1920, 60 fps.

Covers the profile contract that the daily Short must satisfy:
- 60 fps output, 60 s target moment window.
- Word-by-word kinetic captions timed from Whisper word timestamps,
  with an even-split fallback when Whisper cannot measure the timing.
- Cinematic transitions: scenes overlap by the transition length.
- Native render resolution capped at 1080x1920 (never an upscale).
"""
import math
import unittest
import wave
from pathlib import Path

from src import content_gates, funny_moment_ai, pipeline
from src.quality_control import EXPECTED_FPS
from src.shorts_edit import (
    FPS,
    TRANSITION_SECONDS,
    _drawtext_escape,
    native_render_resolution,
    word_caption_filters,
)
from src.pipeline import validate_edit_timeline


def _silent_wav(path, seconds=4.0):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16000)
        frames = int(16000 * seconds)
        wav.writeframes(b"\x00\x00" * frames)
    return path


class _FakeSegment:
    def __init__(self, words):
        self.words = words


class _FakeWord:
    def __init__(self, word, start, end):
        self.word = word
        self.start = start
        self.end = end


class _FakeModel:
    """Stand-in for faster-whisper: returns the given word list."""

    def __init__(self, words):
        self._words = words

    def transcribe(self, path, **kwargs):
        return ([_FakeSegment(self._words)], None)


class ProfileConstantsTest(unittest.TestCase):
    def test_output_is_60fps(self):
        self.assertEqual(FPS, 60)
        self.assertEqual(EXPECTED_FPS, 60.0)

    def test_moment_target_is_variable_up_to_3_minutes(self):
        # Krishna, 10 Dec 2026: no fixed 60 s rule — the Short follows
        # the funny part's natural length; Shorts run up to 3 min.
        self.assertEqual(content_gates.DEFAULT_MOMENT_SECONDS, 60)
        self.assertEqual(content_gates.MIN_MOMENT_SECONDS, 25)
        self.assertEqual(content_gates.MAX_MOMENT_SECONDS, 180)

    def test_transition_is_a_quarter_second(self):
        self.assertEqual(TRANSITION_SECONDS, 0.25)


def _probe(width, height):
    return {"streams": [{"codec_type": "video", "width": width, "height": height}]}


class NativeResolutionTest(unittest.TestCase):
    def test_4k_source_renders_at_1080x1920(self):
        self.assertEqual(native_render_resolution(_probe(2160, 3840)), (1080, 1920))

    def test_1080p_source_stays_1080x1920(self):
        self.assertEqual(native_render_resolution(_probe(1080, 1920)), (1080, 1920))

    def test_720p_source_is_never_upscaled(self):
        self.assertEqual(native_render_resolution(_probe(720, 1280)), (720, 1280))

    def test_horizontal_source_without_facecam_is_720x1280(self):
        # Reference copy (11 Dec 2026): a full-frame 1080x1920 crop of a
        # 1080p landscape source would be a 1.78x fake upscale of the
        # height — without a facecam the Short renders at 720x1280.
        self.assertEqual(native_render_resolution(_probe(1920, 1080)), (720, 1280))

    def test_horizontal_source_with_facecam_is_1080x1920(self):
        # With a facecam the two-part layout (face on top, game below)
        # fills 1080x1920 natively — no upscale, no crop.
        self.assertEqual(
            native_render_resolution(_probe(1920, 1080), facecam=True), (1080, 1920))

    def test_360p_source_is_rejected_not_rendered(self):
        with self.assertRaises(ValueError):
            native_render_resolution(_probe(640, 360))

    def test_no_video_stream_defaults_to_1080x1920(self):
        self.assertEqual(native_render_resolution({"streams": []}), (1080, 1920))


class WordCaptionFilterTest(unittest.TestCase):
    def setUp(self):
        self.words = [
            {"word": "Grand", "start": 0.1, "end": 0.4},
            {"word": "Theft", "start": 0.5, "end": 0.9},
            {"word": "Auto", "start": 1.0, "end": 1.4},
        ]

    def test_one_drawtext_per_word(self):
        filters = word_caption_filters(self.words, 1080, 1920)
        self.assertEqual(filters.count("drawtext="), 3)

    def test_each_word_has_its_own_enable_window(self):
        filters = word_caption_filters(self.words, 1080, 1920)
        self.assertIn("between(t,0.100,0.500)", filters)
        self.assertIn("between(t,0.500,1.000)", filters)
        self.assertIn("between(t,1.000,1.400)", filters)

    def test_word_caption_filters_with_apostrophes_render_in_ffmpeg(self):
        # Regression (9 Dec 2026 e2e): a word like "I'm" broke the whole
        # caption pass — ffmpeg died with "No such filter: '16.450'"
        # because the escaped apostrophe broke the filtergraph quoting.
        # The real filter chain must render, not just parse.
        import subprocess
        from src.shorts_edit import word_caption_filters
        words = [{"word": "Wait", "start": 0.05, "end": 0.7},
                 {"word": "I'm", "start": 0.7, "end": 1.1},
                 {"word": "don't", "start": 1.1, "end": 1.5},
                 {"word": "stop.", "start": 1.5, "end": 1.9}]
        filters = word_caption_filters(words, 810, 1440)
        result = subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-f", "lavfi",
             "-i", "testsrc2=size=810x1440:rate=60", "-t", "2",
             "-vf", filters, "-c:v", "libx264", "-preset", "veryfast",
             "-crf", "21", "/tmp/caption_apos_test.mp4"],
            capture_output=True, text=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_words_are_centered_near_top_without_box(self):
        # Reference copy (11 Dec 2026, item 4a): small white auto-style
        # captions near the TOP, plain white with a thin outline and NO
        # background box — the old bottom-boxed MrBeast style is gone.
        filters = word_caption_filters(self.words, 1080, 1920)
        self.assertIn("x=(w-text_w)/2", filters)
        self.assertNotIn("box=1", filters)
        self.assertIn("y=153", filters)

    def test_no_words_means_no_filters(self):
        self.assertEqual(word_caption_filters([], 1080, 1920), "")
        self.assertEqual(word_caption_filters(None, 1080, 1920), "")

    def test_drawtext_escaping(self):
        # A straight apostrophe becomes the typographic one: escaping
        # it as \\' breaks ffmpeg's filtergraph quoting (9 Dec 2026 e2e:
        # "No such filter: '16.450'").
        self.assertEqual(_drawtext_escape("it's 50%"), "it\u2019s 50\\%")
        self.assertNotIn("'", _drawtext_escape("don't"))
        self.assertEqual(_drawtext_escape("a:b"), "a\\:b")


class TranscribeWordsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(__file__).resolve().parent / "tmp_ultra_max"
        self.audio = _silent_wav(self.tmp / "silence.wav", seconds=4.0)
        self._real_model = funny_moment_ai._WHISPER_MODEL

    def tearDown(self):
        funny_moment_ai._WHISPER_MODEL = self._real_model
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_silence_falls_back_to_even_split(self):
        funny_moment_ai._WHISPER_MODEL = _FakeModel([])
        script = "one two three four five six seven eight"
        words = funny_moment_ai.transcribe_words(self.audio, script)
        self.assertEqual(len(words), 8)
        self.assertEqual([w["word"] for w in words], script.split())
        self.assertAlmostEqual(words[0]["start"], 0.0, places=2)
        self.assertAlmostEqual(words[-1]["end"], 4.0, places=2)
        for prev, word in zip(words, words[1:]):
            self.assertAlmostEqual(prev["end"], word["start"], places=2)

    def test_word_count_mismatch_falls_back_to_even_split(self):
        # Whisper heard 2 words for an 8-word script: not trustworthy.
        fake = [_FakeWord("hello", 0.1, 0.4), _FakeWord("world", 0.5, 0.9)]
        funny_moment_ai._WHISPER_MODEL = _FakeModel(fake)
        script = "one two three four five six seven eight"
        words = funny_moment_ai.transcribe_words(self.audio, script)
        self.assertEqual([w["word"] for w in words], script.split())

    def test_recognised_words_that_are_not_the_script_fall_back(self):
        fake = [_FakeWord("zebra", 0.1, 0.4), _FakeWord("quantum", 0.5, 0.9),
                _FakeWord("banana", 1.0, 1.4), _FakeWord("orbit", 1.5, 1.9),
                _FakeWord("pickle", 2.0, 2.4), _FakeWord("tundra", 2.5, 2.9),
                _FakeWord("velvet", 3.0, 3.4), _FakeWord("gadget", 3.5, 3.9)]
        funny_moment_ai._WHISPER_MODEL = _FakeModel(fake)
        script = "one two three four five six seven eight"
        words = funny_moment_ai.transcribe_words(self.audio, script)
        self.assertEqual([w["word"] for w in words], script.split())

    def test_matching_whisper_words_keep_their_measured_times(self):
        script = "one two three four five six seven eight"
        fake = [_FakeWord(word, i * 0.5, i * 0.5 + 0.4)
                for i, word in enumerate(script.split())]
        funny_moment_ai._WHISPER_MODEL = _FakeModel(fake)
        words = funny_moment_ai.transcribe_words(self.audio, script)
        self.assertEqual(words[0]["start"], 0.0)
        self.assertEqual(words[3]["start"], 1.5)
        self.assertEqual(words[7]["end"], 3.9)


class TransitionTimelineTest(unittest.TestCase):
    def _timeline(self, transition):
        scenes = []
        step = 2.0 - transition
        for index in range(1, 33):
            start = (index - 1) * step
            scenes.append({
                "scene": index,
                "start_seconds": round(start, 3),
                "end_seconds": round(start + 2.0, 3),
                "motion": "punch_in_left",
                "visual_type": "original_motion_graphic",
                "source_file": None,
                "hook": index == 1,
            })
        return {
            "scene_count": 32,
            "duration_seconds": round(32 * 2.0 - 31 * transition, 3),
            "gameplay_scene_count": 0,
            "scenes": scenes,
        }

    def test_hard_cut_timeline_still_validates(self):
        timeline = self._timeline(0.0)
        scenes = validate_edit_timeline(timeline, timeline["duration_seconds"])
        self.assertEqual(len(scenes), 32)

    def test_cross_dissolve_timeline_validates_with_transition(self):
        timeline = self._timeline(0.25)
        scenes = validate_edit_timeline(
            timeline, timeline["duration_seconds"], transition_seconds=0.25)
        self.assertEqual(len(scenes), 32)

    def test_cross_dissolve_timeline_fails_without_transition(self):
        timeline = self._timeline(0.25)
        with self.assertRaises(RuntimeError):
            validate_edit_timeline(timeline, timeline["duration_seconds"])


if __name__ == "__main__":
    unittest.main()
