"""Retention engine (19 Dec 2026, Krishna approved).

Mature, manual-editor look for 20-25yo audience: subtle punch-ins
(never childish shake/bounce), pattern interrupt every ~2s aligned
to speech, cold-open hook frame, seamless loop tail, and a final
boss-level polish pass (grade/sharpen/high-bitrate encode) before
upload. Swipe gate: first 2s must have motion + voice energy or the
candidate is rejected. Honest quality: source-limited 1080x1920 max,
no fake 4K/8K upscale claim.
"""
import math
import re
import subprocess
import wave
from pathlib import Path

MAX_ZOOM = 1.07          # subtle, grown-up punch — not a cartoon zoom
COLD_OPEN_ZOOM = 1.09
INTERRUPT_GAP = 2.0


def pattern_interrupt_times(duration, word_timings=None):
    """Interrupt points every ~2s, snapped to nearest word onset."""
    duration = float(duration)
    if duration < 6:
        return []
    onsets = sorted(float(w.get("start", 0)) for w in (word_timings or [])
                    if w.get("start") is not None)
    times, t = [], INTERRUPT_GAP
    while t < duration - 2.5:
        snapped = min(onsets, key=lambda o: abs(o - t)) if onsets else t
        if abs(snapped - t) > 0.6:
            snapped = t
        if not times or snapped - times[-1] >= 1.4:
            times.append(round(snapped, 3))
        t += INTERRUPT_GAP
    return times


def zoom_expression(duration, interrupts):
    """ffmpeg zoom(t): cold-open decay + gaussian punch at interrupts."""
    terms = [f"{COLD_OPEN_ZOOM - 1:.3f}*exp(-pow(t/0.55,2))"]
    for i, ti in enumerate(interrupts):
        amp = (MAX_ZOOM - 1) if i % 2 == 0 else (MAX_ZOOM - 1) * 0.65
        terms.append(f"{amp:.3f}*exp(-pow((t-{ti:.3f})/0.38,2))")
    return "1+" + "+".join(terms)


def boss_video_filter(duration, interrupts, width, height):
    z = zoom_expression(duration, interrupts)
    loop_start = max(0.0, float(duration) - 0.55)
    return (
        f"[0:v]scale=w='iw*({z})':h='ih*({z})':eval=frame:flags=lanczos,"
        f"crop={int(width)}:{int(height)},split=2[main][head];"
        f"[head]trim=0:0.55,setpts=PTS-STARTPTS+{loop_start:.3f}/TB,"
        f"format=rgba,fade=t=in:st={loop_start:.3f}:d=0.55:alpha=1[looptail];"
        f"[main][looptail]overlay=0:0:enable='gte(t,{loop_start:.3f})',"
        "eq=contrast=1.04:saturation=1.08,cas=0.55,unsharp=5:5:0.45:5:5:0,"
        "format=yuv420p[vout]")


def write_sfx_bed(path, duration, interrupts, sample_rate=48000):
    """Quiet mature thump/whoosh at interrupts (own generated SFX)."""
    n = int(float(duration) * sample_rate)
    samples = [0.0] * n
    import random
    rng = random.Random(42)
    for t in interrupts:
        start, lp = int(t * sample_rate), 0.0
        for j in range(int(0.28 * sample_rate)):
            i = start + j
            if i >= n:
                break
            dt = j / sample_rate
            env = math.exp(-dt * 14) * min(1.0, dt * 40)
            lp += 0.12 * (rng.uniform(-1, 1) - lp)
            samples[i] += env * (0.5 * math.sin(2 * math.pi * (90 - 40 * dt) * dt)
                                 + 0.35 * lp)
    frames = bytearray()
    for v in samples:
        s = max(-32767, min(32767, int(v * 0.16 * 32767)))  # subtle peak
        frames += s.to_bytes(2, "little", signed=True) * 2
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2); w.setsampwidth(2); w.setframerate(sample_rate)
        w.writeframes(bytes(frames))
    return path


def boss_polish_pass(path, duration, width, height, word_timings=None,
                     temp_root=None, timeout=900):
    """Final developer/boss pass on the finished Short, in place."""
    path = Path(path)
    interrupts = pattern_interrupt_times(duration, word_timings)
    sfx = Path(temp_root or path.parent) / "retention_sfx.wav"
    write_sfx_bed(sfx, duration, interrupts)
    tmp = path.with_suffix(".boss.mp4")
    vf = boss_video_filter(duration, interrupts, width, height)
    cmd = ["ffmpeg", "-y", "-i", str(path), "-i", str(sfx),
           "-filter_complex",
           vf + ";[0:a][1:a]amix=inputs=2:duration=first:normalize=0,"
                "alimiter=limit=0.72:level=false[aout]",
           "-map", "[vout]", "-map", "[aout]", "-t", f"{float(duration):.3f}",
           "-r", "60", "-c:v", "libx264", "-preset", "medium", "-crf", "17",
           "-maxrate", "16M", "-bufsize", "32M", "-profile:v", "high",
           "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
           "-movflags", "+faststart", str(tmp)]
    subprocess.run(cmd, check=True, timeout=timeout, capture_output=True)
    tmp.replace(path)
    print(f"Boss polish pass done: {len(interrupts)} pattern interrupts, "
          f"cold-open hook, loop tail, crf17/{width}x{height}.", flush=True)
    return interrupts


def swipe_gate_score(motion_ratio, voice_db, brightness):
    """0-100 first-2s swipe score. Motion+voice dominate."""
    motion = max(0.0, min(1.0, float(motion_ratio))) * 45
    voice = max(0.0, min(1.0, (float(voice_db) + 45) / 25)) * 40
    bright = max(0.0, min(1.0, float(brightness) / 110)) * 15
    return round(motion + voice + bright, 1)


def check_swipe_gate(path, minimum=42.0):
    """Measure first 2s: freeze ratio, mean volume, luma. (ok, score, why)"""
    try:
        fr = subprocess.run(
            ["ffmpeg", "-i", str(path), "-t", "2",
             "-vf", "freezedetect=n=-55dB:d=0.4", "-f", "null", "-"],
            capture_output=True, text=True, timeout=120)
        frozen = sum(float(x) for x in
                     re.findall(r"freeze_duration: ([\d.]+)", fr.stderr))
        motion_ratio = max(0.0, 1.0 - frozen / 2.0)
        vol = subprocess.run(
            ["ffmpeg", "-i", str(path), "-t", "2", "-af", "volumedetect",
             "-f", "null", "-"], capture_output=True, text=True, timeout=120)
        m = re.search(r"mean_volume: (-?[\d.]+) dB", vol.stderr)
        voice_db = float(m.group(1)) if m else -60.0
        lum = subprocess.run(
            ["ffmpeg", "-i", str(path), "-t", "2",
             "-vf", "signalstats,metadata=print:key=lavfi.signalstats.YAVG",
             "-f", "null", "-"], capture_output=True, text=True, timeout=120)
        vals = [float(x) for x in re.findall(r"YAVG=([\d.]+)", lum.stderr)]
        brightness = sum(vals) / len(vals) if vals else 0.0
    except Exception as exc:
        return False, 0.0, f"swipe gate could not measure ({exc})"
    score = swipe_gate_score(motion_ratio, voice_db, brightness)
    ok = score >= minimum and motion_ratio >= 0.35 and voice_db >= -38
    return ok, score, (f"swipe gate {score}/100 (motion {motion_ratio:.2f}, "
                       f"voice {voice_db:.1f}dB, luma {brightness:.0f})")
