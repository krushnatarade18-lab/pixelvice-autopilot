# PIXELVICE ULTRA MAX — Output Profile

Official target profile for the PixelVice daily Short, set by Krishna on
9 Dec 2026. This document is the single source of truth for the output
format. It overrides the earlier output format (25 fps, 45–60 s from
narration length, 1080p render from a 720p download).

## Final output

- **60 seconds** (target; see "Shorter sources" below)
- **Vertical 9:16, 1080 x 1920, 60 FPS**
- Premium gaming documentary aesthetic

## Required features

- Word-by-word kinetic captions
- Professional color grading
- Speed ramp and smooth slow motion
- Cinematic transitions
- Multi-layer sound design
- AI audio synchronization
- Automatic final quality inspection
- Custom animations and motion graphics
- Professional sound mixing
- Original commentary and storytelling
- Automatic rendering and quality checks

## Quality reconciliation (Krishna's "4K" demand)

- **Download** at the best quality the creator uploaded (up to 4K when
  the source has it, no 720p cap, no fake upscale).
- **Final render** at 1080x1920, 60 fps. A 4K source downscaled to 1080
  stays sharp. A 720p source is **never upscaled** to fake quality: it
  renders at its native resolution (e.g. 720x1280), never stretched to
  1080x1920.

## Shorter sources

Target is 60 s. The moment window is up to 60 s of contiguous footage
(minimum 25 s). A source shorter than 60 s renders at its full window
length — footage is **never looped** to fill 60 s. Each part of the
source is shown exactly once.

## Content rules (from the 9 Dec 2026 failure)

- Only GTA 6 gameplay: the candidate's own title/description must show
  GTA 6. Music, dance, IRL, vlogs, trailers and meme songs are rejected,
  even when they mention GTA. If no candidate passes, the run reports
  "no GTA 6 moment today" and uploads nothing.
- Honest narration: the script describes only what the moment analysis
  and transcript actually show. No unconditional GTA claims. A transcript
  that is song lyrics or unintelligible rejects the candidate.
- Word-by-word captions are timed from Whisper word timestamps of the
  narration audio (AI audio synchronization). No mid-word or mid-phrase
  fragments.
- QC is a hard gate: relevance, no-repeat footage, honest narration,
  word-caption coverage, 60 fps, 1080x1920 (or native when the source is
  smaller), 25–60 s duration, non-black, non-silent. A QC failure means
  no upload.

## Runner feasibility (FFmpeg + Python only)

No Kdenlive, Skia, KittenTTS or RIFE on the GitHub runner. Everything is
done with FFmpeg filters + Pillow:

- Word-by-word captions: Whisper word timestamps on the narration audio,
  burned in with `drawtext` enable windows.
- Color grading: `eq` (contrast/saturation/gamma) + `unsharp` + a mild
  `vignette`.
- Speed ramp: one slow-motion beat (the moment peak) via `setpts` +
  `minterpolate` for smooth slow motion, with a plain-`setpts` fallback.
- Cinematic transitions: `xfade` (video) + `acrossfade` (audio) chain,
  0.25 s cross-dissolves, adaptive when the window is short.
- Multi-layer sound: narration + game audio + procedural SFX bed, mixed
  with `loudnorm`, sidechain compression and a limiter.
- Custom motion graphics: Pillow HUD cards + `zoompan` punch zooms.

## Render time (honest measurement)

60 fps roughly doubles the frame count versus 25 fps, and the xfade
assembly plus the caption burn-in are extra full re-encodes. Measure the
real render time on the CPU-only runner in the local test and record it
here — do not silently drop to 30 fps. If 60 fps is too slow, that is a
decision for Krishna, not a quiet downgrade.
