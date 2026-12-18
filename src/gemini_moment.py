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
# Run #87: 3.6-flash 404 on this key, 2.5-flash 429, 2.0-flash shut
# down - the whole list failed. Wider current Flash/Lite ladder so
# one model's 404/quota moves to the next instead of killing titles.
DEFAULT_MODELS = ("gemini-3.6-flash", "gemini-3.5-flash-lite",
                  "gemini-3.1-flash-lite", "gemini-2.5-flash",
                  "gemini-2.5-flash-lite")
MIN_SCORE = 60.0
MIN_SECONDS = 15.0
MAX_SECONDS = 60.0  # Krishna 18 Dec: best ~1 min funny part, ideal 18-35s
TIMEOUT_SECONDS = 600
# Next-level scan (Krishna, 18 Dec 2026): creators post 20-30 min
# videos and multi-hour live streams; analysing only the first
# 30 minutes missed the best moment later in the video. Scan in
# 30-minute windows, up to 2 hours, and ask for the TOP 3 moments
# in every window so moments compete inside one video too.
# A full multi-hour video in ONE call timed out on the 12 Dec 2026
# CaseOh test, hence windows. Env can shrink the scan if quota bites.
ANALYSIS_END_SECONDS = 1800
WINDOW_SECONDS = 1800
MAX_SCAN_SECONDS = 7200
MOMENTS_PER_WINDOW = 3

PROMPT = """Watch this part of a gaming video (screen and audio) and find
the TOP 3 moments for a YouTube Short, ranked best first: the funniest,
most unexpected, or most emotional reaction parts where viewers would
stop and watch - the creator laughing, shouting, shocked, or something
surprising happening in the game. Ignore menus, pause screens, character
creation, shopping, waiting, walking around with nothing happening, and
calm talking. HARD RULES: the first 3 seconds must already show real
gameplay with the reaction starting (never a menu, pause screen, or
setup talk), gameplay must be visible for the majority of the moment,
and a rant with little gameplay scores below 60 however loud it is.
Start each moment at the payoff hook: at most 2 seconds before the
reaction/excited words begin, never during the boring build-up.

This segment covers {window_start:.0f}s to {window_end:.0f}s of the full
video. Timestamps MUST be absolute seconds from the start of the FULL
video (so between {window_start:.0f} and {window_end:.0f}).

Reply with ONLY a JSON array of up to 3 objects, no other text:
[{{"start_seconds": <number>, "end_seconds": <number>, "score": <0-100>,
 "hook_score": <0-100, how hard the first 2 seconds grab>,
 "payoff_score": <0-100, how funny/shocking the payoff is>,
 "reason": "<one short sentence: what happens and why it is funny>",
 "hook": "<the creator's exact first excited words in this moment>"}}]

Rules: each moment is one continuous part, ideally 18 to 35 seconds,
never over 60, ending right after the payoff. Moments must not overlap.
Score honestly: 90+ only for a genuinely hilarious or shocking moment,
below 60 if nothing is really funny. Return fewer than 3 (even an empty
array) rather than padding with weak moments."""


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
    try:
        hook_score = float(data.get("hook_score", score))
        payoff_score = float(data.get("payoff_score", score))
    except (TypeError, ValueError):
        hook_score = payoff_score = score
    # Hook is king (48% stayed lesson): a weak first 2 seconds cannot
    # be rescued by a good payoff viewers never reach.
    combined = round(0.45 * score + 0.35 * hook_score + 0.20 * payoff_score, 2)
    if hook_score < 55:
        return None
    return {
        "clip_start_seconds": round(start, 2),
        "clip_end_seconds": round(end, 2),
        "score": combined,
        "gemini_score": score,
        "hook_score": hook_score,
        "payoff_score": payoff_score,
        "reason": str(data.get("reason", "")).strip()[:300],
        "hook": str(data.get("hook", "")).strip()[:200],
    }


