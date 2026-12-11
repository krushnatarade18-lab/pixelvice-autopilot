import json
import math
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


def _make_original_audio_bed(path, duration, scene_count=BEAT_COUNT):
    # Synthesised original low-volume pulse, louder whooshes on scene cuts
    # and harder impact hits every 5 seconds. No external audio files.
    sample_rate = 22050
    frames = max(1, int(sample_rate * duration))
    rng = random.Random(4107)
    scene_duration = duration / max(1, scene_count)
    samples = []
    for n in range(frames):
        t = n / sample_rate
        bed = 0.035 * math.sin(2 * math.pi * 55 * t) + 0.018 * math.sin(2 * math.pi * 82.4 * t)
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


def probe_video_source(path):
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,width,height",
         "-show_entries", "format=duration", "-of", "json", str(path)],
        check=True, capture_output=True, text=True, timeout=FFPROBE_TIMEOUT
    )
    return json.loads(result.stdout)


def native_render_resolution(media_info, max_width=1080, max_height=1920):
    """Render resolution from the source's native resolution.

    ULTRA MAX profile: render at 1080x1920, 60 fps — but never upscale
    above the source. A 4K source downscales to 1080 (stays sharp); a
    720p source renders at its native size (e.g. 720x1280). Vertical
    sources keep their size (capped at 1080x1920); horizontal sources are
    cropped to vertical at the source height. Dimensions are even
    (x264 requires it). Returns (width, height).
    """
    video = next(
        (row for row in (media_info.get("streams", []) or [])
         if row.get("codec_type") == "video"),
        None,
    )
    if not video:
        return (W, H)
    try:
        source_w = int(video.get("width") or 0)
        source_h = int(video.get("height") or 0)
    except (TypeError, ValueError):
        return (W, H)
    if source_w <= 0 or source_h <= 0:
        return (W, H)
    if source_h >= source_w:
        # Vertical: keep native size, capped at max_width x max_height.
        scale = min(1.0, max_width / source_w, max_height / source_h)
        target_h = int(source_h * scale) // 2 * 2
        target_w = int(source_w * scale) // 2 * 2
    else:
        # Horizontal: crop to vertical at the source height (capped at
        # max_height); the width follows the 9:16 frame.
        target_h = min(source_h, max_height) // 2 * 2
        target_w = int(target_h * 9 / 16) // 2 * 2
    return (max(2, target_w), max(2, target_h))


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


def word_caption_filters(word_timings, width, height):
    """drawtext filters for word-by-word kinetic captions.

    One filter per word, enabled only while the word is spoken (held
    briefly into the gap so the caption never flickers). The current word
    is big, white, boxed — the MrBeast-style kinetic caption.
    """
    if not word_timings:
        return ""
    font = _caption_font()
    fontsize = max(40, int(height * 0.055))
    y = int(height * 0.80)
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
            f"fontcolor=white:borderw=3:bordercolor=black:"
            f"box=1:boxcolor=black@0.55:boxborderw=24:"
            f"x=(w-text_w)/2:y={y}:enable='between(t,{start:.3f},{end:.3f})'"
        )
    return ",".join(parts)


def headline_overlay_filters(timeline, headline_paths):
    """filter_complex fragment overlaying per-scene headline PNGs after the xfade.

    ``timeline`` is the edit-timeline scene list (start_seconds per scene);
    ``headline_paths`` the matching transparent headline PNGs, in scene
    order. Each headline is visible only for its scene's visible step
    (start_seconds .. next scene's start_seconds; the last scene runs to
    its end_seconds) and slides+fades in over 0.18 s, exactly like the old
    baked-in HUD — but the windows never overlap, so two headlines can
    never be on screen at once. The 10 Dec 2026 ghosting (old + new
    headline both visible during the 0.25 s xfade) is impossible by
    construction. Returns (filter_string, final_label); ("", "0:v") when
    there is nothing to overlay.
    """
    if not timeline or not headline_paths:
        return "", "0:v"
    parts = []
    prev = "0:v"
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


