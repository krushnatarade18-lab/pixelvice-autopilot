"""Gemini funny-moment detector (Krishna, 12 Dec 2026).

Krishna's point was right: in 2026 an AI can actually WATCH a video.
The old detector only measured audio energy + transcript words, so it
picked boring menu/gun-store scenes. Google Gemini watches the screen
and hears the audio of a public YouTube video directly and returns the
funniest / most unexpected moment with timestamps. The free tier
(8 hours of YouTube video per day) is far more than one daily Short
needs.

Contract: fail-soft. No API key, any HTTP error, an unparsable answer
or a weak moment all return None and the caller falls back to the
existing detector. The key comes only from the GEMINI_API_KEY
environment variable (a GitHub Actions secret) and is never printed.
"""
import json
import os
import re
import time
import urllib.error
import urllib.request

API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
# New keys may not have the 2.5 family; try current Flash first, then
# fall back. GEMINI_MODEL overrides the whole list.
DEFAULT_MODELS = ("gemini-3.6-flash", "gemini-2.5-flash", "gemini-2.0-flash")
MIN_SCORE = 60.0
MIN_SECONDS = 15.0
MAX_SECONDS = 180.0
TIMEOUT_SECONDS = 600
# Only the first 30 minutes are analysed (same window as the local
# detector): a full multi-hour video made Gemini time out on the
# 12 Dec 2026 CaseOh test.
ANALYSIS_END_SECONDS = 1800

PROMPT = """Watch this gaming video (screen and audio) and find the single
best moment for a YouTube Short: the funniest, most unexpected, or most
emotional reaction part where viewers would stop and watch — the creator
laughing, shouting, shocked, or something surprising happening in the game.
Ignore menus, pause screens, character creation, shopping, waiting,
walking around with nothing happening, and calm talking. HARD RULES:
the first 3 seconds must already show real gameplay with the reaction
starting (never a menu, pause screen, or setup talk), gameplay must be
visible for the majority of the moment, and a rant with little gameplay
scores below 60 however loud it is.

Reply with ONLY a JSON object, no other text:
{"start_seconds": <number>, "end_seconds": <number>, "score": <0-100>,
 "reason": "<one short sentence: what happens and why it is funny>",
 "hook": "<the creator's exact first excited words in this moment>"}

Rules: the moment must be one continuous part, 20 to 90 seconds, starting
at most 2 seconds before the reaction so the hook lands in the first 3 seconds, ending
right after the payoff. Score honestly: 90+ only for a genuinely hilarious
or shocking moment, below 60 if nothing is really funny."""


def _models():
    override = os.getenv("GEMINI_MODEL", "").strip()
    return (override,) if override else DEFAULT_MODELS


def parse_moment(text, total_seconds=None):
    """Parse Gemini's JSON answer into a validated moment, or None."""
    if not text:
        return None
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if not match:
        return None
    try:
        data = json.loads(match.group(0))
        start = float(data["start_seconds"])
        end = float(data["end_seconds"])
        score = float(data.get("score", 0))
    except (ValueError, KeyError, TypeError):
        return None
    if start < 0 or end <= start:
        return None
    if total_seconds:
        start = min(start, max(0.0, total_seconds - MIN_SECONDS))
        end = min(end, total_seconds)
    length = end - start
    if length < MIN_SECONDS:
        end = start + MIN_SECONDS
        if total_seconds:
            end = min(end, total_seconds)
            start = max(0.0, end - MIN_SECONDS)
    if end - start > MAX_SECONDS:
        end = start + MAX_SECONDS
    if end - start < MIN_SECONDS or score < MIN_SCORE:
        return None
    return {
        "clip_start_seconds": round(start, 2),
        "clip_end_seconds": round(end, 2),
        "score": score,
        "reason": str(data.get("reason", "")).strip()[:300],
        "hook": str(data.get("hook", "")).strip()[:200],
    }


