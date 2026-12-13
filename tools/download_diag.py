"""Diagnostic only: which yt-dlp client/cookie/PO-token combo yields
>=720p formats (and a real section download) on the GitHub runner.

Never uploads. Cookie values are never printed; only cookie names and
expiry dates are reported so an expired YOUTUBE_COOKIES secret is visible.
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

FORMAT = "bestvideo[height<=2160]+bestaudio/best[height>=720]"
CLIENT_SETS = [
    "mweb,tv,web",      # current production combo
    "tv",
    "web_safari",
    "android_vr",
    "ios",
    "mweb",
    "web",
    "tv,web_safari",
    "android_vr,web_safari",
    "default",
    "",                  # no player_client arg at all
]


def cookies_file():
    raw = os.environ.get("YOUTUBE_COOKIES", "")
    if not raw.strip():
        print("COOKIES: secret empty/unset")
        return None
    fd, path = tempfile.mkstemp(prefix="yt-cookies-", suffix=".txt")
    os.close(fd)
    p = Path(path)
    p.chmod(0o600)
    p.write_text(raw, encoding="utf-8")
    now = time.time()
    print(f"COOKIES: secret present, {len(raw)} chars")
    for line in raw.splitlines():
        parts = line.split("\t")
        if len(parts) >= 7 and not line.startswith("#"):
            domain, _flag, _path, _secure, expiry, name = parts[:6]
            if name in ("SID", "HSID", "SSID", "APISID", "SAPISID",
                        "__Secure-1PSID", "__Secure-3PSID", "LOGIN_INFO",
                        "VISITOR_INFO1_LIVE", "PREF", "YSC"):
                try:
                    exp = int(expiry)
                    when = datetime.fromtimestamp(exp, timezone.utc).date()
                    state = "EXPIRED" if exp < now else "ok"
                    print(f"COOKIES: {name} domain={domain} expiry={when} {state}")
                except ValueError:
                    print(f"COOKIES: {name} domain={domain} expiry=unparsable")
    return p


def run(cmd, timeout=240):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout or "", r.stderr or ""
    except subprocess.TimeoutExpired:
        return -9, "", "TIMEOUT"


def probe(video_id, clients, cookies_path, use_cookies):
    cmd = ["yt-dlp", "--no-playlist", "--no-warnings",
           "--js-runtimes", "node", "--remote-components", "ejs:github"]
    if use_cookies and cookies_path is not None:
        cmd += ["--cookies", str(cookies_path)]
    if clients:
        cmd += ["--extractor-args", f"youtube:player_client={clients}"]
    cmd += ["--dump-single-json", f"https://www.youtube.com/watch?v={video_id}"]
    rc, out, err = run(cmd)
    label = clients or "(none)"
    cookie_label = "cookies" if use_cookies else "nocookies"
    if rc != 0:
        tail = (err or out).strip().splitlines()
        print(f"RESULT video={video_id} clients={label} {cookie_label} "
              f"FAIL rc={rc} :: {tail[-1][:220] if tail else ''}", flush=True)
        return None
    try:
        info = json.loads(out)
    except json.JSONDecodeError:
        print(f"RESULT video={video_id} clients={label} {cookie_label} FAIL bad-json")
        return None
    formats = info.get("formats") or []
    heights = sorted({f.get("height") for f in formats if f.get("height")})
    video_only = [f for f in formats if f.get("vcodec") not in (None, "none")
                  and f.get("acodec") in (None, "none") and f.get("height")]
    combined = [f for f in formats if f.get("vcodec") not in (None, "none")
                and f.get("acodec") not in (None, "none") and f.get("height")]
    max_vo = max((f["height"] for f in video_only), default=0)
    max_comb = max((f["height"] for f in combined), default=0)
    print(f"RESULT video={video_id} clients={label} {cookie_label} OK "
          f"formats={len(formats)} heights={heights} "
          f"max_video_only={max_vo} max_combined={max_comb} "
          f"live={info.get('is_live')} was_live={info.get('was_live')}",
          flush=True)
    return max(max_vo, max_comb)


def section_download(video_id, clients, cookies_path, use_cookies):
    """Download first 20s with the production selector; verify height."""
    with tempfile.TemporaryDirectory() as td:
        cmd = ["yt-dlp", "--no-playlist", "--no-warnings",
               "--js-runtimes", "node", "--remote-components", "ejs:github"]
        if use_cookies and cookies_path is not None:
            cmd += ["--cookies", str(cookies_path)]
        if clients:
            cmd += ["--extractor-args", f"youtube:player_client={clients}"]
        cmd += ["--download-sections", "*0-20", "--force-keyframes-at-cuts",
                "-f", FORMAT, "-o", f"{td}/%(id)s.%(ext)s",
                f"https://www.youtube.com/watch?v={video_id}"]
        rc, out, err = run(cmd, timeout=600)
        files = [p for p in Path(td).glob("*") if p.is_file()]
        label = clients or "(none)"
        cookie_label = "cookies" if use_cookies else "nocookies"
        if rc != 0 or not files:
            tail = (err or out).strip().splitlines()
            print(f"DOWNLOAD video={video_id} clients={label} {cookie_label} "
                  f"FAIL rc={rc} :: {tail[-1][:220] if tail else ''}", flush=True)
            return False
        f = max(files, key=lambda p: p.stat().st_size)
        probe_rc, probe_out, _ = run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=width,height", "-of", "csv=p=0", str(f)],
            timeout=60)
        print(f"DOWNLOAD video={video_id} clients={label} {cookie_label} OK "
              f"file={f.name} size={f.stat().st_size} dims={probe_out.strip()}",
              flush=True)
        return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--videos", default="efmdUD_zk6k,AqOPfUGcfPc")
    ap.add_argument("--phase", default="pot", choices=["pot", "nopot"])
    ap.add_argument("--download-best", action="store_true",
                    help="also section-download with each >=720p combo (first video only)")
    args = ap.parse_args()
    print(f"=== PHASE {args.phase} ===", flush=True)
    rc, out, _ = run(["yt-dlp", "--version"], timeout=30)
    print(f"yt-dlp version: {out.strip()}")
    cookies_path = cookies_file()
    videos = [v.strip() for v in args.videos.split(",") if v.strip()]
    winners = []
    for video_id in videos:
        for clients in CLIENT_SETS:
            for use_cookies in (True, False):
                if use_cookies and cookies_path is None:
                    continue
                best = probe(video_id, clients, cookies_path, use_cookies)
                if best and best >= 720:
                    winners.append((video_id, clients, use_cookies, best))
    print(f"WINNERS phase={args.phase}: {winners}", flush=True)
    if args.download_best and winners:
        seen = set()
        for video_id, clients, use_cookies, _best in winners:
            key = (clients, use_cookies)
            if key in seen:
                continue
            seen.add(key)
            section_download(video_id, clients, cookies_path, use_cookies)
    if cookies_path is not None:
        cookies_path.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
