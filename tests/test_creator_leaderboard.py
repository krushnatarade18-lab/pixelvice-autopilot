import unittest

from src.rank_moments import build_creator_leaderboard


class CreatorLeaderboardTests(unittest.TestCase):
    def test_ranks_creators_by_average_views_per_hour(self):
        rows = [
            {"configured_creator": "Creator A", "view_count": 1000, "like_count": 100,
             "comment_count": 10, "views_per_hour": 10, "engagement_rate": 0.11,
             "url": "https://youtube.com/watch?v=a"},
            {"configured_creator": "Creator B", "view_count": 5000, "like_count": 200,
             "comment_count": 20, "views_per_hour": 100, "engagement_rate": 0.044,
             "url": "https://youtube.com/watch?v=b"},
            {"configured_creator": "Creator A", "view_count": 2000, "like_count": 200,
             "comment_count": 20, "views_per_hour": 30, "engagement_rate": 0.11,
             "url": "https://youtube.com/watch?v=c"},
        ]
        result = build_creator_leaderboard(rows)
        self.assertEqual([r["creator_name"] for r in result], ["Creator B", "Creator A"])
        self.assertEqual(result[0]["rank"], 1)
        self.assertEqual(result[1]["average_views_per_hour"], 20)
        self.assertEqual(result[0]["reuse_permission"], "UNKNOWN_NOT_GRANTED_BY_DISCOVERY")
        self.assertEqual(result[0]["clip_extraction_status"], "NOT_AVAILABLE_FROM_METADATA_ONLY")

    def test_empty_input_returns_empty_list(self):
        self.assertEqual(build_creator_leaderboard([]), [])


if __name__ == "__main__":
    unittest.main()
