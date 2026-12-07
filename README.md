# Pixelvice Autopilot — International Gaming Moments

A phone-friendly, GitHub Actions-based editor for short international livestream stories across GTA 6 and other games: funny stream moments, surprising live reactions, tense plays, skilled plays, and serious gaming discussions from creators around the world.

## Editorial format
- Vertical 1080x1920, approximately 45–60 seconds.
- Natural US English narration (default voice: en-US-GuyNeural); narration is high-pass filtered, compressed and loudness-normalized, with original SFX automatically ducked beneath speech.
- 32 editorial beats (a cut about every 1.4 s), with alternating punch-in/punch-out camera moves, a big hook overlay on scene 1, bigger bold captions, reframing, animated 180 ms HUD entrances, colour treatment, and original generated whoosh/impact sound design.
- A story-led sequence: hook → streamer/context → what happened → reaction → why viewers cared → audience question. On-screen caption chunks are taken from the actual narration script and distributed in order across the 32 scenes, rather than showing unrelated placeholder sentences.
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

## Automatic creator and viral-video research (updated)
- **Actions → Discover Stream Moments → Run workflow** searches the ten configured creator channels using the YouTube Data API, checks live streams and recent high-view uploads, and ranks discovered videos using views-per-hour, engagement, comments and freshness.
- The workflow now also exports `output/creator_leaderboard.json`: a top-ten leaderboard of the configured creators, based on the public response signals found during that scan. It includes video links and aggregate metrics.
- This is a ranking of the configured watchlist, not a definitive worldwide top-ten list. The result depends on the channels, API quota, and videos returned by YouTube.
- **Important technical boundary:** YouTube Data API metadata does not contain the video frames/audio needed to detect exact funny timestamps or export gameplay clips. This workflow therefore produces a ranked research queue and video links, not extracted MP4 clips. It does not download or rip public YouTube videos.
- The editor/render pipeline can apply colour treatment, rapid cuts, captions, zooms, transitions and sound design to media that is legitimately available to the project. The discovery workflow cannot manufacture access to a creator's footage.
- All discovered third-party videos remain research-only. No clip is approved or uploaded automatically; YouTube publishing remains private by default and requires the separate approval/publishing path.

## Livestream discovery (new)
- `src/discover_streams.py` searches public YouTube live streams for the configured keywords and any enabled creator channels.
- The configured starter watchlist contains ten international gaming creators. Discovery resolves each enabled `@handle` to its exact YouTube channel ID, then runs separate channel-scoped searches for current live streams and high-view videos published in the last 30 days. It no longer relies on one broad search string that can mix unrelated creators. The discovery plan is capped at ten creators and ten results per search; the default is five results for each live/recent search. Edit `creators.json` to enable or disable creators and update the watchlist.
- Add the GitHub Actions secret `YOUTUBE_DATA_API_KEY`, then run **Actions → Discover Stream Moments → Run workflow**. It runs once daily (13:00 UTC) or manually. Pushes do not trigger discovery, so ordinary code commits do not burn YouTube search quota.
- The workflow saves `discovered_streams.json`, `ranked_candidates.json`, and `moments_review_queue.json` as artifacts. The review queue includes discovered public candidates even when reuse permission is unknown, but every such item is marked HOLD and `production_eligible: false`; this makes research visible without treating public footage as reusable. Candidates are ranked using view velocity (40%), engagement rate (30%), comments per 1,000 views (20%), and freshness (10%). This is a video-level screening score, not proof of an exact standout timestamp.
- You must review candidate videos and confirm clip reuse rights before supplying footage to the editor. A human editor must identify exact in/out timecodes, verify the signed agreement covers the source and intended use, and approve the moment. No timestamp or clip is auto-approved.

