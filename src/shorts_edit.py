import json
import math
import os
import random
import re
import struct
import subprocess
import tempfile
import time
import wave
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageFilter

# ULTRA MAX profile (9 Dec 2026): 60 s, vertical 9:16, 1080x1920, 60 FPS.
W, H, FPS = 1080, 1920, 60

# MrBeast-style edit (owner-approved 2026-12-07): 32 fast beats, big kinetic
# captions, aggressive punch zooms, a slam-in hook on scene 1, and
# cut-aligned procedural sound. No new dependencies, no external assets.
BEAT_COUNT = 32

# Caption sizes (MrBeast upgrade): HUD caption was 43, now 58; graphic-card
# title was 82, now 96; the scene-1 hook title is 110.
HOOK_TITLE_SIZE = 110
CARD_TITLE_SIZE = 96
CARD_BODY_SIZE = 48
HUD_HEADLINE_SIZE = 58
HUD_CAPTION_SIZE = 58


def motion_preset_for_scene(index):
    """Alternate fast punch-ins and punch-outs so consecutive beats feel different."""
    presets = ("punch_in_left", "punch_out_right", "punch_in_right", "punch_out_left")
    return presets[(int(index) - 1) % len(presets)]


def _zoompan_filter(index, width=W, height=H, frames=None):
    """Aggressive punch zoom: 1.00 -> ~1.14 inside one scene.

    zoompan's `on` is the output frame counter, so the zoom is deterministic
    per frame. Punch-ins and punch-outs alternate across scenes. The output
    size follows the render's target resolution. At 60 fps a beat has ~2.4x
    the frames of the old 25 fps cut, so when ``frames`` is given the zoom
    step is 0.14/frames (the zoom completes over the beat instead of
    slamming to the cap in the first half-second); the wobble periods are
    scaled the same way. Without ``frames`` the legacy 0.004 step is kept.
    """
    preset = motion_preset_for_scene(index)
    step = 0.14 / max(1, int(frames)) if frames else 0.004
    if preset.startswith("punch_in"):
        zoom = f"min(1+on*{step:.6f},1.14)"
    else:
        zoom = f"max(1.14-on*{step:.6f},1.0)"
    fscale = FPS / 25.0
    if preset in ("punch_in_left", "punch_out_left"):
        x, y = (f"iw/2-(iw/zoom/2)+sin(on/{45 * fscale:.0f})*18",
                f"ih/2-(ih/zoom/2)+cos(on/{55 * fscale:.0f})*24")
    else:
        x, y = (f"iw/2-(iw/zoom/2)-sin(on/{41 * fscale:.0f})*24",
                f"ih/2-(ih/zoom/2)+cos(on/{49 * fscale:.0f})*16")
    return f"zoompan=z='{zoom}':x='{x}':y='{y}':d=1:s={int(width)}x{int(height)}:fps={FPS}"


def _motion_filter(index, width=W, height=H, frames=None, steady=False):
    """Per-scene camera motion.

    Legacy beat edit: aggressive punch zoom (see _zoompan_filter).
    Steady (reference copy, Krishna 12 Dec 2026): NO motion at all —
    one continuous shot exactly like the live stream / reference, so
    the screen stays in one place ("screen ek jagah tiki hui nahi hai"
    was his complaint about the punch zooms + cuts). A plain scale to
    the zone size; the only motion is the source's own.
    """
    if steady:
        return f"scale={int(width)}:{int(height)}:flags=lanczos"
    return _zoompan_filter(index, width, height, frames=frames)


def scene_duration_for(duration, beat_count=BEAT_COUNT):
    """Scene length snapped to a whole number of frames at FPS.

    A fractional-frame scene (e.g. 45 s / 32 beats = 1.40625 s) makes the
    segment container longer than its frames, and the concat step then
    drifts the frame rate off 25 fps. Snapping keeps the frame count and
    the container duration in exact agreement.
    """
    frames = max(1, round(duration / max(1, beat_count) * FPS))
    return frames / FPS


def split_narration_captions(script, beat_count):
    """Split narration into caption chunks for the 32-scene edit.

    Ultra-max fix (9 Dec 2026): the old split cut the script into equal
    word counts, so captions ended mid-phrase ("is worth a closer",
    "VI. IShowSpeed posted a"). Each beat now shows the complete phrase
    covering that beat's position, so a phrase may span two beats but is
    never cut mid-phrase. Implemented in src.content_gates so the same
    rule is unit-tested and reused by the QC gate.
    """
    try:
        from .content_gates import split_narration_captions as _split
    except ImportError:
        from content_gates import split_narration_captions as _split
    return _split(script, beat_count)


def uses_gameplay(index, total, has_gameplay):
    """Keep only the opening/setup and closing beats as designed graphic cards."""
    return bool(has_gameplay) and index not in {1, 3, total - 2, total}


# Every ffmpeg/ffprobe call in the render path gets a timeout and a
# START/DONE print (runs #42/#43, 11 Dec 2026): a hung subprocess used to
# sit silently until the 55-min platform step timeout, with no clue which
# call had stalled. A timeout here fails fast with a readable cause.
FFMPEG_SEGMENT_TIMEOUT = 600
FFMPEG_ASSEMBLY_TIMEOUT = 900
FFMPEG_CAPTION_TIMEOUT = 900
FFMPEG_MIX_TIMEOUT = 900
FFMPEG_MEASURE_TIMEOUT = 120
FFPROBE_TIMEOUT = 60


def _run(cmd, timeout=None, label=None):
    """Run an ffmpeg/ffprobe command, bounded by ``timeout`` seconds.

    Prints START/DONE with elapsed time so a stall is visible at once in
    the run log. On timeout raises RuntimeError naming the step instead of
    hanging until the platform kills the job. A non-zero exit still raises
    CalledProcessError (the slow-motion fallback in render_heavy_short
    depends on that).
    """
    name = label or " ".join(str(part) for part in cmd[:4])
    print(f"START {name}...", flush=True)
    start = time.time()
    try:
        subprocess.run(cmd, check=True, stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, timeout=timeout)
    except subprocess.CalledProcessError as exc:
        # Never swallow ffmpeg's reason (13 Dec 2026: segment 1 failed
        # with only the command line in the log). Print the tail.
        tail = (exc.stderr or b"")
        if isinstance(tail, bytes):
            tail = tail.decode(errors="replace")
        print(f"FAILED {name}: ffmpeg stderr tail:\n{tail[-2000:]}",
              flush=True)
        raise
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(
            f"Timed out after {timeout}s: {name}") from exc
    print(f"DONE {name} in {time.time() - start:.1f}s", flush=True)


def _font(size, bold=True):
    paths = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
    ]
    for path in paths:
        if Path(path).exists():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def _fit_lines(draw, text, font, max_width, max_lines=3):
    words, lines, line = str(text).split(), [], ""
    for word in words:
        candidate = (line + " " + word).strip()
        if draw.textbbox((0, 0), candidate, font=font)[2] <= max_width:
            line = candidate
        else:
            if line:
                lines.append(line)
            line = word
    if line:
        lines.append(line)
    return lines[:max_lines]


def _draw_beat_text(d, headline, caption, index, total, footage):
    """Draw one beat's headline (+ card paragraph) at the exact positions
    _make_visual used. Headlines are rendered as a separate transparent
    PNG and overlaid AFTER the xfade (see headline_overlay_filters), so
    two headlines never cross-dissolve into each other — the ghosting seen
    on 10 Dec 2026, where the old and new headline were both visible for
    the 0.25 s xfade. _make_visual draws the same text when
    include_text=True (the default, kept for existing callers/tests).
    """
    if footage:
        headline_font = _font(HUD_HEADLINE_SIZE)
        for j, line in enumerate(_fit_lines(d, headline.upper(), headline_font, 900, 2)):
            d.text((78, 177 + j * 70), line, font=headline_font, fill=(255, 255, 255, 255), stroke_width=4, stroke_fill=(0, 0, 0, 255))
    else:
        hook = index == 1
        title_font = _font(HOOK_TITLE_SIZE if hook else CARD_TITLE_SIZE)
        body_font = _font(CARD_BODY_SIZE)
        title_step = 132 if hook else 118
        y = 600
        for line in _fit_lines(d, headline.upper(), title_font, 880, 4):
            d.text((78, y), line, font=title_font, fill=(255, 255, 255, 255), stroke_width=6 if hook else 4, stroke_fill=(0, 0, 0, 255))
            y += title_step
        y += 38
        for line in _fit_lines(d, caption, body_font, 880, 3):
            d.text((88, y), line, font=body_font, fill=(218, 232, 248, 255), stroke_width=2, stroke_fill=(0, 0, 0, 180))
            y += 68


def _make_headline_png(path, headline, caption, index, total, footage=False, width=W, height=H):
    """Transparent PNG with only the beat's headline (+ card paragraph).

    Overlaid after the xfade with a hard enable window per scene (see
    headline_overlay_filters), so the headline switches instantly at the
    cut instead of cross-dissolving with the previous beat's headline.
    Drawn at the same 1080x1920 canvas and resized the same way as
    _make_visual, so the text lands at exactly the same pixels.
    """
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    _draw_beat_text(ImageDraw.Draw(img), headline, caption, index, total, footage)
    if (width, height) != (W, H):
        img = img.resize((int(width), int(height)), Image.LANCZOS)
    img.save(path)


