"""Reads subtitle files (SubRip and WebVTT) and writes them as a transcript with times."""
import html
import re

_TIMES = re.compile(r"(?:(\d+):)?(\d{1,2}):(\d{2})[,.]\d{1,3}\s*-->\s*(?:\d+:)?\d{1,2}:\d{2}[,.]\d{1,3}")
# <i>, <c.yellow>, <v Ana>, <00:00:01.500>. A plain "a < b" stays.
_TAG = re.compile(r"</?[a-zA-Z][^<>]*>|<[\d:.]+>")
# A cue with nothing but "[Music]" or "(applause)" says nothing. Inside a sentence such words stay.
_NOISE = re.compile(r"[♪\s]*(?:\[[^\]]*\]|\([^)]*\))?[♪\s]*")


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
        if not _NOISE.fullmatch(words):
            found.append({"start": int(hours or 0) * 3600 + int(minutes) * 60 + int(seconds), "text": words})
    return found


def transcript(title: str, found: list[dict]) -> str:
    def clock(seconds: int) -> str:
        hours, rest = divmod(int(seconds), 3600)
        return f"{hours:02d}:{rest // 60:02d}:{rest % 60:02d}" if hours else f"{rest // 60:02d}:{rest % 60:02d}"

    return "\n".join([f"# Transcript: {title}\n", *(f"**[{clock(cue['start'])}]** {cue['text']}\n" for cue in found)])
