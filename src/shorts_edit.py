import json
import math
import random
import struct
import subprocess
import tempfile
import wave
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageFilter

W, H, FPS = 1080, 1920, 25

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


def _zoompan_filter(index):
    """Aggressive punch zoom: 1.00 -> ~1.14 inside one ~1.4 s scene.

    zoompan's `on` is the output frame counter, so the zoom is deterministic
    per frame. Punch-ins and punch-outs alternate across scenes.
    """
    preset = motion_preset_for_scene(index)
    if preset.startswith("punch_in"):
        zoom = "min(1+on*0.004,1.14)"
    else:
        zoom = "max(1.14-on*0.004,1.0)"
    if preset in ("punch_in_left", "punch_out_left"):
        x, y = "iw/2-(iw/zoom/2)+sin(on/45)*18", "ih/2-(ih/zoom/2)+cos(on/55)*24"
    else:
        x, y = "iw/2-(iw/zoom/2)-sin(on/41)*24", "ih/2-(ih/zoom/2)+cos(on/49)*16"
    return f"zoompan=z='{zoom}':x='{x}':y='{y}':d=1:s={W}x{H}:fps={FPS}"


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
    """Split narration into balanced, ordered caption chunks for the 32-scene edit."""
    words = str(script or "").split()
    if not words or len(words) < beat_count:
        return []
    chunks = []
    for index in range(beat_count):
        start = round(index * len(words) / beat_count)
        end = round((index + 1) * len(words) / beat_count)
        chunks.append(" ".join(words[start:end]))
    return chunks


def uses_gameplay(index, total, has_gameplay):
    """Keep only the opening/setup and closing beats as designed graphic cards."""
    return bool(has_gameplay) and index not in {1, 3, total - 2, total}