## AI-assisted highlight detection (new)
- `src/analyze_authorized_clips.py` runs only on local media that passes the written-permission manifest checks.
- The detector uses the CPU-friendly `faster-whisper tiny.en` speech model, time-aligned transcript segments, reaction-language cues, and short-window audio energy to rank candidate moments.
- The highest-scoring candidate is selected by `src/prepare_auto_moment.py`; its transcript excerpt, reaction cues, and score are passed into the narration and editing metadata.
- The detector is an AI triage assistant, not a reliable visual humour-understanding model. It can miss visual jokes, sarcasm, language nuance, and context. It never labels a clip as confirmed funny. Automatic publishing approval is a separate owner opt-in policy and does not mean a human reviewed the joke/context.
- The daily authorized-feed workflow now applies the owner-enabled automatic policy by default at the user's request, but only to clips whose manifest passes every permission-scope check. The detector still does not certify humour or context. Public channel discovery and a creator watchlist do not grant permission to reuse footage.
- The creator watchlist defaults every third-party creator's reuse permission to `unknown`; being watched or discovered never implies permission.

## Approval and publishing modes
- By default, AI-selected clips remain pending human review. The upload guard requires approval for the exact candidate and its SHA-256 ID, tied to source bytes, selected timecodes, and agreement reference.
- For human approval, open Actions → **Pixelvice Approve Reviewed Candidate** → Run workflow. Enter the candidate ID and scanner run ID from the review artifact. Confirm both review checkboxes only after watching the preview and checking the written permission scope. This uploads privately.
- Daily hands-off mode is enabled in the workflow by default at the user's request. Set repository variable `AUTO_APPROVE_AUTHORIZED_MOMENTS=false` to restore mandatory per-candidate human review. Automatic approval is still limited to feed entries whose manifest confirms editing, commentary, monetized YouTube use, YouTube platform, licence and agreement reference. It does **not** claim that a person watched the clip or confirmed it is funny.
- The daily workflow chooses the newest retained successful scanner artifact that actually contains permission-scoped gameplay. A newer empty scan will not hide an earlier usable capture.
- Upload defaults to **private**. The first real output must be inspected before changing `PUBLISH_MODE` to public.
- If footage, timecodes, or the agreement reference changes, the candidate ID changes and the approval must be recreated.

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
- Daily hands-off approval is enabled by default in the workflow per the user's instruction. Set `AUTO_APPROVE_AUTHORIZED_MOMENTS=false` to require manual review. It only approves candidates from permission-checked authorized feeds, skips per-candidate human context review, and does not mean the clip was confirmed funny. Upload remains private by default.
- The built-in renderer is FFmpeg/Pillow with generated narration and original sound design. No Muse API/app connector is present in this repository; Muse cannot be claimed as automatically connected until a supported Muse integration endpoint or automation interface is supplied and tested.

Repository secrets:
- `YOUTUBE_CLIENT_ID`
- `YOUTUBE_CLIENT_SECRET`
- `YOUTUBE_REFRESH_TOKEN`
- `AUTHORIZED_STREAM_SOURCES_JSON` (private creator-provided HTTPS/RTMPS feed endpoints plus permission-scope metadata)

Never put credentials or private feed URLs in code or chat.


