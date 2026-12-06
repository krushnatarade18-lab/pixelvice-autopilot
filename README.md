# Pixelvice Autopilot

Phone-friendly, GitHub Actions-based starter for one original GTA-focused Short per day.

## What it does
- Runs daily on GitHub Actions and can also be started manually.
- Selects the next approved topic from `topics.json`.
- Writes a short original narration from the topic brief.
- Generates an English US voiceover with Edge TTS.
- Creates a vertical 1080x1920 motion-graphics video with captions and sound bed.
- Uploads through the official YouTube Data API when YouTube OAuth secrets are configured.
- Defaults to **private** uploads. Change the repository variable `PUBLISH_MODE` to `public` only after testing.

## Important limits
- This starter does **not** download Rockstar trailers or random gameplay clips. Public trailer availability is not a reuse licence. Use your own gameplay capture or media you have permission to use.
- If no approved footage is supplied, it creates original animated graphic scenes rather than pretending to contain real GTA gameplay.
- Edge TTS is a third-party online TTS service; availability and terms can change. This is not guaranteed unlimited hosting or unlimited AI generation.
- GitHub Actions is scheduled cloud automation, not a 24/7 server. Scheduled runs can be delayed or disabled by platform limits.
- YouTube upload requires OAuth consent and API credentials. No account can be connected automatically without your authorization.

## One-time YouTube setup (when ready)
Create a Google Cloud project, enable YouTube Data API v3, configure OAuth consent, and create OAuth credentials. Generate a refresh token for the YouTube channel you own. Add these as **Repository secrets**:
- `YOUTUBE_CLIENT_ID`
- `YOUTUBE_CLIENT_SECRET`
- `YOUTUBE_REFRESH_TOKEN`

Add repository variable:
- `PUBLISH_MODE`: `private` (recommended for first test) or `public`.

Never put credentials in code or commit them.

## Add your own gameplay footage
Upload permitted vertical or landscape clips into `media/` (or attach them as a workflow artifact in a future extension). The current version renders original motion graphics; it deliberately avoids automatically copying copyrighted trailer footage.

## Configure topics
Edit `topics.json`. Each topic should contain a factual, specific angle and a short source note. Review facts before adding them. Avoid misleading claims, leaks presented as facts, or fabricated gameplay features.

## Run
Open **Actions → Pixelvice Daily Short → Run workflow**. The scheduled run is daily at 13:30 UTC (19:00 India Standard Time). First run locally or manually with `PUBLISH_MODE=private`.

## Current stage
This is the first working scaffold. It still needs your YouTube OAuth secrets and a reviewed topic queue before it can publish to your channel.
