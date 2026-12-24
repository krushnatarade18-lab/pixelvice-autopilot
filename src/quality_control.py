"""Dedicated quality-control gate for a rendered PixelVice final MP4.

Stdlib + ffprobe/ffmpeg subprocesses only; no new dependencies.

The structural checks mirror ``src.pipeline.validate_render_media``
exactly (same thresholds, same messages), and this module adds
non-black / non-silent sanity checks so a blank render can never reach
upload. Every check is fail-closed: a missing file, a missing binary,
or a filter error is reported as a failure reason, never raised as an
unhandled exception.

Importable both ways::

    from src.quality_control import check_final_mp4
    from quality_control import check_final_mp4   # with src/ on sys.path
"""

import json
import re
import subprocess
import sys
from pathlib import Path

EXPECTED_WIDTH = 1080
EXPECTED_HEIGHT = 1920
EXPECTED_FPS = 60.0  # ULTRA MAX profile: 60 fps output.
FPS_TOLERANCE = 0.25
DEFAULT_DURATION_RANGE = (44.0, 61.0)
MIN_AUDIO_SAMPLE_RATE = 22050
EXPECTED_AUDIO_SAMPLE_RATE = 48000
EXPECTED_AUDIO_CHANNELS = 2
AUDIO_COVERAGE_TOLERANCE_S = 1.0

# A frame counts as black when at least this fraction of its pixels are
# below the black threshold; a segment counts once it lasts this long.
BLACK_MIN_DURATION_S = 1.0
BLACK_PIC_THRESHOLD = 0.98
# Fail when at least this fraction of the video is black / silent.
BLACK_FRACTION_FAIL = 0.90
SILENCE_NOISE = "-50dB"
SILENCE_MIN_DURATION_S = 1.0
SILENCE_FRACTION_FAIL = 0.90

_BLACK_DURATION_RE = re.compile(r"black_duration:\s*([0-9]+(?:\.[0-9]+)?)")
_SILENCE_DURATION_RE = re.compile(r"silence_duration:\s*([0-9]+(?:\.[0-9]+)?)")

_FFPROBE_ENTRIES = (
    "stream=codec_type,width,height,r_frame_rate,sample_rate,channels,duration"
)


def probe_media_info(path):
    """Run ffprobe and return the parsed JSON dict for *path*.

    Raises FileNotFoundError when the file does not exist and
    RuntimeError when ffprobe is missing, fails, or returns bad JSON.
    Callers that must never raise should use :func:`check_final_mp4`.
    """
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"Media file not found: {path}")
    try:
        probe = subprocess.run(
            ["ffprobe", "-v", "error",
             "-show_entries", _FFPROBE_ENTRIES,
             "-show_entries", "format=duration",
             "-of", "json", str(path)],
            check=True, capture_output=True, text=True, timeout=120,
        )
    except FileNotFoundError as exc:
        raise RuntimeError("ffprobe is not available on PATH.") from exc
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or "").strip()
        raise RuntimeError(f"ffprobe failed on {path}: {detail or exc}") from exc
    try:
        return json.loads(probe.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"ffprobe returned invalid JSON for {path}.") from exc


