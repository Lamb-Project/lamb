"""
YouTube Transcript Ingestion Plugin
==================================

Adaptation of the standalone YouTube ingestion script into the unified
ingestion plugin architecture used by the LAMB Knowledge Base Server.

Features:
 - Accepts a single YouTube URL (plugin param: video_url) or a text file whose
   first non-empty line(s) contain YouTube URLs (one per line)
 - Fetches transcript using yt-dlp for robust subtitle extraction
 - Supports manual subtitle ingestion from uploaded `.srt` files
 - Supports both manual and automatic captions from YouTube
 - Chunks transcript pieces by target duration (default 60s)
 - Cleans text and preserves original raw text per piece
 - Returns standard chunk objects with rich metadata for downstream storage

Usage (API Example):
  plugin_name: youtube_transcript_ingest
  plugin_params: {
      "video_url": "https://www.youtube.com/watch?v=XXXXXXXXXXX",
      "language": "en",                   # optional (default: en)
      "allow_auto_translation": false,    # optional, JSON true to permit translations
      "chunk_duration": 60,               # seconds, optional
      "proxy_url": "http://proxy:8080"   # optional
  }

If you upload a small text file containing multiple video URLs (one per line)
you may omit video_url; all listed videos will be ingested sequentially and
their chunks aggregated. (Note: current implementation does sequential fetch.)

If you upload an `.srt` file, subtitles are parsed directly and YouTube
fetching is skipped.

Environment Toggle:
  Set PLUGIN_YOUTUBE_TRANSCRIPT_INGEST=DISABLE to disable auto-registration.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, List, Any, Optional
from html import unescape
from datetime import datetime

try:
    import yt_dlp
    _YT_DLP_AVAILABLE = True
except ImportError:  # pragma: no cover - optional dependency
    _YT_DLP_AVAILABLE = False

from .base import IngestPlugin, PluginRegistry
from ._youtube_captions import CaptionProblem, json3_pieces, language_code, select_track


def _parse_youtube_url(url: str) -> Optional[str]:
    """Extract a YouTube video ID from a URL.

    Returns None if it cannot be parsed.
    """
    url = url.strip()
    # Already an 11-char id?
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", url):
        return url

    pattern_watch = re.compile(r"(?:v=)([A-Za-z0-9_-]{11})")
    pattern_short = re.compile(r"youtu\.be/([A-Za-z0-9_-]{11})")
    pattern_embed = re.compile(r"embed/([A-Za-z0-9_-]{11})")

    for pattern in (pattern_watch, pattern_short, pattern_embed):
        m = pattern.search(url)
        if m:
            return m.group(1)
    return None


def _seconds_to_timestamp(seconds: float) -> str:
    hours = int(seconds // 3600)
    minutes = int((seconds % 3600) // 60)
    secs = int(seconds % 60)
    milliseconds = int((seconds % 1) * 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{milliseconds:03d}"


def _clean_text(text: str) -> str:
    """Light normalization & artifact removal."""
    text = re.sub(r"\s+", " ", text.strip())
    text = re.sub(r"\[.*?\]", "", text)  # [Music], [Applause]
    text = re.sub(r"\(.*?\)", "", text)  # (inaudible)
    text = re.sub(r"\s+([,.!?;:])", r"\1", text)
    text = re.sub(r"([.!?])\s*([a-z])", r"\1 \2", text)
    return text.strip()


def _chunk_transcript(pieces: List[Dict[str, Any]], chunk_duration: float) -> List[Dict[str, Any]]:
    """Group transcript pieces into chunks not exceeding target duration."""
    chunks: List[Dict[str, Any]] = []
    current = {"start": 0.0, "end": 0.0,
               "text_parts": [], "original_text_parts": []}

    for p in pieces:
        raw_text = p.get("text", "")
        cleaned = _clean_text(raw_text)
        if not cleaned:
            continue
        if not current["text_parts"]:
            current["start"] = p["start"]
        current["text_parts"].append(cleaned)
        current["original_text_parts"].append(raw_text)
        current["end"] = p["start"] + p.get("duration", 0)

        if current["end"] - current["start"] >= chunk_duration:
            chunks.append(current)
            current = {"start": 0.0, "end": 0.0,
                       "text_parts": [], "original_text_parts": []}

    if current["text_parts"]:
        chunks.append(current)
    return chunks


def _fetch_transcript(video_id: str, language: str, proxy_url: Optional[str],
                      *, allow_translation=False) -> tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Read metadata, choose an allowed track and download only that track."""
    if not _YT_DLP_AVAILABLE:
        raise ImportError('yt-dlp not installed. Install with "pip install yt-dlp".')

    import requests

    opts = {
        # Ask yt-dlp for the full caption catalogue, including translations
        # of uploader tracks. extract_info(download=False) fetches metadata only.
        "writesubtitles": True,
        "writeautomaticsub": True,
        "subtitleslangs": [language],
        "skip_download": True,
        "quiet": True,
        "no_warnings": True,
        "socket_timeout": 20,
        "retries": 0,
        "extractor_retries": 0,
        "noplaylist": True,
    }
    if proxy_url:
        opts["proxy"] = proxy_url
    video_url = f"https://www.youtube.com/watch?v={video_id}"
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(video_url, download=False)
    except Exception as exc:
        # Keep signed URLs, proxy details and provider errors out of job history.
        limited = re.search(r"\b(?:HTTP(?: Error)?\s*429|429: Too Many Requests)\b", str(exc), re.I)
        raise CaptionProblem("limited" if limited else "unavailable", language) from None

    track = select_track(info or {}, language, allow_translation)
    try:
        response = requests.get(
            track.url, timeout=(5, 30),
            proxies={"http": proxy_url, "https": proxy_url} if proxy_url else None,
        )
        if response.status_code == 429:
            raise CaptionProblem("limited", language, track.source)
        response.raise_for_status()
        response.encoding = "utf-8"
        if track.ext == "json3":
            pieces = json3_pieces(response.text)
        else:
            pieces = _parse_srt_content(response.text, webvtt=track.ext == "vtt")
    except CaptionProblem:
        raise
    except (requests.RequestException, TypeError, ValueError, AttributeError):
        raise CaptionProblem("unavailable", language, track.source) from None
    if not pieces:
        raise CaptionProblem("missing", language, track.source)

    return pieces, {
        "title": info.get("title", "Unknown"),
        "caption_kind": track.kind,
        "caption_source_language": track.source,
    }


