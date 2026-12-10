"""Find high-energy review windows inside explicitly authorized local clips.

Audio energy is only a review signal; it cannot determine whether a moment is funny.
No network downloads are performed and no candidate is auto-approved.
"""
import json
import math
import struct
import subprocess
import tempfile
import wave
from pathlib import Path

try:
    from src.funny_moment_ai import score_window, transcribe_media, viral_score
except ModuleNotFoundError:  # Direct execution: python src/analyze_authorized_clips.py
    from funny_moment_ai import score_window, transcribe_media, viral_score

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "output" / "audio_moment_candidates.json"
MANIFESTS = [
    ROOT / "assets" / "stream_moments" / "manifest.json",
    ROOT / "assets" / "gameplay" / "manifest.json",
]
SAMPLE_RATE = 8000
WINDOW_SECONDS = 2.0
HOP_SECONDS = 1.0


def authorized_entries():
    existing = [p for p in MANIFESTS if p.exists()]
    if not existing:
        return []
    required = {"editing", "commentary", "monetized_youtube"}
    result = []
    for manifest_path in existing:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        for item in data.get("clips", []):
            if item.get("permission_confirmed") is not True or item.get("permission_scope_checked") is not True:
                continue
            if not item.get("source") or not item.get("license") or not item.get("agreement_reference"):
                continue
            if not required.issubset(set(item.get("permitted_uses", []))) or "YouTube" not in item.get("platforms", []):
                continue
            rel = Path(item.get("file", ""))
            if rel.is_absolute() or ".." in rel.parts:
                continue
            path = (ROOT / rel).resolve()
            if not path.is_relative_to(ROOT) or not path.is_file() or path.suffix.lower() not in {".mp4", ".mov", ".mkv", ".webm"}:
                continue
            try:
                start, end = float(item["clip_start_seconds"]), float(item["clip_end_seconds"])
            except (KeyError, TypeError, ValueError):
                continue
            if start < 0 or end <= start:
                continue
            result.append({**item, "_path": path, "_start": start, "_end": end})
    return result

def _rms_samples(samples):
    if not samples:
        return 0.0
    return math.sqrt(sum(float(x) * x for x in samples) / len(samples))