## Phase 4 publishing reliability (in progress)
- YouTube uploads use resumable 8 MiB chunks and retry transient HTTP 429/500/502/503/504 errors with bounded backoff.
- After YouTube returns a video ID, the pipeline verifies the video exists, the title matches generated metadata, the privacy setting matches `PUBLISH_MODE`, and YouTube reports an accepted upload state.
- Only a verified upload produces `output/upload_receipt.json`. The receipt records the video ID, title, privacy/upload status, content fingerprint, verification time, and render size.
- The daily workflow persists verified content fingerprints in `state/published_moments.json`. A repeated candidate fingerprint is skipped rather than uploaded again. The workflow commits this state only after the pipeline succeeds.
- Each daily run writes a GitHub Actions summary showing render preflight, authorized footage count, upload verification, video ID, privacy state, and duplicate-prevention status.
- Uploads remain private by default. A render or synthetic CI smoke test is not evidence that a real authorized creator clip was uploaded.
- Real ingestion still needs creator-provided HTTPS/RTMPS direct feed endpoints in the private `AUTHORIZED_STREAM_SOURCES_JSON` repository secret. Permission is recorded in the manifest; a public channel/watch URL is not a direct feed endpoint.
- The publishing pipeline now checks both the persistent GitHub state file and recent YouTube channel uploads for the fingerprint marker, protecting against a retry after an upload succeeded but a state commit failed.
- The daily and manual-approval workflows share one publishing concurrency group, so two workflows cannot race to publish the same candidate.
- GitHub artifact downloads strip the API bearer token when following a redirect to an external signed-download host; unit tests cover cross-host and same-host redirects.
- Verified on 2026-12-07: 129 unit tests passed; local render of a 45.00-second 1080x1920/25fps MP4 with audio+video passed the 32-scene smoke test; the daily workflow completed successfully and skipped publishing safely because no creator-authorized feed was configured.
- Phase 4's code and CI checks are passing, but real creator-feed ingestion and a verified private YouTube upload remain blocked until `AUTHORIZED_STREAM_SOURCES_JSON` contains the creator-provided direct feed endpoints and permission metadata.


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
- It captures up to 90 seconds from at most ten feeds per run, every 15 minutes, then scans approved capture files for high-energy 2-second windows. Captured media and candidate timestamps are stored as a one-day Actions artifact.
- This uses direct feeds supplied by the rightsholder. A YouTube watch URL, Twitch channel URL, or public stream page is not a direct ingest feed; the creator must supply an authorized feed/recording endpoint. The workflow does not scrape platform pages or bypass download controls.
- The AI detector now scores **every two-second window** after one transcript pass, combining time-aligned reaction-language cues with audio energy. It ranks by the combined score (not loudness alone) and suppresses adjacent overlapping picks before saving the best review candidates. Tests cover reaction phrases outranking noise-only peaks, overlap suppression, transcript time alignment, and the rule that AI never confirms a moment is funny.
- The daily workflow downloads the latest scan artifact, selects the highest AI-scored window, prepares transcript-aware narration, renders a 45–60 second vertical Short with rapid cuts/zoom/captions/original SFX, and runs the media/permission preflight. It does not claim the candidate is funny.
- The daily workflow checks the latest successful scan artifact first. If no permission-checked gameplay clip exists, it skips rendering and upload rather than creating a graphics-only placeholder. If an authorized clip exists, it renders the Short and uploads as **private** by default when OAuth secrets are configured. Public publishing requires setting `PUBLISH_MODE=public`; review output and platform compliance first.

## Phase 3 render-quality gates
- CI now performs a real FFmpeg render smoke test (not just mocked unit tests): it creates a temporary 45-second test voice track, renders a 32-scene vertical MP4, and verifies the resulting audio/video streams, dimensions, frame rate, duration, and timeline.
- Authorized gameplay files are probed with FFprobe before editing; sources without a video stream, missing files, invalid time ranges, or clip end timecodes beyond the real media duration are rejected.
- The exported edit timeline records only the source filename plus creator/agreement references, not a machine-specific absolute filesystem path.
- Final MP4 preflight verifies both audio and video streams, 1080x1920 dimensions, 25 FPS, a valid audio sample rate/channel count, a 45–60 second duration, and audio coverage across the video. Narration is normalized to a consistent target loudness; generated transition/impact effects are sidechain-ducked while speech is active to protect intelligibility.
- The measured gameplay-scene percentage is written to the render reports rather than assuming a fixed percentage.

## Editable render timeline (new)
- Every 45–60 second render now exports `output/edit_timeline.json` alongside the MP4, script, metadata and preflight report.
- The timeline records all 32 scenes with start/end timecodes, headline/caption text, visual type, motion treatment, hook flag, and exact source in/out timecodes for permission-approved gameplay shots. When a narration script is available, caption text is split into balanced sequential chunks so the displayed words follow the spoken script scene by scene.
- The renderer alternates four punch camera moves (left/right punch-in and punch-out, up to ~1.14x) so adjacent shots do not all feel like the same static crop. Gameplay HUD captions fade and slide into place over 180 ms; motion and caption treatment are recorded per scene in the editable timeline.
- Preflight checks that all 32 scenes are present, sequentially numbered, do not overlap, use a supported camera-motion preset and known visual type, that scene 1 is the hook and no other scene is, and cover the full rendered duration. Gameplay visual types must have a source filename; original graphic scenes must not reference footage. Every gameplay scene must carry valid source in/out timecodes and an agreement reference. It also checks the declared gameplay-scene count and rejects local absolute paths in the exported timeline. A broken or incomplete timeline blocks a PASS result.
- Gameplay is used for 28 of the 32 beats when authorized footage exists; the intro/setup and closing beats remain original graphic cards. No unauthorized source is inserted.

