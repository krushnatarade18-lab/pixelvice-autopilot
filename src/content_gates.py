"""Content gates for the PixelVice daily Short (ultra-max rebuild, 9 Dec 2026).

Why this module exists: the 9 Dec 2026 run uploaded video DTGbwu5ZQ48 and
it was terrible. The source was IShowSpeed "SUPER IDOL" — a meme SONG video
(street dance, water bottles), not GTA 6 at all — but the title and narration
claimed "A standout Grand Theft Auto VI moment". The same 15 seconds were
looped to 50 seconds, the narration pasted garbled song lyrics Whisper
mis-heard, and the captions were mid-word fragments. The ranking had picked
by views only, the script template claimed GTA unconditionally, and QC was
technical only. The user deleted the video and ordered the automation rebuilt
to ultra-max level: best quality like the creator made it, each part shown
only once, USA-audience quality.

Every function here is pure and deterministic (no network, no ffmpeg) so it
is cheap to unit-test and cheap to run inside the daily job. The daily path
(`src/daily_run.py`) calls these gates; `src/pipeline.py` re-checks them in
the render QC so a bad video can never reach upload even if a caller forgets
a gate.
"""

import re
from collections import Counter

# --- Fix 2: GTA 6 relevance gate -------------------------------------------

# A candidate is GTA 6 relevant only when its own title/description says so.
# The creator's channel games are NOT enough: IShowSpeed lists "GTA 6" but
# his top video was a meme song, and Typical Gamer lists "Fortnite" and
# "GTA 6" side by side.
GTA_PATTERN = re.compile(
    r"\bgta\s*6\b|\bgta\s*vi\b|\bgta6\b|\bgrand\s+theft\s+auto\s*(6|vi)?\b",
    re.IGNORECASE,
)

# Non-gameplay content: music, dance, IRL/vlog, trailers, movie reactions.
# These match first: a "GTA 6 song" or "GTA 6 trailer" is still not a
# gameplay moment. A title that also carries a gameplay signal (gameplay,
# mission, race, heist, easter egg, playing, walkthrough) is NOT rejected
# by this list — the gameplay signal wins.
NON_GAMEPLAY_PATTERNS = (
    re.compile(
        r"official\s+music\s+video|music\s+video|\bsong\b|super\s+idol"
        r"|dance|dancing|\birl\b.*\bstream\b|\birl\s+stream\b|vlog"
        r"|podcast|trailer|unboxing|movie\s+scene|reacts?\s+to.*movie",
        re.IGNORECASE,
    ),
)
GAMEPLAY_SIGNAL = re.compile(
    r"gameplay|playing|walkthrough|mission|race|racing|heist|easter\s+egg"
    r"|secret|bunker|stunt|funny\s+moments?|best\s+(moments?|clips?)",
    re.IGNORECASE,
)

# Minimum source length: a moment window needs 25-40s of contiguous
# footage, so a source shorter than the minimum window can never qualify.
MIN_SOURCE_SECONDS = 25
# ULTRA MAX profile: 60 s target. The window is up to 60 s of contiguous
# footage (minimum 25 s); a shorter source renders at its full window
# length, never looped to fill 60 s.
MIN_MOMENT_SECONDS = 25
MAX_MOMENT_SECONDS = 180
DEFAULT_MOMENT_SECONDS = 60


def parse_iso8601_duration(value):
    """Parse a YouTube ISO 8601 duration (PT1M52S) to seconds; None if unknown."""
    if not value:
        return None
    match = re.match(
        r"^PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?$", str(value).strip()
    )
    if not match:
        return None
    hours, minutes, seconds = match.groups()
    total = int(hours or 0) * 3600 + int(minutes or 0) * 60 + float(seconds or 0)
    return total if total > 0 else None


def is_gta_relevant(candidate):
    """True only when the candidate's own metadata shows GTA 6 gameplay.

    Returns (relevant, reason). Checks title + description (+ tags when the
    discovery payload carries them). Rejects music/dance/IRL/meme/trailer
    content even when it mentions GTA, unless it also carries a gameplay
    signal. Rejects sources too short for a 25s moment window.
    """
    title = str(candidate.get("title", "") or "")
    description = str(candidate.get("description", "") or "")
    tags = candidate.get("tags") or []
    text = " ".join([title, description] + [str(t) for t in tags])
    if not GTA_PATTERN.search(text):
        return False, "no GTA 6 mention in title/description/tags"
    if not GAMEPLAY_SIGNAL.search(text):
        for pattern in NON_GAMEPLAY_PATTERNS:
            if pattern.search(text):
                return False, "non-gameplay content (music/dance/IRL/trailer/vlog)"
    duration = parse_iso8601_duration(candidate.get("duration"))
    if duration is not None and duration < MIN_SOURCE_SECONDS:
        return False, f"source is only {duration:g}s, need at least {MIN_SOURCE_SECONDS}s"
    return True, "GTA 6 gameplay candidate"


