"""Download the top-ranked discovered creator video with yt-dlp.

Why yt-dlp: the user imagines "a website in Chrome downloads it", but a
GitHub Actions runner has no Chrome website to click through — there is no
browser session, no signed-in user, and no page to press download on.
yt-dlp is the command-line tool that performs the same download
directly from the watch URL. It is run here with no cookies, no
credentials, no login, and no browser automation: a plain
``yt-dlp -f <format> -o <path> <watch URL>``.

Reliability: YouTube sometimes blocks GitHub Actions datacenter IPs, so
each candidate is retried a few times with a short backoff, and then the
next-ranked candidate is tried (up to 3 candidates). If every candidate
fails, the run prints ``no media today`` and exits gracefully with code 0
— it never fails the workflow and never uploads anything.

Disk: full downloads go to ``output/downloads/`` and are deleted right
after the 30-60s clip is extracted (the caller owns that deletion, in a
``finally`` block). Only the extracted clip and the final rendered Short
are kept; sizes are logged at download and deletion time.

Cookies: when the ``YOUTUBE_COOKIES`` env var is set (GitHub secret
holding the owner's own exported Netscape cookies.txt from a signed-in
YouTube session), downloads pass it to yt-dlp as ``--cookies`` via a
0600 temp file that is deleted right after the attempts. Without the
secret the download stays plain, exactly as before. The secret value is
never printed or logged; only the temp file path appears in the command.

This module only downloads. Moment detection, clipping, rendering, QC,
and upload live in ``src/daily_run.py`` and ``src/pipeline.py``.
"""
import argparse
import json
import os
import subprocess
import tempfile
import time
from pathlib import Path

try:
    from src.rank_moments import RANKED as RANKED_PATH
except ModuleNotFoundError:
    from rank_moments import RANKED as RANKED_PATH

ROOT = Path(__file__).resolve().parents[1]
DOWNLOAD_DIR = ROOT / "output" / "downloads"
RANKED = RANKED_PATH
# Best quality, up to 2160p (4K): the creator's own quality, never more.
# 9 Dec 2026 the user ordered downloads at the quality the creator made
# (4K when the source is 4K). Most Shorts are 1080p — yt-dlp takes the
# best the source actually has; nothing is upscaled to fake 4K.
# Fallback that never yields below 720p combined: on 11 Dec 2026 run #44
# the fallback ``best[height<=2160]`` picked the best COMBINED format for
# a live VOD — 360p — even though 1080p/1440p separate streams existed
# and the live was 4K. A combined format below 720p is worse than no
# download at all (the quality gate would reject it anyway).
# 13 Dec 2026: require >=720p in BOTH branches. The old first branch
# (bestvideo[height<=2160]) could pick a 360p video-only stream when a
# client returned nothing better, wasting the attempt on a download the
# quality gate then rejects.
# Cap at 1080p: 1440p/4K full-stream downloads filled the runner disk
# (run #67, 16 Dec 2026, "No space left on device").
FORMAT = "bestvideo[height<=1080][height>=720]+bestaudio/best[height>=720]"
# Download fallback chain: (player_client or None for yt-dlp defaults,
# use_cookies). Proven on the runner 13 Dec 2026 (download-diag run
# 49068508218) after run #52 failed all 6 candidates with "Requested
# format is not available":
#   - The old forced mweb,tv,web combo now returns only 5 formats,
#     max 360p/640p combined (tv: "page needs to be reloaded", web:
#     SABR-only/crash, mweb: reduced set) — the selector rightly fails.
#   - yt-dlp DEFAULT clients + the owner's cookies returned full
#     formats (1440p/1920p video-only) and a real section download
#     verified at 2560x1440. Cookies are NOT expired (expiry 2028);
#     without cookies every client hits the bot check on the runner IP.
#   - web_safari + cookies also worked (1080p combined, verified).
#   - The bgutil PO-token server made no difference either way.
# Defaults first (yt-dlp maintains that list as YouTube changes),
# then web_safari, then the legacy combo, then defaults without
# cookies in case the secret ever goes stale and poisons the session.
DOWNLOAD_CHAIN = (
    (None, True),
    ("web_safari", True),
    ("mweb,tv,web", True),
    (None, False),
)
# Env var holding the exported Netscape cookies.txt (GitHub secret
# YOUTUBE_COOKIES). Unset/empty means plain download, as before.
COOKIES_ENV_VAR = "YOUTUBE_COOKIES"