## Render smoke test (new)
- Run **Actions → Pixelvice Render Smoke Test → Run workflow** to test the complete editor without requiring a creator feed or YouTube credentials.
- This workflow generates a synthetic test-pattern gameplay source (not a creator clip), renders it with the 28-scene gameplay HUD plus four original graphic cards, narration-aligned captions and ducked audio, then verifies the MP4 streams, dimensions, frame rate, duration, 32-scene timeline, gameplay source traceability and caption word order. Upload is forcibly disabled.
- The smoke-test artifact is a renderer validation sample using synthetic footage, not a real gameplay highlight. It does not count as the daily creator-moment upload and must not be presented as real streamer footage.

## Setup readiness audit (new)
- Run **Actions → Pixelvice Setup Readiness Check → Run workflow** to check whether the discovery key, all three YouTube OAuth secrets, and the authorized-feed secret are present.
- The workflow reports only CONFIGURED/MISSING and basic JSON structure counts; it never prints secret values. A configured feed still needs to be reachable and genuinely covered by written permission.


## Full creator-video scan (new)
- Manual workflow: **Actions → Scan Creator-Provided Full Videos → Run workflow**.
- This accepts only creator-supplied **direct HTTPS media-file URLs**. It does not download from public YouTube/Twitch watch-page URLs, scrape platform pages, bypass DRM, or evade download restrictions.
- Add the repository Actions secret `AUTHORIZED_VIDEO_SOURCES_JSON`. It must be a JSON array of source records with `video_url`, `creator_name`, `permission_confirmed: true`, `permission_scope_checked: true`, `agreement_reference`, `license`, `permitted_uses` containing `editing`, `commentary`, `monetized_youtube`, and `platforms` containing `YouTube`. Never put signed/private URLs in code or chat.
- The workflow downloads the full creator-supplied video (up to 2 GB per source), scans audio/transcript cues, then exports up to five separate 60- or 90-second candidate MP4s as a downloadable Actions artifact.
- AI ranks reaction-language and audio-energy signals; it cannot reliably understand visual humour. Watch the exported candidates and check context before using them. This workflow does not publish automatically.
- If a creator only shared a YouTube watch-page URL and has not provided a direct download/file, ask them to provide the media file or an authorized direct download link. Do not use third-party downloaders.


## User-supplied short-excerpt review mode (new)
- Run **Actions → Scan User-Supplied Short Clips → Run workflow**.
- This mode does not fetch or download third-party videos. Supply a short clip file yourself in `assets/user_clips/`; each input file must be 60 seconds or shorter. The default exported excerpt is 30 seconds; 60 seconds is the maximum.
- Copy `assets/user_clips/manifest.example.json` to `assets/user_clips/manifest.json`, then set each entry's `file`, `creator_name`, `source_url`, and `transformative_use: true`. This flag records your editorial intention only; it is not proof of fair use, permission, or platform compliance.
- The workflow ranks audio/transcript signals and exports up to five review MP4s. Each has visible creator attribution, a sidecar review record, `human_review_required: true`, and `editor_approved: false`. It does not upload or publish anything.
- Important: this repository has been public in the past. **Do not commit creator clips or private media to a public repository.** Make the repository private before adding any video file, or use only footage that is already safe to make public. The manifest example contains no actual video.
- A YouTube watch-page URL is attribution/context only; it is not downloaded. To provide input, attach the actual short MP4/MOV/WebM file in a private repository under `assets/user_clips/`. Do not use third-party downloaders or attempt to bypass platform download controls.
- The daily uploader's automatic approval default is now `false`. Existing approval workflow is separate and must be run manually; the uploader defaults to `private`. The new short-excerpt scan workflow itself never calls the uploader.