def _ask_gemini(video_id, api_key):
    """One generateContent call per model until one answers. Text or None."""
    url = f"https://www.youtube.com/watch?v={video_id}"
    body = json.dumps({
        "contents": [{
            "parts": [
                {"fileData": {"fileUri": url},
                 "videoMetadata": {
                     "startOffset": "0s",
                     "endOffset": f"{ANALYSIS_END_SECONDS}s",
                 }},
                {"text": PROMPT},
            ]
        }],
        "generationConfig": {"temperature": 0.2},
    }).encode()
    for model in _models():
        request = urllib.request.Request(
            f"{API_BASE}/{model}:generateContent",
            data=body,
            headers={
                "Content-Type": "application/json",
                "x-goog-api-key": api_key,
            },
            method="POST",
        )
        payload = None
        for attempt in (1, 2):
            try:
                with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as resp:
                    payload = json.loads(resp.read().decode())
                break
            except urllib.error.HTTPError as exc:
                # 404 = model not available on this key; try the next one.
                # 429/503 = busy/quota blip; wait and retry, then next model.
                print(f"Gemini {model}: HTTP {exc.code}", flush=True)
                if exc.code == 404:
                    break
                if exc.code in (429, 503):
                    if attempt == 1:
                        time.sleep(30)
                        continue
                    break
                return None
            except Exception as exc:
                print(f"Gemini {model} attempt {attempt} failed: "
                      f"{type(exc).__name__}", flush=True)
                if attempt == 2:
                    return None
        if payload is None:
            continue
        try:
            parts = payload["candidates"][0]["content"]["parts"]
            return "".join(str(part.get("text", "")) for part in parts)
        except (KeyError, IndexError, TypeError):
            print(f"Gemini {model}: unreadable answer", flush=True)
            return None
    return None


def gemini_title(creator, game, reason, hook, excerpt):
    """Reference-style Shorts title from Gemini (Groq signup was
    blocked 12 Dec 2026; same free key, text-only call). None on fail."""
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        return None
    prompt = (
        "Write ONE YouTube Shorts title for a gaming clip. Style: bold "
        "claim, specific, curiosity, under 60 characters, MUST contain a "
        "number, the game name, or a curiosity word (impossible, "
        "insane, screamed, broke). No clickbait lies, no hashtags, no "
        "emojis. Examples: 'I ranked up 1593% in ONE GAME', 'He "
        "screamed so loud the mic broke in GTA 6'.\n"
        f"Creator: {creator}\nGame: {game}\nWhat happens: {reason}\n"
        f"Creator's first excited words: {hook}\n"
        f"Transcript excerpt: {excerpt[:300]}\n"
        "Reply with ONLY the title text."
    )
    body = json.dumps({
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.7},
    }).encode()
    for model in _models():
        request = urllib.request.Request(
            f"{API_BASE}/{model}:generateContent", data=body, method="POST",
            headers={"Content-Type": "application/json",
                     "x-goog-api-key": api_key})
        try:
            with urllib.request.urlopen(request, timeout=60) as resp:
                payload = json.loads(resp.read().decode())
            parts = payload["candidates"][0]["content"]["parts"]
            title = "".join(str(p.get("text", "")) for p in parts).strip()
        except Exception as exc:
            print(f"Gemini title {model} failed: {type(exc).__name__}",
                  flush=True)
            continue
        title = title.strip('"').splitlines()[0].strip() if title else ""
        if 10 <= len(title) <= 90:
            print(f"Gemini title: {title}", flush=True)
            return title
        return None
    return None


def detect_gemini_moment(video_id, total_seconds=None):
    """Best funny moment per Gemini, or None (caller falls back)."""
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key or not video_id:
        print("Gemini skipped: no GEMINI_API_KEY set.", flush=True)
        return None
    print(f"Asking Gemini to watch {video_id} and find the funniest moment...",
          flush=True)
    moment = parse_moment(_ask_gemini(video_id, api_key), total_seconds)
    if moment is None:
        print("Gemini found no strong funny moment; using the local detector.",
              flush=True)
        return None
    print(f"Gemini moment {moment['clip_start_seconds']:.0f}-"
          f"{moment['clip_end_seconds']:.0f}s score {moment['score']:.0f}: "
          f"{moment['reason']}", flush=True)
    return moment