def check_media_info(media_info, expected_duration_range=DEFAULT_DURATION_RANGE,
                     expected_resolution=(EXPECTED_WIDTH, EXPECTED_HEIGHT)):
    """Structural checks on a parsed ffprobe dict (no file access).

    Mirrors ``src.pipeline.validate_render_media``. Returns
    ``(reasons, details)``: every failed check appends a human-readable
    reason, all checks run even after failures, and ``details`` carries
    the measured values (duration, fps, sample_rate, channels, ...).

    Ultra-max: the expected resolution/duration follow the render's
    target (native source resolution, 25-40s moment window) instead of
    always assuming 1080x1920 / 44-61s. Defaults preserve the old
    behaviour for legacy callers.
    """
    low, high = expected_duration_range
    reasons = []
    streams = media_info.get("streams", []) or []
    video = next((row for row in streams if row.get("codec_type") == "video"), None)
    audio = next((row for row in streams if row.get("codec_type") == "audio"), None)
    try:
        duration = float(media_info.get("format", {}).get("duration", 0) or 0)
    except (TypeError, ValueError):
        duration = 0.0

    width = video.get("width") if video else None
    height = video.get("height") if video else None
    try:
        numerator, denominator = video.get("r_frame_rate", "0/1").split("/")
        fps = float(numerator) / float(denominator)
    except (ValueError, ZeroDivisionError, AttributeError):
        fps = 0.0
    try:
        sample_rate = int(audio.get("sample_rate", 0) or 0) if audio else 0
    except (TypeError, ValueError):
        sample_rate = 0
    try:
        channels = int(audio.get("channels", 0) or 0) if audio else 0
    except (TypeError, ValueError):
        channels = 0
    audio_duration = None
    if audio is not None:
        try:
            audio_duration = float(audio.get("duration", duration) or duration)
        except (TypeError, ValueError):
            audio_duration = duration

    if video is None:
        reasons.append("No video stream found in the MP4.")
    if audio is None:
        reasons.append("No audio stream found in the MP4.")
    if video is not None and (width, height) != tuple(expected_resolution):
        reasons.append(
            f"Output must be {expected_resolution[0]}x{expected_resolution[1]} vertical, "
            f"got {width}x{height}."
        )
    if video is not None and abs(fps - EXPECTED_FPS) > FPS_TOLERANCE:
        reasons.append(f"expected {EXPECTED_FPS:.0f} FPS, got {fps:.2f}.")
    if not low <= duration <= high:
        reasons.append(
            f"expected a {low:g}-{high:g} second Short, got {duration:.2f}s."
        )
    if audio is not None and (sample_rate < MIN_AUDIO_SAMPLE_RATE or channels < 1):
        reasons.append(
            "Audio stream sample rate or channel count is invalid "
            f"(sample_rate={sample_rate}, channels={channels})."
        )
    # The final mix must be the YouTube-standard 48 kHz stereo. A 96 kHz
    # mono output (loudnorm's 192 kHz upsample leaking through amix) is a
    # render bug, not a valid Short — fail it here instead of uploading it.
    if audio is not None and (sample_rate != EXPECTED_AUDIO_SAMPLE_RATE
                              or channels != EXPECTED_AUDIO_CHANNELS):
        reasons.append(
            "Audio must be 48 kHz stereo "
            f"(sample_rate={sample_rate}, channels={channels})."
        )
    if audio is not None and audio_duration is not None:
        if abs(audio_duration - duration) > AUDIO_COVERAGE_TOLERANCE_S:
            reasons.append(
                "audio does not cover the rendered video duration "
                f"(audio {audio_duration:.2f}s vs video {duration:.2f}s)."
            )

    details = {
        "duration": duration,
        "fps": fps,
        "width": width,
        "height": height,
        "sample_rate": sample_rate,
        "channels": channels,
        "audio_duration": audio_duration,
        "video_stream": video is not None,
        "audio_stream": audio is not None,
    }
    return reasons, details


def _run_ffmpeg_filter(path, filter_args):
    """Run ffmpeg with a detection filter; return (stderr, error).

    ``error`` is None on success; otherwise a human-readable message
    describing why the filter could not run (fail closed, never raise).
    """
    cmd = ["ffmpeg", "-v", "info", "-i", str(path)] + filter_args + ["-f", "null", "-"]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    except FileNotFoundError:
        return None, "ffmpeg is not available on PATH."
    except subprocess.TimeoutExpired:
        return None, "ffmpeg detection filter timed out."
    if result.returncode != 0:
        tail = (result.stderr or "").strip().splitlines()
        hint = f": {tail[-1]}" if tail else ""
        return None, f"ffmpeg detection filter failed (exit code {result.returncode}{hint})."
    return result.stderr or "", None


def _check_black_frames(path, duration, details, reasons):
    stderr, error = _run_ffmpeg_filter(path, [
        "-vf", f"blackdetect=d={BLACK_MIN_DURATION_S}:pic_th={BLACK_PIC_THRESHOLD}",
        "-an",
    ])
    if error is not None:
        reasons.append(f"Black-frame check could not run: {error}")
        return
    black_seconds = sum(float(m) for m in _BLACK_DURATION_RE.findall(stderr))
    black_fraction = (black_seconds / duration) if duration > 0 else 0.0
    details["black_seconds"] = round(black_seconds, 3)
    details["black_fraction"] = round(black_fraction, 4)
    if black_fraction >= BLACK_FRACTION_FAIL:
        reasons.append(
            f"Video is mostly black: {black_fraction:.0%} of the video "
            f"({black_seconds:.1f}s of {duration:.1f}s) is black."
        )


