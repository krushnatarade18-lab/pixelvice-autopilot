"""Tests for the daily user-supplied short-clips orchestrator (Piece 3).

Analysis is stubbed (it would otherwise run Whisper); TTS is skipped via
--audio; the YouTube upload is mocked. One test renders for real through
pipeline.render with ffmpeg-generated synthetic media.
"""
import contextlib
import io
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src import daily_user_clips as daily
from src import pipeline
from src import prepare_auto_moment as prep
from src.shorts_edit import _make_original_audio_bed


def make_clip(path, seconds=10):
    subprocess.run([
        # 720p fixture: Layout B zooms gameplay to ~50.6% of frame
        # height; a 360p testsrc2 stretches into flat colour bands
        # that break the contiguous sharp-band framing measurement.
        "ffmpeg", "-y", "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=25",
        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
        "-t", str(seconds), "-map", "0:v", "-map", "1:a",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(path)
    ], check=True, capture_output=True)


class DailyUserClipsTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.clips_dir = self.root / "assets" / "user_clips"
        self.clips_dir.mkdir(parents=True)
        self.out_dir = self.root / "output"
        self.out_dir.mkdir(parents=True)
        self.clip = self.clips_dir / "clip.mp4"
        make_clip(self.clip, seconds=10)
        self.audio = self.root / "voice.wav"
        _make_original_audio_bed(self.audio, 1.0)
        self.approvals = self.root / "editor_approvals.json"
        self.approvals.write_text(json.dumps({"approvals": []}), encoding="utf-8")
        self.manifest_path = self.clips_dir / "manifest.json"
        self._write_manifest()
        self.candidates_path = self.out_dir / "audio_moment_candidates.json"

        self._patches = [
            patch.object(daily, "ROOT", self.root),
            patch.object(daily, "USER_CLIPS_DIR", self.clips_dir),
            patch.object(daily, "MANIFEST", self.manifest_path),
            patch.object(daily, "CANDIDATES", self.candidates_path),
            patch.object(prep, "APPROVALS", self.approvals),
            patch.object(pipeline, "OUT", self.out_dir),
        ]
        for p in self._patches:
            p.start()
        self.addCleanup(lambda: [p.stop() for p in self._patches])

    def _write_manifest(self, entries=None):
        if entries is None:
            entries = [{"file": "assets/user_clips/clip.mp4", "creator_name": "TestCreator",
                        "source_url": "", "transformative_use": True}]
        self.manifest_path.write_text(json.dumps({"clips": entries}), encoding="utf-8")

    def _write_candidates(self, rows):
        self.candidates_path.write_text(json.dumps(
            {"candidate_count": len(rows), "candidates": rows}), encoding="utf-8")

    def _candidate(self, **overrides):
        row = {
            "source_file": "assets/user_clips/clip.mp4",
            "source": "",
            "creator_name": "TestCreator",
            "transformative_use": True,
            "start_seconds": 1.0,
            "end_seconds": 6.0,
            "ai_highlight_score": 80.0,
            "audio_energy_dbfs": -12.0,
            "reaction_cues": ["wow"],
            "transcript_excerpt": "Wow, look at that!",
        }
        row.update(overrides)
        return row

    def _fingerprint(self, row=None):
        row = row or self._candidate()
        return daily.user_clip_fingerprint(
            self.clip, row["source_file"], float(row["start_seconds"]),
            float(row["end_seconds"]), row["creator_name"])

    def _approve(self, fingerprint, human=True):
        record = {"candidate_id": fingerprint, "editor_approved": True,
                  "approved_by": "reviewer", "approved_at": "2026-12-07T12:00:00Z"}
        if human:
            record.update({"reviewed_gameplay_context": True,
                           "reviewed_permission_scope": True})
        else:
            record.update({"automated_policy_approval": True})
        self.approvals.write_text(json.dumps({"approvals": [record]}), encoding="utf-8")

    def _run(self, rows, publish_mode="private", auto_approve_env=None,
             mock_render=True, analysis_side_effect=None):
        """Run daily.main with stubbed analysis; returns (mocks, stdout)."""
        if analysis_side_effect is None:
            analysis_side_effect = lambda: self._write_candidates(rows)
        env = {"PUBLISH_MODE": publish_mode}
        if auto_approve_env is not None:
            env["AUTO_APPROVE_AUTHORIZED_MOMENTS"] = auto_approve_env
        patches = [
            patch.object(daily.analyze_user_short_clips, "main",
                         side_effect=analysis_side_effect),
            patch.dict(os.environ, env),
        ]
        if mock_render:
            patches.append(patch.object(pipeline, "render"))
        patches.append(patch.object(
            pipeline, "upload_video",
            return_value={"video_id": "vid123", "privacy_status": "private"}))
        for p in patches:
            p.start()
        self.addCleanup(lambda: [p.stop() for p in patches])
        stdout = io.StringIO()
        try:
            with contextlib.redirect_stdout(stdout):
                result = daily.main(["--audio", str(self.audio)])
        except SystemExit as exc:
            return (None, exc, stdout.getvalue())
        return (result, None, stdout.getvalue())

    # -- step 1: analysis / no candidates ---------------------------------

    def test_no_candidates_exits_nonzero(self):
        _, exc, output = self._run(
            [], analysis_side_effect=SystemExit("No candidates found."))
        self.assertIsNotNone(exc)
        self.assertNotEqual(exc.code, 0)
        self.assertIn("No candidates", output)

    def test_missing_manifest_exits_nonzero(self):
        _, exc, output = self._run(
            [], analysis_side_effect=SystemExit(
                "Add assets/user_clips/manifest.json and short clip files first."))
        self.assertIsNotNone(exc)
        self.assertNotEqual(exc.code, 0)
        self.assertIn("manifest.json", output)

    # -- step 2: hard-rule re-checks ---------------------------------------

    def test_clip_longer_than_sixty_seconds_rejected(self):
        with patch.object(daily, "duration", return_value=61.0):
            result, exc, _ = self._run([self._candidate()])
        self.assertIsNotNone(exc)
        self.assertEqual(exc.code, 2)
        self.assertIsNone(result)
        self.assertFalse(pipeline.render.called)
        self.assertFalse(pipeline.upload_video.called)

    def test_missing_creator_name_rejected(self):
        result, exc, _ = self._run([self._candidate(creator_name="")])
        self.assertIsNotNone(exc)
        self.assertEqual(exc.code, 2)
        self.assertFalse(pipeline.render.called)
        self.assertFalse(pipeline.upload_video.called)

    def test_transformative_use_false_rejected(self):
        result, exc, _ = self._run([self._candidate(transformative_use=False)])
        self.assertIsNotNone(exc)
        self.assertEqual(exc.code, 2)
        self.assertFalse(pipeline.render.called)
        self.assertFalse(pipeline.upload_video.called)

    def test_top_candidate_selected_by_score_then_energy(self):
        low = self._candidate(ai_highlight_score=50.0, audio_energy_dbfs=-5.0)
        tied_high = self._candidate(ai_highlight_score=80.0, audio_energy_dbfs=-20.0)
        tied_loud = self._candidate(ai_highlight_score=80.0, audio_energy_dbfs=-8.0)
        self.assertEqual(daily.select_top_candidate([low, tied_high, tied_loud]), tied_loud)
        self.assertEqual(daily.select_top_candidate([low, tied_high]), tied_high)

    # -- step 3: approval gate ----------------------------------------------

    def test_unapproved_candidate_stops_before_render_or_upload(self):
        fingerprint = self._fingerprint()
        result, exc, output = self._run([self._candidate()])
        self.assertIsNotNone(exc)
        self.assertEqual(exc.code, 2)
        self.assertFalse(pipeline.render.called)
        self.assertFalse(pipeline.upload_video.called)
        self.assertIn(fingerprint, output)
        self.assertIn("editor_approvals.json", output)

    def test_automated_policy_approval_does_not_pass_the_gate(self):
        # Even with AUTO_APPROVE_AUTHORIZED_MOMENTS=true, a policy-only
        # approval must not unlock this path; a human record is required.
        self._approve(self._fingerprint(), human=False)
        result, exc, _ = self._run([self._candidate()], auto_approve_env="true")
        self.assertIsNotNone(exc)
        self.assertEqual(exc.code, 2)
        self.assertFalse(pipeline.render.called)
        self.assertFalse(pipeline.upload_video.called)

    def test_fingerprint_is_stable_and_sensitive_to_window(self):
        first = self._fingerprint()
        again = self._fingerprint()
        moved = daily.user_clip_fingerprint(self.clip, "assets/user_clips/clip.mp4", 2.0, 6.0, "TestCreator")
        self.assertEqual(first, again)
        self.assertNotEqual(first, moved)

    # -- steps 4-6: approved happy path --------------------------------------

    def test_approved_candidate_renders_and_calls_upload(self):
        self._approve(self._fingerprint())
        result, exc, _ = self._run([self._candidate()])
        self.assertIsNone(exc)
        self.assertEqual(result["video_id"], "vid123")
        pipeline.render.assert_called_once()
        pipeline.upload_video.assert_called_once()
        _args, kwargs = pipeline.render.call_args
        topic = pipeline.render.call_args.args[0]
        self.assertIn("TestCreator", topic["title"])
        self.assertEqual(topic["moment_type"], "AI_CANDIDATE_REQUIRES_CONTEXT_REVIEW")
        self.assertEqual(topic["game"], "Gaming")
        self.assertTrue(topic["editor_approved"])
        clips = kwargs["gameplay_clips"]
        self.assertEqual(len(clips), 1)
        self.assertEqual(clips[0]["path"], self.clip)
        self.assertEqual((clips[0]["start_seconds"], clips[0]["end_seconds"]), (1.0, 6.0))
        self.assertEqual(clips[0]["creator_name"], "TestCreator")
        self.assertEqual(clips[0]["agreement_reference"], "USER_SUPPLIED_SHORT_EXCERPT")
        self.assertEqual(clips[0]["attribution_text"], "Gameplay clip: TestCreator")
        self.assertIn("TestCreator", kwargs["footage_note"])
        self.assertIn("User-supplied short gameplay excerpt", kwargs["footage_note"])

    def test_gta_game_is_used_only_when_manifest_says_gta(self):
        self.assertEqual(daily.game_for_manifest_entry({"game": "GTA VI"}), "Grand Theft Auto VI")
        self.assertEqual(daily.game_for_manifest_entry({"game": "Grand Theft Auto VI"}), "Grand Theft Auto VI")
        self.assertEqual(daily.game_for_manifest_entry({"game": "Minecraft"}), "Gaming")
        self.assertEqual(daily.game_for_manifest_entry({}), "Gaming")

    # -- step 6: publish-mode guard -------------------------------------------

    def test_public_publish_mode_refuses_to_run(self):
        analysis = patch.object(daily.analyze_user_short_clips, "main")
        with analysis as mock_analysis, patch.dict(os.environ, {"PUBLISH_MODE": "public"}):
            with self.assertRaises(SystemExit) as caught:
                daily.main(["--audio", str(self.audio)])
        self.assertNotEqual(caught.exception.code, 0)
        mock_analysis.assert_not_called()

    # -- step 7: media input rules ---------------------------------------------

    def test_youtube_watch_url_rejected_as_media_source(self):
        self.assertTrue(daily.is_watch_page_url("https://www.youtube.com/watch?v=abc123"))
        self.assertTrue(daily.is_watch_page_url("https://youtu.be/abc123"))
        self.assertTrue(daily.is_watch_page_url("https://www.twitch.tv/someone"))
        self.assertFalse(daily.is_watch_page_url("https://media.example.net/clip.mp4"))
        self._write_manifest([{
            "file": "assets/user_clips/missing.mp4", "creator_name": "TestCreator",
            "source_url": "https://www.youtube.com/watch?v=abc123",
            "transformative_use": True}])
        with self.assertRaises(ValueError):
            daily.fetch_direct_media({
                "file": "assets/user_clips/missing.mp4",
                "source_url": "https://www.youtube.com/watch?v=abc123"})
        analysis = patch.object(daily.analyze_user_short_clips, "main")
        with analysis as mock_analysis, patch.dict(os.environ, {"PUBLISH_MODE": "private"}):
            with self.assertRaises(SystemExit) as caught:
                daily.main(["--audio", str(self.audio)])
        self.assertEqual(caught.exception.code, 2)
        mock_analysis.assert_not_called()

    def test_direct_https_media_url_downloaded_into_user_clips(self):
        remote = self.clips_dir / "remote_source.mp4"
        make_clip(remote, seconds=20)
        data = remote.read_bytes()
        self.assertGreater(len(data), 100_000)
        remote.unlink()

        class FakeHeaders:
            def __init__(self, length):
                self._length = length
            def get_content_type(self):
                return "video/mp4"
            def get(self, name, default=None):
                return str(self._length) if name == "Content-Length" else default

        class FakeResponse:
            def __init__(self, payload):
                self._payload = payload
                self._pos = 0
                self.headers = FakeHeaders(len(payload))
            def read(self, size=-1):
                if self._pos >= len(self._payload):
                    return b""
                chunk = self._payload[self._pos:self._pos + size]
                self._pos += len(chunk)
                return chunk
            def __enter__(self):
                return self
            def __exit__(self, *exc):
                return False

        class FakeOpener:
            def open(self, request, timeout=None):
                return FakeResponse(data)

        entry = {"file": "assets/user_clips/remote.mp4", "creator_name": "TestCreator",
                 "source_url": "https://media.example.net/remote.mp4",
                 "transformative_use": True}
        with patch.object(daily, "public_https_url", return_value=True), \
                patch("urllib.request.build_opener", return_value=FakeOpener()):
            target = daily.fetch_direct_media(entry)
        self.assertEqual(target, (self.clips_dir / "remote.mp4").resolve())
        self.assertTrue(target.is_file())
        self.assertLessEqual(daily.duration(target), 60.0)

    # -- real render through pipeline.render ------------------------------------

    def test_real_render_through_pipeline_render(self):
        # Ultra-max: the render never loops footage to fill time, so the
        # fixture needs a real 40s distinct window for a 45s render
        # (28 footage beats x 1.4s each). A 5s window in a 45s video was
        # exactly the 9 Dec 2026 bug.
        make_clip(self.clip, seconds=45)
        row = self._candidate(end_seconds=41.0)
        self._approve(self._fingerprint(row))
        _make_original_audio_bed(self.audio, 45.0)
        analysis = patch.object(daily.analyze_user_short_clips, "main",
                                side_effect=lambda: self._write_candidates([row]))
        upload = patch.object(pipeline, "upload_video",
                              return_value={"video_id": "vid123", "privacy_status": "private"})
        with analysis, upload, patch.dict(os.environ, {"PUBLISH_MODE": "private"}):
            receipt = daily.main(["--audio", str(self.audio)])
        self.assertEqual(receipt["video_id"], "vid123")
        rendered = self.out_dir / "pixelvice_short.mp4"
        self.assertTrue(rendered.is_file())
        self.assertGreater(rendered.stat().st_size, 0)
        metadata = json.loads((self.out_dir / "metadata.json").read_text(encoding="utf-8"))
        # Reference copy (11 Dec 2026, item 9): the description is ONE
        # short line + hashtags — the old long footage sentence is gone.
        # Creator attribution still rides along in the description.
        self.assertIn("funniest Gaming moment with TestCreator", metadata["description"])
        self.assertIn("Gameplay clip: TestCreator", metadata["description"])
        self.assertNotIn("permission-checked media manifest", metadata["description"])
        preflight = json.loads((self.out_dir / "preflight.json").read_text(encoding="utf-8"))
        self.assertEqual(preflight["status"], "PASS")
        self.assertEqual(preflight["footage_status"], "AUTHORIZED_CLIPS_READY")


if __name__ == "__main__":
    unittest.main()
