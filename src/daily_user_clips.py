"""Daily orchestrator for the user-supplied short-clips path (Piece 3).

Thin glue over the existing pieces: analysis (``analyze_user_short_clips``),
approval registry (``prepare_auto_moment``), script/render/upload
(``pipeline``). It never downloads third-party videos, never approves a
candidate itself, and never publishes anything publicly.

Media input rules
-----------------
Media comes ONLY from:

(a) a file the user places under ``assets/user_clips/`` (repo-relative path,
    no ``..``, one of .mp4/.mov/.mkv/.webm, at most 60 seconds long), or
(b) a direct HTTPS media URL the user provides as ``source_url`` in the
    manifest. Such a URL is validated with
    ``download_creator_videos.public_https_url()`` and downloaded into
    ``assets/user_clips/`` before analysis, after which it is treated exactly
    like a user-placed file.

A YouTube/Twitch watch-page URL (for example
``https://www.youtube.com/watch?v=...``) is metadata only. It is NEVER
downloaded and NEVER treated as media: if the clip file is missing and the
only source is a watch-page URL, the run refuses with a clear message. No
YouTube downloader or scraper is used anywhere in this path.

Approval gate
-------------
The candidate fingerprint is ``sha256(source_file | sha256(source bytes) |
start | end | creator_name)``. A candidate runs only when that exact
fingerprint has a real human-recorded approval in ``editor_approvals.json``
(``editor_approved`` plus ``reviewed_gameplay_context`` and
``reviewed_permission_scope``). The ``AUTO_APPROVE_AUTHORIZED_MOMENTS``
policy flag is NOT honoured here: it belongs to the authorized-feed policy,
and this path requires a human record even when the flag is set.

Footage choice
--------------
The render uses the candidate's own source excerpt window
(``start_seconds``/``end_seconds`` from the analysis) straight from the
source file, passed to ``pipeline.render()`` as an explicit gameplay clip.
That window works for any clip up to 60 seconds, including clips shorter
than 30 seconds, which ``export_user_short_candidates.py`` cannot export.
Creator attribution travels with the clip dict (``attribution_text``:
``"Gameplay clip: {creator}"``) and in the upload metadata via
``footage_note``.
"""
import argparse
import asyncio
import hashlib
import json
import os
import subprocess
import urllib.request
from pathlib import Path

try:
    from src import analyze_user_short_clips
    from src import prepare_auto_moment
    from src import pipeline
    from src.download_creator_videos import HttpsOnlyRedirect, public_https_url
except ModuleNotFoundError:
    import analyze_user_short_clips
    import prepare_auto_moment
    import pipeline
    from download_creator_videos import HttpsOnlyRedirect, public_https_url

ROOT = Path(__file__).resolve().parents[1]
USER_CLIPS_DIR = ROOT / "assets" / "user_clips"
MANIFEST = USER_CLIPS_DIR / "manifest.json"
CANDIDATES = ROOT / "output" / "audio_moment_candidates.json"
VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm"}
MAX_CLIP_SECONDS = 60.0
MAX_DOWNLOAD_BYTES = 2_000_000_000
AGREEMENT_REFERENCE = "USER_SUPPLIED_SHORT_EXCERPT"
WATCH_PAGE_HOSTS = {
    "youtube.com", "www.youtube.com", "youtu.be", "m.youtube.com",
    "twitch.tv", "www.twitch.tv",
}


def duration(path):
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
        check=True, capture_output=True, text=True
    )
    return float(result.stdout.strip())


def is_watch_page_url(value):
    """True for YouTube/Twitch watch-page hosts: metadata only, never media."""
    from urllib.parse import urlparse
    host = (urlparse(str(value or "")).hostname or "").lower()
    return host in WATCH_PAGE_HOSTS


