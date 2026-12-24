import asyncio
import hashlib
import json
import os
import re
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
# 3/day slots (Krishna 17 Dec): live 06:30, 19:30, 22:30 IST.
PUBLISH_SLOTS_IST = ("06:30", "19:30", "22:30")
def publish_slot_ist():
    raw = os.getenv("PUBLISH_SLOT_IST", "22:30").strip()
    try:
        h, m = (int(x) for x in raw.split(":"))
        assert 0 <= h <= 23 and 0 <= m <= 59
    except Exception:
        return (22, 30)
    return (h, m)
def slot_key(now=None):
    """Idempotency key: IST publish date + slot, e.g. 2026-12-18T06:30."""
    h, m = publish_slot_ist()
    now_ist = (now or datetime.now(timezone.utc)).astimezone(IST)
    target = now_ist.replace(hour=h, minute=m, second=0, microsecond=0)
    if target <= now_ist:
        target += timedelta(days=1)
    return target.strftime("%Y-%m-%dT%H:%M")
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
    h, m = publish_slot_ist()
    target_ist = now_ist.replace(hour=h, minute=m, second=0, microsecond=0)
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
             "selfDeclaredMadeForKids": False,
             # Krishna 15 Dec 22:23: AI disclosure OFF (real creator
             # footage, only captions/editing); like count hidden.
             "containsSyntheticMedia": False,
             "publicStatsViewable": False},
            publish_at,
        )
    return (
        {"privacyStatus": "public" if PUBLISH_MODE == "public" else "private",
         "selfDeclaredMadeForKids": False,
         "containsSyntheticMedia": False,
         "publicStatsViewable": False},
        None,
    )

FPS = 60  # ULTRA MAX profile: 60 fps output.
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


def _clean_excerpt(text, max_words=50):
    """Clean a raw transcript excerpt for narration.

    Live transcripts repeat themselves ("We compete differently. We
    compete differently.") and run on without punctuation. For the
    voice-over, drop consecutive repeated 2-4 word phrases, cap at
    ``max_words``, and cut back to the last sentence end inside the cap
    so the narration does not stop mid-thought. The raw excerpt stays
    untouched in ``transcript_excerpt`` for the record — only the spoken
    version is cleaned, and nothing is added or invented.
    """
    words = str(text or "").split()
    if not words:
        return ""
    # Drop a consecutive repeat of the same 2-4 word phrase.
    cleaned = []
    i = 0
    while i < len(words):
        repeated = False
        for size in (4, 3, 2):
            if i + 2 * size <= len(words) and words[i:i + size] == words[i + size:i + 2 * size]:
                cleaned.extend(words[i:i + size])
                i += 2 * size
                repeated = True
                break
        if not repeated:
            cleaned.append(words[i])
            i += 1
    if len(cleaned) > max_words:
        cut = cleaned[:max_words]
        # Cut back to the last sentence end inside the cap, if one is
        # close enough to keep most of the content.
        for j in range(len(cut) - 1, max(0, len(cut) - 16), -1):
            if cut[j].endswith((".", "!", "?")):
                cut = cut[:j + 1]
                break
        cleaned = cut
    return " ".join(cleaned)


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
        # Honest narration (ultra-max, 9 Dec 2026): describe ONLY what the
        # moment analysis actually shows. The old template claimed
        # "It happened in Grand Theft Auto VI" for every video and pasted
        # the raw transcript excerpt — which is how a meme song's garbled
        # lyrics ("did it change in the jungle ocean?") ended up narrated
        # as a GTA moment. The game sentence appears only when the
        # candidate passed the GTA 6 relevance gate, the transcript is
        # quoted only when it was judged real speech, and the script is
        # capped to the clip length so the voice never outruns the video.
        title = topic["title"].strip()
        setup = topic.get("setup", "").strip()
        creator = topic.get("creator_name", "").strip()
        game = topic.get("game", "").strip()
        # The game claim is honest only when the candidate passed the
        # relevance gate (automated main path) or the topic does not come
        # from the automated path at all (human-reviewed / legacy topics).
        main_path = topic.get("approval_mode") == "AUTOMATED_TOP_VIDEO"
        game_ok = bool(game) and (topic.get("gta_relevant") is True or not main_path)
        # Viral-max (9 Dec 2026): the first second decides whether anyone
        # stays. "Okay, this live-stream moment is worth a closer look"
        # is a weak pattern interrupt. Open with "Wait for it" + the
        # creator's own title (their words, proven to attract clicks) —
        # a prompt, not a claim, so it stays honest.
        if (game_ok or not main_path) and title:
            opening = f"Wait for it. {title}."
        else:
            opening = "Okay, this live-stream moment is worth a closer look."
        sentences = [opening]

        def _sentence(text):
            text = str(text).strip()
            if not text:
                return ""
            return text if text.endswith((".", "!", "?")) else text + "."

        if creator:
            sentences.append(f"This moment comes from {creator}.")
        if game_ok:
            sentences.append(f"It happened in {game}.")
        if setup:
            sentences.append(_sentence(setup))
        if topic.get("transcript_usable") is not False:
            what_happened = topic.get("what_happened", "").strip()
            if what_happened:
                # A raw transcript excerpt can be ~100 words in one
                # run-on sentence. The budget loop drops any sentence
                # that does not fit — which used to drop the excerpt
                # entirely (9 Dec e2e: 47 words of intro for a 60 s
                # video). Cap it at 50 words so the script always says
                # what actually happened.
                what_happened = _clean_excerpt(what_happened)
                sentences.append(_sentence(what_happened))
            elif topic.get("no_speech"):
                sentences.append("There is no commentary in this clip. The gameplay speaks for itself.")
        else:
            sentences.append("There is no clear speech in this clip, so listen to the game audio and watch what happens.")
        why_it_landed = topic.get("why_it_landed", "").strip()
        if why_it_landed and topic.get("transcript_usable") is not False:
            sentences.append(_sentence(f"Here is why viewers reacted: {why_it_landed}"))
        sentences.append("Watch the gameplay, the setup, and the reaction, and judge the context for yourself.")
        sentences.append("This is commentary and analysis, not just a clip repost.")
        # Great ending (Krishna, 10 Dec 2026): the video must end on the
        # payoff, not loop back. The old viral-max loop-back line ("And
        # here it comes again. Wait for it.") made the ending echo the
        # opening; the Short now closes on the moment itself.
        sentences.append("That is the moment — the best seconds of the whole stream.")
        sentences.append("What would your reaction have been? Tell us below, and follow Pixelvice for more international gaming moments.")
        clip_seconds = topic.get("clip_duration_seconds")
        if clip_seconds:
            # ~2.4 words per second of narration: the voice finishes
            # inside the clip instead of being cut off mid-sentence.
            # (KittenTTS at speed 1.2 and Edge TTS at +5% both speak
            # ~2.5 words/second, so 2.4 leaves a small safety margin.)
            budget = max(20, int(float(clip_seconds) * 2.4))
            kept, words = [], 0
            for sentence in sentences:
                sentence_words = len(sentence.split())
                if kept and words + sentence_words > budget:
                    break
                kept.append(sentence)
                words += sentence_words
            sentences = kept
        return " ".join(sentences)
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


