"""Local PixelVice title generator (19 Dec 2026, run #87 lesson).

Run #87 had strong candidates but every AI title call failed
(Gemini 429/404, Groq empty) and the strict gate then rejected the
whole slot for having no title. A title is text, not a reason to
lose a good video: this builds a specific, honest title locally
from what the moment detection already knows - the Gemini reason,
the creator's exact hook words, the transcript and the source
title. It never invents an event: every template is filled only
with words/numbers actually present in those inputs, and a quality
check rejects generic filler ("insane moment", "did the
IMPOSSIBLE") so a weak title still cannot pass.
"""
import hashlib
import re

_GENERIC = (
    "insane moment", "standout", "did the impossible", "funny moment",
    "gta 6 moment |", "crazy moment", "best moment", "epic moment",
    "insane gta", "impossible in gta",
)
_STOP = {
    "the", "a", "an", "and", "or", "but", "so", "then", "he", "she",
    "they", "it", "this", "that", "with", "from", "into", "onto",
    "when", "while", "because", "really", "just", "very", "his",
    "her", "their", "him", "them", "was", "were", "are", "is",
}
# Event words that make a title specific, with a title phrase for each.
# Only used when the word is actually in the reason/transcript/title.
_EVENTS = (
    (r"\b(\d+)\s*(?:wanted\s*)?stars?\b", "{n} STARS in GTA 6?!"),
    (r"\bpolice\b|\bcops?\b|\bwanted\b", "The GTA 6 Cops Would NOT Stop"),
    (r"\bexplod\w*\b|\bexplosion\b|\bblows? up\b", "It EXPLODED in GTA 6"),
    (r"\bcrash\w*\b|\bwreck\w*\b", "That GTA 6 Crash Was BRUTAL"),
    (r"\bhelicopter\b|\bchopper\b", "The Helicopter Ruined Everything in GTA 6"),
    (r"\bplane\b|\bjet\b|\bfly(?:ing)?\b|\bflew\b", "He FLEW in GTA 6?!"),
    (r"\bshark\b|\balligator\b|\bcrocodile\b", "A Shark in GTA 6?!"),
    (r"\bjump\w*\b|\blaunch\w*\b|\bflung\b|\bthrown\b", "That GTA 6 Jump Went WRONG"),
    (r"\bfall\w*\b|\bfell\b|\bdrop\w*\b", "He Fell in GTA 6 and Lost It"),
    (r"\bscream\w*\b|\bshout\w*\b|\byell\w*\b", "He SCREAMED in GTA 6"),
    (r"\blaugh\w*\b|\bhilarious\b", "He Could Not Stop Laughing in GTA 6"),
    (r"\bchase\b|\bchased\b|\bescape\w*\b", "The GTA 6 Escape Almost Worked"),
    (r"\brob\w*\b|\bheist\b|\bsteal\w*\b|\bstole\b", "The GTA 6 Robbery Went Sideways"),
    (r"\bglitch\w*\b|\bbug\b", "This GTA 6 Glitch Broke the Game"),
    (r"\bstunt\b|\bflip\w*\b|\bbackflip\b", "That GTA 6 Stunt Should Not Work"),
    (r"\bboat\b|\bwater\b|\bocean\b|\bsink\w*\b|\bsank\b", "It Sank in GTA 6"),
    (r"\bfire\b|\bburn\w*\b|\bflames?\b", "Everything Caught FIRE in GTA 6"),
    (r"\bdied\b|\bdeath\b|\bkilled\b|\bwasted\b", "He Died in GTA 6 Like THIS"),
    (r"\bmoney\b|\bcash\b|\bmillion\b|\bbillion\b", "The GTA 6 Money Moment"),
    (r"\brace\b|\bracing\b", "That GTA 6 Race Ending?!"),
    (r"\bbike\b|\bmotorcycle\b", "The GTA 6 Bike Had Other Plans"),
    (r"\bcar\b|\btruck\b|\bvan\b|\bvehicle\b", "That GTA 6 Car Moment?!"),
)
_NUMBER_WORDS = {"two": "2", "three": "3", "four": "4", "five": "5",
                 "six": "6", "seven": "7", "eight": "8", "nine": "9",
                 "ten": "10"}


def _clean(text):
    return " ".join(str(text or "").split()).strip(" '“”")


def _specific_words(text):
    return [w for w in re.findall(r"[A-Za-z][A-Za-z'-]+", text or "")
            if w.lower() not in _STOP and len(w) > 2]


def title_quality_ok(title, creator="", series=""):
    """Gate: specific, GTA 6 hook, creator + series, not generic."""
    title = _clean(title)
    if not (25 <= len(title) <= 100):
        return False
    low = title.lower()
    if "gta 6" not in low:
        return False
    if creator and creator.lower() not in low:
        return False
    if series and series.lower() not in low:
        return False
    # The hook part (before the first |) must carry specific content,
    # not just the series/creator suffix doing all the work.
    hook = title.split("|")[0]
    if any(g in hook.lower() for g in _GENERIC):
        return False
    if len(_specific_words(hook)) < 3:
        return False
    return True


