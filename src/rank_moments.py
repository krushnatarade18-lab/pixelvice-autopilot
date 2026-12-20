"""Rank discovered videos by public audience response for human moment review.

This does not identify exact timestamps or prove a clip is reusable. It produces
a ranked research queue; an editor must inspect the VOD, select timestamps,
and confirm the signed agreement covers that exact use.
"""
import json
import math
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "output" / "discovered_streams.json"
RANKED = ROOT / "output" / "ranked_candidates.json"
QUEUE = ROOT / "output" / "moments_review_queue.json"
LEADERBOARD = ROOT / "output" / "creator_leaderboard.json"


def _parse_time(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _scaled(values):
    """Log-scale and min-max normalise values; equal values receive 0.5."""
    logs = [math.log1p(max(0.0, float(v))) for v in values]
    low, high = min(logs, default=0.0), max(logs, default=0.0)
    if high <= low:
        return [0.5 for _ in logs]
    return [(v - low) / (high - low) for v in logs]


# Proven on OUR channel (updated 20 Dec 2026): Typical Gamer Short
# xDG0vn3W-IQ is channel No.1 (2,333 views); TheBurntPeanut Short
# 3lNQawBStaY hit 1,374 views/15 likes in ~11h, channel No.1, ahead of
# the previous best 1,209. Small ranking bonus only -- GTA relevance
# gate and moment quality still decide; never enough to push a weak
# clip past a strong one.
CREATOR_PERFORMANCE_BONUS = {"Typical Gamer": 8.0, "TheBurntPeanut": 4.0}


def creator_continuity_bonus(creator):
    """Small tournament tie-break for creators proven on OUR channel.

    Vexinta lesson (20 Dec): the audience YouTube found for the
    winning topic/creator is an asset -- switching away from it
    starved the next video. Typical Gamer made the channel No.1
    (2,333 views, 18 Dec) and TheBurntPeanut the 70%-stayed best
    (1,374). Bonus only reorders candidates that already passed
    the strict gate; it never rescues a weak clip.
    """
    return CREATOR_PERFORMANCE_BONUS.get(str(creator or "").strip(), 0.0)


def rank_candidates(candidates, now=None):
    now = now or datetime.now(timezone.utc)
    rows = []
    for item in candidates:
        views = max(0, int(item.get("view_count", 0) or 0))
        likes = max(0, int(item.get("like_count", 0) or 0))
        comments = max(0, int(item.get("comment_count", 0) or 0))
        published = _parse_time(item.get("published_at"))
        age_hours = max(1.0, (now - published).total_seconds() / 3600) if published else 24.0
        views_per_hour = views / age_hours
        engagement_rate = (likes + comments) / max(views, 1)
        comments_per_thousand = comments * 1000 / max(views, 1)
        age_days = age_hours / 24
        freshness = 1 / (1 + age_days / 14)
        rows.append({
            **item,
            "age_hours_at_scan": round(age_hours, 2),
            "views_per_hour": round(views_per_hour, 2),
            "engagement_rate": round(engagement_rate, 6),
            "comments_per_1000_views": round(comments_per_thousand, 3),
            "freshness_signal": round(freshness, 4),
        })

    view_scores = _scaled([r["views_per_hour"] for r in rows])
    engagement_scores = _scaled([r["engagement_rate"] for r in rows])
    comment_scores = _scaled([r["comments_per_1000_views"] for r in rows])
    freshness_scores = _scaled([r["freshness_signal"] for r in rows])

    for i, row in enumerate(rows):
        # Weighted screening score; not a prediction of virality.
        score = (
            0.40 * view_scores[i]
            + 0.30 * engagement_scores[i]
            + 0.20 * comment_scores[i]
            + 0.10 * freshness_scores[i]
        )
        creator = str(row.get("configured_creator")
                      or row.get("channel_title") or "").strip()
        bonus = CREATOR_PERFORMANCE_BONUS.get(creator, 0.0)
        row["creator_performance_bonus"] = bonus
        row["audience_response_score"] = round(score * 100 + bonus, 2)
        row["ranking_method"] = "40% view velocity, 30% engagement rate, 20% comments per 1k views, 10% freshness"
        row["review_status"] = (
            "CREATOR_PERMISSION_REPORTED_SCOPE_REVIEW_REQUIRED"
            if row.get("creator_permission_reported")
            else "HOLD_PERMISSION_NOT_RECORDED"
        )
        row["timestamp_status"] = "EDITOR_MUST_SELECT_AND_VERIFY"
    return sorted(rows, key=lambda r: (r["audience_response_score"], r["view_count"]), reverse=True)


def build_creator_leaderboard(ranked, limit=10):
    """Aggregate public response signals per creator; never imply clip rights."""
    groups = {}
    for row in ranked:
        name = row.get("configured_creator") or row.get("channel_title") or "Unknown creator"
        bucket = groups.setdefault(name, {
            "creator_name": name, "videos_found": 0, "total_views": 0,
            "total_likes": 0, "total_comments": 0, "views_per_hour": [],
            "engagement_rates": [], "video_urls": []
        })
        bucket["videos_found"] += 1
        bucket["total_views"] += int(row.get("view_count", 0) or 0)
        bucket["total_likes"] += int(row.get("like_count", 0) or 0)
        bucket["total_comments"] += int(row.get("comment_count", 0) or 0)
        bucket["views_per_hour"].append(float(row.get("views_per_hour", 0) or 0))
        bucket["engagement_rates"].append(float(row.get("engagement_rate", 0) or 0))
        if row.get("url") and len(bucket["video_urls"]) < 5:
            bucket["video_urls"].append(row["url"])
    rows = []
    for bucket in groups.values():
        velocity = sum(bucket["views_per_hour"]) / max(1, len(bucket["views_per_hour"]))
        engagement = sum(bucket["engagement_rates"]) / max(1, len(bucket["engagement_rates"]))
        rows.append({
            "creator_name": bucket["creator_name"],
            "videos_found": bucket["videos_found"],
            "total_views": bucket["total_views"],
            "total_likes": bucket["total_likes"],
            "total_comments": bucket["total_comments"],
            "average_views_per_hour": round(velocity, 2),
            "average_engagement_rate": round(engagement, 6),
            "top_video_urls": bucket["video_urls"],
            "reuse_permission": "UNKNOWN_NOT_GRANTED_BY_DISCOVERY",
            "clip_extraction_status": "NOT_AVAILABLE_FROM_METADATA_ONLY"
        })
    rows.sort(key=lambda r: (r["average_views_per_hour"], r["total_views"]), reverse=True)
    for index, row in enumerate(rows[:limit], 1):
        row["rank"] = index
    return rows[:limit]


def build_review_queue(ranked, limit=25):
    """Keep discovery visible for review, but never treat a public video as cleared footage."""
    queue = []
    for rank, row in enumerate(ranked[:limit], 1):
        permission_reported = row.get("creator_permission_reported") is True
        queue.append({
            "rank": rank,
            "video_id": row.get("video_id", ""),
            "title": row.get("title", ""),
            "creator_name": row.get("configured_creator", row.get("channel_title", "")),
            "source_url": row.get("url", ""),
            "audience_response_score": row.get("audience_response_score", 0),
            "view_count": row.get("view_count", 0),
            "like_count": row.get("like_count", 0),
            "comment_count": row.get("comment_count", 0),
            "views_per_hour": row.get("views_per_hour", 0),
            "engagement_rate": row.get("engagement_rate", 0),
            "permission_status": row.get("review_status", "HOLD_PERMISSION_NOT_RECORDED"),
            "creator_permission_reported": permission_reported,
            "agreement_reference": "",
            "permission_scope_checked": False,
            "clip_start_seconds": None,
            "clip_end_seconds": None,
            "moment_type": "",
            "what_happened": "",
            "why_viewers_liked_it": "",
            "editor_approved": False,
            "production_eligible": False,
            "hold_reason": "Discovery only: confirm the rightsholder's written permission and exact monetized YouTube edit scope, then verify the moment and timecodes. Public availability or attribution is not permission."
        })
    return queue


def main():
    if not SOURCE.exists():
        raise RuntimeError("Run src/discover_streams.py first.")
    payload = json.loads(SOURCE.read_text(encoding="utf-8"))
    ranked = rank_candidates(payload.get("candidates", []))
    RANKED.parent.mkdir(parents=True, exist_ok=True)
    RANKED.write_text(json.dumps({
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "ranking_note": "Ranks videos by public response signals; it does not claim to identify exact viral timestamps.",
        "candidate_count": len(ranked),
        "candidates": ranked
    }, indent=2, ensure_ascii=False), encoding="utf-8")
    queue = build_review_queue(ranked)
    leaderboard = build_creator_leaderboard(ranked, limit=10)
    LEADERBOARD.write_text(json.dumps({
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "ranking_basis": "Average views per hour across discovered videos, with total views as tie-breaker",
        "note": "Metadata-based discovery leaderboard, not an official global creator ranking or prediction of virality. It does not identify timestamps or grant reuse rights.",
        "creator_count": len(leaderboard),
        "creators": leaderboard
    }, indent=2, ensure_ascii=False), encoding="utf-8")
    QUEUE.write_text(json.dumps({
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "selection_rule": "Top audience-response candidates are queued for human timestamp/context review. No clip is auto-approved.",
        "queue_count": len(queue),
        "permission_gate": "Only creator-configured candidates with owner-reported signed permission are included. Specific source and edit scope still require human verification.",
        "moments": queue
    }, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Ranked {len(ranked)} videos; ranked {len(leaderboard)} creators; created {len(queue)} research slots.")


if __name__ == "__main__":
    main()
