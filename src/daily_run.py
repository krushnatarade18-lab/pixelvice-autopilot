"""Daily entry point: yt-dlp top-video main path, user-clips fallback.

Fallback order
--------------
1. Main path: take the ranked candidates from the YouTube Data API
   discovery (``output/ranked_candidates.json``; discovery + ranking are
   run first when the file is missing), download the top video with
   yt-dlp (see ``src/fetch_top_video.py``), detect its best moment with
   the existing analyze/rank modules, extract a 25-40s clip (one part shown
   once, never looped), render the
   cinematic Short with ``pipeline.render()`` (which runs the QC gate),
   and upload it with ``pipeline.upload_video()`` (scheduled for 22:00 IST; which
   duplicate-checks via ``state/published_moments.json`` and the daily
   history). The full download is deleted in a ``finally`` block right
   after the clip is extracted; only the clip and the final Short are kept.
2. Fallback path: the user-supplied short-clips flow in
   ``src/daily_user_clips.py`` (manifest under ``assets/user_clips/``,
   60s cap, creator attribution, human approval gate in
   ``editor_approvals.json``). It never auto-approves.
3. If neither path yields media, print ``no media today`` and exit 0
   gracefully — the workflow must not fail just because there was
   nothing to publish.

Safety
------
Scheduled publish: the owner directed on 2026-12-08 that the daily Short
is uploaded by the 10:00 IST run and goes live at 22:00 IST the same day,
with no approval step and no human review — he has no time to review.
``PUBLISH_MODE`` ``scheduled`` is therefore used here (private until
22:00 IST, when YouTube publishes it automatically). The only gate left
is QC: ``pipeline.render()`` runs the ``check_final_mp4`` gate before any
upload, so a QC failure means no upload at all (and ``no media today`` is
reported). This entry point never sets ``PUBLISH_MODE`` itself; the
workflow sets it.

Approval honesty: the main path has no human approval step — it runs
entirely on the user's explicit direction to fetch the creators' videos
and publish the result directly, with creator attribution in the title
and description. The rendered metadata records this honestly
(``editor_approved`` False, ``approval_mode`` ``AUTOMATED_TOP_VIDEO``,
``human_review_required`` False). The approval gate still applies to the
user-clips fallback path, and the QC gate and duplicate prevention apply
to both paths.
"""
import argparse
import asyncio
import json
import os
import subprocess
from pathlib import Path

try:
    from src import daily_history
    from src import daily_user_clips
    from src import discover_streams
    from src import fetch_top_video
    from src import pipeline
    from src import rank_moments
    from src.analyze_authorized_clips import analyze_clip, natural_moment_window, rank_review_windows
    from src.content_gates import (
        DEFAULT_MOMENT_SECONDS,
        MAX_MOMENT_SECONDS,
        MIN_MOMENT_SECONDS,
        is_gta_relevant,
        transcript_is_usable,
    )
    from src.funny_moment_ai import transcribe_media
except ModuleNotFoundError:
    import daily_history
    import daily_user_clips
    import discover_streams
    import fetch_top_video
    import pipeline
    import rank_moments
    from analyze_authorized_clips import analyze_clip, natural_moment_window, rank_review_windows
    from content_gates import (
        DEFAULT_MOMENT_SECONDS,
        MAX_MOMENT_SECONDS,
        MIN_MOMENT_SECONDS,
        is_gta_relevant,
        transcript_is_usable,
    )
    from funny_moment_ai import transcribe_media

ROOT = Path(__file__).resolve().parents[1]
CREATORS = ROOT / "creators.json"
DOWNLOAD_DIR = fetch_top_video.DOWNLOAD_DIR
# Moment window (ultra-max, 9 Dec 2026): 25-40s of contiguous footage, one
# part shown once. The old 60s window forced a 15s clip to loop to 50s.
CLIP_SECONDS = DEFAULT_MOMENT_SECONDS
MAX_CANDIDATES = 12  # 17 Dec retry: only 1 of 6 scanned had usable speech, then dark-rejected; scan deeper
ANALYSIS_SECONDS = int(os.getenv("TOP_VIDEO_ANALYSIS_SECONDS", "1800"))
AGREEMENT_REFERENCE = "TOP_VIDEO_NO_WRITTEN_PERMISSION_RECORDED"

# Narration voice (Edge TTS) is a network call with no timeout of its own.
# Run 48273781318 (9 Dec 2026) went silent for 57 minutes right after the
# clip was extracted — the next step is make_voice — until the 60-minute
# job timeout cancelled it. Bound it, retry once, then fail fast with a
# clear message instead of burning the whole hour.
VOICE_TIMEOUT_SECONDS = int(os.getenv("VOICE_TIMEOUT_SECONDS", "180"))
VOICE_ATTEMPTS = 2


