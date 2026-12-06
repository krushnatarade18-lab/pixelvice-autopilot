import unittest
from datetime import datetime, timezone, timedelta

from src.rank_moments import rank_candidates, build_review_queue


class RankingTests(unittest.TestCase):
    def test_high_response_recent_candidate_ranks_higher(self):
        now = datetime(2026, 12, 6, tzinfo=timezone.utc)
        rows = [
            {"video_id": "low", "published_at": (now - timedelta(days=10)).isoformat(),
             "view_count": 1000, "like_count": 10, "comment_count": 1,
             "creator_permission_reported": True},
            {"video_id": "high", "published_at": (now - timedelta(hours=4)).isoformat(),
             "view_count": 50000, "like_count": 5000, "comment_count": 800,
             "creator_permission_reported": True},
        ]
        ranked = rank_candidates(rows, now=now)
        self.assertEqual(ranked[0]["video_id"], "high")
        self.assertGreater(ranked[0]["audience_response_score"], ranked[1]["audience_response_score"])

    def test_queue_never_auto_approves_clip_or_timestamp(self):
        ranked = rank_candidates([{
            "video_id": "abc", "title": "Test", "url": "https://youtube.com/watch?v=abc",
            "creator_permission_reported": True, "reuse_permission": "approved_by_owner",
            "view_count": 100, "like_count": 10, "comment_count": 2
        }])
        queue = build_review_queue(ranked)
        self.assertFalse(queue[0]["editor_approved"])
        self.assertFalse(queue[0]["permission_scope_checked"])
        self.assertIsNone(queue[0]["clip_start_seconds"])
        self.assertIsNone(queue[0]["clip_end_seconds"])

    def test_unrecorded_permission_is_held(self):
        ranked = rank_candidates([{"video_id": "unknown", "view_count": 100}])
        self.assertEqual(ranked[0]["review_status"], "HOLD_PERMISSION_NOT_RECORDED")


if __name__ == "__main__":
    unittest.main()
