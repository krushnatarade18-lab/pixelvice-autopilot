"""21 Dec 2026 run #97 empty slot: three pipeline defects.

1. Loudness: a candidate died at -15.04 LUFS (gate -15..-12) after
   the correction chain applied +0.69 dB through a 0.60 limiter
   ceiling and stopped after two passes without verifying.
2. Hook: 3 of 4 finalists rendered fully, then died on hook-too-late
   (first emphasis 14.2s / 6.3s / 8.1s, gate max 5s) although the
   word timings were known before the render.
3. Framing: the strip candidate died on hook before the framing
   gate ever ran/logged, and the sharp-row fraction counted scattered
   caption/CTA rows inside the blurred bars toward gameplay share.
"""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from src.quality_control import check_loudness, sharp_band_fraction
from src.refcopy import emphasis_words, hook_recut
from src.shorts_edit import apply_loudness_target

FFMPEG = shutil.which("ffmpeg") or "ffmpeg"


def _words(*spec):
    return [{"word": w, "start": float(s), "end": float(s) + 0.3}
            for w, s in spec]


class HookRecutTests(unittest.TestCase):
    def test_early_hook_renders_as_is(self):
        words = _words(("oh", 1.0), ("wow", 2.0), ("look", 3.0),
                       ("at", 4.0), ("this", 5.0), ("jump", 6.0),
                       ("now", 7.0), ("go", 8.0))
        offset, shifted, reason = hook_recut(words, "Insane jump", 20.0)
        self.assertEqual(offset, 0.0)
        self.assertEqual(shifted, words)
        self.assertEqual(reason, "")

    def test_late_hook_recuts_two_seconds_before_emphasis(self):
        # Run #97 shape: first emphasis ("oh") at 14.2s in a 32s clip.
        spec = [("talking", float(i)) for i in range(14)]
        spec += [("oh", 14.2), ("wow", 15.0), ("look", 16.0),
                 ("at", 17.0), ("that", 18.0), ("jump", 19.0),
                 ("insane", 20.0), ("go", 21.0)]
        offset, shifted, reason = hook_recut(
            _words(*spec), "Insane jump", 32.0)
        self.assertEqual(reason, "")
        self.assertAlmostEqual(offset, 12.2)
        # First emphasis now lands at 2.0s, inside the 5s gate, and
        # the payoff tail is untouched (continuous cut to the end).
        emphasis = emphasis_words(shifted, "Insane jump", "")
        self.assertAlmostEqual(emphasis[0]["start"], 2.0)
        self.assertAlmostEqual(shifted[-1]["start"], 21.0 - 12.2)
        self.assertGreaterEqual(len(shifted), 8)

    def test_late_hook_short_remainder_rejected_before_render(self):
        # Emphasis at 8.1s in a 15s clip: re-cut would leave 8.9s.
        spec = [("talking", float(i)) for i in range(8)]
        spec += [("oh", 8.1), ("wow", 9.0), ("look", 10.0),
                 ("at", 11.0), ("that", 12.0), ("jump", 13.0),
                 ("go", 14.0)]
        offset, shifted, reason = hook_recut(
            _words(*spec), "Insane jump", 15.0)
        self.assertIsNone(offset)
        self.assertIsNone(shifted)
        self.assertIn("rejected before render", reason)

    def test_hook_gate_standard_unchanged(self):
        # Emphasis at exactly 5.0s still passes as-is; 5.1s re-cuts.
        base = [("oh", 5.0)] + [("word", 6.0 + i) for i in range(9)]
        offset, _, _ = hook_recut(_words(*base), "Jump", 30.0)
        self.assertEqual(offset, 0.0)
        base[0] = ("oh", 5.1)
        offset, shifted, _ = hook_recut(_words(*base), "Jump", 30.0)
        self.assertAlmostEqual(offset, 3.1)
        self.assertAlmostEqual(
            emphasis_words(shifted, "Jump", "")[0]["start"], 2.0)


class FramingBandTests(unittest.TestCase):
    def test_scattered_caption_rows_do_not_count_as_gameplay(self):
        # 32% contiguous strip + scattered sharp caption/CTA rows in
        # the blurred bars: old any-row fraction was >0.42 (pass),
        # contiguous band is the strip itself (fail vs 0.45).
        rows = [0.5] * 20 + [8.0] * 32 + [0.5] * 48
        for i in range(60, 100, 2):  # caption/CTA rows in the blur
            rows[i] = 8.0
        self.assertLess(sharp_band_fraction(rows), 0.45)
        self.assertAlmostEqual(sharp_band_fraction(rows), 0.32)

    def test_full_frame_and_two_part_pass(self):
        self.assertGreaterEqual(
            sharp_band_fraction([0.5] * 15 + [8.0] * 70 + [0.5] * 15),
            0.45)
        self.assertEqual(sharp_band_fraction([8.0] * 100), 1.0)
        self.assertEqual(sharp_band_fraction([]), 0.0)


class LoudnessLoopTests(unittest.TestCase):
    def _peaky_mp4(self, path):
        # Sparse loud bursts over a quieter bed: integrated loudness
        # near target but true peak above 0 dBTP, the run #97 shape
        # where the old 0.60-limiter two-pass chain stopped at
        # about -15 LUFS. The loop must land near -14, TP <= -1.
        expr = ("if(lt(mod(t,1),0.1),0.95*sin(2*PI*1000*t),"
                "0.18*sin(2*PI*1000*t))")
        subprocess.run(
            [FFMPEG, "-y", "-v", "error",
             "-f", "lavfi", "-i", f"aevalsrc='{expr}':duration=8",
             "-f", "lavfi", "-i", "color=c=black:s=320x180:d=8:r=30",
             "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
             "-shortest", str(path)],
            check=True, capture_output=True, text=True, timeout=120)
        return path

    def test_peaky_audio_corrected_to_gate_not_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            path = self._peaky_mp4(Path(td) / "peaky.mp4")
            ok_before, _, _ = check_loudness(path)
            self.assertFalse(ok_before)
            final = apply_loudness_target(path)
            self.assertIsNotNone(final)
            self.assertLessEqual(abs(final - (-14.0)), 0.5)
            ok, lufs, reason = check_loudness(path)
            self.assertTrue(ok, reason)
            self.assertLessEqual(abs(lufs - (-14.0)), 0.5)


if __name__ == "__main__":
    unittest.main()