def validate_edit_timeline(timeline, actual_duration, transition_seconds=0.0):
    scenes = timeline.get("scenes", [])
    # Steady reference copy (Krishna, 12 Dec 2026): ONE continuous shot
    # exactly like the live stream — a single scene, motion "steady",
    # no cuts or punch zooms. The legacy beat edit still needs its
    # 32+ timed scenes.
    steady = bool(timeline.get("steady"))
    if steady:
        if timeline.get("scene_count") != len(scenes) or len(scenes) != 1:
            raise RuntimeError(
                f"Preflight failed: steady edit must be exactly 1 scene, got {len(scenes)}.")
    elif timeline.get("scene_count") != len(scenes) or len(scenes) < BEAT_COUNT:
        raise RuntimeError(f"Preflight failed: expected at least {BEAT_COUNT} timed editorial scenes, got {len(scenes)}.")
    previous_end = 0.0
    allowed_motion = {"steady"} if steady else {
        "punch_in_left", "punch_in_right", "punch_out_left", "punch_out_right"}
    for expected_scene, scene in enumerate(scenes, 1):
        start = float(scene.get("start_seconds", -1))
        end = float(scene.get("end_seconds", -1))
        # With cinematic transitions each scene starts one transition
        # earlier than the previous scene ends (cross-dissolve overlap);
        # with hard cuts it must start exactly at the previous end.
        expected_start = 0.0 if expected_scene == 1 else previous_end - transition_seconds
        if abs(start - expected_start) > 0.01 or end <= start:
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


def validate_render_media(media_info, expected_resolution=(1080, 1920),
                          expected_duration_range=(44.0, 61.0)):
    # Structural checks live in src.quality_control so the render gate and
    # the final-MP4 gate can never drift apart; this stays a thin wrapper
    # so existing callers keep the same return value and error style.
    # Ultra-max: the expected resolution/duration follow the render's
    # target (native source resolution, 25-60s moment window) instead of
    # always assuming 1080x1920 / 44-61s.
    try:
        from .quality_control import check_media_info
    except ImportError:
        from quality_control import check_media_info
    reasons, details = check_media_info(
        media_info,
        expected_duration_range=expected_duration_range,
        expected_resolution=expected_resolution,
    )
    if reasons:
        raise RuntimeError("Preflight failed: " + "; ".join(reasons))
    return {"duration": details["duration"], "fps": details["fps"],
            "sample_rate": details["sample_rate"], "channels": details["channels"]}

_SEO_STOPWORDS = {"the", "and", "with", "this", "that", "from", "your",
                 "what", "when", "best", "most", "ever", "just", "into", "about"}


def _title_keywords(source_title, limit=5):
    """Meaningful keywords from the creator's own video title."""
    words = []
    for raw in re.findall(r"[A-Za-z0-9]+", str(source_title or "")):
        word = raw.strip()
        if len(word) >= 4 and word.lower() not in _SEO_STOPWORDS and word not in words:
            words.append(word)
    return words[:limit]


