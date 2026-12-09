import asyncio
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from textwrap import wrap

import edge_tts
from PIL import Image, ImageDraw, ImageFont, ImageFilter

try:
    from .shorts_edit import BEAT_COUNT, render_heavy_short
except ImportError:
    from shorts_edit import BEAT_COUNT, render_heavy_short

try:
    from .daily_history import already_done as daily_history_done, find_entry as find_daily_history_entry, record as record_daily_history
except ImportError:
    from daily_history import already_done as daily_history_done, find_entry as find_daily_history_entry, record as record_daily_history

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "output"
W, H = 1080, 1920
VOICE = os.getenv("TTS_VOICE", "en-US-GuyNeural")
PUBLISH_MODE = os.getenv("PUBLISH_MODE", "private").lower()

# Owner-directed 2026-12-08: the daily Short goes live at 22:00 IST every day.
# The run starts at 10:00 IST (triggered from outside GitHub, because GitHub's
# own schedule queue starts late), uploads in the morning, and YouTube
# publishes it at 22:00 IST. IST has no daylight saving, so a fixed +05:30
# offset is exact.
PUBLISH_HOUR_IST = 22
# PixelVice upload target (public channel ID). Used by the duplicate
# check so it can resolve the uploads playlist by ID instead of
# mine=True, which the upload-only OAuth scope cannot call.
UPLOAD_CHANNEL_ID = os.getenv("YOUTUBE_CHANNEL_ID", "UCgq6wHWOiea7HIQq429X6Hw")
IST = timezone(timedelta(hours=5, minutes=30))


def scheduled_publish_at(now=None):
    """Next 22:00 IST as an RFC 3339 UTC timestamp for YouTube ``publishAt``.

    When the run happens after 22:00 IST, tomorrow's 22:00 IST is returned.
    """
    now_utc = now or datetime.now(timezone.utc)
    now_ist = now_utc.astimezone(IST)
    target_ist = now_ist.replace(hour=PUBLISH_HOUR_IST, minute=0, second=0, microsecond=0)
    if target_ist <= now_ist:
        target_ist = target_ist + timedelta(days=1)
    return target_ist.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def upload_status():
    """YouTube ``status`` block for the configured publish mode.

    Returns ``(status_dict, publish_at_or_None)``. ``scheduled`` means the
    video stays private until 22:00 IST, when YouTube publishes it.
    """
    if PUBLISH_MODE == "scheduled":
        publish_at = scheduled_publish_at()
        return (
            {"privacyStatus": "private", "publishAt": publish_at,
             "selfDeclaredMadeForKids": False},
            publish_at,
        )
    return (
        {"privacyStatus": "public" if PUBLISH_MODE == "public" else "private",
         "selfDeclaredMadeForKids": False},
        None,
    )

FPS = 25
SCENE_SECONDS = 3.5


def run(cmd):
    subprocess.run(cmd, check=True)


def choose_topic():
    # Prefer an editor-reviewed international stream-moment queue when present.
    moment_queue = ROOT / "moments.json"
    queue_path = moment_queue if moment_queue.exists() else ROOT / "topics.json"
    topics = json.loads(queue_path.read_text(encoding="utf-8"))
    if not topics:
        raise RuntimeError(f"{queue_path.name} has no entries")
    return topics[date.today().toordinal() % len(topics)]


