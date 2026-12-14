"""AI-assisted highlight scoring for permission-cleared gaming footage.

Uses speech transcription plus audio-energy peaks and reaction-language cues.
Scores are triage signals, not proof that a clip is funny; final context review
and the existing rights/approval gates remain mandatory.
"""
import os
import re

_WHISPER_MODEL = None
WHISPER_MODEL_NAME = "tiny.en"


def _whisper_download_root():
    """Explicit model cache dir (env override) so CI can cache it.

    Defaults to faster-whisper's own cache when unset, so local behaviour
    is unchanged.
    """
    return os.environ.get("WHISPER_MODEL_DIR") or None


def _decode_audio_16k(path, start=None, duration=None):
    """Decode audio to a 16 kHz mono float32 numpy array (Whisper input).

    faster-whisper 1.2.1 decodes file paths with PyAV's ``av.open(...,
    metadata_errors="ignore")`` — but PyAV 15+ removed that argument, so
    any fresh install (pip resolves ``av>=11`` with no upper bound, i.e.
    av 19) crashes every transcription with
    ``TypeError: open() got an unexpected keyword argument
    'metadata_errors'``. Decoding with ffmpeg and passing the array
    skips PyAV entirely, so transcription works whatever av is installed.
    """
    import subprocess

    import numpy as np

    cmd = ["ffmpeg", "-y", "-v", "error"]
    if start is not None:
        cmd += ["-ss", str(start)]
    if duration is not None:
        cmd += ["-t", str(duration)]
    cmd += ["-i", str(path), "-vn", "-ac", "1", "-ar", "16000",
            "-f", "s16le", "-"]
    result = subprocess.run(cmd, check=True, capture_output=True, timeout=600)
    pcm = np.frombuffer(result.stdout, dtype=np.int16)
    return pcm.astype(np.float32) / 32768.0


def _model_is_cached():
    """True when the tiny.en model files are already in the local cache."""
    from pathlib import Path

    root = _whisper_download_root()
    if root:
        base = Path(root)
        if (base / "model.bin").exists():
            return True
        return any(base.rglob("model.bin"))
    cache = (Path.home() / ".cache" / "huggingface" / "hub"
             / f"models--Systran--faster-whisper-{WHISPER_MODEL_NAME}")
    return any(cache.rglob("model.bin")) if cache.exists() else False


def _ensure_whisper_model():
    """Load (and cache) the Whisper model, without a needless Hub call.

    faster-whisper contacts the HF Hub on every model load even when the
    model is cached — and on 9 Dec 2026 that call hung for ~10 minutes
    through this VM's egress proxy before dying with
    ``httpx2.RemoteProtocolError: Server disconnected without sending a
    response``. When the files are already cached, set HF_HUB_OFFLINE=1
    first so the load is instant and purely local. When they are not
    cached (first run / cache miss) the Hub stays reachable so the
    download still works.
    """
    from faster_whisper import WhisperModel

    global _WHISPER_MODEL
    if _WHISPER_MODEL is None:
        if _model_is_cached():
            os.environ["HF_HUB_OFFLINE"] = "1"
        _WHISPER_MODEL = WhisperModel(
            WHISPER_MODEL_NAME, device="cpu", compute_type="int8",
            download_root=_whisper_download_root())
    return _WHISPER_MODEL


def preload_whisper_model():
    """Download/cache the tiny.en model now, outside the daily pipeline.

    Run 48273781318 showed the model load starting mid-run (HF Hub
    unauthenticated warning); pre-downloading it in a cached workflow
    step means a daily run never waits on a model download while the
    60-minute job clock is running. Returns the loaded model.
    """
    return _ensure_whisper_model()

REACTION_TERMS = {
    "laugh": 2.0, "laughing": 2.0, "lmao": 2.5, "lol": 1.2,
    "haha": 2.5, "hahaha": 2.5,
    "no way": 2.0, "what": 0.4, "oh my": 1.3, "oh my god": 2.0, "bro": 0.7,
    "bruh": 1.8, "that's crazy": 1.8, "are you serious": 1.5,
    "i can't": 1.5, "you got": 0.4, "let's go": 1.2,
    "insane": 1.0, "oh god": 1.0, "help": 0.5,
    # Reference-copy detector (Krishna, 11 Dec 2026 — most important part):
    # laughter, surprise, sad/emotional and unexpected moments are the
    # signals that decide whether a video is good or bad.
    "wow": 1.2, "holy": 1.2, "what the": 1.5, "oh no": 1.5,
    "so sad": 1.8, "aww": 1.5, "glitch": 1.8, "impossible": 1.5,
    "wait what": 1.8, "what just happened": 2.0, "did you see that": 1.8,
    "noooo": 1.5, "so close": 1.0, "first time": 1.0,
}


