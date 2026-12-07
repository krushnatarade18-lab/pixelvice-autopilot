import json
import subprocess
import tempfile
import sys
from pathlib import Path

# Running a script from scripts/ puts that folder, not the repository root,
# at sys.path[0]. Add the checkout root so `src` imports work in CI and locally.
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.shorts_edit import _make_original_audio_bed, render_heavy_short


def main():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        audio = root / "smoke_voice.wav"
        output = root / "smoke_short.mp4"
        _make_original_audio_bed(audio, 45.0)
        narration_script = " ".join(f"smoke{i}" for i in range(120))
        duration = render_heavy_short(
            topic={"title": "Pixelvice Render Smoke Test", "angle": "A controlled test of the vertical edit pipeline.", "game": "Gaming"},
            audio_path=audio,
            gameplay_clips=[],
            output_path=output,
            temp_root=root / "work",
            narration_script=narration_script,
        )
        probe = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,width,height,r_frame_rate,sample_rate,channels,duration",
             "-show_entries", "format=duration", "-of", "json", str(output)],
            check=True, capture_output=True, text=True
        )
        info = json.loads(probe.stdout)
        streams = info.get("streams", [])
        video = next((row for row in streams if row.get("codec_type") == "video"), None)
        audio_stream = next((row for row in streams if row.get("codec_type") == "audio"), None)
        actual = float(info.get("format", {}).get("duration", 0))
        assert video is not None and audio_stream is not None, "MP4 must contain audio and video"
        assert (video.get("width"), video.get("height")) == (1080, 1920), "Wrong vertical resolution"
        assert video.get("r_frame_rate") == "25/1", "Wrong frame rate"
        assert 44.0 <= actual <= 61.0, f"Unexpected output duration: {actual}"
        assert abs(actual - duration) <= 0.75, "Rendered MP4 duration differs from edit duration"
        timeline = json.loads((root / "work" / "edit_timeline.json").read_text(encoding="utf-8"))
        assert timeline.get("scene_count") == 24, "Expected 24 edit scenes"
        rendered_caption_words = " ".join(scene["caption"] for scene in timeline["scenes"]).split()
        assert rendered_caption_words == narration_script.split(), "Scene captions must preserve narration words in order"
        print(f"RENDER SMOKE PASS: {actual:.2f}s, 1080x1920, 25fps, audio+video, 24 scenes")


if __name__ == "__main__":
    main()