def generate_narration(script, audio_path, timeout_seconds=VOICE_TIMEOUT_SECONDS,
                       attempts=VOICE_ATTEMPTS):
    """Generate narration with Edge TTS, bounded by a timeout.

    ``pipeline.make_voice`` awaits a Microsoft Edge TTS stream with no
    timeout; on a throttled runner that call can hang indefinitely. Run
    it under ``asyncio.wait_for``, retry once, then raise so the run
    fails fast with a readable cause instead of dying at the job timeout.
    """
    import time

    attempt_count = max(1, int(attempts))
    last_error = None
    for attempt in range(1, attempt_count + 1):
        print(f"Generating narration voice (attempt {attempt}/{attempt_count}, "
              f"timeout {timeout_seconds}s)...", flush=True)
        started = time.monotonic()
        try:
            async def _voice():
                await asyncio.wait_for(
                    pipeline.make_voice(script, audio_path),
                    timeout=float(timeout_seconds),
                )
            asyncio.run(_voice())
        except Exception as exc:  # TimeoutError, network error, TTS error
            last_error = exc
            print(f"Narration voice attempt {attempt} failed after "
                  f"{time.monotonic() - started:.1f}s: "
                  f"{type(exc).__name__}: {exc}", flush=True)
            continue
        print(f"Narration voice ready in {time.monotonic() - started:.1f}s.",
              flush=True)
        return audio_path
    raise RuntimeError(
        f"Narration voice failed after {attempt_count} attempts: "
        f"{type(last_error).__name__}: {last_error}")


def _duration(path):
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
        check=True, capture_output=True, text=True
    )
    return float(result.stdout.strip())


def ensure_ranked_candidates():
    """Ranked candidates, running discovery + ranking first if needed."""
    rows = fetch_top_video.load_ranked_candidates()
    if rows:
        return rows
    print("No ranked candidates file; running discovery and ranking now.")
    try:
        discover_streams.discover()
        rank_moments.main()
    except Exception as exc:
        print(f"Discovery/ranking failed: {type(exc).__name__}: {exc}")
        return []
    return fetch_top_video.load_ranked_candidates()


def fetch_most_replayed(video_id, timeout_seconds=60):
    """YouTube's most-replayed segments for a video, or None.

    Runs yt-dlp --dump-json (no download) and reads the ``heatmap``
    field — the parts where viewers stopped and watched, which is one
    of the moment detector's signals. Bounded to ``timeout_seconds``;
    any failure returns None and the other signals decide — the heatmap
    is a boost, never a blocker.
    """
    url = f"https://www.youtube.com/watch?v={video_id}"
    try:
        result = subprocess.run(
            ["yt-dlp", "--no-check-certificates", "--dump-json",
             "--no-download", "--no-playlist", url],
            capture_output=True, text=True, timeout=timeout_seconds)
    except (FileNotFoundError, subprocess.SubprocessError, OSError):
        return None
    if result.returncode != 0:
        return None
    try:
        info = json.loads(result.stdout)
    except json.JSONDecodeError:
        return None
    heatmap = info.get("heatmap") or []
    rows = []
    for row in heatmap:
        try:
            rows.append({"start": float(row.get("start_time", 0) or 0),
                         "end": float(row.get("end_time", 0) or 0),
                         "value": float(row.get("value", 0) or 0)})
        except (TypeError, ValueError):
            continue
    return rows or None


