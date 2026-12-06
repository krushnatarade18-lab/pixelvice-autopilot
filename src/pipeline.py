import asyncio
import json
import os
import subprocess
import tempfile
from datetime import date
from pathlib import Path
from textwrap import wrap

import edge_tts
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "output"
W, H = 1080, 1920
VOICE = os.getenv("TTS_VOICE", "en-US-GuyNeural")
PUBLISH_MODE = os.getenv("PUBLISH_MODE", "private").lower()


def run(cmd):
    subprocess.run(cmd, check=True)


def choose_topic():
    topics = json.loads((ROOT / "topics.json").read_text(encoding="utf-8"))
    if not topics:
        raise RuntimeError("topics.json has no topics")
    day_number = date.today().toordinal()
    return topics[day_number % len(topics)]


def build_script(topic):
    title = topic["title"].strip()
    angle = topic["angle"].strip()
    return (
        f"Here is something worth thinking about. {title}. "
        f"{angle} "
        "The interesting part is how these details shape the way a player experiences the world. "
        "Good game design is not only about a huge map. It is also about the small moments that make exploration feel rewarding. "
        "What detail matters most to you? Share your take in the comments. "
        "Follow Pixelvice for more clear, original gaming breakdowns."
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


def make_scene(path, headline, subline, index, total):
    # Original motion-graphic card; no copyrighted game assets are copied.
    img = Image.new("RGB", (W, H), (9, 13, 24))
    d = ImageDraw.Draw(img)
    for y in range(H):
        t = y / H
        c = (int(10 + 8*t), int(15 + 12*t), int(28 + 28*t))
        d.line((0, y, W, y), fill=c)
    # Abstract neon-style panels and progress line.
    d.rounded_rectangle((72, 180, 1008, 1740), radius=48, outline=(54, 83, 126), width=5)
    d.rounded_rectangle((105, 250, 975, 265), radius=7, fill=(83, 184, 255))
    d.text((110, 320), "PIXELVICE  /  GTA DISCUSSION", font=get_font(34, True), fill=(130, 205, 255))
    d.text((110, 430), f"{index:02d}  /  {total:02d}", font=get_font(32, True), fill=(160, 170, 190))
    y = 620
    for line in wrap(headline.upper(), 19):
        d.text((110, y), line, font=get_font(76, True), fill=(248, 250, 255), stroke_width=1)
        y += 105
    y += 60
    for line in wrap(subline, 30):
        d.text((110, y), line, font=get_font(39), fill=(180, 198, 220))
        y += 58
    d.rounded_rectangle((110, 1540, 970, 1600), radius=18, fill=(24, 46, 75))
    d.text((140, 1550), "ORIGINAL GAMING COMMENTARY", font=get_font(27, True), fill=(170, 220, 255))
    img.save(path, quality=94)


async def make_voice(script, path):
    communicate = edge_tts.Communicate(script, VOICE, rate="-4%", pitch="-2Hz")
    await communicate.save(str(path))


def render(topic, script, audio_path):
    OUT.mkdir(exist_ok=True)
    # Six distinct editorial beats keep the screen changing throughout the Short.
    beats = [
        ("WAIT—HERE'S THE DETAIL", topic["title"]),
        ("THE BIG PICTURE", topic["angle"]),
        ("LOOK CLOSER", "Small design choices can make a world feel more believable."),
        ("WHY IT MATTERS", "Exploration feels better when the world rewards curiosity."),
        ("KEEP IT IN PERSPECTIVE", "Separate confirmed information from fan theories."),
        ("YOUR TURN", "What would you like to see? Comment below."),
    ]
    with tempfile.TemporaryDirectory() as td:
        paths = []
        for i, (head, sub) in enumerate(beats, 1):
            p = Path(td) / f"scene_{i:02d}.png"
            make_scene(p, head, sub, i, len(beats))
            paths.append(p)
        # Create a vertical slideshow with subtle zoom motion.
        inputs = []
        for p in paths:
            inputs += ["-loop", "1", "-framerate", "1", "-t", "1", "-i", str(p)]
        filters = []
        labels = []
        for i in range(len(paths)):
            filters.append(
                f"[{i}:v]scale=1188:2112,zoompan=z='min(zoom+0.0008,1.06)':"
                f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=175:s=1080x1920:fps=25,"
                f"setsar=1,format=yuv420p[v{i}]"
            )
            labels.append(f"[v{i}]")
        filters.append("".join(labels) + f"concat=n={len(paths)}:v=1:a=0[vout]")
        cmd = ["ffmpeg", "-y", *inputs, "-i", str(audio_path),
               "-filter_complex", ";".join(filters),
               "-map", "[vout]", "-map", f"{len(paths)}:a",
               "-t", "42", "-c:v", "libx264", "-preset", "veryfast",
               "-crf", "22", "-c:a", "aac", "-b:a", "160k",
               "-shortest", "-movflags", "+faststart", str(OUT / "pixelvice_short.mp4")]
        run(cmd)
    (OUT / "script.txt").write_text(script, encoding="utf-8")
    (OUT / "metadata.json").write_text(json.dumps({
        "title": topic["title"] + " | GTA Discussion #Shorts",
        "description": "Original gaming commentary. Speculation is labelled; check official sources for confirmed game information.\n\n#GTA6 #Gaming #Shorts",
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
        "snippet": {
            "title": meta["title"][:100],
            "description": meta["description"],
            "tags": meta["tags"],
            "categoryId": "20"
        },
        "status": {
            "privacyStatus": "public" if PUBLISH_MODE == "public" else "private",
            "selfDeclaredMadeForKids": False
        }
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
