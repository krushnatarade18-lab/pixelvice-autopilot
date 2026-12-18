"""Retention scoring for candidate moments (ultra rebuild 16 Dec 2026,
recalibrated 17 Dec after lkPQ_Hgraa0).

Evidence: tournament winner scored 83.1 yet stayed-to-watch was 48%
(300+ views in 1h) vs channel best 70% (1,380 views). The old hook
score was only MEAN volume of the first 2s — loud setup chatter,
menu music or steady talking scored like a real hook. Brightness and
title gave easy points. So the winner looked strong on paper while
viewers swiped in the first seconds.

Recalibration: the first 2 seconds now dominate (45/100) and are
measured four ways — how fast sound starts (onset), how loud the
peak is, how much the picture MOVES, and peak-vs-mean contrast
(a burst, not steady setup noise). A slow onset or a near-static
opening hard-caps the total: no title/brightness points can rescue
a hook viewers swipe past. Brightness/title weights halved.
Ideal length tightened to 15-28s (21s winner still fit; length was
not the failure — the opening was).

Pure ffmpeg probes, bounded, fail-soft: a failed probe scores a
below-neutral 40% of its part, never crashes the run.
"""
import re
import subprocess

HOOK_SECONDS = 2.0


def _run(cmd, timeout=60):
    try:
        return subprocess.run(cmd, capture_output=True, text=True,
                              timeout=timeout)
    except Exception:
        return None


def audio_levels_db(path, start=0.0, seconds=HOOK_SECONDS):
    """(mean_db, max_db) of a window via volumedetect, or (None, None)."""
    proc = _run(["ffmpeg", "-hide_banner", "-ss", str(start), "-t",
                 str(seconds), "-i", str(path), "-af", "volumedetect",
                 "-f", "null", "-"])
    if proc is None:
        return None, None
    err = proc.stderr or ""
    mean = re.search(r"mean_volume:\s*(-?[\d.]+) dB", err)
    peak = re.search(r"max_volume:\s*(-?[\d.]+) dB", err)
    return (float(mean.group(1)) if mean else None,
            float(peak.group(1)) if peak else None)


def audio_energy_db(path, start=0.0, seconds=HOOK_SECONDS):
    return audio_levels_db(path, start, seconds)[0]


def first_sound_onset(path, seconds=3.0):
    """Seconds until first non-silent audio, or None if probe fails.

    Returns `seconds` when the whole window is silent. A hook that
    starts talking/shouting at 1.5s+ has already lost the swipe
    decision, however loud it gets later.
    """
    proc = _run(["ffmpeg", "-hide_banner", "-t", str(seconds), "-i",
                 str(path), "-af",
                 "silencedetect=noise=-35dB:d=0.15", "-f", "null", "-"])
    if proc is None:
        return None
    err = proc.stderr or ""
    if "silence_start" not in err:
        return 0.0  # sound from the first frame
    m = re.search(r"silence_end:\s*([\d.]+)", err)
    if m:
        return float(m.group(1))
    return seconds  # silent through the whole window


def opening_motion(path, seconds=HOOK_SECONDS):
    """Mean frame-to-frame luma difference in the opening (0-255).

    Static menu/setup screens score near 0; action gameplay and a
    reacting face score several points. tblend difference + YAVG.
    """
    proc = _run(["ffmpeg", "-hide_banner", "-t", str(seconds), "-i",
                 str(path), "-vf",
                 "tblend=all_mode=difference,signalstats,"
                 "metadata=print:key=lavfi.signalstats.YAVG",
                 "-f", "null", "-"])
    if proc is None:
        return None
    vals = [float(v) for v in
            re.findall(r"YAVG=([\d.]+)", proc.stderr or "")]
    if not vals:
        return None
    return sum(vals) / len(vals)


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
    """0-10: GTA 6 / number / curiosity gap a USA viewer grasps at once.
    Halved from 20 (17 Dec): a title cannot rescue a swiped hook."""
    t = (title or "").lower()
    score = 0
    if "gta 6" in t or "gta vi" in t or "grand theft auto" in t:
        score += 4
    if re.search(r"\d", t):
        score += 2
    if any(w in t for w in ("insane", "crazy", "never", "first", "secret",
                            "broke", "destroyed", "instantly", "regret",
                            "wrong", "fail", "impossible", "shocked")):
        score += 3
    if "?" in t or "!" in t:
        score += 1
    return min(score, 10)


def duration_score(seconds):
    """0-10: 15-28s sweet spot (tightened 17 Dec). Shorter payoff
    loops sooner; past ~34s a single moment usually pads."""
    if seconds is None:
        return 4
    if 15 <= seconds <= 28:
        return 10
    if 10 <= seconds < 15 or 28 < seconds <= 36:
        return 7
    if 36 < seconds <= 50:
        return 4
    return 1


