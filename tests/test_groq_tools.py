"""Groq tools tests — no network, no-key fallback only."""
import os
import unittest
from unittest import mock

from src.groq_tools import groq_title, transcribe_with_groq
from src.refcopy import build_reference_title


class GroqFallbackTests(unittest.TestCase):
    def test_no_key_returns_none(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(groq_title("CaseOh", "GTA 6", "funny", "oh no", ""))
            self.assertIsNone(transcribe_with_groq("x.mp4", 0, 10))

    def test_groq_title_wins_in_reference_title(self):
        topic = {"creator_name": "CaseOh", "game": "GTA 6",
                 "groq_title": "He screamed so loud the mic broke"}
        self.assertEqual(build_reference_title(topic),
                         "He screamed so loud the mic broke | CaseOh")


if __name__ == "__main__":
    unittest.main()
