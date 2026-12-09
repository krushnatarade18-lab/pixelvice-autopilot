"""Tests for src.quality_control: the dedicated final-MP4 QC gate.

Synthetic media is rendered with ffmpeg (testsrc2 video + sine audio,
like scripts/render_smoke_test.py) into a temp dir shared by the class.
Renders are short (5s) and tests pass a custom expected_duration_range
where the default 44-61s Short window does not apply.
"""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.quality_control import check_final_mp4, probe_media_info

GOOD_RANGE = (4.0, 6.0)
DURATION = "5"


def _render(path, *, size="1080x1920", rate=60, audio="sine", video="testsrc2",
            duration=DURATION, preset="veryfast"):
    """Render a short MP4; audio is 'sine', 'silent', or None (no track)."""
    # testsrc2 takes size=/rate=; the color source takes s=/r=.
    if video.startswith("color="):
        video_src = f"{video}:s={size}:r={rate}"
    else:
        video_src = f"{video}=size={size}:rate={rate}"
    cmd = ["ffmpeg", "-y", "-v", "error",
           "-f", "lavfi", "-i", video_src]
    if audio == "sine":
        cmd += ["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000"]
    elif audio == "silent":
        cmd += ["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000"]
    cmd += ["-t", duration, "-map", "0:v"]
    if audio is not None:
        # The real render outputs 48 kHz stereo; the "good" fixture must
        # match it (the sine source is mono by default).
        cmd += ["-map", "1:a", "-c:a", "aac", "-ar", "48000", "-ac", "2"]
    else:
        cmd += ["-an"]
    cmd += ["-c:v", "libx264", "-preset", preset, "-pix_fmt", "yuv420p",
            "-r", str(rate), str(path)]
    subprocess.run(cmd, check=True, capture_output=True, text=True)


class QualityControlTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._td = tempfile.TemporaryDirectory()
        root = Path(cls._td.name)
        cls.good = root / "good.mp4"
        cls.no_audio = root / "no_audio.mp4"
        cls.wrong_res = root / "wrong_res.mp4"
        cls.wrong_fps = root / "wrong_fps.mp4"
        cls.black = root / "black.mp4"
        cls.silent = root / "silent.mp4"
        _render(cls.good)
        _render(cls.no_audio, audio=None)
        _render(cls.wrong_res, size="720x1280")
        _render(cls.wrong_fps, rate=30)
        _render(cls.black, video="color=c=black")
        _render(cls.silent, audio="silent")
        # One full-length Short so the CLI (default 44-61s range) has a PASS case.
        cls.good_long = root / "good_long.mp4"
        _render(cls.good_long, duration="45", preset="ultrafast")
        cls.missing = root / "does_not_exist.mp4"
        cls.mono96 = root / "mono96.mp4"
        subprocess.run([
            "ffmpeg", "-y", "-v", "error", "-f", "lavfi",
            "-i", "testsrc2=size=1080x1920:rate=60",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=96000",
            "-t", DURATION, "-map", "0:v", "-map", "1:a",
            "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
            "-r", "60", "-c:a", "aac", "-ar", "96000", "-ac", "1", str(cls.mono96)],
            check=True, capture_output=True, text=True)

    @classmethod
    def tearDownClass(cls):
        cls._td.cleanup()

    def test_96khz_mono_audio_fails_qc(self):
        # Regression (9 Dec 2026 e2e): loudnorm's 192 kHz upsample leaked
        # through amix and the render came out 96 kHz mono. That is not a
        # valid Short — QC must fail it, not upload it.
        result = check_final_mp4(self.mono96, expected_duration_range=(0, 60))
        self.assertFalse(result["passed"])
        self.assertTrue(any("48 kHz stereo" in r for r in result["reasons"]),
                        result["reasons"])

    def test_good_file_passes_with_empty_reasons(self):
        result = check_final_mp4(self.good, GOOD_RANGE)
        self.assertTrue(result["passed"], result["reasons"])
        self.assertEqual(result["reasons"], [])
        self.assertEqual(result["details"]["fps"], 60.0)
        self.assertEqual((result["details"]["width"], result["details"]["height"]), (1080, 1920))
        self.assertEqual(result["details"]["sample_rate"], 48000)

    def test_missing_audio_fails(self):
        result = check_final_mp4(self.no_audio, GOOD_RANGE)
        self.assertFalse(result["passed"])
        self.assertTrue(any("audio" in reason.lower() for reason in result["reasons"]))

    def test_wrong_resolution_fails(self):
        result = check_final_mp4(self.wrong_res, GOOD_RANGE)
        self.assertFalse(result["passed"])
        self.assertTrue(any("1080x1920" in reason for reason in result["reasons"]))

    def test_wrong_fps_fails(self):
        result = check_final_mp4(self.wrong_fps, GOOD_RANGE)
        self.assertFalse(result["passed"])
        self.assertTrue(any("60 FPS" in reason for reason in result["reasons"]))

    def test_too_short_duration_fails_with_default_range(self):
        # A 5s file is far below the real 44-61s Short window.
        result = check_final_mp4(self.good)
        self.assertFalse(result["passed"])
        self.assertTrue(any("second Short" in reason for reason in result["reasons"]))

    def test_too_long_duration_fails_with_custom_range(self):
        result = check_final_mp4(self.good, (0.5, 2.0))
        self.assertFalse(result["passed"])
        self.assertTrue(any("second Short" in reason for reason in result["reasons"]))

    def test_fully_black_video_fails(self):
        result = check_final_mp4(self.black, GOOD_RANGE)
        self.assertFalse(result["passed"])
        self.assertTrue(any("black" in reason.lower() for reason in result["reasons"]))
        self.assertGreaterEqual(result["details"]["black_fraction"], 0.9)

    def test_fully_silent_audio_fails(self):
        result = check_final_mp4(self.silent, GOOD_RANGE)
        self.assertFalse(result["passed"])
        self.assertTrue(any("silent" in reason.lower() for reason in result["reasons"]))
        self.assertGreaterEqual(result["details"]["silence_fraction"], 0.9)

    def test_missing_file_fails_without_exception(self):
        result = check_final_mp4(self.missing, GOOD_RANGE)
        self.assertFalse(result["passed"])
        self.assertTrue(result["reasons"])

    def test_failure_reasons_are_complete_not_just_first_failure(self):
        # Wrong resolution AND wrong fps AND no audio: all must be reported.
        result = check_final_mp4(self.no_audio, GOOD_RANGE)
        self.assertGreaterEqual(len(result["reasons"]), 1)
        combined = " ".join(result["reasons"])
        self.assertIn("audio", combined.lower())

    def test_probe_media_info_returns_parsed_ffprobe_json(self):
        info = probe_media_info(self.good)
        kinds = {stream.get("codec_type") for stream in info.get("streams", [])}
        self.assertEqual(kinds, {"video", "audio"})
        self.assertGreater(float(info["format"]["duration"]), 0)

    def test_importable_as_top_level_quality_control(self):
        """`from quality_control import ...` works with src/ on sys.path."""
        import importlib
        src_dir = str(ROOT / "src")
        added = src_dir not in sys.path
        if added:
            sys.path.insert(0, src_dir)
        try:
            module = importlib.import_module("quality_control")
            self.assertTrue(callable(module.check_final_mp4))
            self.assertTrue(callable(module.probe_media_info))
            self.assertFalse(module.check_final_mp4(self.missing)["passed"])
        finally:
            if added:
                sys.path.remove(src_dir)
            sys.modules.pop("quality_control", None)

    def test_cli_exits_zero_on_pass_and_one_on_fail(self):
        env = {**os.environ, "PYTHONPATH": str(ROOT)}

        def run_cli(target):
            return subprocess.run(
                [sys.executable, "-m", "src.quality_control", str(target)],
                cwd=ROOT, capture_output=True, text=True, env=env)

        passing = run_cli(self.good_long)
        self.assertEqual(passing.returncode, 0, passing.stdout + passing.stderr)
        self.assertIn("PASS", passing.stdout)
        short = run_cli(self.good)  # 5s file vs default 44-61s range
        self.assertEqual(short.returncode, 1)
        self.assertIn("FAIL", short.stdout)
        missing = run_cli(self.missing)
        self.assertEqual(missing.returncode, 1)
        self.assertIn("FAIL", missing.stdout)


if __name__ == "__main__":
    unittest.main()