def _make_visual(path, headline, caption, index, total, footage=False, width=W, height=H, include_text=True, hud=True):
    """Draw one beat's HUD/card, at the render's target resolution.

    ``hud=False`` draws nothing (a transparent image): the PixelVice
    original look (Krishna, 10 Dec 2026) has no headline box, no labels
    and no progress bar — the frame looks like the creator's own video.

    The layout is drawn at the classic 1080x1920 canvas and resized to
    the target at the end: the same layout works for a 720p source or a
    2160x3840 source without re-laying-out every coordinate. The vertical
    gradient is built as a 1x256 strip and resized (the old per-pixel loop
    touched 2M pixels at 1080p and would touch 8.3M at 4K).
    """
    accent = [(0, 225, 255), (255, 65, 170), (255, 190, 45), (115, 255, 145)][(index - 1) % 4]
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0) if (footage or not hud) else (7, 10, 28, 255))
    d = ImageDraw.Draw(img)

    if not footage and hud:
        top, bottom = (5, 10, 32), (34, 8, 58)
        strip = Image.new("RGB", (1, 256))
        spx = strip.load()
        for y in range(256):
            t = y / 255
            pulse = int(8 * (1 + math.sin(t * 9 + index)))
            spx[0, y] = tuple(min(255, int(top[c] * (1-t) + bottom[c] * t + (pulse if c == 2 else pulse // 4))) for c in range(3))
        base = strip.resize((W, H), Image.BICUBIC)
        glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        gd = ImageDraw.Draw(glow)
        gd.ellipse((-330, 170 + index * 9, 650, 1180), fill=(*accent, 62))
        gd.ellipse((480, 850, 1420, 1900), fill=(255, 35, 155, 48))
        for k in range(9):
            y = 150 + k * 205
            gd.line((0, y + 260, W, y - 130), fill=(*accent, 30), width=8)
        glow = glow.filter(ImageFilter.GaussianBlur(100))
        img = Image.alpha_composite(base.convert("RGBA"), glow)
        d = ImageDraw.Draw(img)
        hook = index == 1
        border_width = 10 if hook else 5
        d.rounded_rectangle((46, 112, 1034, 1808), radius=52, outline=(*accent, 220), width=border_width)
        d.text((86, 190), "PIXELVICE  /  GAMING MOMENTS", font=_font(31), fill=(220, 245, 255, 255))
        d.text((86, 265), f"EDIT {index:02d} / {total:02d}", font=_font(26), fill=(*accent, 255))
        if hook:
            # Hook slam: thick accent bar above the title block so scene 1
            # reads instantly in the first second of the Short.
            d.rounded_rectangle((58, 540, 1022, 560), radius=10, fill=(*accent, 255))
        if include_text:
            _draw_beat_text(d, headline, caption, index, total, footage=False)
        d.rounded_rectangle((88, 1600, 992, 1620), radius=10, fill=(50, 58, 86, 255))
        d.rounded_rectangle((88, 1600, 88 + int(904 * index / total), 1620), radius=10, fill=(*accent, 255))
        d.text((88, 1680), "PIXELVICE  •  ORIGINAL GAMING COMMENTARY", font=_font(25), fill=(218, 230, 245, 255))
    else:
        # Original look (Krishna, 10 Dec 2026): no HUD at all — no headline
        # box, no labels, no progress bar. The frame is the creator's own
        # footage, lightly graded. The old HUD is kept behind hud=True for
        # the legacy card-split fallback (short windows).
        if hud:
            d.rounded_rectangle((42, 110, 1038, 330), radius=34, fill=(5, 8, 20, 190), outline=(*accent, 230), width=4)
            d.text((78, 137), f"PIXELVICE  /  {index:02d}", font=_font(26), fill=(*accent, 255))
            if include_text:
                _draw_beat_text(d, headline, caption, index, total, footage=True)
            d.rounded_rectangle((82, 1730, 998, 1745), radius=8, fill=(70, 75, 95, 220))
            d.rounded_rectangle((82, 1730, 82 + int(916 * index / total), 1745), radius=8, fill=(*accent, 255))

    if (width, height) != (W, H):
        img = img.resize((int(width), int(height)), Image.LANCZOS)
    img.save(path)


def _bed_events(duration, scene_count=BEAT_COUNT):
    """Cut-aligned sound events for the procedural bed.

    Returns a sorted list of (time_seconds, kind): a louder whoosh at every
    scene cut and a harder impact hit every 5 seconds.
    """
    if duration <= 0 or scene_count < 2:
        return []
    scene_duration = duration / scene_count
    events = []
    for cut in range(1, scene_count):
        events.append((round(cut * scene_duration, 3), "whoosh"))
    impact = 5.0
    while impact < duration:
        events.append((round(impact, 3), "impact"))
        impact += 5.0
    return sorted(events)


def _make_rising_audio_bed(path, duration, scene_count=BEAT_COUNT):
    """Fast, urgent, RISING music bed (reference copy, 11 Dec 2026).

    Like the reference's Vivaldi Presto: fast 16th-note arpeggio strings
    that climb in pitch and grow louder with the escalation, so a menu
    screen (or a quiet moment) still feels tense and triumphant. No
    external audio files — synthesised. Cut-aligned whooshes and 5 s
    impact hits are kept from the old bed. The amplitude ramps 0.5x ->
    1.0x and the arpeggio base frequency doubles across the duration.
    """
    sample_rate = 22050
    frames = max(1, int(sample_rate * duration))
    rng = random.Random(4107)
    scene_duration = duration / max(1, scene_count)
    # A-minor arpeggio, 16th notes at ~140 BPM, rising with the moment.
    note_ratios = (1.0, 1.189, 1.414, 2.0, 1.414, 1.189)
    note_duration = 60.0 / 140.0 / 4.0
    samples = []
    for n in range(frames):
        t = n / sample_rate
        rise = t / max(duration, 0.01)
        amp = 0.5 + 0.5 * rise
        base_freq = 220.0 * (2.0 ** rise)
        note_index = int(t / note_duration) % len(note_ratios)
        freq = base_freq * note_ratios[note_index]
        note_phase = (t % note_duration) / note_duration
        pluck = math.exp(-note_phase * 4.0)
        bed = amp * 0.10 * math.sin(2 * math.pi * freq * t) * pluck
        bed += amp * 0.04 * math.sin(2 * math.pi * freq * 2 * t) * pluck
        bed += 0.030 * math.sin(2 * math.pi * 55 * t) + 0.015 * math.sin(2 * math.pi * 82.4 * t)
        beat_phase = t % 0.5
        bed += 0.012 * math.sin(2 * math.pi * 110 * t) * max(0.0, 1.0 - beat_phase / 0.16)
        # Louder whoosh right on each scene cut.
        cut = round(t / scene_duration)
        cut_dt = t - cut * scene_duration
        if 0 <= cut_dt < 0.22 and 0 < cut < scene_count:
            env = math.sin(math.pi * cut_dt / 0.22) ** 2
            bed += (rng.random() * 2 - 1) * 0.13 * env
        # Harder impact hit every 5 seconds.
        impact_phase = t % 5.0
        if impact_phase < 0.18:
            bed += 0.20 * math.sin(2 * math.pi * 62 * impact_phase) * math.exp(-impact_phase * 22)
        value = max(-0.35, min(0.35, bed))
        samples.append(struct.pack("<h", int(value * 32767)))
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(b"".join(samples))


# Legacy name (the old bed was flat; the reference copy uses the rising
# bed above). Kept so older callers keep working.
_make_original_audio_bed = _make_rising_audio_bed


def probe_video_source(path):
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,width,height",
         "-show_entries", "format=duration", "-of", "json", str(path)],
        check=True, capture_output=True, text=True, timeout=FFPROBE_TIMEOUT
    )
    return json.loads(result.stdout)


def native_render_resolution(media_info, max_width=1080, max_height=1920,
                             facecam=False, strict=True):
    """Render resolution from the source's native resolution.

    Reference copy (Krishna, 11 Dec 2026): the Short is 1080x1920 60fps
    like the reference — NEVER below 720x1280, and NEVER a centre
    vertical crop of a landscape frame (that is what produced the
    202x360 disaster: a 640x360 live VOD cropped to 202x360).

    - Vertical sources keep native size, capped at 1080x1920.
    - Landscape 1080p+ WITH a facecam: 1080x1920 (two-part composite —
      facecam on top, gameplay below).
    - Landscape 1080p+ WITHOUT a facecam: 720x1280 (a full-frame
      1080x1920 crop would be a 1.78x fake upscale of the height).
    - Landscape 720p: 720x1280. 4K landscape: 1080x1920 (native).
    - Below 720p: raises ValueError when ``strict`` — the quality gate
      rejects the source instead of rendering a blurry Short. When
      ``strict`` is False (manual / smoke / user-clip paths), the old
      native vertical strip is returned. Dimensions are even
    (x264 requires it). Returns (width, height).
    """
    try:
        from .refcopy import render_resolution_for_source
    except ImportError:
        from refcopy import render_resolution_for_source
    return render_resolution_for_source(media_info, facecam=facecam, strict=strict)


def validate_gameplay_source(clip, media_info=None):
    path = Path(clip["path"])
    if not path.is_file():
        raise ValueError("Approved gameplay source file is missing.")
    start = float(clip["start_seconds"])
    end = float(clip["end_seconds"])
    if start < 0 or end <= start:
        raise ValueError("Approved clip has an invalid source time range.")
    info = media_info if media_info is not None else probe_video_source(path)
    streams = info.get("streams", [])
    if not any(stream.get("codec_type") == "video" for stream in streams):
        raise ValueError("Approved gameplay source has no video stream.")
    try:
        duration = float(info.get("format", {}).get("duration", 0))
    except (TypeError, ValueError):
        duration = 0.0
    if duration <= 0 or end > duration + 0.10:
        raise ValueError("Approved clip timecodes exceed the source media duration.")
    return duration


# Cinematic transitions (ULTRA MAX profile): cross-dissolve length.
TRANSITION_SECONDS = 0.25
# Speed ramp: the moment-peak beat plays at 2/3 speed (setpts 1.5x).
SLOWMO_FACTOR = 1.5


def _caption_font():
    """Bold font for the word-by-word captions (runner has DejaVu)."""
    for path in ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
                 "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf"):
        if Path(path).exists():
            return path
    raise RuntimeError("No bold font found for word captions.")


def _drawtext_escape(text):
    """Escape drawtext text (colons, percent, backslash).

    A straight apostrophe (') must NOT be escaped as \\' — ffmpeg's
    filtergraph parser misreads it and the quoting of the NEXT option
    breaks, so the whole 131-filter caption chain dies with
    "No such filter: '16.450'" (9 Dec 2026 e2e). The apostrophe is
    instead swapped for the typographic one (U+2019), which renders
    identically on screen and needs no escaping.
    """
    return (str(text).replace("\\", "\\\\").replace("'", "\u2019")
            .replace(":", "\\:").replace("%", "\\%"))


def big_word_filters(emphasis_words, width, height):
    """BIG bold white words with thick black outline, centre-screen.

    Reference copy (11 Dec 2026, item 4b — Krishna emphasized this
    again 11 Dec 23:29 IST, "same-to-same"): like "LET", "#1 VICTORY
    ROYALE", "UP TWICE", "OH" — the spoken emphasis words, big enough
    to carry the video even on mute. No background box (the reference
    has none — just the thick outline). The words are vertically
    centred on the middle of the screen, and long phrases shrink so
    they fit the frame width instead of running off the edge (a bold
    caps word averages ~0.62 em wide). ``emphasis_words`` is a list of
    {word, start, end} from src.refcopy.emphasis_words.
    """
    if not emphasis_words:
        return ""
    font = _caption_font()
    max_fontsize = max(90, int(height * 0.10))
    max_text_w = int(width * 0.95)
    parts = []
    for word in emphasis_words:
        start = float(word["start"])
        end = float(word["end"])
        if end <= start:
            end = start + 0.3
        text = _drawtext_escape(str(word["word"]).upper())
        fontsize = max_fontsize
        while fontsize > 40 and len(text) * 0.62 * fontsize > max_text_w:
            fontsize = int(fontsize * 0.85)
        y = int(height * 0.5 - fontsize / 2)
        parts.append(
            f"drawtext=fontfile={font}:text='{text}':fontsize={fontsize}:"
            f"fontcolor=white:borderw=8:bordercolor=black:"
            f"x=(w-text_w)/2:y={y}:enable='between(t,{start:.3f},{end + 0.35:.3f})'"
        )
    return ",".join(parts)


def word_caption_filters(word_timings, width, height, facecam_zone_h=0):
    """Small white auto-style word captions near the TOP.

    Reference copy (11 Dec 2026, item 4a — Krishna emphasized this
    again 11 Dec 23:29 IST, "same-to-same"): plain word-by-word
    captions, white with a thin black outline and NO background box,
    about a third the size of the BIG words, sitting near the top —
    just below the facecam zone when the two-part layout is on, near
    the top edge otherwise. One filter per word, enabled only while
    the word is spoken (held briefly into the gap so the caption never
    flickers). This replaces the old bottom-boxed MrBeast-style
    captions (10 Dec), which the reference-copy order supersedes.
    """
    if not word_timings:
        return ""
    font = _caption_font()
    fontsize = max(36, int(height * 0.032))
    if facecam_zone_h:
        y = int(facecam_zone_h + height * 0.02)
    else:
        y = int(height * 0.08)
    parts = []
    for index, word in enumerate(word_timings):
        start = float(word["start"])
        end = float(word["end"])
        if index + 1 < len(word_timings):
            end = min(float(word_timings[index + 1]["start"]), end + 0.35)
        if end <= start:
            end = start + 0.1
        text = _drawtext_escape(word["word"])
        parts.append(
            f"drawtext=fontfile={font}:text='{text}':fontsize={fontsize}:"
            f"fontcolor=white:borderw=2:bordercolor=black:"
            f"x=(w-text_w)/2:y={y}:enable='between(t,{start:.3f},{end:.3f})'"
        )
    return ",".join(parts)



CTA_TEXT = "SUBSCRIBE FOR THE NEXT GTA 6 MOMENT"
PILL_TEXT = "PIXELVICE  \u2022  GTA 6 DAILY"


def fit_drawtext_fontsize(text, desired, width, boxborderw=0, margin=48):
    """Largest fontsize <= desired whose rendered text + box fits width.

    18 Dec 2026 (xDG0vn3W-IQ): the CTA fontsize came from height alone
    (50 px), so the 34-char line ran off both edges of the 1080 frame
    and only "SCRIBE FOR TOMORROW'S GTA 6 MOM" showed. Measure the real
    font with PIL when available; fall back to a conservative
    0.72 em/char estimate for bold caps. ``margin`` is kept clear on
    BOTH sides, box padding included.
    """
    avail = max(50, int(width) - 2 * int(margin) - 2 * int(boxborderw))
    size = int(desired)
    try:
        from PIL import ImageFont
        font_path = _caption_font()
        # Floor 14, not 18: on a narrow frame an 18 px floor could
        # still overflow (18 Dec 2026 CTA clip, Q6SAkM9ptO0).
        while size > 14 and ImageFont.truetype(font_path, size).getlength(text) > avail:
            size -= 1
        return size
    except Exception:
        while size > 14 and len(text) * 0.72 * size > avail:
            size -= 1
        return size


def brand_filters(duration, width, height):
    """Series identity + subscribe CTA (16 Dec 2026 subscriber research).

    Viewers do not subscribe to a video with no author. Two small pills,
    inside the reference look: series name top-left at 2-4s (identity) — moved off the
    first 2s on 17 Dec: lkPQ_Hgraa0 held only 48%, and the pill
    competed with the hook in the swipe-decision window, and a specific next-moment CTA in the last 2.5s
    (3 videos/day since 18 Dec 2026, so "tomorrow" would be wrong)
    (the moment the subscribe decision happens). Never covers centre
    big words or captions.
    """
    if not duration or float(duration) < 6:
        return ""
    font = _caption_font()
    # Width-fit both pills: height alone overflowed the frame (18 Dec).
    small = fit_drawtext_fontsize(PILL_TEXT, max(30, int(height * 0.021)),
                                  width, boxborderw=12, margin=36)
    cta = fit_drawtext_fontsize(CTA_TEXT, max(34, int(height * 0.026)),
                                width, boxborderw=14, margin=48)
    end_start = max(0.0, float(duration) - 2.5)
    top = ("drawtext=fontfile={f}:text='" + PILL_TEXT + "':"
           "fontsize={s}:fontcolor=white:borderw=3:bordercolor=black:"
           "box=1:boxcolor=black@0.55:boxborderw=12:x=36:y={y}:"
           "enable='between(t,2.0,4.0)'").format(f=font, s=small, y=int(height*0.035))
    bottom = ("drawtext=fontfile={f}:text='" + CTA_TEXT + "':"
              "fontsize={s}:fontcolor=white:borderw=3:bordercolor=black:"
              "box=1:boxcolor=red@0.85:boxborderw=14:x=(w-text_w)/2:y={y}:"
              "enable='between(t,{a:.3f},{b:.3f})'").format(
                  f=font, s=cta, y=int(height*0.86), a=end_start, b=float(duration))
    return top + "," + bottom

def headline_overlay_filters(timeline, headline_paths, base_label="0:v"):
    """filter_complex fragment overlaying per-scene headline PNGs after the xfade.

    ``timeline`` is the edit-timeline scene list (start_seconds per scene);
    ``headline_paths`` the matching transparent headline PNGs, in scene
    order. Each headline is visible only for its scene's visible step
    (start_seconds .. next scene's start_seconds; the last scene runs to
    its end_seconds) and slides+fades in over 0.18 s, exactly like the old
    baked-in HUD — but the windows never overlap, so two headlines can
    never be on screen at once. The 10 Dec 2026 ghosting (old + new
    headline both visible during the 0.25 s xfade) is impossible by
    construction. ``base_label`` is the video label the first overlay
    starts from (usually "0:v"; the facecam-border overlay when one is
    present). Returns (filter_string, final_label); ("", "0:v") when
    there is nothing to overlay.
    """
    if not timeline or not headline_paths:
        return "", base_label
    parts = []
    prev = base_label
    for i, (row, _path) in enumerate(zip(timeline, headline_paths)):
        start = float(row["start_seconds"])
        if i + 1 < len(timeline):
            end = float(timeline[i + 1]["start_seconds"])
        else:
            end = float(row["end_seconds"])
        label = f"hl{i + 1}"
        out = f"vhl{i + 1}"
        parts.append(
            f"[{i + 1}:v]format=rgba,fade=t=in:st={start:.3f}:d=0.18:alpha=1[{label}];"
            f"[{prev}][{label}]overlay="
            f"x='if(lt(t-{start:.3f},0.18),-100+555.56*(t-{start:.3f}),0)':y=0:"
            f"enable='between(t,{start:.3f},{end:.3f})'[{out}]"
        )
        prev = out
    return ";".join(parts), prev


_LOUDNORM_JSON_RE = re.compile(r"\{[^{}]*\"input_i\"[^{}]*\}")


def measure_loudnorm(audio_path, target_i=-14.5, target_tp=-1.5, target_lra=11,
                     timeout=FFMPEG_MEASURE_TIMEOUT):
    """Measure a narration file's loudness for a linear loudnorm.

    Runs loudnorm's analysis pass only (no encode) and returns the
    measured_* values loudnorm needs for linear mode, or None when the
    measurement fails. Single-pass (dynamic) loudnorm must never run in
    the live mix graph — it stalled the final mix for ~50 min in run #43
    (11 Dec 2026) with no output at all. Linear mode is a plain gain.
    """
    cmd = ["ffmpeg", "-y", "-i", str(audio_path), "-af",
           f"loudnorm=I={target_i}:TP={target_tp}:LRA={target_lra}:print_format=json",
           "-f", "null", "-"]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        print("Loudnorm measurement timed out; mixing without loudnorm.", flush=True)
        return None
    if result.returncode != 0:
        print("Loudnorm measurement failed; mixing without loudnorm.", flush=True)
        return None
    match = _LOUDNORM_JSON_RE.search(result.stderr or "")
    if not match:
        print("Loudnorm measurement produced no JSON; mixing without loudnorm.", flush=True)
        return None
    try:
        measured = json.loads(match.group(0))
    except json.JSONDecodeError:
        print("Loudnorm measurement JSON unreadable; mixing without loudnorm.", flush=True)
        return None
    needed = ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset")
    if not all(key in measured for key in needed):
        print("Loudnorm measurement incomplete; mixing without loudnorm.", flush=True)
        return None
    return {key: measured[key] for key in needed}


def normalize_narration_audio(audio_path, duration, temp_root,
                              timeout=FFMPEG_MEASURE_TIMEOUT):
    """Normalise the narration to a clean 48 kHz stereo WAV of exactly ``duration``.

    The daily narration is an Edge TTS MP3 (24 kHz mono, unknown exact
    length). Feeding it raw into the mix left the voice chain's length
    and sample rate up to the decoder. A normalised WAV makes the mix
    input deterministic: exactly ``duration`` seconds (trimmed if longer,
    padded with silence if shorter), 48 kHz stereo. Returns the WAV path,
    or the original path when normalisation fails (with a warning).
    """
    out = Path(temp_root) / "voice_normalised.wav"
    cmd = ["ffmpeg", "-y", "-i", str(audio_path),
           "-af", f"atrim=duration={float(duration):.3f},apad=whole_dur={float(duration):.3f}",
           "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", str(out)]
    try:
        _run(cmd, timeout=timeout, label="normalise narration audio")
    except (RuntimeError, subprocess.CalledProcessError) as exc:
        print(f"Narration normalisation failed ({exc}); using the raw narration.", flush=True)
        return Path(audio_path)
    return out


def final_audio_mix_filters(duration, peak_start=None, peak_end=None,
                            loudnorm_measured=None):
    """filter_complex for the final mix: narration + game audio + SFX bed.

    The creator's voice must stay audible (Krishna, 10 Dec 2026: the old
    mix buried it — game audio at 0.30 with hard ducking, so the Short
    was almost all our narration). The game audio now runs at 0.55 with
    gentle ducking (threshold 0.06, ratio 3.5), and during the moment-peak
    window the narration dips to 0.45 so the creator's reaction comes
    through clean. The limiter caps the output at 0.84 (~-1.5 dB) so true peak stays
    under the -1 dBTP QC gate after the AAC encode (14 Dec 2026).

    Loudnorm (runs #42/#43, 11 Dec 2026): NEVER a single-pass loudnorm
    in this live graph. Single-pass loudnorm does its loudness analysis
    inline, with unbounded buffering, and the mix stalled for ~50 min
    after "Captions done." with no output. Pass ``loudnorm_measured``
    (from measure_loudnorm) and the filter runs in linear mode — a plain
    gain, no analysis, terminates deterministically. When it is None the
    mix skips loudnorm entirely (acompressor + limiter still guard the
    level) instead of risking the single-pass stall. amix uses
    duration=first (every input is exactly ``duration`` long) so the mix
    never waits on a straggler EOF the way duration=longest did.
    """
    if loudnorm_measured:
        loudnorm_filter = (
            "loudnorm=I=-14.5:TP=-1.5:LRA=11:"
            f"measured_I={loudnorm_measured['input_i']}:"
            f"measured_TP={loudnorm_measured['input_tp']}:"
            f"measured_LRA={loudnorm_measured['input_lra']}:"
            f"measured_thresh={loudnorm_measured['input_thresh']}:"
            f"offset={loudnorm_measured['target_offset']}:linear=true,"
        )
    else:
        loudnorm_filter = ""
    if peak_start is not None and peak_end is not None and peak_end > peak_start:
        voice_chain = (
            f"[voice]volume=0.45:enable='between(t,{peak_start:.3f},{peak_end:.3f})'[voiceout];"
        )
        voice_label = "voiceout"
    else:
        voice_chain = ""
        voice_label = "voice"
    return (
        "[0:a]volume=0.55,highpass=f=65[game_raw];"
        f"[1:a]highpass=f=75,acompressor=threshold=-19dB:ratio=2.8:attack=12:release=150,"
        f"{loudnorm_filter}apad=whole_dur={duration:.3f},asplit=3[voice][voicekey_game][voicekey_fx];"
        f"[2:a]volume=0.42,afade=t=in:st=0:d=0.8,afade=t=out:st={max(0, duration-1.2):.3f}:d=1.2[fxraw];"
        "[game_raw][voicekey_game]sidechaincompress=threshold=0.06:ratio=3.5:attack=20:release=300[duckedgame];"
        "[fxraw][voicekey_fx]sidechaincompress=threshold=0.025:ratio=8:attack=20:release=280[duckedfx];"
        # amix normalize=0: the default normalize=1 divides the sum by
        # the number of inputs (3) — a -9.5 dB cut that made run #44
        # measure -25 LUFS. The voice is already loudnormed to -16; the
        # mix must not re-attenuate it.
        f"{voice_chain}[{voice_label}][duckedgame][duckedfx]amix=inputs=3:duration=first:dropout_transition=2:normalize=0,alimiter=limit=0.84:level=false[a]"
    )


def final_audio_mix_filters_narration_free(duration, loudnorm_measured=None):
    """filter_complex for the final mix with ZERO AI narration.

    Reference copy (Krishna, 11 Dec 2026, FINAL): the AI voice is
    completely removed — it made the video totally bad. Only the
    creator's real voice + reactions + game audio (input 0, the
    assembled video's own audio) plus the rising music/SFX bed
    (input 1). The creator audio is loudnormed in linear mode (measured
    first, never single-pass) and the bed is ducked under it. amix uses
    duration=first so the mix never waits on a straggler EOF.
    """
    if loudnorm_measured:
        loudnorm_filter = (
            "loudnorm=I=-14.5:TP=-1.5:LRA=11:"
            f"measured_I={loudnorm_measured['input_i']}:"
            f"measured_TP={loudnorm_measured['input_tp']}:"
            f"measured_LRA={loudnorm_measured['input_lra']}:"
            f"measured_thresh={loudnorm_measured['input_thresh']}:"
            f"offset={loudnorm_measured['target_offset']}:linear=true,"
        )
    else:
        loudnorm_filter = ""
    # VOICE ENHANCER (Krishna, 11 Dec 2026, FINAL): the creator's voice
    # must be VERY LOUD, big and clearly understandable — sitting above
    # the game audio and the music bed, never buried under them. The
    # chain: noise reduction (afftdn) -> clarity/presence EQ -> mud cut
    # -> compressor (evens quiet and loud words) -> linear loudnorm ->
    # limiter at the mix output. The clip's audio is one mixed stream
    # (voice + game together), so the presence boost lifts the voice
    # band above the game rumble; the bed is sidechain-ducked under it.
    # HISS FIX (Krishna, 12 Dec 2026): the first test video hissed
    # ("puss piss ki voice"). Causes, measured: (1) the bed's white-
    # noise whoosh on every one of the 31 scene cuts — gone now that
    # the steady edit has one scene and no cuts; (2) the quiet creator
    # audio needs ~+17 dB to reach -14 LUFS, lifting its own hiss
    # floor; (3) a +4 dB presence boost and ratio-4 compression lifted
    # HF further, and the limiter's auto-level (level=true default)
    # boosted the mix back over 0 dBTP (+0.11 measured). Now: stronger
    # noise reduction (nr=15; measured overall 8 kHz+ RMS ~-47 dB vs
    # -44 before, pause hiss gated to ~-90 dB), presence +2 dB, ratio
    # 3, and alimiter level=false with a 0.84 ceiling (~-1.5 dB) so
    # true peak stays under 0 after the AAC encode. The voice stays
    # loud (loudnorm + the -14 LUFS final target) but clean, like the
    # live stream.
    voice_enhancer = (
        "highpass=f=80,afftdn=nr=15:nf=-30,"
        "equalizer=f=3000:width_type=o:width=1.5:g=2,"
        "equalizer=f=200:width_type=o:width=1:g=-3,"
        "acompressor=threshold=-18dB:ratio=3:attack=5:release=100,"
    )
    # Explicit asplit (the narration-mode mix already does this):
    # feeding [main] to BOTH the sidechaincompress and the amix without
    # a split cost ~15 dB in the 11 Dec verification render (the mix
    # measured -36.96 LUFS with the main chain alone at -16.22). The
    # voice key drives the ducking; the clean copy goes to the mix.
    # amix normalize=0: the default divides by the input count (-6 dB
    # for 2 inputs) — the voice is already loudnormed to -16 and must
    # not be re-attenuated (run #44's -25 LUFS had the same cause).
    return (
        "[0:a]" + voice_enhancer +
        f"{loudnorm_filter}apad=whole_dur={duration:.3f},asplit=2[main][mainkey];"
        f"[1:a]volume=0.38,afade=t=in:st=0:d=0.8,"
        f"afade=t=out:st={max(0, duration-1.2):.3f}:d=1.2[fxraw];"
        "[fxraw][mainkey]sidechaincompress=threshold=0.025:ratio=8:attack=20:release=280[duckedfx];"
        "[main][duckedfx]amix=inputs=2:duration=first:dropout_transition=2:normalize=0,alimiter=limit=0.84:level=false[a]"
    )


def _loudness_gain_pass(path, gain, timeout, label):
    """One measured-gain correction pass; True when the file was replaced.

    Limiter ceiling 0.84 (~-1.5 dB), the same ceiling the voice chain
    uses. The old 0.60 ceiling (~-4.4 dB) ate the correction gain on
    peaky audio and could leave the file QUIETER than before the pass
    (21 Dec 2026 run #97: -14.69 LUFS, +0.69 dB applied, final
    -15.04 LUFS, QC-rejected outside the -15..-12 gate).
    """
    tmp = path.with_suffix(".loud.mp4")
    try:
        _run(["ffmpeg", "-y", "-i", str(path),
              "-map", "0:v", "-map", "0:a",
              "-af", f"volume={gain:.2f}dB,alimiter=limit=0.84:level=false",
              "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
              "-ar", "48000", "-ac", "2", str(tmp)],
             timeout=timeout, label=label)
    except (RuntimeError, subprocess.CalledProcessError) as exc:
        print(f"Loudness correction failed ({exc}); leaving the mix as-is.",
              flush=True)
        return False
    tmp.replace(path)
    return True


def apply_loudness_target(path, target_i=-14.0, timeout=FFMPEG_MEASURE_TIMEOUT,
                          max_passes=4):
    """Bring a finished MP4's integrated loudness to ~``target_i`` LUFS.

    Measure -> gain -> re-measure, looping (bounded) until the file is
    within 0.4 LUFS of target with true peak <= -1 dBTP. A single pass
    is not enough: the limiter eats part of the gain on peaky audio,
    so the old two-pass version could stop at -15.04 LUFS (run #97)
    and lose a good candidate to the QC loudness gate. The gate itself
    is unchanged; the audio is corrected to meet it.
    Returns the final measured integrated LUFS, or None when it could
    not be measured (the QC loudness check then decides).
    """
    path = Path(path)
    last_i = None
    for pass_no in range(1, max_passes + 1):
        measured = measure_loudnorm(path, target_i=target_i)
        if measured is None:
            if last_i is None:
                print("Final loudness could not be measured; leaving the "
                      "mix as-is.", flush=True)
            return last_i
        try:
            input_i = float(measured["input_i"])
        except (TypeError, ValueError):
            print("Final loudness unreadable; leaving the mix as-is.",
                  flush=True)
            return last_i
        last_i = round(input_i, 2)
        try:
            input_tp = float(measured["input_tp"])
        except (KeyError, TypeError, ValueError):
            input_tp = None
        gain = float(target_i) - input_i
        tp_ok = input_tp is None or input_tp <= -1.0
        if abs(gain) < 0.4 and tp_ok:
            return last_i
        if not tp_ok:
            # Bring true peak to about -1.5 dBTP even when integrated
            # loudness is already on target; the limiter ceiling in
            # the pass enforces the same bound.
            gain = min(gain, -1.5 - input_tp)
        gain = max(-12.0, min(12.0, gain))
        print(f"Final loudness {input_i:.2f} LUFS; applying {gain:+.2f} dB "
              f"to reach {target_i:.1f} LUFS (pass {pass_no}).", flush=True)
        if not _loudness_gain_pass(path, gain, timeout,
                                   f"loudness target pass {pass_no}"):
            return last_i
    # Final verify after the last pass so the reported number is the
    # file's real loudness, never an assumed input+gain.
    measured = measure_loudnorm(path, target_i=target_i)
    if measured is not None:
        try:
            return round(float(measured["input_i"]), 2)
        except (TypeError, ValueError):
            pass
    return last_i


def apply_loudness_target_once(path, target_i, input_i, timeout):
    """Back-compat single correction pass (see apply_loudness_target)."""
    path = Path(path)
    gain = max(-6.0, min(6.0, float(target_i) - float(input_i)))
    if not _loudness_gain_pass(path, gain, timeout, "loudness target pass 2"):
        return round(float(input_i), 2)
    again = measure_loudnorm(path, target_i=target_i)
    if again is not None:
        try:
            return round(float(again["input_i"]), 2)
        except (TypeError, ValueError):
            pass
    return round(float(input_i) + gain, 2)


def _layout_for(duration, distinct_window, footage_beats, beat_count=BEAT_COUNT):
    """(transition, scene_duration) for a given footage-beat count.

    Cinematic transitions: beats cross-dissolve, so each segment is a
    little longer than the visible step (segment = step + transition).
    The transition shrinks when the window is short, so the no-loop
    rule still holds. With a 60s window the full 0.25s dissolve fits;
    with a 25s window it drops to ~0.11s; below 0.05s the edit uses
    hard cuts.
    """
    transition = 0.0
    if distinct_window > 0 and footage_beats > 0:
        max_transition = (distinct_window * beat_count / footage_beats - duration) / max(1, beat_count - 1)
        transition = min(TRANSITION_SECONDS, max(0.0, max_transition))
        if transition < 0.05:
            transition = 0.0
        transition = round(transition, 2)
    scene_duration = scene_duration_for(duration + (beat_count - 1) * transition, beat_count)
    return transition, scene_duration


def _original_mode_for(duration, distinct_window, beat_count=BEAT_COUNT, has_gameplay=True):
    """Decide whether the render can be all-footage original (Krishna, 10 Dec 2026).

    Original look: no headline box, no labels, no progress bar, no graphic
    cards — every beat is real gameplay, so the video looks like the
    creator's own video. The channel's purpose is the best moment, to save
    the audience watching the whole live stream or full video.

    All-footage needs the distinct window to cover every beat (the no-loop
    gate); when the window is too short, the card split is used so the
    duration still fills without looping. The daily moment path always has
    window == duration, so it always renders original. Returns
    (original_mode, footage_beats, transition, scene_duration).
    """
    if not has_gameplay:
        transition, scene_duration = _layout_for(duration, distinct_window, 0, beat_count)
        return False, 0, transition, scene_duration
    transition, scene_duration = _layout_for(duration, distinct_window, beat_count, beat_count)
    # The slow-motion beat (the middle footage beat) consumes only
    # scene_duration / SLOWMO_FACTOR of source, so the footage fits when
    # (beat_count - 1) * scene_duration + scene_duration / SLOWMO_FACTOR
    # is inside the window. Counting that beat at full length wrongly
    # rejected short moments into the card split: a 27 s window needs
    # 27.2 s at full length but only 26.92 s with the slow-mo saving —
    # run #42 (11 Dec 2026) rendered cards + headline boxes on a daily
    # moment that should have been all-footage original.
    footage_seconds = ((beat_count - 1) * scene_duration
                       + scene_duration / SLOWMO_FACTOR) if beat_count > 0 else 0.0
    if distinct_window + 0.10 >= footage_seconds:
        return True, beat_count, transition, scene_duration
    # Window too short for all-footage: card split (legacy).
    footage_beats = sum(1 for i in range(1, beat_count + 1) if uses_gameplay(i, beat_count, True))
    transition, scene_duration = _layout_for(duration, distinct_window, footage_beats, beat_count)
    return False, footage_beats, transition, scene_duration


def caption_pass_command(assembled_video, headline_paths, chain, out_label,
                         captioned_video, duration, extra_loop_inputs=None):
    """ffmpeg command for the headline-overlay + word-caption pass.

    The headline PNGs are ``-loop 1`` inputs: they never send EOF. Without
    an output ``-t`` the filter graph keeps emitting frames past the end
    of the video and the encode never terminates — run #42 (11 Dec 2026)
    hung here for 55 min on a 27 s card-split render (the partial output
    was already 52.6 s long when killed). The ``-t`` bounds the output to
    the video duration, so the pass always ends; the segment renders and
    the final mix already carry their own ``-t``. ``duration`` is the
    Short's target length in seconds. Extra loop inputs (e.g. the
    facecam border PNG) are appended after the headline PNGs, so their
    input index is 1 + len(headline_paths) + position within
    ``extra_loop_inputs``.
    """
    inputs = ["-i", str(assembled_video)]
    for headline_png in headline_paths:
        inputs += ["-loop", "1", "-i", str(headline_png)]
    for extra in extra_loop_inputs or []:
        inputs += ["-loop", "1", "-i", str(extra)]
    return (["ffmpeg", "-y"] + inputs + [
        "-filter_complex", chain,
        "-map", f"[{out_label}]", "-map", "0:a",
        "-t", f"{float(duration):.3f}",
        "-r", str(FPS), "-c:v", "libx264", "-preset", "veryfast", "-crf", "19",
        "-c:a", "copy", str(captioned_video)])


def _make_facecam_mask(path, width, zone_h):
    """RGBA rounded-rect mask for the facecam zone (alpha = opaque).

    Used with alphamerge to round the facecam video's corners, like the
    reference's rounded facecam box.
    """
    img = Image.new("RGBA", (int(width), int(zone_h)), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((6, 6, int(width) - 6, int(zone_h) - 6), radius=36,
                        fill=(255, 255, 255, 255))
    img.save(path)


def _make_facecam_border(path, width, height, zone_h):
    """Transparent full-frame PNG with the glowing orange facecam border.

    Like the reference: the facecam box at the top carries a glowing
    orange/yellow border. Overlaid for the whole video in the caption
    pass (one -loop 1 input, bounded by the pass's -t).
    """
    img = Image.new("RGBA", (int(width), int(height)), (0, 0, 0, 0))
    glow = Image.new("RGBA", (int(width), int(height)), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.rounded_rectangle((4, 4, int(width) - 4, int(zone_h) - 4), radius=40,
                         outline=(255, 176, 58, 255), width=14)
    glow = glow.filter(ImageFilter.GaussianBlur(12))
    img = Image.alpha_composite(img, glow)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((10, 10, int(width) - 10, int(zone_h) - 10), radius=36,
                        outline=(255, 176, 58, 255), width=8)
    img.save(path)


def premium_grade_filters(face=False):
    """Permanent premium filters (Krishna, 11 Dec 2026 FINAL, item 12).

    Applied to EVERY video, on every segment, in one pass (no extra
    encode generation):
    (1) "4K" upscale + sharpen — the scale step uses lanczos (set at the
        scale= call) and this chain ends with an unsharp mask.
    (2) Face detail/clarity — hqdn3d denoise (smooth skin, less
        compression noise) + sharpening, so the creator's face reaction
        is crystal clear. Stronger on the facecam stream, lighter on
        gameplay; the face grade is gentler on colour so skin stays
        natural.
    (3) Premium colour grade — richer saturation and contrast (eq) plus
        a warm cinematic colour balance.
    (4) Contrast-adaptive sharpening (cas) — a subtle clarity boost
        that crisps edges without the halos of a plain unsharp.
    Order: denoise first (never sharpen noise), then grade, then cas,
    then unsharp, then vignette. Honest limit: these ENHANCE a good
    source — they cannot create real 4K detail from a 360p source, which
    is why the >=720p quality gate (refcopy) rejects low-res sources.
    """
    # v2 (15 Dec 2026, Krishna: next-level quality, open-source only).
    # Researched AI upscalers: Real-ESRGAN (BSD-3) / GFPGAN (Apache-2.0)
    # are license-safe but CPU-only Actions cannot run them on 2160
    # frames (1080x1920x60fpsx36s) inside the 60-min job; CodeFormer is
    # non-commercial (rejected). Best feasible stack = pro ffmpeg grade:
    # denoise -> S-curve -> vibrance -> eq -> cas -> luma-only unsharp.
    # atadenoise/deband tested and dropped: too slow + file bloat.
    if face:
        return ("hqdn3d=2:2:4:4,curves=all='0/0 0.25/0.24 0.5/0.52 0.75/0.77 1/1',"
                "vibrance=intensity=0.18,eq=contrast=1.05:saturation=1.10:gamma=1.04:brightness=0.02,"
                "cas=0.5,unsharp=5:5:0.7:5:5:0")
    return ("hqdn3d=1.2:1.2:3:3,curves=all='0/0 0.25/0.22 0.5/0.52 0.75/0.78 1/1',"
            "vibrance=intensity=0.25:rbal=1.08:gbal=1:bbal=0.92,"
            "eq=contrast=1.08:saturation=1.14:gamma=1.06:brightness=0.02,"
            "colorbalance=rs=0.04:gs=0.00:bs=-0.03,"
            "cas=0.75,unsharp=5:5:0.6:5:5:0,vignette=PI/6")


def render_heavy_short(topic, audio_path=None, gameplay_clips=None, output_path=None, temp_root=None, narration_script=None,
                       target_duration=None, target_width=None, target_height=None,
                       word_timings=None, facecam_box=None):
    """Render the 32-beat Short.

    ULTRA MAX profile (9 Dec 2026): 60 s, 1080x1920, 60 fps.
    - Duration: when ``target_duration`` is given (the daily main path),
      the video is exactly that long — the moment window's length (25-60s).
      Otherwise the legacy rule (narration length clamped to 45-60s).
    - No loop: the 28 footage beats consume the gameplay window in
      contiguous, non-overlapping slices, in timeline order. The render
      fails instead of looping the same frames to fill time: the distinct
      footage must cover 28/32 of the duration.
    - Resolution: the render follows the source's native resolution
      (``target_width``/``target_height``, capped at 1080x1920), never an
      upscale above the source.
    - Transitions: consecutive beats cross-dissolve (xfade, 0.25 s,
      adaptive when the window is short) instead of hard cuts.
    - Speed ramp: the beat holding the moment peak plays at 2/3 speed
      with minterpolate smoothing.
    - Word captions: ``word_timings`` (Whisper word timestamps of the
      CREATOR's speech in the reference copy) are burned in as kinetic
      word-by-word captions, plus BIG emphasis words.
    - Narration: ``audio_path`` is None in the reference copy — ZERO AI
      narration (Krishna, 11 Dec 2026 FINAL). Only the creator's real
      voice + reactions + game audio + the rising music bed. A narration
      path is only for the legacy manual/smoke path.
    - Two-part layout: when ``facecam_box`` is given (landscape source),
      the creator's facecam is composited on top and the gameplay below
      — never a centre vertical crop.
    """
    Path(temp_root).mkdir(parents=True, exist_ok=True)
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    width = int(target_width) if target_width else W
    height = int(target_height) if target_height else H
    if audio_path is not None:
        duration_probe = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(audio_path)],
            check=True, capture_output=True, text=True, timeout=FFPROBE_TIMEOUT
        )
        narration_seconds = float(duration_probe.stdout.strip())
    elif target_duration is not None:
        narration_seconds = float(target_duration)
    else:
        raise ValueError("Render needs a narration audio or a target duration.")
    if target_duration is not None:
        duration = float(target_duration)
        if not 15.0 <= duration <= 180.0:
            raise ValueError(f"Render target duration {duration}s is outside 15-180s.")
    else:
        duration = min(180.0, max(45.0, narration_seconds))
    # Steady screen (Krishna, 12 Dec 2026): the reference copy is ONE
    # continuous shot exactly like the live stream / reference — no
    # 32-beat cuts, no punch zooms, no speed ramp, so the screen stays
    # in one place. The legacy narration path keeps the beat edit.
    steady = audio_path is None
    # Variable length (Krishna, 10 Dec 2026): the beat count follows the
    # video length (up to 3 min) so scenes stay ~1.9 s.
    beats = build_beats(topic, 1 if steady else beats_for_duration(duration))
    source_media_info = {id(clip): probe_video_source(clip["path"]) for clip in gameplay_clips}
    source_durations = {id(clip): validate_gameplay_source(clip, source_media_info[id(clip)]) for clip in gameplay_clips}
    distinct_window = sum(float(c["end_seconds"]) - float(c["start_seconds"]) for c in gameplay_clips)
    original_mode, footage_beats, transition, scene_duration = _original_mode_for(
        duration, distinct_window, len(beats), bool(gameplay_clips))
    if steady:
        # One segment, no dissolve: the whole moment in a single shot.
        transition = 0.0
        scene_duration = scene_duration_for(duration, 1)
    # No-loop gate: the distinct gameplay window must cover every footage
    # beat exactly once (all beats in original mode, 28 with the card split),
    # so the window must be at least the source the beats actually consume.
    # That is (footage_beats - 1) * scene_duration + scene_duration /
    # SLOWMO_FACTOR: the slow-motion beat plays at 2/3 speed and consumes
    # less source. Counting it at full length wrongly rejected short
    # moments (27 s, run #42) that fit. Otherwise fail loudly instead of
    # looping the same frames (the 9 Dec 2026 bug: a 15s clip stretched
    # to 50s by replaying the same frames).
    footage_seconds = footage_beats * scene_duration
    if footage_beats > 0:
        footage_seconds -= scene_duration * (1 - 1 / SLOWMO_FACTOR)
    if gameplay_clips and distinct_window + 0.10 < footage_seconds:
        raise RuntimeError(
            f"Not enough distinct footage to fill {duration:.1f}s without looping: "
            f"window is {distinct_window:.1f}s but {footage_beats} footage beats need "
            f"{footage_seconds:.1f}s. Pick a longer moment or a shorter Short."
        )
    # Contiguous cursor: footage beats consume the window in order, each
    # slice exactly as long as requested, never revisiting a source second.
    footage_cursor = {"clip": 0, "offset": 0.0}

    def _next_footage_slice(length):
        while footage_cursor["clip"] < len(gameplay_clips):
            clip = gameplay_clips[footage_cursor["clip"]]
            window_start = float(clip["start_seconds"]) + footage_cursor["offset"]
            window_end = float(clip["end_seconds"])
            if window_end - window_start >= length - 0.01:
                footage_cursor["offset"] += length
                return clip, window_start, window_start + length
            footage_cursor["clip"] += 1
            footage_cursor["offset"] = 0.0
        raise RuntimeError("Ran out of distinct footage while laying out the edit.")
    # Speed ramp: the footage beat nearest the middle (the moment peak,
    # which the clip window is centred on) plays at 2/3 speed.
    def _is_footage(index):
        return True if original_mode else uses_gameplay(index, len(beats), bool(gameplay_clips))

    footage_indices = [i for i in range(1, len(beats) + 1) if _is_footage(i)]
    slowmo_beat = None
    if footage_indices and not steady:
        middle = (len(beats) + 1) / 2
        slowmo_beat = min(footage_indices, key=lambda i: abs(i - middle))
    # Two-part layout (Krishna, 11 Dec 2026): when a facecam box was
    # detected in a landscape source, the Short is facecam-on-top +
    # gameplay-below — never a centre vertical crop (which loses the
    # facecam or the game). The mask rounds the facecam's corners and
    # the border PNG draws the glowing orange frame; both are built once
    # per render. Without a facecam, gameplay fills the frame.
    two_part = False
    facecam_zone_h = 0
    facecam_mask_path = None
    facecam_border_path = None
    source_dims = (0, 0)
    if gameplay_clips:
        first_info = source_media_info[id(gameplay_clips[0])]
        first_video = next(
            (row for row in first_info.get("streams", [])
             if row.get("codec_type") == "video"), None)
        if first_video:
            try:
                source_dims = (int(first_video.get("width") or 0),
                               int(first_video.get("height") or 0))
            except (TypeError, ValueError):
                source_dims = (0, 0)
        if facecam_box and source_dims[0] > source_dims[1] > 0:
            two_part = True
            try:
                from .refcopy import facecam_zone_height as _facecam_zone_height
            except ImportError:
                from refcopy import facecam_zone_height as _facecam_zone_height
            facecam_zone_h = _facecam_zone_height(height)
            facecam_mask_path = Path(temp_root) / "facecam_mask.png"
            facecam_border_path = Path(temp_root) / "facecam_border.png"
            _make_facecam_mask(facecam_mask_path, width, facecam_zone_h)
            _make_facecam_border(facecam_border_path, width, height, facecam_zone_h)
    segment_paths = []
    headline_paths = []
    timeline = []
    layout_info = None

    for index, (headline, caption) in enumerate(beats, 1):
        use_footage = _is_footage(index)
        visual = Path(temp_root) / f"beat_{index:02d}.png"
        # Original look (10 Dec 2026): no HUD at all (hud=False), so the
        # frame is the creator's own footage. The headline fix (overlay
        # after the xfade) only applies to the legacy card split, where
        # headlines still exist.
        _make_visual(visual, headline, caption, index, len(beats), footage=use_footage,
                     width=width, height=height, include_text=False, hud=not original_mode)
        if not original_mode:
            headline_png = Path(temp_root) / f"headline_{index:02d}.png"
            _make_headline_png(headline_png, headline, caption, index, len(beats),
                               footage=use_footage, width=width, height=height)
            headline_paths.append(headline_png)
        segment = Path(temp_root) / f"segment_{index:02d}.mp4"
        frames = max(1, round(scene_duration * FPS))
        source_seek = None
        source_duration = None
        clip = None
        if use_footage:
            # Contiguous, non-overlapping slice: the next seconds of the
            # window, in timeline order. Each source second is shown
            # exactly once — no interpolation, no tpad clone, no replay.
            # The moment-peak beat is a speed ramp: it consumes fewer
            # source seconds and plays them at 2/3 speed with minterpolate
            # smoothing (setpts + minterpolate).
            is_slowmo = (index == slowmo_beat)
            slice_seconds = scene_duration / SLOWMO_FACTOR if is_slowmo else scene_duration
            clip, source_seek, source_end = _next_footage_slice(slice_seconds)
            if clip["end_seconds"] > source_durations[id(clip)] + 0.10:
                raise ValueError("Approved clip timecodes exceed the source media duration.")
            source_duration = slice_seconds
            has_source_audio = any(
                stream.get("codec_type") == "audio"
                for stream in source_media_info[id(clip)].get("streams", [])
            )
            # Input indices: 0 = source, 1 = visual PNG. Two-part adds
            # 2 = facecam mask; the silent-audio lavfi source goes after.
            audio_input = 2
            cmd = [
                "ffmpeg", "-y", "-ss", f"{source_seek:.3f}", "-t", f"{source_duration:.3f}",
                "-i", str(clip["path"]),
                "-loop", "1", "-framerate", str(FPS), "-i", str(visual),
            ]
            if two_part:
                cmd += ["-loop", "1", "-i", str(facecam_mask_path)]
                audio_input = 3
            if not has_source_audio:
                cmd += ["-f", "lavfi", "-t", f"{scene_duration:.3f}", "-i",
                        "anullsrc=channel_layout=stereo:sample_rate=48000"]
                audio_filter = (
                    f"[{audio_input}:a]atrim=duration={scene_duration:.3f},"
                    "asetpts=PTS-STARTPTS[seg_audio];"
                )
            else:
                tempo = f"atempo={1 / SLOWMO_FACTOR:.4f}," if is_slowmo else ""
                audio_filter = (
                    f"[0:a]atrim=duration={source_duration:.3f},asetpts=PTS-STARTPTS,"
                    f"{tempo}aresample=48000,aformat=channel_layouts=stereo,volume=0.35,"
                    f"apad=whole_dur={scene_duration:.3f}[seg_audio];"
                )
            slowmo = (f"setpts={SLOWMO_FACTOR}*PTS,minterpolate=fps={FPS}:mi_mode=mci:me_mode=bidir:vsbmc=1,"
                      if is_slowmo else "")
            if two_part:
                # Two-part layout: facecam on top (rounded, glowing
                # border drawn later in the caption pass), gameplay
                # below — cropped to dodge the facecam side, never a
                # centre vertical crop.
                game_zone_h = height - facecam_zone_h
                try:
                    from .refcopy import gameplay_crop_for_facecam as _crop_for_facecam
                except ImportError:
                    from refcopy import gameplay_crop_for_facecam as _crop_for_facecam
                try:
                    from .refcopy import gameplay_framing_plan as _framing_plan
                except ImportError:
                    from refcopy import gameplay_framing_plan as _framing_plan
                _plan = _framing_plan(source_dims[0], source_dims[1],
                                      width, game_zone_h, facecam_box)
                layout_info = {
                    "two_part": True, "face_zone_h": facecam_zone_h,
                    "gameplay_band_h": _plan["crop_h"],
                    "output_h": height,
                    "gameplay_fraction": round(_plan["crop_h"] / height, 3),
                }
                fx, fy = int(facecam_box["x"]), int(facecam_box["y"])
                fw, fh = int(facecam_box["w"]), int(facecam_box["h"])
                # Layout B (Krishna, 24 Dec 2026): face ~25% on top,
                # gameplay ~50.6% of frame height below; side edges/HUD
                # crop, whole character stays visible. Blurred fill
                # behind the gameplay band.
                video_filter = (
                    f"[0:v]split=3[facesrc][gamesrc][gamebg];"
                    f"[facesrc]crop={fw}:{fh}:{fx}:{fy},scale={width}:{facecam_zone_h}:force_original_aspect_ratio=decrease:flags=lanczos,pad={width}:{facecam_zone_h}:(ow-iw)/2:(oh-ih)/2:black,"f"{premium_grade_filters(face=True)},setsar=1,format=rgba[face_scaled];"
                    f"[face_scaled][2:v]alphamerge[face_r];"
                    f"[gamebg]scale={width}:{game_zone_h}:force_original_aspect_ratio=increase:flags=lanczos,crop={width}:{game_zone_h},gblur=sigma=40,eq=brightness=-0.10[gbg];"
                    f"[gamesrc]scale={_plan['scaled_w']}:{_plan['scaled_h']}:flags=lanczos,crop={_plan['crop_w']}:{_plan['crop_h']}:{_plan['crop_x']}:(ih-oh)/2,fps={FPS},"
                    + slowmo
                    + f"{premium_grade_filters()},setsar=1[gfg];"
                    f"[gbg][gfg]overlay=(W-w)/2:(H-h)/2[game];"
                    "[face_r][game]vstack=inputs=2[stacked];"
                    "[1:v]format=rgba,fade=t=in:st=0:d=0.18:alpha=1[ui];"
                    "[stacked][ui]overlay=x='if(lt(t,0.18),-100+555.56*t,0)':y=0:shortest=1,format=yuv420p[v];"
                )
            else:
                # Layout B framing (24 Dec 2026): landscape gameplay
                # zoomed to ~50.6% of frame height, not a 32% fit-width
                # strip between blurred bars. Side edges crop.
                try:
                    from .refcopy import gameplay_framing_plan as _framing_plan
                except ImportError:
                    from refcopy import gameplay_framing_plan as _framing_plan
                _plan = _framing_plan(source_dims[0], source_dims[1],
                                      width, height)
                layout_info = {
                    "two_part": False, "face_zone_h": 0,
                    "gameplay_band_h": _plan["crop_h"],
                    "output_h": height,
                    "gameplay_fraction": round(_plan["crop_h"] / height, 3),
                }
                video_filter = (
                    f"[0:v]split=2[bgsrc][fgsrc];"
                    f"[bgsrc]scale={width}:{height}:force_original_aspect_ratio=increase:flags=lanczos,crop={width}:{height},gblur=sigma=40,eq=brightness=-0.10[bbg];"
                    f"[fgsrc]scale={_plan['scaled_w']}:{_plan['scaled_h']}:flags=lanczos,crop={_plan['crop_w']}:{_plan['crop_h']}:{_plan['crop_x']}:(ih-oh)/2,fps={FPS},"
                    + slowmo
                    + f"{premium_grade_filters()},setsar=1[bfg];"
                    f"[bbg][bfg]overlay=(W-w)/2:(H-h)/2[base];"
                    "[1:v]format=rgba,fade=t=in:st=0:d=0.18:alpha=1[ui];"
                    "[base][ui]overlay=x='if(lt(t,0.18),-100+555.56*t,0)':y=0:shortest=1,format=yuv420p[v];"
                )
            cmd += [
                "-t", f"{scene_duration:.3f}",
                "-filter_complex",
                video_filter + audio_filter.rstrip(";"),
                "-map", "[v]", "-map", "[seg_audio]", "-r", str(FPS), "-t", f"{scene_duration:.3f}",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "19",
                "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", "2", str(segment)
            ]
        else:
            cmd = [
                "ffmpeg", "-y", "-loop", "1", "-framerate", str(FPS), "-i", str(visual),
                "-f", "lavfi", "-t", f"{scene_duration:.3f}", "-i",
                "anullsrc=channel_layout=stereo:sample_rate=48000",
                "-t", f"{scene_duration:.3f}", "-filter_complex",
                f"[0:v]scale={int(width * 1.1) // 2 * 2}:{int(height * 1.1) // 2 * 2}:flags=lanczos,{_motion_filter(index, width, height, frames=frames, steady=steady)},"
                f"{premium_grade_filters()},setsar=1,format=yuv420p[v];"
                f"[1:a]atrim=duration={scene_duration:.3f},asetpts=PTS-STARTPTS[seg_audio]",
                "-map", "[v]", "-map", "[seg_audio]", "-r", str(FPS),
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "19",
                "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", "2", str(segment)
            ]
        try:
            _run(cmd, timeout=FFMPEG_SEGMENT_TIMEOUT, label=f"segment {index}")
        except subprocess.CalledProcessError:
            if use_footage and is_slowmo and any(
                    "minterpolate" in str(part) for part in cmd):
                # Smooth slow motion is a nicety, not a blocker: fall back
                # to plain setpts slow motion (duplicated frames) and keep
                # the beat's duration exact.
                print("Slow-motion interpolation failed; retrying with plain setpts.")
                cmd = [part.replace(
                    f",minterpolate=fps={FPS}:mi_mode=mci:me_mode=bidir:vsbmc=1", "")
                    if isinstance(part, str) else part for part in cmd]
                _run(cmd, timeout=FFMPEG_SEGMENT_TIMEOUT,
                     label=f"segment {index} (plain setpts)")
            else:
                raise
        segment_paths.append(segment)
        scene_start = round((index - 1) * (scene_duration - transition), 3)
        timeline.append({
            "scene": index,
            "start_seconds": scene_start,
            "end_seconds": round(scene_start + scene_duration, 3),
            "duration_seconds": round(scene_duration, 3),
            "transition_seconds": round(transition, 3),
            "slow_motion": bool(use_footage and is_slowmo),
            "headline": headline,
            "caption": caption,
            "visual_type": "authorized_gameplay_with_hud" if use_footage else "original_motion_graphic",
            "source_file": Path(clip["path"]).name if clip else None,
            "creator_name": clip.get("creator_name", "") if clip else None,
            "agreement_reference": clip.get("agreement_reference", "") if clip else None,
            "source_in_seconds": round(source_seek, 3) if source_seek is not None else None,
            "source_out_seconds": round(source_seek + source_duration, 3) if source_seek is not None and source_duration is not None else None,
            "motion": "steady" if steady else motion_preset_for_scene(index),
            "hook": index == 1,
            "caption_animation": (
                "hook_slam_in" if index == 1
                else "fade_and_slide_in_180ms" if use_footage
                else "camera_motion_with_kinetic_card"
            ),
            "fps": FPS,
            "resolution": f"{width}x{height}",
        })

    assembled_seconds = round(
        len(timeline) * scene_duration - (len(timeline) - 1) * transition, 3)
    timeline_path = Path(temp_root) / "edit_timeline.json"
    timeline_path.write_text(json.dumps({
        "format": "pixelvice_edit_timeline_v1",
        "steady": bool(steady),
        "duration_seconds": assembled_seconds,
        "scene_count": len(timeline),
        "scene_change_interval_seconds": round(scene_duration - transition, 3),
        "transition_seconds": round(transition, 3),
        "gameplay_scene_count": sum(1 for row in timeline if row["source_file"]),
        "layout": layout_info,
        "scenes": timeline,
    }, indent=2, ensure_ascii=False), encoding="utf-8")

    assembled_video = Path(temp_root) / "assembled_video.mp4"
    print(f"Assembling {len(segment_paths)} segments"
          f" (transition={transition:.2f}s)...", flush=True)
    if transition > 0:
        # Cinematic transitions: cross-dissolve every cut (xfade video +
        # acrossfade audio, chained). Offsets step by the visible scene
        # length (segment minus transition) so the total stays on target.
        inputs = []
        for segment in segment_paths:
            inputs += ["-i", str(segment)]
        video_chain = []
        audio_chain = []
        video_label, audio_label = "0:v", "0:a"
        for step in range(1, len(segment_paths)):
            offset = round(step * (scene_duration - transition), 3)
            video_chain.append(
                f"[{video_label}][{step}:v]xfade=transition=fade:"
                f"duration={transition:.3f}:offset={offset:.3f}[xv{step}]")
            audio_chain.append(
                f"[{audio_label}][{step}:a]acrossfade=d={transition:.3f}:"
                f"c1=tri:c2=tri[xa{step}]")
            video_label, audio_label = f"xv{step}", f"xa{step}"
        _run(["ffmpeg", "-y"] + inputs + [
            "-filter_complex", ";".join(video_chain + audio_chain),
            "-map", f"[{video_label}]", "-map", f"[{audio_label}]",
            "-t", f"{assembled_seconds:.3f}",
            "-r", str(FPS), "-c:v", "libx264", "-preset", "veryfast", "-crf", "19",
            "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", "2",
            str(assembled_video)], timeout=FFMPEG_ASSEMBLY_TIMEOUT, label="xfade assembly")
    else:
        concat_list = Path(temp_root) / "concat.txt"
        concat_list.write_text("".join(f"file '{p.as_posix()}'\n" for p in segment_paths), encoding="utf-8")
        _run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(concat_list), "-c", "copy", str(assembled_video)],
             timeout=FFMPEG_ASSEMBLY_TIMEOUT, label="concat assembly")

    # Headlines + word captions, applied AFTER the xfade (ULTRA MAX fix,
    # 10 Dec 2026): text is never baked into the segments, so the old and
    # new headline cannot cross-dissolve into each other during the 0.25 s
    # transition. One pass does everything — the glowing facecam border,
    # the headline overlays, the BIG emphasis words (reference copy:
    # large bold white words with a thick black outline, centre-screen)
    # and the small word-by-word captions — so there is no extra encode
    # generation. In original mode there are no headline PNGs, so the
    # pass is driven by the border and the caption layers.
    captioned_video = assembled_video
    chain_parts = []
    base_label = "0:v"
    extra_loop_inputs = []
    if two_part and facecam_border_path is not None:
        border_index = 1 + len(headline_paths)
        extra_loop_inputs.append(facecam_border_path)
        chain_parts.append(
            f"[{border_index}:v]format=rgba[borderimg];"
            f"[{base_label}][borderimg]overlay=0:0[bordered]")
        base_label = "bordered"
    overlay_fragment, overlay_label = headline_overlay_filters(
        timeline, headline_paths, base_label=base_label)
    if overlay_fragment:
        chain_parts.append(overlay_fragment)
        base_label = overlay_label
    try:
        from .refcopy import emphasis_words as _emphasis_words
    except ImportError:
        from refcopy import emphasis_words as _emphasis_words
    emphasis = _emphasis_words(
        word_timings or [], topic.get("title", ""),
        " ".join(word.get("word", "") for word in (word_timings or [])))
    big_filters = big_word_filters(emphasis, width, height) if emphasis else ""
    # MrBeast caption layer (18 Dec 2026, Krishna approved): 2-4 bold
    # words, spoken word yellow + pop, thick outline, safe area, burned
    # from an ASS file timed to the Whisper words. Replaces the small
    # top word captions; PIXELVICE_CAPTION_STYLE=legacy restores those,
    # and any ASS failure falls back to them so a caption bug can never
    # kill the slot.
    caption_filters = ""
    if word_timings:
        if os.environ.get("PIXELVICE_CAPTION_STYLE", "").lower() != "legacy":
            try:
                try:
                    from .mrbeast_captions import ass_filter, write_ass
                except ImportError:
                    from mrbeast_captions import ass_filter, write_ass
                ass_path = write_ass(
                    Path(temp_root) / "mrbeast_captions.ass",
                    word_timings, width, height,
                    facecam_zone_h=(facecam_zone_h if two_part else 0))
                if ass_path is not None:
                    caption_filters = ass_filter(ass_path)
            except Exception as exc:  # never lose the slot over captions
                print(f"MrBeast captions failed ({exc}); legacy captions.",
                      flush=True)
        if not caption_filters:
            caption_filters = word_caption_filters(
                word_timings, width, height,
                facecam_zone_h=(facecam_zone_h if two_part else 0))
    brand = brand_filters(duration, width, height)
    layers = [f for f in (big_filters, caption_filters, brand) if f]
    if layers:
        chain_parts.append(f"[{base_label}]" + ",".join(layers) + "[vout]")
        out_label = "vout"
    else:
        out_label = base_label
    if chain_parts:
        captioned_video = Path(temp_root) / "captioned_video.mp4"
        print("Applying facecam border + headlines + big words + captions...", flush=True)
        _run(caption_pass_command(assembled_video, headline_paths, ";".join(chain_parts),
                                  out_label, captioned_video, duration,
                                  extra_loop_inputs=extra_loop_inputs),
             timeout=FFMPEG_CAPTION_TIMEOUT, label="caption pass")
        print("Captions done.", flush=True)


    bed = Path(temp_root) / "rising_sfx_bed.wav"
    _make_rising_audio_bed(bed, duration, len(beats))
    # Moment peak: the slow-motion beat (the middle footage beat) is where
    # the creator reacts — dip our narration there so their voice comes
    # through (Krishna, 10 Dec 2026). Only relevant in legacy narration
    # mode; the reference copy has no narration to dip.
    peak_start = peak_end = None
    if slowmo_beat is not None:
        peak_start = round((slowmo_beat - 1) * (scene_duration - transition), 3)
        peak_end = round(peak_start + scene_duration, 3)
    # Final audio mix (runs #42/#43, 11 Dec 2026): the voice is normalised
    # to a clean 48 kHz stereo WAV of exactly ``duration`` first, and
    # loudnorm is measured on that WAV and applied in linear mode — never
    # a single-pass loudnorm in the live graph (it stalled the mix for
    # ~50 min in run #43 with no output). amix uses duration=first so the
    # mix never waits on a straggler EOF.
    if audio_path is not None:
        # Legacy narration mode (manual/smoke path only — the daily path
        # never uses narration; see refcopy / Krishna 11 Dec FINAL).
        print("Normalising narration audio for the final mix...", flush=True)
        voice_path = normalize_narration_audio(audio_path, duration, temp_root)
        print("Measuring narration loudness...", flush=True)
        loudnorm_measured = measure_loudnorm(voice_path)
        if loudnorm_measured:
            print(f"Loudnorm measured (input {loudnorm_measured['input_i']} LUFS).", flush=True)
        print("Mixing final audio (narration + game audio + SFX bed)...", flush=True)
        _run([
            "ffmpeg", "-y", "-i", str(captioned_video), "-i", str(voice_path), "-i", str(bed),
            "-filter_complex", final_audio_mix_filters(duration, peak_start, peak_end, loudnorm_measured),
            "-map", "0:v", "-map", "[a]", "-t", f"{duration:.3f}",
            "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
            # The voice is normalised to 48 kHz stereo before the mix, and
            # the mix output is forced to 48 kHz stereo at encode time so
            # the Short is always YouTube-standard (a 96 kHz mono output
            # was the old loudnorm-upsample leak).
            "-ar", "48000", "-ac", "2",
            "-movflags", "+faststart", str(output_path)
        ], timeout=FFMPEG_MIX_TIMEOUT, label="final audio mix")
    else:
        # Reference copy: ZERO AI narration. Only the creator's real voice
        # + reactions + game audio (the video's own audio, run through the
        # voice enhancer) + the rising music bed, ducked under the voice.
        print("Measuring creator audio loudness...", flush=True)
        loudnorm_measured = measure_loudnorm(captioned_video)
        if loudnorm_measured:
            print(f"Loudnorm measured (input {loudnorm_measured['input_i']} LUFS).", flush=True)
        print("Mixing final audio (creator voice + rising bed, no narration)...", flush=True)
        _run([
            "ffmpeg", "-y", "-i", str(captioned_video), "-i", str(bed),
            "-filter_complex", final_audio_mix_filters_narration_free(duration, loudnorm_measured),
            "-map", "0:v", "-map", "[a]", "-t", f"{duration:.3f}",
            "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
            "-ar", "48000", "-ac", "2",
            "-movflags", "+faststart", str(output_path)
        ], timeout=FFMPEG_MIX_TIMEOUT, label="final audio mix (no narration)")
    print("Audio mix done.", flush=True)
    # Final loudness target (11 Dec: run #44 measured -25 LUFS even with
    # linear loudnorm on one chain — measure the finished file and correct
    # it to ~-14 LUFS so the creator's voice is loud and clear).
    final_lufs = apply_loudness_target(output_path)
    if final_lufs is not None:
        print(f"Final loudness: {final_lufs:.2f} LUFS.", flush=True)
    # Retention engine boss pass (19 Dec 2026, Krishna): cold-open hook,
    # pattern interrupts every ~2s, loop tail, mature grade, crf17.
    # Failure here must not lose a QC-passing video — keep original.
    if audio_path is None:
        try:
            try:
                from .retention_engine import boss_polish_pass
            except ImportError:
                from retention_engine import boss_polish_pass
            boss_polish_pass(output_path, duration, width, height,
                             word_timings=word_timings, temp_root=temp_root)
            final_lufs = apply_loudness_target(output_path)
            if final_lufs is not None:
                print(f"Post-boss loudness: {final_lufs:.2f} LUFS.", flush=True)
        except Exception as exc:
            print(f"Boss polish failed ({exc}); keeping pre-boss render.",
                  flush=True)
    return duration



