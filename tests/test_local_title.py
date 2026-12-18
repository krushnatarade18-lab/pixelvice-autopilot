"""Local title fallback (run #87): AI title calls all failed and a
strong candidate was rejected, emptying the slot."""
import os
import unittest
from unittest.mock import patch

from src.local_title import local_title, title_quality_ok
from src import gemini_moment

SERIES = "GTA 6 Daily Moment #9"


class LocalTitleTests(unittest.TestCase):
    def test_number_claim_title(self):
        t = local_title("Typical Gamer", "Grand Theft Auto VI",
                        "He gets 5 wanted stars and screams",
                        "oh no five stars", "the cops are everywhere",
                        series=SERIES)
        self.assertIn("5 STARS", t)
        self.assertIn("GTA 6", t)
        self.assertIn(SERIES, t)
        self.assertIn("Typical Gamer", t)
        self.assertLessEqual(len(t), 100)

    def test_event_title_specific_not_generic(self):
        t = local_title("CaseOh", "Grand Theft Auto VI",
                        "The car launches off the bridge into the water",
                        "", "watch this jump", series=SERIES)
        self.assertIsNotNone(t)
        self.assertNotIn("INSANE MOMENT", t.upper())
        self.assertTrue(title_quality_ok(t, "CaseOh", SERIES))

    def test_quote_hook_title(self):
        t = local_title("Jynxzi", "Grand Theft Auto VI", "",
                        "bro the helicopter is coming", "",
                        series=SERIES)
        self.assertIn("helicopter", t.lower())

    def test_reason_phrase_title(self):
        t = local_title("Ninja", "Grand Theft Auto VI",
                        "A shark circles the boat while he panics",
                        "", "", series=SERIES)
        self.assertIn("shark", t.lower())
        self.assertIn(SERIES, t)

    def test_no_specifics_returns_none(self):
        self.assertIsNone(local_title(
            "Ninja", "Grand Theft Auto VI", "", "", "",
            source_title="GTA 6", series=SERIES))

    def test_quality_gate_rejects_generic(self):
        self.assertFalse(title_quality_ok(
            f"INSANE GTA 6 MOMENT | Ninja | {SERIES}", "Ninja", SERIES))
        self.assertFalse(title_quality_ok(
            f"He did the IMPOSSIBLE in GTA 6 | Ninja | {SERIES}",
            "Ninja", SERIES))

    def test_long_inputs_capped_100(self):
        t = local_title("Typical Gamer", "Grand Theft Auto VI",
                        "The helicopter " + "really " * 40 + "explodes",
                        "x " * 60, "y " * 60, series=SERIES)
        if t:
            self.assertLessEqual(len(t), 100)
            self.assertIn(SERIES, t)


class GeminiModelLadderTests(unittest.TestCase):
    def test_no_shut_down_model_and_lite_fallbacks_present(self):
        self.assertNotIn("gemini-2.0-flash", gemini_moment.DEFAULT_MODELS)
        self.assertGreaterEqual(len(gemini_moment.DEFAULT_MODELS), 4)
        self.assertTrue(any("lite" in m
                            for m in gemini_moment.DEFAULT_MODELS))

    def test_title_continues_past_unusable_model_answer(self):
        import io, json

        def fake_urlopen(request, timeout=0):
            url = request.full_url
            text = "" if "3.6" in url else "He screamed in GTA 6"
            payload = {"candidates": [{"content": {"parts": [
                {"text": text}]}}]}
            return io.BytesIO(json.dumps(payload).encode())

        with patch.dict(os.environ, {"GEMINI_API_KEY": "test"}), \
                patch.object(gemini_moment.urllib.request, "urlopen",
                             side_effect=fake_urlopen):
            self.assertEqual(
                gemini_moment.gemini_title("CaseOh", "GTA 6", "r", "h", ""),
                "He screamed in GTA 6")


class BuildTopicLocalFallbackTests(unittest.TestCase):
    def test_build_topic_uses_local_when_ai_titles_fail(self):
        import sys
        sys.path.insert(0, "src")
        from src import daily_run
        candidate = {"configured_creator": "Typical Gamer",
                     "title": "GTA 6 police chase", "video_id": "x"}
        moment = {"clip_start_seconds": 0, "clip_end_seconds": 25,
                  "transcript_excerpt": "five stars the cops are coming",
                  "moment_signals": {
                      "gemini_reason": "He gets 5 wanted stars",
                      "gemini_hook": "oh no the cops"}}
        with patch("src.groq_tools.groq_title", return_value=None), \
                patch("src.gemini_moment.gemini_title", return_value=None), \
                patch("src.gemini_moment.gemini_thumbnail_hook",
                      return_value=None):
            topic = daily_run.build_topic(
                candidate, moment, "fp", "Grand Theft Auto VI")
        self.assertTrue(topic["ai_title"])
        self.assertEqual(topic["ai_title_source"], "local")
        self.assertIn("GTA 6 Daily Moment #", topic["ai_title"])


if __name__ == "__main__":
    unittest.main()
