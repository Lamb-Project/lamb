"""An opt-in, request-scoped transcription tool for Creator."""
import asyncio
import tempfile
import threading

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from lamb.auth_context import AuthContext, get_auth_context
from lamb import transcription as speech

router = APIRouter(tags=["Transcription"])
PRIVATE = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"}
slots = threading.BoundedSemaphore(2)


def _providers(auth):
    org_id = auth.organization.get("id")
    if (auth.user.get("user_type") != "creator" or auth.user.get("auth_provider") == "team" or type(org_id) is not int
            or auth.user.get("organization_id") != org_id or auth.organization.get("status") == "suspended"):
        return {}
    return speech.configured(org_id)


@router.get("/providers")
def list_providers(auth: AuthContext = Depends(get_auth_context)):
    items = [provider.public() for provider in _providers(auth).values()]
    return JSONResponse({"providers": items}, headers=PRIVATE)


@router.post("/{provider_id}")
async def transcribe(provider_id: str, request: Request,
                     kind: str = Query(pattern=r"^[a-z0-9]{2,6}$"),
                     language: str | None = Query(None, pattern=r"^[a-z]{2}$"),
                     revision: str = Header(alias="X-Transcription-Revision", pattern=r"^[a-f0-9]{64}$"),
                     auth: AuthContext = Depends(get_auth_context)):
    """Receive a raw recording. No filename or recording is stored in Creator."""
    provider = _providers(auth).get(provider_id)
    if provider is None:
        raise HTTPException(404, "Speech service unavailable")
    info = provider.public()
    if revision != info["revision"]:
        raise HTTPException(409, "The service has changed. Check the destination before submitting.")
    if kind not in info["formats"] or request.headers.get("content-encoding", "identity") != "identity":
        raise HTTPException(415, "Unsupported recording format")
    limit = info["max_bytes"]
    length = request.headers.get("content-length")
    if length is not None:
        if not length.isascii() or not length.isdigit() or len(length) > 18:
            raise HTTPException(400, "Invalid content length")
        if int(length) > limit:
            raise HTTPException(413, "Recording too large")
    if not slots.acquire(blocking=False):
        raise HTTPException(429, "Too many active recordings")
    try:
        with tempfile.SpooledTemporaryFile(max_size=1_000_000, mode="w+b") as file:
            size = 0
            async with asyncio.timeout(300):
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > limit:
                        raise HTTPException(413, "Recording too large")
                    if chunk:
                        await run_in_threadpool(file.write, chunk)
            if not size or (length is not None and size != int(length)):
                raise HTTPException(400, "Empty or incomplete recording")
            await run_in_threadpool(speech.check_audio, file, kind, size)
            async with asyncio.timeout(1260):
                text = await speech.transcribe(provider, file, kind, language)
            return JSONResponse({"text": text}, headers=PRIVATE)
    except TimeoutError:
        raise HTTPException(504, "The transcription request timed out") from None
    finally:
        slots.release()