def beats_for_duration(duration):
    """Beat count for a video length (Krishna, 10 Dec 2026).

    No fixed 60 s rule: the Short follows the funny part's natural
    length (up to 3 min). Scenes stay ~1.9 s, so longer videos get more
    beats instead of slower cuts. 60 s → 32 beats, 65 s → 35, 180 s → 96.
    """
    return max(BEAT_COUNT, round(float(duration) / (60.0 / BEAT_COUNT)))


def build_beats(topic, beat_count=BEAT_COUNT):
    """Editorial beats: a visual change about every 1.9 seconds.

    With approved footage available, all beats use real gameplay in
    original mode. The last beat is the payoff — a great ending, never
    a loop-back echo (Krishna, 10 Dec 2026). When beat_count exceeds
    the base 32, extra beats cycle the middle beats in before the
    closer, so the hook and the ending stay in place.
    """
    title = topic["title"].strip()
    angle = topic.get("angle", topic.get("setup", "A live gaming moment with an unexpected turn.")).strip()
    game = topic.get("game", "Gaming").strip()
    moment_type = topic.get("moment_type", "gaming_moment").replace("_", " ").upper()

    if topic.get("auto_detected_candidate"):
        streamer = topic.get("creator_name", "THE STREAMER").strip().upper()
        setup = topic.get("setup", "Here's the context behind the live moment.").strip()
        happened = topic.get("what_happened", "The stream audio rises sharply here.").strip()
        why = topic.get("why_it_landed", "This is a candidate moment that needs context.").strip()
        beats = [
            ("LIVE MOMENT", title),
            ("STREAMER ON AIR", f"A live segment from {streamer}."),
            ("SET THE SCENE", setup),
            ("THE MOMENT BUILDS", "Watch what happens in the seconds around this point."),
            ("AUDIO SPIKE", happened),
            ("LOOK AT THE TIMING", "The surrounding seconds help explain the moment."),
            ("DON'T MISS THE CONTEXT", "A loud reaction alone does not tell the whole story."),
            ("THE CANDIDATE", why),
            ("WATCH THE FULL BEAT", "Notice what happens just before and after the peak."),
            ("LIVE STREAM ENERGY", "Every live moment has a story behind it."),
            ("THE KEY DETAIL", "The context matters more than volume."),
            ("WHAT HAPPENED NEXT?", "Stay with the moment and follow the sequence."),
            ("STREAMER MOMENT", f"{streamer} live on stream."),
            ("THE SETUP MATTERS", setup),
            ("A CLOSER LOOK", "This highlight was selected for review by its audio peak."),
            ("THE REACTION", "Listen closely and decide what stands out."),
            ("THE CROWD REACTS", "A live audience makes the reaction even bigger."),
            ("REWIND THAT", "Watch the seconds right before the peak again."),
            ("THE ENERGY KEEPS RISING", "The stream does not slow down after the peak."),
            ("ONE MORE ANGLE", "The same seconds look different from another angle."),
            ("WHAT THE CHAT SAW", "Live viewers caught it the moment it happened."),
            ("THE FULL PICTURE", "Context turns a loud second into a real moment."),
            ("STILL TALKING ABOUT IT", "This is the clip the chat kept replaying."),
            ("THE MOMENT LANDS", "Everything in the clip points to this second."),
            ("MOMENT BREAKDOWN", title),
            ("THE TAKEAWAY", "An audio peak is a clue, not a verdict."),
            ("YOUR TAKE", "What do you think happened here?"),
            ("JOIN THE DISCUSSION", "Share your interpretation in the comments."),
            ("PIXELVICE", "Live gaming moments, with context."),
            ("MORE STREAM MOMENTS", "Fresh highlights from authorized live feeds."),
            ("FOLLOW PIXELVICE", "More gaming moments and fast edits."),
            # Placeholder for the closer: build_beats replaces this
            # with ("THAT IS THE MOMENT", title) — a great ending, never
            # a loop-back echo (Krishna, 10 Dec 2026).
            ("WATCH IT AGAIN", title),
        ]
    elif topic.get("moment_type") or topic.get("creator_name"):
        streamer = topic.get("creator_name", "THE STREAMER").strip().upper()
        setup = topic.get("setup", "Here's the context behind the live moment.").strip()
        happened = topic.get("what_happened", "Something unexpected happened live.").strip()
        why = topic.get("why_it_landed", "The reaction made the moment memorable.").strip()
        beats = [
            ("YOU HAVE TO SEE THIS", title),
            ("LIVE ON STREAM", f"{game} moment from {streamer}."),
            ("QUICK CONTEXT", setup),
            ("THEN THIS HAPPENED", happened),
            ("THE REACTION", "Nobody seemed ready for that."),
            ("PAUSE—LOOK AGAIN", "The timing is what makes this work."),
            ("DID YOU CATCH THAT?", happened),
            ("HERE'S THE FUNNY PART", why),
            ("THE CHAT LOST IT", "A live audience makes the reaction even bigger."),
            ("THAT WAS UNEXPECTED", "The moment took a turn nobody planned."),
            ("WHY IT WORKS", why),
            ("THE PERFECT TIMING", "One split-second decision changed the scene."),
            ("STREAMER MOMENT", f"{streamer} did not see that coming."),
            ("THE CONTEXT MATTERS", setup),
            ("NOT JUST A CLIP", "The story around the moment makes it better."),
            ("WATCH THE REACTION", "The best part is how naturally it happened."),
            ("THE CHAT COULD NOT BELIEVE IT", "The live chat exploded the second it happened."),
            ("ONE SECOND CHANGED EVERYTHING", "A single moment turned the whole stream around."),
            ("THE REACTION SAYS IT ALL", "No words needed — the face tells the story."),
            ("STILL UNEXPECTED", "Even on a second watch, it catches you off guard."),
            ("THE STREAMER'S TAKE", "Hear what the streamer said right after it happened."),
            ("WHY EVERYONE SHARED IT", "Short, surprising, and impossible to ignore."),
            ("THE MOMENT IN FULL", "Setup, twist, and payoff — all in one clip."),
            ("KEEP WATCHING", "The best part comes right after the reaction."),
            ("A MOMENT TO REMEMBER", title),
            ("THE BIG TAKEAWAY", f"{moment_type.title()}: {why}"),
            ("WHAT WOULD YOU DO?", "Would you laugh, panic, or stay serious?"),
            ("YOUR TURN", "Tell us your reaction in the comments."),
            ("PIXELVICE BREAKDOWN", "International gaming moments, explained."),
            ("MORE MOMENTS", f"Funny, surprising, skilled, and serious moments from {game} and beyond."),
            ("FOLLOW PIXELVICE", "Fresh international gaming stories and sharp edits."),
            # Placeholder for the closer: build_beats replaces this
            # with ("THAT IS THE MOMENT", title) — a great ending, never
            # a loop-back echo (Krishna, 10 Dec 2026).
            ("WATCH IT AGAIN", title),
        ]
    else:
        beats = [
            ("WAIT—WHAT?", title),
            ("LOOK AT THIS", "One detail can change the whole conversation."),
            ("HERE'S THE SETUP", angle),
            ("ZOOM IN", "The small choices are what players remember."),
            ("THE BIG QUESTION", "Does a huge map automatically make a better game?"),
            ("NOT EVEN CLOSE", "Scale matters only when the world feels alive."),
            ("WATCH THE DETAILS", "Lighting, sound, movement, and atmosphere all matter."),
            ("THINK ABOUT IT", "A believable world makes exploration feel rewarding."),
            ("THE REAL TEST", "Do the streets feel different from one another?"),
            ("MORE THAN GRAPHICS", "Good design gives every location a purpose."),
            ("PLAYER FREEDOM", "Choices make each player's experience personal."),
            ("UNEXPECTED MOMENTS", "Surprises keep people exploring."),
            ("KEEP THIS CLEAR", "Fan theories are not confirmed features."),
            ("CHECK THE SOURCE", "Use official announcements for confirmed information."),
            ("WHAT MATTERS MOST?", "Immersion comes from many details working together."),
            ("THE LITTLE THINGS", "Ambient life can make a world feel convincing."),
            ("THE DETAIL THAT WINS", "One small choice can make the whole world feel real."),
            ("SMALL THINGS, BIG FEELING", "Tiny details do the heavy lifting in a great world."),
            ("WORLDS THAT BREATHE", "A living world never feels empty, even between missions."),
            ("THE STREETS TELL STORIES", "Every corner has something going on."),
            ("MORE THAN A BACKDROP", "The city is a character, not just scenery."),
            ("WHY IT FEELS REAL", "Sound, light, and movement all work together."),
            ("THE IMMERSION TEST", "If you forget it is a game, the world did its job."),
            ("JUDGE FOR YOURSELF", "Watch the footage and decide what stands out."),
            ("NO EMPTY HYPE", "Judge the game by what is actually shown."),
            ("THE TAKEAWAY", "World-building is more than map size."),
            ("YOUR TURN", "Which detail matters most to you?"),
            ("DROP YOUR TAKE", "Share your opinion in the comments."),
            ("FOLLOW PIXELVICE", "Daily original GTA discussions."),
            ("MORE TOMORROW", "Fresh gaming breakdowns, without filler."),
            ("PIXELVICE", "Fast edits. Clear commentary. Daily GTA."),
            ("SEE YOU NEXT TIME", "Follow for the next breakdown."),
        ]
    # Variable length (Krishna, 10 Dec 2026): extra beats cycle the
    # middle beats in before the closer, so the hook and the ending
    # stay in place and scenes stay ~1.9 s.
    base = beats
    if beat_count and beat_count > len(base):
        middle = base[8:-1] or base[1:-1]
        extra = []
        i = 0
        while len(base) + len(extra) < beat_count:
            extra.append(middle[i % len(middle)])
            i += 1
        beats = base[:-1] + extra + base[-1:]
    elif beat_count:
        beats = base[:max(1, beat_count)]
    # Great ending: the last beat is the payoff, never "WATCH IT AGAIN".
    if beats and beats[-1][0] == "WATCH IT AGAIN":
        beats[-1] = ("THAT IS THE MOMENT", title)
    return beats
