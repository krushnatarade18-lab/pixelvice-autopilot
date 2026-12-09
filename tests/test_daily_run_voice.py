"""Tests for the bounded narration-voice step and Whisper pre-download.

Background: run 48273781318 (9 Dec 2026) went silent for 57 minutes
right after the clip was extracted — the next step is Edge TTS
``pipeline.make_voice``, a network call with no timeout of its own —
until the 60-minute job timeout cancelled it. The voice step must now
fail fast (timeout + one retry) instead of hanging, and the Whisper
model must be pre-downloadable outside the daily pipeline.
"""
import asyncio
import os
import unittest
from pathlib import Path
from unittest import mock

from src import daily_run
from src import funny_moment_ai


class GenerateNarrationTests(unittest.TestCase):
    def _fake_voice(self, behaviour):
        """Build a fake pipeline.make_voice from a list of behaviours.

        Each behaviour is either None (succeed, write a small file) or
        an exception instance to raise.
        """
        calls = {"n": 0}

        async def fake(script, path):
            calls["n"] += 1
            action = behaviour[min(calls["n"] - 1, len(behaviour) - 1)]
            if action is not None:
                raise action
            Path(path).write_bytes(b"fake-voice")
            return None

        return fake, calls

    def test_fast_voice_succeeds_and_returns_path(self):
        fake, calls = self._fake_voice([None])
        with mock.patch.object(daily_run.pipeline, "make_voice", fake):
            import tempfile
            with tempfile.TemporaryDirectory() as td:
                out = Path(td) / "voice.mp3"
                result = daily_run.generate_narration(
                    "hello world", out, timeout_seconds=30, attempts=2)
                self.assertEqual(result, out)
                self.assertTrue(out.is_file())
                self.assertEqual(calls["n"], 1)

    def test_first_failure_retries_once_then_succeeds(self):
        fake, calls = self._fake_voice([RuntimeError("boom"), None])
        with mock.patch.object(daily_run.pipeline, "make_voice", fake):
            import tempfile
            with tempfile.TemporaryDirectory() as td:
                out = Path(td) / "voice.mp3"
                daily_run.generate_narration(
                    "hello world", out, timeout_seconds=30, attempts=2)
                self.assertEqual(calls["n"], 2)
                self.assertTrue(out.is_file())

    def test_hanging_voice_fails_fast_with_clear_error(self):
        async def hanging(script, path):
            await asyncio.sleep(30)

        with mock.patch.object(daily_run.pipeline, "make_voice", hanging):
            import tempfile
            with tempfile.TemporaryDirectory() as td:
                out = Path(td) / "voice.mp3"
                with self.assertRaises(RuntimeError) as ctx:
                    daily_run.generate_narration(
                        "hello world", out, timeout_seconds=0.2, attempts=1)
                self.assertIn("Narration voice failed", str(ctx.exception))


class PreloadWhisperModelTests(unittest.TestCase):
    def test_preload_uses_configured_download_root(self):
        funny_moment_ai._WHISPER_MODEL = None
        with mock.patch.dict(os.environ, {"WHISPER_MODEL_DIR": "/tmp/whisper-cache"}):
            with mock.patch("faster_whisper.WhisperModel") as model_cls:
                model_cls.return_value = mock.sentinel.model
                result = funny_moment_ai.preload_whisper_model()
                self.assertIs(result, mock.sentinel.model)
                model_cls.assert_called_once_with(
                    "tiny.en", device="cpu", compute_type="int8",
                    download_root="/tmp/whisper-cache")
        funny_moment_ai._WHISPER_MODEL = None

    def test_preload_reuses_loaded_model(self):
        funny_moment_ai._WHISPER_MODEL = mock.sentinel.loaded
        with mock.patch("faster_whisper.WhisperModel") as model_cls:
            self.assertIs(funny_moment_ai.preload_whisper_model(),
                          mock.sentinel.loaded)
            model_cls.assert_not_called()
        funny_moment_ai._WHISPER_MODEL = None


if __name__ == "__main__":
    unittest.main()
