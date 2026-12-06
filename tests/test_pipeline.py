import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.pipeline import build_script, choose_topic, get_licensed_gameplay_clips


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
                     "license": "written permission", "permission_confirmed": True},
                    {"file": "assets/gameplay/unapproved.mp4", "source": "public video",
                     "license": "unknown", "permission_confirmed": False},
                ]
            }
            (gameplay / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            with patch("src.pipeline.ROOT", root):
                clips = get_licensed_gameplay_clips()
            self.assertEqual([p.name for p in clips], ["approved.mp4"])


if __name__ == "__main__":
    unittest.main()
