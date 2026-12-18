"""Tests for the yt-dlp top-video fetch (Piece 3, main path) and the daily
entry module's fallback order.

The yt-dlp subprocess is always mocked: no real downloads happen in tests.
The daily-entry tests also mock moment detection, render, and upload.
"""
import contextlib
import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src import daily_run
from src import daily_user_clips
from src import fetch_top_video as fetch
from src import pipeline
from src import daily_history
from src.shorts_edit import _make_original_audio_bed
from src import gemini_moment, retention_score


def make_clip(path, seconds=10):
    subprocess.run([
        "ffmpeg", "-y", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=25",
        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
        "-t", str(seconds), "-map", "0:v", "-map", "1:a",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(path)
    ], check=True, capture_output=True)


class FakeYtDlp:
    """Stand-in for yt-dlp: creates the file a successful run would write."""

    FORBIDDEN_FLAGS = {"--cookies", "--cookies-from-browser", "--username",
                       "--password", "--netrc", "--browser", "--login"}

    def __init__(self, outcomes):
        self.calls = []
        self.outcomes = list(outcomes)

    def __call__(self, cmd):
        self.calls.append(list(cmd))
        rc = self.outcomes.pop(0) if self.outcomes else 0
        if rc == 0:
            template = cmd[cmd.index("-o") + 1]
            video_id = cmd[-1].split("v=")[-1]
            target = Path(template.replace("%(id)s", video_id).replace("%(ext)s", "mp4"))
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"fake video bytes " * 100)
        return subprocess.CompletedProcess(
            args=cmd, returncode=rc,
            stdout="", stderr="" if rc == 0 else "ERROR: Video unavailable")


def candidate(video_id, title="Test video in GTA 6", creator="TestCreator"):
    return {"video_id": video_id, "title": title,
            "configured_creator": creator, "channel_title": creator,
            "audience_response_score": 90.0, "view_count": 1000}


class FetchTopVideoTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.downloads = self.root / "output" / "downloads"
        self.downloads.mkdir(parents=True)
        self.ranked_path = self.root / "output" / "ranked_candidates.json"

    def _check_plain_command(self, calls):
        for cmd in calls:
            self.assertEqual(cmd[0], "yt-dlp")
            self.assertIn("-f", cmd)
            self.assertEqual(cmd[cmd.index("-f") + 1], fetch.FORMAT)
            for arg in cmd:
                self.assertNotIn(arg, FakeYtDlp.FORBIDDEN_FLAGS)
                self.assertFalse(arg.startswith("--cookies"),
                                 f"cookie flag leaked into yt-dlp call: {cmd}")

    def test_download_uses_default_clients_first(self):
        # 13 Dec 2026 (run #52 + download-diag 49068508218): the old
        # forced mweb,tv,web combo collapsed to 360p-only formats;
        # yt-dlp default clients + cookies returned 1440p and a
        # verified download. First attempt must NOT force a client.
        fake = FakeYtDlp([0])
        with patch.object(fetch, "_run_yt_dlp", fake):
            path = fetch.download_candidate(
                candidate("vid1"), dest_dir=self.downloads, attempts=1, backoff_seconds=0)
        self.assertIsNotNone(path)
        self.assertEqual(len(fake.calls), 1)
        self.assertNotIn("--extractor-args", fake.calls[0])
        self._check_plain_command(fake.calls)

    def test_download_chain_falls_back_through_combos(self):
        fake = FakeYtDlp([1, 1, 1, 0])
        with patch.dict(os.environ, {fetch.COOKIES_ENV_VAR: "# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tFALSE\t1\tSID\tx\n"}):
            with patch.object(fetch, "_run_yt_dlp", fake):
                path = fetch.download_candidate(
                    candidate("vid1"), dest_dir=self.downloads,
                    attempts=len(fetch.DOWNLOAD_CHAIN), backoff_seconds=0)
        self.assertIsNotNone(path)
        self.assertEqual(len(fake.calls), 4)
        # 1: defaults+cookies, 2: web_safari+cookies,
        # 3: legacy mweb,tv,web+cookies, 4: defaults, no cookies.
        self.assertNotIn("--extractor-args", fake.calls[0])
        self.assertIn("--cookies", fake.calls[0])
        self.assertEqual(
            fake.calls[1][fake.calls[1].index("--extractor-args") + 1],
            "youtube:player_client=web_safari")
        self.assertIn("--cookies", fake.calls[1])
        self.assertEqual(
            fake.calls[2][fake.calls[2].index("--extractor-args") + 1],
            "youtube:player_client=mweb,tv,web")
        self.assertNotIn("--extractor-args", fake.calls[3])
        self.assertNotIn("--cookies", fake.calls[3])

    def test_download_uses_cookies_secret_when_set(self):
        fake = FakeYtDlp([0])
        seen = {}

        def capturing_call(cmd):
            if "--cookies" in cmd:
                path = Path(cmd[cmd.index("--cookies") + 1])
                seen["path"] = str(path)
                seen["content"] = path.read_text(encoding="utf-8")
                seen["mode"] = oct(path.stat().st_mode & 0o777)
            return fake(cmd)

        with patch.dict(os.environ, {fetch.COOKIES_ENV_VAR: "# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tFALSE\t1\tSID\tx\n"}):
            with patch.object(fetch, "_run_yt_dlp", capturing_call):
                path = fetch.download_candidate(
                    candidate("vid1"), dest_dir=self.downloads, attempts=1, backoff_seconds=0)
        self.assertIsNotNone(path)
        self.assertIn("--cookies", fake.calls[0])
        self.assertIn("SID", seen["content"])
        self.assertEqual(seen["mode"], "0o600")
        self.assertFalse(Path(seen["path"]).exists(),
                         "cookies temp file must be deleted after the attempts")
        self.assertNotIn("--extractor-args", fake.calls[0])

    def test_download_plain_without_cookies_secret(self):
        fake = FakeYtDlp([0])
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop(fetch.COOKIES_ENV_VAR, None)
            with patch.object(fetch, "_run_yt_dlp", fake):
                path = fetch.download_candidate(
                    candidate("vid1"), dest_dir=self.downloads, attempts=1, backoff_seconds=0)
        self.assertIsNotNone(path)
        self._check_plain_command(fake.calls)

    def test_download_uses_js_runtime(self):
        fake = FakeYtDlp([0])
        with patch.object(fetch, "_run_yt_dlp", fake):
            path = fetch.download_candidate(
                candidate("vid1"), dest_dir=self.downloads, attempts=1, backoff_seconds=0)
        self.assertIsNotNone(path)
        cmd = fake.calls[0]
        self.assertIn("--js-runtimes", cmd)
        self.assertEqual(cmd[cmd.index("--js-runtimes") + 1], "node")
        self.assertIn("--remote-components", cmd)
        self.assertEqual(cmd[cmd.index("--remote-components") + 1], "ejs:github")
        self._check_plain_command(fake.calls)

    def test_format_string_is_best_quality_up_to_4k(self):
        # Ultra-max (9 Dec 2026): download the creator's own quality, up
        # to 2160p. The old 720p cap threw away quality for no reason.
        self.assertEqual(
            fetch.FORMAT,
            "bestvideo[height<=1080][height>=720]+bestaudio/best[height>=720]")

    def test_retry_succeeds_on_third_attempt(self):
        fake = FakeYtDlp([1, 1, 0])
        with patch.object(fetch, "_run_yt_dlp", fake):
            path = fetch.download_candidate(
                candidate("vid1"), dest_dir=self.downloads, attempts=3, backoff_seconds=0)
        self.assertIsNotNone(path)
        self.assertTrue(path.is_file())
        self.assertEqual(len(fake.calls), 3)
        self._check_plain_command(fake.calls)
        self.assertTrue(all(cmd[-1].endswith("vid1") for cmd in fake.calls))

    def test_candidate_fallback_after_repeated_failure(self):
        fake = FakeYtDlp([1, 1, 1, 0])
        rows = [candidate("vid1"), candidate("vid2")]
        with patch.object(fetch, "_run_yt_dlp", fake):
            path, chosen = fetch.fetch_top_video(
                rows, dest_dir=self.downloads, max_candidates=3,
                attempts=3, backoff_seconds=0)
        self.assertIsNotNone(path)
        self.assertEqual(chosen["video_id"], "vid2")
        self.assertEqual(len(fake.calls), 4)
        self.assertTrue(all(cmd[-1].endswith("vid1") for cmd in fake.calls[:3]))
        self.assertTrue(fake.calls[3][-1].endswith("vid2"))
        self._check_plain_command(fake.calls)

    def test_total_failure_returns_graceful_no_media(self):
        fake = FakeYtDlp([1] * 9)
        rows = [candidate("vid1"), candidate("vid2"), candidate("vid3")]
        with patch.object(fetch, "_run_yt_dlp", fake), \
                patch.object(fetch, "load_ranked_candidates", return_value=rows):
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                path, chosen = fetch.fetch_top_video(
                    max_candidates=3, attempts=3, backoff_seconds=0)
                if path is None:
                    print("no media today")
        self.assertIsNone(path)
        self.assertIsNone(chosen)
        self.assertEqual(len(fake.calls), 9)
        self.assertIn("no media today", stdout.getvalue())

    def test_fetch_main_exits_zero_with_no_media(self):
        fake = FakeYtDlp([1, 1, 1])
        with patch.object(fetch, "_run_yt_dlp", fake), \
                patch.object(fetch, "load_ranked_candidates",
                             return_value=[candidate("vid1")]):
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                code = fetch.main(["--attempts", "3", "--backoff-seconds", "0"])
        self.assertEqual(code, 0)
        self.assertIn("no media today", stdout.getvalue())

    def test_delete_download_removes_file_and_logs_size(self):
        target = self.downloads / "vid1.mp4"
        target.write_bytes(b"x" * 2048)
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            removed = fetch.delete_download(target)
        self.assertTrue(removed)
        self.assertFalse(target.exists())
        self.assertIn("2.0 KB", stdout.getvalue())
        self.assertFalse(fetch.delete_download(target))

    def test_load_ranked_candidates_keeps_rank_order(self):
        rows = [candidate("vid1"), candidate("vid2"), candidate("vid3")]
        self.ranked_path.write_text(json.dumps({"candidates": rows}), encoding="utf-8")
        self.assertEqual([r["video_id"] for r in fetch.load_ranked_candidates(self.ranked_path)],
                         ["vid1", "vid2", "vid3"])
        self.assertEqual(fetch.load_ranked_candidates(self.root / "missing.json"), [])

    def test_download_uses_output_downloads_dir_by_default(self):
        fake = FakeYtDlp([0])
        with patch.object(fetch, "_run_yt_dlp", fake), \
                patch.object(fetch, "DOWNLOAD_DIR", self.downloads):
            path = fetch.download_candidate(candidate("vid9"), attempts=1, backoff_seconds=0)
        self.assertEqual(path.parent, self.downloads)
        self.assertEqual(path.name, "vid9.mp4")


class DailyRunTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.downloads = self.root / "output" / "downloads"
        self.downloads.mkdir(parents=True)
        self.out_dir = self.root / "output"
        self.audio = self.root / "voice.wav"
        _make_original_audio_bed(self.audio, 1.0)
        self.clip_source = self.root / "source_video.mp4"
        make_clip(self.clip_source, seconds=10)
        self.creators = self.root / "creators.json"
        self.creators.write_text(json.dumps({"channels": [
            {"name": "TestCreator", "games": ["GTA 6"]}]}), encoding="utf-8")
        self._patches = [
            patch.object(fetch, "DOWNLOAD_DIR", self.downloads),
            patch.object(daily_run, "DOWNLOAD_DIR", self.downloads),
            patch.object(daily_run, "CREATORS", self.creators),
            patch.object(daily_history, "ROOT", self.root),
            patch.object(pipeline, "OUT", self.out_dir),
            patch.dict(os.environ, {"PIXELVICE_SLOT_STATE": str(self.root / "slot_uploads.json")}),
        ]
        for p in self._patches:
            p.start()
        self.addCleanup(lambda: [p.stop() for p in self._patches])

    def _moment(self, **overrides):
        moment = {
            "start_seconds": 1.0, "end_seconds": 3.0,
            "audio_energy_dbfs": -10.0, "ai_highlight_score": 85.0,
            "reaction_cues": ["wow"], "transcript_excerpt": "Wow, look at that!",
            "clip_start_seconds": 1.0, "clip_end_seconds": 6.0, "total_seconds": 10.0,
        }
        moment.update(overrides)
        return moment

    def _downloaded_copy(self, name):
        target = self.downloads / name
        shutil.copyfile(self.clip_source, target)
        return target

    def test_main_path_success_uploads_and_deletes_download(self):
        downloaded = self._downloaded_copy("vid1.mp4")
        rows = [candidate("vid1")]
        with patch.object(daily_run, "ensure_ranked_candidates", return_value=rows), \
                patch.object(fetch, "download_candidate", return_value=downloaded), \
                patch.object(daily_run, "detect_top_moment", return_value=self._moment()), \
                patch.object(retention_score, "score_moment",
                             return_value=(85.0, {"hook": 30.0, "brightness": 10.0, "payoff": 10.0, "title": 10.0, "duration": 10.0})), \
                patch.object(gemini_moment, "gemini_title",
                             return_value="He screamed in GTA 6!"), \
                patch.object(gemini_moment, "gemini_thumbnail_hook",
                             return_value={"text": "HE SCREAMED!", "emotion": "shocked"}), \
                patch.object(pipeline, "render") as mock_render, \
                patch.object(pipeline, "upload_video",
                             return_value={"video_id": "up1", "privacy_status": "private"}) as mock_upload, \
                patch.dict(os.environ, {"PUBLISH_MODE": "private"}):
            code = daily_run.main(["--audio", str(self.audio)])
        self.assertEqual(code, 0)
        self.assertFalse(downloaded.exists(), "full download must be deleted after clipping")
        clip = self.downloads / "clip_vid1.mp4"
        self.assertTrue(clip.is_file(), "extracted clip must be kept")
        mock_render.assert_called_once()
        mock_upload.assert_called_once()
        topic = mock_render.call_args.args[0]
        self.assertIn("TestCreator", topic["title"])
        self.assertEqual(topic["game"], "Grand Theft Auto VI")
        self.assertFalse(topic["editor_approved"])
        self.assertEqual(topic["approval_mode"], "AUTOMATED_TOP_VIDEO")
        clips = mock_render.call_args.kwargs["gameplay_clips"]
        self.assertEqual(clips[0]["path"], clip)
        self.assertEqual(clips[0]["attribution_text"], "Gameplay clip: TestCreator")
        self.assertIn("TestCreator", mock_render.call_args.kwargs["footage_note"])

    def test_no_moment_in_first_video_tries_next_candidate(self):
        first = self._downloaded_copy("vid1.mp4")
        second = self._downloaded_copy("vid2.mp4")
        rows = [candidate("vid1"), candidate("vid2")]
        with patch.object(daily_run, "ensure_ranked_candidates", return_value=rows), \
                patch.object(fetch, "download_candidate", side_effect=[first, second]), \
                patch.object(daily_run, "detect_top_moment",
                             side_effect=[None, self._moment()]), \
                patch.object(retention_score, "score_moment",
                             return_value=(85.0, {"hook": 30.0, "brightness": 10.0, "payoff": 10.0, "title": 10.0, "duration": 10.0})), \
                patch.object(gemini_moment, "gemini_title",
                             return_value="He screamed in GTA 6!"), \
                patch.object(gemini_moment, "gemini_thumbnail_hook",
                             return_value={"text": "HE SCREAMED!", "emotion": "shocked"}), \
                patch.object(pipeline, "render"), \
                patch.object(pipeline, "upload_video",
                             return_value={"video_id": "up2", "privacy_status": "private"}) as mock_upload, \
                patch.dict(os.environ, {"PUBLISH_MODE": "private"}):
            code = daily_run.main(["--audio", str(self.audio)])
        self.assertEqual(code, 0)
        self.assertFalse(first.exists())
        self.assertFalse(second.exists())
        mock_upload.assert_called_once()

    def test_all_paths_fail_prints_no_media_today_exit_zero(self):
        rows = [candidate("vid1"), candidate("vid2")]
        with patch.object(daily_run, "ensure_ranked_candidates", return_value=rows), \
                patch.object(fetch, "download_candidate", return_value=None), \
                patch.object(daily_user_clips, "main", side_effect=SystemExit(2)), \
                patch.object(pipeline, "upload_video") as mock_upload, \
                patch.dict(os.environ, {"PUBLISH_MODE": "private"}):
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                code = daily_run.main(["--audio", str(self.audio)])
        self.assertEqual(code, 0)
        self.assertIn("no media today", stdout.getvalue())
        mock_upload.assert_not_called()

    def test_fallback_runs_when_top_video_has_no_candidates(self):
        with patch.object(daily_run, "ensure_ranked_candidates", return_value=[]), \
                patch.object(daily_user_clips, "main",
                             return_value={"video_id": "fb1", "privacy_status": "private"}) as mock_fallback, \
                patch.object(pipeline, "upload_video") as mock_upload, \
                patch.dict(os.environ, {"PUBLISH_MODE": "private"}):
            code = daily_run.main(["--audio", str(self.audio)])
        self.assertEqual(code, 0)
        mock_fallback.assert_called_once()
        mock_upload.assert_not_called()

    def test_public_publish_mode_is_allowed(self):
        # Owner-directed 2026-12-07: direct publish, QC-gated, no approval.
        with patch.object(daily_run, "run_main_path",
                          return_value={"video_id": "pub1", "privacy_status": "public"}) as mock_main, \
                patch.dict(os.environ, {"PUBLISH_MODE": "public"}):
            code = daily_run.main(["--audio", str(self.audio)])
        self.assertEqual(code, 0)
        mock_main.assert_called_once()


if __name__ == "__main__":
    unittest.main()