def analyze_clip(entry):
    """Return every two-second window so transcript cues can influence ranking."""
    command = [
        "ffmpeg", "-v", "error", "-ss", str(entry["_start"]),
        "-t", str(entry["_end"] - entry["_start"]), "-i", str(entry["_path"]),
        "-vn", "-ac", "1", "-ar", str(SAMPLE_RATE), "-f", "s16le", "-"
    ]
    proc = subprocess.run(command, check=True, capture_output=True)
    raw = proc.stdout
    usable = len(raw) - (len(raw) % 2)
    samples = struct.unpack("<" + "h" * (usable // 2), raw[:usable])
    window = int(WINDOW_SECONDS * SAMPLE_RATE)
    hop = int(HOP_SECONDS * SAMPLE_RATE)
    rows = []
    for offset in range(0, max(0, len(samples) - window + 1), hop):
        rms = _rms_samples(samples[offset:offset + window])
        dbfs = 20 * math.log10(max(rms / 32768.0, 1e-8))
        rows.append({
            "start_seconds": round(entry["_start"] + offset / SAMPLE_RATE, 2),
            "end_seconds": round(entry["_start"] + (offset + window) / SAMPLE_RATE, 2),
            "audio_energy_dbfs": round(dbfs, 2),
        })
    return rows


def natural_moment_window(windows, transcript, peak, min_seconds=25.0, max_seconds=180.0, source_score=None):
    """Clip window that follows the funny part's natural length (Krishna, 10 Dec 2026).

    No fixed 60 s rule: if the funny part is 65 s, take 65 s; if it is
    shorter, that is fine too (Shorts run up to 3 min). Starting from the
    peak window, expand left and right while the neighbouring 2 s window
    still scores at least half the peak's viral score — the reaction is
    still going. Clamp the result to [min_seconds, max_seconds] around
    the peak centre. Returns (start_seconds, end_seconds), rounded, or
    None when there are no windows to expand from.
    """
    if not windows:
        return None
    scored = []
    for window in windows:
        signals = score_window(
            window["start_seconds"], window["end_seconds"],
            window["audio_energy_dbfs"], transcript)
        viral = viral_score(
            signals,
            float(window["end_seconds"]) - float(window["start_seconds"]),
            source_score=source_score)
        scored.append({**window, **signals, **viral})
    scored.sort(key=lambda row: float(row["start_seconds"]))
    peak_start = float(peak["start_seconds"])
    peak_end = float(peak["end_seconds"])
    peak_idx = None
    peak_score = 0.0
    for i, row in enumerate(scored):
        if float(row["start_seconds"]) == peak_start and float(row["end_seconds"]) == peak_end:
            peak_idx = i
            peak_score = float(row.get("viral_score", 0))
            break
    if peak_idx is None or peak_score <= 0:
        return (round(peak_start, 2), round(peak_end, 2))
    threshold = 0.5 * peak_score
    start = peak_start
    end = peak_end
    # Grow one window to the left and one to the right per round, so the
    # window stays centred on the peak instead of running away to one side.
    li = peak_idx - 1
    ri = peak_idx + 1
    while True:
        grew = False
        if (li >= 0 and float(scored[li].get("viral_score", 0)) >= threshold
                and (end - float(scored[li]["start_seconds"])) <= max_seconds):
            start = float(scored[li]["start_seconds"])
            li -= 1
            grew = True
        if (ri < len(scored) and float(scored[ri].get("viral_score", 0)) >= threshold
                and (float(scored[ri]["end_seconds"]) - start) <= max_seconds):
            end = float(scored[ri]["end_seconds"])
            ri += 1
            grew = True
        if not grew:
            break
    if end - start < min_seconds:
        centre = (peak_start + peak_end) / 2
        start = centre - min_seconds / 2
        end = centre + min_seconds / 2
    if end - start > max_seconds:
        centre = (peak_start + peak_end) / 2
        start = centre - max_seconds / 2
        end = centre + max_seconds / 2
    return (round(start, 2), round(end, 2))


def rank_review_windows(windows, transcript, top_n=8, source_score=None):
    """Score all windows with transcript + audio, then keep distinct top candidates.

    Sorted by viral_score (highlight + speech density + reaction density
    + source heat) so the moment with the highest viral potential comes
    first — not just the loudest window.
    """
    scored = []
    for window in windows:
        signals = score_window(
            window["start_seconds"], window["end_seconds"],
            window["audio_energy_dbfs"], transcript
        )
        viral = viral_score(
            signals,
            float(window["end_seconds"]) - float(window["start_seconds"]),
            source_score=source_score)
        scored.append({**window, **signals, **viral})
    scored.sort(
        key=lambda row: (
            float(row.get("viral_score", 0)),
            float(row.get("ai_highlight_score", 0)),
            float(row.get("audio_energy_dbfs", -120))
        ),
        reverse=True
    )
    selected = []
    for row in scored:
        if all(
            abs(float(row["start_seconds"]) - float(prior["start_seconds"])) >= WINDOW_SECONDS
            for prior in selected
        ):
            selected.append(row)
        if len(selected) >= max(1, int(top_n)):
            break
    return selected


def main():
    candidates = []
    for entry in authorized_entries():
        try:
            windows = analyze_clip(entry)
        except (subprocess.CalledProcessError, OSError) as exc:
            print(f"Could not analyze {entry['_path'].name}: {exc}")
            continue
        try:
            transcript = transcribe_media(
                entry["_path"], entry["_start"], entry["_end"] - entry["_start"]
            )
            ai_status = "WHISPER_TINY_EN_TRANSCRIPT_AVAILABLE"
        except Exception as exc:
            transcript = []
            ai_status = f"TRANSCRIPTION_UNAVAILABLE: {type(exc).__name__}"
            print(f"AI transcription unavailable for {entry['_path'].name}: {exc}")

        ranked_windows = rank_review_windows(windows, transcript)
        for rank, window in enumerate(ranked_windows, 1):
            ai_result = {
                key: window[key] for key in (
                    "ai_highlight_score", "audio_energy_score",
                    "reaction_language_score", "transcript_excerpt", "reaction_cues",
                    "funny_moment_confirmed", "review_required"
                )
            }
            candidates.append({
                "source_file": str(entry["_path"].relative_to(ROOT)),
                "source": entry.get("source", ""),
                "creator_name": entry.get("creator_name", ""),
                "agreement_reference": entry.get("agreement_reference", ""),
                "permission_status": "MANIFEST_PERMISSION_SCOPE_CONFIRMED",
                "permission_scope_checked": True,
                "candidate_rank_for_source": rank,
                "start_seconds": window["start_seconds"],
                "end_seconds": window["end_seconds"],
                "audio_energy_dbfs": window["audio_energy_dbfs"],
                "candidate_signal": "AI_SPEECH_AND_AUDIO_REVIEW_SCORE",
                "ai_detector": "faster-whisper tiny.en + time-aligned reaction-language and audio-energy scoring",
                "ai_transcription_status": ai_status,
                **ai_result,
                "moment_type": "AI_CANDIDATE_REQUIRES_CONTEXT_REVIEW",
                "editor_approved": False,
                "review_note": "AI scores speech cues and audio energy only. It does not understand the full visual joke or certify humour; inspect context before approval."
            })
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({
        "candidate_count": len(candidates),
        "method": "All 2-second windows are transcribed with faster-whisper tiny.en, then ranked by time-aligned reaction-language cues plus audio energy; overlapping top windows are suppressed.",
        "limitations": "This is AI-assisted highlight triage, not reliable humour understanding. It may miss visual jokes, sarcasm, language nuance, and context. It never grants reuse rights or auto-approves clips; human review remains mandatory.",
        "candidates": candidates
    }, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Wrote {len(candidates)} review candidates to {OUT}")
    if not candidates:
        raise RuntimeError(
            "No audio-energy candidates were found in authorized captures. "
            "The scan will not be marked successful or used by the daily editor."
        )


if __name__ == "__main__":
    main()
