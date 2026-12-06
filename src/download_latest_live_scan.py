"""Download the latest successful authorized live-scan artifact from this repository."""
import json
import os
import shutil
import urllib.request
import zipfile
from io import BytesIO
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def api(url, token):
    request = urllib.request.Request(url, headers={
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "Pixelvice-Autopilot"
    })
    with urllib.request.urlopen(request, timeout=45) as response:
        return response.read()


def main():
    token = os.getenv("GITHUB_TOKEN")
    repository = os.getenv("GITHUB_REPOSITORY")
    if not token or not repository:
        raise RuntimeError("GITHUB_TOKEN and GITHUB_REPOSITORY are required.")
    base = f"https://api.github.com/repos/{repository}"
    runs = json.loads(api(base + "/actions/workflows/authorized-live-scanner.yml/runs?status=success&per_page=10", token))
    candidates = [r for r in runs.get("workflow_runs", []) if r.get("id")]
    if not candidates:
        print("No successful authorized live scan is available.")
        return
    run_id = candidates[0]["id"]
    artifacts = json.loads(api(f"{base}/actions/runs/{run_id}/artifacts", token))
    usable = [a for a in artifacts.get("artifacts", []) if a.get("name", "").startswith("pixelvice-live-scan-") and not a.get("expired")]
    if not usable:
        print("Latest successful scan has no usable capture artifact.")
        return
    archive = api(usable[0]["archive_download_url"], token)
    with zipfile.ZipFile(BytesIO(archive)) as bundle:
        for member in bundle.infolist():
            target = (ROOT / member.filename).resolve()
            if not target.is_relative_to(ROOT):
                raise RuntimeError("Artifact contains an unsafe path.")
        bundle.extractall(ROOT)
    marker = ROOT / "output" / "latest_live_scan.json"
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(json.dumps({"run_id": run_id, "artifact": usable[0]["name"]}, indent=2), encoding="utf-8")
    print(f"Downloaded authorized live scan artifact from run {run_id}.")


if __name__ == "__main__":
    main()
