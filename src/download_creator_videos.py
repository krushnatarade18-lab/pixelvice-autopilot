"""Download full creator-supplied video files from direct HTTPS URLs only.

No YouTube/Twitch page scraping, platform downloader, DRM bypass, or page extraction.
The creator must provide a direct downloadable media URL and the owner must record
the permitted reuse scope in AUTHORIZED_VIDEO_SOURCES_JSON.
"""
import hashlib
import ipaddress
import json
import os
import socket
import subprocess
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
DEST = ROOT / "assets" / "gameplay" / "downloads"
MANIFEST = ROOT / "assets" / "gameplay" / "manifest.json"
MAX_BYTES = 2_000_000_000
ALLOWED_USES = {"editing", "commentary", "monetized_youtube"}
VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm"}


class HttpsOnlyRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not public_https_url(newurl):
            raise RuntimeError("Blocked unsafe or non-HTTPS redirect.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def public_https_url(value):
    parsed = urlparse(str(value or ""))
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        return False
    host = parsed.hostname.lower()
    if host in {"localhost"} or host.endswith(".local"):
        return False
    if host in {"youtube.com", "www.youtube.com", "youtu.be", "m.youtube.com",
                "twitch.tv", "www.twitch.tv"}:
        return False
    try:
        addresses = {row[4][0] for row in socket.getaddrinfo(host, None)}
        return bool(addresses) and all(
            (lambda ip: not (ip.is_private or ip.is_loopback or ip.is_link_local
                             or ip.is_reserved or ip.is_multicast))(ipaddress.ip_address(a))
            for a in addresses
        )
    except (OSError, ValueError):
        return False


def video_duration(path):
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
        check=True, capture_output=True, text=True
    )
    return float(result.stdout.strip())


def download_one(row, index, opener):
    required = {"editing", "commentary", "monetized_youtube"}
    if row.get("permission_confirmed") is not True or row.get("permission_scope_checked") is not True:
        raise ValueError("Permission scope must be explicitly confirmed for each source.")
    if not required.issubset(set(row.get("permitted_uses", []))) or "YouTube" not in row.get("platforms", []):
        raise ValueError("Source permission must cover editing, commentary, monetized YouTube.")
    if not row.get("creator_name") or not row.get("agreement_reference") or not row.get("license"):
        raise ValueError("Creator name, permission reference, and licence description are required.")
    url = row.get("video_url", "")
    if not public_https_url(url):
        raise ValueError("Use a creator-provided direct public HTTPS media URL, not a platform page URL.")

    request = urllib.request.Request(url, headers={"User-Agent": "PixelviceAuthorizedMedia/1.0"})
    with opener.open(request, timeout=45) as response:
        content_type = response.headers.get_content_type().lower()
        if not (content_type.startswith("video/") or content_type == "application/octet-stream"):
            raise ValueError(f"URL did not return a video file (content type: {content_type}).")
        length = response.headers.get("Content-Length")
        if length and int(length) > MAX_BYTES:
            raise ValueError("Video exceeds the 2 GB safety limit.")
        DEST.mkdir(parents=True, exist_ok=True)
        partial = DEST / f"source-{index:02d}.download"
        total = 0
        with partial.open("wb") as out:
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_BYTES:
                    raise ValueError("Video exceeded the 2 GB safety limit while downloading.")
                out.write(chunk)

    if total < 100_000:
        partial.unlink(missing_ok=True)
        raise ValueError("Downloaded file is unexpectedly small.")
    hasher = hashlib.sha256()
    with partial.open("rb") as downloaded:
        for chunk in iter(lambda: downloaded.read(1024 * 1024), b""):
            hasher.update(chunk)
    digest = hasher.hexdigest()
    slug = "".join(ch.lower() if ch.isalnum() or ch in "-_" else "-" for ch in str(row.get("creator_name", "creator")))[:32].strip("-") or "creator"
    final = DEST / f"{slug}-{digest[:12]}.mp4"
    partial.replace(final)
    duration = video_duration(final)
    if duration < 60:
        final.unlink(missing_ok=True)
        raise ValueError("Source video must be at least 60 seconds long.")
    return {
        "file": str(final.relative_to(ROOT)),
        "source": "Creator-provided direct HTTPS video download",
        "license": row["license"],
        "permission_confirmed": True,
        "permission_scope_checked": True,
        "permitted_uses": sorted(required),
        "platforms": ["YouTube"],
        "clip_start_seconds": 0,
        "clip_end_seconds": round(duration, 2),
        "creator_name": row["creator_name"],
        "agreement_reference": row["agreement_reference"],
        "attribution_required": bool(row.get("attribution_required", True)),
        "attribution_text": row.get("attribution_text", ""),
        "sha256": digest,
        "duration_seconds": round(duration, 2)
    }


def main():
    raw = os.getenv("AUTHORIZED_VIDEO_SOURCES_JSON", "[]")
    rows = json.loads(raw)
    if not isinstance(rows, list) or not rows:
        raise SystemExit("No creator-provided direct video URLs configured in AUTHORIZED_VIDEO_SOURCES_JSON.")
    opener = urllib.request.build_opener(HttpsOnlyRedirect())
    clips = []
    for index, row in enumerate(rows[:10], 1):
        try:
            clips.append(download_one(row, index, opener))
            print(f"Downloaded full video for {row.get('creator_name','creator')}.")
        except Exception as exc:
            print(f"Skipped source {index}: {type(exc).__name__}: {exc}")
    if not clips:
        raise SystemExit("No authorized creator videos could be downloaded.")
    MANIFEST.parent.mkdir(parents=True, exist_ok=True)
    MANIFEST.write_text(json.dumps({"clips": clips}, indent=2), encoding="utf-8")
    print(f"Ready to analyze {len(clips)} full creator video(s).")


if __name__ == "__main__":
    main()
