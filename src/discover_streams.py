"""Discover public gaming videos using a low-quota YouTube metadata search.

Only public metadata is collected. This module never downloads or extracts footage.
"""
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "creators.json"
OUT = ROOT / "output" / "discovered_streams.json"


def discover():
    config = json.loads(CONFIG.read_text(encoding="utf-8")) if CONFIG.exists() else {}
    candidates, seen, discovery_error = [], set(), None
    api_key = os.getenv("YOUTUBE_DATA_API_KEY")
    if not api_key:
        discovery_error = "YOUTUBE_DATA_API_KEY is not configured."
    else:
        youtube = build("youtube", "v3", developerKey=api_key)
        max_results = min(25, max(1, int(config.get("max_results_per_search", 10))))
        # A pair of broad searches replaces dozens of per-channel/per-keyword searches.
        # This keeps the workflow much less likely to exhaust the API search quota.
        terms = [str(x).strip() for x in config.get("search_terms", []) if str(x).strip()]
        configured_channels = [
            x for x in config.get("channels", [])
            if x.get("enabled") and x.get("live_monitoring_enabled", True)
        ]
        creator_names = [
            str(x.get("name", "")).strip()
            for x in configured_channels
            if x.get("name")
        ]
        # Include every enabled configured creator in scheduled discovery.
        # YouTube's public Data API cannot change a viewer's bell settings.
        query_parts = (terms[:2] + creator_names)
        query = " | ".join(query_parts)[:450]

        def add_results(response, source_label):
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
                    "configured_creator": source_label,
                    "reuse_permission": "unknown",
                    "creator_permission_reported": False,
                    "clip_status": "DISCOVERY_ONLY_REVIEW_REQUIRED",
                    "clip_scope_review_required": True
                })

        try:
            live = youtube.search().list(
                part="snippet", q=query, type="video", eventType="live",
                maxResults=max_results, order="date"
            ).execute()
            add_results(live, "public gaming live search")
            recent = youtube.search().list(
                part="snippet", q=query, type="video",
                maxResults=max_results, order="viewCount"
            ).execute()
            add_results(recent, "public gaming video search")
        except HttpError as exc:
            discovery_error = f"YouTube API discovery unavailable: HTTP {getattr(exc.resp, 'status', 'unknown')}; check daily quota and API project settings."
            print(discovery_error)

        if candidates:
            ids = [item["video_id"] for item in candidates]
            try:
                response = youtube.videos().list(
                    part="snippet,statistics,contentDetails", id=",".join(ids[:50])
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
                discovery_error = discovery_error or f"Video statistics unavailable: HTTP {getattr(exc.resp, 'status', 'unknown')}."

    OUT.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source": "YouTube Data API",
        "discovery_error": discovery_error,
        "note": "Public metadata only. Configured channel URLs are monitored by scheduled API polling; this does not change YouTube bell settings. No video files were downloaded. Popularity does not identify exact standout timestamps or grant reuse rights. Every creator's footage remains unapproved until written permission and exact monetized-edit scope are verified.",
        "monitored_channels": [
            {"name": item.get("name", ""), "handle": item.get("handle", ""),
             "channel_url": item.get("channel_url", "")}
            for item in config.get("channels", [])
            if item.get("enabled") and item.get("live_monitoring_enabled", True)
        ],
        "candidate_count": len(candidates),
        "candidates": candidates
    }
    OUT.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Saved {len(candidates)} public metadata candidates to {OUT}")


if __name__ == "__main__":
    discover()
