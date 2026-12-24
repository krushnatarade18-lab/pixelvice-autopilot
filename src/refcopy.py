"""Reference-copy style (Krishna, 11 Dec 2026 — LAST CHANCE order).

Copy the reference Short (Typical Gamer, "I ranked up 1593% in ONE GAME",
33M views, 1080x1920 60fps) EXACTLY into the PixelVice automation:

- Quality gate: only sources >= 720p; render 1080x1920 when the source
  allows, never below 720x1280 (fixes the 11 Dec 202x360 disaster).
- Moment detector (the most important part): only FUNNY, UNEXPECTED and
  SAD/emotional moments, plus parts viewers STOPPED AND WATCHED.
  Multi-signal scoring — laughter, excitement/volume spikes,
  surprise/sad reaction words, creator + teammate exchanges, and the
  source video's own engagement (most-replayed heatmap where available).
  A boring moment (the 11 Dec gun-store scene) must be REJECTED.
- ZERO AI narration in the final video (Krishna, 11 Dec 23:20): only the
  creator's real voice + reactions + game audio + music/SFX bed.
- Big bold white words with thick black outline, centre-screen.
- Two-part layout: facecam on top, gameplay below (landscape sources).
- SEO like the reference: bold claim + specific number; one short line
  + hashtags; no long description, no 15-tag list.

Pure functions where possible (cheap to unit-test); the facecam detector
uses ffmpeg + Pillow only (no new dependencies).
"""
import json
import math
import re
import subprocess
from pathlib import Path

# --- 1. Quality gate -------------------------------------------------------

MIN_SOURCE_HEIGHT = 720
RENDER_1080 = (1080, 1920)
RENDER_720 = (720, 1280)
# Reference Short is 1080x1920 60fps, ~6203 kbps.
TARGET_FPS = 60

# --- 10. Loudness ----------------------------------------------------------
TARGET_LOUDNESS_LUFS = -14.0
LOUDNESS_MIN_LUFS = -18.0
LOUDNESS_MAX_LUFS = -10.0

# --- 2. Moment detector ----------------------------------------------------
# A moment is only confirmed when its power score clears this bar AND it
# carries at least one strong human reaction (laughter, surprise, or a
# sad/emotional beat). The 11 Dec gun-store moment scored 54.66 with a
# single weak "let's go" cue and flat energy — it must fail this gate.
POWER_SCORE_MIN = 60.0
HIGHLIGHT_SCORE_MIN = 50.0

# Laughter: the strongest funny signal. "ha" repeated, lol/lmao, or the
# word "laugh" itself. Matched case-insensitively on transcript text.
LAUGHTER_RE = re.compile(
    r"\b(?:ha){2,}\b|\bhaha+\b|\blol\b|\blmao+\b|\blaugh(?:ing|s|ed)?\b",
    re.IGNORECASE,
)
# Surprise / shock.
SURPRISE_TERMS = (
    "oh my", "no way", "what the", "oh god", "wow", "insane", "are you serious",
    "holy", "what just happened", "did you see that", "how did", "wait what",
    "that's crazy", "noooo", "oh no",
)
# Sad / emotional.
SAD_TERMS = (
    "so sad", "that's so sad", "aww", "awww", "heartbreaking", "i can't believe",
    "please no", "don't", "why", "that hurts", "so close", "almost",
)
# Unexpected / glitch / twist.
UNEXPECTED_TERMS = (
    "glitch", "that was not supposed", "not supposed to", "wait",
    "what happened", "how is that possible", "impossible", "first time",
    "never seen", "accidentally",
)
# Escalation language: the ladder keeps climbing.
ESCALATION_TERMS = (
    "again", "more", "keep going", "another", "higher", "crazy",
    "even more", "now", "and then", "next level",
)
# Teammate-exchange markers: a question from one voice, an exclamation
# from another, close together — the reference's "What did you get?" /
# "Oh my gosh" pattern.
QUESTION_RE = re.compile(r"\?\s*$")
EXCLAMATION_RE = re.compile(r"[!]\s*$")

# Strong reaction terms (the reaction that proves a human felt something).
# Weaker than a full "funny" proof on their own; the gate needs laughter,
# surprise, or a sad beat as well.
STRONG_REACTION_TERMS = (
    "laugh", "lmao", "lol", "no way", "oh my", "that's crazy",
    "are you serious", "i can't", "insane", "oh god", "bruh", "wow",
    "so sad", "aww", "glitch", "impossible",
)

# Hook-late gate (run #57, 14 Dec 2026): the first strong/emphasis word
# must land within 10 s of the clip start or viewers scroll away before
# the payoff. A later hook is trimmed to (strong word - 2 s) when enough
# clip remains; otherwise the candidate is penalised in scoring and
# rejected by moment_confirmation.
HOOK_LATE_SECONDS = 5.0
HOOK_LEAD_SECONDS = 1.2
HOOK_MIN_REMAINING_SECONDS = 15.0
_HOOK_TERMS = STRONG_REACTION_TERMS + SURPRISE_TERMS + (
    "oh", "what", "wait", "look", "watch", "yes", "no", "stop", "hey",
    "bro", "haha", "hahaha",
)


def first_strong_word_offset(transcript_segments, clip_start=None):
    """Seconds from clip start to the first strong/emphasis word.

    Accepts Whisper segments ({start, text}) or word timings
    ({start, word}). Returns None when no strong word is present.
    ``clip_start`` defaults to the earliest segment start.
    """
    rows = []
    for seg in transcript_segments or []:
        if not isinstance(seg, dict):
            continue
        text = str(seg.get("text") or seg.get("word") or "").strip()
        if not text:
            continue
        try:
            rows.append((float(seg.get("start", 0)), text))
        except (TypeError, ValueError):
            continue
    if not rows:
        return None
    rows.sort()
    origin = float(clip_start) if clip_start is not None else rows[0][0]
    for start, text in rows:
        if LAUGHTER_RE.search(text) or _term_hits(text, _HOOK_TERMS):
            return round(max(0.0, start - origin), 3)
    return None


