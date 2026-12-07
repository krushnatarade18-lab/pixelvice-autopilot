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

## Selected international creator watchlist
The starter watchlist is a curated mix of high-reach and gaming-focused livestream creators, excluding India-based creators:
- IShowSpeed
- TheBurntPeanut
- Jynxzi
- Typical Gamer
- Kai Cenat
- Ninja
- Shroud
- CaseOh
- SypherPK
- Gaules

This is an editorial starter list, not a claim that these are the definitive global top ten by one ranking. It can be refined using current watch-time, platform activity, game relevance, and language. The discovery workflow resolves each YouTube handle to a channel ID, then checks public live streams and recent uploads. A creator being on this list does not mean their footage is approved for reuse.

## Livestream discovery (new)
- `src/discover_streams.py` searches public YouTube live streams for the configured keywords and any enabled creator channels.
- The configured starter watchlist contains ten international gaming creators; handles are resolved to channel IDs automatically. Edit `creators.json` to enable or disable creators and adjust game/moment search terms.
- Add the GitHub Actions secret `YOUTUBE_DATA_API_KEY`, then run **Actions → Discover Stream Moments → Run workflow**. It runs once daily (13:00 UTC) or manually. Pushes do not trigger discovery, so ordinary code commits do not burn YouTube search quota.
- The workflow saves `discovered_streams.json`, `ranked_candidates.json`, and `moments_review_queue.json` as artifacts. The review queue includes discovered public candidates even when reuse permission is unknown, but every such item is marked HOLD and `production_eligible: false`; this makes research visible without treating public footage as reusable. Candidates are ranked using view velocity (40%), engagement rate (30%), comments per 1,000 views (20%), and freshness (10%). This is a video-level screening score, not proof of an exact standout timestamp.
- You must review candidate videos and confirm clip reuse rights before supplying footage to the editor. A human editor must identify exact in/out timecodes, verify the signed agreement covers the source and intended use, and approve the moment. No timestamp or clip is auto-approved.

## AI-assisted highlight detection (new)
- `src/analyze_authorized_clips.py` runs only on local media that passes the written-permission manifest checks.
- The detector uses the CPU-friendly `faster-whisper tiny.en` speech model, time-aligned transcript segments, reaction-language cues, and short-window audio energy to rank candidate moments.
- The highest-scoring candidate is selected by `src/prepare_auto_moment.py`; its transcript excerpt, reaction cues, and score are passed into the narration and editing metadata.
- The detector is an AI triage assistant, not a reliable visual humour-understanding model. It can miss visual jokes, sarcasm, language nuance, and context. It never marks a clip funny or editor-approved automatically.
- Every selected candidate remains subject to a human context check before publishing. Public channel discovery and a creator watchlist do not grant permission to reuse footage.
- The creator watchlist defaults every third-party creator's reuse permission to `unknown`; being watched or discovered never implies permission.

## Human approval gate (required before upload)
- AI-selected clips are pending review by default. The upload guard requires editor approval and a non-empty approval ID for the exact selected candidate; creator permission alone is not editorial approval.
- The preparation script prints a SHA-256 candidate ID tied to the exact source file bytes, selected timecodes, and permission agreement reference.
- The daily workflow artifact includes `output/review/moment_candidate.json`, `output/review/clip_preview.mp4`, and `output/latest_live_scan.json`. Watch the preview and check its surrounding context before approval. The last file records the exact scanner run ID used to create that candidate.
- To approve and upload the exact reviewed candidate, open Actions → **Pixelvice Approve Reviewed Candidate** → Run workflow. Enter the 64-character candidate ID from `moment_candidate.json` and the numeric `run_id` from `latest_live_scan.json`. Set both review confirmations to true only after you have watched the preview and verified the written permission covers editing, commentary, and monetized YouTube use.
- The approval workflow downloads that exact scan artifact, recreates the candidate, verifies its fingerprint, records your GitHub account and UTC approval time, and uploads the approved Short as **private**. It does not use a newer scan or publish publicly. If the artifact has expired or the fingerprint differs, the workflow stops without uploading.
- If footage, timecodes, or the agreement reference changes, the ID changes and must be reviewed again.

## Add an editor-reviewed moment
1. Add a short vertical or landscape source clip to `assets/stream_moments/`.
2. Add its path and rights details to `assets/stream_moments/manifest.json`, using `manifest.example.json`.
3. Add a story entry to `moments.json`, using `moments.example.json`.
4. Write your own context, what happened, why viewers reacted, and a concise title. Do not present rumours as confirmed facts.
5. Run **Actions → Pixelvice Daily Short → Run workflow**. The generated MP4 and preflight report are saved as an Actions artifact.

A clip is eligible only when `permission_confirmed` and `permission_scope_checked` are exactly `true`, the manifest contains a source and licence/permission description, the permitted uses include editing, commentary and monetized YouTube use, YouTube is listed as a platform, and valid `clip_start_seconds` / `clip_end_seconds` are supplied. The renderer uses only that reviewed source window; it no longer seeks to arbitrary offsets. If no approved clips are available, the system uses original motion graphics and marks the preflight as waiting for authorized clips; it does not pretend those graphics are real livestream footage.