def _parse_srt_content(srt_content: str, *, webvtt=False) -> List[Dict[str, Any]]:
    """Read SubRip or WebVTT cues, including optional WebVTT hours and settings."""
    if webvtt:
        srt_content = re.sub(
            r"(?m)^(?:(\d{2}):)?(\d\d:\d\d)\.(\d{3})\s*-->\s*(?:(\d{2}):)?(\d\d:\d\d)\.(\d{3})",
            lambda m: f"{m[1] or '00'}:{m[2]},{m[3]} --> {m[4] or '00'}:{m[5]},{m[6]}",
            srt_content,
        )

    pieces = []
    lines = srt_content.split('\n')

    i = 0
    while i < len(lines):
        line = lines[i].strip()

        # Look for timestamp lines (SRT format: 00:00:00,000 --> 00:00:00,000)
        timestamp_match = re.match(
            r'(\d{2}:\d{2}:\d{2},\d{3})\s*-->\s*(\d{2}:\d{2}:\d{2},\d{3})', line)
        if timestamp_match:
            start_time = _srt_timestamp_to_seconds(timestamp_match.group(1))
            end_time = _srt_timestamp_to_seconds(timestamp_match.group(2))

            # Collect text lines until we hit an empty line or another timestamp
            text_lines = []
            i += 1
            while i < len(lines) and lines[i].strip() and not re.match(r'\d{2}:\d{2}:\d{2},\d{3}', lines[i]):
                text_line = lines[i].strip()
                # Remove SRT formatting tags
                text_line = re.sub(r'<[^>]+>', '', text_line)
                if text_line:
                    text_lines.append(unescape(text_line) if webvtt else text_line)
                i += 1

            if text_lines:
                pieces.append({
                    'text': ' '.join(text_lines),
                    'start': start_time,
                    'duration': end_time - start_time
                })
        else:
            i += 1

    return pieces


def _srt_timestamp_to_seconds(timestamp: str) -> float:
    """Convert SRT timestamp (HH:MM:SS,mmm) to seconds."""
    import re
    match = re.match(r'(\d{2}):(\d{2}):(\d{2}),(\d{3})', timestamp)
    if match:
        hours, minutes, seconds, milliseconds = map(int, match.groups())
        return hours * 3600 + minutes * 60 + seconds + milliseconds / 1000
    return 0.0


def _read_text_file(file_path: str) -> str:
    """Read text from a file, tolerating encoding issues."""
    with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
        return f.read()


