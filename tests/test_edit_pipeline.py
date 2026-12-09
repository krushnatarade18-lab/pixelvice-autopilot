import tempfile
import unittest
from pathlib import Path

from src.pipeline import validate_edit_timeline, validate_render_media
from src.shorts_edit import motion_preset_for_scene, split_narration_captions, uses_gameplay, validate_gameplay_source


class EditPipelineTests(unittest.TestCase):
    def test_narration_captions_preserve_script_words_in_order(self):
        # Ultra-max: chunks are complete phrases in script order, never
        # word-count slices. A phrase may repeat across beats.
        script = ("Okay, this is a test. Watch the stunt unfold here. "
                  "Tell us what you think, and follow for more.") * 4
        chunks = split_narration_captions(script, 32)
        self.assertEqual(len(chunks), 32)
        from src.content_gates import captions_are_complete_phrases
        ok, reason = captions_are_complete_phrases(script, chunks)
        self.assertTrue(ok, reason)

    def test_narration_captions_skip_too_short_scripts(self):
        self.assertEqual(split_narration_captions("Only a few words", 32), [])
    def test_gameplay_coverage_keeps_intro_and_outro_cards(self):
        total = 32
        footage_beats = [i for i in range(1, total + 1) if uses_gameplay(i, total, True)]
        self.assertEqual(len(footage_beats), 28)
        self.assertNotIn(1, footage_beats)
        self.assertNotIn(3, footage_beats)
        self.assertNotIn(30, footage_beats)
        self.assertNotIn(32, footage_beats)

    def test_camera_motion_cycles_through_four_distinct_presets(self):
        presets = [motion_preset_for_scene(i) for i in range(1, 33)]
        self.assertEqual(set(presets), {"punch_in_left", "punch_in_right", "punch_out_left", "punch_out_right"})
        self.assertEqual(presets[:4], presets[4:8])

    def test_gameplay_source_requires_video_stream(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "clip.mp4"
            path.write_bytes(b"test")
            clip = {"path": path, "start_seconds": 0, "end_seconds": 5}
            with self.assertRaisesRegex(ValueError, "no video stream"):
                validate_gameplay_source(clip, {"streams": [{"codec_type": "audio"}], "format": {"duration": "10"}})

    def test_gameplay_source_rejects_timecodes_beyond_media_duration(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "clip.mp4"
            path.write_bytes(b"test")
            clip = {"path": path, "start_seconds": 8, "end_seconds": 12}
            info = {"streams": [{"codec_type": "video"}], "format": {"duration": "10"}}
            with self.assertRaisesRegex(ValueError, "exceed the source media duration"):
                validate_gameplay_source(clip, info)

    def test_gameplay_source_accepts_valid_media_and_returns_duration(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "clip.mp4"
            path.write_bytes(b"test")
            clip = {"path": path, "start_seconds": 2, "end_seconds": 8}
            info = {"streams": [{"codec_type": "video"}], "format": {"duration": "10"}}
            self.assertEqual(validate_gameplay_source(clip, info), 10.0)
    def test_render_preflight_accepts_vertical_60fps_with_audio(self):
        info = {"format": {"duration": "48.0"}, "streams": [
            {"codec_type": "video", "width": 1080, "height": 1920, "r_frame_rate": "60/1"},
            {"codec_type": "audio", "sample_rate": "48000", "channels": 2, "duration": "48.0"}
        ]}
        result = validate_render_media(info)
        self.assertEqual(result["fps"], 60.0)
        self.assertEqual(result["sample_rate"], 48000)

    def test_render_preflight_rejects_wrong_frame_rate(self):
        info = {"format": {"duration": "48.0"}, "streams": [
            {"codec_type": "video", "width": 1080, "height": 1920, "r_frame_rate": "30/1"},
            {"codec_type": "audio", "sample_rate": "48000", "channels": 2, "duration": "48.0"}
        ]}
        with self.assertRaisesRegex(RuntimeError, "60 FPS"):
            validate_render_media(info)

    def test_render_preflight_rejects_audio_that_ends_early(self):
        info = {"format": {"duration": "48.0"}, "streams": [
            {"codec_type": "video", "width": 1080, "height": 1920, "r_frame_rate": "60/1"},
            {"codec_type": "audio", "sample_rate": "48000", "channels": 2, "duration": "40.0"}
        ]}
        with self.assertRaisesRegex(RuntimeError, "audio does not cover"):
            validate_render_media(info)

    def test_timeline_must_have_32_scenes_and_cover_full_video(self):
        scenes = [
            {"scene": i, "start_seconds": (i - 1) * 1.5, "end_seconds": i * 1.5, "motion": "punch_in_left", "visual_type": "original_motion_graphic", "hook": i == 1}
            for i in range(1, 33)
        ]
        timeline = {"scene_count": 32, "scenes": scenes}
        self.assertEqual(len(validate_edit_timeline(timeline, 48.0)), 32)

    def test_timeline_rejects_missing_scenes(self):
        timeline = {"scene_count": 31, "scenes": [
            {"scene": i + 1, "start_seconds": i * 1.5, "end_seconds": (i + 1) * 1.5, "motion": "punch_in_left", "visual_type": "original_motion_graphic", "hook": i == 0}
            for i in range(31)
        ]}
        with self.assertRaisesRegex(RuntimeError, "32 timed editorial scenes"):
            validate_edit_timeline(timeline, 46.5)

    def test_timeline_rejects_gaps_and_overlaps(self):
        gap = {"scene_count": 32, "scenes": [
            {"scene": i + 1, "start_seconds": i * 1.5 + (0.2 if i else 0), "end_seconds": (i + 1) * 1.5, "motion": "punch_in_left", "visual_type": "original_motion_graphic", "hook": i == 0}
            for i in range(32)
        ]}
        with self.assertRaisesRegex(RuntimeError, "invalid or overlapping"):
            validate_edit_timeline(gap, 48.0)

    def test_timeline_rejects_scene_without_motion_preset(self):
        scenes = [
            {"scene": i, "start_seconds": (i - 1) * 1.5, "end_seconds": i * 1.5,
             "motion": "unknown" if i == 4 else "punch_in_left",
             "visual_type": "original_motion_graphic", "hook": i == 1}
            for i in range(1, 33)
        ]
        with self.assertRaisesRegex(RuntimeError, "camera-motion preset"):
            validate_edit_timeline({"scene_count": 32, "scenes": scenes}, 48.0)

    def test_timeline_requires_agreement_reference_for_gameplay(self):
        scenes = [
            {"scene": i, "start_seconds": (i - 1) * 1.5, "end_seconds": i * 1.5,
             "motion": "punch_in_left", "visual_type": "authorized_gameplay_with_hud",
             "source_file": "clip.mp4", "source_in_seconds": 1, "source_out_seconds": 3, "hook": i == 1}
            for i in range(1, 33)
        ]
        with self.assertRaisesRegex(RuntimeError, "agreement reference"):
            validate_edit_timeline({"scene_count": 32, "scenes": scenes}, 48.0)
    def test_timeline_rejects_gameplay_visual_without_source_file(self):
        scenes = [
            {"scene": i, "start_seconds": (i - 1) * 1.5, "end_seconds": i * 1.5,
             "motion": "punch_in_left",
             "visual_type": "authorized_gameplay_with_hud" if i == 5 else "original_motion_graphic", "hook": i == 1}
            for i in range(1, 33)
        ]
        with self.assertRaisesRegex(RuntimeError, "missing its source file"):
            validate_edit_timeline({"scene_count": 32, "scenes": scenes}, 48.0)

    def test_timeline_rejects_gameplay_count_mismatch(self):
        scenes = [
            {"scene": i, "start_seconds": (i - 1) * 1.5, "end_seconds": i * 1.5,
             "motion": "punch_in_left", "visual_type": "original_motion_graphic", "hook": i == 1}
            for i in range(1, 33)
        ]
        with self.assertRaisesRegex(RuntimeError, "gameplay scene count"):
            validate_edit_timeline({"scene_count": 32, "gameplay_scene_count": 1, "scenes": scenes}, 48.0)

    def test_timeline_rejects_absolute_source_paths(self):
        scenes = [
            {"scene": i, "start_seconds": (i - 1) * 1.5, "end_seconds": i * 1.5,
             "motion": "punch_in_left",
             "visual_type": "authorized_gameplay_with_hud" if i == 2 else "original_motion_graphic",
             "source_file": "/tmp/private/clip.mp4" if i == 2 else None,
             "source_in_seconds": 1 if i == 2 else None,
             "source_out_seconds": 3 if i == 2 else None,
             "agreement_reference": "AGREEMENT-1" if i == 2 else None, "hook": i == 1}
            for i in range(1, 33)
        ]
        with self.assertRaisesRegex(RuntimeError, "basename"):
            validate_edit_timeline({"scene_count": 32, "scenes": scenes}, 48.0)
    def test_timeline_rejects_incomplete_video_coverage(self):
        scenes = [
            {"scene": i, "start_seconds": (i - 1) * 1.5, "end_seconds": i * 1.5,
             "motion": "punch_in_left", "visual_type": "original_motion_graphic", "hook": i == 1}
            for i in range(1, 33)
        ]
        with self.assertRaisesRegex(RuntimeError, "does not cover"):
            validate_edit_timeline({"scene_count": 32, "scenes": scenes}, 52.0)


if __name__ == "__main__":
    unittest.main()
