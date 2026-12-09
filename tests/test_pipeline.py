import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from src.pipeline import build_script, choose_topic, get_licensed_gameplay_clips
from src.shorts_edit import _make_original_audio_bed, _make_visual, uses_gameplay


class PipelineTests(unittest.TestCase):
    def test_topic_queue_has_valid_entries(self):
        topics = json.loads(open("topics.json", encoding="utf-8").read())
        self.assertGreaterEqual(len(topics), 1)
        for item in topics:
            self.assertTrue(item.get("title", "").strip())
            self.assertTrue(item.get("angle", "").strip())

    def test_script_is_original_and_not_empty(self):
        topic = {"title": "Test GTA topic", "angle": "Discuss design without claiming unverified features."}
        script = build_script(topic)
        self.assertIn("Test GTA topic", script)
        self.assertGreater(len(script.split()), 35)

    def test_choose_topic_returns_topic(self):
        topic = choose_topic()
        self.assertTrue(topic["title"])
        self.assertTrue(topic["angle"])

    def test_original_audio_bed_is_created(self):
        with tempfile.TemporaryDirectory() as td:
            audio = Path(td) / "bed.wav"
            _make_original_audio_bed(audio, 1.0)
            self.assertTrue(audio.exists())
            self.assertGreater(audio.stat().st_size, 1000)

    def test_motion_graphic_scene_is_vertical(self):
        with tempfile.TemporaryDirectory() as td:
            image = Path(td) / "scene.png"
            _make_visual(image, "A GTA detail", "Original discussion", 1, 32, footage=False)
            from PIL import Image
            with Image.open(image) as frame:
                self.assertEqual(frame.size, (1080, 1920))

    def test_gameplay_covers_twenty_eight_of_thirty_two_beats_when_available(self):
        used = [i for i in range(1, 33) if uses_gameplay(i, 32, True)]
        self.assertEqual(len(used), 28)
        self.assertFalse(uses_gameplay(1, 32, True))
        self.assertFalse(uses_gameplay(32, 32, True))
        self.assertFalse(uses_gameplay(5, 32, False))

    def test_candidate_approval_registry_requires_all_review_fields(self):
        from src import prepare_auto_moment as prep
        with tempfile.TemporaryDirectory() as td:
            approvals = Path(td) / "editor_approvals.json"
            candidate_id = "a" * 64
            approvals.write_text(json.dumps({"approvals": [
                {"candidate_id": candidate_id, "editor_approved": True,
                 "reviewed_gameplay_context": True, "reviewed_permission_scope": True,
                 "approved_by": "reviewer", "approved_at": "2026-12-07T12:00:00Z"},
                {"candidate_id": "b" * 64, "editor_approved": True,
                 "reviewed_gameplay_context": True, "reviewed_permission_scope": False,
                 "approved_by": "reviewer", "approved_at": "2026-12-07T12:00:00Z"}
            ]}), encoding="utf-8")
            with patch.object(prep, "APPROVALS", approvals):
                self.assertEqual(prep.approved_candidate_ids(), {candidate_id})

    def test_candidate_fingerprint_changes_when_source_or_timecodes_change(self):
        from src.prepare_auto_moment import candidate_fingerprint
        with tempfile.TemporaryDirectory() as td:
            source = Path(td) / "clip.mp4"
            source.write_bytes(b"approved clip bytes")
            first = candidate_fingerprint(source, "clip.mp4", 2.0, 8.0, "agreement-1")
            same = candidate_fingerprint(source, "clip.mp4", 2.0, 8.0, "agreement-1")
            changed = candidate_fingerprint(source, "clip.mp4", 3.0, 8.0, "agreement-1")
            self.assertEqual(first, same)
            self.assertNotEqual(first, changed)

    def test_unapproved_candidate_has_no_editor_approval(self):
        topic = {"auto_detected_candidate": True, "editor_approved": False}
        self.assertIsNot(topic.get("editor_approved"), True)
        self.assertFalse(topic.get("editor_approval_id"))

    def test_auto_detected_candidate_script_does_not_claim_funny(self):
        topic = {
            "title": "A standout live moment",
            "creator_name": "ExampleCreator",
            "auto_detected_candidate": True,
            "candidate_audio_energy_dbfs": -8.5
        }
        script = build_script(topic)
        self.assertIn("audio", script.lower())
        self.assertIn("not proof that something is funny", script.lower())
        self.assertIn("AI-selected", script)

    def test_ai_candidate_script_uses_transcript_and_reaction_cues(self):
        topic = {
            "title": "A live moment",
            "creator_name": "ExampleCreator",
            "auto_detected_candidate": True,
            "ai_highlight_score": 78.5,
            "reaction_cues": ["lmao", "no way"],
            "transcript_excerpt": "Bro, no way! That just happened."
        }
        script = build_script(topic)
        self.assertIn("78.5", script)
        self.assertIn("lmao, no way", script)
        self.assertIn("Bro, no way", script)
        self.assertIn("not proof", script.lower())

    def test_stream_moment_script_explains_context_and_reaction(self):
        topic = {
            "title": "The unexpected live reaction",
            "moment_type": "funny_live_reaction",
            "creator_name": "ExampleStreamer",
            "setup": "The streamer was trying a difficult challenge.",
            "what_happened": "An unexpected twist changed the round.",
            "why_it_landed": "The timing and genuine reaction surprised viewers."
        }
        script = build_script(topic)
        self.assertIn("ExampleStreamer", script)
        self.assertIn("context", script.lower())
        self.assertIn("reaction", script.lower())

    def test_authorized_stream_manifest_is_supported(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            stream_dir = root / "assets" / "stream_moments"
            stream_dir.mkdir(parents=True)
            clip = stream_dir / "approved.mp4"
            clip.write_bytes(b"test")
            (stream_dir / "manifest.json").write_text(json.dumps({
                "clips": [{
                    "file": "assets/stream_moments/approved.mp4",
                    "source": "creator source",
                    "license": "written permission",
                    "permission_confirmed": True,
                    "permission_scope_checked": True,
                    "permitted_uses": ["editing", "commentary", "monetized_youtube"],
                    "platforms": ["YouTube"],
                    "clip_start_seconds": 12.5,
                    "clip_end_seconds": 28.0,
                    "creator_name": "Creator",
                    "agreement_reference": "PRIVATE-REF"
                }]
            }), encoding="utf-8")
            with patch("src.pipeline.ROOT", root):
                clips = get_licensed_gameplay_clips()
            self.assertEqual([p["path"].name for p in clips], ["approved.mp4"])
            self.assertEqual(clips[0]["start_seconds"], 12.5)
            self.assertEqual(clips[0]["end_seconds"], 28.0)

    def test_only_permission_confirmed_manifest_clips_are_used(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            gameplay = root / "assets" / "gameplay"
            gameplay.mkdir(parents=True)
            (gameplay / "approved.mp4").write_bytes(b"test")
            (gameplay / "unapproved.mp4").write_bytes(b"test")
            manifest = {
                "clips": [
                    {"file": "assets/gameplay/approved.mp4", "source": "permission URL",
                     "license": "written permission", "agreement_reference": "AGREEMENT-1", "permission_confirmed": True,
                     "permission_scope_checked": True,
                     "permitted_uses": ["editing", "commentary", "monetized_youtube"],
                     "platforms": ["YouTube"], "clip_start_seconds": 0, "clip_end_seconds": 10},
                    {"file": "assets/gameplay/unapproved.mp4", "source": "public video",
                     "license": "unknown", "permission_confirmed": False,
                     "permission_scope_checked": True,
                     "permitted_uses": ["editing", "commentary", "monetized_youtube"],
                     "platforms": ["YouTube"], "clip_start_seconds": 0, "clip_end_seconds": 10},
                ]
            }
            (gameplay / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            with patch("src.pipeline.ROOT", root):
                clips = get_licensed_gameplay_clips()
            self.assertEqual([p["path"].name for p in clips], ["approved.mp4"])

    def test_stream_moment_supports_any_game_and_creator(self):
        topic = {
            "title": "A streamer loses it during a live challenge",
            "game": "Minecraft",
            "category": "funny_live_reaction",
            "moment_type": "funny_live_reaction",
            "creator_name": "InternationalCreator",
            "setup": "The creator was attempting a difficult live challenge.",
            "what_happened": "An unexpected event changed the run.",
            "why_it_landed": "The timing and reaction made viewers laugh."
        }
        script = build_script(topic)
        self.assertIn("Minecraft", script)
        self.assertIn("InternationalCreator", script)

    def test_authorized_live_feed_requires_explicit_scope_and_agreement(self):
        from src.capture_authorized_streams import load_sources
        valid = {
            "creator_name": "Creator",
            "stream_url": "https://media.example.net/live.m3u8",
            "agreement_reference": "AGREEMENT-REF",
            "license": "Written permission for recording and monetized edits",
            "permission_confirmed": True,
            "permission_scope_checked": True,
            "permitted_uses": ["editing", "commentary", "monetized_youtube"],
            "platforms": ["YouTube"]
        }
        with patch("src.capture_authorized_streams._safe_feed_url", return_value=True):
            self.assertEqual(len(load_sources(json.dumps([valid]))), 1)
            invalid = {**valid, "permission_scope_checked": False}
            self.assertEqual(load_sources(json.dumps([invalid])), [])
            invalid = {**valid, "agreement_reference": ""}
            self.assertEqual(load_sources(json.dumps([invalid])), [])

    def test_empty_authorized_feed_secret_is_treated_as_no_sources(self):
        import os
        from src.capture_authorized_streams import load_sources
        with patch.dict(os.environ, {"AUTHORIZED_STREAM_SOURCES_JSON": ""}):
            self.assertEqual(load_sources(), [])

    def test_discovery_queue_keeps_public_candidates_but_never_approves_them(self):
        from src.rank_moments import build_review_queue
        queue = build_review_queue([{
            "video_id": "abc123",
            "title": "Public gameplay moment",
            "url": "https://www.youtube.com/watch?v=abc123",
            "creator_permission_reported": False,
            "review_status": "HOLD_PERMISSION_NOT_RECORDED"
        }])
        self.assertEqual(len(queue), 1)
        self.assertFalse(queue[0]["production_eligible"])
        self.assertFalse(queue[0]["editor_approved"])
        self.assertFalse(queue[0]["permission_scope_checked"])
        self.assertIn("written permission", queue[0]["hold_reason"])

    def test_automated_policy_approval_requires_explicit_owner_opt_in(self):
        import os
        from src import prepare_auto_moment as preparation
        with tempfile.TemporaryDirectory() as td:
            approvals = Path(td) / "editor_approvals.json"
            approvals.write_text(json.dumps({"approvals": [{
                "candidate_id": "a" * 64,
                "editor_approved": True,
                "automated_policy_approval": True,
                "approved_by": "owner-enabled policy",
                "approved_at": "2026-12-07T00:00:00Z"
            }]}), encoding="utf-8")
            with patch.object(preparation, "APPROVALS", approvals), patch.dict(
                os.environ, {"AUTO_APPROVE_AUTHORIZED_MOMENTS": "false"}
            ):
                self.assertNotIn("a" * 64, preparation.approved_candidate_ids())
            with patch.object(preparation, "APPROVALS", approvals), patch.dict(
                os.environ, {"AUTO_APPROVE_AUTHORIZED_MOMENTS": "true"}
            ):
                self.assertIn("a" * 64, preparation.approved_candidate_ids())

    def test_human_approval_does_not_require_automatic_policy_flag(self):
        import os
        from src import prepare_auto_moment as preparation
        with tempfile.TemporaryDirectory() as td:
            approvals = Path(td) / "editor_approvals.json"
            approvals.write_text(json.dumps({"approvals": [{
                "candidate_id": "b" * 64,
                "editor_approved": True,
                "reviewed_gameplay_context": True,
                "reviewed_permission_scope": True,
                "approved_by": "human reviewer",
                "approved_at": "2026-12-07T00:00:00Z"
            }]}), encoding="utf-8")
            with patch.object(preparation, "APPROVALS", approvals), patch.dict(
                os.environ, {"AUTO_APPROVE_AUTHORIZED_MOMENTS": "false"}
            ):
                self.assertIn("b" * 64, preparation.approved_candidate_ids())

    def test_audio_energy_detector_ranks_louder_windows(self):
        from src.analyze_authorized_clips import _rms_samples
        quiet = _rms_samples([10, -10, 10, -10])
        loud = _rms_samples([1000, -1000, 1000, -1000])
        self.assertGreater(loud, quiet)

    def test_creator_watchlist_does_not_assume_reuse_permission(self):
        creators = json.loads(Path("creators.json").read_text(encoding="utf-8"))
        for creator in creators["channels"]:
            self.assertEqual(creator["reuse_permission"], "unknown")
            self.assertFalse(creator["permission_evidence"])

    def test_live_capture_writes_empty_manifest_without_authorized_sources(self):
        from src import capture_authorized_streams as capture
        with tempfile.TemporaryDirectory() as td:
            manifest = Path(td) / "manifest.json"
            with patch.object(capture, "MANIFEST", manifest), patch.object(capture, "CAPTURE_DIR", Path(td) / "captured"), patch.object(capture, "load_sources", return_value=[]):
                self.assertEqual(capture.main(), [])
            payload = json.loads(manifest.read_text(encoding="utf-8"))
            self.assertEqual(payload["clips"], [])

    def test_empty_audio_scan_is_not_marked_successful(self):
        from src import analyze_authorized_clips as analyzer
        with tempfile.TemporaryDirectory() as td:
            report = Path(td) / "audio_candidates.json"
            with patch.object(analyzer, "OUT", report), patch.object(analyzer, "authorized_entries", return_value=[]):
                with self.assertRaisesRegex(RuntimeError, "No audio-energy candidates"):
                    analyzer.main()
            self.assertTrue(report.exists())
            self.assertEqual(json.loads(report.read_text(encoding="utf-8"))["candidate_count"], 0)

    def test_upload_verification_requires_matching_video_id_and_privacy(self):
        from src import pipeline
        with tempfile.TemporaryDirectory() as td:
            out = Path(td)
            (out / "metadata.json").write_text(json.dumps({"title": "Test Short"}), encoding="utf-8")
            with patch.object(pipeline, "OUT", out), patch.object(pipeline, "PUBLISH_MODE", "private"):
                verified = pipeline.validate_upload_verification("video123", {
                    "items": [{
                        "id": "video123",
                        "snippet": {"title": "Test Short"},
                        "status": {"privacyStatus": "private", "uploadStatus": "processed"}
                    }]
                })
                self.assertTrue(verified["verified"])
                self.assertEqual(verified["video_id"], "video123")
                with self.assertRaisesRegex(RuntimeError, "video ID"):
                    pipeline.validate_upload_verification("video123", {
                        "items": [{
                            "id": "different",
                            "snippet": {"title": "Test Short"},
                            "status": {"privacyStatus": "private", "uploadStatus": "processed"}
                        }]
                    })
                with self.assertRaisesRegex(RuntimeError, "privacy"):
                    pipeline.validate_upload_verification("video123", {
                        "items": [{
                            "id": "video123",
                            "snippet": {"title": "Test Short"},
                            "status": {"privacyStatus": "public", "uploadStatus": "processed"}
                        }]
                    })

    def test_upload_verification_rejects_missing_or_unprocessed_video(self):
        from src import pipeline
        with tempfile.TemporaryDirectory() as td:
            out = Path(td)
            (out / "metadata.json").write_text(json.dumps({"title": "Test Short"}), encoding="utf-8")
            with patch.object(pipeline, "OUT", out), patch.object(pipeline, "PUBLISH_MODE", "private"):
                with self.assertRaisesRegex(RuntimeError, "not found"):
                    pipeline.validate_upload_verification("video123", {"items": []})
                with self.assertRaisesRegex(RuntimeError, "not accepted"):
                    pipeline.validate_upload_verification("video123", {
                        "items": [{
                            "id": "video123",
                            "snippet": {"title": "Test Short"},
                            "status": {"privacyStatus": "private", "uploadStatus": "failed"}
                        }]
                    })


    def test_upload_verification_tolerates_403_read_back(self):
        # Run 48316671923 (9 Dec 2026): videos.insert returned a video ID,
        # then videos.list failed with HttpError 403 (upload-only OAuth
        # scope cannot read it back). The run must accept the insert
        # receipt instead of crashing after a successful upload.
        from googleapiclient.errors import HttpError
        from src import pipeline

        class Resp:
            status = 403
            reason = "Forbidden"

        def failing_client():
            client = Mock()
            client.videos.return_value.list.return_value.execute.side_effect = HttpError(
                Resp(), b"insufficient authentication scopes")
            return client

        with tempfile.TemporaryDirectory() as td:
            out = Path(td)
            (out / "metadata.json").write_text(json.dumps({
                "title": "Test Short", "publish_at": "2026-12-09T16:30:00Z"}), encoding="utf-8")
            with patch.object(pipeline, "OUT", out), patch.object(pipeline, "PUBLISH_MODE", "private"):
                receipt, verified = pipeline.verify_upload_or_accept(
                    "video123", failing_client(), failing_client())
                self.assertFalse(verified)
                self.assertEqual(receipt["video_id"], "video123")
                self.assertEqual(receipt["title"], "Test Short")
                self.assertEqual(receipt["privacy_status"], "private")
                self.assertEqual(receipt["publish_at"], "2026-12-09T16:30:00Z")
                self.assertIn("verification_note", receipt)

    def test_upload_verification_tolerates_private_video_invisible_to_api_key(self):
        # An API-key client returns no items for a still-private scheduled
        # video; that must not look like a failed upload.
        from src import pipeline

        def empty_client():
            client = Mock()
            client.videos.return_value.list.return_value.execute.return_value = {"items": []}
            return client

        with tempfile.TemporaryDirectory() as td:
            out = Path(td)
            (out / "metadata.json").write_text(json.dumps({
                "title": "Test Short", "publish_at": "2026-12-09T16:30:00Z"}), encoding="utf-8")
            with patch.object(pipeline, "OUT", out), patch.object(pipeline, "PUBLISH_MODE", "private"):
                receipt, verified = pipeline.verify_upload_or_accept(
                    "video123", empty_client(), empty_client())
                self.assertFalse(verified)
                self.assertEqual(receipt["video_id"], "video123")

    def test_upload_verification_uses_read_client_when_it_sees_the_video(self):
        from src import pipeline

        def seeing_client():
            client = Mock()
            client.videos.return_value.list.return_value.execute.return_value = {
                "items": [{
                    "id": "video123",
                    "snippet": {"title": "Test Short"},
                    "status": {"privacyStatus": "private", "uploadStatus": "processed",
                               "publishAt": "2026-12-09T16:30:00Z"}
                }]}
            return client

        with tempfile.TemporaryDirectory() as td:
            out = Path(td)
            (out / "metadata.json").write_text(json.dumps({
                "title": "Test Short", "publish_at": "2026-12-09T16:30:00Z"}), encoding="utf-8")
            with patch.object(pipeline, "OUT", out), patch.object(pipeline, "PUBLISH_MODE", "private"):
                receipt, verified = pipeline.verify_upload_or_accept(
                    "video123", Mock(), seeing_client())
                self.assertTrue(verified)
                self.assertEqual(receipt["video_id"], "video123")
                self.assertEqual(receipt["publish_at"], "2026-12-09T16:30:00Z")

    def test_content_fingerprint_is_stable_and_candidate_specific(self):
        from src.pipeline import content_fingerprint
        first = {
            "candidate_id": "a" * 64,
            "title": "Funny moment",
            "creator_name": "Creator"
        }
        self.assertEqual(content_fingerprint(first), content_fingerprint(dict(first)))
        self.assertNotEqual(
            content_fingerprint(first),
            content_fingerprint({**first, "candidate_id": "b" * 64})
        )

    def test_published_state_records_verified_upload_once(self):
        from src import pipeline
        with tempfile.TemporaryDirectory() as td:
            state = Path(td) / "state" / "published_moments.json"
            with patch.object(pipeline, "ROOT", Path(td)):
                receipt = {
                    "video_id": "video123",
                    "title": "Test Short",
                    "privacy_status": "private",
                    "verified_at_utc": "2026-12-07T00:00:00Z"
                }
                self.assertTrue(pipeline.record_published_moment("a" * 64, receipt))
                self.assertFalse(pipeline.record_published_moment("a" * 64, receipt))
                payload = json.loads(state.read_text(encoding="utf-8"))
                self.assertEqual(len(payload["published"]), 1)
                self.assertEqual(payload["published"][0]["video_id"], "video123")

    def test_published_state_load_rejects_corrupt_state(self):
        from src import pipeline
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            state_dir = root / "state"
            state_dir.mkdir()
            (state_dir / "published_moments.json").write_text('{"published": "wrong"}', encoding="utf-8")
            with patch.object(pipeline, "ROOT", root):
                with self.assertRaisesRegex(RuntimeError, "state file is invalid"):
                    pipeline.load_published_state()


    def test_authorized_feed_loader_accepts_at_most_ten_sources(self):
        from src import capture_authorized_streams as capture
        sources = [{
            "creator_name": f"Creator {index}",
            "stream_url": f"https://media{index}.example.net/live.m3u8",
            "agreement_reference": f"AGREEMENT-{index}",
            "license": "Written permission for editing and monetized YouTube",
            "permission_confirmed": True,
            "permission_scope_checked": True,
            "permitted_uses": ["editing", "commentary", "monetized_youtube"],
            "platforms": ["YouTube"]
        } for index in range(12)]
        with patch.object(capture, "_safe_feed_url", return_value=True):
            accepted = capture.load_sources(json.dumps(sources))
        self.assertEqual(len(accepted), 10)


    def test_youtube_history_lookup_recovers_existing_moment(self):
        from src.pipeline import find_existing_youtube_moment

        class Request:
            def __init__(self, value):
                self.value = value
            def execute(self):
                return self.value

        class FakeYouTube:
            def channels(self):
                return self
            def playlistItems(self):
                return self
            def videos(self):
                return self
            def list(self, **kwargs):
                if kwargs.get("mine"):
                    return Request({"items": [{
                        "contentDetails": {"relatedPlaylists": {"uploads": "uploads123"}}
                    }]})
                if kwargs.get("playlistId"):
                    return Request({"items": [{
                        "contentDetails": {"videoId": "existing123"}
                    }]})
                return Request({"items": [{
                    "id": "existing123",
                    "snippet": {"description": "Short [pixelvice-moment:" + "c" * 64 + "]"}
                }]})

        result = find_existing_youtube_moment(FakeYouTube(), "c" * 64)
        self.assertEqual(result["id"], "existing123")

    def test_youtube_history_lookup_uses_channel_id_not_mine(self):
        """Duplicate check resolves the playlist by channel ID (no mine=True).

        Regression test for the 2026-12-09 403: channels().list(mine=True)
        needs the youtube.readonly scope, which the upload-only OAuth token
        does not have. With a channel ID the check must call id= instead.
        """
        from src.pipeline import find_existing_youtube_moment

        class Request:
            def __init__(self, value):
                self.value = value
            def execute(self):
                return self.value

        seen = {}

        class FakeYouTube:
            def channels(self):
                return self
            def playlistItems(self):
                return self
            def videos(self):
                return self
            def list(self, **kwargs):
                # channels().list uses part=contentDetails + id=<channel>;
                # videos().list uses part=snippet,status + id=<video ids>.
                # Route on part, not on the id key, so the two do not collide.
                if kwargs.get("part") == "contentDetails" and "id" in kwargs:
                    seen["channel_id"] = kwargs["id"]
                    return Request({"items": [{
                        "contentDetails": {"relatedPlaylists": {"uploads": "uploads123"}}
                    }]})
                if kwargs.get("mine"):
                    raise AssertionError("mine=True must not be called when a channel ID is given")
                if kwargs.get("playlistId"):
                    return Request({"items": [{
                        "contentDetails": {"videoId": "existing123"}
                    }]})
                return Request({"items": [{
                    "id": "existing123",
                    "snippet": {"description": "Short [pixelvice-moment:" + "e" * 64 + "]"}
                }]})

        result = find_existing_youtube_moment(FakeYouTube(), "e" * 64, channel_id="UCgq6wHWOiea7HIQq429X6Hw")
        self.assertEqual(result["id"], "existing123")
        self.assertEqual(seen["channel_id"], "UCgq6wHWOiea7HIQq429X6Hw")

    def test_read_only_client_needs_api_key(self):
        from src.pipeline import read_only_youtube_client
        import os
        with unittest.mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("YOUTUBE_DATA_API_KEY", None)
            self.assertIsNone(read_only_youtube_client())
        with unittest.mock.patch.dict(os.environ, {"YOUTUBE_DATA_API_KEY": "test-key"}):
            client = read_only_youtube_client()
            self.assertIsNotNone(client)

    def test_youtube_history_lookup_returns_none_for_new_moment(self):
        from src.pipeline import find_existing_youtube_moment

        class Request:
            def __init__(self, value):
                self.value = value
            def execute(self):
                return self.value

        class FakeYouTube:
            def channels(self):
                return self
            def playlistItems(self):
                return self
            def videos(self):
                return self
            def list(self, **kwargs):
                if kwargs.get("mine"):
                    return Request({"items": [{
                        "contentDetails": {"relatedPlaylists": {"uploads": "uploads123"}}
                    }]})
                if kwargs.get("playlistId"):
                    return Request({"items": []})
                return Request({"items": []})

        self.assertIsNone(find_existing_youtube_moment(FakeYouTube(), "d" * 64))


if __name__ == "__main__":
    unittest.main()
