"""Discover public YouTube live streams and recent videos for configured creators.

This module only collects public metadata and links using the official YouTube Data API.
It does not download videos, extract clips, or bypass creator/platform controls.
"""
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from googleapiclient.discovery import build

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "creators.json"
OUT = ROOT / "output" / "discovered_streams.json"


def discover():
    api_key = os.getenv("YOUTUBE_DATA_API_KEY")
    if not api_key:
        raise RuntimeError("Set the YOUTUBE_DATA_API_KEY repository secret to enable YouTube discovery.")
    if not CONFIG.exists():
        raise RuntimeError("Create creators.json from creators.example.json and add channel IDs you want monitored.")

    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    youtube = build("youtube", "v3", developerKey=api_key)
    candidates = []
    seen = set()

    def add_results(response, creator_name, permission):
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
                "reuse_permission": permission,
                "clip_status": "DISCOVERY_ONLY_REVIEW_REQUIRED"
            })

    max_results = min(25, max(1, int(config.get("max_results_per_search", 10))))
    for creator in config.get("channels", []):
        if not creator.get("enabled"):
            continue
        channel_id = creator.get("channel_id", "")
        handle = creator.get("handle", "").strip()
        if not channel_id.startswith("UC") and handle:
            lookup = youtube.channels().list(part="snippet", forHandle=handle).execute()
            matches = lookup.get("items", [])
            channel_id = matches[0]["id"] if matches else ""
        if not channel_id.startswith("UC"):
            print(f"Skipping unresolved YouTube creator: {creator.get('name', handle)}")
            continue

        common = {
            "part": "snippet",
            "channelId": channel_id,
            "type": "video",
            "maxResults": max_results
        }
        live = youtube.search().list(**common, eventType="live", order="date").execute()
        add_results(live, creator.get("name", ""), creator.get("reuse_permission", "unknown"))
        recent = youtube.search().list(**common, order="date").execute()
        add_results(recent, creator.get("name", ""), creator.get("reuse_permission", "unknown"))

    for term in config.get("search_terms", []):
        live = youtube.search().list(
            part="snippet", q=term, type="video", eventType="live",
            maxResults=max_results, order="viewCount"
        ).execute()
        add_results(live, "keyword discovery", "unknown")
        recent = youtube.search().list(
            part="snippet", q=term, type="video",
            maxResults=max_results, order="viewCount"
        ).execute()
        add_results(recent, "keyword discovery", "unknown")

    # Fetch public audience-response statistics in batches (the API accepts up to 50 IDs).
    stats_by_id = {}
    video_ids = [item["video_id"] for item in candidates]
    for offset in range(0, len(video_ids), 50):
        batch = video_ids[offset:offset + 50]
        if not batch:
            continue
        response = youtube.videos().list(
            part="snippet,statistics,contentDetails",
            id=",".join(batch)
        ).execute()
        for video in response.get("items", []):
            stats_by_id[video["id"]] = video

    for candidate in candidates:
        video = stats_by_id.get(candidate["video_id"], {})
        stats = video.get("statistics", {})
        details = video.get("contentDetails", {})
        candidate["view_count"] = int(stats.get("viewCount", 0) or 0)
        candidate["like_count"] = int(stats.get("likeCount", 0) or 0)
        candidate["comment_count"] = int(stats.get("commentCount", 0) or 0)
        candidate["duration"] = details.get("duration", "")
        candidate["creator_permission_reported"] = (
            candidate.get("reuse_permission") == "approved_by_owner"
        )
        candidate["clip_scope_review_required"] = True

    OUT.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source": "YouTube Data API",
        "note": "Metadata and public audience statistics only. No video files were downloaded. Popularity is a screening signal, not proof that a specific timestamp is a standout moment. Human clip review and agreement-scope confirmation are required.",
        "candidate_count": len(candidates),
        "candidates": candidates
    }
    OUT.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Saved {len(candidates)} candidates to {OUT}")


if __name__ == "__main__":
    discover()