def build_seo_metadata(topic, footage_sentence=""):
    """Reference-style SEO (11 Dec 2026): bold claim + specific number.

    The reference Short's title is a bold claim with a specific surprising
    number ("I ranked up 1593% in ONE GAME"); its description is ONE short
    line + hashtags; it has NO tags. Nothing here invents a claim: the
    number comes only from the topic's detected claim (source title /
    transcript), never made up. When no claim number can be extracted,
    the title falls back to the creator's own source title.
    """
    try:
        from .refcopy import (build_reference_title,
                              build_reference_description,
                              title_has_number_or_claim)
    except ImportError:
        from refcopy import (build_reference_title,
                             build_reference_description,
                             title_has_number_or_claim)
    creator = str(topic.get("creator_name", "") or "").strip()
    source_title = str(topic.get("source_title", "") or "").strip()
    title = build_reference_title(topic, moment=topic)
    # Run #57: an AI (Gemini/Groq) title is the upload title even when
    # it carries no number/claim word — previously it was discarded
    # here and the source title reused, while the thumbnail showed the
    # AI title. Source-title fallback only when there is no AI title.
    has_ai_title = any(str(topic.get(k, "") or "").strip()
                       for k in ("ai_title", "gemini_title", "groq_title"))
    if not has_ai_title and not title_has_number_or_claim(title):
        base = source_title or str(topic.get("title", "") or "Gaming moment")
        title = f"{base} | {creator} #Shorts" if creator else f"{base} #Shorts"
        if len(title) > 100:
            cut = title[:100]
            title = cut.rsplit(" ", 1)[0] if " " in cut else cut
    description = build_reference_description(topic)
    try:
        from .refcopy import build_pinned_comment, build_seo_tags
    except ImportError:
        from refcopy import build_pinned_comment, build_seo_tags
    return {"title": title, "description": description,
            "tags": build_seo_tags(topic),
            "pinned_comment": build_pinned_comment(topic)}


def thumbnail_layout(hook, creator="", scale=1):
    """Text geometry for the 1080x1920 thumbnail — bounds guaranteed.

    18 Dec 2026 (xDG0vn3W-IQ): PIXELVICE and the creator name sat
    almost on top of each other and a long creator name / 4-line hook
    could run into the badge or off the frame. Rules here: brand and
    creator separated by a clear gap, creator shrunk to fit, hook at
    most 3 lines (font shrinks first, words dropped only as a last
    resort), every line inside the side margins, hook block ends well
    above the GTA 6 badge.
    """
    # scale=2 renders the 2160x3840 (vertical 4K) thumbnail with the
    # same proven geometry, just doubled (Krishna, 18 Dec 2026).
    margin_x, max_w = 80 * scale, (1080 - 160) * scale
    brand_size, brand_y = 64 * scale, 150 * scale
    brand_font = get_font(brand_size, bold=True)
    brand_h = brand_font.getbbox("PIXELVICE")[3]
    creator = str(creator or "").strip().upper()
    creator_size = 44 * scale
    while creator_size > 24 * scale and creator and \
            get_font(creator_size, bold=True).getlength(creator) > max_w:
        creator_size -= 2 * scale
    creator_y = brand_y + brand_h + 30 * scale  # clear gap under PIXELVICE

    words = str(hook or "GTA 6").upper().split() or ["GTA", "6"]

    def _wrap(size):
        font = get_font(size, bold=True)
        lines, current = [], ""
        for word in words:
            trial = f"{current} {word}".strip()
            if font.getlength(trial) <= max_w:
                current = trial
            else:
                if current:
                    lines.append(current)
                current = word
        if current:
            lines.append(current)
        return lines

    # Shrink to fit 3 lines before dropping any word. The floor was
    # 68 px, which truncated the generic fallback hook ("A STANDOUT
    # GRAND THEFT AUTO VI MOMENT FROM …", Q6SAkM9ptO0, 18 Dec 2026);
    # 50 px still reads clearly on a 1080-wide thumbnail and fits it.
    font_size, lines = 50 * scale, _wrap(50 * scale)
    for size in range(150 * scale, 47 * scale, -6 * scale):
        candidate = _wrap(size)
        if len(candidate) <= 3 and all(
                get_font(size, bold=True).getlength(l) <= max_w
                for l in candidate):
            font_size, lines = size, candidate
            break
    if len(lines) > 3:  # last resort: keep 3 lines, mark the cut
        lines = lines[:3]
        font = get_font(font_size, bold=True)
        while lines[2] and font.getlength(lines[2] + " \u2026") > max_w:
            lines[2] = lines[2].rsplit(" ", 1)[0] if " " in lines[2] else ""
        lines[2] = (lines[2] + " \u2026").strip()
    # A single very long word can still overflow: shrink until it fits.
    while font_size > 28 * scale and any(
            get_font(font_size, bold=True).getlength(l) > max_w for l in lines):
        font_size -= 2 * scale
    line_h = int(font_size * 1.18)
    hook_y = 1180 * scale
    badge_y = 1740 * scale
    return {
        "margin_x": margin_x, "max_text_width": max_w,
        "brand": {"text": "PIXELVICE", "x": margin_x, "y": brand_y,
                  "size": brand_size, "bottom": brand_y + brand_h},
        "creator": {"text": creator, "x": margin_x, "y": creator_y,
                    "size": creator_size},
        "hook_lines": lines, "hook_size": font_size,
        "hook_y": hook_y, "line_height": line_h,
        "hook_bottom": hook_y + line_h * len(lines),
        "badge": {"x": margin_x, "y": badge_y, "w": 330 * scale, "h": 70 * scale},
    }