def _check_silence(path, audio_duration, details, reasons):
    stderr, error = _run_ffmpeg_filter(path, [
        "-af", f"silencedetect=noise={SILENCE_NOISE}:d={SILENCE_MIN_DURATION_S}",
        "-vn",
    ])
    if error is not None:
        reasons.append(f"Silence check could not run: {error}")
        return
    silence_seconds = sum(float(m) for m in _SILENCE_DURATION_RE.findall(stderr))
    silence_fraction = (silence_seconds / audio_duration) if audio_duration and audio_duration > 0 else 0.0
    details["silence_seconds"] = round(silence_seconds, 3)
    details["silence_fraction"] = round(silence_fraction, 4)
    if silence_fraction >= SILENCE_FRACTION_FAIL:
        reasons.append(
            f"Audio is silent for {silence_fraction:.0%} of the video "
            f"({silence_seconds:.1f}s of {audio_duration:.1f}s)."
        )


def check_final_mp4(path, expected_duration_range=DEFAULT_DURATION_RANGE,
                    expected_resolution=(EXPECTED_WIDTH, EXPECTED_HEIGHT)):
    """Full QC gate for a rendered MP4.

    Returns ``{"passed": bool, "reasons": [str, ...], "details": {...}}``.
    Never raises for a missing/unreadable file, a missing ffprobe/ffmpeg
    binary, or a failing filter run: those are FAIL results with a reason.
    """
    path = Path(path)
    if not path.is_file():
        return {
            "passed": False,
            "reasons": [f"File not found or not readable: {path}"],
            "details": {},
        }
    try:
        media_info = probe_media_info(path)
    except (OSError, RuntimeError) as exc:
        return {"passed": False, "reasons": [str(exc)], "details": {}}

    reasons, details = check_media_info(
        media_info,
        expected_duration_range=expected_duration_range,
        expected_resolution=expected_resolution,
    )
    if details["video_stream"]:
        _check_black_frames(path, details["duration"], details, reasons)
    if details["audio_stream"]:
        _check_silence(path, details["audio_duration"] or details["duration"], details, reasons)
    return {"passed": not reasons, "reasons": reasons, "details": details}


def _measure_band_volume(path, band_filter):
    """Mean volume (dB) of one frequency band via volumedetect."""
    cmd = ["ffmpeg", "-v", "info", "-i", str(path), "-af",
           f"{band_filter},volumedetect", "-vn", "-f", "null", "-"]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None
    match = re.search(r"mean_volume:\s*(-?[0-9]+(?:\.[0-9]+)?)\s*dB",
                      result.stderr or "")
    if not match:
        return None
    try:
        return float(match.group(1))
    except ValueError:
        return None


def measure_loudness(path):
    """(integrated LUFS, true peak dBTP) via loudnorm analysis.

    Either value is None when it cannot be measured.
    """
    cmd = ["ffmpeg", "-y", "-i", str(path), "-af",
           "loudnorm=I=-14:TP=-1.5:LRA=11:print_format=json",
           "-f", "null", "-"]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None, None
    if result.returncode != 0:
        return None, None
    match = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", result.stderr or "")
    if not match:
        return None, None
    try:
        data = json.loads(match.group(0))
        return float(data["input_i"]), float(data["input_tp"])
    except (ValueError, KeyError, json.JSONDecodeError):
        return None, None


def measure_loudness_lufs(path):
    """Integrated loudness (LUFS) of a finished MP4 via loudnorm analysis.

    Returns the float, or None when it cannot be measured. Used by the
    render gate: the 11 Dec video was -25 LUFS (way too quiet) and the
    reference copy targets ~-14 LUFS.
    """
    return measure_loudness(path)[0]


