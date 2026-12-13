"""Verify the production download path end-to-end (download only).

Calls src.fetch_top_video.download_candidate on one real video ID,
reports size/height, deletes the file. Never uploads.
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src import fetch_top_video as fetch  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--video-id", default="efmdUD_zk6k")
    args = ap.parse_args()
    candidate = {"video_id": args.video_id, "title": "verify-download"}
    path = fetch.download_candidate(candidate, dest_dir="/tmp/verify-dl")
    if path is None:
        print("VERIFY: FAIL no download")
        return 1
    height = fetch._probe_height(path)
    print(f"VERIFY: OK file={path.name} size={path.stat().st_size} height={height}")
    path.unlink(missing_ok=True)
    return 0 if (height or 0) >= 720 else 1


if __name__ == "__main__":
    sys.exit(main())