def fetch_direct_media(entry):
    """Resolve one manifest entry to a local file under assets/user_clips/.

    Returns the local path when the file already exists. When the file is
    missing and the entry carries a direct HTTPS media URL, downloads it
    into assets/user_clips/ and returns the new path. Raises ValueError when
    a watch-page URL is offered as the media source, or when a direct URL
    fails validation or download. Returns None when there is nothing to
    fetch (no file, no usable URL); analysis will skip such an entry.
    """
    rel = Path(str(entry.get("file", "")))
    if rel.is_absolute() or ".." in rel.parts or rel.suffix.lower() not in VIDEO_EXTS:
        return None
    target = (ROOT / rel).resolve()
    if not target.is_relative_to(USER_CLIPS_DIR.resolve()):
        return None
    if target.is_file():
        return target
    url = str(entry.get("source_url", "") or "").strip()
    if not url:
        return None
    if is_watch_page_url(url):
        raise ValueError(
            f"Refusing to treat {url} as media: YouTube/Twitch watch-page URLs "
            "are metadata only and are never downloaded. Place the clip file "
            "under assets/user_clips/ or provide a direct HTTPS media URL."
        )
    if not public_https_url(url):
        raise ValueError(
            f"Refusing to download {url}: not a direct public HTTPS media URL."
        )
    opener = urllib.request.build_opener(HttpsOnlyRedirect())
    request = urllib.request.Request(url, headers={"User-Agent": "PixelviceUserClips/1.0"})
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_suffix(target.suffix + ".download")
    total = 0
    with opener.open(request, timeout=45) as response:
        content_type = response.headers.get_content_type().lower()
        if not (content_type.startswith("video/") or content_type == "application/octet-stream"):
            raise ValueError(f"URL did not return a video file (content type: {content_type}).")
        length = response.headers.get("Content-Length")
        if length and int(length) > MAX_DOWNLOAD_BYTES:
            raise ValueError("Video exceeds the 2 GB safety limit.")
        with partial.open("wb") as out:
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_DOWNLOAD_BYTES:
                    partial.unlink(missing_ok=True)
                    raise ValueError("Video exceeded the 2 GB safety limit while downloading.")
                out.write(chunk)
    if total < 100_000:
        partial.unlink(missing_ok=True)
        raise ValueError("Downloaded file is unexpectedly small.")
    partial.replace(target)
    if duration(target) > MAX_CLIP_SECONDS:
        target.unlink(missing_ok=True)
        raise ValueError("Downloaded clip is longer than 60 seconds; user-supplied clips must be 60 seconds or shorter.")
    print(f"Downloaded direct media URL into {target.relative_to(ROOT)}.")
    return target


def user_clip_fingerprint(source_path, source_file, start, end, creator_name):
    """Stable id for one user-clip candidate.

    sha256 of ``source_file | sha256(source bytes) | start | end |
    creator_name``. Same shape as ``prepare_auto_moment.candidate_fingerprint``
    but keyed on the creator name instead of an agreement reference, which
    this path does not have.
    """
    digest = hashlib.sha256(source_path.read_bytes()).hexdigest()
    identity = f"{source_file}|{digest}|{float(start):.2f}|{float(end):.2f}|{creator_name}"
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()


def is_human_approved(candidate_id):
    """True only for a real human-recorded approval of this fingerprint.

    Requires ``editor_approved`` plus both review flags and the reviewer
    record. Automated-policy approvals (``automated_policy_approval``) are
    deliberately NOT accepted here, even when AUTO_APPROVE_AUTHORIZED_MOMENTS
    is enabled for the authorized-feed policy.
    """
    approvals_path = prepare_auto_moment.APPROVALS
    if not approvals_path.exists():
        return False
    payload = json.loads(approvals_path.read_text(encoding="utf-8"))
    for item in payload.get("approvals", []):
        if (
            item.get("candidate_id") == candidate_id
            and item.get("editor_approved") is True
            and item.get("reviewed_gameplay_context") is True
            and item.get("reviewed_permission_scope") is True
            and item.get("approved_by")
            and item.get("approved_at")
        ):
            return True
    return False


def select_top_candidate(candidates):
    """Highest ai_highlight_score, tie-break by audio_energy_dbfs."""
    return max(
        candidates,
        key=lambda row: (
            float(row.get("ai_highlight_score") or 0),
            float(row.get("audio_energy_dbfs") or -120),
        ),
    )