def detect_top_moment(video_path, analysis_seconds=ANALYSIS_SECONDS, source_score=None, heatmap=None):
    """Best AI-ranked moment window in a downloaded video, or None.

    Moment detection reuses the existing analyze/rank modules. Only the
    first ``analysis_seconds`` (default 30 minutes) are analysed: a full
    multi-hour VOD would not finish inside the daily workflow window.
    Returns the top window plus a clip window that follows the funny
    part's natural length (Krishna, 10 Dec 2026: no fixed 60 s rule — if
    the funny part is 65 s, take 65 s; Shorts run up to 3 min). Each
    ranked window is checked in order: its transcript must be real
    speech, not song lyrics or Whisper-on-music garble (9 Dec 2026: the
    SUPER IDOL lyrics were narrated as a GTA moment). A window whose
    transcript is unusable is skipped, not narrated. Reference copy
    (11 Dec 2026): each surviving window must ALSO pass the most
    powerful moment detector (refcopy.moment_confirmation — laughter /
    surprise / sad reaction + escalation + power score); a boring moment
    is rejected and the next ranked window is tried. ``heatmap`` is the
    optional most-replayed data for the source video (a boost, never a
    blocker).
    """
    total = _duration(video_path)
    if total < MIN_MOMENT_SECONDS:
        print(f"Source is only {total:.0f}s; need at least {MIN_MOMENT_SECONDS}s "
              "for a moment window.")
        return None
    window_end = min(total, float(analysis_seconds))
    if total > window_end:
        # Next-level local scan (Krishna, 18 Dec 2026): a 20-30 min
        # video / live stream's best moment is often past minute 30.
        # Audio-energy prescan is cheap, so scan up to 2 hours, then
        # transcribe ONLY the loudest separated peaks (+-1 min each)
        # instead of hours of speech. Gemini is still the primary.
        scan_end = min(total, 7200.0)
        print(f"Local prescan: audio energy over {scan_end:.0f}s, "
              "transcribing only the loudest peaks...", flush=True)
        windows = analyze_clip({"_path": video_path, "_start": 0.0,
                                "_end": scan_end})
        peaks = []
        for row in sorted(windows, key=lambda r: r["audio_energy_dbfs"],
                          reverse=True):
            centre = (row["start_seconds"] + row["end_seconds"]) / 2
            if any(abs(centre - c) < 90 for c, _ in peaks):
                continue
            peaks.append((centre, row))
            if len(peaks) >= 8:
                break
        transcript = []
        for centre, _row in sorted(peaks):
            seg_start = max(0.0, centre - 35)
            transcript.extend(transcribe_media(
                video_path, seg_start, min(80.0, total - seg_start)))
        print(f"Peak transcription done: {len(transcript)} segments "
              f"around {len(peaks)} peaks.", flush=True)
        ranked = rank_review_windows(windows, transcript, top_n=8,
                                     source_score=source_score)
    else:
        entry = {"_path": video_path, "_start": 0.0, "_end": window_end}
        print(f"Detecting best moment in first {window_end:.0f}s "
              f"(audio analysis + transcription)...", flush=True)
        windows = analyze_clip(entry)
        transcript = transcribe_media(video_path, 0.0, window_end)
        print(f"Transcription done: {len(transcript)} segments.", flush=True)
        ranked = rank_review_windows(windows, transcript, top_n=8,
                                     source_score=source_score)
    if not ranked:
        return None
    for top in ranked:
        # Natural length (Krishna, 10 Dec 2026): the clip window follows
        # the funny part — expand around the peak while the reaction
        # scores, up to 3 min. Fall back to the fixed 60 s window when
        # the expansion cannot be computed.
        natural = natural_moment_window(windows, transcript, top, source_score=source_score)
        if natural is not None:
            start, end = natural
            # Slide the window inside the source without changing its length.
            if start < 0:
                end -= start
                start = 0.0
            if end > total:
                start -= end - total
                end = total
            start = max(0.0, start)
            end = min(total, end)
        else:
            clip_seconds = min(float(CLIP_SECONDS), total)
            clip_seconds = max(MIN_MOMENT_SECONDS, min(MAX_MOMENT_SECONDS, clip_seconds))
            peak = (float(top["start_seconds"]) + float(top["end_seconds"])) / 2
            start = max(0.0, min(peak - clip_seconds / 2, total - clip_seconds))
            end = start + clip_seconds
        window_segments = [
            seg for seg in transcript
            if float(seg.get("end", 0)) >= start and float(seg.get("start", 0)) <= end
        ]
        # Hook-late gate (run #57): first strong word >10 s in -> trim
        # the start to 2 s before it when enough clip remains; if it
        # cannot be trimmed, moment_confirmation rejects the candidate.
        try:
            from src.refcopy import trim_clip_start_for_hook
        except ImportError:
            from refcopy import trim_clip_start_for_hook
        trimmed_start, was_trimmed = trim_clip_start_for_hook(
            start, end, window_segments)
        if was_trimmed:
            print(f"Hook late at {start:.0f}s: trimmed clip start to "
                  f"{trimmed_start:.0f}s so the strong word lands early.")
            start = trimmed_start
            window_segments = [
                seg for seg in transcript
                if float(seg.get("end", 0)) >= start
                and float(seg.get("start", 0)) <= end
            ]
        usable, reason = transcript_is_usable(window_segments)
        if not usable:
            print(f"Moment at {start:.0f}s rejected: transcript {reason}; "
                  "trying the next ranked window.")
            continue
        # Most powerful moment detector (Krishna, 11 Dec 2026 — the most
        # important work): only funny / unexpected / sad-emotional moments
        # with viewers stopping to watch. Fail-closed: a boring moment
        # (the 11 Dec gun-store scene) is rejected here, never uploaded.
        try:
            from src.refcopy import (moment_confirmation,
                                     most_replayed_boost)
        except ImportError:
            from refcopy import (moment_confirmation, most_replayed_boost)
        window_scores = [
            row for row in windows
            if float(row["end_seconds"]) >= start
            and float(row["start_seconds"]) <= end
        ]
        heat_boost = most_replayed_boost(heatmap, start, end) if heatmap else 0.0
        confirmed, power, signals, reject_reasons = moment_confirmation(
            {**top, "clip_start_seconds": start}, window_segments,
            window_scores,
            source_score=source_score, heatmap_boost=heat_boost)
        if not confirmed:
            print(f"Moment at {start:.0f}s rejected by the moment detector: "
                  f"{'; '.join(reject_reasons)}; trying the next ranked window.")
            continue
        print(f"Moment confirmed at {start:.0f}s: power "
              f"{power['power_score']:.1f}, laughter/excitement "
              f"{power['power_laughter_excitement']:.2f}, escalation "
              f"{power['power_escalation']:.2f}.")
        moment = dict(top)
        moment.update({
            "clip_start_seconds": round(start, 2),
            "clip_end_seconds": round(end, 2),
            "total_seconds": round(total, 2),
            "transcript_usable": usable,
            "transcript_reject_reason": "",
            "transcript_status": reason,
            "transcript_excerpt": " ".join(
                str(seg.get("text", "")).strip() for seg in window_segments
            )[:500],
            "funny_moment_confirmed": True,
            "moment_power_score": power["power_score"],
            "moment_signals": signals,
            "moment_reject_reason": "",
            "source_height": _probe_height(video_path),
        })
        return moment
    print("No ranked window has usable speech; trying the next candidate.")
    return None