def score_window(start, end, energy_dbfs, transcript_segments):
    """Combine loudness and time-aligned reaction language into a review score."""
    matched = []
    speech_score = 0.0
    text_parts = []
    for segment in transcript_segments:
        seg_start = float(segment.get("start", 0))
        seg_end = float(segment.get("end", seg_start))
        if seg_end < start or seg_start > end:
            continue
        text = str(segment.get("text", "")).strip()
        if not text:
            continue
        text_parts.append(text)
        lowered = text.lower()
        for phrase, weight in REACTION_TERMS.items():
            if re.search(r"(?<!\w)" + re.escape(phrase) + r"(?!\w)", lowered):
                speech_score += weight
                matched.append(phrase)
    energy_score = max(0.0, min(1.0, (float(energy_dbfs) + 42.0) / 30.0))
    language_score = min(1.0, speech_score / 5.0)
    score = round(100 * (0.45 * energy_score + 0.55 * language_score), 2)
    # Reference-copy detector signals (Krishna, 11 Dec 2026): laughter,
    # surprise / sad / unexpected language, creator+teammate exchanges and
    # the escalation ladder — the multi-signal read that decides whether
    # the moment is good enough to upload. Computed by src.refcopy so the
    # gate and the scorer never drift apart.
    try:
        from src.refcopy import moment_signals as _moment_signals
    except ImportError:
        from refcopy import moment_signals as _moment_signals
    window_segments = [
        segment for segment in transcript_segments
        if float(segment.get("end", 0)) >= start
        and float(segment.get("start", 0)) <= end
    ]
    signals = _moment_signals(window_segments, window_start=start)
    return {
        "ai_highlight_score": score,
        "audio_energy_score": round(energy_score, 3),
        "reaction_language_score": round(language_score, 3),
        "transcript_excerpt": " ".join(text_parts)[:500],
        "reaction_cues": sorted(set(matched)),
        "funny_moment_confirmed": False,
        "review_required": True,
        "laughter": signals["laughter"],
        "surprise_hits": signals["surprise_hits"],
        "sad_hits": signals["sad_hits"],
        "unexpected_hits": signals["unexpected_hits"],
        "strong_hits": signals["strong_hits"],
        "exchange": signals["exchange"],
        "escalation": signals["escalation"],
        "reaction_events": signals["reaction_events"],
        "first_strong_offset_seconds": signals["first_strong_offset_seconds"],
        "hook_late": signals["hook_late"],
        "hook_penalty": signals["hook_penalty"],
    }


def viral_score(signals, window_seconds, source_score=None):
    """Viral-potential score (0-100) for one moment window.

    The old ranking sorted by ai_highlight_score alone (energy +
    reaction words). A window can be loud without being watchable, so
    the viral score also weighs how much is actually said and how
    reaction-dense the speech is, plus how hot the source video already
    is with viewers (view velocity + engagement, when known):

    - 40% ai_highlight_score (audio energy + reaction language)
    - 25% speech density (words/second, conversational ~3 wps)
    - 20% reaction density (reaction-term hits per word)
    - 15% source heat (the candidate's audience_response_score / 100)

    It is a ranking signal, not a prediction of views: no score can
    promise 2-3M views. It only picks the moment most likely to hold
    a viewer past the first second.
    """
    highlight = float(signals.get("ai_highlight_score", 0) or 0) / 100.0
    excerpt = str(signals.get("transcript_excerpt", "") or "")
    words = excerpt.split()
    seconds = max(0.5, float(window_seconds or 2.0))
    density = min(1.0, (len(words) / seconds) / 3.0)
    lowered = excerpt.lower()
    hits = 0
    for phrase in REACTION_TERMS:
        hits += len(re.findall(r"(?<!\w)" + re.escape(phrase) + r"(?!\w)", lowered))
    reaction_density = min(1.0, (hits / max(1, len(words))) * 10.0) if words else 0.0
    heat = 0.0
    if source_score is not None:
        try:
            heat = max(0.0, min(1.0, float(source_score) / 100.0))
        except (TypeError, ValueError):
            heat = 0.0
    score = 100 * (0.40 * highlight + 0.25 * density
                   + 0.20 * reaction_density + 0.15 * heat)
    # Hook-late gate (run #57): first strong word >10 s in penalises
    # the ranking so an early-hook window wins.
    score = max(0.0, score - float(signals.get("hook_penalty", 0) or 0))
    return {
        "viral_score": round(score, 2),
        "viral_speech_density": round(density, 3),
        "viral_reaction_density": round(reaction_density, 3),
        "viral_source_heat": round(heat, 3),
    }


