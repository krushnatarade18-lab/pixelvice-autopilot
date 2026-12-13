"""Discover public videos from each configured creator using YouTube metadata only.

This module never downloads footage. Public discovery does not grant reuse rights.

Quota note: YouTube Data API search().list costs 100 quota units per call,
so the old design (2 searches x 10 creators) burned ~2,000 units per run
and hit HTTP 429 / quota exhaustion after a few runs in one day, which left
zero candidates and no evening upload. This module now reads each creator's
recent uploads playlist instead (playlistItems().list costs 1 unit), so a
full discovery run costs roughly 30 units total: 1 channel resolve + 1
playlist resolve + 1 playlist read per creator, plus 1 stats call.
A 429 is retried with backoff and never aborts the whole run anymore.
"""
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "creators.json"
OUT = ROOT / "output" / "discovered_streams.json"
MAX_CHANNELS = 10
DEFAULT_RESULTS_PER_KIND = 5


def enabled_channels(config):
    """Return at most ten explicitly enabled creator watchlist entries."""
    return [
        row for row in config.get("channels", [])
        if isinstance(row, dict)
        and row.get("enabled") is True
        and row.get("live_monitoring_enabled", True) is True
    ][:MAX_CHANNELS]


def handle_value(channel):
    """Convert @handle or a channel URL to the YouTube forHandle value."""
    handle = str(channel.get("handle", "")).strip()
    if not handle:
        url = str(channel.get("channel_url", "")).strip()
        if "/@" in url:
            handle = url.split("/@", 1)[1].split("/", 1)[0].split("?", 1)[0]
    return handle.lstrip("@").strip()


def creator_search_plan(channels, max_results=DEFAULT_RESULTS_PER_KIND):
    """Build separate live and recent searches for each named creator."""
    limit = min(25, max(1, int(max_results)))
    plan = []
    for channel in channels[:MAX_CHANNELS]:
        handle = handle_value(channel)
        channel_id = str(channel.get("channel_id", "")).strip()
        if not handle and not channel_id:
            continue
        plan.append({
            "creator_name": str(channel.get("name", "")).strip() or handle or channel_id,
            "handle": handle,
            "channel_id": channel_id,
            "games": [str(game).strip() for game in channel.get("games", []) if str(game).strip()],
            "max_results": limit,
        })
    return plan


def resolve_channel_id(youtube, creator):
    """Resolve a configured handle to its exact channel ID; never search by display name."""
    if creator.get("channel_id"):
        return creator["channel_id"]
    handle = creator.get("handle")
    if not handle:
        return ""
    response = youtube.channels().list(
        part="id,snippet", forHandle=handle
    ).execute()
    items = response.get("items", [])
    return items[0].get("id", "") if items else ""


def resolve_uploads_playlist(youtube, channel_id):
    """Uploads playlist ID for a channel (1 quota unit). Empty string if unknown."""
    if not channel_id:
        return ""
    response = youtube.channels().list(
        part="contentDetails", id=channel_id
    ).execute()
    items = response.get("items", [])
    if not items:
        return ""
    return items[0].get("contentDetails", {}).get("relatedPlaylists", {}).get("uploads", "")


def _video_id_from_item(item):
    """Video ID from a search result (id.videoId) or a playlist item (contentDetails.videoId).

    Shapes differ: search results carry ``id`` as a dict with ``videoId``,
    while playlistItems carry ``id`` as a plain string (the playlist item
    ID) and the video ID only under ``contentDetails.videoId``.
    """
    raw_id = item.get("id")
    if isinstance(raw_id, dict):
        video_id = raw_id.get("videoId")
        if video_id:
            return video_id
    return (item.get("contentDetails") or {}).get("videoId", "")


def _call_with_retry(execute, attempts=3, backoff_seconds=(15, 45)):
    """Run an API call, retrying HTTP 429 (rate limit) with backoff.

    Only 429 is retried. A 403 (quota exhausted) or any other error is
    raised at once so the caller can decide: 403 stops the run, anything
    else is recorded for that creator and the run moves on.
    """
    last_error = None
    for attempt in range(1, max(1, int(attempts)) + 1):
        try:
            return execute()
        except HttpError as exc:
            last_error = exc
            status = getattr(exc.resp, "status", "unknown")
            if status != 429 or attempt >= max(1, int(attempts)):
                raise
            wait = backoff_seconds[min(attempt - 1, len(backoff_seconds) - 1)] if backoff_seconds else 0
            print(f"YouTube API HTTP 429; retrying in {wait}s (attempt {attempt}/{attempts}).")
            if wait:
                time.sleep(wait)
    raise last_error


