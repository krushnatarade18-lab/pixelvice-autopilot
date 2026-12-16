import sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.retention_score import duration_score, score_moment, title_hook_score
from src.preflight import clean_stale, run_preflight

class T(unittest.TestCase):
    def test_title_hook(self):
        self.assertGreaterEqual(title_hook_score("GTA 6 IS OVER!"), 12)
        self.assertEqual(title_hook_score("playing some game"), 0)
    def test_duration(self):
        self.assertEqual(duration_score(30), 15)
        self.assertEqual(duration_score(5), 2)
    def test_score_failsoft(self):
        score, parts = score_moment("/nonexistent.mp4", title="GTA 6 insane!", moment_score=95, duration=36)
        self.assertTrue(0 <= score <= 100)
    def test_clean(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            (p/"x.part").write_text("a"); (p/"clip_a.mp4").write_text("b"); (p/"keep.mp4").write_text("c")
            self.assertEqual(clean_stale([p]), 2)
            self.assertTrue((p/"keep.mp4").exists())
    def test_preflight(self):
        with tempfile.TemporaryDirectory() as d:
            ok, problems = run_preflight(Path(d))
            self.assertIsInstance(ok, bool)

if __name__ == "__main__":
    unittest.main()
