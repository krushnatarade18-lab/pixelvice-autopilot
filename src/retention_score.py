"""Retention scoring for candidate moments (ultra rebuild, 16 Dec 2026).

Krishna's mandate: videos viewers cannot swipe. Evidence from our own
channel: 70% stayed-to-watch (1,380 views) vs 50% (36 views). The
difference was hook speed, loudness, brightness and a curiosity title.

This module scores a candidate clip BEFORE render so a tournament of
moments can pick the strongest, instead of first-come-first-served.
Pure measurements via ffmpeg; every probe is bounded and fail-soft
(a failed probe scores neutral, never crashes the run).
"""
import math
import re
import subprocess

HOOK_SECONDS = 2.0


def _run(cmd, timeout=60):
    try:
        return subprocess.run(cmd, capture_output=True, text=True,
                              timeout=timeout)
    except Exception:
        return None


def audio_energy_db(path, start=0.0, seconds=HOOK_SECONDS):
    """Mean volume (dB) of the first seconds — hook loudness proxy."""
    proc = _run(["ffmpeg", "-hide_banner", "-ss", str(start), "-t",
                 str(seconds), "-i", str(path), "-af", "volumedetect",
                 "-f", "null", "-"])
    if proc is None:
        return None
    m = re.search(r"mean_volume:\s*(-?[\d.]+) dB", proc.stderr or "")
    return float(m.group(1)) if m else None


def frame_brightness(path, at=1.0):
    """Mean luma 0-255 of one frame via signalstats."""
    proc = _run(["ffmpeg", "-hide_banner", "-ss", str(at), "-i", str(path),
                 "-frames:v", "1", "-vf",
                 "signalstats,metadata=print:key=lavfi.signalstats.YAVG",
                 "-f", "null", "-"])
    if proc is None:
        return None
    m = re.search(r"YAVG=([\d.]+)", proc.stderr or "")
    return float(m.group(1)) if m else None


def title_hook_score(title):
    """0-20: GTA 6 / number / curiosity gap a USA viewer grasps at once."""
    t = (title or "").lower()
    score = 0
    if "gta 6" in t or "gta vi" in t or "grand theft auto" in t:
        score += 8
    if re.search(r"\d", t):
        score += 4
    if any(w in t for w in ("insane", "crazy", "never", "first", "secret",
                            "broke", "destroyed", "instantly", "regret",
                            "wrong", "fail", "impossible", "shocked")):
        score += 5
    if "?" in t or "!" in t:
        score += 3
    return min(score, 20)


def duration_score(seconds):
    """0-15: 25-45s sweet spot for a single payoff Short."""
    if seconds is None:
        return 7
    if 18 <= seconds <= 34:
        return 15
    if 12 <= seconds < 18 or 34 < seconds <= 45:
        return 10
    if 12 <= seconds < 18 or 60 < seconds <= 90:
        return 5
    return 2


def score_moment(clip_path, title="", moment_score=None, duration=None):
    """Total 0-100 retention score with a breakdown for the log."""
    parts = {}
    # Hook energy 0-30: -30dB mean or quieter = weak, -14dB = strong.
    hook_db = audio_energy_db(clip_path)
    if hook_db is None:
        parts["hook"] = 15
    else:
        parts["hook"] = max(0, min(30, (hook_db + 32) / 18 * 30))
    # Payoff contrast 0-15: later audio louder than hook = escalation.
    if duration and duration > 8:
        late_db = audio_energy_db(clip_path, start=max(0, duration - 6),
                                  seconds=5)
    else:
        late_db = None
    if hook_db is None or late_db is None:
        parts["payoff"] = 7
    else:
        parts["payoff"] = max(0, min(15, 7 + (late_db - hook_db) * 1.5))
    # Brightness 0-20: YAVG 60-140 healthy, dark footage punished hard.
    yavg = frame_brightness(clip_path)
    if yavg is None:
        parts["brightness"] = 10
    elif yavg < 35:
        parts["brightness"] = 0
    elif yavg < 50:
        parts["brightness"] = 8
    elif yavg <= 160:
        parts["brightness"] = 20
    else:
        parts["brightness"] = 12
    parts["title"] = title_hook_score(title)
    parts["duration"] = duration_score(duration)
    # Detector confidence 0-20 scaled from Gemini/local score if present.
    if moment_score is None:
        parts["detector"] = 10
    else:
        parts["detector"] = max(0, min(20, float(moment_score) / 100 * 20))
    # Rescale: parts max 30+15+20+20+15+20 = 120 -> 0-100.
    total = sum(parts.values()) / 120 * 100
    return round(total, 1), {k: round(v, 1) for k, v in parts.items()}
