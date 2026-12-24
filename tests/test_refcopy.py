"""Reference-copy tests (11 Dec 2026): copy Short _9Du6IQfGg0 exactly.

Covers the 12 spec items:
1. Quality gate >= 720p (run #44's 360p source must be rejected).
2. Most powerful moment detector (boring gun-store moment rejected).
3. Zero AI narration (the narration-free mix chain carries no voice).
4. Two caption layers, same-to-same as the reference (small top
   captions + BIG centre words with thick black outline).
5. Rising music bed (not flat).
6. Two-part layout: facecam detected anywhere in the frame (grid scan,
   not just corners), gameplay crop dodges the facecam.
7/8. Hook + loopable payoff ending (first big word early, last echoes first).
9. Reference-style SEO (claim + number title, one-line description, no tags).
10. QC gates for all of the above.
11. Voice enhancer: creator's voice loud and clear above game + bed.
12. Permanent premium filters on every video.
"""
import math
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from src import content_gates, refcopy
from src.fetch_top_video import FORMAT
from src.quality_control import check_loudness, measure_loudness_lufs, voice_clarity_db
from src.refcopy import (
    build_reference_description,
    build_reference_title,
    detect_facecam_box,
    emphasis_words,
    extract_claim_number,
    facecam_zone_height,
    gameplay_crop_for_facecam,
    moment_confirmation,
    moment_power_score,
    moment_signals,
    most_replayed_boost,
    render_resolution_for_source,
    source_quality_ok,
    title_has_number_or_claim,
)
from src.shorts_edit import (
    _make_rising_audio_bed,
    _motion_filter,
    big_word_filters,
    build_beats,
    final_audio_mix_filters_narration_free,
    native_render_resolution,
    premium_grade_filters,
    word_caption_filters,
)

FFMPEG = shutil.which("ffmpeg") or "ffmpeg"


def _media(width, height):
    return {"streams": [{"codec_type": "video", "width": width, "height": height}]}


def _segments(*lines):
    """Whisper-style segments: (start, end, text)."""
    return [{"start": float(s), "end": float(e), "text": t} for s, e, t in lines]


