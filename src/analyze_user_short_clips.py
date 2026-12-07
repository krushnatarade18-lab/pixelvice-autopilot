"""Rank moments inside user-supplied short clips (max 60 seconds each).

This mode does not download third-party videos. A transformative_use flag is
editorial metadata only; it is not a legal determination or a copyright licence.
Every candidate remains pending human review.
"""
import json
import subprocess
from pathlib import Path

try:
    from src.analyze_authorized_clips import analyze_clip, rank_review_windows
    from src.funny_moment_ai import transcribe_media
except ModuleNotFoundError:
    from analyze_authorized_clips import analyze_clip, rank_review_windows
    from funny_moment_ai import transcribe_media

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "assets" / "user_clips" / "manifest.json"
OUT = ROOT / "output" / "audio_moment_candidates.json"
VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm"}


def duration(path):
    p = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
        check=True, capture_output=True, text=True
    )
    return float(p.stdout.strip())


def main():
    if not MANIFEST.is_file():
        raise SystemExit("Add assets/user_clips/manifest.json and short clip files first.")
    data = json.loads(MANIFEST.read_text(encoding="utf-8"))
    candidates = []
    for item in data.get("clips", []):
        if item.get("transformative_use") is not True:
            print("Skipped: transformative_use must be true.")
            continue
        creator = str(item.get("creator_name", "")).strip()
        if not creator:
            print("Skipped: creator_name is required for attribution.")
            continue
        rel = Path(str(item.get("file", "")))
        if rel.is_absolute() or ".." in rel.parts or rel.suffix.lower() not in VIDEO_EXTS:
            print("Skipped: invalid clip path.")
            continue
        path = (ROOT / rel).resolve()
        if not path.is_relative_to(ROOT) or not path.is_file():
            print("Skipped: clip file missing or outside repository.")
            continue
        try:
            total = duration(path)
        except Exception as exc:
            print(f"Skipped {path.name}: ffprobe failed: {exc}")
            continue
        if total <= 0 or total > 60.0:
            print(f"Skipped {path.name}: source excerpt must be 60 seconds or shorter.")
            continue
        entry = {
            "_path": path, "_start": 0.0, "_end": total,
            "source": item.get("source_url", ""),
            "creator_name": creator,
        }
        try:
            windows = analyze_clip(entry)
            transcript = transcribe_media(path, 0.0, total)
            ranked = rank_review_windows(windows, transcript, top_n=8)
        except Exception as exc:
            print(f"Skipped {path.name}: analysis failed: {type(exc).__name__}: {exc}")
            continue
        for rank, row in enumerate(ranked, 1):
            candidates.append({
                "source_file": str(path.relative_to(ROOT)),
                "source": item.get("source_url", ""),
                "creator_name": creator,
                "transformative_use": True,
                "rights_status": "NOT_ASSESSED_BY_AUTOMATION",
                "candidate_rank_for_source": rank,
                "start_seconds": row["start_seconds"],
                "end_seconds": row["end_seconds"],
                "audio_energy_dbfs": row["audio_energy_dbfs"],
                "candidate_signal": "AI_SPEECH_AND_AUDIO_REVIEW_SCORE",
                "ai_detector": "faster-whisper tiny.en + time-aligned reaction cues + audio energy",
                "ai_transcription_status": "AVAILABLE",
                **{k: row.get(k) for k in (
                    "ai_highlight_score", "audio_energy_score",
                    "reaction_language_score", "transcript_excerpt",
                    "reaction_cues", "funny_moment_confirmed", "review_required"
                )},
                "moment_type": "AI_CANDIDATE_REQUIRES_CONTEXT_REVIEW",
                "editor_approved": False,
                "human_review_required": True,
                "review_note": "AI cannot determine fair use, copyright status, or whether the moment is funny. Review the complete context and rights before any upload."
            })
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({
        "candidate_count": len(candidates),
        "mode": "USER_SUPPLIED_SHORT_EXCERPTS",
        "max_source_excerpt_seconds": 60,
        "rights_note": "transformative_use is a user-supplied editorial flag, not proof of fair use or permission.",
        "human_review_required": True,
        "candidates": candidates
    }, indent=2, ensure_ascii=False), encoding="utf-8")
    if not candidates:
        raise SystemExit("No candidates found. Check clips, audio, manifest, and attribution names.")
    print(f"Ranked {len(candidates)} moments. All require human review; nothing was uploaded.")


if __name__ == "__main__":
    main()
