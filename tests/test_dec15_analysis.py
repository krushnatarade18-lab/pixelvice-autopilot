"""15 Dec 2026 analysis fixes: metadata defaults, creator bonus, comment prompt."""
import unittest
from unittest.mock import patch

from src import pipeline
from src.rank_moments import rank_candidates, CREATOR_PERFORMANCE_BONUS
from src.refcopy import build_reference_description


class MetadataDefaultsTests(unittest.TestCase):
    def test_scheduled_status_has_ai_disclosure_and_hidden_likes(self):
        with patch.object(pipeline, "PUBLISH_MODE", "scheduled"):
            status, _ = pipeline.upload_status()
        self.assertIs(status["containsSyntheticMedia"], False)  # Krishna 15 Dec 22:23: AI tag OFF
        self.assertIs(status["publicStatsViewable"], False)
        self.assertIs(status["selfDeclaredMadeForKids"], False)

    def test_public_status_has_same_defaults(self):
        with patch.object(pipeline, "PUBLISH_MODE", "public"):
            status, _ = pipeline.upload_status()
        self.assertIs(status["containsSyntheticMedia"], False)  # Krishna 15 Dec 22:23: AI tag OFF
        self.assertIs(status["publicStatsViewable"], False)


class CreatorBonusTests(unittest.TestCase):
    def _cand(self, creator):
        return {"configured_creator": creator, "view_count": 100000,
                "like_count": 5000, "comment_count": 100,
                "published_at": "2026-12-14T00:00:00Z"}

    def test_peanut_gets_small_bonus(self):
        rows = rank_candidates([self._cand("TheBurntPeanut"),
                                self._cand("Ninja")])
        peanut = [r for r in rows if r["configured_creator"] == "TheBurntPeanut"][0]
        ninja = [r for r in rows if r["configured_creator"] == "Ninja"][0]
        self.assertEqual(peanut["creator_performance_bonus"],
                         CREATOR_PERFORMANCE_BONUS["TheBurntPeanut"])
        self.assertEqual(ninja["creator_performance_bonus"], 0.0)
        self.assertGreater(peanut["audience_response_score"],
                           ninja["audience_response_score"])


class CommentPromptTests(unittest.TestCase):
    def test_description_invites_comment_and_keeps_credit(self):
        desc = build_reference_description(
            {"creator_name": "TheBurntPeanut", "game": "Grand Theft Auto VI"})
        self.assertIn("What would YOU do here?", desc)
        self.assertIn("Gameplay: TheBurntPeanut", desc)


if __name__ == "__main__":
    unittest.main()