def thumbnail_hook(topic):
    """Short hook text for the thumbnail, never the long generic title.

    AI title first. When Gemini/Groq failed, topic["title"] is the
    generic "A standout <game> moment from <creator>" template, which
    wrapped to a truncated "… MOMENT FROM …" on Q6SAkM9ptO0
    (18 Dec 2026). The creator name is already drawn separately, so
    the generic template collapses to a short game-moment hook that
    fits at a large size with nothing cut.
    """
    hook = str(topic.get("ai_title") or topic.get("gemini_title")
               or topic.get("groq_title") or topic.get("title")
               or topic.get("source_title") or "GTA 6").strip()
    hook = hook.split("|")[0].strip()
    if re.match(r"a standout\b.*\bmoment from\b", hook, re.IGNORECASE):
        if re.search(r"gta|grand theft auto", hook, re.IGNORECASE):
            return "INSANE GTA 6 MOMENT"
        return "INSANE MOMENT"
    return hook


def short_thumbnail_hook(topic):
    """Max-3-word huge thumbnail text (Krishna, 18 Dec 2026).

    Gemini's designed text first (topic["thumbnail_text"]); otherwise
    the strongest words of the AI title, stopwords dropped. Three
    words at a huge size beat a full sentence nobody can read.
    """
    designed = str(topic.get("thumbnail_text") or "").strip().upper()
    if designed:
        return " ".join(designed.split()[:3])
    hook = thumbnail_hook(topic).upper()
    stop = {"THE", "A", "AN", "IN", "ON", "OF", "TO", "AND", "WITH",
            "FROM", "MOMENT", "STANDOUT"}
    words = [w.strip(".,") for w in hook.split()
             if w.strip(".,") and w.strip(".,") not in stop]
    if not words:
        return "INSANE GTA 6"
    return " ".join(words[:3])


