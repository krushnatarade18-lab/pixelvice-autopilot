"""AI-assisted highlight scoring for permission-cleared gaming footage.

Uses speech transcription plus audio-energy peaks and reaction-language cues.
Scores are triage signals, not proof that a clip is funny; final context review
and the existing rights/approval gates remain mandatory.
"""
import os
import re

_WHISPER_MODEL = None
WHISPER_MODEL_NAME = "tiny.en"


def _whisper_download_root():
    """Explicit model cache dir (env override) so CI can cache it.

    Defaults to faster-whisper's own cache when unset, so local behaviour
    is unchanged.
    """
    return os.environ.get("WHISPER_MODEL_DIR") or None


def preload_whisper_model():
    """Download/cache the tiny.en model now, outside the daily pipeline.

    Run 48273781318 showed the model load starting mid-run (HF Hub
    unauthenticated warning); pre-downloading it in a cached workflow
    step means a daily run never waits on a model download while the
    60-minute job clock is running. Returns the loaded model.
    """
    from faster_whisper import WhisperModel

    global _WHISPER_MODEL
    if _WHISPER_MODEL is None:
        _WHISPER_MODEL = WhisperModel(
            WHISPER_MODEL_NAME, device="cpu", compute_type="int8",
            download_root=_whisper_download_root())
    return _WHISPER_MODEL

REACTION_TERMS = {
    "laugh": 2.0, "laughing": 2.0, "lmao": 2.5, "lol": 1.2,
    "no way": 2.0, "what": 0.4, "oh my": 1.3, "bro": 0.7,
    "bruh": 1.8, "that's crazy": 1.8, "are you serious": 1.5,
    "i can't": 1.5, "you got": 0.4, "let's go": 1.2,
    "insane": 1.0, "oh god": 1.0, "help": 0.5
}


def score_window(start, end, energy_dbfs, transcript_segments):
    """Combine loudness and time-aligned reaction language into a review score."""
    matched = []
    speech_score = 0.0
    text_parts = []
    for segment in transcript_segments:
        seg_start = float(segment.get("start", 0))
        seg_end = float(segment.get("end", seg_start))
        if seg_end < start or seg_start > end:
            continue
        text = str(segment.get("text", "")).strip()
        if not text:
            continue
        text_parts.append(text)
        lowered = text.lower()
        for phrase, weight in REACTION_TERMS.items():
            if re.search(r"(?<!\w)" + re.escape(phrase) + r"(?!\w)", lowered):
                speech_score += weight
                matched.append(phrase)
    energy_score = max(0.0, min(1.0, (float(energy_dbfs) + 42.0) / 30.0))
    language_score = min(1.0, speech_score / 5.0)
    score = round(100 * (0.45 * energy_score + 0.55 * language_score), 2)
    return {
        "ai_highlight_score": score,
        "audio_energy_score": round(energy_score, 3),
        "reaction_language_score": round(language_score, 3),
        "transcript_excerpt": " ".join(text_parts)[:500],
        "reaction_cues": sorted(set(matched)),
        "funny_moment_confirmed": False,
        "review_required": True
    }


def transcribe_media(path, start, duration):
    """Transcribe only a permission-cleared time range with a small English model."""
    import tempfile
    import subprocess
    from pathlib import Path
    global _WHISPER_MODEL
    from faster_whisper import WhisperModel

    if _WHISPER_MODEL is None:
        _WHISPER_MODEL = WhisperModel(
            WHISPER_MODEL_NAME, device="cpu", compute_type="int8",
            download_root=_whisper_download_root())

    with tempfile.TemporaryDirectory() as td:
        wav_path = Path(td) / "speech.wav"
        subprocess.run([
            "ffmpeg", "-y", "-v", "error", "-ss", str(start), "-t", str(duration),
            "-i", str(path), "-vn", "-ac", "1", "-ar", "16000", str(wav_path)
        ], check=True, capture_output=True)
        segments, _ = _WHISPER_MODEL.transcribe(str(wav_path), vad_filter=True, beam_size=1)
        return [
            {"start": start + float(s.start), "end": start + float(s.end), "text": s.text}
            for s in segments
        ]