def hook_late_penalty(offset_seconds):
    """Power-score points deducted for a late hook (0 when on time)."""
    if offset_seconds is None or offset_seconds <= HOOK_LATE_SECONDS:
        return 0.0
    return round(min(30.0, 10.0 + 2.0 * (offset_seconds - HOOK_LATE_SECONDS)), 2)


def trim_clip_start_for_hook(start, end, transcript_segments):
    """Trim a late hook: move start to 2 s before the first strong word.

    Returns (new_start, trimmed). Only trims when the hook is >10 s in
    and at least HOOK_MIN_REMAINING_SECONDS of clip would remain;
    otherwise returns the original start (the gate then rejects).
    """
    start, end = float(start), float(end)
    offset = first_strong_word_offset(transcript_segments, clip_start=start)
    if offset is None or offset <= HOOK_LATE_SECONDS:
        return start, False
    new_start = start + offset - HOOK_LEAD_SECONDS
    if end - new_start < HOOK_MIN_REMAINING_SECONDS:
        return start, False
    return round(new_start, 2), True


def _term_hits(text, terms):
    """Count (case-insensitive, word-boundary) hits of each term in text."""
    lowered = str(text or "").lower()
    hits = []
    for term in terms:
        if re.search(r"(?<!\w)" + re.escape(term) + r"(?!\w)", lowered):
            hits.append(term)
    return hits


def _count_hits(text, terms):
    lowered = str(text or "").lower()
    total = 0
    for term in terms:
        total += len(re.findall(r"(?<!\w)" + re.escape(term) + r"(?!\w)", lowered))
    return total


