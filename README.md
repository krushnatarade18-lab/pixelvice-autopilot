# Pixelvice Autopilot

Phone-friendly, GitHub Actions-based automation for one original GTA-focused Short per day.

## Daily edit format
- Target length: about 60 seconds, vertical 1080x1920.
- US-English narration with a clear hook, quick explanation, and comment prompt.
- 24 editorial beats, changing the visual roughly every 2–3 seconds.
- Alternating approved gameplay shots and original graphic scenes.
- Kinetic headline/caption overlays, punch-in zooms, high-contrast colour grade, and original generated transition/impact sound design.
- Voice compression/limiting and a quieter original audio bed.
- Topic queue contains 12 rotating GTA/open-world discussion angles. Speculation is labelled; unverified features are not presented as facts.

## Gameplay clips
Put gameplay files in `assets/gameplay/` and list each file in `assets/gameplay/manifest.json`. Start with `manifest.example.json`.

For each clip, provide:
- `file`: path relative to the repository root.
- `source`: creator/source URL or a note that it is your own recording.
- `license`: the licence or written permission basis.
- `permission_confirmed`: set to `true` only after confirming the clip may be edited and used in a monetized YouTube video.

Only clips with a file, source, licence, and confirmed permission are used. A public video is not automatically reusable. If no approved clips exist, the renderer uses original motion graphics rather than pretending to show GTA gameplay.

## Schedule and YouTube
- Daily schedule: 13:30 UTC (19:00 India Standard Time).
- Manual run: Actions → Pixelvice Daily Short → Run workflow.
- Upload uses the official YouTube Data API when OAuth secrets are configured.
- Upload defaults to **private**. Change repository variable `PUBLISH_MODE` to `public` only after reviewing the generated video.

### One-time YouTube authorization

This is the only account-authorization step; GitHub cannot create a refresh token on your behalf.

1. In [Google Cloud Console](https://console.cloud.google.com/), create/select a project and enable **YouTube Data API v3**.
2. Configure the OAuth consent screen. Add your own Google account as a test user if the app is in Testing.
3. Create an OAuth client with application type **Desktop app** and download its JSON file.
4. On your laptop, clone this repository, install dependencies with `python -m pip install -r requirements.txt`, and save that downloaded file in the repository root as `client_secret.json`.
5. Run `python scripts/get_youtube_refresh_token.py` and authorize the YouTube channel that should receive the Shorts.
6. In GitHub → Settings → Secrets and variables → Actions, add these **Repository secrets**:
   - `YOUTUBE_CLIENT_ID` — from the downloaded OAuth JSON.
   - `YOUTUBE_CLIENT_SECRET` — from the downloaded OAuth JSON.
   - `YOUTUBE_REFRESH_TOKEN` — printed once by the helper script.
7. Delete your local `client_secret.json` after setup. Never commit it or share any token in chat.

The workflow intentionally uploads as **private** by default. Review a generated Short first; only then set repository variable `PUBLISH_MODE` to `public` if you want unattended public publishing. The helper does not upload anything itself.

## Limits
- GitHub Actions is scheduled cloud automation, not a 24/7 server. Runs can be delayed or limited.
- Edge TTS is an online service; availability and terms can change.
- No view count or viral result is guaranteed.
- The edit engine applies high-energy documentary pacing; it does not guarantee the exact quality of a human editor or any particular creator.

