"""Authenticated previews and downloads for Creator's My files view."""
from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.responses import FileResponse

from lamb.auth_context import AuthContext, get_auth_context
from lamb import creator_files

router = APIRouter(tags=["File Management"])
PRIVATE = {"Cache-Control": "private, no-store", "Vary": "Authorization",
           "Content-Security-Policy": "default-src 'none'; sandbox", "X-Content-Type-Options": "nosniff"}


@router.get("/manage")
def list_personal_files(response: Response, auth: AuthContext = Depends(get_auth_context)):
    response.headers.update(PRIVATE)
    return {"files": creator_files.inventory(auth.user["id"])}


@router.get("/content/{path:path}")
def content(path: str, preview: bool = False, version: str | None = None,
            auth: AuthContext = Depends(get_auth_context)):
    """Downloads are attachments. Preview text is never interpreted as HTML."""
    file = creator_files.owned_file(path, auth.user["id"])
    if version is not None and creator_files.version(file.stat()) != version:
        raise HTTPException(412, "File changed. Reload the file list.")
    image = creator_files.IMAGES.get(file.suffix.lower())
    if preview and not image:
        from lamb import reference_files
        if reference_files.private(path):
            data = reference_files.read(file)[0].encode("utf-8")
        else:
            with file.open("rb") as stream:
                data = stream.read(creator_files.PREVIEW_BYTES + 1)
        headers = {**PRIVATE, "X-Preview-Truncated": str(len(data) > creator_files.PREVIEW_BYTES).lower()}
        return Response(data[:creator_files.PREVIEW_BYTES], media_type="text/plain", headers=headers)
    return FileResponse(file, filename=file.name, media_type=image or "application/octet-stream", headers=PRIVATE)
