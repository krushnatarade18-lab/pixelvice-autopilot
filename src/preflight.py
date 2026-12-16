"""Preflight + self-healing for the daily run (ultra rebuild, 16 Dec 2026).

16 Dec failures: validation conflict killed run #62 before any build,
disk filled on run #67, upload record lost on the last run. Preflight
runs FIRST, cleans stale partials, verifies disk/tools/env, and fails
loudly in seconds instead of silently losing the day.
"""
import os
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MIN_FREE_GB = 4.0
REQUIRED_ENV = ("YOUTUBE_CLIENT_ID", "YOUTUBE_CLIENT_SECRET",
                "YOUTUBE_REFRESH_TOKEN")


def clean_stale(dirs):
    """Remove partial downloads and old clips; never touch state/output mp4."""
    removed = 0
    for d in dirs:
        d = Path(d)
        if not d.is_dir():
            continue
        for p in d.iterdir():
            if p.suffix in (".part", ".ytdl", ".tmp") or \
                    p.name.startswith(("clip_", "dl_")):
                try:
                    if p.is_dir():
                        shutil.rmtree(p, ignore_errors=True)
                    else:
                        p.unlink(missing_ok=True)
                    removed += 1
                except OSError:
                    pass
    return removed


def run_preflight(download_dir=None):
    """Returns (ok, problems). Prints a one-line summary either way."""
    problems = []
    if download_dir:
        n = clean_stale([download_dir, ROOT / "output"])
        if n:
            print(f"Preflight: cleaned {n} stale partial/clip file(s).",
                  flush=True)
    free_gb = shutil.disk_usage(ROOT).free / 1e9
    print(f"Preflight: {free_gb:.1f} GB free disk.", flush=True)
    if free_gb < MIN_FREE_GB:
        problems.append(f"only {free_gb:.1f} GB free (need {MIN_FREE_GB})")
    for tool in ("ffmpeg", "ffprobe"):
        if not shutil.which(tool):
            problems.append(f"{tool} missing")
    if os.getenv("PUBLISH_MODE") == "scheduled":
        for name in REQUIRED_ENV:
            if not os.getenv(name):
                problems.append(f"env {name} empty (upload would fail)")
    try:
        subprocess.run(["ffmpeg", "-version"], capture_output=True,
                       timeout=15, check=True)
    except Exception as exc:
        problems.append(f"ffmpeg not runnable: {exc}")
    if problems:
        print("PREFLIGHT PROBLEMS: " + "; ".join(problems), flush=True)
    else:
        print("Preflight OK.", flush=True)
    return (not problems), problems