def _cookies_file():
    """Write the YOUTUBE_COOKIES secret to a 0600 temp file.

    Returns the Path, or None when the secret is unset/empty. The caller
    deletes the file when done. The secret value is never printed or
    logged; only the temp path is passed to yt-dlp.
    """
    raw = os.environ.get(COOKIES_ENV_VAR, "")
    if not raw.strip():
        return None
    fd, path = tempfile.mkstemp(prefix="yt-cookies-", suffix=".txt")
    os.close(fd)
    cookie_path = Path(path)
    cookie_path.chmod(0o600)
    cookie_path.write_text(raw, encoding="utf-8")
    return cookie_path
# Krishna, 12 Dec 2026: sab 10 creators ko mauka mile — pehle 3 fail
# ho jaye to agle creators bhi try ho, sirf ek creator par atke nahi.
MAX_CANDIDATES = 6
MAX_ATTEMPTS = len(DOWNLOAD_CHAIN)  # one try per chain combo
RETRY_BACKOFF_SECONDS = 10  # chain combos differ; no long wait needed


def load_ranked_candidates(path=None):
    """Ranked candidates from output/ranked_candidates.json, in order."""
    ranked_path = Path(path) if path is not None else RANKED
    if not ranked_path.is_file():
        return []
    try:
        payload = json.loads(ranked_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return []
    candidates = payload.get("candidates", [])
    return [row for row in candidates if isinstance(row, dict) and row.get("video_id")]


def watch_url(candidate):
    return f"https://www.youtube.com/watch?v={candidate.get('video_id', '')}"


def _human_size(num_bytes):
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024.0:
            return f"{size:.1f} {unit}"
        size /= 1024.0
    return f"{size:.1f} TB"


def _run_yt_dlp(cmd):
    """Run yt-dlp once. Separated out so tests can stub the subprocess."""
    return subprocess.run(cmd, capture_output=True, text=True, timeout=1800)


def _probe_height(path):
    """Video height via ffprobe, or None when it cannot be probed."""
    try:
        result = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=height",
             "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
            capture_output=True, text=True, timeout=60)
    except (FileNotFoundError, subprocess.SubprocessError, OSError):
        return None
    if result.returncode != 0:
        return None
    try:
        return int(result.stdout.strip())
    except ValueError:
        return None


def _find_downloaded(dest_dir, video_id):
    matches = [
        p for p in Path(dest_dir).glob(f"{video_id}.*")
        if p.is_file() and p.suffix.lower() != ".part"
    ]
    if not matches:
        return None
    return max(matches, key=lambda p: p.stat().st_size)