def _ask_gemini(video_id, api_key, window_start=0.0, window_end=None):
    """One generateContent call per model until one answers. Text or None."""
    url = f"https://www.youtube.com/watch?v={video_id}"
    if window_end is None:
        window_end = window_start + ANALYSIS_END_SECONDS
    body = json.dumps({
        "contents": [{
            "parts": [
                {"fileData": {"fileUri": url},
                 "videoMetadata": {
                     "startOffset": f"{int(window_start)}s",
                     "endOffset": f"{int(window_end)}s",
                 }},
                {"text": PROMPT.format(window_start=window_start,
                                        window_end=window_end)},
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
                    break  # quota/busy is per-model: try the next one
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
        print(f"Gemini title {model}: unusable answer, next model",
              flush=True)
    return None


def scan_windows(total_seconds=None):
    """30-minute windows covering up to 2 hours of the source.

    A 20-30 min video is one window; a 2-hour live stream is four.
    GEMINI_MAX_WINDOWS can shrink this if free-tier quota bites.
    """
    total = float(total_seconds or WINDOW_SECONDS)
    limit = min(total, float(MAX_SCAN_SECONDS))
    try:
        max_windows = max(1, int(os.getenv("GEMINI_MAX_WINDOWS", "4")))
    except ValueError:
        max_windows = 4
    windows = []
    start = 0.0
    while start < limit and len(windows) < max_windows:
        windows.append((start, min(start + WINDOW_SECONDS, total)))
        start += WINDOW_SECONDS
    return windows or [(0.0, WINDOW_SECONDS)]


def parse_moments(text, total_seconds=None, window_start=0.0, window_end=None):
    """Parse Gemini's JSON array into validated moments, best first."""
    if not text:
        return []
    match = re.search(r"\[.*\]", text, re.DOTALL)
    items = None
    if match:
        try:
            items = json.loads(match.group(0))
        except ValueError:
            items = None
    if not isinstance(items, list):
        single = parse_moment(text, total_seconds)
        return [single] if single else []
    moments = []
    for item in items[:MOMENTS_PER_WINDOW]:
        if not isinstance(item, dict):
            continue
        try:
            start = float(item.get("start_seconds"))
        except (TypeError, ValueError):
            continue
        # Gemini sometimes answers relative to the segment despite the
        # prompt: a start before the window that lands inside it after
        # adding the offset is read as relative.
        if window_start and start < window_start:
            shifted = dict(item)
            shifted["start_seconds"] = start + window_start
            try:
                shifted["end_seconds"] = float(item.get("end_seconds")) + window_start
            except (TypeError, ValueError):
                continue
            item = shifted
        moment = parse_moment(json.dumps(item), total_seconds)
        if moment:
            moments.append(moment)
    # Drop overlaps, keep the stronger score.
    moments.sort(key=lambda m: m["score"], reverse=True)
    kept = []
    for moment in moments:
        if any(moment["clip_start_seconds"] < k["clip_end_seconds"]
               and k["clip_start_seconds"] < moment["clip_end_seconds"]
               for k in kept):
            continue
        kept.append(moment)
    return kept


def detect_gemini_moments(video_id, total_seconds=None):
    """Top moments across the WHOLE video (windowed), best first.

    Fail-soft: no key / errors return [] and the caller falls back to
    the local detector. Windows after the first are skipped when an
    earlier window already produced a 90+ moment, saving quota/time.
    """
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key or not video_id:
        print("Gemini skipped: no GEMINI_API_KEY set.", flush=True)
        return []
    windows = scan_windows(total_seconds)
    print(f"Asking Gemini to scan {video_id} in {len(windows)} window(s) "
          f"covering up to {windows[-1][1]:.0f}s for the top moments...",
          flush=True)
    found = []
    for window_start, window_end in windows:
        text = _ask_gemini(video_id, api_key, window_start, window_end)
        moments = parse_moments(text, total_seconds, window_start, window_end)
        for moment in moments:
            print(f"Gemini candidate {moment['clip_start_seconds']:.0f}-"
                  f"{moment['clip_end_seconds']:.0f}s score "
                  f"{moment['score']:.0f} hook {moment['hook_score']:.0f}: "
                  f"{moment['reason']}", flush=True)
        found.extend(moments)
        if found and max(m["score"] for m in found) >= 90:
            print("Gemini found a 90+ moment; skipping later windows.",
                  flush=True)
            break
    found.sort(key=lambda m: m["score"], reverse=True)
    kept = []
    for moment in found:
        if any(moment["clip_start_seconds"] < k["clip_end_seconds"]
               and k["clip_start_seconds"] < moment["clip_end_seconds"]
               for k in kept):
            continue
        kept.append(moment)
    return kept[:6]


def detect_gemini_moment(video_id, total_seconds=None):
    """Best funny moment per Gemini, or None (caller falls back)."""
    moments = detect_gemini_moments(video_id, total_seconds)
    return moments[0] if moments else None


def gemini_thumbnail_hook(creator, game, reason, hook, title=""):
    """Gemini-designed thumbnail text: max 3 huge words + emotion.

    Returns {"text": "HE SCREAMED!", "emotion": "shocked"} or None.
    Text only - the frame itself stays the creator's real frame, so
    the thumbnail never lies about what happens.
    """
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        return None
    prompt = (
        "Design the TEXT for a YouTube Shorts thumbnail (vertical, huge "
        "letters, read in half a second on a phone). Reply ONLY JSON: "
        '{"text": "<MAX 3 words, uppercase, curiosity, honest>", '
        '"emotion": "<one word: shocked|laughing|angry|scared|excited>"}. '
        "Examples: {\"text\": \"HE SCREAMED!\", \"emotion\": \"shocked\"}. "
        "No clickbait lies: the words must match what happens.\n"
        f"Creator: {creator}\nGame: {game}\nWhat happens: {reason}\n"
        f"Creator's first excited words: {hook}\nTitle: {title}\n")
    body = json.dumps({
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.6},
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
            text = "".join(str(p.get("text", "")) for p in parts)
            match = re.search(r"\{.*\}", text, re.DOTALL)
            data = json.loads(match.group(0)) if match else {}
        except Exception as exc:
            print(f"Gemini thumbnail {model} failed: {type(exc).__name__}",
                  flush=True)
            continue
        words = str(data.get("text", "")).upper().split()[:3]
        if not words:
            continue
        result = {"text": " ".join(words)[:32],
                  "emotion": str(data.get("emotion", "")).strip().lower()[:20]}
        print(f"Gemini thumbnail text: {result['text']}", flush=True)
        return result
    return None
