import unittest

from googleapiclient.errors import HttpError

from src.discover_streams import (
    _call_with_retry,
    _video_id_from_item,
    creator_search_plan,
    enabled_channels,
    handle_value,
    resolve_uploads_playlist,
)


class FakeResp:
    def __init__(self, status):
        self.status = status
        self.reason = f"HTTP {status}"


def _http_error(status):
    return HttpError(resp=FakeResp(status), content=b"error")


class CreatorDiscoveryTests(unittest.TestCase):
    def test_watchlist_builds_one_targeted_search_plan_per_enabled_creator(self):
        channels = [
            {"name": "Creator A", "handle": "@creatorA", "enabled": True,
             "live_monitoring_enabled": True, "games": ["GTA 6"]},
            {"name": "Creator B", "handle": "@creatorB", "enabled": True,
             "live_monitoring_enabled": True, "games": ["Fortnite"]},
            {"name": "Disabled", "handle": "@disabled", "enabled": False},
        ]
        enabled = enabled_channels({"channels": channels})
        plan = creator_search_plan(enabled, max_results=8)
        self.assertEqual([row["creator_name"] for row in plan], ["Creator A", "Creator B"])
        self.assertEqual([row["handle"] for row in plan], ["creatorA", "creatorB"])
        self.assertEqual([row["max_results"] for row in plan], [8, 8])
        self.assertEqual(plan[0]["games"], ["GTA 6"])

    def test_creator_search_plan_caps_results_and_watchlist_size(self):
        channels = [
            {"name": f"Creator {i}", "handle": f"@creator{i}", "enabled": True}
            for i in range(15)
        ]
        plan = creator_search_plan(channels, max_results=100)
        self.assertEqual(len(plan), 10)
        self.assertTrue(all(row["max_results"] == 25 for row in plan))

    def test_channel_handle_can_be_derived_from_channel_url(self):
        channel = {"channel_url": "https://www.youtube.com/@ExampleCreator/videos"}
        self.assertEqual(handle_value(channel), "ExampleCreator")

    def test_channel_id_can_be_used_without_handle(self):
        plan = creator_search_plan([{"name": "Known channel", "channel_id": "UC123"}])
        self.assertEqual(plan[0]["channel_id"], "UC123")
        self.assertEqual(plan[0]["handle"], "")

    def test_channel_resolution_uses_handle_not_display_name(self):
        from src.discover_streams import resolve_channel_id

        class FakeChannels:
            def list(self, **kwargs):
                self.kwargs = kwargs
                return self

            def execute(self):
                return {"items": [{"id": "UC_exact_channel"}]}

        class FakeYouTube:
            def __init__(self):
                self.channel_api = FakeChannels()

            def channels(self):
                return self.channel_api

        youtube = FakeYouTube()
        resolved = resolve_channel_id(
            youtube, {"creator_name": "Possibly ambiguous name", "handle": "creatorhandle"}
        )
        self.assertEqual(resolved, "UC_exact_channel")
        self.assertEqual(youtube.channel_api.kwargs["forHandle"], "creatorhandle")
        self.assertEqual(youtube.channel_api.kwargs["part"], "id,snippet")

    def test_video_id_read_from_search_and_playlist_shapes(self):
        self.assertEqual(
            _video_id_from_item({"id": {"videoId": "search123"}}), "search123")
        self.assertEqual(
            _video_id_from_item({"contentDetails": {"videoId": "playlist456"}}),
            "playlist456")
        self.assertEqual(_video_id_from_item({"id": {}}), "")

    def test_video_id_read_when_playlist_id_is_a_plain_string(self):
        # Real playlistItems responses carry id as a string, not a dict:
        # calling .get on it crashed Discover #19 with AttributeError.
        self.assertEqual(
            _video_id_from_item({
                "id": "UExQYWxNME5yNkR5...",
                "contentDetails": {"videoId": "vid789"},
            }),
            "vid789")
        self.assertEqual(_video_id_from_item({"id": "some-playlist-item-id"}), "")

    def test_uploads_playlist_resolved_from_channel_content_details(self):
        class FakeChannels:
            def list(self, **kwargs):
                self.kwargs = kwargs
                return self

            def execute(self):
                return {"items": [{"contentDetails": {"relatedPlaylists": {
                    "uploads": "UU_uploads_playlist"}}}]}

        class FakeYouTube:
            def __init__(self):
                self.channel_api = FakeChannels()

            def channels(self):
                return self.channel_api

        youtube = FakeYouTube()
        self.assertEqual(
            resolve_uploads_playlist(youtube, "UC_exact_channel"),
            "UU_uploads_playlist")
        self.assertEqual(youtube.channel_api.kwargs["part"], "contentDetails")
        self.assertEqual(youtube.channel_api.kwargs["id"], "UC_exact_channel")
        self.assertEqual(resolve_uploads_playlist(youtube, ""), "")

    def test_retry_retries_429_then_succeeds(self):
        calls = {"n": 0}

        def flaky():
            calls["n"] += 1
            if calls["n"] < 3:
                raise _http_error(429)
            return {"items": []}

        result = _call_with_retry(flaky, attempts=3, backoff_seconds=(0, 0))
        self.assertEqual(result, {"items": []})
        self.assertEqual(calls["n"], 3)

    def test_retry_does_not_retry_403_quota_error(self):
        calls = {"n": 0}

        def quota():
            calls["n"] += 1
            raise _http_error(403)

        with self.assertRaises(HttpError):
            _call_with_retry(quota, attempts=3, backoff_seconds=(0, 0))
        self.assertEqual(calls["n"], 1)

    def test_retry_gives_up_after_attempts_on_429(self):
        calls = {"n": 0}

        def always_429():
            calls["n"] += 1
            raise _http_error(429)

        with self.assertRaises(HttpError):
            _call_with_retry(always_429, attempts=2, backoff_seconds=(0, 0))
        self.assertEqual(calls["n"], 2)


if __name__ == "__main__":
    unittest.main()
