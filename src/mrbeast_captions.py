"""MrBeast-style burned captions for PixelVice Shorts (18 Dec 2026).

Krishna approved copying the look of freehinglishcaptions.com into our
own GitHub system instead of depending on that website (2-3 exports/day
limit, no API, Hindi-only engine). This module builds an ASS subtitle
file from Whisper word timings and returns the ffmpeg ``ass`` filter
that burns it in:

- 2-4 bold UPPERCASE words on screen at a time (grouped by speech gaps
  and punctuation, never mid-phrase across a long pause)
- the word being spoken RIGHT NOW is yellow and pops (scale 118 -> 100
  over 120 ms); the rest of the group stays white
- thick black outline, no background box
- centred in the safe area (lower-middle: clear of the centre BIG
  emphasis words, the 2-4s series pill at the top, the last-2.5s
  subscribe CTA at 86% height, and YouTube's own bottom UI)
- one ASS event per spoken word, timed to the Whisper start of that
  word, so the highlight can never run ahead of or behind the voice

No new dependencies: ffmpeg's libass (``ass`` filter) and the DejaVu
Sans Bold font already used by the drawtext captions on the runner.
"""

from pathlib import Path

MAX_WORDS_PER_GROUP = 4
MAX_GROUP_CHARS = 24
GAP_BREAK_SECONDS = 0.6
HOLD_SECONDS = 0.25          # keep last word of a group briefly in a gap
POP_SCALE = 118              # percent, settles to 100
POP_MS = 120
YELLOW = "&H0000FFFF&"       # ASS colours are &HAABBGGRR
WHITE = "&H00FFFFFF&"
FONT_NAME = "DejaVu Sans"
FONTS_DIR = "/usr/share/fonts/truetype/dejavu"


def _clean_word(word):
    return str(word.get("word", "")).strip()


def group_words(word_timings, max_words=MAX_WORDS_PER_GROUP,
                max_chars=MAX_GROUP_CHARS, gap_break=GAP_BREAK_SECONDS):
    """Group Whisper word timings into 2-4 word caption chunks.

    A group breaks at ``max_words``, when adding the next word would
    exceed ``max_chars`` (so the line always fits the frame), after
    sentence-ending punctuation, or across a speech gap longer than
    ``gap_break`` seconds. Empty/blank words are dropped. Returns a
    list of lists of the original timing dicts.
    """
    words = [w for w in (word_timings or []) if _clean_word(w)]
    groups = []
    current = []
    for word in words:
        if current:
            prev = current[-1]
            gap = float(word["start"]) - float(prev["end"])
            chars = sum(len(_clean_word(w)) + 1 for w in current)
            if (len(current) >= max_words
                    or chars + len(_clean_word(word)) > max_chars
                    or gap > gap_break
                    or _clean_word(prev).endswith((".", "!", "?", ","))):
                groups.append(current)
                current = []
        current.append(word)
    if current:
        groups.append(current)
    return groups


def _ass_time(seconds):
    seconds = max(0.0, float(seconds))
    hours = int(seconds // 3600)
    minutes = int((seconds % 3600) // 60)
    secs = seconds % 60
    return f"{hours}:{minutes:02d}:{secs:05.2f}"


def _ass_escape(text):
    """Escape ASS override braces/backslashes in spoken text."""
    return (str(text).replace("\\", "\\\\").replace("{", "\\{")
            .replace("}", "\\}").replace("\n", " "))


def caption_y(height, facecam_zone_h=0):
    """Vertical centre of the caption line, inside the safe area.

    Default is 72% of the height: below the centre BIG emphasis words,
    above the subscribe CTA (86%) and YouTube's bottom UI. With the
    two-part facecam layout the line sits just below the facecam zone
    when that is lower, but never below 78% (CTA/UI clearance).
    """
    y = int(height * 0.72)
    if facecam_zone_h:
        y = max(y, int(facecam_zone_h + height * 0.06))
    return min(y, int(height * 0.78))


def build_ass(word_timings, width, height, facecam_zone_h=0):
    """ASS script text for the MrBeast caption layer, or "" if no words."""
    groups = group_words(word_timings)
    if not groups:
        return ""
    fontsize = max(44, int(height * 0.05))
    outline = max(4, int(fontsize * 0.09))
    x = int(width // 2)
    y = caption_y(height, facecam_zone_h)
    lines = [
        "[Script Info]",
        "Title: PixelVice MrBeast captions",
        "ScriptType: v4.00+",
        f"PlayResX: {int(width)}",
        f"PlayResY: {int(height)}",
        "WrapStyle: 2",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        ("Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
         "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, "
         "ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
         "Alignment, MarginL, MarginR, MarginV, Encoding"),
        (f"Style: MrBeast,{FONT_NAME},{fontsize},{WHITE},{WHITE},"
         f"&H00000000&,&H80000000&,-1,0,0,0,100,100,0,0,1,{outline},2,"
         f"5,{int(width * 0.06)},{int(width * 0.06)},0,1"),
        "",
        "[Events]",
        ("Format: Layer, Start, End, Style, Name, MarginL, MarginR, "
         "MarginV, Effect, Text"),
    ]
    flat = [w for group in groups for w in group]
    index = 0
    for group in groups:
        for pos, word in enumerate(group):
            start = float(word["start"])
            if index + 1 < len(flat):
                nxt = float(flat[index + 1]["start"])
                if pos + 1 < len(group):
                    end = nxt
                else:  # last word of group: hold briefly into the gap
                    end = min(nxt, float(word["end"]) + HOLD_SECONDS)
            else:
                end = float(word["end"]) + HOLD_SECONDS
            if end <= start:
                end = start + 0.1
            # Shrink long groups so the line always fits the safe width
            # (bold caps average ~0.68 em per character incl. spaces).
            group_chars = sum(len(_clean_word(w)) + 1 for w in group) - 1
            group_fs = fontsize
            avail = int(width * 0.88)
            while group_fs > 36 and group_chars * 0.68 * group_fs > avail:
                group_fs = int(group_fs * 0.92)
            parts = []
            for j, other in enumerate(group):
                text = _ass_escape(_clean_word(other).upper())
                if j == pos:
                    parts.append(
                        f"{{\\c{YELLOW}\\fscx{POP_SCALE}\\fscy{POP_SCALE}"
                        f"\\t(0,{POP_MS},\\fscx100\\fscy100)}}{text}"
                        f"{{\\r\\fs{group_fs}}}")
                else:
                    parts.append(text)
            lines.append(
                f"Dialogue: 0,{_ass_time(start)},{_ass_time(end)},"
                f"MrBeast,,0,0,0,,{{\\pos({x},{y})\\fs{group_fs}}}"
                + " ".join(parts))
            index += 1
    return "\n".join(lines) + "\n"


def write_ass(path, word_timings, width, height, facecam_zone_h=0):
    """Write the ASS file; return the path, or None when no captions."""
    script = build_ass(word_timings, width, height, facecam_zone_h)
    if not script:
        return None
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(script, encoding="utf-8")
    return path


def ass_filter(path):
    """ffmpeg filter string burning the ASS file at ``path``.

    The filename is single-quoted with filtergraph escapes so temp
    paths with spaces/colons cannot break the caption chain.
    """
    name = (str(path).replace("\\", "\\\\").replace(":", "\\:")
            .replace("'", "\\'"))
    filt = f"ass=filename='{name}'"
    if Path(FONTS_DIR).is_dir():
        filt += f":fontsdir='{FONTS_DIR}'"
    return filt