def validate_candidate(candidate):
    """Re-check the hard rules for the selected candidate.

    Returns (source_path, total_seconds). Raises ValueError on any violation.
    """
    creator = str(candidate.get("creator_name", "")).strip()
    if not creator:
        raise ValueError("Candidate rejected: creator_name is required for attribution.")
    if candidate.get("transformative_use") is not True:
        raise ValueError("Candidate rejected: transformative_use must be true.")
    rel = Path(str(candidate.get("source_file", "")))
    if rel.is_absolute() or ".." in rel.parts or rel.suffix.lower() not in VIDEO_EXTS:
        raise ValueError("Candidate rejected: invalid source clip path.")
    source_path = (ROOT / rel).resolve()
    if not source_path.is_relative_to(USER_CLIPS_DIR.resolve()) or not source_path.is_file():
        raise ValueError("Candidate rejected: source clip is missing or not under assets/user_clips/.")
    total = duration(source_path)
    if total <= 0 or total > MAX_CLIP_SECONDS:
        raise ValueError(
            f"Candidate rejected: source clip is {total:.1f}s; user-supplied clips must be 60 seconds or shorter."
        )
    start = float(candidate.get("start_seconds", 0))
    end = float(candidate.get("end_seconds", 0))
    if start < 0 or end <= start or end > total + 0.10:
        raise ValueError("Candidate rejected: invalid candidate start/end window.")
    return source_path, total


def game_for_manifest_entry(entry):
    """'Grand Theft Auto VI' only when the manifest says the clip is GTA."""
    game = str((entry or {}).get("game", "")).lower()
    if "grand theft auto" in game or "gta" in game:
        return "Grand Theft Auto VI"
    return "Gaming"