def _align_words_to_script(words, script_words):
    """Map Whisper's words to the script's words at Whisper's timestamps.

    The captions must show the narration, not Whisper's guess: Whisper
    mis-hears homophones ("there" for "their", 10 Dec 2026) and splits
    or merges words ("stand out" for "standout"), so requiring an exact
    word-count match is fragile — one split disables the mapping for the
    whole video. Align the two word lists with difflib instead: equal
    and replace blocks take the script's word (the spoken word is the
    script word), a script word spanning several Whisper words takes
    their combined span, and Whisper-only words are kept as heard.
    When the lists barely agree (ratio < 0.6 — music, a different
    speaker, hallucination), return Whisper's words unchanged.
    """
    import difflib
    import re

    norm = lambda text: re.sub(r"[^a-z0-9']", "", str(text).lower())
    whisper_norm = [norm(word["word"]) for word in words]
    script_norm = [norm(word) for word in script_words]
    matcher = difflib.SequenceMatcher(a=whisper_norm, b=script_norm, autojunk=False)
    if matcher.ratio() < 0.6:
        return words
    aligned = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        w_block = words[i1:i2]
        s_block = script_words[j1:j2]
        if tag in ("equal", "replace") and w_block and s_block:
            if len(w_block) == len(s_block):
                for word, script_word in zip(w_block, s_block):
                    aligned.append({"word": script_word, "start": word["start"], "end": word["end"]})
            else:
                # Split/merge: spread the script words evenly across the
                # Whisper block's combined time span.
                start = w_block[0]["start"]
                end = w_block[-1]["end"]
                span = max(0.0, end - start)
                for k, script_word in enumerate(s_block):
                    aligned.append({"word": script_word,
                                    "start": round(start + span * k / len(s_block), 3),
                                    "end": round(start + span * (k + 1) / len(s_block), 3)})
        elif tag == "insert":
            # Whisper-only words: keep as heard.
            aligned.extend(w_block)
        # "delete": script words Whisper missed have no timestamp to show.
    return aligned or words


def transcribe_words(path, script=None):
    """Word-level timestamps for narration audio (word-by-word captions).

    ULTRA MAX profile: the kinetic captions are timed from Whisper word
    timestamps of the narration itself (AI audio synchronization), not
    from an even split of the script. Returns a list of
    ``{"word": str, "start": float, "end": float}`` in spoken order.

    Fallback: when Whisper fails, returns no words, or its word count
    disagrees with the script (outside 0.5x-1.5x — e.g. it hallucinated
    on music or silence), the script words are spread evenly across the
    audio duration instead. An even split is a timing estimate, not
    measured sync, and is only used when measured timestamps are not
    trustworthy. Returns [] when there is no script and no usable words.
    """
    import subprocess
    from pathlib import Path

    global _WHISPER_MODEL
    if _WHISPER_MODEL is None:
        _ensure_whisper_model()

    script_words = str(script or "").split()

    def _even_split(duration):
        if not script_words or duration <= 0:
            return []
        step = duration / len(script_words)
        return [{"word": word, "start": round(i * step, 3),
                 "end": round((i + 1) * step, 3)}
                for i, word in enumerate(script_words)]

    try:
        probe = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
            check=True, capture_output=True, text=True, timeout=60)
        duration = float(probe.stdout.strip())
    except (subprocess.SubprocessError, ValueError, OSError):
        duration = 0.0
    try:
        segments, _ = _WHISPER_MODEL.transcribe(
            _decode_audio_16k(path), vad_filter=True, beam_size=1,
            word_timestamps=True)
        words = []
        for segment in segments:
            for word in (segment.words or []):
                text = str(word.word or "").strip()
                if text:
                    words.append({"word": text,
                                  "start": round(float(word.start), 3),
                                  "end": round(float(word.end), 3)})
    except Exception:
        words = []
    if script_words and (not words
                         or not 0.5 <= len(words) / len(script_words) <= 1.5):
        return _even_split(duration)
    if not words:
        return _even_split(duration)
    if script_words:
        # The captions must show the narration, not Whisper's guess: if
        # most of the recognised words do not appear in the script at all
        # (music, a different speaker, hallucination), the timestamps are
        # not trustworthy — spread the script words evenly instead.
        import re
        norm = lambda text: re.sub(r"[^a-z0-9']", "", str(text).lower())
        script_set = {norm(word) for word in script_words if norm(word)}
        recognised = [norm(word["word"]) for word in words if norm(word["word"])]
        matched = sum(1 for word in recognised if word in script_set)
        if recognised and script_set and matched / len(recognised) < 0.5:
            return _even_split(duration)
    if script_words:
        # The captions must show the narration, not Whisper's guess:
        # align Whisper's words to the script (homophones and splits
        # corrected at Whisper's measured times).
        return _align_words_to_script(words, script_words)
    return words


def transcribe_media(path, start, duration):
    """Transcribe a time range. Groq Whisper-large first (Krishna,
    12 Dec 2026 — perfect captions), local tiny model as fallback."""
    try:
        from src.groq_tools import transcribe_with_groq
    except ImportError:
        try:
            from groq_tools import transcribe_with_groq
        except ImportError:
            transcribe_with_groq = None
    if transcribe_with_groq is not None:
        segments = transcribe_with_groq(path, start, duration)
        if segments:
            return segments
    global _WHISPER_MODEL
    if _WHISPER_MODEL is None:
        _ensure_whisper_model()

    audio = _decode_audio_16k(path, start=start, duration=duration)
    segments, _ = _WHISPER_MODEL.transcribe(audio, vad_filter=True, beam_size=1)
    return [
        {"start": start + float(s.start), "end": start + float(s.end), "text": s.text}
        for s in segments
    ]