def build_script(topic):
    # A reviewed moment gets an original explanation, not a repost pretending to be original.
    if topic.get("auto_detected_candidate"):
        creator = topic.get("creator_name", "the streamer").strip()
        peak = topic.get("candidate_audio_energy_dbfs")
        score = topic.get("ai_highlight_score")
        cues = ", ".join(topic.get("reaction_cues", []))
        transcript = " ".join(str(topic.get("transcript_excerpt", "")).split())[:180]
        peak_note = f"The captured audio reaches {peak} dBFS here. " if peak is not None else ""
        score_note = f"The AI review score is {score} out of 100. " if score is not None else ""
        cue_note = f"The speech detector picked up reaction cues like {cues}. " if cues else ""
        transcript_note = f"One short transcript excerpt: {transcript}. " if transcript else ""
        return (
            f"Here's an AI-selected live-stream highlight candidate from {creator}. "
            f"{score_note}{peak_note}{cue_note}{transcript_note}"
            "The system combines speech transcription and audio patterns to find moments worth checking. "
            "That is a clue, not proof that something is funny. "
            "Watch the gameplay, the setup, and the reaction before deciding what makes this moment stand out. "
            "What did you notice? Follow Pixelvice for more gaming moments with context."
        )
    if topic.get("moment_type"):
        title = topic["title"].strip()
        setup = topic.get("setup", "").strip()
        what_happened = topic.get("what_happened", "").strip()
        why_it_landed = topic.get("why_it_landed", "").strip()
        creator = topic.get("creator_name", "").strip()
        game = topic.get("game", "").strip()
        attribution = f"This moment comes from {creator}. " if creator else ""
        game_context = f"It happened in {game}. " if game else ""
        return (
            f"Okay, this live-stream moment is worth a closer look. {title}. "
            f"{attribution}{game_context}{setup} {what_happened} "
            f"Here's why viewers reacted: {why_it_landed} "
            "The funny part is the contrast between what everyone expected and what actually happened. "
            "We're breaking down the context, the reaction, and the detail you might have missed. "
            "This is commentary and analysis, not just a clip repost. "
            "What would your reaction have been? Tell us below, and follow Pixelvice for more international gaming moments."
        )
    title = topic["title"].strip()
    angle = topic.get("angle", topic.get("setup", "A gaming moment worth understanding.")).strip()
    game = topic.get("game", "Gaming").strip()
    category = topic.get("category", "gaming").strip()
    return (
        f"Stop scrolling. Today we're breaking down {title}. {angle} "
        f"This story comes from {game}, in the {category} space. "
        "We'll separate confirmed details from speculation and explain why viewers cared. "
        "What do you think? Drop your take below, and follow Pixelvice for more international gaming moments."
    )


def get_font(size, bold=False):
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
    ]
    for p in candidates:
        if Path(p).exists():
            return ImageFont.truetype(p, size)
    return ImageFont.load_default()