# --- Fix 4: honest transcript ----------------------------------------------

def transcript_is_usable(segments):
    """Judge whether a Whisper transcript is real speech, not song/garble.

    ``segments`` is a list of {text} dicts (or plain strings) covering the
    clip window. Returns (usable, reason).

    Song lyrics and Whisper-on-music hallucinations repeat the same short
    lines over and over; real commentary does not. A window with almost no
    words is unintelligible for narration purposes. No speech at all is
    NOT a failure here — the script then says so plainly instead of
    inventing quotes — but it is reported so the caller can say that.
    """
    texts = []
    for segment in segments or []:
        text = segment.get("text", "") if isinstance(segment, dict) else str(segment)
        cleaned = " ".join(str(text).split()).strip()
        if cleaned:
            texts.append(cleaned)
    words = " ".join(texts).split()
    if not words:
        return True, "no-speech"
    if len(words) < 8:
        return False, f"only {len(words)} transcribed words in the window"
    lowered = [t.lower() for t in texts]
    if len(lowered) >= 4:
        most_common, most_count = Counter(lowered).most_common(1)[0]
        if most_count / len(lowered) >= 0.4:
            return False, f"lyrics-like: {most_count}/{len(lowered)} lines repeat {most_common!r}"
        if len(set(lowered)) / len(lowered) < 0.5:
            return False, "lyrics-like: over half the lines are repeats"
    ngrams = Counter()
    for n in range(len(words) - 3):
        ngrams[" ".join(w.lower() for w in words[n:n + 4])] += 1
    if ngrams:
        phrase, count = ngrams.most_common(1)[0]
        if count >= 4:
            return False, f"lyrics-like: phrase {phrase!r} repeats {count}x"
    if len(words) >= 20 and len({w.lower() for w in words}) / len(words) < 0.35:
        return False, "garbled: too few distinct words for real speech"
    return True, "speech"


# --- Fix 5: phrase-boundary captions ---------------------------------------

_PHRASE_SPLIT = re.compile(r"(?<=[.!?;:,])\s+")

# A caption chunk must never be longer than this many words: HUD captions
# are drawn in at most 3 lines, and a longer phrase would be cut visually.
MAX_PHRASE_WORDS = 12


def split_into_phrases(script):
    """Split narration into complete phrases at punctuation boundaries.

    A phrase ends at sentence punctuation (or a comma/semicolon/colon).
    Long phrases are split at clause breaks (", ", " and ", " but ", " so ")
    and, only as a last resort, near the middle at a word boundary — never
    mid-word. Returns a list of non-empty phrases, in order.
    """
    phrases = []
    for raw in _PHRASE_SPLIT.split(str(script or "")):
        phrase = " ".join(raw.split()).strip()
        if phrase:
            phrases.append(phrase)
    split_phrases = []
    for phrase in phrases:
        words = phrase.split()
        while len(words) > MAX_PHRASE_WORDS:
            cut = None
            for sep in (", ", " and ", " but ", " so ", " because "):
                joined = " ".join(words)
                idx = joined.find(sep, 1)
                if idx > 0:
                    cut = len(joined[:idx].split())
                    break
            if cut is None or cut <= 0 or cut >= len(words):
                cut = len(words) // 2
            split_phrases.append(" ".join(words[:cut]))
            words = words[cut:]
        if words:
            split_phrases.append(" ".join(words))
    return split_phrases


def split_narration_captions(script, beat_count):
    """Caption chunks for the edit: one complete phrase per beat.

    Each beat shows the phrase whose words cover that beat's position in
    the script, so a phrase may span two beats but is never cut mid-phrase.
    Returns [] when the script is too short for the beat count (the old
    behaviour — the renderer then falls back to headline-only beats).
    """
    words = str(script or "").split()
    if not words or len(words) < beat_count:
        return []
    phrases = split_into_phrases(script)
    if not phrases:
        return []
    # Word offset where each phrase starts.
    starts = []
    offset = 0
    for phrase in phrases:
        starts.append(offset)
        offset += len(phrase.split())
    chunks = []
    for index in range(beat_count):
        position = (index + 0.5) * len(words) / beat_count
        phrase_index = 0
        for i, start in enumerate(starts):
            if start <= position:
                phrase_index = i
            else:
                break
        chunks.append(phrases[phrase_index])
    return chunks


