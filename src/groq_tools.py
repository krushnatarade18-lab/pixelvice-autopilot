"""Groq free tools for PixelVice (Krishna, 12 Dec 2026).

Two free upgrades, both fail-soft (no key / any error -> None, the
existing local path runs):
1. Whisper-large-v3-turbo transcription via Groq — far more accurate
   captions than the local tiny model, with segment timestamps.
2. A fast LLM writes the Shorts title (bold claim + number, reference
   style) from what Gemini saw in the moment.

The key comes only from GROQ_API_KEY (GitHub Actions secret) and is
never printed.
"""
import json
import os
import subprocess
import tempfile
import urllib.error
import urllib.request
import uuid
from pathlib import Path

API_BASE = "https://api.groq.com/openai/v1"
WHISPER_MODEL = os.getenv("GROQ_WHISPER_MODEL", "whisper-large-v3-turbo")
TITLE_MODEL = os.getenv("GROQ_TITLE_MODEL", "llama-3.3-70b-versatile")
TIMEOUT_SECONDS = 180


def _key():
    return os.getenv("GROQ_API_KEY", "").strip()


def transcribe_with_groq(path, start, duration):
    """Segments [{start,end,text}] in source time, or None."""
    key = _key()
    if not key:
        return None
    with tempfile.TemporaryDirectory() as tmp:
        wav = Path(tmp) / "clip.wav"
        result = subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-ss", str(start),
             "-t", str(duration), "-i", str(path),
             "-vn", "-ac", "1", "-ar", "16000", str(wav)],
            capture_output=True, timeout=300)
        if result.returncode != 0 or not wav.exists():
            print("Groq transcription: audio extract failed", flush=True)
            return None
        boundary = uuid.uuid4().hex
        body = b""
        for name, value in (("model", WHISPER_MODEL),
                            ("response_format", "verbose_json"),
                            ("language", "en")):
            body += (f"--{boundary}\r\nContent-Disposition: form-data; "
                     f'name="{name}"\r\n\r\n{value}\r\n').encode()
        body += (f"--{boundary}\r\nContent-Disposition: form-data; "
                 f'name="file"; filename="clip.wav"\r\n'
                 "Content-Type: audio/wav\r\n\r\n").encode()
        body += wav.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
    request = urllib.request.Request(
        f"{API_BASE}/audio/transcriptions", data=body, method="POST",
        headers={"Authorization": f"Bearer {key}",
                 "Content-Type": f"multipart/form-data; boundary={boundary}"})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as resp:
            payload = json.loads(resp.read().decode())
    except Exception as exc:
        print(f"Groq transcription failed: {type(exc).__name__}", flush=True)
        return None
    segments = [
        {"start": start + float(seg["start"]),
         "end": start + float(seg["end"]),
         "text": str(seg.get("text", ""))}
        for seg in payload.get("segments", [])
        if str(seg.get("text", "")).strip()
    ]
    if segments:
        print(f"Groq Whisper transcribed {len(segments)} segments.", flush=True)
    return segments or None


def groq_title(creator, game, reason, hook, excerpt):
    """One reference-style Shorts title, or None."""
    key = _key()
    if not key:
        return None
    prompt = (
        "Write ONE YouTube Shorts title for a gaming clip. Style: bold "
        "claim, specific, curiosity, under 60 characters, no clickbait "
        "lies, no hashtags, no emojis. Examples: 'I ranked up 1593% in "
        "ONE GAME', 'He screamed so loud the mic broke'.\n"
        f"Creator: {creator}\nGame: {game}\nWhat happens: {reason}\n"
        f"Creator's first excited words: {hook}\n"
        f"Transcript excerpt: {excerpt[:300]}\n"
        "Reply with ONLY the title text."
    )
    body = json.dumps({
        "model": TITLE_MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.7,
        "max_tokens": 40,
    }).encode()
    request = urllib.request.Request(
        f"{API_BASE}/chat/completions", data=body, method="POST",
        headers={"Authorization": f"Bearer {key}",
                 "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=60) as resp:
            payload = json.loads(resp.read().decode())
        title = payload["choices"][0]["message"]["content"].strip()
    except Exception as exc:
        print(f"Groq title failed: {type(exc).__name__}", flush=True)
        return None
    title = title.strip('"').splitlines()[0].strip() if title else ""
    if 10 <= len(title) <= 90:
        print(f"Groq title: {title}", flush=True)
        return title
    return None
