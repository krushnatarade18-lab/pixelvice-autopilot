import sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.retention_score import duration_score, score_moment, title_hook_score
from src.preflight import clean_stale, run_preflight

class T(unittest.TestCase):
    def test_title_hook(self):
        self.assertGreaterEqual(title_hook_score("GTA 6 IS OVER!"), 5)
        self.assertEqual(title_hook_score("playing some game"), 0)
    def test_duration(self):
        self.assertEqual(duration_score(21), 10)
        self.assertLess(duration_score(40), duration_score(21))
        self.assertEqual(duration_score(5), 1)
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

class RetentionRecalibration(unittest.TestCase):
    """17 Dec: lkPQ_Hgraa0 scored 83 yet 48% stayed. Loud steady
    setup must no longer beat a real burst+motion hook."""
    def _clip(self, args):
        import subprocess
        d = tempfile.mkdtemp()
        p = str(Path(d) / "c.mp4")
        subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel",
                        "error"] + args + [p], check=True)
        return p

    def test_burst_motion_beats_loud_static_setup(self):
        # Loud steady tone + static picture = setup chatter false hook.
        setup = self._clip([
            "-f", "lavfi", "-i", "color=c=gray:s=320x568:r=30:d=21",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=21",
            "-af", "volume=0.5", "-shortest"])
        # Moving test pattern + silence then loud burst at 0.2s.
        hook = self._clip([
            "-f", "lavfi", "-i", "testsrc2=s=320x568:r=30:d=21",
            "-f", "lavfi", "-i",
            "aevalsrc=if(lt(t\\,0.2)\\,0\\,0.9*sin(2*PI*880*t)):d=21",
            "-shortest"])
        s_setup, p_setup = score_moment(setup, "GTA 6 insane 6!",
                                        moment_score=95, duration=21)
        s_hook, p_hook = score_moment(hook, "GTA 6 insane 6!",
                                      moment_score=95, duration=21)
        self.assertGreater(s_hook, s_setup + 15, (p_hook, p_setup))
        self.assertLessEqual(s_setup, 55)  # static-opening cap

    def test_slow_onset_capped(self):
        slow = self._clip([
            "-f", "lavfi", "-i", "testsrc2=s=320x568:r=30:d=21",
            "-f", "lavfi", "-i",
            "aevalsrc=if(lt(t\\,2.5)\\,0\\,0.9*sin(2*PI*880*t)):d=21",
            "-shortest"])
        s, parts = score_moment(slow, "GTA 6 insane 6!",
                                moment_score=95, duration=21)
        self.assertLessEqual(s, 45, parts)