def moment_signals(transcript_segments, window_scores=None, window_start=None):
    """Multi-signal read of one moment window.

    ``transcript_segments``: Whisper segments [{start, end, text}] inside
    the window. ``window_scores``: the per-2s energy windows covering it
    ([{start_seconds, end_seconds, audio_energy_dbfs, ai_highlight_score}]
    from analyze_authorized_clips) — optional; without them the energy
    signals are 0. Returns a dict of named signals (all 0..1 unless
    noted) plus the raw cue lists, so the gate and the tests can read
    exactly what fired.
    """
    texts = []
    for seg in transcript_segments or []:
        text = seg.get("text", "") if isinstance(seg, dict) else str(seg)
        cleaned = " ".join(str(text).split()).strip()
        if cleaned:
            texts.append(cleaned)
    full_text = " ".join(texts)
    words = full_text.split()

    laughter = 1.0 if LAUGHTER_RE.search(full_text) else 0.0
    surprise_hits = _term_hits(full_text, SURPRISE_TERMS)
    sad_hits = _term_hits(full_text, SAD_TERMS)
    unexpected_hits = _term_hits(full_text, UNEXPECTED_TERMS)
    escalation_hits = _count_hits(full_text, ESCALATION_TERMS)
    strong_hits = _term_hits(full_text, STRONG_REACTION_TERMS)

    # Teammate exchange: a question segment followed within 3 s by an
    # exclamation segment (two voices reacting to each other).
    exchange = 0.0
    segments = []
    for seg in transcript_segments or []:
        if isinstance(seg, dict):
            segments.append(seg)
    for i, seg in enumerate(segments):
        if QUESTION_RE.search(str(seg.get("text", "")).strip()):
            for nxt in segments[i + 1:]:
                gap = float(nxt.get("start", 0)) - float(seg.get("end", 0))
                if 0 <= gap <= 3.0 and EXCLAMATION_RE.search(
                        str(nxt.get("text", "")).strip()):
                    exchange = 1.0
                    break
            if exchange:
                break

    # Energy: spike above the window median + a rising trend across it.
    energies = []
    for row in window_scores or []:
        try:
            energies.append(float(row.get("audio_energy_dbfs", -120)))
        except (TypeError, ValueError):
            continue
    spike = 0.0
    rising = 0.0
    if energies:
        ordered = sorted(energies)
        median = ordered[len(ordered) // 2]
        peak = max(energies)
        spike = max(0.0, min(1.0, (peak - median) / 12.0))
        if len(energies) >= 3:
            first_half = sum(energies[:len(energies) // 2]) / max(1, len(energies) // 2)
            second_half = sum(energies[len(energies) // 2:]) / max(1, len(energies) - len(energies) // 2)
            rising = max(0.0, min(1.0, (second_half - first_half) / 8.0))

    # Escalation: the ladder keeps climbing — several reaction events
    # spread through the window, with rising energy. A single flat cue
    # (the 11 Dec "let's go") scores ~0 here.
    reaction_events = len(strong_hits) + len(surprise_hits) + len(sad_hits)
    escalation = max(0.0, min(1.0,
        (0.5 * min(1.0, reaction_events / 3.0)
         + 0.3 * min(1.0, escalation_hits / 3.0)
         + 0.2 * rising)))

    hook_offset = first_strong_word_offset(
        transcript_segments, clip_start=window_start)
    # Stayed-to-watch predictor (15 Dec 2026: 50% stayed on a slow,
    # dark start vs 70% on a loud instant hook). Early energy = mean
    # of the first two 2 s windows relative to the window peak.
    early_energy = 0.0
    if energies:
        early = sum(energies[:2]) / min(2, len(energies))
        early_energy = max(0.0, min(1.0, 1.0 - (max(energies) - early) / 14.0))
    return {
        "early_energy": round(early_energy, 3),
        "first_strong_offset_seconds": hook_offset,
        "hook_late": bool(hook_offset is not None
                          and hook_offset > HOOK_LATE_SECONDS),
        "hook_penalty": hook_late_penalty(hook_offset),
        "laughter": laughter,
        "surprise_hits": surprise_hits,
        "sad_hits": sad_hits,
        "unexpected_hits": unexpected_hits,
        "strong_hits": strong_hits,
        "exchange": exchange,
        "energy_spike": round(spike, 3),
        "energy_rising": round(rising, 3),
        "escalation": round(escalation, 3),
        "reaction_events": reaction_events,
        "word_count": len(words),
    }


def moment_power_score(signals, ai_highlight_score=0.0, source_score=None,
                       heatmap_boost=0.0):
    """The strongest detector available: one 0-100 power score.

    Weights: 25% laughter/excitement, 20% energy spike, 20% escalation,
    15% surprise/sad/unexpected language, 10% creator+teammate exchange,
    10% source engagement (audience_response_score / most-replayed
    heatmap boost where available). It is a ranking + gating signal, not
    a view promise.
    """
    laughter = float(signals.get("laughter", 0) or 0)
    excitement = min(1.0, float(signals.get("reaction_events", 0) or 0) / 3.0)
    laugh_excite = max(laughter, excitement)
    spike = float(signals.get("energy_spike", 0) or 0)
    escalation = float(signals.get("escalation", 0) or 0)
    language_hits = (len(signals.get("surprise_hits", []) or [])
                     + len(signals.get("sad_hits", []) or [])
                     + len(signals.get("unexpected_hits", []) or []))
    language = min(1.0, language_hits / 3.0)
    exchange = float(signals.get("exchange", 0) or 0)
    heat = 0.0
    if source_score is not None:
        try:
            heat = max(0.0, min(1.0, float(source_score) / 100.0))
        except (TypeError, ValueError):
            heat = 0.0
    heat = max(heat, max(0.0, min(1.0, float(heatmap_boost or 0))))
    highlight = max(0.0, min(1.0, float(ai_highlight_score or 0) / 100.0))
    score = 100 * (0.25 * laugh_excite + 0.20 * spike + 0.20 * escalation
                   + 0.15 * language + 0.10 * exchange + 0.10 * heat)
    # The old highlight score still matters: a moment with no audio
    # energy and no reaction language cannot be powerful.
    score = 100 * (0.85 * score / 100.0 + 0.15 * highlight)
    # Hook-late penalty (run #57): a strong word >10 s in costs points
    # even when the rest of the moment is powerful.
    penalty = float(signals.get("hook_penalty", 0) or 0)
    score = max(0.0, score - penalty)
    return {
        "power_score": round(score, 2),
        "power_hook_penalty": penalty,
        "power_laughter_excitement": round(laugh_excite, 3),
        "power_energy_spike": round(spike, 3),
        "power_escalation": round(escalation, 3),
        "power_language": round(language, 3),
        "power_exchange": round(exchange, 3),
        "power_source_heat": round(heat, 3),
    }


def moment_confirmation(moment, transcript_segments, window_scores=None,
                        source_score=None, heatmap_boost=0.0):
    """Decide whether a moment may be uploaded. Fail-closed.

    ``moment``: the ranked window dict (ai_highlight_score, reaction_cues,
    transcript_excerpt, ...). Returns (confirmed, power, signals, reasons):
    confirmed is True only when the power score clears the bar AND the
    moment carries a strong human reaction (laughter, surprise, or a sad
    beat) AND the escalation signal is real. A boring moment — the 11 Dec
    gun-store scene, one weak "let's go", flat energy — fails every leg.
    """
    window_start = moment.get("clip_start_seconds",
                              moment.get("start_seconds"))
    signals = moment_signals(transcript_segments, window_scores,
                             window_start=window_start)
    power = moment_power_score(
        signals,
        ai_highlight_score=float(moment.get("ai_highlight_score", 0) or 0),
        source_score=source_score, heatmap_boost=heatmap_boost)
    reasons = []
    if power["power_score"] < POWER_SCORE_MIN:
        reasons.append(
            f"power score {power['power_score']:.1f} is below {POWER_SCORE_MIN:.0f}")
    human = (signals["laughter"] > 0 or signals["surprise_hits"]
             or signals["sad_hits"])
    if not human:
        reasons.append("no genuine human reaction (no laughter, surprise or sad beat)")
    if signals["escalation"] < 0.3:
        reasons.append(
            f"no escalation (ladder score {signals['escalation']:.2f} < 0.30)")
    if float(moment.get("ai_highlight_score", 0) or 0) < HIGHLIGHT_SCORE_MIN:
        reasons.append(
            f"highlight score {float(moment.get('ai_highlight_score', 0) or 0):.1f} "
            f"is below {HIGHLIGHT_SCORE_MIN:.0f}")
    if signals.get("first_strong_offset_seconds") is None:
        reasons.append("no strong word in clip: nothing hooks the first seconds")
    if signals.get("hook_late"):
        reasons.append(
            f"hook late: first strong word at "
            f"{signals['first_strong_offset_seconds']:.1f}s into the clip "
            f"(> {HOOK_LATE_SECONDS:.0f}s) and start could not be trimmed")
    confirmed = not reasons
    return confirmed, power, signals, reasons


def most_replayed_boost(heatmap, window_start, window_end):
    """Most-replayed boost for a window, from a yt-dlp heatmap.

    ``heatmap``: list of {start, end, value} (YouTube's most-replayed
    segments, where available). Returns 0..1: the window's mean heat
    relative to the video's mean heat, clipped. Returns 0.0 when no
    heatmap is available — the other signals decide, never a failure.
    """
    if not heatmap:
        return 0.0
    total = 0.0
    count = 0
    in_window = 0.0
    in_count = 0
    for row in heatmap:
        try:
            value = float(row.get("value", 0) or 0)
            start = float(row.get("start", 0) or 0)
            end = float(row.get("end", start) or start)
        except (TypeError, ValueError):
            continue
        total += value
        count += 1
        if end >= float(window_start) and start <= float(window_end):
            in_window += value
            in_count += 1
    if not count or not in_count:
        return 0.0
    mean = total / count
    window_mean = in_window / in_count
    if mean <= 0:
        return 0.0
    return round(max(0.0, min(1.0, window_mean / mean - 0.5)), 3)


# --- 1. Quality gate (continued) -------------------------------------------

def source_height(media_info):
    """Best video stream height from an ffprobe dict (0 when unknown)."""
    video = next(
        (row for row in (media_info.get("streams", []) or [])
         if row.get("codec_type") == "video"),
        None,
    )
    if not video:
        return 0
    try:
        return int(video.get("height") or 0)
    except (TypeError, ValueError):
        return 0


def source_quality_ok(media_info):
    """True only when the source's best video is >= 720p.

    The 11 Dec run #44 source was a 360p live VOD — it must be rejected
    here, before any download time is spent on it, and before any render.
    """
    height = source_height(media_info)
    if height <= 0:
        return False, "source has no video stream to measure"
    if height < MIN_SOURCE_HEIGHT:
        return False, (
            f"source is only {height}p; need at least {MIN_SOURCE_HEIGHT}p")
    return True, f"source is {height}p"


def render_resolution_for_source(media_info, facecam=False, strict=True):
    """Output resolution for a source (reference copy rule).

    - Vertical sources keep native size, capped at 1080x1920.
    - Landscape 1080p+ WITH a facecam: 1080x1920 (two-part composite —
      facecam on top, gameplay below — the reference layout).
    - Landscape 1080p+ WITHOUT a facecam: 720x1280 (a full-frame
      1080x1920 crop would be a 1.78x fake upscale of the height).
    - Landscape 720p: 720x1280. 4K landscape: 1080x1920 (native).
    - Below 720p: raises ValueError when ``strict`` (the daily
      automation — NEVER render below 720x1280). When ``strict`` is
      False (manual / smoke / user-clip paths, where a human reviews
      the clip), the old behaviour applies: the source's native
      vertical strip, so a low-res test clip still renders.
    """
    video = next(
        (row for row in (media_info.get("streams", []) or [])
         if row.get("codec_type") == "video"),
        None,
    )
    if not video:
        return RENDER_1080
    try:
        source_w = int(video.get("width") or 0)
        source_h = int(video.get("height") or 0)
    except (TypeError, ValueError):
        return RENDER_1080
    if source_w <= 0 or source_h <= 0:
        return RENDER_1080
    if source_h < MIN_SOURCE_HEIGHT:
        if strict:
            raise ValueError(
                f"Source is only {source_h}p; the reference copy needs at least "
                f"{MIN_SOURCE_HEIGHT}p (never render below 720x1280).")
        # Non-strict (manual / smoke / user-clip paths): the old native
        # behaviour — a vertical strip of the source at its native height.
        if source_h >= source_w:
            scale = min(1.0, 1080 / source_w, 1920 / source_h)
            return (max(2, int(source_w * scale) // 2 * 2),
                    max(2, int(source_h * scale) // 2 * 2))
        return (max(2, int(source_h * 9 / 16) // 2 * 2), source_h)
    if source_h >= source_w:
        # Vertical: native, capped at 1080x1920.
        scale = min(1.0, 1080 / source_w, 1920 / source_h)
        return (max(2, int(source_w * scale) // 2 * 2),
                max(2, int(source_h * scale) // 2 * 2))
    # Landscape.
    if source_h >= 1920:
        return RENDER_1080
    if facecam and source_h >= 1080:
        return RENDER_1080
    return RENDER_720


# --- 6. Two-part layout / facecam detection --------------------------------

def _is_skin_pixel(r, g, b):
    """Classic YCbCr skin-tone test on one RGB pixel."""
    return (r > 95 and g > 40 and b > 20 and r > g and r > b
            and abs(int(r) - int(g)) > 15)


def _integral_image(values, width, height):
    """Summed-area table so any box sum is O(1). Pure Python lists."""
    table = [0.0] * ((width + 1) * (height + 1))
    for y in range(height):
        row_sum = 0.0
        base = y * width
        out_base = (y + 1) * (width + 1)
        for x in range(width):
            row_sum += values[base + x]
            table[out_base + x + 1] = table[out_base - (width + 1) + x + 1] + row_sum
    return table


def _box_overlap(a, b):
    """Intersection area / smaller box area (0..1) for two (x, y, w, h) boxes."""
    x1 = max(a[0], b[0])
    y1 = max(a[1], b[1])
    x2 = min(a[0] + a[2], b[0] + b[2])
    y2 = min(a[1] + a[3], b[1] + b[3])
    inter = max(0, x2 - x1) * max(0, y2 - y1)
    if inter <= 0:
        return 0.0
    return inter / min(a[2] * a[3], b[2] * b[3])


def _box_sum(table, width, x, y, w, h):
    """Sum of values inside (x, y, w, h) from an integral image."""
    x2, y2 = x + w, y + h
    stride = width + 1
    return (table[y2 * stride + x2] - table[y * stride + x2]
            - table[y2 * stride + x] + table[y * stride + x])


def facecam_candidate_boxes(frame_w, frame_h):
    """Grid of candidate facecam boxes (25% x 25%, 12.5% steps).

    Streamers put the facecam anywhere — top-left, top-right, bottom
    corners, or mid-left like Typical Gamer's GTA 6 live (left edge,
    vertically centred). A 4-corner check misses it and false-positives
    on game content (the 11 Dec run #44 source: a pink rug scored 0.67
    skin in the bottom-right corner). So scan the whole frame.
    """
    bw, bh = int(frame_w * 0.25), int(frame_h * 0.25)
    step_x, step_y = max(1, int(frame_w * 0.125)), max(1, int(frame_h * 0.125))
    boxes = []
    y = 0
    while y + bh <= frame_h:
        x = 0
        while x + bw <= frame_w:
            boxes.append((x, y, bw, bh))
            x += step_x
        y += step_y
    return boxes


def detect_facecam_box(video_path, duration=None, sample_times=None):
    """Find the creator's facecam box in a landscape source, or None.

    Samples a few frames and scores a grid of candidate boxes by
    skin-tone fraction TIMES edge density. Skin alone false-positives
    on game content (pink rugs, the game character's hands); edges alone
    false-positive on HUD/text. A real facecam has both — a face (skin)
    plus headphones, microphone, posters (edges) — and it stays in the
    same place across frames. Returns the winning box as
    {x, y, w, h} in source pixels (expanded 5% so the face is never
    cut), or None when no box is clearly a face — the render then uses
    full-frame gameplay and never invents a facecam. Uses ffmpeg +
    Pillow only; never raises (a detection failure is "no facecam",
    not a crash).
    """
    try:
        from PIL import Image, ImageFilter
    except ImportError:
        return None
    path = Path(video_path)
    if not path.is_file():
        return None
    try:
        if duration is None:
            probe = subprocess.run(
                ["ffprobe", "-v", "error", "-show_entries", "format=duration",
                 "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
                check=True, capture_output=True, text=True, timeout=60)
            duration = float(probe.stdout.strip())
    except (subprocess.SubprocessError, ValueError, OSError):
        return None
    if duration <= 0:
        return None
    times = sample_times or [duration * f for f in (0.15, 0.35, 0.5, 0.65, 0.85)]
    # Detection runs on a small frame (320 px wide): fast, and the box
    # is scaled back to source pixels at the end.
    det_w, det_h = 320, 180
    totals = {}
    wins = {}
    frames_used = 0
    for when in times:
        frame = _grab_frame(path, when)
        if frame is None:
            continue
        frames_used += 1
        small = frame.convert("RGB").resize((det_w, det_h), Image.BILINEAR)
        pixels = list(small.getdata())
        skin = [1.0 if _is_skin_pixel(r, g, b) else 0.0 for r, g, b in pixels]
        edges = small.convert("L").filter(ImageFilter.FIND_EDGES)
        edge_values = [v / 255.0 for v in edges.getdata()]
        skin_table = _integral_image(skin, det_w, det_h)
        edge_table = _integral_image(edge_values, det_w, det_h)
        frame_scores = {}
        for box in facecam_candidate_boxes(det_w, det_h):
            x, y, w, h = box
            area = max(1, w * h)
            skin_frac = _box_sum(skin_table, det_w, x, y, w, h) / area
            edge_den = _box_sum(edge_table, det_w, x, y, w, h) / area
            frame_scores[box] = skin_frac * edge_den
            totals[box] = totals.get(box, 0.0) + skin_frac * edge_den
        if frame_scores:
            best_box = max(frame_scores, key=lambda b: frame_scores[b])
            wins[best_box] = wins.get(best_box, 0) + 1
    if not totals or frames_used == 0:
        return None
    ranked = sorted(totals.items(), key=lambda kv: kv[1], reverse=True)
    best_box, best_total = ranked[0]
    # Non-maximum suppression: the runner-up must be a DIFFERENT region,
    # not an overlapping view of the same facecam. The facecam spans
    # several grid boxes (on the 11 Dec clip the winner (0,66) and the
    # runner-up (0,88) both cover the same face), so a plain 1.5x check
    # against the nearest neighbour rejects a real facecam.
    second_total = 0.0
    for box, total in ranked[1:]:
        if _box_overlap(best_box, box) < 0.5:
            second_total = total
            break
    best_mean = best_total / frames_used
    # A real facecam scores on both skin AND edges, stays put across
    # frames, and clearly beats the runner-up. A uniform pink rug scores
    # high on skin but ~0 on edges, so its product is ~0.
    if best_mean < 0.01 or wins.get(best_box, 0) < 2:
        return None
    if second_total > 0 and best_total < 1.5 * second_total:
        return None
    try:
        probe = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=width,height", "-of", "csv=p=0",
             str(path)], check=True, capture_output=True, text=True, timeout=60)
        src_w, src_h = (int(v) for v in probe.stdout.strip().split(",")[:2])
    except (subprocess.SubprocessError, ValueError, OSError):
        return None
    scale_x = src_w / det_w
    scale_y = src_h / det_h
    margin = 0.05
    x = max(0, int((best_box[0] - best_box[2] * margin) * scale_x))
    y = max(0, int((best_box[1] - best_box[3] * margin) * scale_y))
    w = min(src_w - x, int(best_box[2] * (1 + 2 * margin) * scale_x))
    h = min(src_h - y, int(best_box[3] * (1 + 2 * margin) * scale_y))
    return {"x": x, "y": y, "w": max(2, w), "h": max(2, h),
            "position": f"{best_box[0]},{best_box[1]}",
            "score": round(best_mean, 4),
            "frames_won": wins.get(best_box, 0)}


def _grab_frame(video_path, when):
    """One frame as a PIL image (None on failure)."""
    try:
        from PIL import Image
    except ImportError:
        return None
    import tempfile
    try:
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "frame.png"
            result = subprocess.run(
                ["ffmpeg", "-y", "-v", "error", "-ss", f"{float(when):.2f}",
                 "-i", str(video_path), "-frames:v", "1", str(out)],
                capture_output=True, text=True, timeout=60)
            if result.returncode or not out.is_file():
                return None
            return Image.open(out).convert("RGB")
    except (subprocess.SubprocessError, OSError):
        return None


def facecam_zone_height(output_h):
    """Facecam strip height in the vertical Short (Layout B: top 25%).

    Krishna approved Layout B on 24 Dec 2026 after the measured layout
    test: face ~25% of frame height on top, gameplay ~50.6% below,
    side edges/HUD cropped, whole character visible.
    """
    return max(2, (int(output_h) // 4) // 2 * 2)


def gameplay_crop_for_facecam(src_w, src_h, zone_w, zone_h, facecam_rect):
    """Crop window for the gameplay zone that dodges the facecam.

    The gameplay zone (zone_w x zone_h) is filled by scaling the source
    to cover it, then cropping. When the facecam sits on one side, the
    crop is taken from the opposite side so the facecam never appears
    twice (once in its box, once inside the gameplay). Returns
    (crop_x, crop_y, scaled_w, scaled_h) in scaled pixels.
    """
    scale = max(zone_w / max(1, src_w), zone_h / max(1, src_h))
    # Ceil, never truncate: 2560x1440 into a 1404x1664 zone scales to
    # 1663.9px tall; int() gave 1663 and ffmpeg rejected the 1664px
    # crop (13 Dec 2026 run, segment 1). Scaled dims must cover zone.
    import math
    scaled_w = max(zone_w, math.ceil(src_w * scale))
    scaled_h = max(zone_h, math.ceil(src_h * scale))
    crop_x = max(0, (scaled_w - zone_w) // 2)
    crop_y = max(0, (scaled_h - zone_h) // 2)
    if facecam_rect:
        fx = float(facecam_rect.get("x", 0)) * scale
        fw = float(facecam_rect.get("w", 0)) * scale
        face_centre_x = fx + fw / 2
        if face_centre_x > src_w * scale / 2:
            # Facecam on the right: crop gameplay from the left.
            crop_x = 0
        else:
            # Facecam on the left: crop gameplay from the right.
            crop_x = max(0, scaled_w - zone_w)
    return (int(crop_x), int(crop_y), int(scaled_w), int(scaled_h))


def gameplay_framing_plan(src_w, src_h, out_w, zone_h, facecam_rect=None):
    """How big the gameplay sits inside its zone (20 Dec 2026 fix).

    The old fit-width layout put a 16:9 source into a 9:16 Short at
    only ~32% of the frame height -- a narrow strip between huge
    blurred bars, facecam tiny inside it (20 Dec evening video).
    Viewers swipe past a strip. Layout B (Krishna, 24 Dec 2026) zooms
    the gameplay up to 1.60x the output width (side edges/HUD crop,
    centre character stays visible) so sharp gameplay fills ~50.6% of
    the full frame: 67.5% of the two-part game zone under the 25%
    facecam strip, or 50.6% of a full frame with no facecam. When a
    facecam was detected, the crop dodges its side so the face never
    appears twice.
    Returns dict(scaled_w, scaled_h, crop_w, crop_h, crop_x,
    fill_fraction). Portrait/square sources fill the width as before.
    """
    src_w, src_h, out_w, zone_h = int(src_w), int(src_h), int(out_w), int(zone_h)
    if src_w <= 0 or src_h <= 0 or out_w <= 0 or zone_h <= 0:
        return {"scaled_w": out_w, "scaled_h": zone_h, "crop_w": out_w,
                "crop_h": zone_h, "crop_x": 0, "fill_fraction": 1.0}
    fit_scale = out_w / src_w
    if src_w > src_h:  # landscape: zoom past fit-width, capped
        want_h = zone_h * (0.675 if facecam_rect else 0.506)
        zoom_scale = min(1.60 * fit_scale, want_h / src_h)
        scale = max(fit_scale, zoom_scale)
    else:
        scale = fit_scale
    scaled_w = max(out_w, int(round(src_w * scale)) // 2 * 2)
    scaled_h = max(2, int(round(src_h * scale)) // 2 * 2)
    crop_h = min(scaled_h, zone_h)
    crop_x = max(0, (scaled_w - out_w) // 2)
    if facecam_rect and scaled_w > out_w:
        face_cx = float(facecam_rect.get("x", 0)) + float(facecam_rect.get("w", 0)) / 2
        crop_x = scaled_w - out_w if face_cx < src_w / 2 else 0
    return {"scaled_w": scaled_w, "scaled_h": scaled_h, "crop_w": out_w,
            "crop_h": crop_h, "crop_x": int(crop_x),
            "fill_fraction": round(crop_h / zone_h, 3)}


# --- 9. SEO (reference pattern) --------------------------------------------

_NUMBER_WORDS = {
    "one": "1", "two": "2", "three": "3", "four": "4", "five": "5",
    "six": "6", "seven": "7", "eight": "8", "nine": "9", "ten": "10",
    "eleven": "11", "twelve": "12", "fifteen": "15", "twenty": "20",
    "thirty": "30", "fifty": "50", "hundred": "100",
}
_CLAIM_NOUNS = (
    "stars", "star", "cops", "kills", "kill", "deaths", "tries", "try",
    "games", "game", "seconds", "second", "dollars", "bucks", "times",
    "ranks", "rank", "levels", "level", "wins", "win", "losses",
)
CLAIM_WORDS = (
    "IMPOSSIBLE", "INSANE", "CRAZY", "UNBELIEVABLE", "FIRST", "ONLY",
    "EVER", "ONE GAME", "ONE TRY", "NEVER", "WOW", "MOST", "BIGGEST",
)


def extract_claim_number(transcript_text, source_title=""):
    """A specific surprising number from the moment, or None.

    Only numbers actually present in the transcript or the source title
    (digits, or number words like "five"), paired with a claim noun
    (stars, cops, kills, tries...). Never invents a number.
    Returns (number_str, noun) — e.g. ("5", "stars").
    """
    text = f"{transcript_text or ''} {source_title or ''}"
    # Digits first, with a nearby claim noun.
    for match in re.finditer(r"\b(\d{1,4})\s*(%|percent)?\s*([A-Za-z]+)?\b", text):
        number, pct, noun = match.group(1), match.group(2), (match.group(3) or "")
        if pct:
            return (f"{number}%", "")
        if noun.lower() in _CLAIM_NOUNS:
            return (number, noun.lower())
        # A bare big number next to nothing is still a claim.
        if int(number) >= 10:
            return (number, "")
    # Number words ("five stars").
    lowered = text.lower()
    for word, digit in _NUMBER_WORDS.items():
        match = re.search(
            r"\b" + re.escape(word) + r"\b\s*([A-Za-z]+)?", lowered)
        if match:
            noun = (match.group(1) or "")
            if noun in _CLAIM_NOUNS:
                return (digit, noun)
    return None


_GTA_RE = re.compile(
    r"\bgta\s*6\b|\bgta\s*vi\b|\bgta6\b"
    r"|\bgrand\s+theft\s+auto\s*(6|vi)?\b", re.IGNORECASE)


def detected_game(topic):
    """Game name from the actual detected topic, never the creator list.

    Run #57: a GTA 6 clip from TheBurntPeanut was described as
    "ARC Raiders" because that is the first game in his creators.json
    entry. When the candidate passed the GTA 6 gate (gta_relevant) or
    its own source title/description/tags say GTA 6, the game IS
    Grand Theft Auto VI whatever topic["game"] claims. Otherwise the
    topic's own game stands; with none, a generic label — never an
    invented other game.
    """
    topic = topic or {}
    text = " ".join(str(topic.get(k, "") or "") for k in
                    ("source_title", "source_description", "description",
                     "title"))
    tags = topic.get("tags") or []
    text += " " + " ".join(str(t) for t in tags)
    if topic.get("gta_relevant") is True or _GTA_RE.search(text):
        return "Grand Theft Auto VI"
    game = str(topic.get("game", "") or "").strip()
    return game or "Gaming"


def ai_title(topic):
    """AI-written title (Gemini/Groq) under any of its historical keys."""
    topic = topic or {}
    for key in ("ai_title", "gemini_title", "groq_title"):
        title = str(topic.get(key, "") or "").strip()
        if title:
            return title
    return ""


def build_reference_title(topic, moment=None, today=None):
    """Bold claim + specific surprising number, like the reference.

    Reference: "I ranked up 1593% in ONE GAME". The number must come
    from the moment itself (transcript / source title) — never invented.
    Without a number, a claim title ("He did the IMPOSSIBLE in GTA 6").
    Capped at YouTube's 100-character title limit. The no-AI-title
    fallback also carries the series episode ("GTA 6 Daily Moment #N",
    18 Dec 2026: Q6SAkM9ptO0's fallback title had no episode number
    while its description did).
    """
    creator = str(topic.get("creator_name", "") or "").strip()
    game = detected_game(topic)
    # AI-written title (Gemini/Groq, Krishna 12 Dec 2026) wins when
    # present — it is built from what the AI actually saw in the moment.
    # Run #57: it must be the UPLOAD title, not only the thumbnail text.
    ai = strengthen_title(ai_title(topic), detected_game(topic))
    if ai:
        title = f"{ai} | {creator}" if creator and creator.lower() not in ai.lower() else ai
        return title[:100].rsplit(" ", 1)[0] if len(title) > 100 else title
    transcript = ""
    source_title = str(topic.get("source_title", "") or "").strip()
    if moment:
        transcript = str(moment.get("transcript_excerpt", "") or "")
    claim = extract_claim_number(transcript, source_title)
    if claim:
        number, noun = claim
        if noun:
            title = f"He got {number} {noun.upper()} in ONE GAME"
        elif number.endswith("%"):
            title = f"He ranked up {number} in ONE GAME"
        else:
            title = f"{number} in ONE GAME — {game}"
    else:
        title = f"He did the IMPOSSIBLE in {game}"
    if creator:
        title = f"{title} | {creator}"
    # Series episode in the fallback title too (18 Dec 2026); the
    # suffix is never truncated away by the 100-char cap.
    suffix = f" | {series_tag(today)}"
    if len(title) + len(suffix) > 100:
        cut = title[:100 - len(suffix)]
        title = cut.rsplit(" ", 1)[0] if " " in cut else cut
    return title + suffix



# --- Subscriber growth: series identity (16 Dec 2026 research) -----------
# Shorts convert ~0.05-0.5% of views to subs; entertainment worst.
# Biggest lever: a NAMED daily series + specific subscribe promise, so
# the viewer can predict tomorrow's video. Every upload is an episode.
SERIES_NAME = "GTA 6 Daily Moment"
SERIES_PROMISE = "One insane GTA 6 moment every single day"
SERIES_START = "2026-12-17"  # episode 1


def series_episode(today=None):
    """3/day from 18 Dec: ep1 = 17 Dec keeper; then 3 episodes/day in
    slot order 06:30, 19:30, 22:30 IST (deterministic, no state)."""
    import os
    from datetime import date, datetime, timedelta, timezone
    start = date.fromisoformat(SERIES_START)
    cur = today or datetime.now(timezone(timedelta(hours=5, minutes=30))).date()
    days = (cur - start).days
    if days <= 0:
        return 1
    slots = ("06:30", "19:30", "22:30")
    slot = os.getenv("PUBLISH_SLOT_IST", "22:30").strip()
    idx = slots.index(slot) if slot in slots else 2
    return 2 + (days - 1) * 3 + idx


def series_tag(today=None):
    return f"{SERIES_NAME} #{series_episode(today)}"

def build_reference_description(topic):
    """Ultra SEO description (Krishna 15 Dec 22:23): hook + keywords
    (game + creator + moment) + question + hashtags + credit.
    Nothing invented: game/creator/moment come from the topic."""
    creator = str(topic.get("creator_name", "") or "").strip()
    game = detected_game(topic)
    hook = strengthen_title(ai_title(topic), game)
    tag_game = re.sub(r"[^A-Za-z0-9]", "", game)
    tag_creator = re.sub(r"[^A-Za-z0-9]", "", creator)
    lines = []
    if hook:
        lines.append(hook)
    lines.append(
        f"The funniest {game} moment with {creator} — watch till the end!"
        if creator else f"The funniest {game} moment — watch till the end!")
    lines.append("What would YOU do here? 👇")
    lines.append(f"🎮 {series_tag()} — {SERIES_PROMISE}. Subscribe so you never miss tomorrow's moment! 🔔")
    tags = ["#Shorts", f"#{tag_game}", "#gaming", "#funny", "#viral"]
    if tag_game.lower() in ("gta6", "grandtheftautovi"):
        tags += ["#GTAVI", "#GTA"]
    if tag_creator:
        tags.append(f"#{tag_creator}")
    tags.append("#clips")
    lines.append(" ".join(tags))
    if creator:
        lines.append(f"Gameplay: {creator}")
    return "\n".join(lines)


def build_seo_tags(topic):
    """Upload tags: game + creator + moment keywords (max 15)."""
    creator = str(topic.get("creator_name", "") or "").strip()
    game = detected_game(topic)
    tags = [game, f"{game} gameplay", f"{game} funny moments",
            "gaming shorts", "funny gaming", "viral shorts",
            "GTA 6 daily", "PixelVice"]
    if game.lower().replace(" ", "") in ("gta6", "grandtheftautovi"):
        tags += ["GTA 6", "GTA VI", "Grand Theft Auto 6", "GTA 6 clips"]
    if creator:
        tags += [creator, f"{creator} funny", f"{creator} clips"]
    seen, out = set(), []
    for tag in tags:
        key = tag.lower()
        if key not in seen:
            seen.add(key)
            out.append(tag)
    return out[:15]


def build_pinned_comment(topic):
    """Pinned-comment text prepared at upload time."""
    creator = str(topic.get("creator_name", "") or "").strip()
    game = detected_game(topic)
    who = f"{creator} in {game}" if creator else game
    return (f"What would YOU do here? 😂 Best comment gets pinned!\n"
            f"🎮 {series_tag()}: {SERIES_PROMISE} — subscribe and "
            f"tomorrow\'s {who} moment lands in your feed first! 🔔")


def title_has_number_or_claim(title):
    """QC: the title must carry a specific number or a bold claim."""
    text = str(title or "")
    if re.search(r"\d", text):
        return True
    upper = text.upper()
    return any(word in upper for word in CLAIM_WORDS)


# --- 4. Big kinetic words ---------------------------------------------------

# Words that get the BIG centre-screen treatment (reference: "LET",
# "#1 VICTORY ROYALE", "UP TWICE", "OH") — spoken emphasis.
BIG_WORD_TERMS = (
    "oh", "wow", "no", "way", "let", "go", "look", "watch", "what",
    "yes", "god", "insane", "crazy", "impossible", "wait", "stop",
    "ha", "haha", "bro", "hey", "come", "on",
)


def emphasis_words(word_timings, title="", transcript_text=""):
    """Pick the BIG kinetic words from the creator's spoken words.

    ``word_timings``: Whisper word timestamps of the creator's speech.
    Returns up to 8 {word, start, end} — reaction words and the title's
    number/claim words, in spoken order. The LAST big word echoes the
    FIRST (loopable ending: the end line connects back to the opening,
    like the reference's "Let me see" bookend).
    """
    if not word_timings:
        return []
    title_words = set(re.sub(r"[^a-z0-9 ]", "", str(title or "").lower()).split())
    picked = []
    for word in word_timings:
        text = str(word.get("word", "") or "").strip()
        if not text:
            continue
        norm = re.sub(r"[^a-z0-9]", "", text.lower())
        if not norm:
            continue
        strong = norm in BIG_WORD_TERMS or norm in title_words or norm.isdigit()
        if strong:
            if picked and float(word.get("start", 0)) - picked[-1]["end"] < 0.8:
                continue
            picked.append({"word": text.upper(),
                           "start": float(word.get("start", 0)),
                           "end": float(word.get("end", 0))})
        if len(picked) >= 8:
            break
    if not picked:
        # No reaction word at all: the first spoken word is the hook.
        first = word_timings[0]
        picked.append({"word": str(first.get("word", "")).strip().upper(),
                       "start": float(first.get("start", 0)),
                       "end": float(first.get("end", 0))})
    if len(picked) >= 2:
        # Loopable ending: the last big word echoes the first.
        picked[-1] = {**picked[-1], "word": picked[0]["word"]}
    return picked


HOOK_MAX_FIRST_EMPHASIS_S = 5.0
HOOK_RECUT_LEAD_S = 2.0


def hook_recut(word_timings, title, duration, min_remaining=15.0):
    """Pre-render hook fix (21 Dec 2026 run #97).

    Three of four finalists rendered fully, then died on "hook too
    late" (first emphasis word at 14.2s / 6.3s / 8.1s, gate max 5s) --
    the word timings were known BEFORE the render, so the expensive
    render was wasted and the pool emptied. Decide here instead:

    - first emphasis within 5s: (0.0, word_timings, "") -- render as-is;
    - emphasis late but a continuous cut starting ~2s before it still
      leaves >= ``min_remaining`` seconds and >= 8 caption words:
      (offset, shifted_word_timings, "") -- start the cut at the peak,
      payoff to the end unchanged, captions shifted with the cut;
    - otherwise: (None, None, reason) -- reject BEFORE rendering so
      the next tournament candidate gets the slot attempt.

    The 5s hook standard itself is unchanged; empty still beats weak.
    """
    words = list(word_timings or [])
    emphasis = emphasis_words(
        words, title, " ".join(str(w.get("word", "")) for w in words))
    if not emphasis:
        return 0.0, words, ""
    first = float(emphasis[0]["start"])
    if first <= HOOK_MAX_FIRST_EMPHASIS_S:
        return 0.0, words, ""
    offset = round(first - HOOK_RECUT_LEAD_S, 3)
    remaining = float(duration or 0) - offset
    if remaining < float(min_remaining):
        return None, None, (
            f"hook too late — first emphasis word at {first:.1f}s "
            f"(strict gate max {HOOK_MAX_FIRST_EMPHASIS_S:.0f}s) and a "
            f"re-cut would leave only {remaining:.1f}s "
            f"(< {float(min_remaining):.0f}s); rejected before render")
    shifted = []
    for word in words:
        start = float(word.get("start", 0) or 0)
        end = float(word.get("end", 0) or 0)
        if end <= offset:
            continue
        shifted.append({**word,
                        "start": round(max(0.0, start - offset), 3),
                        "end": round(end - offset, 3)})
    if len(shifted) < 8:
        return None, None, (
            f"hook too late — first emphasis word at {first:.1f}s and a "
            f"re-cut leaves only {len(shifted)} caption words; "
            f"rejected before render")
    return offset, shifted, ""


_HOOK_WORDS = ("gta", "impossible", "insane", "crazy", "screamed", "broke",
               "never", "first", "worst", "best", "fastest", "secret",
               "gone", "over", "died", "killed", "ran", "caught", "lost",
               "won", "why", "how", "what", "wait", "nobody", "everyone")


def title_hook_ok(title):
    """Bold claim / curiosity / number / GTA present in the title?"""
    text = str(title or "").lower()
    return bool(any(ch.isdigit() for ch in text)
                or any(w in text for w in _HOOK_WORDS)
                or "!" in text or "?" in text)


def strengthen_title(title, game=""):
    """Append the game hook when an AI title has no claim/curiosity.

    15 Dec 2026: 'He screamed for his dog then mag-dumped him' had no
    GTA/number hook and started at 3 views. Never invents a claim —
    only names the actual game.
    """
    title = str(title or "").strip()
    if not title or title_hook_ok(title):
        return title
    game = str(game or "").strip()
    if game and game.lower() not in title.lower() and len(title) + len(game) + 4 <= 90:
        return f"{title} in {game}"
    return title