def gemini_top_moment(video_id, video_path, heatmap=None):
    """Best Gemini-watched moment, trying candidates best-first.

    Next-level (Krishna, 18 Dec 2026): Gemini scans the whole video
    in 30-minute windows (up to 2 hours of a live stream) and returns
    the top moments; each is checked here (usable speech, hook lands
    early) in score order, with YouTube's most-replayed heatmap as a
    bonus, so one bad pick no longer wastes the whole video. Returns
    None when Gemini is unavailable or every candidate fails - the
    local detector is the fallback, never a blocker.
    """
    try:
        from src.gemini_moment import detect_gemini_moments
        from src.refcopy import (first_strong_word_offset,
                                 trim_clip_start_for_hook,
                                 HOOK_LATE_SECONDS, most_replayed_boost)
    except ImportError:
        from gemini_moment import detect_gemini_moments
        from refcopy import (first_strong_word_offset,
                             trim_clip_start_for_hook,
                             HOOK_LATE_SECONDS, most_replayed_boost)
    total = _duration(video_path)
    candidates = detect_gemini_moments(video_id, total_seconds=total)
    if not candidates:
        return None
    if heatmap:
        for cand in candidates:
            cand["score"] = round(cand["score"] + most_replayed_boost(
                heatmap, cand["clip_start_seconds"],
                cand["clip_end_seconds"]), 2)
        candidates.sort(key=lambda c: c["score"], reverse=True)
    for found in candidates:
        start, end = found["clip_start_seconds"], found["clip_end_seconds"]
        segments = transcribe_media(video_path, start, end - start)
        usable, reason = transcript_is_usable(segments)
        if not usable:
            print(f"Gemini moment {start:.0f}s rejected: transcript "
                  f"{reason}; trying the next Gemini candidate.")
            continue
        hook_offset = first_strong_word_offset(segments, clip_start=start)
        if hook_offset is not None and hook_offset > HOOK_LATE_SECONDS:
            trimmed_start, was_trimmed = trim_clip_start_for_hook(
                start, end, segments)
            if not was_trimmed:
                print(f"Gemini moment {start:.0f}s rejected: hook late "
                      f"({hook_offset:.1f}s in, cannot trim); next candidate.")
                continue
            print(f"Hook late: trimmed Gemini clip start {start:.0f}s -> "
                  f"{trimmed_start:.0f}s.")
            start = trimmed_start
            segments = [seg for seg in segments
                        if float(seg.get("end", 0)) >= start]
        return {
            "clip_start_seconds": start,
            "clip_end_seconds": end,
            "total_seconds": round(total, 2),
            "transcript_usable": usable,
            "transcript_reject_reason": "",
            "transcript_status": reason,
            "transcript_excerpt": " ".join(
                str(seg.get("text", "")).strip() for seg in segments)[:500],
            "funny_moment_confirmed": True,
            "moment_power_score": found["score"],
            "moment_signals": {"gemini_reason": found["reason"],
                               "gemini_hook": found["hook"],
                               "gemini_score": found["score"],
                               "gemini_hook_score": found.get("hook_score"),
                               "gemini_payoff_score": found.get("payoff_score")},
            "moment_reject_reason": "",
            "reaction_cues": ["gemini watched the video and picked this moment"],
            "ai_highlight_score": found["score"],
            "source_height": _probe_height(video_path),
        }
    print("All Gemini candidates rejected; using the local detector.")
    return None

