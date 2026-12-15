"""Choose a supported caption track before sending any caption request."""

import json
import re
from dataclasses import dataclass
from urllib.parse import parse_qs, urlsplit

_FORMATS = ("srt", "json3", "vtt")
_LANGUAGE = re.compile(r"[a-z]{2,3}(?:-[a-z0-9]{1,8}){0,3}")


def language_code(value):
    code = str(value or "").strip().lower().replace("_", "-")
    return code if _LANGUAGE.fullmatch(code) else ""


class CaptionProblem(ValueError):
    """Only these public messages and short language codes reach job history."""

    def __init__(self, reason, requested, source=""):
        self.reason = reason
        self.requested = requested
        self.source = source
        original = f"original language ({source})" if source else "original language"
        message = {
            "translation": (
                f"The {requested} track may be machine-translated. YouTube can limit these "
                f"requests (HTTP 429). No translated captions were requested. "
                f"Use the {original}, upload an .srt file or explicitly allow auto-translation."
            ),
            "limited": (
                f"YouTube rate-limited the request (HTTP 429). Wait before retrying. "
                f"Use the {original} or upload an .srt file."
            ),
            "missing": (
                f"No usable captions in {requested}. Choose another subtitle language "
                f"or upload an .srt file."
            ),
            "unavailable": "Could not read the YouTube captions. Try later or upload an .srt file.",
        }[reason]
        super().__init__(message)


@dataclass(frozen=True)
class Track:
    url: str
    ext: str
    source: str
    kind: str


def select_track(info, requested, allow_translation=False):
    """Prefer a matching uploader track, then original auto captions.

    yt-dlp mirrors original ASR tracks under the plain language code too.
    A translation target in the URL takes precedence over a language label.
    No switch to some other language when the requested track is absent.
    """
    manual = info.get("subtitles") or {}
    automatic = info.get("automatic_captions") or {}
    marked = {language_code(key[:-5]) for key in automatic if key.lower().endswith("-orig")}
    marked.discard("")
    original = next(iter(marked)) if len(marked) == 1 else language_code(info.get("language"))
    candidates = []
    for group, tracks in (("manual", manual), ("automatic", automatic)):
        for key, entries in tracks.items():
            label = language_code(key)
            marked_original = label == f"{requested}-orig"
            exact = label == requested or marked_original
            # Some manual translations have compound codes such as en-es.
            if not exact and not label.startswith(requested + "-"):
                continue
            for entry in entries or ():
                ext = entry.get("ext")
                url = entry.get("url")
                if ext not in _FORMATS or not url:
                    continue
                params = parse_qs(urlsplit(url).query)
                source = language_code(params.get("lang", [""])[-1])
                target = language_code(params.get("tlang", [""])[-1])
                if "tlang" in params:
                    if target != requested and not (target == label == f"{requested}-{source}"):
                        continue
                    kind, rank = "translation", 3
                elif not exact:
                    continue
                elif group == "manual":
                    kind, rank = "manual", 0
                elif marked_original:
                    kind, rank = "automatic", 1
                elif (source or original) == requested:
                    kind, rank = "automatic", 2
                else:
                    # No trustworthy proof that the plain code is an original.
                    kind, rank = "translation", 3
                track = Track(url, ext, source or original, kind)
                candidates.append((rank, _FORMATS.index(ext), track))
    if not candidates:
        raise CaptionProblem("missing", requested, original)
    selected = min(candidates, key=lambda item: item[:2])[2]
    if selected.kind == "translation" and allow_translation is not True:
        raise CaptionProblem("translation", requested, selected.source)
    return selected


def json3_pieces(content):
    """Read timed YouTube text events. Window, style and spacer events add no speech."""
    pieces = []
    for event in json.loads(content).get("events") or []:
        text = "".join(seg.get("utf8", "") for seg in event.get("segs", ())).strip()
        if not text or "tStartMs" not in event:
            continue
        pieces.append({
            "text": text,
            "start": event["tStartMs"] / 1000,
            "duration": (event.get("dDurationMs") or 0) / 1000,
        })
    return pieces
