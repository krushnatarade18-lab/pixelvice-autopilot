import json
import unittest

from src.pipeline import build_script, choose_topic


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


if __name__ == "__main__":
    unittest.main()