def _probe_height(path):
    """Video height via ffprobe, or None when it cannot be probed."""
    try:
        result = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=height",
             "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
            capture_output=True, text=True, timeout=60)
    except (FileNotFoundError, subprocess.SubprocessError, OSError):
        return None
    if result.returncode != 0:
        return None
    try:
        return int(result.stdout.strip())
    except ValueError:
        return None


def extract_clip(source, start, end, dest):
    """Extract a 30-60s clip around a detected moment with ffmpeg."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    result = subprocess.run([
        "ffmpeg", "-y", "-ss", f"{float(start):.2f}", "-i", str(source),
        "-t", f"{float(end) - float(start):.2f}",
        "-map", "0:v:0", "-map", "0:a?",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
        "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", str(dest)
    ], capture_output=True, text=True)
    if result.returncode or not dest.is_file() or dest.stat().st_size == 0:
        dest.unlink(missing_ok=True)
        raise RuntimeError("Could not extract the moment clip: " + (result.stderr or "")[-800:])
    return dest


def game_for_creator(creator_name):
    """DEPRECATED for metadata: a creator's listed games are NOT the
    clip's game (run #57: TheBurntPeanut lists ARC Raiders first, so a
    GTA 6 clip was described as ARC Raiders). Kept only as a GTA check;
    never returns a non-GTA listed game. Use detected_game_for_candidate.
    """
    if CREATORS.is_file():
        try:
            config = json.loads(CREATORS.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            config = {}
        for channel in config.get("channels", []):
            if str(channel.get("name", "")).strip() == str(creator_name).strip():
                for game in channel.get("games", []):
                    lowered = str(game).lower()
                    if "grand theft auto" in lowered or "gta" in lowered:
                        return "Grand Theft Auto VI"
                return "Grand Theft Auto VI"
    return "Grand Theft Auto VI"


def detected_game_for_candidate(candidate):
    """Game from the candidate's own metadata (the main path is GTA 6
    gated, so this is Grand Theft Auto VI; never a creator-list game)."""
    try:
        from src.refcopy import detected_game
    except ImportError:
        from refcopy import detected_game
    return detected_game({
        "source_title": candidate.get("title", ""),
        "source_description": candidate.get("description", ""),
        "tags": candidate.get("tags") or [],
        "gta_relevant": True,
    })


def build_topic(candidate, moment, fingerprint, game):
    creator = (
        str(candidate.get("configured_creator") or candidate.get("channel_title") or "the creator").strip()
    )
    cues = list(moment.get("reaction_cues") or [])
    excerpt = " ".join(str(moment.get("transcript_excerpt", "")).split())
    # Viral-max (9 Dec 2026): the narration budget is ~2.4 words/second of
    # clip. The raw excerpt can be ~100 words — one sentence that long
    # blows the whole budget and gets dropped, leaving a script that never
    # says what actually happened (the 9 Dec e2e script was 47 words of
    # intro for a 60 s video). Cap it at 50 words; the full excerpt stays
    # in transcript_excerpt for the record.
    excerpt_words = excerpt.split()
    what_happened = " ".join(excerpt_words[:50]) if excerpt_words else ""
    # Ultra-max: the topic carries the gate results so the script builder
    # and the render QC can enforce them. The game claim is only honest
    # because the candidate passed is_gta_relevant() before download.
    clip_seconds = float(moment["clip_end_seconds"] - moment["clip_start_seconds"])
    # Groq title from the Gemini moment description (12 Dec 2026);
    # None without a key — the reference title builder still runs.
    signals = moment.get("moment_signals") or {}
    ai_title = None
    try:
        from src.groq_tools import groq_title
    except ImportError:
        from groq_tools import groq_title
    # Detected game wins over whatever the caller passed (run #57).
    game = detected_game_for_candidate(candidate)
    ai_title = groq_title(
        creator, game,
        signals.get("gemini_reason", "") or what_happened,
        signals.get("gemini_hook", ""), excerpt)
    ai_title_source = "groq" if ai_title else ""
    try:
        from src.local_title import title_hook_specific as _specific
    except ImportError:
        from local_title import title_hook_specific as _specific
    if ai_title and not _specific(ai_title):
        print(f"Generic AI title rejected: {ai_title!r}", flush=True)
        ai_title, ai_title_source = None, ""
    if not ai_title:
        try:
            from src.gemini_moment import gemini_title
        except ImportError:
            from gemini_moment import gemini_title
        ai_title = gemini_title(
            creator, game,
            signals.get("gemini_reason", "") or what_happened,
            signals.get("gemini_hook", ""), excerpt)
        ai_title_source = "gemini" if ai_title else ""
        if ai_title and not _specific(ai_title):
            print(f"Generic AI title rejected: {ai_title!r}", flush=True)
            ai_title, ai_title_source = None, ""
    if not ai_title:
        # Run #87: Gemini 429/404 + Groq empty rejected strong
        # candidates at the title gate and emptied the slot. Build a
        # specific local title from the moment evidence instead;
        # generic filler still fails its quality check and rejects.
        try:
            from src.local_title import local_title
            from src.refcopy import series_tag
        except ImportError:
            from local_title import local_title
            from refcopy import series_tag
        ai_title = local_title(
            creator, game,
            signals.get("gemini_reason", "") or what_happened,
            signals.get("gemini_hook", ""), excerpt,
            source_title=candidate.get("title", ""),
            series=series_tag())
        ai_title_source = "local" if ai_title else ""
    # Gemini-designed thumbnail text (Krishna, 18 Dec 2026): max 3
    # huge words. Fail-soft: pipeline derives 3 words from the title.
    thumbnail_design = None
    try:
        from src.gemini_moment import gemini_thumbnail_hook
    except ImportError:
        from gemini_moment import gemini_thumbnail_hook
    try:
        thumbnail_design = gemini_thumbnail_hook(
            creator, game,
            signals.get("gemini_reason", "") or what_happened,
            signals.get("gemini_hook", ""), ai_title or "")
    except Exception:
        thumbnail_design = None
    return {
        "thumbnail_text": (thumbnail_design or {}).get("text", ""),
        "thumbnail_emotion": (thumbnail_design or {}).get("emotion", ""),
        # Run #57: the AI title is the upload title (build_seo_metadata
        # / build_reference_title read ai_title first); groq_title kept
        # for older readers, gemini_title records the actual source.
        "ai_title": ai_title or "",
        "ai_title_source": ai_title_source,
        "gemini_title": ai_title if ai_title_source == "gemini" else "",
        "groq_title": ai_title or "",
        "source_description": candidate.get("description", ""),
        "title": f"A standout {game} moment from {creator}",
        "game": game,
        "category": "top_video_moment",
        "moment_type": "AI_CANDIDATE_REQUIRES_CONTEXT_REVIEW",
        "creator_name": creator,
        "setup": f"{creator} posted a video, and this section is the moment the AI review flagged.",
        "what_happened": what_happened or "The audio rises sharply during this section of the video.",
        "why_it_landed": (
            "AI reaction cues detected: " + ", ".join(cues)
            if cues
            else "The audio and speech signals make this a review candidate; surrounding context still matters."
        ),
        "ai_highlight_score": moment.get("ai_highlight_score", 0),
        "viral_score": moment.get("viral_score", 0),
        "reaction_cues": cues,
        "funny_moment_confirmed": moment.get("funny_moment_confirmed", False),
        "moment_power_score": moment.get("moment_power_score"),
        "moment_reject_reason": moment.get("moment_reject_reason", ""),
        "source_height": moment.get("source_height"),
        "transcript_excerpt": excerpt,
        "transcript_usable": moment.get("transcript_usable", True),
        "transcript_reject_reason": moment.get("transcript_reject_reason", ""),
        "transcript_status": moment.get("transcript_status", "speech"),
        "no_speech": moment.get("transcript_status") == "no-speech",
        "gta_relevant": True,
        "clip_duration_seconds": clip_seconds,
        "candidate_audio_energy_dbfs": moment.get("audio_energy_dbfs"),
        "source_url": fetch_top_video.watch_url(candidate),
        "source_video_id": candidate.get("video_id", ""),
        "source_title": candidate.get("title", ""),
        "candidate_id": fingerprint,
        "editor_approved": False,
        "editor_approval_id": "",
        "approval_mode": "AUTOMATED_TOP_VIDEO",
        "human_review_required": False,  # Owner directed 2026-12-08: scheduled 22:00 IST publish, no review.
    }


def _prepare_entry(candidate):
    """Download one candidate, detect moment, extract clip, score it.

    Returns an entry dict or None. Never raises: one bad candidate must
    not lose the day (16 Dec lesson)."""
    video_id = str(candidate.get("video_id", "")).strip()
    video_path = fetch_top_video.download_candidate(candidate)
    if video_path is None:
        return None
    heatmap = fetch_most_replayed(video_id)
    moment = None
    clip_path = None
    try:
        moment = gemini_top_moment(video_id, video_path, heatmap=heatmap)
        if moment is None:
            moment = detect_top_moment(
                video_path,
                source_score=candidate.get("audience_response_score"),
                heatmap=heatmap)
        if moment is None:
            print(f"No usable moment detected in {video_id}.")
            return None
        clip_path = DOWNLOAD_DIR / f"clip_{video_id}.mp4"
        extract_clip(video_path, moment["clip_start_seconds"],
                     moment["clip_end_seconds"], clip_path)
    except Exception as exc:
        print(f"Could not prepare a clip from {video_id}: "
              f"{type(exc).__name__}: {exc}")
        return None
    finally:
        fetch_top_video.delete_download(video_path)
    creator = str(candidate.get("configured_creator")
                  or candidate.get("channel_title") or "the creator").strip()
    topic_title = f"A standout {detected_game_for_candidate(candidate)} moment from {creator}"
    fingerprint = daily_history.make_fingerprint(
        video_id, moment["clip_start_seconds"],
        moment["clip_end_seconds"], topic_title)
    if daily_history.already_done(fingerprint):
        print(f"Skipping {video_id}: moment already handled.")
        return None
    duration = float(moment["clip_end_seconds"] - moment["clip_start_seconds"])
    try:
        from src.retention_score import score_moment
    except ImportError:
        from retention_score import score_moment
    signals = moment.get("moment_signals") or {}
    score, parts = score_moment(
        clip_path, title=candidate.get("title", ""),
        moment_score=signals.get("gemini_score") or moment.get("viral_score"),
        duration=duration)
    print(f"Tournament candidate {video_id} ({creator}): retention "
          f"{score}/100 {parts}", flush=True)
    return {"candidate": candidate, "moment": moment, "clip_path": clip_path,
            "creator": creator, "fingerprint": fingerprint,
            "duration": duration, "score": score, "parts": parts}


def _render_entry(entry):
    """Render + QC + upload one tournament entry. Receipt or None."""
    candidate, moment = entry["candidate"], entry["moment"]
    clip_path, creator = entry["clip_path"], entry["creator"]
    topic = build_topic(candidate, moment, entry["fingerprint"],
                        detected_game_for_candidate(candidate))
    if not str(topic.get("ai_title") or "").strip():
        print("STRICT REJECT: no specific title (AI and local both failed).", flush=True)
        return None
    script = moment.get("transcript_excerpt", "") or topic.get("transcript_excerpt", "")
    facecam_box = None
    try:
        from src.refcopy import detect_facecam_box
    except ImportError:
        from refcopy import detect_facecam_box
    try:
        facecam_box = detect_facecam_box(clip_path)
    except Exception as exc:
        print(f"Facecam detection failed ({exc}); full-frame gameplay.")
    print(f"Facecam: {facecam_box}" if facecam_box
          else "No facecam — gameplay fills the frame.", flush=True)
    gameplay_clip = {
        "path": clip_path, "start_seconds": 0.0,
        "end_seconds": entry["duration"], "creator_name": creator,
        "agreement_reference": AGREEMENT_REFERENCE,
        "attribution_required": True,
        "attribution_text": f"Gameplay clip: {creator}",
    }
    footage_note = (
        f"Top-ranked creator video from {creator}, downloaded with yt-dlp "
        "at the user's explicit direction, with creator attribution. "
        "No written reuse permission is recorded for this video.")
    print(f"Rendering tournament winner candidate "
          f"(retention {entry['score']}/100) + QC...", flush=True)
    try:
        pipeline.render(topic, script, None,
                        gameplay_clips=[gameplay_clip],
                        footage_note=footage_note,
                        target_duration_seconds=entry["duration"],
                        facecam_box=facecam_box)
    except RuntimeError as exc:
        print(f"QC rejected candidate: {exc}", flush=True)
        return None
    print("Render done, QC passed. Uploading (scheduled 22:00 IST)...",
          flush=True)
    receipt = pipeline.upload_video()
    if not receipt or not receipt.get("video_id"):
        # Upload record loss (16 Dec): never claim success without an ID.
        print("UPLOAD RETURNED NO VIDEO ID — treating as failure.",
              flush=True)
        return None
    print(f"Uploaded {receipt['video_id']} "
          f"(privacy: {receipt.get('privacy_status')}, "
          f"publishAt: {receipt.get('publish_at')}).", flush=True)
    return receipt


def run_main_path(audio_override=None):
    """Tournament path (ultra rebuild 16 Dec): prepare up to 3 scored
    moments from different candidates, render the strongest first,
    fall back to the next on any QC/upload failure. A day is lost
    only if every candidate fails."""
    try:
        from src.preflight import run_preflight
    except ImportError:
        from preflight import run_preflight
    # Idempotency per slot (17 Dec duplicate-upload bug): one upload
    # per publish slot, ever. State committed back by the workflow.
    try:
        from src import pipeline as _pl
    except ImportError:
        import pipeline as _pl
    _slot = _pl.slot_key()
    # Env override so tests never write the real slot record (17 Dec
    # preflight: workflow fast-gate tests wrote a fake "up1" entry for
    # the live slot, which would have made the real run skip upload).
    _state_path = Path(os.getenv("PIXELVICE_SLOT_STATE") or
                       Path(__file__).resolve().parents[1] / "state" / "slot_uploads.json")
    _slots = {}
    if _state_path.exists():
        try:
            _slots = json.loads(_state_path.read_text())
        except Exception:
            _slots = {}
    if _slot in _slots:
        print(f"Slot {_slot} already uploaded: {_slots[_slot]}; skipping.")
        return {"video_id": _slots[_slot], "slot": _slot, "duplicate_guard": True}
    ok, problems = run_preflight(DOWNLOAD_DIR)
    if not ok:
        print(f"Preflight problems (continuing, self-healing): {problems}")
    candidates = ensure_ranked_candidates()
    if not candidates:
        print("Top-video path: no ranked candidates available.")
        return None
    recent_sources = daily_history.recent_source_ids(days=3)
    gated = []
    for candidate in candidates:
        if str(candidate.get("video_id", "")).strip() in recent_sources:
            continue
        relevant, reason = is_gta_relevant(candidate)
        if relevant:
            gated.append(candidate)
        else:
            print(f"Skipping {candidate.get('video_id', '')}: "
                  f"not GTA 6 gameplay ({reason}).")
    if not gated:
        print("no GTA 6 moment today")
        return None
    # Strict gate (18 Dec evening, Krishna): scan deeper until 5
    # candidates PASS the minimum bar; weak ones never enter the
    # tournament. None pass = NO upload this slot, never least-bad.
    try:
        from src.retention_score import strict_gate
    except ImportError:
        from retention_score import strict_gate
    entries, rejected = [], []
    for candidate in gated[:MAX_CANDIDATES]:
        if len(entries) >= 5:
            break
        entry = _prepare_entry(candidate)
        if not entry:
            continue
        ok, reasons = strict_gate(entry["score"], entry["parts"])
        if ok:
            entries.append(entry)
        else:
            rejected.append((entry["candidate"].get("video_id"), entry["score"], reasons))
            print(f"STRICT REJECT {entry['candidate'].get('video_id')} "
                  f"score={entry['score']}: {'; '.join(reasons)}", flush=True)
    if not entries:
        print(f"STRICT GATE: no candidate passed ({len(rejected)} rejected). "
              "NO UPLOAD this slot — empty slot beats a bad video.")
        return {"strict_reject": True, "rejected": rejected}
    # Creator continuity (20 Dec, Vexinta lesson): proven creators on
    # OUR channel win ties/near-ties so YouTube keeps sending the
    # audience it already found. Strict gate above used the RAW
    # score, so the bonus can never rescue a weak clip.
    for e in entries:
        e["continuity_bonus"] = rank_moments.creator_continuity_bonus(e["creator"])
        e["tournament_score"] = round(e["score"] + e["continuity_bonus"], 1)
    entries.sort(key=lambda e: e["tournament_score"], reverse=True)
    print("Tournament order: " + ", ".join(
        f"{e['candidate'].get('video_id')}={e['score']}"
        f"+{e['continuity_bonus']}" for e in entries),
        flush=True)
    for entry in entries:
        try:
            receipt = _render_entry(entry)
        except Exception as exc:
            print(f"Render/upload failed for candidate: "
                  f"{type(exc).__name__}: {exc}; trying next.", flush=True)
            receipt = None
        if receipt:
            _slots[_slot] = receipt["video_id"]
            _state_path.parent.mkdir(exist_ok=True)
            _state_path.write_text(json.dumps(_slots, indent=2, sort_keys=True))
            return receipt
    print("All tournament candidates failed QC/upload.")
    return None

def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Daily Pixelvice Short: yt-dlp top-video path, user-clips fallback.")
    parser.add_argument("--audio", type=Path, default=None,
                        help="Use this narration audio file instead of generating TTS (for testing).")
    args = parser.parse_args(argv)

    # Scheduled 22:00 IST publish is the owner's explicit direction
    # (2026-12-08): no approval step, no human review. The QC gate inside
    # pipeline.render() runs before any upload, so a QC failure still means
    # no upload.
    receipt = run_main_path(audio_override=args.audio)
    if receipt is not None:
        if receipt.get("strict_reject"):
            print("no media today (strict quality gate — no bad video)")
        return 0

    print("Top-video path yielded no media; trying the user-clips fallback.")
    fallback_argv = ["--audio", str(args.audio)] if args.audio is not None else []
    try:
        fallback_receipt = daily_user_clips.main(fallback_argv)
    except SystemExit as exc:
        print(f"User-clips fallback stopped (exit {exc.code}); no media today.")
        print("no media today")
        return 0
    if fallback_receipt is not None:
        return 0
    print("no media today")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
