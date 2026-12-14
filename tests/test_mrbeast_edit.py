import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from src.pipeline import validate_edit_timeline
from src.shorts_edit import (
    BEAT_COUNT,
    CARD_BODY_SIZE,
    CARD_TITLE_SIZE,
    HOOK_TITLE_SIZE,
    HUD_CAPTION_SIZE,
    _bed_events,
    _make_headline_png,
    _make_visual,
    _original_mode_for,
    _run,
    beats_for_duration,
    build_beats,
    caption_pass_command,
    _zoompan_filter,
    final_audio_mix_filters,
    headline_overlay_filters,
    measure_loudnorm,
    motion_preset_for_scene,
    normalize_narration_audio,
    scene_duration_for,
    split_narration_captions,
)


def _white_pixels(path, box):
    """Set of (x, y) near-white opaque pixels inside box (x0, y0, x1, y1)."""
    from PIL import Image
    img = Image.open(path).convert("RGBA").crop(box)
    pixels = img.load()
    white = set()
    for y in range(img.height):
        for x in range(img.width):
            r, g, b, a = pixels[x, y]
            if a > 200 and r > 200 and g > 200 and b > 200:
                white.add((x, y))
    return white


def _white_bbox(pixels):
    return (min(x for x, _ in pixels), max(x for x, _ in pixels),
            min(y for _, y in pixels), max(y for _, y in pixels))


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
        # Ultra-max: each beat shows a complete phrase, never a mid-phrase
        # fragment (9 Dec 2026: "is worth a closer"). A phrase may span
        # two beats, so the joined chunks can repeat words.
        script = ("Okay, this is a test. Watch the stunt unfold here. "
                  "Tell us what you think, and follow for more.") * 4
        chunks = split_narration_captions(script, BEAT_COUNT)
        self.assertEqual(len(chunks), 32)
        phrases = set(split_narration_captions.__wrapped__ if False else [])
        from src.content_gates import split_into_phrases
        phrase_set = set(split_into_phrases(script))
        for chunk in chunks:
            self.assertIn(chunk, phrase_set)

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

    def test_headline_text_is_not_baked_into_segments(self):
        # Regression (10 Dec 2026): the headline was baked into each beat's
        # segment, so the 0.25 s xfade showed the old and new headline at
        # once. Segments must carry no headline text; the headline lives
        # in its own PNG, overlaid after the xfade.
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            for footage, box in ((True, (78, 177, 978, 317)),
                                 (False, (78, 600, 978, 1400))):
                with_text = td / f"with_{footage}.png"
                without_text = td / f"without_{footage}.png"
                headline_only = td / f"headline_{footage}.png"
                _make_visual(with_text, "Mud Racing in GTA 6", "Caption text",
                             3, 32, footage=footage)
                _make_visual(without_text, "Mud Racing in GTA 6", "Caption text",
                             3, 32, footage=footage, include_text=False)
                _make_headline_png(headline_only, "Mud Racing in GTA 6",
                                   "Caption text", 3, 32, footage=footage)
                with_white = _white_pixels(with_text, box)
                without_white = _white_pixels(without_text, box)
                headline_white = _white_pixels(headline_only, box)
                self.assertGreater(len(with_white), 0)
                self.assertEqual(without_white, set())
                self.assertGreater(len(headline_white), 0)
                # The standalone headline PNG carries the text at exactly
                # the same pixels as the old baked-in visual.
                self.assertEqual(_white_bbox(headline_white), _white_bbox(with_white))

    def test_headline_overlay_windows_never_overlap(self):
        # Regression (10 Dec 2026): two headlines were visible at once
        # during the xfade. The post-xfade overlay windows must be
        # adjacent and never overlap, so only one headline is ever shown.
        import re
        scene_duration, transition = 1.9, 0.25
        step = scene_duration - transition
        timeline = [
            {"start_seconds": round(i * step, 3),
             "end_seconds": round(i * step + scene_duration, 3)}
            for i in range(32)
        ]
        fragment, label = headline_overlay_filters(
            timeline, [f"headline_{i + 1:02d}.png" for i in range(32)])
        windows = re.findall(r"enable='between\(t,([0-9.]+),([0-9.]+)\)", fragment)
        self.assertEqual(len(windows), 32)
        self.assertEqual(label, "vhl32")
        self.assertEqual(fragment.count("overlay="), 32)
        self.assertEqual(fragment.count("fade=t=in"), 32)
        starts = [float(start) for start, _ in windows]
        ends = [float(end) for _, end in windows]
        for i in range(31):
            self.assertEqual(ends[i], starts[i + 1])
        self.assertEqual(ends[-1], timeline[-1]["end_seconds"])
        for i in range(32):
            self.assertIn(f"[{i + 1}:v]", fragment)

    def test_final_mix_keeps_creator_voice_audible(self):
        # Krishna, 10 Dec 2026: the creator's voice was buried under our
        # narration (game audio 0.30, ducked hard). The mix must keep the
        # creator audible and let the moment peak breathe.
        filters = final_audio_mix_filters(60.0, peak_start=30.0, peak_end=31.9)
        self.assertIn("[0:a]volume=0.55", filters)
        self.assertNotIn("volume=0.30", filters)
        self.assertIn("threshold=0.06:ratio=3.5", filters)
        self.assertIn("volume=0.45:enable='between(t,30.000,31.900)'", filters)
        self.assertIn("[voiceout][duckedgame][duckedfx]amix", filters)
        # No peak: no dip, the voice goes straight to the mix.
        no_peak = final_audio_mix_filters(60.0)
        self.assertNotIn("volume=0.45", no_peak)
        self.assertIn("[voice][duckedgame][duckedfx]amix", no_peak)

    def test_final_mix_uses_linear_loudnorm_when_measured(self):
        # Runs #42/#43 (11 Dec 2026): a single-pass loudnorm in the live
        # mix graph stalled the final mix for ~50 min with no output.
        # With measured values the filter must run in linear mode (a plain
        # gain) and the mix must end on the first input, never wait on a
        # straggler EOF (duration=longest).
        measured = {
            "input_i": "-19.91", "input_tp": "-1.67", "input_lra": "1.90",
            "input_thresh": "-30.35", "target_offset": "0.47",
        }
        filters = final_audio_mix_filters(25.0, peak_start=12.0, peak_end=14.0,
                                          loudnorm_measured=measured)
        self.assertIn("linear=true", filters)
        self.assertIn("measured_I=-19.91", filters)
        self.assertIn("measured_TP=-1.67", filters)
        self.assertIn("measured_LRA=1.90", filters)
        self.assertIn("measured_thresh=-30.35", filters)
        self.assertIn("offset=0.47", filters)
        self.assertIn("amix=inputs=3:duration=first", filters)
        self.assertNotIn("duration=longest", filters)

    def test_final_mix_skips_loudnorm_without_measurement(self):
        # No measured values: the mix must skip loudnorm entirely rather
        # than risk the single-pass stall. acompressor + limiter still
        # guard the level.
        filters = final_audio_mix_filters(25.0)
        self.assertNotIn("loudnorm", filters)
        self.assertIn("acompressor=threshold=-19dB", filters)
        # 0.84 (~-1.5 dB): true peak stays under the -1 dBTP QC gate.
        self.assertIn("alimiter=limit=0.84", filters)
        self.assertIn("amix=inputs=3:duration=first", filters)

    def test_measure_loudnorm_parses_json(self):
        fake_stderr = (
            '[Parsed_loudnorm_0 @ 0x123] {\n'
            '\t"input_i" : "-19.91",\n'
            '\t"input_tp" : "-1.67",\n'
            '\t"input_lra" : "1.90",\n'
            '\t"input_thresh" : "-30.35",\n'
            '\t"output_i" : "-16.00",\n'
            '\t"output_tp" : "-1.50",\n'
            '\t"output_lra" : "11.00",\n'
            '\t"output_thresh" : "-27.00",\n'
            '\t"normalization_type" : "dynamic",\n'
            '\t"target_offset" : "0.47"\n'
            '}\n'
        )
        result = mock.Mock(returncode=0, stderr=fake_stderr)
        with mock.patch("src.shorts_edit.subprocess.run", return_value=result):
            measured = measure_loudnorm("voice.mp3")
        self.assertEqual(measured, {
            "input_i": "-19.91", "input_tp": "-1.67", "input_lra": "1.90",
            "input_thresh": "-30.35", "target_offset": "0.47",
        })

    def test_measure_loudnorm_returns_none_on_failure(self):
        result = mock.Mock(returncode=1, stderr="")
        with mock.patch("src.shorts_edit.subprocess.run", return_value=result):
            self.assertIsNone(measure_loudnorm("voice.mp3"))
        with mock.patch("src.shorts_edit.subprocess.run",
                        side_effect=subprocess.TimeoutExpired(cmd="ffmpeg", timeout=120)):
            self.assertIsNone(measure_loudnorm("voice.mp3"))

    def test_run_times_out_instead_of_hanging(self):
        # A hung ffmpeg must fail fast with a readable cause, never sit
        # until the platform step timeout (runs #42/#43, 11 Dec 2026).
        with self.assertRaises(RuntimeError) as ctx:
            _run([sys.executable, "-c", "import time; time.sleep(30)"],
                 timeout=0.2, label="sleep test")
        self.assertIn("Timed out", str(ctx.exception))
        self.assertIn("sleep test", str(ctx.exception))

    def test_normalize_narration_audio_produces_exact_duration_wav(self):
        # The daily narration is an Edge TTS MP3 (24 kHz mono, unknown
        # length). Normalisation must give a clean 48 kHz stereo WAV of
        # exactly the video duration, so the mix input is deterministic.
        import wave
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "voice.mp3"
            subprocess.run(
                ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i",
                 "sine=frequency=440:duration=3", "-c:a", "libmp3lame",
                 "-ar", "24000", "-ac", "1", str(src)],
                check=True)
            out = normalize_narration_audio(src, 5.0, td)
            self.assertEqual(out.name, "voice_normalised.wav")
            with wave.open(str(out), "rb") as wav:
                self.assertEqual(wav.getframerate(), 48000)
                self.assertEqual(wav.getnchannels(), 2)
                self.assertAlmostEqual(
                    wav.getnframes() / wav.getframerate(), 5.0, places=2)

    def test_original_mode_is_all_footage_when_window_covers_it(self):
        # Krishna, 10 Dec 2026: no big colourful text, no cards — the video
        # must look like the creator's own video. All 32 beats are real
        # gameplay when the distinct window covers them.
        original, beats, transition, _ = _original_mode_for(60.0, 60.0)
        self.assertTrue(original)
        self.assertEqual(beats, 32)
        self.assertEqual(transition, 0.0)
        original, beats, _, _ = _original_mode_for(25.0, 25.0)
        self.assertTrue(original)
        self.assertEqual(beats, 32)

    def test_original_mode_falls_back_to_cards_on_short_windows(self):
        # The no-loop gate still rules: a window shorter than the duration
        # cannot cover 32 footage beats, so the card split is used instead
        # of looping frames. (Legacy path; the daily moment path always has
        # window == duration.)
        original, beats, _, _ = _original_mode_for(45.0, 41.0)
        self.assertFalse(original)
        self.assertEqual(beats, 28)
        # Run #42 (11 Dec 2026): the slow-motion beat consumes only
        # scene_duration / 1.5 of source, so a 50 s window DOES cover 32
        # footage beats (49.61 s needed) — the old full-length count
        # wrongly rejected it into the card split.
        original, beats, _, _ = _original_mode_for(50.0, 50.0)
        self.assertTrue(original)
        self.assertEqual(beats, 32)
        original, beats, _, _ = _original_mode_for(60.0, 60.0, has_gameplay=False)
        self.assertFalse(original)
        self.assertEqual(beats, 0)

    def test_visual_without_hud_is_fully_transparent(self):
        # Original look: no headline box, no labels, no progress bar.
        from PIL import Image
        with tempfile.TemporaryDirectory() as td:
            plain = Path(td) / "plain.png"
            _make_visual(plain, "Mud Racing in GTA 6", "Caption text",
                         3, 32, footage=True, hud=False)
            img = Image.open(plain).convert("RGBA")
            self.assertEqual(img.getchannel("A").getextrema(), (0, 0))

    def test_headline_overlay_pass_is_skipped_with_no_headlines(self):
        # Original mode writes no headline PNGs, so the overlay pass must
        # be a no-op and the caption-only pass runs instead.
        self.assertEqual(headline_overlay_filters([], []), ("", "0:v"))

    def test_caption_pass_bounds_output_duration(self):
        # Run #42 (11 Dec 2026): a 27 s card-split render hung 55 min in
        # the headline-overlay + caption pass. The 32 headline PNGs are
        # ``-loop 1`` inputs that never send EOF, and the pass had no
        # output ``-t`` — ffmpeg kept encoding past the 27 s video (the
        # partial output was already 52.6 s long when killed). The pass
        # must always carry ``-t <duration>`` so it terminates, with
        # headline inputs (card split) and without them (original mode).
        for headline_paths in ([Path("headline_01.png")], []):
            cmd = caption_pass_command(
                Path("assembled_video.mp4"), headline_paths,
                "[0:v]drawtext=text='hi'[vout]", "vout",
                Path("captioned_video.mp4"), 27.0)
            self.assertIn("-t", cmd)
            self.assertEqual(cmd[cmd.index("-t") + 1], "27.000")
            # The bound must sit on the output (after the maps, before
            # the output path) so it actually limits the encode.
            self.assertLess(cmd.index("-map"), cmd.index("-t"))
            self.assertLess(cmd.index("-t"), len(cmd) - 1)
            self.assertEqual(cmd[-1], "captioned_video.mp4")

    def test_short_moment_renders_all_footage_original(self):
        # Run #42 geometry: a 27 s moment with a 27 s window. The
        # slow-motion beat consumes only scene_duration / 1.5 of source,
        # so the 32 footage beats need 26.92 s — inside the 27 s window.
        # The render must be all-footage original (no cards, no headline
        # boxes, no progress bar) with the minimum 32 beats, not the card
        # split the old full-length count fell back to.
        original, beats, transition, _ = _original_mode_for(27.0, 27.0)
        self.assertTrue(original)
        self.assertEqual(beats, 32)
        self.assertEqual(beats_for_duration(27.0), 32)
        self.assertEqual(transition, 0.0)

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
        # container outruns its frames and concat drifts off 60 fps.
        for total in (45.0, 48.0, 50.3, 60.0):
            scene = scene_duration_for(total, BEAT_COUNT)
            self.assertAlmostEqual(scene * 60, round(scene * 60))
            self.assertLessEqual(abs(scene * BEAT_COUNT - total), 0.75)

    def test_bed_events_align_to_cuts_and_five_second_impacts(self):
        events = _bed_events(45.0, 32)
        whooshes = [t for t, kind in events if kind == "whoosh"]
        self.assertEqual(len(whooshes), 31)
        self.assertAlmostEqual(whooshes[0], 45.0 / 32, places=2)
        impacts = [t for t, kind in events if kind == "impact"]
        self.assertEqual(impacts, [5.0, 10.0, 15.0, 20.0, 25.0, 30.0, 35.0, 40.0])

    def test_beats_follow_the_video_length(self):
        # Krishna, 10 Dec 2026: no fixed 60 s rule — the Short follows
        # the funny part's natural length (up to 3 min). Scenes stay
        # ~1.9 s, so longer videos get more beats instead of slower cuts.
        self.assertEqual(beats_for_duration(60.0), 32)
        self.assertEqual(beats_for_duration(65.0), 35)
        self.assertEqual(beats_for_duration(90.0), 48)
        self.assertEqual(beats_for_duration(180.0), 96)
        self.assertEqual(beats_for_duration(30.0), 32)

    def test_build_beats_ends_on_the_payoff_not_a_loop_back(self):
        # Great ending (Krishna, 10 Dec 2026): the last beat is the
        # payoff, never "WATCH IT AGAIN".
        topic = {"title": "Mud Racing in GTA 6!", "creator_name": "Typical Gamer",
                 "auto_detected_candidate": True, "setup": "A mud race.",
                 "what_happened": "The truck flips.", "why_it_landed": "Nobody expected it."}
        beats = build_beats(topic, 35)
        self.assertEqual(len(beats), 35)
        self.assertEqual(beats[0][0], "LIVE MOMENT")
        self.assertEqual(beats[-1], ("THAT IS THE MOMENT", "Mud Racing in GTA 6!"))
        self.assertNotIn("WATCH IT AGAIN", [headline for headline, _ in beats])
        # Default is still 32 beats.
        self.assertEqual(len(build_beats(topic)), 32)

    def test_validate_timeline_accepts_more_than_32_scenes(self):
        # Variable length: a 65 s video has 35 scenes, not 32.
        scenes = []
        for i in range(1, 36):
            scenes.append({
                "scene": i, "start_seconds": (i - 1) * 1.857,
                "end_seconds": i * 1.857, "motion": "punch_in_left",
                "visual_type": "authorized_gameplay_with_hud",
                "source_file": "clip.mp4", "source_in_seconds": 0.0,
                "source_out_seconds": 1.857, "agreement_reference": "TOP_VIDEO_NO_WRITTEN_PERMISSION_RECORDED",
                "hook": i == 1,
            })
        timeline = {"scene_count": 35, "scenes": scenes,
                    "duration_seconds": 35 * 1.857, "gameplay_scene_count": 35}
        self.assertEqual(len(validate_edit_timeline(timeline, 35 * 1.857)), 35)


if __name__ == "__main__":
    unittest.main()