## Moment story format
`moments.json` is an editor-curated queue, not an automatic scraper of other people's streams. It can include GTA 6 and any other game or livestream category, with funny, impressive, surprising, tense, or serious moments. Set `game`, `creator_name`, and `moment_type` for each entry. The source URL is for attribution/context and does not itself prove reuse rights.

## Schedule and YouTube
- Daily discovery schedule: 13:00 UTC (18:30 India Standard Time).
- Manual run: Actions → Pixelvice Daily Short → Run workflow.
- Upload uses the official YouTube Data API when OAuth secrets are configured.
- Upload defaults to **private**. Change repository variable `PUBLISH_MODE` to `public` only after reviewing the generated video.
- Daily hands-off approval is available only as an explicit owner opt-in: add repository variable `AUTO_APPROVE_AUTHORIZED_MOMENTS=true`. This allows the daily workflow to approve the exact AI-selected candidate only after its feed manifest passes the permission-scope checks. It skips the per-candidate human context review, so use it only if you accept that trade-off and have verified the creator agreement. Leave it unset/false to keep manual review. Upload remains private by default.
- The built-in renderer is FFmpeg/Pillow with generated narration and original sound design. No Muse API/app connector is present in this repository; Muse cannot be claimed as automatically connected until a supported Muse integration endpoint or automation interface is supplied and tested.

Repository secrets:
- `YOUTUBE_CLIENT_ID`
- `YOUTUBE_CLIENT_SECRET`
- `YOUTUBE_REFRESH_TOKEN`

Never put credentials in code or chat.

## Current limitations
- YouTube public livestream discovery is implemented as a metadata-only workflow. It needs a YouTube Data API key (`YOUTUBE_DATA_API_KEY`) and the configured creator watchlist/keywords. It does not download videos or automatically decide which moment is funny/viral.
- Twitch discovery and automatic VOD timestamp extraction are not implemented. YouTube video-level ranking and a human timestamp-review queue are implemented.
- It does not have blanket rights to any streamer footage. An authorized clip and an editor-reviewed moment entry are required.
- GitHub Actions is scheduled cloud automation, not a 24/7 server. Runs can be delayed or limited.
- No view count or viral result is guaranteed.

## Frequent authorized live-feed scanning
- `.github/workflows/authorized-live-scanner.yml` checks creator-provided live ingest feeds every 15 minutes.
- The scanner uses the GitHub Actions secret `AUTHORIZED_STREAM_SOURCES_JSON`. It must contain a JSON array of creator-provided HTTPS/RTMPS feed URLs plus explicit written-permission scope, agreement reference, allowed uses, and YouTube platform authorization. Feed URLs stay in the secret and are not committed to the repository. If the secret is absent, the scanner records an empty scan successfully and skips analysis rather than repeatedly failing.
- Example secret value (replace placeholders with the creator/rightsholder's actual direct feed endpoint and agreement reference):
```json
[
  {
    "creator_name": "Creator name",
    "stream_url": "https://creator-provided.example/live/index.m3u8",
    "agreement_reference": "PRIVATE-AGREEMENT-REFERENCE",
    "license": "Written permission to record, edit, comment on, and monetize on YouTube",
    "permission_confirmed": true,
    "permission_scope_checked": true,
    "permitted_uses": ["editing", "commentary", "monetized_youtube"],
    "platforms": ["YouTube"],
    "attribution_required": true,
    "attribution_text": "Creator-approved credit wording"
  }
]
```
- It captures up to 90 seconds from at most five feeds per run, every 15 minutes, then scans approved capture files for high-energy 2-second windows. Captured media and candidate timestamps are stored as a one-day Actions artifact.
- This uses direct feeds supplied by the rightsholder. A YouTube watch URL, Twitch channel URL, or public stream page is not a direct ingest feed; the creator must supply an authorized feed/recording endpoint. The workflow does not scrape platform pages or bypass download controls.
- The AI detector ranks authorized candidate moments using speech transcription, reaction-language cues, and audio energy. The daily workflow downloads the latest scan artifact, selects the highest AI-scored window, prepares transcript-aware narration, renders a 45–60 second vertical Short with rapid cuts/zoom/captions/original SFX, and runs the media/permission preflight. It does not claim the candidate is funny.
- The daily workflow checks the latest successful scan artifact first. If no permission-checked gameplay clip exists, it skips rendering and upload rather than creating a graphics-only placeholder. If an authorized clip exists, it renders the Short and uploads as **private** by default when OAuth secrets are configured. Public publishing requires setting `PUBLISH_MODE=public`; review output and platform compliance first.

## Render smoke test (new)
- Run **Actions → Pixelvice Render Smoke Test → Run workflow** to test the complete editor without requiring a creator feed or YouTube credentials.
- This workflow renders an original graphics-only demonstration, then verifies that the MP4 is non-empty, contains both video and audio streams, and is 45–65 seconds long. Upload is forcibly disabled.
- The smoke-test artifact is a renderer validation sample, not a gameplay highlight. It does not count as the daily creator-moment upload and must not be presented as real streamer footage.

## Setup readiness audit (new)
- Run **Actions → Pixelvice Setup Readiness Check → Run workflow** to check whether the discovery key, all three YouTube OAuth secrets, and the authorized-feed secret are present.
- The workflow reports only CONFIGURED/MISSING and basic JSON structure counts; it never prints secret values. A configured feed still needs to be reachable and genuinely covered by written permission.