def discover():
    config = json.loads(CONFIG.read_text(encoding="utf-8")) if CONFIG.exists() else {}
    channels = enabled_channels(config)
    plan = creator_search_plan(
        channels,
        # Krishna, 12 Dec 2026: sab creators ke video aane chahiye,
        # sirf naye nahi — 3-5 din purane bhi chalenge. 25 recent
        # uploads per creator (13 Dec: run #52 gated only 6 of 150
        # as GTA 6; a wider window gives every creator a real chance
        # without loosening the GTA 6 gate itself).
        config.get("max_results_per_creator_per_search",
                   config.get("max_results_per_search",
                              DEFAULT_RESULTS_PER_KIND))
    )
    candidates, seen, discovery_errors = [], set(), []
    api_key = os.getenv("YOUTUBE_DATA_API_KEY")

    if not api_key:
        discovery_errors.append("YOUTUBE_DATA_API_KEY is not configured.")
    else:
        youtube = build("youtube", "v3", developerKey=api_key)
        quota_exhausted = False

        def add_results(response, creator_name, source_label):
            for item in response.get("items", []):
                video_id = _video_id_from_item(item)
                snippet = item.get("snippet", {})
                if not video_id or video_id in seen:
                    continue
                seen.add(video_id)
                candidates.append({
                    "video_id": video_id,
                    "title": snippet.get("title", ""),
                    "channel_title": snippet.get("channelTitle", ""),
                    "channel_id": snippet.get("channelId", ""),
                    "published_at": snippet.get("publishedAt", ""),
                    "description": snippet.get("description", "")[:500],
                    "url": f"https://www.youtube.com/watch?v={video_id}",
                    "configured_creator": creator_name,
                    "discovery_source": source_label,
                    "reuse_permission": "unknown",
                    "creator_permission_reported": False,
                    "clip_status": "DISCOVERY_ONLY_REVIEW_REQUIRED",
                    "clip_scope_review_required": True,
                })

        for creator in plan:
            try:
                channel_id = resolve_channel_id(youtube, creator)
                if not channel_id:
                    discovery_errors.append(f"Could not resolve channel for {creator['creator_name']}.")
                    continue
                uploads_id = resolve_uploads_playlist(youtube, channel_id)
                if not uploads_id:
                    discovery_errors.append(f"Could not find uploads playlist for {creator['creator_name']}.")
                    continue

                # Recent uploads via the uploads playlist: 1 quota unit,
                # versus 100 per search().list call. Live streams also land
                # in the uploads playlist once they start.
                recent = _call_with_retry(
                    lambda: youtube.playlistItems().list(
                        part="snippet,contentDetails",
                        playlistId=uploads_id,
                        maxResults=creator["max_results"],
                    ).execute()
                )
                add_results(recent, creator["creator_name"], "creator_recent_uploads")

            except HttpError as exc:
                status = getattr(exc.resp, "status", "unknown")
                discovery_errors.append(
                    f"{creator['creator_name']}: YouTube API HTTP {status}."
                )
                # 429 after retries: skip this creator and keep going so one
                # rate-limited creator never wipes out the whole run.
                # 403 means the daily quota is exhausted; further calls fail too.
                if status == 403:
                    quota_exhausted = True
                    break
            except (KeyError, TypeError, ValueError) as exc:
                discovery_errors.append(
                    f"{creator['creator_name']}: invalid channel metadata ({type(exc).__name__})."
                )

        if candidates:
            # Stats for ALL candidates (10 creators x 25 = up to 250),
            # batched 50 per call (1 quota unit each).
            stats_by_id = {}
            try:
                all_ids = [item["video_id"] for item in candidates]
                for i in range(0, len(all_ids), 50):
                    response = youtube.videos().list(
                        part="snippet,statistics,contentDetails",
                        id=",".join(all_ids[i:i + 50])
                    ).execute()
                    stats_by_id.update(
                        {video["id"]: video
                         for video in response.get("items", [])})
                for candidate in candidates:
                    video = stats_by_id.get(candidate["video_id"], {})
                    stats = video.get("statistics", {})
                    details = video.get("contentDetails", {})
                    candidate["view_count"] = int(stats.get("viewCount", 0) or 0)
                    candidate["like_count"] = int(stats.get("likeCount", 0) or 0)
                    candidate["comment_count"] = int(stats.get("commentCount", 0) or 0)
                    candidate["duration"] = details.get("duration", "")
            except HttpError as exc:
                discovery_errors.append(
                    f"Video statistics unavailable: HTTP {getattr(exc.resp, 'status', 'unknown')}."
                )

    OUT.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source": "YouTube Data API",
        "discovery_errors": discovery_errors,
        "quota_exhausted": quota_exhausted if api_key else False,
        "note": (
            "Each enabled configured creator is queried by exact channel ID, resolved from its handle. "
            "Recent uploads are read from the channel's uploads playlist (1 quota unit per call) instead "
            "of search (100 units), so a full run costs roughly 30 units. "
            "Public metadata only: no footage is downloaded. Popularity does not identify exact standout "
            "timestamps or grant reuse rights. Every creator's footage remains unapproved until written "
            "permission and exact monetized-edit scope are verified."
        ),
        "monitored_channels": [
            {
                "name": item.get("name", ""),
                "handle": item.get("handle", ""),
                "channel_url": item.get("channel_url", ""),
                "channel_id": item.get("channel_id", ""),
                "games": item.get("games", []),
            }
            for item in channels
        ],
        "channel_search_count": len(plan),
        "candidate_count": len(candidates),
        "candidates": candidates,
    }
    OUT.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    print(
        f"Checked {len(plan)} configured creators; saved {len(candidates)} public metadata candidates."
    )
    if discovery_errors:
        print("Discovery warnings:", " | ".join(discovery_errors))


if __name__ == "__main__":
    discover()
