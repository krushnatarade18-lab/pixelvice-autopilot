"""Daily-run ledger for the PixelVice autopilot.

Tracks which moments a daily run has already handled so a retry (or a
second run the same day) never uploads the same moment twice. Stored in
``state/daily_history.json`` next to the published-moment state, in the
same style: JSON, indent 2, trailing newline, created on first use.

Stdlib only. This module must not import pipeline (avoid a circular
import); pipeline imports this module instead.
"""

import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_HISTORY_FILE = "daily_history.json"
STATUSES = {"published", "attempted", "skipped_duplicate"}


def daily_history_path(root=None):
    """Path to state/daily_history.json under ``root`` (repo root by default)."""
    base = Path(root) if root is not None else ROOT
    return base / "state" / _HISTORY_FILE


def load_history(root=None):
    """Load the ledger; an empty ledger when the file does not exist yet."""
    path = daily_history_path(root)
    if not path.exists():
        return {"runs": []}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        raise RuntimeError("Daily-history state file is invalid.") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("runs"), list):
        raise RuntimeError("Daily-history state file is invalid.")
    return payload


def _save_history(payload, root=None):
    path = daily_history_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def make_fingerprint(source_id, start_seconds, end_seconds, title):
    """Stable idempotency key for one moment in one source clip."""
    identity = "|".join([
        str(source_id),
        f"{float(start_seconds):.2f}",
        f"{float(end_seconds):.2f}",
        str(title),
    ])
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()


def find_entry(fingerprint, root=None):
    """Return the recorded entry for ``fingerprint``, or None."""
    history = load_history(root)
    return next(
        (row for row in history["runs"] if row.get("content_fingerprint") == fingerprint),
        None,
    )


def already_done(fingerprint, root=None):
    """True if any recorded entry has this fingerprint."""
    return find_entry(fingerprint, root) is not None


def record(fingerprint, entry, root=None):
    """Append one entry for ``fingerprint``.

    Returns False (and writes nothing) if the fingerprint is already
    recorded, so entries are never duplicated. ``entry["status"]`` must
    be one of "published", "attempted" or "skipped_duplicate".
    """
    status = entry.get("status", "attempted")
    if status not in STATUSES:
        raise ValueError(f"Unknown daily-history status: {status!r}")
    history = load_history(root)
    if any(row.get("content_fingerprint") == fingerprint for row in history["runs"]):
        return False
    new_entry = {
        "content_fingerprint": fingerprint,
        "status": status,
        "title": entry.get("title", ""),
    }
    if entry.get("video_id"):
        new_entry["video_id"] = entry["video_id"]
    if entry.get("source_video_id"):
        new_entry["source_video_id"] = entry["source_video_id"]
    new_entry["recorded_at_utc"] = entry.get("recorded_at_utc") or datetime.now(timezone.utc).isoformat()
    history["runs"].append(new_entry)
    _save_history(history, root)
    return True


def recent_source_ids(days=3, root=None, now=None):
    """Source video ids used in the last ``days`` days (16 Dec 2026:
    the same Peanut source was picked 3 days running — never again)."""
    cutoff = (now or datetime.now(timezone.utc)) - timedelta(days=days)
    out = set()
    for row in load_history(root)["runs"]:
        sid = str(row.get("source_video_id") or "").strip()
        if not sid:
            continue
        try:
            when = datetime.fromisoformat(str(row.get("recorded_at_utc", "")))
        except ValueError:
            continue
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        if when >= cutoff:
            out.add(sid)
    return out