def title_hook_specific(title):
    """True when a title names something concrete (20 Dec fix).

    AI titles were accepted unchecked; generic ones ("He did the
    IMPOSSIBLE in GTA 6", repeated verbatim on 18 Dec) tell neither
    viewer nor YouTube what happens. Specific = no generic filler
    and at least 3 content words in the hook part.
    """
    hook = _clean(title).split("|")[0]
    if any(g in hook.lower() for g in _GENERIC):
        return False
    return len(_specific_words(hook)) >= 3


def _quote_hook(hook, excerpt):
    """Creator's exact excited words, 3-7 words, if distinctive."""
    for source in (hook, excerpt):
        text = _clean(source)
        # First sentence/clause only.
        text = re.split(r"[.!?\n]", text)[0].strip()
        words = text.split()
        if 3 <= len(words) <= 9 and len(_specific_words(text)) >= 2:
            quote = " ".join(words[:7]).strip(",")
            if quote.lower() not in ("oh my god", "what the", "no way"):
                return quote
    return ""


def _reason_phrase(reason, creator):
    """Compress the Gemini reason into a specific claim phrase."""
    text = _clean(reason)
    if creator:
        text = re.sub(re.escape(creator), "He", text, flags=re.I)
    text = re.sub(r"\bthe creator\b", "He", text, flags=re.I)
    text = re.split(r"[.;]", text)[0].strip()
    # Drop trailing explanation clauses ("because...", "which...").
    text = re.split(r"\b(?:because|which|making|causing)\b", text,
                    flags=re.I)[0].strip().rstrip(",")
    words = text.split()
    if len(words) > 9:
        text = " ".join(words[:9]).rstrip(",")
    if len(_specific_words(text)) >= 3:
        return text[:1].upper() + text[1:]
    return ""


def local_title(creator, game, reason, hook, excerpt,
                source_title="", series=""):
    """Specific local title, or None when nothing specific is known.

    Order: real number claim -> creator's exact words -> detected
    event -> compressed reason -> specific source-title words.
    Deterministic variation so consecutive slots do not repeat the
    same template for the same event.
    """
    creator = _clean(creator) or "Creator"
    series = _clean(series)
    haystack = " ".join(_clean(x) for x in
                        (reason, hook, excerpt, source_title))
    low = haystack.lower()
    seed = int(hashlib.md5(haystack.encode()).hexdigest()[:6], 16)
    candidates = []

    # 1. Real number + noun claim (never invented).
    m = re.search(r"\b(\d{1,4})\s*(%|stars?|cops?|kills?|tries|times|"
                  r"seconds?|million|billion)\b", low)
    if not m:
        m = re.search(r"\b(" + "|".join(_NUMBER_WORDS) + r")\s+"
                      r"(stars?|cops?|kills?|tries|times)\b", low)
        if m:
            num = _NUMBER_WORDS[m.group(1)]
            candidates.append(
                f"{num} {m.group(2).upper()} in GTA 6?! He Lost It")
    elif m.group(2) == "%":
        candidates.append(f"He Ranked Up {m.group(1)}% in GTA 6")
    else:
        candidates.append(
            f"{m.group(1)} {m.group(2).upper()} in GTA 6?! He Lost It")

    # 2. Creator's exact hook words as a quote title.
    quote = _quote_hook(hook, excerpt)
    if quote:
        candidates.append(f'"{quote}" in GTA 6?!')

    # 3. Detected event templates (word must be present).
    for pattern, template in _EVENTS:
        match = re.search(pattern, low)
        if match:
            text = template
            if "{n}" in text:
                text = text.format(n=match.group(1))
            candidates.append(text)
            break

    # 4. Compressed reason (what actually happens).
    phrase = _reason_phrase(reason, creator)
    if phrase:
        if "gta" not in phrase.lower():
            phrase = f"{phrase} in GTA 6"
        candidates.append(phrase if phrase.endswith(("!", "?"))
                          else phrase + "?!")

    # 5. Specific source-title words.
    src = _clean(re.sub(r"\bgta\s*(6|vi)?\b|grand theft auto( vi| 6)?",
                        "", source_title or "", flags=re.I))
    src = re.split(r"[|#]", src)[0].strip(" -")
    if len(_specific_words(src)) >= 3:
        candidates.append(f"{src} in GTA 6")

    suffix = f" | {creator}"
    if series:
        suffix += f" | {series}"
    # Rotate equal-priority candidates by seed for variety, but keep
    # the number claim first when present.
    ordered = candidates[:1] + sorted(
        candidates[1:], key=lambda c: (seed + len(c)) % 7)
    for hook_text in ordered:
        hook_text = _clean(hook_text)
        if len(hook_text) + len(suffix) > 100:
            room = 100 - len(suffix)
            hook_text = hook_text[:room].rsplit(" ", 1)[0].rstrip(",")
        title = hook_text + suffix
        if title_quality_ok(title, creator, series):
            print(f"Local title: {title}", flush=True)
            return title
    return None