def _run(cmd):
    subprocess.run(cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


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


def _make_visual(path, headline, caption, index, total, footage=False):
    accent = [(0, 225, 255), (255, 65, 170), (255, 190, 45), (115, 255, 145)][(index - 1) % 4]
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0) if footage else (7, 10, 28, 255))
    d = ImageDraw.Draw(img)

    if not footage:
        base = Image.new("RGB", (W, H))
        px = base.load()
        top, bottom = (5, 10, 32), (34, 8, 58)
        for y in range(H):
            t = y / max(1, H - 1)
            pulse = int(8 * (1 + math.sin(t * 9 + index)))
            color = tuple(min(255, int(top[c] * (1-t) + bottom[c] * t + (pulse if c == 2 else pulse // 4))) for c in range(3))
            for x in range(W):
                px[x, y] = color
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
        d.rounded_rectangle((88, 1600, 992, 1620), radius=10, fill=(50, 58, 86, 255))
        d.rounded_rectangle((88, 1600, 88 + int(904 * index / total), 1620), radius=10, fill=(*accent, 255))
        d.text((88, 1680), "PIXELVICE  •  ORIGINAL GAMING COMMENTARY", font=_font(25), fill=(218, 230, 245, 255))
    else:
        # Transparent editorial HUD over permission-approved gameplay.
        d.rounded_rectangle((42, 110, 1038, 330), radius=34, fill=(5, 8, 20, 190), outline=(*accent, 230), width=4)
        d.text((78, 137), f"PIXELVICE  /  {index:02d}", font=_font(26), fill=(*accent, 255))
        headline_font = _font(HUD_HEADLINE_SIZE)
        for j, line in enumerate(_fit_lines(d, headline.upper(), headline_font, 900, 2)):
            d.text((78, 177 + j * 70), line, font=headline_font, fill=(255, 255, 255, 255), stroke_width=4, stroke_fill=(0, 0, 0, 255))
        d.rounded_rectangle((44, 1480, 1036, 1785), radius=32, fill=(4, 7, 18, 205), outline=(*accent, 190), width=3)
        caption_font = _font(HUD_CAPTION_SIZE)
        for j, line in enumerate(_fit_lines(d, caption, caption_font, 890, 3)):
            d.text((82, 1530 + j * 70), line, font=caption_font, fill=(245, 248, 255, 255), stroke_width=3, stroke_fill=(0, 0, 0, 255))
        d.rounded_rectangle((82, 1730, 998, 1745), radius=8, fill=(70, 75, 95, 220))
        d.rounded_rectangle((82, 1730, 82 + int(916 * index / total), 1745), radius=8, fill=(*accent, 255))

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
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type",
         "-show_entries", "format=duration", "-of", "json", str(path)],
        check=True, capture_output=True, text=True
    )
    return json.loads(result.stdout)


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


def render_heavy_short(topic, audio_path, gameplay_clips, output_path, temp_root, narration_script=None):
    Path(temp_root).mkdir(parents=True, exist_ok=True)
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    # 32 editorial beats: a visual change about every 1.4 seconds.
    # With approved footage available, 28 of 32 beats use real gameplay.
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
            ("SEE YOU NEXT TIME", "More live moments. More context.")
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
            ("SEE YOU NEXT TIME", "More moments. More context. No filler."),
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

    narration_captions = split_narration_captions(narration_script, len(beats))
    if narration_captions:
        beats = [(headline, narration_captions[index]) for index, (headline, _) in enumerate(beats)]

    duration_probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(audio_path)],
        check=True, capture_output=True, text=True
    )
    duration = min(60.0, max(45.0, float(duration_probe.stdout.strip())))
    scene_duration = scene_duration_for(duration, len(beats))
    source_media_info = {id(clip): probe_video_source(clip["path"]) for clip in gameplay_clips}
    source_durations = {id(clip): validate_gameplay_source(clip, source_media_info[id(clip)]) for clip in gameplay_clips}
    segment_paths = []
    timeline = []

    for index, (headline, caption) in enumerate(beats, 1):
        use_footage = uses_gameplay(index, len(beats), bool(gameplay_clips))
        visual = Path(temp_root) / f"beat_{index:02d}.png"
        _make_visual(visual, headline, caption, index, len(beats), footage=use_footage)
        segment = Path(temp_root) / f"segment_{index:02d}.mp4"
        frames = max(1, round(scene_duration * FPS))
        source_seek = None
        source_duration = None
        clip = None
        if use_footage:
            # Spread each approved source window across its assigned beats; never seek
            # to arbitrary offsets or loop footage beyond the editor-approved in/out points.
            clip_index = ((index // 2) - 1) % len(gameplay_clips)
            clip = gameplay_clips[clip_index]
            source_window = clip["end_seconds"] - clip["start_seconds"]
            if clip["end_seconds"] > source_durations[id(clip)] + 0.10:
                raise ValueError("Approved clip timecodes exceed the source media duration.")
            assigned_beats = [
                beat_no for beat_no in range(1, len(beats) + 1)
                if uses_gameplay(beat_no, len(beats), True)
                and ((beat_no // 2) - 1) % len(gameplay_clips) == clip_index
            ]
            occurrence = assigned_beats.index(index)
            available_seek = max(0.0, source_window - scene_duration)
            source_seek = clip["start_seconds"] + (
                available_seek * occurrence / max(1, len(assigned_beats) - 1)
            )
            source_duration = min(scene_duration, clip["end_seconds"] - source_seek)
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
                audio_filter = (
                    f"[0:a]atrim=duration={source_duration:.3f},asetpts=PTS-STARTPTS,"
                    "aresample=48000,aformat=channel_layouts=stereo,volume=0.35,"
                    f"apad=whole_dur={scene_duration:.3f}[seg_audio];"
                )
            cmd += [
                "-t", f"{scene_duration:.3f}",
                "-filter_complex",
                f"[0:v]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,fps={FPS},"
                f"tpad=stop_mode=clone:stop_duration={max(0.0, scene_duration-source_duration):.3f},"
                f"{_zoompan_filter(index)},"
                "eq=contrast=1.12:saturation=1.28:gamma=0.98,unsharp=5:5:0.55,setsar=1[base];"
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
                f"[0:v]scale=1188:2112,{_zoompan_filter(index)},"
                "eq=contrast=1.14:saturation=1.36:gamma=0.98,unsharp=5:5:0.6,setsar=1,format=yuv420p[v];"
                f"[1:a]atrim=duration={scene_duration:.3f},asetpts=PTS-STARTPTS[seg_audio]",
                "-map", "[v]", "-map", "[seg_audio]", "-r", str(FPS),
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
                "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", "2", str(segment)
            ]
        _run(cmd)
        segment_paths.append(segment)
        timeline.append({
            "scene": index,
            "start_seconds": round((index - 1) * scene_duration, 3),
            "end_seconds": round(index * scene_duration, 3),
            "duration_seconds": round(scene_duration, 3),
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
            "resolution": f"{W}x{H}",
        })

    timeline_path = Path(temp_root) / "edit_timeline.json"
    timeline_path.write_text(json.dumps({
        "format": "pixelvice_edit_timeline_v1",
        "duration_seconds": round(duration, 3),
        "scene_count": len(timeline),
        "scene_change_interval_seconds": round(scene_duration, 3),
        "gameplay_scene_count": sum(1 for row in timeline if row["source_file"]),
        "scenes": timeline,
    }, indent=2, ensure_ascii=False), encoding="utf-8")

    concat_list = Path(temp_root) / "concat.txt"
    concat_list.write_text("".join(f"file '{p.as_posix()}'\n" for p in segment_paths), encoding="utf-8")
    assembled_video = Path(temp_root) / "assembled_video.mp4"
    _run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(concat_list), "-c", "copy", str(assembled_video)])

    bed = Path(temp_root) / "original_sfx_bed.wav"
    _make_original_audio_bed(bed, duration)
    _run([
        "ffmpeg", "-y", "-i", str(assembled_video), "-i", str(audio_path), "-i", str(bed),
        "-filter_complex",
        "[0:a]volume=0.30,highpass=f=65[game_raw];"
        f"[1:a]highpass=f=75,acompressor=threshold=-19dB:ratio=2.8:attack=12:release=150,"
        f"loudnorm=I=-16:TP=-1.5:LRA=11,apad=whole_dur={duration:.3f},asplit=3[voice][voicekey_game][voicekey_fx];"
        f"[2:a]volume=0.42,afade=t=in:st=0:d=0.8,afade=t=out:st={max(0, duration-1.2):.3f}:d=1.2[fxraw];"
        "[game_raw][voicekey_game]sidechaincompress=threshold=0.035:ratio=6:attack=20:release=300[duckedgame];"
        "[fxraw][voicekey_fx]sidechaincompress=threshold=0.025:ratio=8:attack=20:release=280[duckedfx];"
        "[voice][duckedgame][duckedfx]amix=inputs=3:duration=longest:dropout_transition=2,alimiter=limit=0.94[a]",
        "-map", "0:v", "-map", "[a]", "-t", f"{duration:.3f}",
        "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(output_path)
    ])
    return duration
