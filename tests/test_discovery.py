import unittest

from src.discover_streams import (
    creator_search_plan,
    enabled_channels,
    handle_value,
)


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
        self.assertTrue(all(row["max_results"] == 10 for row in plan))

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


if __name__ == "__main__":
    unittest.main()