@PluginRegistry.register
class YouTubeTranscriptIngestPlugin(IngestPlugin):
    """Ingest YouTube video transcript(s) as document chunks.

    Unlike file-based plugins, this can work with a remote resource. A placeholder
    file may still be supplied by the ingestion pipeline; its path is accepted but
    not required if `video_url` param is provided.

    Supports progress reporting for multi-video ingestion.
    """

    name = "youtube_transcript_ingest"
    kind = "remote-ingest"
    description = "Ingest YouTube transcripts via yt-dlp, with optional uploaded SRT subtitle fallback"
    # We allow providing a text file containing URLs; advertise txt support.
    supported_file_types = {"txt", "srt"}
    supports_progress = True  # This plugin supports progress callbacks

    def get_parameters(self) -> Dict[str, Dict[str, Any]]:  # noqa: D401
        return {
            "_manual_subtitles_fallback": {
                "type": "info",
                "description": (
                    "Automatic translations may be rate-limited (HTTP 429). Choose the original "
                    "language, use uploader captions or upload an .srt file. "
                    "Provide video_url optionally to keep YouTube citation links."
                ),
                "required": False,
                "ui_hint": "info",
            },
            "video_url": {
                "type": "string",
                "description": (
                    "Full YouTube video URL. If manual subtitles are provided, this URL is optional and "
                    "used for source metadata/timestamp links. If omitted, uploaded text files are read "
                    "for YouTube URLs (one per line)."
                ),
                "required": False,
            },
            "language": {
                "type": "string",
                "description": "Subtitle language code (for example es, ca or eu). Leave blank for en.",
                "required": False,
            },
            "allow_auto_translation": {
                "type": "boolean",
                "description": "Allow auto-translation for this import only (HTTP 429 risk). Off by default.",
                "required": False,
            },
            "chunk_duration": {
                "type": "number",
                "description": "Target chunk duration in seconds.",
                "default": 60,
                "required": False,
            },
            "proxy_url": {
                "type": "string",
                "description": "Optional proxy URL for transcript API calls.",
                "required": False,
            },
        }

    # Helper -----------------------------------------------------------------
    def _extract_urls_from_file(self, file_path: str) -> List[str]:
        urls: List[str] = []
        try:
            with open(file_path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line and ("youtu.be/" in line or "youtube.com" in line):
                        urls.append(line)
        except Exception:
            # Ignore file read issues; treat as no URLs
            pass
        return urls

    def ingest(self, file_path: str, **kwargs) -> List[Dict[str, Any]]:  # noqa: D401
        """Ingest YouTube video transcripts.

        Args:
            file_path: Path to optional text file containing URLs
            **kwargs: Plugin parameters
                      May include 'progress_callback' for progress reporting
        Returns:
            List of document chunks with metadata
        """
        video_url: Optional[str] = kwargs.get("video_url")
        language = language_code(str(kwargs.get("language") or "").strip() or "en")
        if not language:
            raise ValueError("Provide a subtitle language code, for example en, es, ca or eu.")
        chunk_duration: float = float(kwargs.get("chunk_duration", 60))
        proxy_url: Optional[str] = kwargs.get("proxy_url")
        # supplied by ingestion service
        file_url: str = kwargs.get("file_url", "")

        # Manual subtitle ingestion path (uploaded .srt file only)
        file_suffix = Path(file_path).suffix.lower()
        if file_suffix == ".srt":
            try:
                manual_content = _read_text_file(file_path).strip()
            except Exception as e:
                raise ValueError(f"Failed to read SRT subtitle file: {e}")

            if not manual_content:
                raise ValueError("Uploaded SRT subtitle file is empty.")

            self.report_progress(kwargs, 0, 1, "Parsing manual subtitles...")
            pieces = _parse_srt_content(manual_content)
            if not pieces:
                raise ValueError(
                    "Uploaded SRT subtitle file could not be parsed into subtitle segments."
                )

            video_id = _parse_youtube_url(video_url) if video_url else None
            chunk_objs = _chunk_transcript(pieces, chunk_duration)

            all_chunks: List[Dict[str, Any]] = []
            total = len(chunk_objs)
            for idx, c in enumerate(chunk_objs):
                cleaned_text = " ".join(c["text_parts"]).strip()
                original_text = " ".join(c["original_text_parts"]).strip()
                start_seconds = float(c.get("start", 0.0) or 0.0)
                end_seconds = float(c.get("end", start_seconds) or start_seconds)
                start_ts = _seconds_to_timestamp(start_seconds)
                end_ts = _seconds_to_timestamp(end_seconds)

                if video_id:
                    source_url = f"https://youtu.be/{video_id}?t={int(start_seconds)}"
                elif file_url:
                    source_url = file_url
                else:
                    source_url = "manual_subtitles"

                metadata = {
                    "ingestion_plugin": self.name,
                    "source_url": source_url,
                    "video_id": video_id or "",
                    "language": language,
                    "chunk_index": idx,
                    "chunk_count": total,
                    "start_time": start_seconds,
                    "end_time": end_seconds,
                    "start_timestamp": start_ts,
                    "end_timestamp": end_ts,
                    "chunk_duration_target": chunk_duration,
                    "original_text_sample": original_text[:200],
                    "file_url": file_url,
                    "retrieval_timestamp": datetime.utcnow().isoformat(),
                    "plugin_version": "1.1.0",
                    "subtitle_source": "uploaded_file",
                    "subtitle_format": "srt",
                }

                all_chunks.append({
                    "text": cleaned_text,
                    "metadata": metadata,
                })

            if not all_chunks:
                raise ValueError("No chunks produced from manual subtitle content.")

            self.report_progress(
                kwargs, 1, 1, f"Completed manual subtitle ingestion: {len(all_chunks)} chunks"
            )
            return all_chunks

        urls: List[str] = []
        if video_url:
            urls.append(video_url)
        else:
            urls.extend(self._extract_urls_from_file(file_path))

        if not urls:
            raise ValueError(
                "No video_url provided and no YouTube URLs found in file. Provide plugin param 'video_url' or upload a txt file containing URLs."
            )

        # Report initial progress
        self.report_progress(kwargs, 0, len(
            urls), f"Starting transcript extraction for {len(urls)} video(s)...")

        all_chunks: List[Dict[str, Any]] = []
        failures = []
        completed = 0
        for url_idx, url in enumerate(urls):
            video_id = _parse_youtube_url(url)
            if not video_id:
                failures.append(("", CaptionProblem("missing", language)))
                self.report_progress(
                    kwargs, url_idx + 1, len(urls), f"Skipped invalid URL: {url[:30]}...")
                continue  # skip invalid

            self.report_progress(kwargs, url_idx, len(
                urls), f"Fetching transcript for video {video_id}...")

            try:
                pieces, video_info = _fetch_transcript(
                    video_id, language, proxy_url,
                    allow_translation=kwargs.get("allow_auto_translation") is True,
                )
                chunk_objs = _chunk_transcript(pieces, chunk_duration)
                if not chunk_objs:
                    raise CaptionProblem("missing", language, video_info["caption_source_language"])
            except CaptionProblem as problem:
                failures.append((video_id, problem.with_traceback(None)))
                self.report_progress(kwargs, url_idx + 1, len(urls), str(problem))
                continue

            completed += 1
            # Build documents list for this video
            total = len(chunk_objs)
            for idx, c in enumerate(chunk_objs):
                cleaned_text = " ".join(c["text_parts"]).strip()
                original_text = " ".join(c["original_text_parts"]).strip()
                start_ts = _seconds_to_timestamp(
                    c["start"]) if c["start"] else "00:00:00,000"
                end_ts = _seconds_to_timestamp(
                    c["end"]) if c["end"] else start_ts

                # Generate YouTube URL with timestamp using standard format
                # Use youtu.be format with ?t= parameter for clean URLs
                timestamp_seconds = int(c["start"])
                youtube_url_with_timestamp = f"https://youtu.be/{video_id}?t={timestamp_seconds}"

                metadata = {
                    "ingestion_plugin": self.name,
                    "source_url": youtube_url_with_timestamp,
                    "video_id": video_id,
                    "video_title": video_info.get('title', 'Unknown'),
                    "caption_kind": video_info["caption_kind"],
                    "caption_source_language": video_info["caption_source_language"],
                    "language": language,
                    "chunk_index": idx,
                    "chunk_count": total,
                    "start_time": c["start"],
                    "end_time": c["end"],
                    "start_timestamp": start_ts,
                    "end_timestamp": end_ts,
                    "chunk_duration_target": chunk_duration,
                    "original_text_sample": original_text[:200],
                    "file_url": file_url,
                    "retrieval_timestamp": datetime.utcnow().isoformat(),
                    "plugin_version": "1.0.0",
                }

                all_chunks.append({
                    "text": cleaned_text,
                    "metadata": metadata,
                })

            # Report progress after each video
            self.report_progress(kwargs, url_idx + 1, len(urls),
                                 f"Processed video {video_id}: {total} chunks")

        callback = kwargs.get("stats_callback")
        if not failures and callable(callback):
            # A successful retry must clear any warning from the previous attempt.
            callback({"content_length": sum(len(c["text"]) for c in all_chunks)})
        if failures:
            # Preserve successful videos and expose partial outcomes after progress is reset.
            video, issue = next((f for f in failures if f[1].reason == "translation"), failures[0])
            summary = {
                "skipped": len(failures), "total": len(urls), "video": video,
                "reason": issue.reason, "requested": issue.requested, "source": issue.source,
            }
            if callable(callback):
                callback({
                    "content_length": sum(len(c["text"]) for c in all_chunks),
                    "caption_warning": summary,
                })
            if not all_chunks:
                raise issue
            for chunk in all_chunks:
                chunk["metadata"]["skipped_video_count"] = len(failures)

        self.report_progress(kwargs, len(urls), len(urls),
                             f"Imported {completed} of {len(urls)} video(s). Skipped {len(failures)}.")
        return all_chunks
