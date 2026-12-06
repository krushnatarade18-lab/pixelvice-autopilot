# Pixelvice Autopilot

Phone-friendly, GitHub Actions-based automation for one original GTA-focused Short per day.

## Daily edit format
- Target length: about 60 seconds, vertical 1080x1920.
- US-English narration with a clear hook, quick explanation, and comment prompt.
- 24 editorial beats, changing the visual roughly every 2–3 seconds.
- When approved gameplay is supplied, 20 of 24 beats (about 83%) use real gameplay footage; the opening, setup and closing beats remain designed graphic cards.
- Gameplay shots receive a transparent editorial HUD, reframing, punch-in zoom, contrast and saturation treatment.
- Kinetic headline/caption overlays, high-contrast colour grade, and original generated transition/impact sound design.
- Voice compression/limiting and a quieter original audio bed.
- Topic queue contains rotating GTA/open-world discussion angles. Speculation is labelled; unverified features are not presented as facts.

## Gameplay clips
The repository does not contain bundled GTA gameplay footage. To make real gameplay appear, supply recordings you own or clips for which you have explicit written permission covering editing and monetized YouTube use.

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

Add these as **Repository secrets**:
- `YOUTUBE_CLIENT_ID`
- `YOUTUBE_CLIENT_SECRET`
- `YOUTUBE_REFRESH_TOKEN`

Never put credentials in code or chat.

## Limits
- GitHub Actions is scheduled cloud automation, not a 24/7 server. Runs can be delayed or limited.
- Edge TTS is an online service; availability and terms can change.
- No view count or viral result is guaranteed.
- The edit engine applies high-energy documentary pacing; it does not guarantee the exact quality of a human editor or any particular creator.
