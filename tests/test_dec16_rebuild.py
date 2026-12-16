import sys, unittest
from datetime import datetime, timezone, timedelta
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src import daily_history
from src.gemini_moment import PROMPT
from src.fetch_top_video import FORMAT
import inspect
from src import quality_control

class T(unittest.TestCase):
    def test_recent_source_excluded(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            daily_history.record("fp1", {"status":"published","title":"t","video_id":"v1","source_video_id":"srcA"}, root=d)
            self.assertIn("srcA", daily_history.recent_source_ids(3, root=d))
            old = datetime.now(timezone.utc)-timedelta(days=5)
            daily_history.record("fp2", {"status":"published","title":"t","source_video_id":"srcB","recorded_at_utc":old.isoformat()}, root=d)
            self.assertNotIn("srcB", daily_history.recent_source_ids(3, root=d))
    def test_prompt_hard_rules(self):
        self.assertIn("pause screens", PROMPT); self.assertIn("first 3 seconds", PROMPT)
    def test_format_prefers_1080(self):
        self.assertIn("height<=1080", FORMAT)
    def test_loudness_tight(self):
        sig=inspect.signature(quality_control.check_loudness)
        self.assertEqual(sig.parameters['low'].default, -15.0)
if __name__=="__main__": unittest.main()
