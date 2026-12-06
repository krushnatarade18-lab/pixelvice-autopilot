"""One-time helper: obtain a YouTube upload refresh token locally.

Download an OAuth Desktop-app client JSON from Google Cloud Console and save it
as client_secret.json in the repository root. Never commit that file.
"""
import json
from pathlib import Path

from google_auth_oauthlib.flow import InstalledAppFlow

SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]
CLIENT_FILE = Path("client_secret.json")


def main():
    if not CLIENT_FILE.is_file():
        raise SystemExit("Missing client_secret.json. Download an OAuth Desktop-app JSON from Google Cloud Console.")
    flow = InstalledAppFlow.from_client_secrets_file(str(CLIENT_FILE), SCOPES)
    credentials = flow.run_local_server(
        host="localhost",
        port=0,
        access_type="offline",
        prompt="consent",
        authorization_prompt_message="Open this URL in your browser: {url}",
        success_message="YouTube authorization complete. You may close this tab.",
    )
    if not credentials.refresh_token:
        raise SystemExit("Google did not return a refresh token. Revoke the app grant and retry with prompt=consent.")
    print("\nCopy this value directly into the GitHub repository secret YOUTUBE_REFRESH_TOKEN.")
    print("Do not paste it into chat, commit it, or share it.\n")
    print(credentials.refresh_token)


if __name__ == "__main__":
    main()