def measure_loudnorm(audio_path, target_i=-16, target_tp=-1.5, target_lra=11,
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
    through clean. The limiter still caps the output at 0.94.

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
            "loudnorm=I=-16:TP=-1.5:LRA=11:"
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
        f"{voice_chain}[{voice_label}][duckedgame][duckedfx]amix=inputs=3:duration=first:dropout_transition=2,alimiter=limit=0.94[a]"
    )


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
                         captioned_video, duration):
    """ffmpeg command for the headline-overlay + word-caption pass.

    The headline PNGs are ``-loop 1`` inputs: they never send EOF. Without
    an output ``-t`` the filter graph keeps emitting frames past the end
    of the video and the encode never terminates — run #42 (11 Dec 2026)
    hung here for 55 min on a 27 s card-split render (the partial output
    was already 52.6 s long when killed). The ``-t`` bounds the output to
    the video duration, so the pass always ends; the segment renders and
    the final mix already carry their own ``-t``. ``duration`` is the
    Short's target length in seconds.
    """
    inputs = ["-i", str(assembled_video)]
    for headline_png in headline_paths:
        inputs += ["-loop", "1", "-i", str(headline_png)]
    return (["ffmpeg", "-y"] + inputs + [
        "-filter_complex", chain,
        "-map", f"[{out_label}]", "-map", "0:a",
        "-t", f"{float(duration):.3f}",
        "-r", str(FPS), "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
        "-c:a", "copy", str(captioned_video)])