def check_loudness(path, target=-14.0, low=-15.0, high=-12.5,
                   true_peak_max=-1.0):
    """Loudness gate: ~-14 LUFS integrated AND true peak <= -1 dBTP.

    Returns (ok, lufs, reason). The TP leg (GTA6 Shorts QC adoption,
    14 Dec 2026) stops a hot render clipping on YouTube even when its
    integrated loudness looks right.
    """
    lufs, true_peak = measure_loudness(path)
    if lufs is None:
        return False, None, "loudness could not be measured"
    if not low <= lufs <= high:
        return False, lufs, (
            f"loudness {lufs:.2f} LUFS is outside {low:.0f}..{high:.0f} "
            f"(target {target:.0f} LUFS)")
    if true_peak is None:
        return False, lufs, "true peak could not be measured"
    if true_peak > true_peak_max:
        return False, lufs, (
            f"true peak {true_peak:.2f} dBTP is above "
            f"{true_peak_max:.1f} dBTP (loudness {lufs:.2f} LUFS)")
    return True, lufs, f"loudness {lufs:.2f} LUFS, true peak {true_peak:.2f} dBTP"


def voice_clarity_db(path):
    """Voice-clarity check: presence band (2-4 kHz) vs low band (<300 Hz).

    The voice enhancer boosts the presence band so the creator's voice
    sits above the game rumble and the music bed. Returns
    (presence_db, low_db, ratio_db) — ratio_db is presence minus low —
    or None when it cannot be measured. A ratio below about -6 dB means
    the voice is buried in bass; the reference-copy render should be
    well above that.
    """
    presence = _measure_band_volume(
        path, "highpass=f=2000,lowpass=f=4000")
    low = _measure_band_volume(path, "lowpass=f=300")
    if presence is None or low is None:
        return None
    return (presence, low, round(presence - low, 2))


def main(argv=None):
    """CLI: ``python -m src.quality_control <file.mp4>``; exit 0/1."""
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 1:
        print("Usage: python -m src.quality_control <file.mp4>", file=sys.stderr)
        return 2
    result = check_final_mp4(args[0])
    print("PASS" if result["passed"] else "FAIL", args[0])
    for reason in result["reasons"]:
        print(f" - {reason}")
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())


def measure_mean_luma(path):
    """Mean frame brightness (0-255) sampled at 1 fps, or None."""
    import re as _re
    try:
        result = subprocess.run(
            ["ffmpeg", "-v", "info", "-i", str(path),
             "-vf", "fps=1,signalstats,metadata=print:key=lavfi.signalstats.YAVG",
             "-f", "null", "-"], capture_output=True, text=True, timeout=180)
    except (subprocess.SubprocessError, OSError):
        return None
    values = [float(v) for v in _re.findall(r"YAVG=([0-9.]+)", result.stderr or "")]
    if not values:
        return None
    return round(sum(values) / len(values), 2)


def check_brightness(path, minimum=50.0):
    """Dark-footage gate: mean luma must clear ``minimum``/255.

    15 Dec 2026: under-bridge dark footage (fbMGQBV1CI4) held only
    50% of viewers vs 70% the day before. Unmeasurable = fail.
    """
    luma = measure_mean_luma(path)
    if luma is None:
        return False, None, "brightness could not be measured"
    if luma < minimum:
        return False, luma, f"video too dark: mean luma {luma:.0f}/255 (< {minimum:.0f})"
    return True, luma, f"brightness mean luma {luma:.0f}/255"


# --- Framing gate (20 Dec 2026) -------------------------------------------
# The evening video was a narrow gameplay strip between huge blurred
# bars with a tiny facecam; every numeric gate passed it. Measure how
# much of the frame height is SHARP content (row detail) vs blurred
# fill (near-zero detail). Captions/face zone count as sharp, so the
# bar is conservative: a real layout clears it easily, a strip fails.
FRAMING_MIN_SHARP_FRACTION = 0.45
_FRAMING_ROW_DETAIL_MIN = 3.0


