"""15 Dec 2026 next-level: loudness, brightness, hook, title."""
import inspect
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src import quality_control, refcopy, shorts_edit


class NextLevelTests(unittest.TestCase):
    def test_loudness_gate_tight(self):
        import inspect
        sig = inspect.signature(quality_control.check_loudness)
        assert sig.parameters["low"].default == -15.0
        assert sig.parameters["high"].default == -12.0

    def test_hook_late_tighter(self):
        assert refcopy.HOOK_LATE_SECONDS == 5.0
        assert refcopy.HOOK_LEAD_SECONDS <= 1.2

    def test_no_strong_word_rejected(self):
        segs = [{"start": 0, "end": 3, "text": "walking to the store now"},
                {"start": 3, "end": 6, "text": "maybe we buy some food"}]
        ok, _power, _sig, reasons = refcopy.moment_confirmation(
            {"clip_start_seconds": 0, "ai_highlight_score": 95}, segs)
        assert not ok
        assert any("strong word" in r for r in reasons)


    def test_loudnorm_target_not_minus16(self):
        src = Path(shorts_edit.__file__).read_text()
        self.assertNotIn("loudnorm=I=-16", src)
        self.assertIn("loudnorm=I=-14.5", src)

    def test_title_strengthen(self):
        self.assertEqual(refcopy.strengthen_title("He walked around quietly", "GTA 6"),
                         "He walked around quietly in GTA 6")
        self.assertEqual(refcopy.strengthen_title("GTA 6 IS OVER!", "GTA 6"), "GTA 6 IS OVER!")

    def test_brightness_gate_exists(self):
        ok, luma, _ = quality_control.check_brightness("/nonexistent.mp4")
        self.assertFalse(ok)
        self.assertIsNone(luma)


    def test_ai_disclosure_off(self):
        from src import pipeline
        status, _ = pipeline.upload_status()
        self.assertIs(status["containsSyntheticMedia"], False)

    def test_seo_tags_and_pinned(self):
        topic = {"creator_name": "TheBurntPeanut", "source_title": "GTA 6 RP"}
        tags = refcopy.build_seo_tags(topic)
        self.assertIn("GTA 6", tags)
        self.assertTrue(any("TheBurntPeanut" in x for x in tags))
        self.assertIn("subscribe", refcopy.build_pinned_comment(topic).lower())
        desc = refcopy.build_reference_description(topic)
        self.assertIn("#GTAVI", desc)

    def test_full_framing_no_centre_crop(self):
        src = Path(shorts_edit.__file__).read_text()
        self.assertIn("force_original_aspect_ratio=decrease", src)
        self.assertIn("gblur=sigma=40", src)


if __name__ == "__main__":
    unittest.main()