def make_thumbnail(topic, clip_path, output_path, peak_fraction=0.5, facecam_box=None):
    """2160x3840 (vertical 4K) thumbnail: best frame + 3 huge words.

    Grabs one frame near the middle of the clip (the moment window is
    centred on its peak), darkens it, and overlays the hook in big white
    text with a gold PixelVice bar. Free (ffmpeg + Pillow only) and saved
    as output/thumbnail.jpg for the upload step to use via thumbnails.set.
    Returns the output path, or None when the frame grab fails.
    """
    import tempfile

    clip_path = Path(clip_path)
    if not clip_path.is_file():
        return None
    try:
        probe = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", str(clip_path)],
            check=True, capture_output=True, text=True, timeout=60)
        duration = max(1.0, float(probe.stdout.strip()))
    except (subprocess.SubprocessError, ValueError, OSError):
        duration = 30.0
    # Hook = the AI title (short, bold claim), never the long source
    # title (Krishna, 12 Dec 2026 — professional thumbnail).
    hook = short_thumbnail_hook(topic)
    creator = str(topic.get("creator_name", "") or "").strip().upper()
    with tempfile.TemporaryDirectory() as td:
        # Best expressive frame: sample 16 frames, score brightness +
        # contrast + colour saturation + sharpness (edges), so the
        # thumbnail frame is bright, colourful and crisp, not a dark
        # or blurry mid-action smear.
        frame = None
        frame_at = duration / 2
        best_score = -1.0
        for i in range(16):
            cand = Path(td) / f"frame{i}.jpg"
            at = duration * (0.05 + 0.90 * i / 15)
            # Score on a small frame (fast); the winner is re-grabbed
            # at full source quality below.
            grab = subprocess.run(
                ["ffmpeg", "-y", "-v", "error", "-ss", f"{at:.2f}",
                 "-i", str(clip_path), "-frames:v", "1",
                 "-vf", "scale=360:-2", str(cand)],
                capture_output=True, text=True, timeout=120)
            if grab.returncode or not cand.is_file():
                continue
            try:
                from PIL import ImageFilter as _IF
                rgb = Image.open(cand).convert("RGB").resize((90, 160))
                small = rgb.convert("L")
                px = list(small.getdata())
                mean = sum(px) / len(px)
                var = sum((v - mean) ** 2 for v in px) / len(px)
                sat = list(rgb.convert("HSV").split()[1].getdata())
                saturation = sum(sat) / len(sat)
                edges = list(small.filter(_IF.FIND_EDGES).getdata())
                sharpness = sum(edges) / len(edges)
                # Penalise near-black and blown-white frames.
                exposure = 1.0 - abs(mean - 120) / 160.0
                score = (var ** 0.5 + 0.35 * saturation + 0.8 * sharpness) * max(0.2, exposure)
            except Exception:
                continue
            if score > best_score:
                best_score, frame, frame_at = score, cand, at
        if frame is None:
            return None
        full = Path(td) / "frame_full.jpg"
        grab = subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-ss", f"{frame_at:.2f}",
             "-i", str(clip_path), "-frames:v", "1", "-q:v", "2", str(full)],
            capture_output=True, text=True, timeout=120)
        source_frame = Image.open(full if grab.returncode == 0 and full.is_file()
                                  else frame).convert("RGB")
        image = source_frame
        scale = max(2160 / image.width, 3840 / image.height)
        resized = image.resize((int(image.width * scale) + 1,
                                int(image.height * scale) + 1), Image.LANCZOS)
        left = (resized.width - 2160) // 2
        top = (resized.height - 3840) // 2
        image = resized.crop((left, top, left + 2160, top + 3840))
        # Professional pop: saturation + contrast + sharpness, like a
        # Canva thumbnail preset (free, Pillow only).
        from PIL import ImageEnhance, ImageFilter
        image = ImageEnhance.Color(image).enhance(1.4)
        image = ImageEnhance.Contrast(image).enhance(1.18)
        image = ImageEnhance.Brightness(image).enhance(1.05)
        image = image.filter(ImageFilter.UnsharpMask(radius=3, percent=140))
        # Big face (Krishna, 18 Dec 2026): when a facecam box is known,
        # the creator's real face fills the top of the thumbnail at a
        # huge size - emotion is what stops the scroll. Real frame,
        # never a generated face.
        if facecam_box:
            try:
                fx, fy = int(facecam_box["x"]), int(facecam_box["y"])
                fw, fh = int(facecam_box["w"]), int(facecam_box["h"])
                face = source_frame.crop((fx, fy, fx + fw, fy + fh))
                face_w = 2160
                face_h = int(face.height * face_w / max(1, face.width))
                face_h = min(face_h, 1900)
                face = face.resize((face_w, face_h), Image.LANCZOS)
                face = ImageEnhance.Color(face).enhance(1.25)
                face = ImageEnhance.Contrast(face).enhance(1.12)
                image.paste(face, (0, 0))
                ImageDraw.Draw(image).rectangle(
                    (0, face_h - 14, 2160, face_h), fill=(255, 190, 60))
            except Exception:
                pass
        overlay = Image.new("RGBA", image.size, (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)
        draw.rectangle((0, 2200, 2160, 3840), fill=(4, 10, 30, 185))
        image = Image.alpha_composite(image.convert("RGBA"), overlay).convert("RGB")
        draw = ImageDraw.Draw(image)
        gold = (255, 190, 60)
        layout = thumbnail_layout(hook, creator, scale=2)
        draw.rectangle((160, 240, 160 + 520, 264), fill=gold)
        draw.text((layout["brand"]["x"], layout["brand"]["y"]), "PIXELVICE",
                  font=get_font(layout["brand"]["size"], bold=True),
                  fill=(255, 255, 255))
        if layout["creator"]["text"]:
            draw.text((layout["creator"]["x"], layout["creator"]["y"]),
                      layout["creator"]["text"],
                      font=get_font(layout["creator"]["size"], bold=True),
                      fill=gold)
        y = layout["hook_y"]
        for line in layout["hook_lines"]:
            draw.text((layout["margin_x"], y), line,
                      font=get_font(layout["hook_size"], bold=True),
                      fill=(255, 235, 60),
                      stroke_width=10, stroke_fill=(0, 0, 0))
            y += layout["line_height"]
        badge = layout["badge"]
        draw.rounded_rectangle((badge["x"], badge["y"],
                                badge["x"] + badge["w"], badge["y"] + badge["h"]),
                               radius=36, fill=gold)
        draw.text((badge["x"] + 50, badge["y"] + 30), "GTA 6",
                  font=get_font(104, bold=True), fill=(10, 10, 30))
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        # YouTube rejects thumbnails over 2 MB: step quality down
        # until the 2160x3840 file fits, keeping the resolution.
        for quality in (92, 88, 84, 80, 74, 68, 60):
            image.save(output_path, "JPEG", quality=quality)
            if Path(output_path).stat().st_size <= 1_950_000:
                break
    return Path(output_path)


def render(topic, script, audio_path=None, gameplay_clips=None, footage_note=None,
           target_duration_seconds=None, target_resolution=None, facecam_box=None):
    """Render + QC gate. ``target_duration_seconds`` / ``target_resolution``
    come from the daily main path (moment window 25-60s, native source
    resolution); the legacy paths leave them unset and keep the old
    45-60s / 1080x1920 behaviour.

    Reference copy (11 Dec 2026): on the AUTOMATED_TOP_VIDEO main path
    there is ZERO AI narration — ``audio_path`` is ignored, the creator's
    real voice + reactions + game audio carry the video, and the word
    captions come from transcribing the clip itself. ``facecam_box``
    (detected in the source clip) enables the two-part layout: facecam
    on top, gameplay below.
    """
    OUT.mkdir(exist_ok=True)
    if gameplay_clips is None:
        gameplay_clips = get_licensed_gameplay_clips()
    main_path = topic.get("approval_mode") == "AUTOMATED_TOP_VIDEO"
    if target_resolution is None and gameplay_clips:
        # Native source resolution: render at the quality the creator made.
        try:
            from .shorts_edit import native_render_resolution, probe_video_source
        except ImportError:
            from shorts_edit import native_render_resolution, probe_video_source
        # Strict quality gate on the automatic main path only: a
        # <720p source raises here instead of rendering a blurry Short.
        # Manual / smoke / user-clip paths keep the old native behaviour
        # (a human reviews those clips).
        target_resolution = native_render_resolution(
            probe_video_source(gameplay_clips[0]["path"]),
            facecam=bool(facecam_box), strict=main_path)
    if target_resolution is None:
        target_resolution = (1080, 1920)
    if target_duration_seconds is not None:
        expected_duration_range = (15.0, 180.0)  # 17 Dec: best tournament moment was 15s; 25s floor wasted it
    else:
        expected_duration_range = (44.0, 181.0)
    attribution_lines = []
    for clip in gameplay_clips:
        if clip.get("attribution_required"):
            attribution_lines.append(clip.get("attribution_text") or f"Footage: {clip.get('creator_name') or 'authorized creator'}")
    attribution_note = ("\n\nCreator attribution:\n" + "\n".join(dict.fromkeys(attribution_lines))) if attribution_lines else ""
    # Word-by-word kinetic captions (ULTRA MAX): Whisper word timestamps.
    # Reference copy: the captions are timed from the CREATOR's own speech
    # in the clip (no narration exists to transcribe). Legacy paths keep
    # transcribing the narration audio. Falls back to an even split of the
    # script when Whisper cannot measure the timing.
    try:
        from .funny_moment_ai import transcribe_words
    except ImportError:
        from funny_moment_ai import transcribe_words
    narration_path = None
    if main_path:
        if audio_path is not None:
            print("Reference copy: ignoring the narration audio — the daily "
                  "Short carries no AI voice.", flush=True)
    else:
        narration_path = audio_path
    if narration_path is not None:
        word_timings = transcribe_words(narration_path, script)
    else:
        if not gameplay_clips:
            raise RuntimeError("Preflight failed: no clip to transcribe for captions.")
        word_timings = transcribe_words(gameplay_clips[0]["path"], None)
    if not word_timings:
        raise RuntimeError("Preflight failed: no word timings for the kinetic captions.")
    if len(word_timings) < 8:
        raise RuntimeError("Preflight failed: too few word timings for the kinetic captions.")
    # Hook timing BEFORE the expensive render (21 Dec 2026 run #97:
    # 3 of 4 finalists rendered fully, then died on hook-too-late).
    # Re-cut to ~2s before the first strong word when the continuous
    # payoff cut still fits, else reject now and let the next
    # tournament candidate try. Creator-clip path only; the legacy
    # narration path keeps the post-render check below.
    if narration_path is None and len(gameplay_clips or []) == 1:
        try:
            from .refcopy import hook_recut as _hook_recut
        except ImportError:
            from refcopy import hook_recut as _hook_recut
        _clip_seconds = sum(
            float(c["end_seconds"]) - float(c["start_seconds"])
            for c in gameplay_clips)
        _offset, _shifted, _reason = _hook_recut(
            word_timings, topic.get("title", ""), _clip_seconds)
        if _offset is None:
            raise RuntimeError(f"Preflight failed: {_reason}.")
        if _offset > 0:
            print(f"Hook re-cut: first emphasis was late; starting the "
                  f"cut {_offset:.1f}s in (about 2s before the first "
                  f"strong word), {_clip_seconds - _offset:.1f}s remains.",
                  flush=True)
            gameplay_clips = [
                {**c, "start_seconds": float(c["start_seconds"]) + _offset}
                if i == 0 else dict(c)
                for i, c in enumerate(gameplay_clips)]
            word_timings = _shifted
            if target_duration_seconds is not None:
                target_duration_seconds = float(target_duration_seconds) - _offset
    with tempfile.TemporaryDirectory() as td:
        duration = render_heavy_short(
            topic=topic,
            audio_path=narration_path,
            gameplay_clips=gameplay_clips,
            output_path=OUT / "pixelvice_short.mp4",
            temp_root=td,
            narration_script=script,
            target_duration=target_duration_seconds,
            target_width=target_resolution[0],
            target_height=target_resolution[1],
            word_timings=word_timings,
            facecam_box=facecam_box,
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
    media_quality = validate_render_media(
        media_info, expected_resolution=target_resolution,
        expected_duration_range=expected_duration_range)
    actual_duration = media_quality["duration"]
    timeline = json.loads((OUT / "edit_timeline.json").read_text(encoding="utf-8"))
    scenes = validate_edit_timeline(
        timeline, actual_duration,
        transition_seconds=float(timeline.get("transition_seconds", 0.0)))
    # Word-caption inspection (ULTRA MAX QC): the kinetic captions must
    # exist and cover the speech — the last word must end inside the
    # video, not run past it.
    if float(word_timings[-1]["end"]) > actual_duration + 1.0:
        raise RuntimeError("Preflight failed: word captions run past the video duration.")
    if float(word_timings[0]["start"]) < 0:
        raise RuntimeError("Preflight failed: word captions start before the video.")
    # Hook check (reference copy, item 7): the first seconds carry the
    # hook — the first BIG emphasis word should land within the first
    # 3 seconds. A warning only: the moment window's opening seconds can
    # legitimately be game audio before the reaction, and the moment
    # confirmation gate already ensures a genuine reaction exists.
    try:
        from .refcopy import emphasis_words as _emphasis_words
    except ImportError:
        from refcopy import emphasis_words as _emphasis_words
    emphasis = _emphasis_words(word_timings, topic.get("title", ""),
                               " ".join(w.get("word", "") for w in word_timings))
    if emphasis and float(emphasis[0]["start"]) > 5.0:
        raise RuntimeError(
            f"Preflight failed: hook too late — first emphasis word at "
            f"{emphasis[0]['start']:.1f}s (strict gate 18 Dec: max 5s).")
    if emphasis and float(emphasis[0]["start"]) > 3.0:
        print(f"WARNING: hook is late — first emphasis word at "
              f"{emphasis[0]['start']:.1f}s (should be within 3s).", flush=True)
    # Content QC (fix 6): relevance, moment confirmation, no-repeat
    # footage, honest narration, complete-phrase captions. A failure here
    # means no upload at all.
    try:
        from .content_gates import validate_content_qc
    except ImportError:
        from content_gates import validate_content_qc
    # ULTRA MAX: the timeline captions are editorial (headline/subline),
    # not narration captions — the narration is carried by the word-by-word
    # kinetic captions, whose timings were inspected above. Passing
    # captions_from_narration=True here would wrongly check editorial
    # headlines against the script's phrases.
    validate_content_qc(topic, script, scenes,
                        captions_from_narration=False)
    try:
        from .quality_control import (check_final_mp4, check_loudness,
                                      voice_clarity_db)
    except ImportError:
        from quality_control import (check_final_mp4, check_loudness,
                                     voice_clarity_db)
    quality_control = check_final_mp4(
        OUT / "pixelvice_short.mp4",
        expected_duration_range=expected_duration_range,
        expected_resolution=target_resolution)
    if not quality_control["passed"]:
        raise RuntimeError("Preflight failed: quality control: " + "; ".join(quality_control["reasons"]))
    # Framing gate (20 Dec 2026): narrow gameplay strip between
    # blurred bars passed every numeric gate and viewers swiped.
    try:
        from .quality_control import check_framing as _cf
    except ImportError:
        from quality_control import check_framing as _cf
    _layout = timeline.get("layout") or {}
    frame_ok, _band, frame_reason = _cf(
        OUT / "pixelvice_short.mp4",
        geometry_fraction=_layout.get("gameplay_fraction"))
    print(f"Framing gate: {frame_reason}", flush=True)
    if not frame_ok:
        raise RuntimeError(f"Preflight failed: {frame_reason}.")
    # Loudness + voice-clarity gates (11 Dec): the video must be ~-14
    # LUFS (run #44 was -25 LUFS) and the creator's voice must sit above
    # the game rumble (presence band vs low band).
    loudness_ok, loudness_lufs, loudness_reason = check_loudness(OUT / "pixelvice_short.mp4")
    if not loudness_ok:
        raise RuntimeError(f"Preflight failed: {loudness_reason}.")
    try:
        from .quality_control import check_brightness as _cb
    except ImportError:
        from quality_control import check_brightness as _cb
    bright_ok, _luma, bright_reason = _cb(OUT / "pixelvice_short.mp4")
    print(f"Brightness gate: {bright_reason}", flush=True)
    if not bright_ok:
        # 17 Dec: dark footage gets one auto-brighten pass before the
        # candidate is thrown away (skill: hold OR brighten).
        print("Auto-brightening dark render and rechecking...", flush=True)
        _tmp = OUT / "pixelvice_short.bright.mp4"
        subprocess.run(
            ["ffmpeg", "-y", "-i", str(OUT / "pixelvice_short.mp4"),
             "-vf", "eq=brightness=0.09:gamma=1.4:saturation=1.12",
             "-c:v", "libx264", "-preset", "medium", "-crf", "19",
             "-c:a", "copy", str(_tmp)],
            check=True, timeout=600, capture_output=True)
        _tmp.replace(OUT / "pixelvice_short.mp4")
        bright_ok, _luma, bright_reason = _cb(OUT / "pixelvice_short.mp4")
        print(f"Brightness gate after brighten: {bright_reason}", flush=True)
    if not bright_ok:
        raise RuntimeError(f"Preflight failed: {bright_reason}.")
    # Swipe gate (19 Dec 2026): first 2s motion+voice must hold viewers.
    try:
        from .retention_engine import check_swipe_gate
    except ImportError:
        from retention_engine import check_swipe_gate
    swipe_ok, _swipe_score, swipe_reason = check_swipe_gate(
        OUT / "pixelvice_short.mp4")
    print(f"Swipe gate: {swipe_reason}", flush=True)
    if not swipe_ok:
        raise RuntimeError(f"Preflight failed: {swipe_reason}.")
    # Voice-clarity diagnostic (11 Dec): the presence band (2-4 kHz)
    # vs the low band (<300 Hz). A WARNING only, not a hard gate — the
    # ratio depends on the content's own spectrum (a male voice's
    # fundamental lives in the low band, and the rising bed starts at
    # 220 Hz), so it cannot fail a render by itself. The hard gates are
    # the loudness (~-14 LUFS) and the enhancer chain itself. The
    # measured ratio is recorded in the preflight for the record.
    clarity = voice_clarity_db(OUT / "pixelvice_short.mp4")
    if clarity is not None and clarity[2] < -6.0:
        print(f"WARNING: voice clarity ratio {clarity[2]:.1f} dB "
              f"(presence {clarity[0]:.1f} dB vs low {clarity[1]:.1f} dB) "
              f"is below -6 dB — check the voice is clear.", flush=True)
    footage_sentence = (
        footage_note.strip() + " " if footage_note
        else "Any creator footage used is listed in the permission-checked media manifest. "
    )
    seo = build_seo_metadata(topic, footage_sentence=footage_sentence)
    try:
        from .refcopy import title_has_number_or_claim
    except ImportError:
        from refcopy import title_has_number_or_claim
    (OUT / "preflight.json").write_text(json.dumps({
        "status": "PASS",
        "duration_seconds": round(actual_duration, 2),
        "resolution": f"{target_resolution[0]}x{target_resolution[1]}",
        "content_qc": "PASS",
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
        "viral_score": topic.get("viral_score"),
        "reaction_cues": topic.get("reaction_cues", []),
        "funny_moment_confirmed": topic.get("funny_moment_confirmed") is True,
        "moment_power_score": topic.get("moment_power_score"),
        "moment_reject_reason": topic.get("moment_reject_reason"),
        "human_context_review_required": topic.get("approval_mode") != "HUMAN_REVIEW",
        "approval_mode": topic.get("approval_mode", "PENDING_HUMAN_REVIEW"),
        "editor_approved": topic.get("editor_approved") is True,
        "editor_approval_id": topic.get("editor_approval_id", ""),
        "narration": "none" if narration_path is None else "edge-tts",
        "source_height": topic.get("source_height"),
        "facecam_detected": bool(facecam_box),
        "loudness_lufs": loudness_lufs,
        "voice_clarity_db": clarity[2] if clarity else None,
        "title_has_number_or_claim": title_has_number_or_claim(seo["title"]),
        "expected_footage_beats": sum(1 for row in scenes if row.get("source_file")) if gameplay_clips else 0,
        "expected_footage_coverage_percent": round(100 * sum(1 for row in scenes if row.get("source_file")) / len(scenes), 1) if gameplay_clips else 0
    }, indent=2), encoding="utf-8")
    (OUT / "script.txt").write_text(script, encoding="utf-8")
    thumbnail_path = None
    if gameplay_clips:
        try:
            thumbnail_path = make_thumbnail(topic, gameplay_clips[0]["path"],
                                            OUT / "thumbnail.jpg",
                                            facecam_box=facecam_box)
        except Exception as exc:  # Thumbnail is a bonus, never a blocker.
            print(f"Thumbnail generation failed ({exc}); continuing without one.")
    (OUT / "metadata.json").write_text(json.dumps({
        "title": seo["title"],
        "content_fingerprint": content_fingerprint(topic),
        "source_video_id": topic.get("source_video_id", ""),
        "description": seo["description"] + f"{attribution_note}",
        "tags": seo["tags"],
        "thumbnail": "thumbnail.jpg" if thumbnail_path else None,
        "privacy": PUBLISH_MODE,
        "target_duration_seconds": (round(float(target_duration_seconds), 2)
                                    if target_duration_seconds is not None else 60),
        "render_resolution": f"{target_resolution[0]}x{target_resolution[1]}",
        "gta_relevant": topic.get("gta_relevant"),
        "rendered_duration_seconds": round(actual_duration, 2),
        "footage_status": "AUTHORIZED_CLIPS_READY" if gameplay_clips else "WAITING_FOR_AUTHORIZED_CLIPS",
        "authorized_clip_count": len(gameplay_clips),
        "permission_scope_checked": True,
        "expected_footage_coverage_percent": round(100 * sum(1 for row in scenes if row.get("source_file")) / len(scenes), 1) if gameplay_clips else 0,
        "edit_style": "high-energy documentary pacing; frequent cuts; kinetic captions; zooms; original SFX",
        "ai_detector": "faster-whisper tiny.en + reaction-language/audio-energy scoring",
        "ai_highlight_score": topic.get("ai_highlight_score"),
        "reaction_cues": topic.get("reaction_cues", []),
        "funny_moment_confirmed": topic.get("funny_moment_confirmed") is True,
        "moment_power_score": topic.get("moment_power_score"),
        "moment_reject_reason": topic.get("moment_reject_reason"),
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
        "verified_at_utc": receipt.get("verified_at_utc") or __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat()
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
                    "tags": meta["tags"], "categoryId": "20",
                    "defaultLanguage": "en",
                    "defaultAudioLanguage": "en"},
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

    # ATOMIC RECEIPT (16 Dec record-loss fix): write receipt + state
    # IMMEDIATELY after insert, before verification can raise.
    early = {"video_id": video_id, "title": meta.get("title", ""),
             "privacy_status": "private" if publish_at else "public",
             "publish_at": publish_at, "duplicate_prevented": False,
             "content_fingerprint": fingerprint, "verified": False, "verified_at_utc": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat()}
    (OUT / "upload_receipt.json").write_text(json.dumps(early, indent=2) + "\n", encoding="utf-8")
    record_published_moment(fingerprint, early)
    record_daily_history(fingerprint, {"status": "published", "title": early["title"], "video_id": video_id, "source_video_id": meta.get("source_video_id", "")})
    # Confirm the video exists and its configured privacy state matches
    # when YouTube lets us read it back; the insert receipt is proof of
    # upload, so an unavailable read-back must not fail a good upload.
    # Custom thumbnail (Krishna, 18 Dec 2026): it was generated but
    # never uploaded. Set it now; fail-soft - a scope/quota refusal
    # must never fail an upload that already succeeded.
    thumbnail_set = False
    thumb_file = OUT / "thumbnail.jpg"
    if thumb_file.is_file() and thumb_file.stat().st_size > 0:
        try:
            youtube.thumbnails().set(
                videoId=video_id,
                media_body=MediaFileUpload(str(thumb_file),
                                           mimetype="image/jpeg")).execute()
            thumbnail_set = True
            print(f"Custom thumbnail set on {video_id} "
                  f"({thumb_file.stat().st_size // 1024} KB).")
        except Exception as exc:
            print(f"Thumbnail set failed for {video_id} "
                  f"({type(exc).__name__}: {exc}); video keeps the "
                  "auto thumbnail.")
    receipt, verified = verify_upload_or_accept(video_id, youtube, read_client)
    receipt.update({
        "duplicate_prevented": False,
        "content_fingerprint": fingerprint,
        "verified_at_utc": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
        "render_file": "pixelvice_short.mp4",
        "render_bytes": video_path.stat().st_size,
        "thumbnail_set": thumbnail_set
    })
    (OUT / "upload_receipt.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    record_published_moment(fingerprint, receipt)
    record_daily_history(fingerprint, {"status": "published", "title": receipt["title"], "video_id": video_id, "source_video_id": meta.get("source_video_id", "")})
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
