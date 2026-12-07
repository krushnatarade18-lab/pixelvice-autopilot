"""Export the highest-ranked review moments as separate 60- or 90-second MP4s."""
import json
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CANDIDATES = ROOT / "output" / "audio_moment_candidates.json"
OUT = ROOT / "output" / "short_candidates"
DURATION = int(os.getenv("SHORT_CLIP_SECONDS", "60"))


def main():
    if DURATION not in {60, 90}:
        raise SystemExit("SHORT_CLIP_SECONDS must be 60 or 90.")
    payload = json.loads(CANDIDATES.read_text(encoding="utf-8"))
    rows = sorted(payload.get("candidates", []),
                  key=lambda r: (float(r.get("ai_highlight_score", 0)),
                                 float(r.get("audio_energy_dbfs", -120))),
                  reverse=True)
    OUT.mkdir(parents=True, exist_ok=True)
    for old in OUT.glob("candidate_*.mp4"):
        old.unlink()
    chosen = []
    for row in rows:
        source = (ROOT / row["source_file"]).resolve()
        if not source.is_relative_to(ROOT) or not source.is_file():
            continue
        peak = (float(row["start_seconds"]) + float(row["end_seconds"])) / 2
        try:
            probe = subprocess.run(
                ["ffprobe", "-v", "error", "-show_entries", "format=duration",
                 "-of", "default=noprint_wrappers=1:nokey=1", str(source)],
                check=True, capture_output=True, text=True)
            total = float(probe.stdout.strip())
        except Exception:
            continue
        if total < DURATION:
            continue
        start = max(0.0, min(peak - DURATION / 2, total - DURATION))
        if any(abs(start - old_start) < DURATION * 0.65 for old_start in chosen):
            continue
        target = OUT / f"candidate_{len(chosen)+1:02d}_{DURATION}s.mp4"
        result = subprocess.run([
            "ffmpeg", "-y", "-ss", f"{start:.2f}", "-i", str(source),
            "-t", str(DURATION), "-map", "0:v:0", "-map", "0:a?",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
            "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", str(target)
        ], capture_output=True, text=True)
        if result.returncode or not target.is_file() or target.stat().st_size == 0:
            target.unlink(missing_ok=True)
            continue
        chosen.append(start)
        row_out = dict(row)
        row_out.update({"export_file": str(target.relative_to(ROOT)),
                        "export_start_seconds": round(start, 2),
                        "export_end_seconds": round(start + DURATION, 2),
                        "export_duration_seconds": DURATION,
                        "human_review_required": True})
        (OUT / f"candidate_{len(chosen):02d}.json").write_text(
            json.dumps(row_out, indent=2), encoding="utf-8")
        print(f"Exported {target.name} around AI-ranked moment at {peak:.1f}s.")
        if len(chosen) >= 5:
            break
    if not chosen:
        raise SystemExit("No 60/90-second candidates could be exported.")
    print(f"Exported {len(chosen)} distinct review clips. AI ranking is not a guarantee of humour.")


if __name__ == "__main__":
    main()
