import os, sys, unittest
from unittest.mock import patch
from datetime import date
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import refcopy, shorts_edit
TOPIC = {"creator_name": "TheBurntPeanut", "gta_relevant": True,
         "ai_title": "He screamed in GTA 6"}
class SeriesIdentity(unittest.TestCase):
    def test_episode_counts_from_start(self):
        # Pin slot: workflow env may carry 06:30/19:30.
        with patch.dict(os.environ, {"PUBLISH_SLOT_IST": "22:30"}):
            self._episode_counts()
    def _episode_counts(self):
        self.assertEqual(refcopy.series_episode(date(2026,12,17)), 1)
        # 3/day from 18 Dec: 18 Dec = #2/#3/#4 by slot; default slot
        # 22:30 on 27 Dec = 2 + 9*3 + 2 = 31.
        self.assertEqual(refcopy.series_episode(date(2026,12,27)), 31)
    def test_description_carries_series_promise(self):
        d = refcopy.build_reference_description(TOPIC)
        self.assertIn("GTA 6 Daily Moment #", d)
        self.assertIn("every single day", d)
        self.assertIn("Subscribe", d)
    def test_pinned_comment_specific_cta(self):
        c = refcopy.build_pinned_comment(TOPIC)
        self.assertIn("GTA 6 Daily Moment #", c)
        self.assertIn("tomorrow", c.lower())
    def test_brand_filters_windows(self):
        f = shorts_edit.brand_filters(30, 1080, 1920)
        self.assertIn("PIXELVICE", f); self.assertIn("SUBSCRIBE FOR THE NEXT", f)
        self.assertIn("between(t,2.0,4.0)", f); self.assertIn("27.500,30.000", f)
        self.assertEqual(shorts_edit.brand_filters(4, 1080, 1920), "")
if __name__ == "__main__":
    unittest.main()
