"""Download the newest usable authorized live-scan artifact.

A newer successful scan can legitimately contain zero captures (for example, a
creator is offline). Keep looking through recent successful runs so that one
empty scan does not hide an earlier, still-retained authorized capture.
"""
import json
import os
import urllib.request
from urllib.parse import urlparse
import zipfile
from io import BytesIO
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def set_output(name, value):
    output = os.getenv("GITHUB_OUTPUT")
    if output:
        with open(output, "a", encoding="utf-8") as handle:
            handle.write(f"{name}={value}\n")


class SafeArtifactRedirect(urllib.request.HTTPRedirectHandler):
    """Do not forward GitHub API credentials to signed external artifact hosts."""
    def redirect_request(self, request, response, code, message, headers, new_url):
        redirected = super().redirect_request(
            request, response, code, message, headers, new_url
        )
        if redirected is not None:
            old_host = urlparse(request.full_url).netloc
            new_host = urlparse(new_url).netloc
            if old_host != new_host:
                redirected.remove_header("Authorization")
                redirected.remove_header("Cookie")
        return redirected


def api(url, token):
    request = urllib.request.Request(url, headers={
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "Pixelvice-Autopilot"
    })
    opener = urllib.request.build_opener(SafeArtifactRedirect())
    with opener.open(request, timeout=60) as response:
        return response.read()


def safe_extract(bundle, root):
    for member in bundle.infolist():
        target = (root / member.filename).resolve()
        if not target.is_relative_to(root):
            raise RuntimeError("Artifact contains an unsafe path.")
    bundle.extractall(root)


def main():
    token = os.getenv("GITHUB_TOKEN")
    repository = os.getenv("GITHUB_REPOSITORY")
    if not token or not repository:
        raise RuntimeError("GITHUB_TOKEN and GITHUB_REPOSITORY are required.")

    base = f"https://api.github.com/repos/{repository}"
    runs = json.loads(api(
        base + "/actions/workflows/authorized-live-scanner.yml/runs?status=success&per_page=20",
        token
    ))
    candidates = [run for run in runs.get("workflow_runs", []) if run.get("id")]
    if not candidates:
        print("No successful authorized live scan is available; daily render will be skipped.")
        set_output("has_clips", "false")
        return

    root = ROOT.resolve()
    for run in candidates:
        run_id = run["id"]
        artifacts = json.loads(api(f"{base}/actions/runs/{run_id}/artifacts", token))
        usable = [
            artifact for artifact in artifacts.get("artifacts", [])
            if artifact.get("name", "").startswith("pixelvice-live-scan-")
            and not artifact.get("expired")
        ]
        if not usable:
            continue

        archive = api(usable[0]["archive_download_url"], token)
        with zipfile.ZipFile(BytesIO(archive)) as bundle:
            try:
                manifest_info = next(
                    item for item in bundle.infolist()
                    if item.filename.replace("\\", "/").endswith("assets/stream_moments/manifest.json")
                )
            except StopIteration:
                continue
            manifest = json.loads(bundle.read(manifest_info))
            clips = manifest.get("clips", [])
            if not clips:
                continue
            # Require at least one source whose recorded scope permits the intended use.
            required = {"editing", "commentary", "monetized_youtube"}
            eligible = [
                clip for clip in clips
                if clip.get("permission_confirmed") is True
                and clip.get("permission_scope_checked") is True
                and required.issubset(set(clip.get("permitted_uses", [])))
                and "YouTube" in clip.get("platforms", [])
                and clip.get("agreement_reference")
                and clip.get("license")
            ]
            if not eligible:
                continue
            safe_extract(bundle, root)

        marker = ROOT / "output" / "latest_live_scan.json"
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(json.dumps({
            "run_id": run_id,
            "artifact": usable[0]["name"],
            "selected_because": "newest retained successful scan with permission-scoped gameplay"
        }, indent=2), encoding="utf-8")
        print(f"Selected usable authorized scan run {run_id}; {len(eligible)} permission-scoped clip(s) available.")
        set_output("has_clips", "true")
        return

    print("Recent successful scans contain no retained permission-scoped gameplay; daily render will be skipped.")
    set_output("has_clips", "false")


if __name__ == "__main__":
    main()
