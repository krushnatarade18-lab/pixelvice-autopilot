"""Export 30-second (or max 60-second) reviewed candidates with visible creator credit."""
import json
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INPUT = ROOT / "output" / "audio_moment_candidates.json"
OUT = ROOT / "output" / "short_candidates"
DURATION = int(os.getenv("SHORT_CLIP_SECONDS", "30"))


def main():
    if DURATION not in {30, 60}:
        raise SystemExit("SHORT_CLIP_SECONDS must be 30 or 60.")
    payload = json.loads(INPUT.read_text(encoding="utf-8"))
    rows = sorted(payload.get("candidates", []),
                  key=lambda r: (float(r.get("ai_highlight_score") or 0),
                                 float(r.get("audio_energy_dbfs") or -120)),
                  reverse=True)
    OUT.mkdir(parents=True, exist_ok=True)
    for p in OUT.glob("candidate_*"):
        if p.is_file():
            p.unlink()
    selected = []
    for row in rows:
        source = (ROOT / row["source_file"]).resolve()
        if not source.is_relative_to(ROOT) or not source.is_file():
            continue
        total = float(subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", str(source)],
            check=True, capture_output=True, text=True).stdout.strip())
        peak = (float(row["start_seconds"]) + float(row["end_seconds"])) / 2
        start = max(0.0, min(peak - DURATION / 2, max(0.0, total - DURATION)))
        if total < DURATION or any(abs(start - prior) < DURATION * 0.75 for prior in selected):
            continue
        index = len(selected) + 1
        target = OUT / f"candidate_{index:02d}_{DURATION}s.mp4"
        creator = str(row.get("creator_name", "Original creator")).replace("\n", " ").strip()
        credit_file = OUT / f"credit_{index:02d}.txt"
        credit_file.write_text(f"Gameplay clip: {creator}", encoding="utf-8")
        vf = f"drawtext=textfile='{credit_file}':fontcolor=white:fontsize=27:box=1:boxcolor=black@0.72:boxborderw=12:x=32:y=h-th-48"
        result = subprocess.run([
            "ffmpeg", "-y", "-ss", f"{start:.2f}", "-i", str(source),
            "-t", str(DURATION), "-map", "0:v:0", "-map", "0:a?",
            "-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
            "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", str(target)
        ], capture_output=True, text=True)
        if result.returncode or not target.is_file() or target.stat().st_size == 0:
            target.unlink(missing_ok=True)
            credit_file.unlink(missing_ok=True)
            continue
        selected.append(start)
        out = dict(row)
        out.update({
            "export_file": str(target.relative_to(ROOT)),
            "export_start_seconds": round(start, 2),
            "export_end_seconds": round(start + DURATION, 2),
            "export_duration_seconds": DURATION,
            "visible_attribution": f"Gameplay clip: {creator}",
            "human_review_required": True,
            "editor_approved": False,
            "upload_status": "NOT_UPLOADED",
            "publish_status": "NOT_PUBLISHED"
        })
        (OUT / f"candidate_{index:02d}.json").write_text(
            json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
        if len(selected) >= 5:
            break
    if not selected:
        raise SystemExit("No candidate exports. Ensure each source is at least 30 seconds.")
    print(f"Exported {len(selected)} private review artifacts only; no YouTube upload was attempted.")


if __name__ == "__main__":
    main()
