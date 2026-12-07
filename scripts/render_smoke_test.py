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
        gameplay_source = root / "synthetic_gameplay.mp4"
        silent_gameplay_source = root / "synthetic_silent_gameplay.mp4"
        output = root / "smoke_short.mp4"
        _make_original_audio_bed(audio, 45.0)
        subprocess.run([
            "ffmpeg", "-y", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=25",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
            "-t", "3", "-map", "0:v", "-map", "1:a",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(gameplay_source)
        ], check=True, capture_output=True)
        subprocess.run([
            "ffmpeg", "-y", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=25",
            "-t", "3", "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(silent_gameplay_source)
        ], check=True, capture_output=True)
        narration_script = " ".join(f"smoke{i}" for i in range(120))
        duration = render_heavy_short(
            topic={"title": "Pixelvice Render Smoke Test", "angle": "A controlled test of the vertical edit pipeline.", "game": "Gaming"},
            audio_path=audio,
            gameplay_clips=[
                {
                    "path": gameplay_source,
                    "start_seconds": 0.0,
                    "end_seconds": 3.0,
                    "creator_name": "Synthetic CI Test Source",
                    "agreement_reference": "CI-SYNTHETIC-TEST-ONLY",
                    "permission_confirmed": True,
                    "permission_scope_checked": True,
                },
                {
                    "path": silent_gameplay_source,
                    "start_seconds": 0.0,
                    "end_seconds": 3.0,
                    "creator_name": "Synthetic CI Silent Source",
                    "agreement_reference": "CI-SYNTHETIC-SILENT-ONLY",
                    "permission_confirmed": True,
                    "permission_scope_checked": True,
                },
            ],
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
        assert timeline.get("gameplay_scene_count") == 20, "Expected 20 synthetic gameplay scenes"
        gameplay_scenes = [scene for scene in timeline["scenes"] if scene.get("source_file")]
        assert all(scene.get("agreement_reference") in {"CI-SYNTHETIC-TEST-ONLY", "CI-SYNTHETIC-SILENT-ONLY"} for scene in gameplay_scenes), "Gameplay scenes must retain agreement traceability"
        assert all("/" not in scene["source_file"] and "\\" not in scene["source_file"] for scene in gameplay_scenes), "Timeline must not leak local source paths"
        rendered_caption_words = " ".join(scene["caption"] for scene in timeline["scenes"]).split()
        assert rendered_caption_words == narration_script.split(), "Scene captions must preserve narration words in order"
        print(f"RENDER SMOKE PASS: {actual:.2f}s, 1080x1920, 25fps, audio+video, 24 scenes, 20 synthetic gameplay scenes, source-audio and silent-source paths")


if __name__ == "__main__":
    main()