def sharp_band_fraction(row_details, threshold=_FRAMING_ROW_DETAIL_MIN):
    """Height fraction of the largest CONTIGUOUS sharp band (pure).

    Scattered sharp rows must not count toward gameplay share:
    captions, the subscribe CTA and the brand pill sit inside the
    blurred bars and inflated the old any-sharp-row fraction to
    ~0.44-0.50 on run #97's strip layout, above the old 0.42 bar,
    even though the contiguous gameplay band was only ~0.41-0.45 of
    frame height. The band height is what the viewer sees.
    """
    rows = list(row_details or [])
    if not rows:
        return 0.0
    best = current = 0
    for detail in rows:
        current = current + 1 if detail >= threshold else 0
        best = max(best, current)
    return best / len(rows)


def _frame_row_details(path, when):
    """Per-row horizontal detail of one frame via ffmpeg PPM, or None."""
    proc = subprocess.run(
        ["ffmpeg", "-v", "error", "-ss", f"{when:.2f}", "-i", str(path),
         "-frames:v", "1", "-vf", "scale=180:-2,format=gray",
         "-f", "image2pipe", "-vcodec", "ppm", "-"],
        capture_output=True, timeout=120)
    data = proc.stdout or b""
    # Parse P5/P6 header: magic, width, height, maxval, single whitespace.
    parts = data.split(None, 4)
    if len(parts) < 5 or parts[0] not in (b"P5", b"P6"):
        return None
    try:
        w, h = int(parts[1]), int(parts[2])
    except ValueError:
        return None
    header_len = len(data) - len(parts[4])
    pixels = data[header_len:]
    channels = 1 if parts[0] == b"P5" else 3
    if len(pixels) < w * h * channels:
        return None
    details = []
    for y in range(h):
        row = pixels[y * w * channels:(y + 1) * w * channels:channels]
        if len(row) < 2:
            details.append(0.0)
            continue
        details.append(
            sum(abs(row[i + 1] - row[i]) for i in range(len(row) - 1))
            / (len(row) - 1))
    return details


def measure_framing_band(path):
    """Median sharp-row fraction over 3 sampled frames, or None."""
    try:
        info = probe_media_info(path)
        duration = float(info.get("format", {}).get("duration", 0) or 0)
    except Exception:
        return None
    if duration <= 0:
        return None
    fractions = []
    for frac in (0.25, 0.5, 0.75):
        try:
            rows = _frame_row_details(path, duration * frac)
        except (subprocess.SubprocessError, OSError):
            rows = None
        if rows:
            fractions.append(sharp_band_fraction(rows))
    if not fractions:
        return None
    fractions.sort()
    return round(fractions[len(fractions) // 2], 3)


def check_framing(path, minimum=FRAMING_MIN_SHARP_FRACTION,
                  geometry_fraction=None):
    """(ok, fraction, reason): reject narrow-strip framing.

    The sharp-band proxy alone is not the gate any more (25 Dec 2026,
    run #106): Layout B geometry put gameplay at 50.6% of frame
    height, but smooth gameplay rows (sky, water, dark walls) fall
    under the row-detail threshold and break the contiguous band, so
    real renders measured 33/24/40% and every candidate failed.
    Lowering the threshold does not separate them either -- blurred
    bars of a detailed scene score higher than smooth sharp gameplay.
    When the render plan's geometry is known, gate on that (same 45%
    bar, not lowered) and keep the sharp measure as a sanity signal
    in the reason. Without geometry, fall back to the sharp band.
    """
    sharp = measure_framing_band(path)
    if geometry_fraction is not None:
        try:
            geometry = float(geometry_fraction)
        except (TypeError, ValueError):
            geometry = None
        if geometry is not None and 0 < geometry <= 1:
            sharp_note = (f"sharp band {sharp:.0%}" if sharp is not None
                          else "sharp band unmeasured")
            if geometry < minimum:
                return False, geometry, (
                    f"narrow-strip framing: gameplay band "
                    f"{geometry:.0%} of frame height "
                    f"(< {minimum:.0%}, {sharp_note})")
            return True, geometry, (
                f"framing gameplay band {geometry:.0%} of frame "
                f"(geometry, {sharp_note})")
    fraction = sharp
    if fraction is None:
        return False, None, "framing could not be measured"
    if fraction < minimum:
        return False, fraction, (
            f"narrow-strip framing: only {fraction:.0%} of frame height "
            f"is sharp content (< {minimum:.0%})")
    return True, fraction, f"framing sharp band {fraction:.0%} of frame"
