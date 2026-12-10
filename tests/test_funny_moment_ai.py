import unittest
import wave
from pathlib import Path

import numpy as np

import src.funny_moment_ai as fma
from src.funny_moment_ai import score_window


def _tone_wav(path, seconds=2.0, freq=440):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    import math
    import struct
    frames = int(16000 * seconds)
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16000)
        data = b"".join(struct.pack("<h", int(12000 * math.sin(2 * math.pi * freq * i / 16000)))
                        for i in range(frames))
        wav.writeframes(data)
    return path


class AudioDecodeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(__file__).resolve().parent / "tmp_decode"
        self.audio = _tone_wav(self.tmp / "tone.wav", seconds=2.0)

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_decode_returns_16k_mono_float32(self):
        audio = fma._decode_audio_16k(self.audio)
        self.assertIsInstance(audio, np.ndarray)
        self.assertEqual(audio.dtype, np.float32)
        self.assertEqual(len(audio), 32000)
        self.assertLessEqual(float(np.abs(audio).max()), 1.0)
        self.assertGreater(float(np.abs(audio).max()), 0.1)

    def test_decode_with_start_and_duration(self):
        audio = fma._decode_audio_16k(self.audio, start=0.5, duration=1.0)
        self.assertEqual(len(audio), 16000)

    def test_transcribe_passes_an_array_not_a_path(self):
        # Regression: faster-whisper 1.2.1 decodes paths with PyAV's
        # av.open(metadata_errors=...), which PyAV 15+ removed — every
        # transcription crashed on a fresh install. The pipeline must hand
        # Whisper a decoded numpy array, never a file path.
        seen = {}

        class _FakeSegment:
            start, end, text = 0.1, 0.9, "hello world"

        class _FakeModel:
            def transcribe(self, audio, **kwargs):
                seen["audio"] = audio
                return ([_FakeSegment()], None)

        real = fma._WHISPER_MODEL
        fma._WHISPER_MODEL = _FakeModel()
        try:
            result = fma.transcribe_media(self.audio, 0.0, 2.0)
        finally:
            fma._WHISPER_MODEL = real
        self.assertIsInstance(seen["audio"], np.ndarray)
        self.assertEqual(result[0]["text"], "hello world")

    def test_cached_model_loads_offline_without_touching_the_hub(self):
        # Regression (9 Dec 2026): WhisperModel() contacts the HF Hub on
        # every load even when cached; through the egress proxy that call
        # hung ~10 min then died with RemoteProtocolError. A cached model
        # must load with HF_HUB_OFFLINE set.
        import os
        os.environ.pop("HF_HUB_OFFLINE", None)
        real = fma._WHISPER_MODEL
        fma._WHISPER_MODEL = None
        try:
            model = fma._ensure_whisper_model()
            self.assertIsNotNone(model)
            self.assertEqual(os.environ.get("HF_HUB_OFFLINE"), "1")
        finally:
            fma._WHISPER_MODEL = real
            os.environ.pop("HF_HUB_OFFLINE", None)

    def test_transcribe_words_passes_an_array_not_a_path(self):
        seen = {}

        class _FakeModel:
            def transcribe(self, audio, **kwargs):
                seen["audio"] = audio
                return ([], None)

        real = fma._WHISPER_MODEL
        fma._WHISPER_MODEL = _FakeModel()
        try:
            fma.transcribe_words(self.audio, "one two three four")
        finally:
            fma._WHISPER_MODEL = real
        self.assertIsInstance(seen["audio"], np.ndarray)

    def test_transcribe_words_uses_script_words_when_counts_match(self):
        # Regression (10 Dec 2026): Whisper mis-heard "their" as "there"
        # in the narration, and the caption showed the mis-hearing. The
        # narration IS the script, so when the counts match the captions
        # use the script's words at Whisper's measured times.
        class _FakeWord:
            def __init__(self, word, start, end):
                self.word, self.start, self.end = word, start, end

        class _FakeSegment:
            def __init__(self, words):
                self.words = words

        class _FakeModel:
            def transcribe(self, audio, **kwargs):
                return ([_FakeSegment([
                    _FakeWord("they", 0.0, 0.3),
                    _FakeWord("got", 0.3, 0.5),
                    _FakeWord("speed", 0.5, 0.9),
                    _FakeWord("on", 0.9, 1.0),
                    _FakeWord("there", 1.0, 1.4),  # mis-heard: script says "their"
                ])], None)

        real = fma._WHISPER_MODEL
        fma._WHISPER_MODEL = _FakeModel()
        try:
            result = fma.transcribe_words(self.audio, "they got speed on their")
        finally:
            fma._WHISPER_MODEL = real
        self.assertEqual([word["word"] for word in result],
                         ["they", "got", "speed", "on", "their"])
        self.assertEqual([word["start"] for word in result],
                         [0.0, 0.3, 0.5, 0.9, 1.0])

    def test_transcribe_words_aligns_despite_split_words(self):
        # Regression (10 Dec 2026, real case): Whisper split "standout"
        # into "stand out", so the word counts differed (132 vs 131) and
        # the exact-count mapping never fired — the caption kept Whisper's
        # "there" for the script's "their". Alignment fixes both: the
        # split merges back to "standout" and the homophone is corrected.
        class _FakeWord:
            def __init__(self, word, start, end):
                self.word, self.start, self.end = word, start, end

        class _FakeSegment:
            def __init__(self, words):
                self.words = words

        class _FakeModel:
            def transcribe(self, audio, **kwargs):
                return ([_FakeSegment([
                    _FakeWord("a", 0.0, 0.2),
                    _FakeWord("stand", 0.2, 0.4),  # split: script says "standout"
                    _FakeWord("out", 0.4, 0.6),
                    _FakeWord("they", 0.6, 0.8),
                    _FakeWord("got", 0.8, 1.0),
                    _FakeWord("speed", 1.0, 1.2),
                    _FakeWord("on", 1.2, 1.3),
                    _FakeWord("there", 1.3, 1.6),  # mis-heard: script says "their"
                ])], None)

        real = fma._WHISPER_MODEL
        fma._WHISPER_MODEL = _FakeModel()
        try:
            result = fma.transcribe_words(self.audio, "a standout they got speed on their")
        finally:
            fma._WHISPER_MODEL = real
        self.assertEqual([word["word"] for word in result],
                         ["a", "standout", "they", "got", "speed", "on", "their"])
        standout = result[1]
        self.assertEqual((standout["start"], standout["end"]), (0.2, 0.6))


class FunnyMomentAIScoringTests(unittest.TestCase):
    def test_reaction_language_and_audio_are_scored(self):
        result = score_window(
            10, 12, -8,
            [{"start": 10.2, "end": 11.7, "text": "Bro, no way! LMAO"}]
        )
        self.assertGreater(result["ai_highlight_score"], 50)
        self.assertIn("no way", result["reaction_cues"])
        self.assertFalse(result["funny_moment_confirmed"])
        self.assertTrue(result["review_required"])

    def test_unrelated_speech_is_not_confirmed_funny(self):
        result = score_window(
            0, 2, -30,
            [{"start": 0, "end": 1.5, "text": "The weather is nice today"}]
        )
        self.assertEqual(result["reaction_cues"], [])
        self.assertFalse(result["funny_moment_confirmed"])
        self.assertTrue(result["review_required"])

    def test_only_overlapping_transcript_segments_are_used(self):
        result = score_window(
            10, 12, -20,
            [{"start": 20, "end": 22, "text": "No way, bro!"}]
        )
        self.assertEqual(result["transcript_excerpt"], "")
        self.assertEqual(result["reaction_cues"], [])


if __name__ == "__main__":
    unittest.main()
