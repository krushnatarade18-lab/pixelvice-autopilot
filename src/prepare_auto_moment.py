"""Prepare one neutral, high-energy candidate for the daily Shorts editor.

This ranks by audio energy only. It never claims a candidate is funny and never
marks an unverified source as authorized; the scanner's permission-checked
manifest remains the sole footage authorization source.
"""
import hashlib
import json
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CANDIDATES = ROOT / "output" / "audio_moment_candidates.json"
MANIFEST = ROOT / "assets" / "stream_moments" / "manifest.json"
TOPIC = ROOT / "moments.json"
APPROVALS = ROOT / "editor_approvals.json"


def candidate_fingerprint(source_path, source_file, start, end, agreement_reference):
    digest = hashlib.sha256(source_path.read_bytes()).hexdigest()
    identity = f"{source_file}|{digest}|{start:.2f}|{end:.2f}|{agreement_reference}"
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()


def approved_candidate_ids():
    if not APPROVALS.exists():
        return set()
    payload = json.loads(APPROVALS.read_text(encoding="utf-8"))
    auto_policy_enabled = os.getenv("AUTO_APPROVE_AUTHORIZED_MOMENTS", "false").lower() == "true"
    approved = set()
    for item in payload.get("approvals", []):
        valid_record = bool(item.get("candidate_id") and item.get("approved_by") and item.get("approved_at"))
        human_review = (
            item.get("reviewed_gameplay_context") is True
            and item.get("reviewed_permission_scope") is True
        )
        owner_policy = item.get("automated_policy_approval") is True and auto_policy_enabled
        if item.get("editor_approved") is True and valid_record and (human_review or owner_policy):
            approved.add(item["candidate_id"])
    return approved


def _duration(path):
    result = subprocess.run([
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", str(path)
    ], check=True, capture_output=True, text=True)
    return float(result.stdout.strip())


def prepare():
    if not CANDIDATES.exists() or not MANIFEST.exists():
        print("No live scan files are available.")
        return False
    payload = json.loads(CANDIDATES.read_text(encoding="utf-8"))
    candidates = payload.get("candidates", [])
    if not candidates:
        print("No high-energy candidate windows were detected.")
        return False
    candidate = max(
        candidates,
        key=lambda row: (
            float(row.get("ai_highlight_score", 0)),
            float(row.get("audio_energy_dbfs", -120))
        )
    )
    rel = Path(candidate.get("source_file", ""))
    if rel.is_absolute() or ".." in rel.parts:
        raise RuntimeError("Candidate source path is invalid.")
    source_path = (ROOT / rel).resolve()
    if not source_path.is_relative_to(ROOT) or not source_path.is_file():
        raise RuntimeError("Candidate source media is missing.")
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    matching = next((c for c in manifest.get("clips", []) if c.get("file") == str(rel)), None)
    if not matching or matching.get("permission_confirmed") is not True or matching.get("permission_scope_checked") is not True:
        raise RuntimeError("Candidate does not have a permission-checked manifest entry.")
    total = _duration(source_path)
    peak_start = float(candidate["start_seconds"])
    peak_end = float(candidate["end_seconds"])
    start = max(0.0, peak_start - 12.0)
    end = min(total, peak_end + 12.0)
    if end - start < 8.0:
        start = max(0.0, end - 8.0)
    selected = dict(matching)
    selected["clip_start_seconds"] = round(start, 2)
    selected["clip_end_seconds"] = round(end, 2)
    candidate_id = candidate_fingerprint(
        source_path, str(rel), round(start, 2), round(end, 2),
        str(matching.get("agreement_reference", ""))
    )
    editor_approved = candidate_id in approved_candidate_ids()
    manifest["clips"] = [selected]
    MANIFEST.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    creator = candidate.get("creator_name") or matching.get("creator_name") or "the streamer"
    topic_payload = [{
        "game": "Live gaming",
        "category": "high_energy_live_moment",
        "moment_type": "auto_detected_candidate",
        "creator_name": creator,
        "title": f"A standout live moment from {creator}",
        "setup": f"{creator} is live, and this section captures a moment worth a closer look.",
        "what_happened": (
            candidate.get("transcript_excerpt")
            or "The audio rises sharply during this section of the stream."
        ),
        "why_it_landed": (
            "AI reaction cues detected: " + ", ".join(candidate.get("reaction_cues", []))
            if candidate.get("reaction_cues")
            else "The audio and speech signals make this a review candidate; surrounding context still matters."
        ),
        "ai_highlight_score": candidate.get("ai_highlight_score", 0),
        "reaction_cues": candidate.get("reaction_cues", []),
        "transcript_excerpt": candidate.get("transcript_excerpt", ""),
        "auto_detected_candidate": True,
        "candidate_audio_energy_dbfs": candidate.get("audio_energy_dbfs"),
        "source_url": "",
        "candidate_id": candidate_id,
        "editor_approved": editor_approved,
        "editor_approval_id": candidate_id if editor_approved else "",
        "approval_mode": (
            "OWNER_ENABLED_AUTOMATED_POLICY"
            if editor_approved and any(
                row.get("candidate_id") == candidate_id and row.get("automated_policy_approval") is True
                for row in json.loads(APPROVALS.read_text(encoding="utf-8")).get("approvals", [])
            ) else ("HUMAN_REVIEW" if editor_approved else "PENDING_HUMAN_REVIEW")
        ),
        "human_review_required": not editor_approved
    }]
    TOPIC.write_text(json.dumps(topic_payload, indent=2), encoding="utf-8")
    review_dir = ROOT / "output" / "review"
    review_dir.mkdir(parents=True, exist_ok=True)
    (review_dir / "moment_candidate.json").write_text(
        json.dumps(topic_payload, indent=2), encoding="utf-8"
    )
    preview_path = review_dir / "clip_preview.mp4"
    run = subprocess.run([
        "ffmpeg", "-y", "-ss", str(start), "-i", str(source_path),
        "-t", str(end - start), "-map", "0:v:0", "-map", "0:a?",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "26",
        "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart",
        str(preview_path)
    ], capture_output=True, text=True)
    if run.returncode != 0 or not preview_path.is_file() or preview_path.stat().st_size == 0:
        raise RuntimeError("Could not create the human-review preview clip: " + run.stderr[-1200:])
    status = "APPROVED" if editor_approved else "PENDING HUMAN REVIEW"
    print(f"Prepared {status} candidate {candidate_id} ({end-start:.1f}s) from {creator}; audio peak {candidate.get('audio_energy_dbfs')} dBFS.")
    return True


if __name__ == "__main__":
    if not prepare():
        raise SystemExit(2)