def render_heavy_short(topic, audio_path, gameplay_clips, output_path, temp_root, narration_script=None,
                       target_duration=None, target_width=None, target_height=None,
                       word_timings=None):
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
      narration) are burned in as kinetic word-by-word captions.
    """
    Path(temp_root).mkdir(parents=True, exist_ok=True)
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    width = int(target_width) if target_width else W
    height = int(target_height) if target_height else H
    duration_probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(audio_path)],
        check=True, capture_output=True, text=True, timeout=FFPROBE_TIMEOUT
    )
    narration_seconds = float(duration_probe.stdout.strip())
    if target_duration is not None:
        duration = float(target_duration)
        if not 15.0 <= duration <= 180.0:
            raise ValueError(f"Render target duration {duration}s is outside 15-180s.")
    else:
        duration = min(180.0, max(45.0, narration_seconds))
    # Variable length (Krishna, 10 Dec 2026): the beat count follows the
    # video length (up to 3 min) so scenes stay ~1.9 s.
    beats = build_beats(topic, beats_for_duration(duration))
    source_media_info = {id(clip): probe_video_source(clip["path"]) for clip in gameplay_clips}
    source_durations = {id(clip): validate_gameplay_source(clip, source_media_info[id(clip)]) for clip in gameplay_clips}
    distinct_window = sum(float(c["end_seconds"]) - float(c["start_seconds"]) for c in gameplay_clips)
    original_mode, footage_beats, transition, scene_duration = _original_mode_for(
        duration, distinct_window, len(beats), bool(gameplay_clips))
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
    if footage_indices:
        middle = (len(beats) + 1) / 2
        slowmo_beat = min(footage_indices, key=lambda i: abs(i - middle))
    segment_paths = []
    headline_paths = []
    timeline = []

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
            cmd = [
                "ffmpeg", "-y", "-ss", f"{source_seek:.3f}", "-t", f"{source_duration:.3f}",
                "-i", str(clip["path"]),
                "-loop", "1", "-framerate", str(FPS), "-i", str(visual),
            ]
            if not has_source_audio:
                cmd += ["-f", "lavfi", "-t", f"{scene_duration:.3f}", "-i",
                        "anullsrc=channel_layout=stereo:sample_rate=48000"]
                audio_filter = (
                    f"[2:a]atrim=duration={scene_duration:.3f},"
                    "asetpts=PTS-STARTPTS[seg_audio];"
                )
            else:
                tempo = f"atempo={1 / SLOWMO_FACTOR:.4f}," if is_slowmo else ""
                audio_filter = (
                    f"[0:a]atrim=duration={source_duration:.3f},asetpts=PTS-STARTPTS,"
                    f"{tempo}aresample=48000,aformat=channel_layouts=stereo,volume=0.35,"
                    f"apad=whole_dur={scene_duration:.3f}[seg_audio];"
                )
            cmd += [
                "-t", f"{scene_duration:.3f}",
                "-filter_complex",
                f"[0:v]scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height},fps={FPS},"
                + (f"setpts={SLOWMO_FACTOR}*PTS,minterpolate=fps={FPS}:mi_mode=mci:me_mode=bidir:vsbmc=1,"
                   if is_slowmo else "")
                + f"{_zoompan_filter(index, width, height, frames=frames)},"
                "eq=contrast=1.12:saturation=1.28:gamma=0.98,unsharp=5:5:0.55,vignette=PI/6,setsar=1[base];"
                "[1:v]format=rgba,fade=t=in:st=0:d=0.18:alpha=1[ui];"
                "[base][ui]overlay=x='if(lt(t,0.18),-100+555.56*t,0)':y=0:shortest=1,format=yuv420p[v];"
                + audio_filter.rstrip(";"),
                "-map", "[v]", "-map", "[seg_audio]", "-r", str(FPS), "-t", f"{scene_duration:.3f}",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
                "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", "2", str(segment)
            ]
        else:
            cmd = [
                "ffmpeg", "-y", "-loop", "1", "-framerate", str(FPS), "-i", str(visual),
                "-f", "lavfi", "-t", f"{scene_duration:.3f}", "-i",
                "anullsrc=channel_layout=stereo:sample_rate=48000",
                "-t", f"{scene_duration:.3f}", "-filter_complex",
                f"[0:v]scale={int(width * 1.1) // 2 * 2}:{int(height * 1.1) // 2 * 2},{_zoompan_filter(index, width, height, frames=frames)},"
                "eq=contrast=1.14:saturation=1.36:gamma=0.98,unsharp=5:5:0.6,vignette=PI/6,setsar=1,format=yuv420p[v];"
                f"[1:a]atrim=duration={scene_duration:.3f},asetpts=PTS-STARTPTS[seg_audio]",
                "-map", "[v]", "-map", "[seg_audio]", "-r", str(FPS),
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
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
            "motion": motion_preset_for_scene(index),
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
        "duration_seconds": assembled_seconds,
        "scene_count": len(timeline),
        "scene_change_interval_seconds": round(scene_duration - transition, 3),
        "transition_seconds": round(transition, 3),
        "gameplay_scene_count": sum(1 for row in timeline if row["source_file"]),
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
            "-r", str(FPS), "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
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
    # transition. One pass does both overlays and captions, so there is no
    # extra encode generation.
    captioned_video = assembled_video
    overlay_fragment, overlay_label = headline_overlay_filters(timeline, headline_paths)
    caption_filters = word_caption_filters(word_timings, width, height) if word_timings else ""
    if overlay_fragment and caption_filters:
        chain = overlay_fragment + f";[{overlay_label}]{caption_filters}[vout]"
        out_label = "vout"
    elif overlay_fragment:
        chain = overlay_fragment
        out_label = overlay_label
    elif caption_filters:
        chain = f"[0:v]{caption_filters}[vout]"
        out_label = "vout"
    else:
        chain = ""
    if chain:
        captioned_video = Path(temp_root) / "captioned_video.mp4"
        print("Applying headline overlays + word captions...", flush=True)
        _run(caption_pass_command(assembled_video, headline_paths, chain,
                                  out_label, captioned_video, duration),
             timeout=FFMPEG_CAPTION_TIMEOUT, label="caption pass")
        print("Captions done.", flush=True)

    bed = Path(temp_root) / "original_sfx_bed.wav"
    _make_original_audio_bed(bed, duration, len(beats))
    # Moment peak: the slow-motion beat (the middle footage beat) is where
    # the creator reacts — dip our narration there so their voice comes
    # through (Krishna, 10 Dec 2026).
    peak_start = peak_end = None
    if slowmo_beat is not None:
        peak_start = round((slowmo_beat - 1) * (scene_duration - transition), 3)
        peak_end = round(peak_start + scene_duration, 3)
    # Final audio mix (runs #42/#43, 11 Dec 2026): the narration is
    # normalised to a clean 48 kHz stereo WAV of exactly ``duration``
    # first, and loudnorm is measured on that WAV and applied in linear
    # mode — never a single-pass loudnorm in the live graph (it stalled
    # the mix for ~50 min in run #43 with no output). amix uses
    # duration=first so the mix never waits on a straggler EOF.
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
    print("Audio mix done.", flush=True)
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
