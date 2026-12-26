"""Reads subtitle files (SubRip and WebVTT) and writes them as a transcript with times."""
import html
import re

_TIMES = re.compile(r"(?:(\d+):)?(\d{1,2}):(\d{2})[,.]\d{1,3}\s*-->\s*(?:\d+:)?\d{1,2}:\d{2}[,.]\d{1,3}")
# <i>, <c.yellow>, <v Ana>, <00:00:01.500>. A plain "a < b" stays.
_TAG = re.compile(r"</?[a-zA-Z][^<>]*>|<[\d:.]+>")
# A cue with nothing but "[Music]" or "(soft music playing)" says nothing. Any other cue in brackets stays: it can be "[0, 1]".
_ASIDE = re.compile(r"[♪\s]*(?:\[([^\]]*)\]|\(([^)]*)\))?[♪\s]*")
_SOUNDS = frozenset("""music música musika musique musik applause aplausos aplaudiments txaloak applaudissements
    laughter laughs laughing risas rialles riures barreak rires cheering silence silencio silenci isiltasuna
    inaudible""".split())


def _is_noise(words: str) -> bool:
    aside = _ASIDE.fullmatch(words)
    if not aside:
        return False
    inside = (aside[1] or aside[2] or "").casefold().split()
    return not inside or (len(inside) <= 3 and not _SOUNDS.isdisjoint(inside))


def cues(text: str) -> list[dict]:
    """The text of each cue and the second where it starts. Notes, styles and numbers are left out."""
    found = []
    for block in re.split(r"\n[^\S\n]*\n", text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")):
        lines = block.split("\n")
        at = next((n for n, line in enumerate(lines) if _TIMES.search(line)), None)
        if at is None:
            continue
        hours, minutes, seconds = _TIMES.search(lines[at]).groups()
        words = " ".join(html.unescape(_TAG.sub("", " ".join(lines[at + 1:]))).split())
        if not _is_noise(words):
            found.append({"start": int(hours or 0) * 3600 + int(minutes) * 60 + int(seconds), "text": words})
    return found


def transcript(title: str, found: list[dict]) -> str:
    def clock(seconds: int) -> str:
        hours, rest = divmod(int(seconds), 3600)
        return f"{hours:02d}:{rest // 60:02d}:{rest % 60:02d}" if hours else f"{rest // 60:02d}:{rest % 60:02d}"

    return "\n".join([f"# Transcript: {title}\n", *(f"**[{clock(cue['start'])}]** {cue['text']}\n" for cue in found)])
