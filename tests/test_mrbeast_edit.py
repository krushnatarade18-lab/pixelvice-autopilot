import tempfile
import unittest
from pathlib import Path

from src.pipeline import validate_edit_timeline
from src.shorts_edit import (
    BEAT_COUNT,
    CARD_BODY_SIZE,
    CARD_TITLE_SIZE,
    HOOK_TITLE_SIZE,
    HUD_CAPTION_SIZE,
    _bed_events,
    _make_visual,
    _zoompan_filter,
    motion_preset_for_scene,
    scene_duration_for,
    split_narration_captions,
)


def _thirty_two_scene_timeline():
    return {
        "scene_count": 32,
        "scenes": [
            {
                "scene": i,
                "start_seconds": (i - 1) * 1.5,
                "end_seconds": i * 1.5,
                "motion": "punch_in_left",
                "visual_type": "original_motion_graphic",
                "hook": i == 1,
            }
            for i in range(1, 33)
        ],
    }


class MrBeastEditTests(unittest.TestCase):
    def test_beat_count_is_32(self):
        self.assertEqual(BEAT_COUNT, 32)

    def test_narration_splits_into_32_beats(self):
        script = " ".join(f"word{i}" for i in range(160))
        chunks = split_narration_captions(script, BEAT_COUNT)
        self.assertEqual(len(chunks), 32)
        self.assertEqual(" ".join(chunks).split(), script.split())

    def test_hook_title_is_biggest_and_captions_are_bigger(self):
        # HUD caption was 43, now 58; card title was 82, now 96.
        self.assertEqual(HUD_CAPTION_SIZE, 58)
        self.assertGreater(CARD_TITLE_SIZE, 82)
        self.assertGreater(CARD_BODY_SIZE, 42)
        self.assertGreater(HOOK_TITLE_SIZE, CARD_TITLE_SIZE)

    def test_hook_visual_differs_from_later_scenes(self):
        with tempfile.TemporaryDirectory() as td:
            hook = Path(td) / "hook.png"
            plain = Path(td) / "plain.png"
            _make_visual(hook, "Live moment", "Caption text", 1, 32, footage=False)
            _make_visual(plain, "Live moment", "Caption text", 2, 32, footage=False)
            self.assertNotEqual(hook.read_bytes(), plain.read_bytes())

    def test_timeline_requires_hook_on_scene_1_only(self):
        self.assertEqual(
            len(validate_edit_timeline(_thirty_two_scene_timeline(), 48.0)), 32
        )
        no_hook = _thirty_two_scene_timeline()
        no_hook["scenes"][0]["hook"] = False
        with self.assertRaisesRegex(RuntimeError, "hook"):
            validate_edit_timeline(no_hook, 48.0)
        extra_hook = _thirty_two_scene_timeline()
        extra_hook["scenes"][5]["hook"] = True
        with self.assertRaisesRegex(RuntimeError, "hook"):
            validate_edit_timeline(extra_hook, 48.0)

    def test_punch_zooms_alternate_in_and_out_with_fast_range(self):
        presets = [motion_preset_for_scene(i) for i in range(1, 33)]
        self.assertEqual(
            set(presets),
            {"punch_in_left", "punch_in_right", "punch_out_left", "punch_out_right"},
        )
        self.assertTrue(presets[0].startswith("punch_in"))
        self.assertTrue(presets[1].startswith("punch_out"))
        self.assertTrue(presets[2].startswith("punch_in"))
        self.assertTrue(presets[3].startswith("punch_out"))
        for i in range(1, 33):
            zoom_filter = _zoompan_filter(i)
            self.assertIn("1.14", zoom_filter)
            self.assertIn("0.004", zoom_filter)

    def test_scene_duration_snaps_to_whole_frames(self):
        # 45 s / 32 beats = 1.40625 s is a fractional frame: the segment
        # container outruns its frames and concat drifts off 25 fps.
        for total in (45.0, 48.0, 50.3, 60.0):
            scene = scene_duration_for(total, BEAT_COUNT)
            self.assertAlmostEqual(scene * 25, round(scene * 25))
            self.assertLessEqual(abs(scene * BEAT_COUNT - total), 0.75)

    def test_bed_events_align_to_cuts_and_five_second_impacts(self):
        events = _bed_events(45.0, 32)
        whooshes = [t for t, kind in events if kind == "whoosh"]
        self.assertEqual(len(whooshes), 31)
        self.assertAlmostEqual(whooshes[0], 45.0 / 32, places=2)
        impacts = [t for t, kind in events if kind == "impact"]
        self.assertEqual(impacts, [5.0, 10.0, 15.0, 20.0, 25.0, 30.0, 35.0, 40.0])


if __name__ == "__main__":
    unittest.main()
