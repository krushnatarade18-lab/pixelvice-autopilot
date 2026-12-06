# Pixelvice Autopilot

Phone-friendly, GitHub Actions-based starter for one original GTA-focused Short per day.

## What it does
- Runs daily on GitHub Actions and can also be started manually.
- Selects an approved topic from `topics.json`.
- Creates original US-English narration and voiceover.
- Builds a vertical 1080x1920 Short with fast cuts, zooms, colour grading and captions.
- Mixes in gameplay clips only when they are explicitly listed in the permission-checked asset manifest.
- Uploads through the official YouTube Data API when YouTube OAuth secrets are configured.
- Defaults to **private** uploads.

## Gameplay clips
Put gameplay files in `assets/gameplay/` and list each file in `assets/gameplay/manifest.json`. Start with `manifest.example.json`.

For each clip, provide:
- `file`: path relative to the repository root.
- `source`: creator/source URL or a note that it is your own recording.
- `license`: the licence or written permission basis.
- `permission_confirmed`: set to `true` only after confirming that the clip may be edited and used in a monetized YouTube video.

The renderer uses approved clips as short alternating gameplay shots, with original graphic cards between them. Unlisted clips and entries without source/licence details or permission confirmation are ignored. A public YouTube/Google video is not automatically reusable.

## YouTube setup
Create a Google Cloud project, enable YouTube Data API v3, configure OAuth consent, and authorize the YouTube channel you own. Add these as **Repository secrets**:
- `YOUTUBE_CLIENT_ID`
- `YOUTUBE_CLIENT_SECRET`
- `YOUTUBE_REFRESH_TOKEN`

Set repository variable `PUBLISH_MODE` to `private` for testing. Change to `public` only when you deliberately want public publishing. Never put credentials in code or chat.

## Limits
- GitHub Actions is scheduled cloud automation, not a 24/7 server. Runs can be delayed or limited.
- Edge TTS is an online service; availability and terms can change.
- No view count or viral result is guaranteed.
- If no approved gameplay clips are present, the Short uses original motion graphics instead of pretending to show game footage.

## Run
Open **Actions → Pixelvice Daily Short → Run workflow**. The schedule is daily at 13:30 UTC (19:00 India Standard Time).
