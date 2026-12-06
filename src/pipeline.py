import asyncio
import json
import os
import subprocess
import tempfile
from datetime import date
from pathlib import Path
from textwrap import wrap

import edge_tts
from PIL import Image, ImageDraw, ImageFont, ImageFilter

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "output"
W, H = 1080, 1920
VOICE = os.getenv("TTS_VOICE", "en-US-GuyNeural")
PUBLISH_MODE = os.getenv("PUBLISH_MODE", "private").lower()
FPS = 25
SCENE_SECONDS = 3.5


def run(cmd):
    subprocess.run(cmd, check=True)


def choose_topic():
    topics = json.loads((ROOT / "topics.json").read_text(encoding="utf-8"))
    if not topics:
        raise RuntimeError("topics.json has no topics")
    return topics[date.today().toordinal() % len(topics)]


def build_script(topic):
    title = topic["title"].strip()
    angle = topic["angle"].strip()
    return (
        f"Stop scrolling. Here's the GTA detail worth talking about. {title}. "
        f"{angle} "
        "But keep one thing clear: fan expectations are not confirmed features. "
        "The best open worlds make every street, sound, and unexpected moment feel intentional. "
        "That is the standard players should be watching for. "
        "What would make the world feel truly alive to you? Drop your take below, "
        "and follow Pixelvice for more fast, original gaming breakdowns."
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
    manifest_path = ROOT / "assets" / "gameplay" / "manifest.json"
    if not manifest_path.exists():
        return []
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        raise RuntimeError("Invalid assets/gameplay/manifest.json") from exc
    clips = []
    for item in manifest.get("clips", []):
        if item.get("permission_confirmed") is not True:
            continue
        if not item.get("license") or not item.get("source"):
            continue
        rel = Path(item.get("file", ""))
        if rel.is_absolute() or ".." in rel.parts:
            continue
        path = (ROOT / rel).resolve()
        if not path.is_relative_to(ROOT) or not path.is_file():
            continue
        if path.suffix.lower() not in {".mp4", ".mov", ".mkv", ".webm"}:
            continue
        clips.append(path)
    return clips


def render(topic, script, audio_path):
    OUT.mkdir(exist_ok=True)
    beats = [
        ("STOP SCROLLING", "This GTA detail deserves a closer look."),
        ("THE BIG QUESTION", topic["title"]),
        ("LOOK AT THE WORLD", "A believable world is built from tiny moments."),
        ("NOT JUST A BIG MAP", "Scale means little without meaningful details."),
        ("EVERY STREET COUNTS", "Locations should feel distinct and memorable."),
        ("THE LITTLE THINGS", "Ambient life can make exploration feel real."),
        ("PLAYER CHOICE", "Freedom makes every player's story different."),
        ("SURPRISE THE PLAYER", "Unexpected discoveries keep curiosity alive."),
        ("KEEP IT REAL", "Separate official facts from fan theories."),
        ("THE REAL STANDARD", "World-building should feel intentional."),
        ("YOUR TAKE?", "What would make this world feel alive?"),
        ("FOLLOW PIXELVICE", "More original gaming breakdowns. No filler."),
    ]
    with tempfile.TemporaryDirectory() as td:
        paths = []
        for i, (head, sub) in enumerate(beats, 1):
            p = Path(td) / f"scene_{i:02d}.png"
            make_scene(p, head, sub, i, len(beats))
            paths.append(p)

        gameplay = get_licensed_gameplay_clips()
        inputs = []
        for p in paths:
            inputs += ["-loop", "1", "-framerate", "1", "-t", "1", "-i", str(p)]
        for clip in gameplay:
            inputs += ["-stream_loop", "-1", "-i", str(clip)]

        filters = []
        labels = []
        frames = int(SCENE_SECONDS * FPS)
        clip_cursor = 0
        for i in range(len(paths)):
            use_gameplay = bool(gameplay) and i % 2 == 1
            if use_gameplay:
                input_index = len(paths) + (clip_cursor % len(gameplay))
                clip_cursor += 1
                filters.append(
                    f"[{input_index}:v]scale=1080:1920:force_original_aspect_ratio=increase,"
                    f"crop=1080:1920,fps={FPS},trim=duration={SCENE_SECONDS},"
                    f"setpts=PTS-STARTPTS,eq=contrast=1.13:saturation=1.38:gamma=0.98,"
                    f"unsharp=5:5:0.65:3:3:0.25,vignette=PI/5,format=yuv420p[v{i}]"
                )
            else:
                # Fast alternating push-ins on original title cards.
                z = "1.0+0.00075*on" if i % 2 == 0 else "1.0+0.00105*on"
                filters.append(
                    f"[{i}:v]scale=1188:2112,zoompan=z='{z}':"
                    f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s=1080x1920:fps={FPS},"
                    "setsar=1,eq=contrast=1.13:saturation=1.38:gamma=0.98,"
                    "unsharp=5:5:0.65:3:3:0.25,vignette=PI/5,format=yuv420p"
                    f"[v{i}]"
                )
            labels.append(f"[v{i}]")
        filters.append("".join(labels) + f"concat=n={len(paths)}:v=1:a=0[vout]")
        audio_index = len(paths) + len(gameplay)
        cmd = ["ffmpeg", "-y", *inputs, "-i", str(audio_path),
               "-filter_complex", ";".join(filters),
               "-map", "[vout]", "-map", f"{audio_index}:a",
               "-af", "highpass=f=80,acompressor=threshold=-18dB:ratio=2.5:attack=15:release=180,alimiter=limit=0.92",
               "-t", "42", "-c:v", "libx264", "-preset", "veryfast",
               "-crf", "20", "-c:a", "aac", "-b:a", "192k",
               "-shortest", "-movflags", "+faststart", str(OUT / "pixelvice_short.mp4")]
        run(cmd)
    (OUT / "script.txt").write_text(script, encoding="utf-8")
    (OUT / "metadata.json").write_text(json.dumps({
        "title": topic["title"] + " | GTA Discussion #Shorts",
        "description": "Fast, original gaming commentary. Fan discussion is clearly labelled; check official Rockstar sources for confirmed game information. Visuals are original motion graphics, not GTA gameplay footage.\n\n#GTA6 #Gaming #Shorts",
        "tags": ["GTA6", "GTA", "Gaming", "RockstarGames", "Shorts"],
        "privacy": PUBLISH_MODE
    }, indent=2), encoding="utf-8")


def upload_video():
    required = ["YOUTUBE_CLIENT_ID", "YOUTUBE_CLIENT_SECRET", "YOUTUBE_REFRESH_TOKEN"]
    missing = [k for k in required if not os.getenv(k)]
    if missing:
        raise RuntimeError("YouTube upload not configured. Missing repository secrets: " + ", ".join(missing))
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload

    creds = Credentials(
        token=None,
        refresh_token=os.environ["YOUTUBE_REFRESH_TOKEN"],
        token_uri="https://oauth2.googleapis.com/token",
        client_id=os.environ["YOUTUBE_CLIENT_ID"],
        client_secret=os.environ["YOUTUBE_CLIENT_SECRET"],
        scopes=["https://www.googleapis.com/auth/youtube.upload"],
    )
    youtube = build("youtube", "v3", credentials=creds)
    meta = json.loads((OUT / "metadata.json").read_text(encoding="utf-8"))
    body = {
        "snippet": {"title": meta["title"][:100], "description": meta["description"],
                    "tags": meta["tags"], "categoryId": "20"},
        "status": {"privacyStatus": "public" if PUBLISH_MODE == "public" else "private",
                   "selfDeclaredMadeForKids": False}
    }
    media = MediaFileUpload(str(OUT / "pixelvice_short.mp4"), mimetype="video/mp4", resumable=True)
    result = youtube.videos().insert(part="snippet,status", body=body, media_body=media).execute()
    print("Uploaded video ID:", result.get("id"))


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
        upload_video()
    else:
        print("YouTube OAuth secrets are not configured yet. Render succeeded; upload skipped.")
    print("Render complete:", OUT / "pixelvice_short.mp4")


if __name__ == "__main__":
    main()
