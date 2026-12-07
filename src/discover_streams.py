"""Discover public videos from each configured creator using YouTube metadata only.

This module never downloads footage. Public discovery does not grant reuse rights.
"""
import json
import os
from datetime import datetime, timedelta, timezone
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
    limit = min(10, max(1, int(max_results)))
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


def discover():
    config = json.loads(CONFIG.read_text(encoding="utf-8")) if CONFIG.exists() else {}
    channels = enabled_channels(config)
    plan = creator_search_plan(
        channels, config.get("max_results_per_creator_per_search", DEFAULT_RESULTS_PER_KIND)
    )
    candidates, seen, discovery_errors = [], set(), []
    api_key = os.getenv("YOUTUBE_DATA_API_KEY")

    if not api_key:
        discovery_errors.append("YOUTUBE_DATA_API_KEY is not configured.")
    else:
        youtube = build("youtube", "v3", developerKey=api_key)
        published_after = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
        quota_exhausted = False

        def add_results(response, creator_name, source_label):
            for item in response.get("items", []):
                video_id = item.get("id", {}).get("videoId")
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

                common = {
                    "part": "snippet",
                    "channelId": channel_id,
                    "type": "video",
                    "maxResults": creator["max_results"],
                }
                live = youtube.search().list(
                    **common, eventType="live", order="date"
                ).execute()
                add_results(live, creator["creator_name"], "creator_live")

                recent = youtube.search().list(
                    **common, order="viewCount", publishedAfter=published_after
                ).execute()
                add_results(recent, creator["creator_name"], "creator_recent_30d")

            except HttpError as exc:
                status = getattr(exc.resp, "status", "unknown")
                discovery_errors.append(
                    f"{creator['creator_name']}: YouTube API HTTP {status}."
                )
                # Quota errors will affect every remaining search; stop wasting requests.
                if status in (403, 429):
                    quota_exhausted = True
                    break
            except (KeyError, TypeError, ValueError) as exc:
                discovery_errors.append(
                    f"{creator['creator_name']}: invalid channel metadata ({type(exc).__name__})."
                )

        if candidates:
            ids = [item["video_id"] for item in candidates[:50]]
            try:
                response = youtube.videos().list(
                    part="snippet,statistics,contentDetails", id=",".join(ids)
                ).execute()
                stats_by_id = {video["id"]: video for video in response.get("items", [])}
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
            "Live streams and recent high-view videos (last 30 days) are checked separately. "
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