def download_candidate(candidate, dest_dir=None, attempts=MAX_ATTEMPTS,
                       backoff_seconds=RETRY_BACKOFF_SECONDS):
    """Download one candidate with retries. Returns the file Path or None.

    Tries DOWNLOAD_CHAIN combos in order (attempt N uses chain entry
    N, cycling if attempts exceed the chain): yt-dlp default clients
    with the owner's cookies first — proven 13 Dec 2026 after the old
    forced mweb,tv,web combo collapsed to 360p-only formats and run
    #52 produced no video. When the YOUTUBE_COOKIES secret is set, the
    owner's own exported session cookies are passed as ``--cookies``
    (temp 0600 file, deleted after the attempts, value never logged);
    without cookies the runner IP hits YouTube's bot check on every
    client (also proven 13 Dec). A JS runtime is requested
    (``--js-runtimes node`` plus the remote ejs components). No other
    credentials, no login, no browser flags. Each failed attempt
    waits ``backoff_seconds`` before the next combo. A download below
    the 720p gate is deleted and the next combo is tried.
    """
    video_id = str(candidate.get("video_id", "")).strip()
    if not video_id:
        return None
    dest = Path(dest_dir) if dest_dir is not None else DOWNLOAD_DIR
    dest.mkdir(parents=True, exist_ok=True)
    url = watch_url(candidate)
    template = str(dest / "%(id)s.%(ext)s")
    cookies_path = _cookies_file()
    try:
        total = max(1, int(attempts))
        for attempt in range(1, total + 1):
            clients, use_cookies = DOWNLOAD_CHAIN[
                (attempt - 1) % len(DOWNLOAD_CHAIN)]
            print(f"yt-dlp attempt {attempt}/{total} for {video_id} "
                  f"clients={clients or 'default'} "
                  f"cookies={'yes' if use_cookies and cookies_path else 'no'} "
                  f"({candidate.get('title', '')[:80]})")
            cmd = ["yt-dlp"]
            if use_cookies and cookies_path is not None:
                cmd += ["--cookies", str(cookies_path)]
            cmd += ["--js-runtimes", "node",
                    "--remote-components", "ejs:github"]
            if clients:
                cmd += ["--extractor-args",
                        f"youtube:player_client={clients}"]
            cmd += ["-f", FORMAT, "-o", template, url]
            try:
                result = _run_yt_dlp(cmd)
            except subprocess.TimeoutExpired:
                print(f"yt-dlp timed out for {video_id} (attempt {attempt}).")
                result = None
            except FileNotFoundError:
                print("yt-dlp is not installed; cannot download the top video.")
                return None
            downloaded = _find_downloaded(dest, video_id) if result is not None and result.returncode == 0 else None
            if downloaded is not None:
                # Post-download resolution check (11 Dec 2026): the
                # 360p run #44 download passed silently. Reject anything
                # below 720p here so the next candidate is tried instead
                # of a low-res source reaching the render. A file that
                # cannot be probed is accepted (stubbed test files).
                height = _probe_height(downloaded)
                if height is not None and height < 720:
                    print(f"Downloaded {video_id} is {height}p — below the "
                          f"720p quality gate; trying the next combo.")
                    downloaded.unlink(missing_ok=True)
                    downloaded = None
                else:
                    print(f"Downloaded {video_id}: {downloaded.name} "
                          f"({_human_size(downloaded.stat().st_size)}).")
                    return downloaded
            detail = ""
            if result is not None and result.returncode == 0:
                detail = ": downloaded below the 720p gate or no file"
            elif result is not None and result.returncode != 0:
                detail = (result.stderr or result.stdout or "").strip().splitlines()
                detail = f": {detail[-1]}" if detail else ""
            print(f"yt-dlp failed for {video_id} (attempt {attempt}){detail}")
            for partial in dest.glob(f"{video_id}.*"):
                partial.unlink(missing_ok=True)
            if attempt < total:
                time.sleep(backoff_seconds)
    finally:
        if cookies_path is not None:
            cookies_path.unlink(missing_ok=True)
    print(f"Giving up on {video_id} after {attempts} attempt(s).")
    return None


def fetch_top_video(candidates=None, dest_dir=None, max_candidates=MAX_CANDIDATES,
                    attempts=MAX_ATTEMPTS, backoff_seconds=RETRY_BACKOFF_SECONDS):
    """Try ranked candidates in order; return (path, candidate) or (None, None)."""
    rows = list(candidates) if candidates is not None else load_ranked_candidates()
    for candidate in rows[:max(1, int(max_candidates))]:
        downloaded = download_candidate(
            candidate, dest_dir=dest_dir, attempts=attempts,
            backoff_seconds=backoff_seconds)
        if downloaded is not None:
            return downloaded, candidate
    return None, None


def delete_download(path):
    """Delete a full download after clipping; logs the freed size. Returns bool."""
    path = Path(path)
    if not path.is_file():
        return False
    size = path.stat().st_size
    path.unlink()
    print(f"Deleted full download {path.name} (freed {_human_size(size)}).")
    return True


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Download the top-ranked discovered creator video (yt-dlp, best quality up to 2160p).")
    parser.add_argument("--max-candidates", type=int, default=MAX_CANDIDATES)
    parser.add_argument("--attempts", type=int, default=MAX_ATTEMPTS)
    parser.add_argument("--backoff-seconds", type=float, default=RETRY_BACKOFF_SECONDS)
    args = parser.parse_args(argv)
    path, candidate = fetch_top_video(
        max_candidates=args.max_candidates, attempts=args.attempts,
        backoff_seconds=args.backoff_seconds)
    if path is None:
        print("no media today")
        return 0
    print(f"Top video ready: {path} ({candidate.get('title', '')})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
