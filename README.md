# Pixelvice Autopilot — International Gaming Moments

A phone-friendly, GitHub Actions-based editor for short international livestream stories across GTA 6 and other games: funny stream moments, surprising live reactions, tense plays, skilled plays, and serious gaming discussions from creators around the world.

## Editorial format
- Vertical 1080x1920, approximately 45–60 seconds.
- Natural US English narration (default voice: en-US-GuyNeural); script explains the context and why the moment matters.
- 24 editorial beats, with frequent cuts, reframing, punch-in zooms, motion, captions, colour treatment, and original generated transition/impact sound design.
- A story-led sequence: hook → streamer/context → what happened → reaction → why viewers cared → audience question.
- Serious moments use a respectful explanatory tone; comedy moments use timing and reaction without humiliating or targeting people.
- Designed to explain a moment, not simply repost a stream clip.

## Important: creator permission and platform rules
A public livestream or VOD is not automatically free to download, edit, or monetize. Use only:
1. your own recordings, or
2. clips for which the streamer/rightsholder has explicitly granted permission for editing and monetized YouTube use, or
3. footage released under a licence that clearly allows the intended reuse.

Do not bypass platform download restrictions, DRM, or creator settings. Do not assume that credit alone grants permission. Keep proof of permission outside the repository and record the permission basis in the manifest.

## Add an editor-reviewed moment
1. Add a short vertical or landscape source clip to `assets/stream_moments/`.
2. Add its path and rights details to `assets/stream_moments/manifest.json`, using `manifest.example.json`.
3. Add a story entry to `moments.json`, using `moments.example.json`.
4. Write your own context, what happened, why viewers reacted, and a concise title. Do not present rumours as confirmed facts.
5. Run **Actions → Pixelvice Daily Short → Run workflow**. The generated MP4 and preflight report are saved as an Actions artifact.

A clip is eligible only when `permission_confirmed` is exactly `true`, and the manifest contains a source and licence/permission description. If no approved clips are available, the system uses original motion graphics and marks the preflight as waiting for authorized clips; it does not pretend those graphics are real livestream footage.

## Moment story format
`moments.json` is an editor-curated queue, not an automatic scraper of other people's streams. It can include GTA 6 and any other game or livestream category, with funny, impressive, surprising, tense, or serious moments. Set `game`, `creator_name`, and `moment_type` for each entry. The source URL is for attribution/context and does not itself prove reuse rights.

## Schedule and YouTube
- Daily schedule: 13:30 UTC (19:00 India Standard Time).
- Manual run: Actions → Pixelvice Daily Short → Run workflow.
- Upload uses the official YouTube Data API when OAuth secrets are configured.
- Upload defaults to **private**. Change repository variable `PUBLISH_MODE` to `public` only after reviewing the generated video.

Repository secrets:
- `YOUTUBE_CLIENT_ID`
- `YOUTUBE_CLIENT_SECRET`
- `YOUTUBE_REFRESH_TOKEN`

Never put credentials in code or chat.

## Current limitations
- The project does not automatically monitor Twitch/YouTube livestreams or identify viral moments yet. The current queue is manually curated; automated discovery is a separate next development stage.
- It does not have blanket rights to any streamer footage. An authorized clip and an editor-reviewed moment entry are required.
- GitHub Actions is scheduled cloud automation, not a 24/7 server. Runs can be delayed or limited.
- No view count or viral result is guaranteed.