def hook_score(path):
    """0-45 first-2-seconds composite + raw signals for the log.

    onset 0-12, peak 0-13, motion 0-12, contrast 0-8.
    """
    mean_db, peak_db = audio_levels_db(path)
    onset = first_sound_onset(path)
    motion = opening_motion(path)
    parts = {}
    if onset is None:
        parts["onset"] = 12 * 0.4
    elif onset <= 0.3:
        parts["onset"] = 12
    elif onset <= 0.8:
        parts["onset"] = 9
    elif onset <= 1.5:
        parts["onset"] = 5
    else:
        parts["onset"] = 0
    if peak_db is None:
        parts["peak"] = 13 * 0.4
    else:  # -20dB peak = weak, -3dB = shout/action burst
        parts["peak"] = max(0, min(13, (peak_db + 20) / 17 * 13))
    if motion is None:
        parts["motion"] = 12 * 0.4
    else:  # YAVG diff ~0.5 static, ~4+ busy action
        parts["motion"] = max(0, min(12, (motion - 0.5) / 3.5 * 12))
    if mean_db is None or peak_db is None:
        parts["contrast"] = 8 * 0.4
    else:
        # Burst = peak well above mean. Steady loud setup (small gap)
        # was the 17 Dec false hook: loud, but nothing happens.
        gap = peak_db - mean_db
        parts["contrast"] = max(0, min(8, (gap - 4) / 10 * 8))
    signals = {"onset_s": onset, "peak_db": peak_db,
               "mean_db": mean_db, "motion": motion}
    return sum(parts.values()), parts, signals


def score_moment(clip_path, title="", moment_score=None, duration=None):
    """Total 0-100 retention score with a breakdown for the log."""
    parts = {}
    hook, hook_parts, signals = hook_score(clip_path)
    parts["hook"] = hook
    parts.update({f"hook_{k}": v for k, v in hook_parts.items()})
    # Payoff contrast 0-10: ending louder than opening = escalation,
    # but only counts if the opening itself was not already flat-loud.
    mean_db = signals["mean_db"]
    if duration and duration > 8:
        late_db = audio_energy_db(clip_path, start=max(0, duration - 6),
                                  seconds=5)
    else:
        late_db = None
    if mean_db is None or late_db is None:
        parts["payoff"] = 4
    else:
        parts["payoff"] = max(0, min(10, 5 + (late_db - mean_db) * 1.2))
    # Brightness 0-10 (halved 17 Dec: easy points inflated weak hooks).
    yavg = frame_brightness(clip_path)
    if yavg is None:
        parts["brightness"] = 4
    elif yavg < 35:
        parts["brightness"] = 0
    elif yavg < 50:
        parts["brightness"] = 4
    elif yavg <= 160:
        parts["brightness"] = 10
    else:
        parts["brightness"] = 6
    parts["title"] = title_hook_score(title)
    parts["duration"] = duration_score(duration)
    # Detector confidence 0-15 scaled from Gemini/local score.
    if moment_score is None:
        parts["detector"] = 6
    else:
        parts["detector"] = max(0, min(15, float(moment_score) / 100 * 15))
    total = (parts["hook"] + parts["payoff"] + parts["brightness"]
             + parts["title"] + parts["duration"] + parts["detector"])
    # Hard caps: a swipe-losing opening cannot be rescued by the rest.
    onset, motion = signals["onset_s"], signals["motion"]
    if onset is not None and onset > 1.5:
        total = min(total, 45)
        parts["cap"] = "slow_onset"
    elif motion is not None and motion < 0.8:
        total = min(total, 55)
        parts["cap"] = "static_opening"
    elif hook < 18:
        total = min(total, 60)
        parts["cap"] = "weak_hook"
    rounded = {k: (round(v, 1) if isinstance(v, (int, float)) else v)
               for k, v in parts.items()}
    return round(total, 1), rounded


# --- Strict quality gate (Krishna, 18 Dec 2026 evening) ---
# Morning Short: 1.8k views. Evening Short: ~70 views, 28% stayed.
# Cause: tournament picked the best of a weak bench — there was NO
# minimum bar, so "least bad" uploaded. Krishna's order: a bad video
# must never upload; an empty slot beats a weak video.
STRICT_MIN_TOTAL = 62.0
STRICT_MIN_HOOK = 24.0      # of 45, first 2 seconds
STRICT_MIN_PAYOFF = 4.0     # of 10
STRICT_MIN_BRIGHTNESS = 10.0  # full marks only: yavg 50-160, not dark
STRICT_MIN_TITLE = 4.0
STRICT_MIN_DURATION = 7.0

def strict_gate(score, parts):
    """(ok, reasons): hard minimum bar, not just tournament rank."""
    reasons = []
    if score < STRICT_MIN_TOTAL:
        reasons.append(f"total {score} < {STRICT_MIN_TOTAL}")
    if parts.get("hook", 0) < STRICT_MIN_HOOK:
        reasons.append(f"weak first-2s hook {parts.get('hook')} < {STRICT_MIN_HOOK}")
    if parts.get("cap"):
        reasons.append(f"hook cap: {parts['cap']}")
    if parts.get("brightness", 0) < STRICT_MIN_BRIGHTNESS:
        reasons.append("dark footage")
    if parts.get("payoff", 0) < STRICT_MIN_PAYOFF:
        reasons.append("no clear payoff")
    if parts.get("title", 0) < STRICT_MIN_TITLE:
        reasons.append("weak title hook")
    if parts.get("duration", 0) < STRICT_MIN_DURATION:
        reasons.append("bad length")
    return (not reasons), reasons
