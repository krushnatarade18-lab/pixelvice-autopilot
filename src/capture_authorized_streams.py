"""Capture short samples from creator-provided, permissioned live ingest feeds.

The feed URL must be supplied privately as a GitHub Actions secret. This does not
scrape YouTube/Twitch pages or bypass platform controls. The creator/rightsholder
must provide a direct ingest/playback URL and authorize recording and monetized edits.
"""
import ipaddress
import json
import os
import re
import socket
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
CAPTURE_DIR = ROOT / "assets" / "stream_moments" / "captured"
MANIFEST = ROOT / "assets" / "stream_moments" / "manifest.json"
MAX_SOURCES = 10
CAPTURE_SECONDS = 90
MAX_BYTES = 1_500_000_000


def _safe_feed_url(value):
    parsed = urlparse(str(value or ""))
    if parsed.scheme not in {"https", "rtmps"} or not parsed.hostname:
        return False
    host = parsed.hostname.lower()
    if host in {"localhost"} or host.endswith(".local"):
        return False
    try:
        addresses = {item[4][0] for item in socket.getaddrinfo(host, None)}
        if not addresses:
            return False
        for address in addresses:
            ip = ipaddress.ip_address(address)
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
                return False
    except (OSError, ValueError):
        return False
    return True


def _slug(value):
    return re.sub(r"[^a-z0-9_-]+", "-", str(value).lower()).strip("-")[:48] or "creator"


def load_sources(raw=None):
    raw = raw if raw is not None else (os.getenv("AUTHORIZED_STREAM_SOURCES_JSON", "[]") or "[]")
    try:
        rows = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RuntimeError("AUTHORIZED_STREAM_SOURCES_JSON must contain valid JSON.") from exc
    if not isinstance(rows, list):
        raise RuntimeError("AUTHORIZED_STREAM_SOURCES_JSON must be a JSON list.")
    accepted = []
    required = {"editing", "commentary", "monetized_youtube"}
    for row in rows[:MAX_SOURCES]:
        if not isinstance(row, dict):
            continue
        if row.get("permission_confirmed") is not True or row.get("permission_scope_checked") is not True:
            continue
        if not row.get("creator_name") or not row.get("agreement_reference") or not row.get("license"):
            continue
        if not required.issubset(set(row.get("permitted_uses", []))):
            continue
        if "YouTube" not in row.get("platforms", []):
            continue
        if not _safe_feed_url(row.get("stream_url")):
            print("Skipped a source: feed URL is missing, unreachable, or not a public HTTPS/RTMPS host.")
            continue
        accepted.append(row)
    return accepted


def capture_sources(sources, now=None):
    now = now or datetime.now(timezone.utc)
    CAPTURE_DIR.mkdir(parents=True, exist_ok=True)
    clips = []
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    for index, source in enumerate(sources, 1):
        filename = f"{stamp}-{index:02d}-{_slug(source['creator_name'])}.mp4"
        target = CAPTURE_DIR / filename
        command = [
            "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
            "-rw_timeout", "15000000", "-i", source["stream_url"],
            "-t", str(CAPTURE_SECONDS), "-map", "0:v:0", "-map", "0:a:0?",
            "-c", "copy", "-movflags", "+faststart", str(target)
        ]
        try:
            subprocess.run(command, check=True, timeout=CAPTURE_SECONDS + 45,
                           stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            if not target.is_file() or target.stat().st_size < 100_000 or target.stat().st_size > MAX_BYTES:
                target.unlink(missing_ok=True)
                continue
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError) as exc:
            target.unlink(missing_ok=True)
            print(f"Capture failed for {_slug(source['creator_name'])}: {type(exc).__name__}")
            continue
        clips.append({
            "file": str(target.relative_to(ROOT)),
            "source": "Creator-provided authorized live feed",
            "license": source["license"],
            "permission_confirmed": True,
            "permission_scope_checked": True,
            "permitted_uses": ["editing", "commentary", "monetized_youtube"],
            "platforms": ["YouTube"],
            "clip_start_seconds": 0,
            "clip_end_seconds": CAPTURE_SECONDS,
            "creator_name": source["creator_name"],
            "agreement_reference": source["agreement_reference"],
            "attribution_required": bool(source.get("attribution_required", True)),
            "attribution_text": source.get("attribution_text", "")
        })
    MANIFEST.parent.mkdir(parents=True, exist_ok=True)
    MANIFEST.write_text(json.dumps({
        "generated_at": now.isoformat(),
        "capture_method": "creator-provided HTTPS/RTMPS live feed via FFmpeg",
        "clips": clips
    }, indent=2), encoding="utf-8")
    print(f"Captured {len(clips)} authorized live feed(s).")
    return clips


def main():
    sources = load_sources()
    if not sources:
        print(
            "No authorized live feeds are configured. Writing an empty scan manifest; "
            "the workflow will skip analysis and publishing until a creator-provided feed is added."
        )
        capture_sources([])
        return []
    clips = capture_sources(sources)
    if not clips:
        raise RuntimeError("Authorized feeds were configured but none could be captured. Check feed availability and creator-provided ingest URLs.")
    return clips


if __name__ == "__main__":
    main()