def build_topic(candidate, fingerprint, game):
    creator = str(candidate.get("creator_name", "")).strip()
    cues = list(candidate.get("reaction_cues") or [])
    excerpt = " ".join(str(candidate.get("transcript_excerpt", "")).split())
    return {
        "title": f"A standout {game} moment from {creator}",
        "game": game,
        "category": "user_supplied_short_excerpt",
        "moment_type": "AI_CANDIDATE_REQUIRES_CONTEXT_REVIEW",
        "creator_name": creator,
        "setup": f"{creator} shared a short gameplay clip, and this section is the moment the AI review flagged.",
        "what_happened": excerpt or "The audio rises sharply during this section of the clip.",
        "why_it_landed": (
            "AI reaction cues detected: " + ", ".join(cues)
            if cues
            else "The audio and speech signals make this a review candidate; surrounding context still matters."
        ),
        "ai_highlight_score": candidate.get("ai_highlight_score", 0),
        "reaction_cues": cues,
        "transcript_excerpt": excerpt,
        "candidate_audio_energy_dbfs": candidate.get("audio_energy_dbfs"),
        "source_url": candidate.get("source", ""),
        "candidate_id": fingerprint,
        "editor_approved": True,
        "editor_approval_id": fingerprint,
        "approval_mode": "HUMAN_REVIEW",
        "human_review_required": False,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description="Daily user-supplied short-clips run (private-only).")
    parser.add_argument("--audio", type=Path, default=None,
                        help="Use this narration audio file instead of generating TTS (for testing).")
    args = parser.parse_args(argv)

    # Safety guard: uploads from this path are private-only. Never set
    # PUBLISH_MODE here; refuse outright when it is public.
    if os.getenv("PUBLISH_MODE", "private").lower() == "public":
        raise SystemExit(
            "Refusing to run: PUBLISH_MODE is 'public'. Uploads from the "
            "user-clips path are private-only. Unset PUBLISH_MODE (or set it "
            "to 'private') before running this path."
        )

    # Fetch any direct-URL media into assets/user_clips/ before analysis.
    if MANIFEST.is_file():
        manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
        for entry in manifest.get("clips", []):
            try:
                fetch_direct_media(entry)
            except ValueError as exc:
                print(f"Daily user-clips run stopped: {exc}")
                raise SystemExit(2)

    # 1. Run the existing analysis; never proceed without a candidate.
    try:
        analyze_user_short_clips.main()
    except SystemExit as exc:
        message = exc.code if isinstance(exc.code, str) and exc.code else "analysis produced no candidates"
        print(f"Daily user-clips run stopped: {message}")
        raise SystemExit(2)
    if not CANDIDATES.is_file():
        print("Daily user-clips run stopped: analysis did not write output/audio_moment_candidates.json.")
        raise SystemExit(2)
    payload = json.loads(CANDIDATES.read_text(encoding="utf-8"))
    candidates = payload.get("candidates", [])
    if not candidates:
        print("Daily user-clips run stopped: no candidates found. Check clips, audio, manifest, and attribution names.")
        raise SystemExit(2)

    # 2. Select the single top candidate and re-check the hard rules.
    candidate = select_top_candidate(candidates)
    try:
        source_path, _total = validate_candidate(candidate)
    except ValueError as exc:
        print(f"Daily user-clips run stopped: {exc}")
        raise SystemExit(2)

    # 3. Approval gate: never auto-approve.
    creator = str(candidate.get("creator_name", "")).strip()
    fingerprint = user_clip_fingerprint(
        source_path,
        str(candidate.get("source_file", "")),
        float(candidate["start_seconds"]),
        float(candidate["end_seconds"]),
        creator,
    )
    if fingerprint not in prepare_auto_moment.approved_candidate_ids() or not is_human_approved(fingerprint):
        print(
            "UPLOAD BLOCKED: this exact user-clip candidate has no recorded "
            "human editorial approval. Review the clip and its context first; "
            "nothing was rendered or uploaded."
        )
        print(f"Candidate fingerprint: {fingerprint}")
        print("To approve it, add this record to editor_approvals.json:")
        print(json.dumps({
            "candidate_id": fingerprint,
            "editor_approved": True,
            "reviewed_gameplay_context": True,
            "reviewed_permission_scope": True,
            "approved_by": "<reviewer name>",
            "approved_at": "<ISO-8601 timestamp>",
        }, indent=2))
        raise SystemExit(2)

    # 4. Build the topic, script, and narration audio.
    manifest_entry = {}
    if MANIFEST.is_file():
        manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
        manifest_entry = next(
            (row for row in manifest.get("clips", [])
             if str(row.get("file", "")) == str(candidate.get("source_file", ""))),
            {},
        )
    topic = build_topic(candidate, fingerprint, game_for_manifest_entry(manifest_entry))
    script = pipeline.build_script(topic)
    if args.audio is not None:
        if not args.audio.is_file():
            print(f"Daily user-clips run stopped: --audio file not found: {args.audio}")
            raise SystemExit(2)
        audio_path = args.audio
    else:
        audio_path = pipeline.OUT / "voice.mp3"
        pipeline.OUT.mkdir(parents=True, exist_ok=True)
        asyncio.run(pipeline.make_voice(script, audio_path))

    # 5. Render with the candidate's own source excerpt window.
    gameplay_clip = {
        "path": source_path,
        "start_seconds": float(candidate["start_seconds"]),
        "end_seconds": float(candidate["end_seconds"]),
        "creator_name": creator,
        "agreement_reference": AGREEMENT_REFERENCE,
        "attribution_required": True,
        "attribution_text": f"Gameplay clip: {creator}",
    }
    footage_note = (
        f"User-supplied short gameplay excerpt from {creator}, used with "
        f"creator attribution ('Gameplay clip: {creator}'). "
    )
    pipeline.render(topic, script, audio_path,
                    gameplay_clips=[gameplay_clip], footage_note=footage_note)

    # 6. Upload (duplicate-checked and recorded by pipeline.upload_video;
    #    it respects PUBLISH_MODE, which this path already forced private).
    receipt = pipeline.upload_video()
    print(f"Daily user-clips run complete: uploaded {receipt.get('video_id')} "
          f"(privacy: {receipt.get('privacy_status')}).")
    return receipt


if __name__ == "__main__":
    main()