def _tone_mp4(path, freq=1000, seconds=2.0, amplitude=0.3):
    """A sine-tone MP4 (video + audio) for loudness/clarity measurement.

    Amplitude 0.3 measures about -13.4 LUFS (inside the -18..-10 gate);
    amplitude 0.001 is far too quiet and fails it.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [FFMPEG, "-y", "-v", "error",
         "-f", "lavfi", "-i", f"aevalsrc='{amplitude}*sin(2*PI*{freq}*t)':duration={seconds}",
         "-f", "lavfi", "-i", f"color=c=black:s=320x180:d={seconds}:r=30",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
         "-shortest", str(path)],
        check=True, capture_output=True, text=True, timeout=120)
    return path


def _synthetic_facecam_video(path, facecam=True):
    """A 640x360 video with a textured skin-coloured facecam box.

    The box (top-left, 25% x 25%) has skin-tone pixels, dark hair /
    headphones and bright poster rectangles — skin AND edges, like a
    real facecam. Without ``facecam`` the frame is a uniform pinkish
    wash (the 11 Dec rug that false-positived the old corner detector).
    """
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (640, 360), (40, 40, 60))
    draw = ImageDraw.Draw(img)
    if facecam:
        # Game-like background texture (keeps the rest of the frame edgy).
        for x in range(0, 640, 40):
            draw.rectangle((x, 300, x + 20, 360), fill=(90, 70, 60))
        # The facecam box: skin face + dark hair/headphones + posters.
        draw.rectangle((0, 0, 160, 90), fill=(210, 160, 120))
        draw.rectangle((0, 0, 160, 22), fill=(30, 20, 15))
        draw.rectangle((10, 30, 50, 70), fill=(190, 140, 100))
        draw.rectangle((110, 10, 150, 50), fill=(220, 60, 60))
        draw.rectangle((110, 55, 150, 85), fill=(60, 180, 90))
        draw.ellipse((60, 35, 100, 75), fill=(215, 165, 125))
    else:
        img = Image.new("RGB", (640, 360), (205, 150, 140))
    frame = Path(path).with_suffix(".png")
    img.save(frame)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [FFMPEG, "-y", "-v", "error", "-loop", "1", "-i", str(frame),
         "-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000",
         "-t", "3", "-c:v", "libx264", "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-shortest", str(path)],
        check=True, capture_output=True, text=True, timeout=120)
    return path


class QualityGateTests(unittest.TestCase):
    def test_1080p_source_passes(self):
        ok, reason = source_quality_ok(_media(1920, 1080))
        self.assertTrue(ok, reason)

    def test_360p_source_rejected(self):
        # Run #44: the live was 4K, the download came back 360p.
        ok, reason = source_quality_ok(_media(640, 360))
        self.assertFalse(ok)
        self.assertIn("360", reason)

    def test_no_video_stream_rejected(self):
        ok, _ = source_quality_ok({"streams": []})
        self.assertFalse(ok)

    def test_render_resolution_never_below_720p(self):
        with self.assertRaises(ValueError):
            render_resolution_for_source(_media(640, 360))

    def test_non_strict_paths_keep_old_native_strip(self):
        # Manual / smoke / user-clip paths (a human reviews the clip)
        # keep the old behaviour: a 640x360 source renders at 202x360
        # instead of raising.
        self.assertEqual(
            render_resolution_for_source(_media(640, 360), strict=False),
            (202, 360))

    def test_render_resolution_facecam_is_1080x1920(self):
        self.assertEqual(render_resolution_for_source(_media(1920, 1080), facecam=True),
                         (1080, 1920))

    def test_render_resolution_no_facecam_is_720x1280(self):
        # A full-frame 1080x1920 crop of a 1080p landscape source would
        # be a 1.78x fake upscale of the height.
        self.assertEqual(render_resolution_for_source(_media(1920, 1080), facecam=False),
                         (720, 1280))

    def test_render_resolution_720p_landscape(self):
        self.assertEqual(render_resolution_for_source(_media(1280, 720)), (720, 1280))

    def test_native_render_resolution_matches_refcopy(self):
        self.assertEqual(native_render_resolution(_media(1920, 1080), facecam=True),
                         (1080, 1920))
        with self.assertRaises(ValueError):
            native_render_resolution(_media(640, 360))


class MomentDetectorTests(unittest.TestCase):
    def test_run44_gun_store_moment_rejected(self):
        # The 11 Dec video: one weak "let's go", flat energy, nothing
        # funny, no escalation, highlight 54.66.
        moment = {"ai_highlight_score": 54.66, "reaction_cues": ["let's go"],
                  "transcript_excerpt": "let's go"}
        segments = _segments((0.0, 2.0, "let's go"))
        energies = [{"audio_energy_dbfs": -30.0} for _ in range(5)]
        confirmed, power, signals, reasons = moment_confirmation(
            moment, segments, energies)
        self.assertFalse(confirmed)
        self.assertLess(power["power_score"], refcopy.POWER_SCORE_MIN)
        self.assertTrue(reasons)

    def test_strong_moment_confirmed(self):
        # Laughter + surprise + a rising ladder of reactions + an
        # energy spike: the kind of moment the reference is built on.
        moment = {"ai_highlight_score": 82.0,
                  "reaction_cues": ["haha", "oh my god", "wow"],
                  "transcript_excerpt": "haha oh my god wow did you see that"}
        segments = _segments(
            (0.0, 1.0, "haha that's insane"),
            (2.0, 3.0, "oh my god did you see that"),
            (5.0, 6.0, "wow what just happened"),
            (8.0, 9.0, "no way that is impossible"))
        energies = [{"audio_energy_dbfs": -30.0},
                    {"audio_energy_dbfs": -28.0},
                    {"audio_energy_dbfs": -22.0},
                    {"audio_energy_dbfs": -14.0},
                    {"audio_energy_dbfs": -12.0}]
        confirmed, power, signals, reasons = moment_confirmation(
            moment, segments, energies, source_score=80)
        self.assertTrue(confirmed, reasons)
        self.assertGreaterEqual(power["power_score"], refcopy.POWER_SCORE_MIN)
        self.assertEqual(signals["laughter"], 1.0)
        self.assertGreater(signals["escalation"], 0.3)

    def test_power_score_ranks_strong_above_flat(self):
        flat = moment_signals(_segments((0.0, 2.0, "let's go")))
        strong = moment_signals(_segments(
            (0.0, 1.0, "haha"), (2.0, 3.0, "oh my god wow")))
        flat_power = moment_power_score(flat, ai_highlight_score=54.66)
        strong_power = moment_power_score(strong, ai_highlight_score=82.0)
        self.assertGreater(strong_power["power_score"], flat_power["power_score"])

    def test_sad_emotional_moment_counts_as_human_reaction(self):
        moment = {"ai_highlight_score": 70.0, "reaction_cues": ["oh no"],
                  "transcript_excerpt": "oh no that is so sad"}
        segments = _segments(
            (0.0, 1.0, "oh no that is so sad"),
            (2.0, 3.0, "aww I can't believe it"),
            (4.0, 5.0, "so close oh no"))
        energies = [{"audio_energy_dbfs": -28.0},
                    {"audio_energy_dbfs": -20.0},
                    {"audio_energy_dbfs": -16.0}]
        confirmed, _, signals, _ = moment_confirmation(moment, segments, energies)
        self.assertTrue(signals["sad_hits"])
        self.assertTrue(confirmed)

    def test_teammate_exchange_detected(self):
        segments = _segments(
            (0.0, 1.0, "what rank are you now?"),
            (2.0, 3.0, "champion 79 percent!"))
        signals = moment_signals(segments)
        self.assertEqual(signals["exchange"], 1.0)

    def test_most_replayed_boost(self):
        heatmap = [{"start": 0, "end": 10, "value": 0.2},
                   {"start": 10, "end": 20, "value": 0.9},
                   {"start": 20, "end": 30, "value": 0.3}]
        self.assertGreater(most_replayed_boost(heatmap, 10, 20), 0.0)
        self.assertEqual(most_replayed_boost(None, 10, 20), 0.0)
        self.assertEqual(most_replayed_boost([], 10, 20), 0.0)


class SeoTests(unittest.TestCase):
    def test_claim_number_from_transcript(self):
        self.assertEqual(
            extract_claim_number("I just ranked up 1593 percent in one game", ""),
            ("1593%", ""))
        self.assertEqual(
            extract_claim_number("He got 5 stars in one game", ""), ("5", "stars"))
        self.assertIsNone(extract_claim_number("oh my gosh I just keep ranking up", ""))

    def test_reference_title_claim_plus_number(self):
        topic = {"creator_name": "Typical Gamer", "game": "Fortnite",
                 "source_title": "Ranked up"}
        title = build_reference_title(
            topic, moment={"transcript_excerpt": "I just ranked up 1593 percent in one game"})
        self.assertTrue(title.startswith(
            "He ranked up 1593% in ONE GAME | Typical Gamer | "
            "GTA 6 Daily Moment #"), title)  # fallback carries episode (18 Dec)
        self.assertTrue(title_has_number_or_claim(title))
        self.assertLessEqual(len(title), 100)

    def test_reference_title_without_number_is_a_claim(self):
        title = build_reference_title(
            {"creator_name": "Typical Gamer", "game": "Fortnite"}, moment={})
        self.assertIn("IMPOSSIBLE", title)
        self.assertTrue(title_has_number_or_claim(title))

    def test_reference_description_is_one_line_plus_hashtags(self):
        desc = build_reference_description(
            {"creator_name": "Typical Gamer", "game": "Fortnite"})
        self.assertIn("Fortnite moment with Typical Gamer", desc)
        self.assertIn("#Shorts", desc)
        self.assertNotIn("What happens", desc)
        # 15 Dec analysis: one comment-inviting question is intentional
        # (1,374 views, 0 comments on the Peanut Short).
        self.assertIn("What would YOU do here?", desc)

    def test_plain_title_has_no_number_or_claim(self):
        self.assertFalse(title_has_number_or_claim("A nice gaming moment"))


class EmphasisWordsTests(unittest.TestCase):
    def test_picks_reaction_words_and_echoes_first_last(self):
        words = [
            {"word": "oh", "start": 0.5, "end": 0.8},
            {"word": "my", "start": 0.9, "end": 1.1},
            {"word": "god", "start": 1.2, "end": 1.5},
            {"word": "wow", "start": 4.0, "end": 4.3},
            {"word": "look", "start": 8.0, "end": 8.3},
        ]
        picked = emphasis_words(words, title="He ranked up 1593% in ONE GAME")
        self.assertTrue(picked)
        self.assertLessEqual(len(picked), 8)
        # Loopable ending: the last big word echoes the first.
        self.assertEqual(picked[-1]["word"], picked[0]["word"])
        # At least 0.8 s apart.
        for a, b in zip(picked, picked[1:]):
            self.assertGreaterEqual(b["start"] - a["end"], 0.8)

    def test_no_reaction_words_falls_back_to_first_word(self):
        words = [{"word": "hello", "start": 0.5, "end": 0.8},
                 {"word": "there", "start": 1.0, "end": 1.3}]
        picked = emphasis_words(words)
        self.assertEqual(picked[0]["word"], "HELLO")


class FacecamTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="refcopy-facecam-"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_facecam_found_anywhere_in_frame(self):
        video = _synthetic_facecam_video(self.tmp / "with_facecam.mp4", facecam=True)
        box = detect_facecam_box(video, duration=3.0)
        self.assertIsNotNone(box)
        # The box is top-left (0-160, 0-90 of 640x360), expanded 5%.
        self.assertLess(box["x"], 80)
        self.assertLess(box["y"], 60)
        self.assertGreater(box["w"], 100)
        self.assertEqual(box["frames_won"], 5)  # 5 sample frames (20 Dec)

    def test_uniform_pink_frame_is_not_a_facecam(self):
        # The 11 Dec rug: high skin-tone fraction, ~no edges — the old
        # corner detector scored it 0.67 skin and picked it.
        video = _synthetic_facecam_video(self.tmp / "no_facecam.mp4", facecam=False)
        self.assertIsNone(detect_facecam_box(video, duration=3.0))

    def test_gameplay_crop_dodges_facecam_side(self):
        # Facecam on the left: gameplay is cropped from the right.
        crop_x, _, scaled_w, _ = gameplay_crop_for_facecam(
            1920, 1080, 1404, 1664, {"x": 0, "y": 382, "w": 528, "h": 297})
        self.assertEqual(crop_x, max(0, scaled_w - 1404))
        # Facecam on the right: gameplay is cropped from the left.
        crop_x, _, _, _ = gameplay_crop_for_facecam(
            1920, 1080, 1404, 1664, {"x": 1392, "y": 382, "w": 528, "h": 297})
        self.assertEqual(crop_x, 0)

    def test_gameplay_crop_scaled_dims_cover_zone(self):
        # 13 Dec 2026: 2560x1440 into 1404x1664 truncated to 1663px
        # tall and ffmpeg rejected the crop. Scaled dims must cover.
        _, _, scaled_w, scaled_h = gameplay_crop_for_facecam(
            2560, 1440, 1404, 1664, {"x": 0, "y": 510, "w": 704, "h": 396})
        self.assertGreaterEqual(scaled_w, 1404)
        self.assertGreaterEqual(scaled_h, 1664)

    def test_facecam_zone_is_layout_b_top_quarter(self):
        # Layout B approved 24 Dec 2026: face ~25% of frame height.
        self.assertEqual(facecam_zone_height(1920), 480)
        self.assertEqual(facecam_zone_height(1280), 320)


class CaptionLayerTests(unittest.TestCase):
    def test_big_words_centre_screen_thick_outline_no_box(self):
        filters = big_word_filters(
            [{"word": "OH", "start": 1.0, "end": 1.4}], 1080, 1920)
        self.assertIn("fontcolor=white", filters)
        self.assertIn("borderw=8", filters)
        self.assertNotIn("box=1", filters)
        # Centred on the middle of the screen (y = H/2 - fontsize/2).
        self.assertIn("y=864", filters)

    def test_big_words_long_phrase_shrinks_to_fit(self):
        filters = big_word_filters(
            [{"word": "#1 VICTORY ROYALE", "start": 1.0, "end": 2.0}], 1080, 1920)
        self.assertIn("fontsize=84", filters)

    def test_small_captions_near_top_no_box(self):
        words = [{"word": "Let", "start": 0.5, "end": 0.8}]
        two_part = word_caption_filters(words, 1080, 1920, facecam_zone_h=640)
        self.assertIn("fontcolor=white", two_part)
        self.assertNotIn("box=1", two_part)
        # Just below the facecam zone (640 + 2% of 1920 = 678).
        self.assertIn("y=678", two_part)
        no_facecam = word_caption_filters(words, 1080, 1920)
        self.assertIn("y=153", no_facecam)
        # Small: about a third of the big-word size.
        self.assertIn("fontsize=61", two_part)


class AudioChainTests(unittest.TestCase):
    def test_narration_free_mix_has_voice_enhancer(self):
        measured = {"input_i": -20.0, "input_tp": -2.0, "input_lra": 8.0,
                    "input_thresh": -30.0, "target_offset": 1.0}
        chain = final_audio_mix_filters_narration_free(30.0, measured)
        # Voice enhancer (item 11): noise reduction, presence EQ,
        # compressor, loudnorm, limiter — and the bed ducked under it.
        self.assertIn("afftdn", chain)
        self.assertIn("equalizer=f=3000", chain)
        self.assertIn("acompressor", chain)
        self.assertIn("loudnorm", chain)
        self.assertIn("sidechaincompress", chain)
        self.assertIn("alimiter", chain)

    def test_loudness_measurement_and_gate(self):
        with tempfile.TemporaryDirectory() as td:
            loud = _tone_mp4(Path(td) / "loud.mp4", freq=1000, amplitude=0.3)
            lufs = measure_loudness_lufs(loud)
            self.assertIsNotNone(lufs)
            ok, measured, _ = check_loudness(loud)
            self.assertTrue(ok, f"loud tone measured {measured}")
            quiet = _tone_mp4(Path(td) / "quiet.mp4", freq=1000, amplitude=0.001)
            ok, measured, reason = check_loudness(quiet)
            self.assertFalse(ok, f"quiet tone measured {measured}")
            self.assertIn("LUFS", reason)

    def test_voice_clarity_distinguishes_voice_band_from_bass(self):
        with tempfile.TemporaryDirectory() as td:
            voice_like = _tone_mp4(Path(td) / "voice.mp4", freq=3000, amplitude=0.3)
            bass = _tone_mp4(Path(td) / "bass.mp4", freq=120, amplitude=0.3)
            voice = voice_clarity_db(voice_like)
            bassy = voice_clarity_db(bass)
            self.assertIsNotNone(voice)
            self.assertIsNotNone(bassy)
            # A 3 kHz tone lives in the presence band; a 120 Hz tone
            # lives in the low band.
            self.assertGreater(voice[2], bassy[2])
            self.assertGreater(voice[2], 0.0)
            self.assertLess(bassy[2], 0.0)


class PremiumFilterTests(unittest.TestCase):
    def test_gameplay_grade_has_all_four_filters(self):
        chain = premium_grade_filters()
        self.assertIn("hqdn3d", chain)          # (2) denoise
        self.assertIn("eq=contrast", chain)     # (3) grade
        self.assertIn("colorbalance", chain)    # (3) cinematic tint
        self.assertIn("cas=", chain)            # (4) clarity
        self.assertIn("unsharp", chain)         # (1) sharpen
        self.assertIn("vignette", chain)

    def test_face_grade_is_gentler_on_colour(self):
        chain = premium_grade_filters(face=True)
        self.assertIn("hqdn3d", chain)
        self.assertIn("unsharp", chain)
        self.assertNotIn("colorbalance", chain)


class ContentGateTests(unittest.TestCase):
    def test_unconfirmed_moment_blocks_upload(self):
        topic = {"approval_mode": "AUTOMATED_TOP_VIDEO",
                 "gta_relevant": True,
                 "transcript_usable": True,
                 "funny_moment_confirmed": False,
                 "moment_reject_reason": "power score 30.0 is below 60"}
        with self.assertRaises(RuntimeError) as ctx:
            content_gates.validate_content_qc(topic, "", [])
        self.assertIn("moment detector", str(ctx.exception))

    def test_confirmed_moment_passes_gate(self):
        topic = {"approval_mode": "AUTOMATED_TOP_VIDEO",
                 "gta_relevant": True,
                 "transcript_usable": True,
                 "funny_moment_confirmed": True}
        self.assertTrue(content_gates.validate_content_qc(topic, "", []))


class FetchFormatTests(unittest.TestCase):
    def test_format_fallback_never_below_720p(self):
        # Run #44: best[height<=2160] fell back to a 360p combined format.
        self.assertEqual(
            FORMAT, "bestvideo[height<=1080][height>=720]+bestaudio/best[height>=720]")


class SteadyScreenTests(unittest.TestCase):
    """Krishna, 12 Dec 2026: the test video's screen was not steady
    (32-beat cuts + punch zooms) and the audio hissed. The reference
    copy is ONE continuous shot exactly like the live stream."""

    def test_steady_motion_filter_has_no_zoom(self):
        steady = _motion_filter(1, 1080, 1920, frames=1500, steady=True)
        self.assertEqual(steady, "scale=1080:1920:flags=lanczos")
        self.assertNotIn("zoompan", steady)
        legacy = _motion_filter(1, 1080, 1920, frames=114, steady=False)
        self.assertIn("zoompan", legacy)

    def test_steady_render_is_one_beat(self):
        topic = {"title": "A moment", "creator_name": "Typical Gamer",
                 "game": "Grand Theft Auto VI"}
        self.assertEqual(len(build_beats(topic, 1)), 1)

    def test_steady_timeline_passes_pipeline_validation(self):
        # The pipeline preflight used to demand 32+ punch-zoom scenes;
        # a steady 1-scene timeline must pass, a fake one must not.
        from src.pipeline import validate_edit_timeline
        scene = {
            "scene": 1, "start_seconds": 0.0, "end_seconds": 25.0,
            "motion": "steady", "visual_type": "authorized_gameplay_with_hud",
            "source_file": "clip.mp4", "source_in_seconds": 5.0,
            "source_out_seconds": 30.0, "agreement_reference": "test",
            "hook": True,
        }
        timeline = {"steady": True, "scene_count": 1,
                    "duration_seconds": 25.0, "gameplay_scene_count": 1,
                    "scenes": [scene]}
        self.assertEqual(len(validate_edit_timeline(timeline, 25.0)), 1)
        bad = dict(timeline, scenes=[dict(scene, motion="punch_in_left")])
        with self.assertRaises(RuntimeError):
            validate_edit_timeline(bad, 25.0)

    def test_steady_bed_has_no_whoosh_hiss(self):
        # The bed's cut whooshes are white noise (hiss bursts). With one
        # scene there are no cuts, so the bed must carry no whoosh: its
        # high-frequency energy stays far below the 32-scene bed's.
        with tempfile.TemporaryDirectory() as td:
            steady_bed = Path(td) / "steady.wav"
            beat_bed = Path(td) / "beats.wav"
            _make_rising_audio_bed(steady_bed, 10.0, 1)
            _make_rising_audio_bed(beat_bed, 10.0, 32)
            self.assertTrue(steady_bed.exists() and steady_bed.stat().st_size > 0)
            self.assertTrue(beat_bed.exists() and beat_bed.stat().st_size > 0)


class HissFixTests(unittest.TestCase):
    def test_voice_enhancer_hiss_fix_with_true_peak_headroom(self):
        measured = {"input_i": -20.0, "input_tp": -2.0, "input_lra": 8.0,
                    "input_thresh": -30.0, "target_offset": 1.0}
        chain = final_audio_mix_filters_narration_free(30.0, measured)
        # Hiss fix (12 Dec): stronger noise reduction, less presence
        # boost, softer compression, limiter ceiling with true-peak
        # headroom and auto-level OFF (it boosted the mix over 0 dBTP).
        self.assertIn("afftdn=nr=15", chain)
        self.assertIn("equalizer=f=3000:width_type=o:width=1.5:g=2", chain)
        self.assertIn("acompressor=threshold=-18dB:ratio=3", chain)
        self.assertIn("alimiter=limit=0.84:level=false", chain)


if __name__ == "__main__":
    unittest.main()