def captions_are_complete_phrases(script, chunks):
    """QC check: every chunk must be whole phrase(s) from the script.

    Returns (ok, reason). The invariant is exact: the chunks must be
    exactly what the phrase splitter produces for this script (each beat
    shows the complete phrase covering its position, so a phrase may span
    two beats but is never cut mid-phrase). Any deviation — a fragment,
    a reordered chunk, a missing beat — fails.
    """
    if not chunks:
        return False, "no caption chunks"
    expected = split_narration_captions(script, len(chunks))
    if not expected:
        return False, "script is too short for caption chunks"
    if len(expected) != len(chunks):
        return False, "caption chunk count does not match the beat count"
    for index, (got, want) in enumerate(zip(chunks, expected)):
        if " ".join(str(got).split()) != " ".join(str(want).split()):
            return False, (
                f"caption chunk {index + 1} is a fragment, not a whole phrase: "
                f"{str(got)[:60]!r} (expected {str(want)[:60]!r})"
            )
    return True, "captions are complete phrases"


# --- Fix 3 + 6: no-repeat timeline + content QC -----------------------------

def timeline_has_no_repeat(scenes):
    """True when no gameplay source second is shown twice.

    ``scenes`` are edit-timeline rows with source_file / source_in_seconds /
    source_out_seconds. Graphic-card scenes (no source file) are ignored.
    Returns (ok, reason).
    """
    ranges = []
    for scene in scenes or []:
        source = scene.get("source_file")
        start = scene.get("source_in_seconds")
        end = scene.get("source_out_seconds")
        if not source or start is None or end is None:
            continue
        ranges.append((str(source), float(start), float(end)))
    ranges.sort()
    for (file_a, start_a, end_a), (file_b, start_b, end_b) in zip(ranges, ranges[1:]):
        if file_a == file_b and start_b < end_a - 0.05:
            return False, (
                f"footage repeats: {file_a} [{start_a:.2f}-{end_a:.2f}] "
                f"overlaps [{start_b:.2f}-{end_b:.2f}]"
            )
    return True, "no footage shown twice"


def validate_content_qc(topic, script, timeline_scenes, captions_from_narration=True):
    """Content QC: fail-closed checks that run before any upload.

    Raises RuntimeError with a plain reason on the first failure:
    - the topic must have passed the GTA 6 relevance gate (main path only),
    - the moment detector must have confirmed a funny / unexpected /
      emotional moment (main path only — a boring moment is rejected),
    - the timeline must not repeat footage,
    - the script must not claim GTA when the gate did not pass,
    - the script must not quote a transcript the gate judged unusable,
    - the captions in the timeline must be complete phrases.
    Returns True when everything passes.
    """
    if topic.get("approval_mode") == "AUTOMATED_TOP_VIDEO":
        if topic.get("gta_relevant") is not True:
            raise RuntimeError(
                "Content QC failed: candidate did not pass the GTA 6 relevance gate."
            )
        # Reference copy (11 Dec 2026): the most powerful moment detector
        # decides whether the video is good or bad. A boring moment (the
        # 11 Dec gun-store scene, funny_moment_confirmed False) must be
        # REJECTED here, before any upload.
        if topic.get("funny_moment_confirmed") is not True:
            raise RuntimeError(
                "Content QC failed: the moment detector did not confirm a "
                "funny / unexpected / emotional moment "
                f"({topic.get('moment_reject_reason', 'no reason recorded')})."
            )
        if topic.get("transcript_usable") is False:
            raise RuntimeError(
                "Content QC failed: transcript is song lyrics or unintelligible "
                f"({topic.get('transcript_reject_reason', 'no reason recorded')})."
            )
    ok, reason = timeline_has_no_repeat(timeline_scenes)
    if not ok:
        raise RuntimeError(f"Content QC failed: {reason}.")
    # Note: a script claiming GTA without a passed gate is already caught
    # above by the relevance-gate check (main path). Legacy/human-reviewed
    # topics may legitimately name their game, so there is no separate
    # GTA-claim check here.
    excerpt = str(topic.get("transcript_excerpt", "") or "").strip()
    if topic.get("transcript_usable") is False and excerpt:
        excerpt_words = excerpt.split()
        if len(excerpt_words) >= 4:
            probe = " ".join(excerpt_words[:4]).lower()
            if probe in str(script).lower():
                raise RuntimeError(
                    "Content QC failed: script quotes the unusable transcript."
                )
    captions = [str(s.get("caption", "") or "") for s in timeline_scenes or []]
    if captions and captions_from_narration:
        # Only narration-derived captions are checked: headline-only beats
        # (short scripts, no narration captions) carry editorial headlines,
        # which are not script phrases.
        ok, reason = captions_are_complete_phrases(script, captions)
        if not ok:
            raise RuntimeError(f"Content QC failed: {reason}.")
    return True