def gradient_background():
    # Original high-energy neon backdrop, not copied from game artwork.
    img = Image.new("RGB", (W, H))
    px = img.load()
    top = (7, 12, 38)
    bottom = (40, 8, 62)
    for y in range(H):
        t = y / (H - 1)
        wave = int(12 * (1 + __import__("math").sin(t * 8)))
        c = tuple(min(255, int(top[i] * (1-t) + bottom[i] * t + (wave if i == 2 else wave//3))) for i in range(3))
        for x in range(W):
            px[x, y] = c
    return img


def make_scene(path, headline, subline, index, total):
    import math
    img = gradient_background()
    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    # Large neon light blooms and diagonal motion streaks.
    gd.ellipse((-300, 250, 650, 1200), fill=(0, 210, 255, 45))
    gd.ellipse((520, 800, 1450, 1850), fill=(255, 0, 160, 55))
    for k in range(8):
        y = 220 + k * 205
        gd.line((0, y + 240, W, y - 120), fill=(65, 190, 255, 32), width=7)
    glow = glow.filter(ImageFilter.GaussianBlur(90))
    img = Image.alpha_composite(img.convert("RGBA"), glow)
    d = ImageDraw.Draw(img)
    accent = [(0, 220, 255), (255, 65, 170), (255, 190, 45), (100, 255, 130)][(index-1) % 4]
    d.rounded_rectangle((54, 130, 1026, 1790), radius=54, outline=(*accent, 190), width=5)
    d.rounded_rectangle((84, 170, 996, 190), radius=10, fill=(*accent, 255))
    d.text((95, 245), "PIXELVICE  /  GTA • OPEN WORLD", font=get_font(31, True), fill=(220, 245, 255, 255))
    d.text((95, 320), f"BEAT {index:02d}  /  {total:02d}", font=get_font(28, True), fill=(*accent, 255))
    # Punchy headline with restrained line count for phone screens.
    y = 600
    for line in wrap(headline.upper(), 16)[:4]:
        d.text((88, y), line, font=get_font(79, True), fill=(255, 255, 255, 255),
               stroke_width=3, stroke_fill=(4, 8, 24, 255))
        y += 112
    y += 45
    for line in wrap(subline, 31)[:4]:
        d.text((95, y), line, font=get_font(39, True), fill=(207, 226, 246, 255))
        y += 60
    # Bottom kinetic progress marker.
    d.rounded_rectangle((95, 1570, 985, 1585), radius=8, fill=(50, 65, 95, 255))
    d.rounded_rectangle((95, 1570, 95 + int(890 * index / total), 1585), radius=8, fill=(*accent, 255))
    d.text((95, 1640), "FAN DISCUSSION • NOT CONFIRMED GAMEPLAY", font=get_font(25, True), fill=(220, 230, 245, 255))
    img.convert("RGB").save(path, quality=95)


async def make_voice(script, path):
    communicate = edge_tts.Communicate(script, VOICE, rate="+5%", pitch="-1Hz")
    await communicate.save(str(path))



def get_licensed_gameplay_clips():
    """
    Read only clips explicitly listed in assets/gameplay/manifest.json.
    Each entry must document permission and a usable licence/source.
    """
    # Only creator-owned or explicitly licensed stream/gameplay clips are eligible.
    candidates = [
        ROOT / "assets" / "stream_moments" / "manifest.json",
        ROOT / "assets" / "gameplay" / "manifest.json",
    ]
    manifest_path = next((p for p in candidates if p.exists()), None)
    if manifest_path is None:
        return []
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        raise RuntimeError("Invalid assets/gameplay/manifest.json") from exc
    clips = []
    required_uses = {"editing", "commentary", "monetized_youtube"}
    for item in manifest.get("clips", []):
        if item.get("permission_confirmed") is not True:
            continue
        if item.get("permission_scope_checked") is not True:
            continue
        if not item.get("license") or not item.get("source") or not item.get("agreement_reference"):
            continue
        if not required_uses.issubset(set(item.get("permitted_uses", []))):
            continue
        if "YouTube" not in item.get("platforms", []):
            continue
        try:
            clip_start = float(item["clip_start_seconds"])
            clip_end = float(item["clip_end_seconds"])
        except (KeyError, TypeError, ValueError):
            continue
        if clip_start < 0 or clip_end <= clip_start:
            continue
        rel = Path(item.get("file", ""))
        if rel.is_absolute() or ".." in rel.parts:
            continue
        path = (ROOT / rel).resolve()
        if not path.is_relative_to(ROOT) or not path.is_file():
            continue
        if path.suffix.lower() not in {".mp4", ".mov", ".mkv", ".webm"}:
            continue
        clips.append({
            "path": path,
            "start_seconds": clip_start,
            "end_seconds": clip_end,
            "creator_name": item.get("creator_name", ""),
            "agreement_reference": item.get("agreement_reference", ""),
            "attribution_required": bool(item.get("attribution_required", False)),
            "attribution_text": item.get("attribution_text", ""),
        })
    return clips


def validate_edit_timeline(timeline, actual_duration):
    scenes = timeline.get("scenes", [])
    if timeline.get("scene_count") != BEAT_COUNT or len(scenes) != BEAT_COUNT:
        raise RuntimeError(f"Preflight failed: expected {BEAT_COUNT} timed editorial scenes.")
    previous_end = 0.0
    allowed_motion = {"punch_in_left", "punch_in_right", "punch_out_left", "punch_out_right"}
    for expected_scene, scene in enumerate(scenes, 1):
        start = float(scene.get("start_seconds", -1))
        end = float(scene.get("end_seconds", -1))
        if abs(start - previous_end) > 0.01 or end <= start:
            raise RuntimeError("Preflight failed: edit timeline contains an invalid or overlapping scene.")
        if scene.get("scene") != expected_scene:
            raise RuntimeError("Preflight failed: edit timeline scene numbering is not sequential.")
        if scene.get("motion") not in allowed_motion:
            raise RuntimeError("Preflight failed: scene is missing a supported camera-motion preset.")
        visual_type = scene.get("visual_type")
        if visual_type not in {"authorized_gameplay_with_hud", "original_motion_graphic"}:
            raise RuntimeError("Preflight failed: scene has an unknown visual type.")
        source_file = scene.get("source_file")
        if visual_type == "authorized_gameplay_with_hud" and not source_file:
            raise RuntimeError("Preflight failed: gameplay visual is missing its source file.")
        if visual_type == "original_motion_graphic" and source_file:
            raise RuntimeError("Preflight failed: original graphic scene must not reference gameplay footage.")
        if source_file:
            source_in = scene.get("source_in_seconds")
            source_out = scene.get("source_out_seconds")
            if source_in is None or source_out is None or float(source_in) < 0 or float(source_out) <= float(source_in):
                raise RuntimeError("Preflight failed: gameplay scene has invalid source in/out timecodes.")
            if Path(str(source_file)).name != str(source_file):
                raise RuntimeError("Preflight failed: timeline source file must be a basename, not a local path.")
            if not scene.get("agreement_reference"):
                raise RuntimeError("Preflight failed: gameplay scene is missing its agreement reference.")
        previous_end = end
    if not scenes or scenes[0].get("hook") is not True:
        raise RuntimeError("Preflight failed: scene 1 must be the hook.")
    if any(scene.get("hook") for scene in scenes[1:]):
        raise RuntimeError("Preflight failed: only scene 1 may be the hook.")
    gameplay_count = sum(1 for scene in scenes if scene.get("source_file"))
    if timeline.get("gameplay_scene_count", gameplay_count) != gameplay_count:
        raise RuntimeError("Preflight failed: gameplay scene count does not match the timeline.")
    if abs(float(timeline.get("duration_seconds", previous_end)) - previous_end) > 0.75:
        raise RuntimeError("Preflight failed: timeline duration metadata does not match its scene coverage.")
    if abs(previous_end - actual_duration) > 0.75:
        raise RuntimeError("Preflight failed: edit timeline does not cover the rendered video.")
    return scenes


def validate_render_media(media_info):
    # Structural checks live in src.quality_control so the render gate and
    # the final-MP4 gate can never drift apart; this stays a thin wrapper
    # so existing callers keep the same return value and error style.
    try:
        from .quality_control import check_media_info
    except ImportError:
        from quality_control import check_media_info
    reasons, details = check_media_info(media_info)
    if reasons:
        raise RuntimeError("Preflight failed: " + "; ".join(reasons))
    return {"duration": details["duration"], "fps": details["fps"],
            "sample_rate": details["sample_rate"], "channels": details["channels"]}

def render(topic, script, audio_path, gameplay_clips=None, footage_note=None):
    OUT.mkdir(exist_ok=True)
    if gameplay_clips is None:
        gameplay_clips = get_licensed_gameplay_clips()
    attribution_lines = []
    for clip in gameplay_clips:
        if clip.get("attribution_required"):
            attribution_lines.append(clip.get("attribution_text") or f"Footage: {clip.get('creator_name') or 'authorized creator'}")
    attribution_note = ("\n\nCreator attribution:\n" + "\n".join(dict.fromkeys(attribution_lines))) if attribution_lines else ""
    with tempfile.TemporaryDirectory() as td:
        duration = render_heavy_short(
            topic=topic,
            audio_path=audio_path,
            gameplay_clips=gameplay_clips,
            output_path=OUT / "pixelvice_short.mp4",
            temp_root=td,
            narration_script=script,
        )
        timeline_source = Path(td) / "edit_timeline.json"
        if not timeline_source.is_file():
            raise RuntimeError("Render failed: editor did not produce its scene timeline.")
        shutil.copyfile(timeline_source, OUT / "edit_timeline.json")
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,width,height,r_frame_rate,sample_rate,channels,duration",
         "-show_entries", "format=duration", "-of", "json", str(OUT / "pixelvice_short.mp4")],
        check=True, capture_output=True, text=True
    )
    media_info = json.loads(probe.stdout)
    media_quality = validate_render_media(media_info)
    actual_duration = media_quality["duration"]
    timeline = json.loads((OUT / "edit_timeline.json").read_text(encoding="utf-8"))
    scenes = validate_edit_timeline(timeline, actual_duration)
    try:
        from .quality_control import check_final_mp4
    except ImportError:
        from quality_control import check_final_mp4
    quality_control = check_final_mp4(OUT / "pixelvice_short.mp4")
    if not quality_control["passed"]:
        raise RuntimeError("Preflight failed: quality control: " + "; ".join(quality_control["reasons"]))
    (OUT / "preflight.json").write_text(json.dumps({
        "status": "PASS",
        "duration_seconds": round(actual_duration, 2),
        "resolution": "1080x1920",
        "fps": media_quality["fps"],
        "audio_sample_rate": media_quality["sample_rate"],
        "audio_channels": media_quality["channels"],
        "video_stream": True,
        "audio_stream": True,
        "quality_control": {"passed": quality_control["passed"], "reasons": quality_control["reasons"]},
        "timeline_file": "edit_timeline.json",
        "timeline_scene_count": len(scenes),
        "timeline_covers_full_video": True,
        "footage_status": "AUTHORIZED_CLIPS_READY" if gameplay_clips else "WAITING_FOR_AUTHORIZED_CLIPS",
        "authorized_clip_count": len(gameplay_clips),
        "permission_scope_checked": True,
        "source_timecodes_required": True,
        "ai_detector": "faster-whisper tiny.en + reaction-language/audio-energy scoring",
        "ai_highlight_score": topic.get("ai_highlight_score"),
        "reaction_cues": topic.get("reaction_cues", []),
        "funny_moment_confirmed": False,
        "human_context_review_required": topic.get("approval_mode") != "HUMAN_REVIEW",
        "approval_mode": topic.get("approval_mode", "PENDING_HUMAN_REVIEW"),
        "editor_approved": topic.get("editor_approved") is True,
        "editor_approval_id": topic.get("editor_approval_id", ""),
        "expected_footage_beats": BEAT_COUNT - 4 if gameplay_clips else 0,
        "expected_footage_coverage_percent": round(100 * sum(1 for row in scenes if row.get("source_file")) / len(scenes), 1) if gameplay_clips else 0
    }, indent=2), encoding="utf-8")
    (OUT / "script.txt").write_text(script, encoding="utf-8")
    footage_sentence = (
        footage_note.strip() + " " if footage_note
        else "Any creator footage used is listed in the permission-checked media manifest. "
    )
    (OUT / "metadata.json").write_text(json.dumps({
        "title": topic["title"] + " | Pixelvice Gaming Moments #Shorts",
        "content_fingerprint": content_fingerprint(topic),
        "description": (
            f"Original commentary and analysis about {topic.get('game', 'gaming')} and international livestream culture. "
            "Edited with fast cuts, captions, reframing and original sound design. "
            f"{footage_sentence}"
            "A public stream link is not proof of reuse permission."
            f"{attribution_note}\n\n#Gaming #StreamerMoments #Shorts"
        ),
        "tags": ["Gaming", "StreamerMoments", topic.get("game", "Gaming"), "LiveStream", "Shorts"],
        "privacy": PUBLISH_MODE,
        "target_duration_seconds": 60,
        "rendered_duration_seconds": round(actual_duration, 2),
        "footage_status": "AUTHORIZED_CLIPS_READY" if gameplay_clips else "WAITING_FOR_AUTHORIZED_CLIPS",
        "authorized_clip_count": len(gameplay_clips),
        "permission_scope_checked": True,
        "expected_footage_coverage_percent": round(100 * sum(1 for row in scenes if row.get("source_file")) / len(scenes), 1) if gameplay_clips else 0,
        "edit_style": "high-energy documentary pacing; frequent cuts; kinetic captions; zooms; original SFX",
        "ai_detector": "faster-whisper tiny.en + reaction-language/audio-energy scoring",
        "ai_highlight_score": topic.get("ai_highlight_score"),
        "reaction_cues": topic.get("reaction_cues", []),
        "funny_moment_confirmed": False,
        "human_context_review_required": topic.get("approval_mode") != "HUMAN_REVIEW",
        "approval_mode": topic.get("approval_mode", "PENDING_HUMAN_REVIEW"),
        "editor_approved": topic.get("editor_approved") is True,
        "editor_approval_id": topic.get("editor_approval_id", "")
    }, indent=2), encoding="utf-8")


def validate_upload_verification(video_id, response):
    """Require YouTube to return the uploaded video with matching metadata."""
    items = response.get("items", []) if isinstance(response, dict) else []
    if not video_id or not items:
        raise RuntimeError("YouTube upload verification failed: video was not found after upload.")
    item = items[0]
    snippet = item.get("snippet", {})
    status = item.get("status", {})
    if item.get("id") != video_id:
        raise RuntimeError("YouTube upload verification failed: returned video ID does not match.")
    expected = json.loads((OUT / "metadata.json").read_text(encoding="utf-8"))
    expected_privacy = "public" if PUBLISH_MODE == "public" else "private"
    if snippet.get("title") != expected.get("title", "")[:100]:
        raise RuntimeError("YouTube upload verification failed: title does not match the render metadata.")
    if status.get("privacyStatus") != expected_privacy:
        raise RuntimeError("YouTube upload verification failed: privacy status does not match configuration.")
    expected_publish_at = expected.get("publish_at")
    if expected_publish_at and status.get("publishAt") != expected_publish_at:
        raise RuntimeError("YouTube upload verification failed: scheduled publish time does not match configuration.")
    if status.get("uploadStatus") not in {"uploaded", "processed"}:
        raise RuntimeError("YouTube upload verification failed: YouTube has not accepted the uploaded video.")
    return {
        "video_id": video_id,
        "title": snippet.get("title", ""),
        "privacy_status": status.get("privacyStatus"),
        "publish_at": status.get("publishAt"),
        "upload_status": status.get("uploadStatus"),
        "verified": True
    }


def verify_upload_or_accept(video_id, youtube, read_client=None):
    """Best-effort post-upload verification; never crash a good upload.

    ``videos.list`` needs the ``youtube.readonly`` scope, which the
    upload-only OAuth token does not have — it fails with HttpError 403
    "insufficient authentication scopes" (seen 2026-12-09 on run
    48316671923, AFTER videos.insert had already returned video ID
    DTGbwu5ZQ48). An API-key client cannot see a still-private scheduled
    video either (empty items). The insert response returning a video ID
    is itself proof YouTube accepted the upload, so when the read-back is
    unavailable we accept the upload as unverified instead of failing the
    run: the receipt is still written and the published moment recorded,
    so tomorrow's duplicate check can find the video once it is public.

    Returns ``(receipt, verified)``. Strict validation still applies
    whenever the read-back actually returns the video.
    """
    from googleapiclient.errors import HttpError

    clients = [c for c in (read_client, youtube) if c is not None]
    for client in clients:
        try:
            verification = client.videos().list(
                part="snippet,status", id=video_id).execute()
        except HttpError:
            continue
        items = verification.get("items", []) if isinstance(verification, dict) else []
        if not items:
            continue
        return validate_upload_verification(video_id, verification), True
    expected = json.loads((OUT / "metadata.json").read_text(encoding="utf-8"))
    expected_privacy = "public" if PUBLISH_MODE == "public" else "private"
    print("Upload verification unavailable (videos.list needs youtube.readonly "
          "or the video is still private); accepting the insert receipt for "
          f"{video_id}.", flush=True)
    return {
        "video_id": video_id,
        "title": expected.get("title", "")[:100],
        "privacy_status": expected_privacy,
        "publish_at": expected.get("publish_at"),
        "upload_status": "uploaded",
        "verified": False,
        "verification_note": ("videos.list unavailable: upload-only OAuth scope "
                              "cannot read it back and an API-key client cannot "
                              "see a private scheduled video"),
    }, False



def content_fingerprint(topic):
    """Stable idempotency key for one detected moment."""
    import hashlib
    explicit = str(topic.get("candidate_id", "")).strip()
    if explicit:
        return explicit
    identity = "|".join(str(topic.get(key, "")) for key in (
        "title", "creator_name", "game", "transcript_excerpt",
        "candidate_audio_energy_dbfs"
    ))
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()



def published_state_path():
    return ROOT / "state" / "published_moments.json"


def load_published_state():
    path = published_state_path()
    if not path.exists():
        return {"published": []}
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or not isinstance(payload.get("published"), list):
        raise RuntimeError("Published-moment state file is invalid.")
    return payload


def record_published_moment(fingerprint, receipt):
    path = published_state_path()
    payload = load_published_state()
    if any(row.get("content_fingerprint") == fingerprint for row in payload["published"]):
        return False
    payload["published"].append({
        "content_fingerprint": fingerprint,
        "video_id": receipt["video_id"],
        "title": receipt["title"],
        "privacy_status": receipt["privacy_status"],
        "verified_at_utc": receipt["verified_at_utc"]
    })
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return True



def read_only_youtube_client():
    """API-key client for public read-only YouTube calls (no OAuth scopes).

    Returns None when YOUTUBE_DATA_API_KEY is unset; the caller then falls
    back to the OAuth client.
    """
    api_key = os.getenv("YOUTUBE_DATA_API_KEY", "")
    if not api_key.strip():
        return None
    from googleapiclient.discovery import build
    return build("youtube", "v3", developerKey=api_key, cache_discovery=False)


def find_existing_youtube_moment(youtube, fingerprint, channel_id=None):
    """Recover idempotency when YouTube upload succeeded but git state push did not.

    Resolves the uploads playlist by channel ID when one is given. That
    call works with an API key and with the upload-only OAuth scope, while
    channels().list(mine=True) needs the youtube.readonly scope and fails
    with 403 Insufficient Permission on the upload-only token (seen
    2026-12-09). Without a channel ID it keeps the old mine=True path.

    Caveat: an API-key client only sees public videos, so a still-private
    scheduled duplicate from a crashed run would be missed here. The
    persistent published-moment state and daily history remain the primary
    guards for that case; adding youtube.readonly at the next re-auth
    would close it.
    """
    if channel_id:
        channel = youtube.channels().list(part="contentDetails", id=channel_id).execute()
    else:
        channel = youtube.channels().list(part="contentDetails", mine=True).execute()
    channels = channel.get("items", [])
    if not channels:
        raise RuntimeError("Duplicate upload check failed: authenticated channel not found.")
    uploads_id = channels[0]["contentDetails"]["relatedPlaylists"]["uploads"]
    page_token = None
    marker = f"[pixelvice-moment:{fingerprint}]"
    for _ in range(5):
        page = youtube.playlistItems().list(
            part="contentDetails", playlistId=uploads_id,
            maxResults=50, pageToken=page_token
        ).execute()
        ids = [
            item.get("contentDetails", {}).get("videoId")
            for item in page.get("items", [])
        ]
        ids = [video_id for video_id in ids if video_id]
        if ids:
            videos = youtube.videos().list(
                part="snippet,status", id=",".join(ids)
            ).execute()
            for item in videos.get("items", []):
                if marker in item.get("snippet", {}).get("description", ""):
                    return item
        page_token = page.get("nextPageToken")
        if not page_token:
            break
    return None


def upload_video():
    required = ["YOUTUBE_CLIENT_ID", "YOUTUBE_CLIENT_SECRET", "YOUTUBE_REFRESH_TOKEN"]
    missing = [k for k in required if not os.getenv(k)]
    if missing:
        raise RuntimeError("YouTube upload not configured. Missing repository secrets: " + ", ".join(missing))
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload
    from googleapiclient.errors import HttpError
    import time

    creds = Credentials(
        token=None,
        refresh_token=os.environ["YOUTUBE_REFRESH_TOKEN"],
        token_uri="https://oauth2.googleapis.com/token",
        client_id=os.environ["YOUTUBE_CLIENT_ID"],
        client_secret=os.environ["YOUTUBE_CLIENT_SECRET"],
        scopes=["https://www.googleapis.com/auth/youtube.upload"],
    )
    youtube = build("youtube", "v3", credentials=creds, cache_discovery=False)
    meta = json.loads((OUT / "metadata.json").read_text(encoding="utf-8"))
    fingerprint = meta.get("content_fingerprint") or hashlib.sha256(meta["title"].encode("utf-8")).hexdigest()
    marker = f"[pixelvice-moment:{fingerprint}]"
    status, publish_at = upload_status()
    body = {
        "snippet": {"title": meta["title"][:100],
                    "description": meta["description"] + "\n\n" + marker,
                    "tags": meta["tags"], "categoryId": "20"},
        "status": status
    }
    video_path = OUT / "pixelvice_short.mp4"
    if not video_path.is_file() or video_path.stat().st_size == 0:
        raise RuntimeError("YouTube upload blocked: rendered MP4 is missing or empty.")
    state = load_published_state()
    previous = next((row for row in state["published"] if row.get("content_fingerprint") == fingerprint), None)
    if previous:
        receipt = {
            "video_id": previous["video_id"],
            "title": previous["title"],
            "privacy_status": previous["privacy_status"],
            "upload_status": "already_published",
            "verified": True,
            "duplicate_prevented": True,
            "content_fingerprint": fingerprint,
            "verified_at_utc": previous["verified_at_utc"],
            "render_file": "pixelvice_short.mp4",
            "render_bytes": video_path.stat().st_size
        }
        (OUT / "upload_receipt.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
        print("Duplicate prevented using persistent published-moment state:", previous["video_id"])
        return receipt

    if daily_history_done(fingerprint):
        daily_entry = find_daily_history_entry(fingerprint) or {}
        receipt = {
            "video_id": daily_entry.get("video_id", ""),
            "title": daily_entry.get("title") or meta["title"],
            "privacy_status": "public" if PUBLISH_MODE == "public" else "private",
            "upload_status": "already_published",
            "verified": True,
            "duplicate_prevented": True,
            "content_fingerprint": fingerprint,
            "verified_at_utc": daily_entry.get("recorded_at_utc") or __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
            "render_file": "pixelvice_short.mp4",
            "render_bytes": video_path.stat().st_size
        }
        (OUT / "upload_receipt.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
        print("Duplicate prevented using daily-run history:", receipt["video_id"] or fingerprint)
        return receipt

    read_client = read_only_youtube_client() or youtube
    existing = find_existing_youtube_moment(read_client, fingerprint, channel_id=UPLOAD_CHANNEL_ID)
    if existing:
        existing_id = existing.get("id")
        receipt, _dup_verified = verify_upload_or_accept(existing_id, youtube, read_client)
        receipt.update({
            "duplicate_prevented": True,
            "content_fingerprint": fingerprint,
            "verified_at_utc": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
            "render_file": "pixelvice_short.mp4",
            "render_bytes": video_path.stat().st_size
        })
        (OUT / "upload_receipt.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
        record_published_moment(fingerprint, receipt)
        print("Duplicate prevented using YouTube upload history:", existing_id)
        return receipt

    if publish_at:
        meta["publish_at"] = publish_at
        (OUT / "metadata.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    media = MediaFileUpload(str(video_path), mimetype="video/mp4", resumable=True, chunksize=8 * 1024 * 1024)
    request = youtube.videos().insert(part="snippet,status", body=body, media_body=media)
    response = None
    transient_codes = {429, 500, 502, 503, 504}
    for attempt in range(1, 6):
        try:
            while response is None:
                _, response = request.next_chunk()
            break
        except HttpError as exc:
            code = getattr(getattr(exc, "resp", None), "status", None)
            if code not in transient_codes or attempt == 5:
                raise
            delay = min(2 ** attempt, 30)
            print(f"Transient YouTube upload error HTTP {code}; retrying in {delay}s (attempt {attempt}/5).")
            time.sleep(delay)
    video_id = response.get("id") if isinstance(response, dict) else None
    if not video_id:
        raise RuntimeError("YouTube upload response did not include a video ID.")

    # Confirm the video exists and its configured privacy state matches
    # when YouTube lets us read it back; the insert receipt is proof of
    # upload, so an unavailable read-back must not fail a good upload.
    receipt, verified = verify_upload_or_accept(video_id, youtube, read_client)
    receipt.update({
        "duplicate_prevented": False,
        "content_fingerprint": fingerprint,
        "verified_at_utc": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
        "render_file": "pixelvice_short.mp4",
        "render_bytes": video_path.stat().st_size
    })
    (OUT / "upload_receipt.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    record_published_moment(fingerprint, receipt)
    record_daily_history(fingerprint, {"status": "published", "title": receipt["title"], "video_id": video_id})
    print("YouTube upload " + ("verified" if verified else "accepted (verification unavailable)") + ":",
          video_id, "| privacy:", receipt["privacy_status"])
    return receipt


def main():
    topic = choose_topic()
    script = build_script(topic)
    OUT.mkdir(exist_ok=True)
    audio = OUT / "voice.mp3"
    asyncio.run(make_voice(script, audio))
    render(topic, script, audio)
    secrets_ready = all(os.getenv(k) for k in ["YOUTUBE_CLIENT_ID", "YOUTUBE_CLIENT_SECRET", "YOUTUBE_REFRESH_TOKEN"])
    if os.getenv("SKIP_UPLOAD", "false").lower() == "true":
        print("Upload skipped by configuration; rendered file is available as an Actions artifact.")
    elif secrets_ready:
        # Never publish a graphics-only placeholder as a real gameplay-moment Short.
        preflight = json.loads((OUT / "preflight.json").read_text(encoding="utf-8"))
        if (
            preflight.get("footage_status") != "AUTHORIZED_CLIPS_READY"
            or int(preflight.get("authorized_clip_count", 0)) < 1
        ):
            print(
                "UPLOAD BLOCKED: no permission-checked gameplay clip is available. "
                "The render is retained as an artifact for testing, but it will not be "
                "published as a creator/gameplay moment."
            )
        elif topic.get("editor_approved") is not True or not topic.get("editor_approval_id"):
            print(
                "UPLOAD BLOCKED: this exact clip has no recorded human editorial approval. "
                "Review the candidate and add its candidate_id to editor_approvals.json first."
            )
        else:
            upload_video()
    else:
        print("YouTube OAuth secrets are not configured yet. Render succeeded; upload skipped.")
    print("Render complete:", OUT / "pixelvice_short.mp4")


if __name__ == "__main__":
    main()
