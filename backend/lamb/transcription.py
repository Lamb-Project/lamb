"""Server-selected speech services. Each recording goes to one explicit destination."""
import hashlib
import json
import os
from pathlib import Path
from typing import Literal
import wave

import httpx
from fastapi import HTTPException
from pydantic import BaseModel, Field, HttpUrl, SecretStr, TypeAdapter, model_validator


MIME = {"wav": "audio/wav", "mp3": "audio/mpeg", "m4a": "audio/mp4", "ogg": "audio/ogg",
        "webm": "audio/webm", "flac": "audio/flac"}
MAX_RESPONSE = 2 * 1024 * 1024


class Provider(BaseModel):
    model_config = {"extra": "forbid", "strict": True}

    id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,47}$")
    label: str = Field(min_length=1, max_length=80)
    organizations: list[int] = Field(min_length=1)
    api: Literal["whisper.cpp", "openai"]
    endpoint: HttpUrl
    api_key: SecretStr | None = None
    model: str | None = Field(default=None, min_length=1, max_length=128)
    max_mb: int = Field(default=24, ge=1, le=256)

    @model_validator(mode="after")
    def check_configuration(self):
        url = self.endpoint
        if url.username or url.password or url.query or url.fragment or not url.host:
            raise ValueError("Use a service endpoint without credentials or query values")
        if not self.label.strip() or any(org < 1 for org in self.organizations):
            raise ValueError("Provide a label and valid organizations")
        if self.api == "openai" and not (self.model or "").strip():
            raise ValueError("Select an explicit transcription model")
        if self.api == "whisper.cpp" and self.model is not None:
            raise ValueError("whisper.cpp selects its model at server startup")
        if self.api_key and url.scheme != "https" and url.host not in ("localhost", "127.0.0.1", "[::1]"):
            raise ValueError("Use HTTPS for credentials")
        return self

    def public(self):
        # The revision invalidates a stale choice if the previous ID is repointed.
        public = {"id": self.id, "label": self.label, "destination": str(httpx.URL(str(self.endpoint)).copy_with(path="/")),
                  "model": self.model, "max_bytes": self.max_mb * 1_000_000,
                  "formats": ["wav"] if self.api == "whisper.cpp" else list(MIME)}
        revision = json.dumps([public, self.api, str(self.endpoint)], sort_keys=True)
        return {**public, "revision": hashlib.sha256(revision.encode()).hexdigest()}


def configured(organization_id):
    """No global fallback, no discovery requests and no user-supplied URLs."""
    filename = os.getenv("LAMB_TRANSCRIPTION_FILE")
    if not filename:
        return {}
    try:
        path = Path(filename)
        if not path.is_absolute() or path.stat().st_size > 65536 or not path.is_file():
            raise ValueError("Invalid provider file")
        providers = TypeAdapter(list[Provider]).validate_json(path.read_bytes())
        if len(set(p.id for p in providers)) != len(providers):
            raise ValueError("Provider IDs must be unique")
        return {p.id: p for p in providers if organization_id in p.organizations}
    except (ValueError, OSError):
        # Validation errors can contain actual credentials. Do not log or echo the document.
        raise HTTPException(503, "Transcription settings are unavailable") from None


def check_audio(file, kind, size):
    """Recognize the advertised container. Decoding is left to the chosen service."""
    file.seek(0)
    header = file.read(16)
    file.seek(0)
    if kind == "wav":
        try:
            with wave.open(file, "rb") as wav:
                if wav.getnframes() < 1 or wav.getnframes() * wav.getnchannels() * wav.getsampwidth() > size:
                    raise wave.Error("Missing data")
                if not wav.readframes(1):
                    raise wave.Error("Empty recording")
        except (wave.Error, EOFError, ValueError, OverflowError):
            raise HTTPException(415, "Invalid PCM WAV file") from None
        finally:
            file.seek(0)
        return
    matches = {
        "mp3": header.startswith(b"ID3") or (len(header) > 1 and header[0] == 255 and header[1] & 0xE0 == 0xE0),
        "flac": header.startswith(b"fLaC"), "ogg": header.startswith(b"OggS"),
        "webm": header.startswith(b"\x1aE\xdf\xa3"), "m4a": header[4:8] == b"ftyp"
    }
    if size < 16 or not matches.get(kind):
        raise HTTPException(415, "The file does not match the audio format")


async def transcribe(provider, file, kind, language):
    fields = {"response_format": "json"}
    if provider.api == "openai":
        fields["model"] = provider.model
    if language:
        fields["language"] = language
    elif provider.api == "whisper.cpp":
        fields["language"] = "auto"
    headers = {"Accept-Encoding": "identity"}
    if provider.api_key:
        headers["Authorization"] = "Bearer " + provider.api_key.get_secret_value()
    # Do not forward the original filename, Creator headers or organization.
    upload = {"file": ("recording." + kind, file, MIME[kind])}
    try:
        async with httpx.AsyncClient(follow_redirects=False, trust_env=False,
                                     timeout=httpx.Timeout(1200.0, connect=10.0, write=60.0)) as client:
            async with client.stream("POST", str(provider.endpoint), headers=headers,
                                     data=fields, files=upload) as response:
                if response.status_code == 429:
                    raise HTTPException(429, "Speech service busy")
                if response.status_code == 413:
                    raise HTTPException(413, "Recording exceeds service limit")
                response.raise_for_status()
                if response.headers.get("content-encoding", "identity") != "identity":
                    raise ValueError("Unexpected encoding")
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(body) + len(chunk) > MAX_RESPONSE:
                        raise ValueError("Transcript response too large")
                    body.extend(chunk)
                result = json.loads(body)
                if not isinstance(result, dict) or not isinstance(result.get("text"), str):
                    raise ValueError("Unexpected transcription reply")
                text = result["text"].strip()
                if not text:
                    raise HTTPException(422, "No speech was transcribed")
                text.encode("utf-8")
                return text
    except httpx.TimeoutException:
        raise HTTPException(504, "Speech service timed out") from None
    except (httpx.HTTPError, ValueError, RecursionError, OSError):
        raise HTTPException(502, "Could not obtain a transcript from the selected service") from None
