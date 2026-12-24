"""Existing Creator upload, listing and deletion routes."""

from fastapi import APIRouter, Request, File, UploadFile, Depends
from lamb.auth_context import AuthContext, get_auth_context
from .schemas import FileInfo, UploadFileResponse, DeleteFileResponse
from .common import current, security


router = APIRouter()


@router.get(
    "/files/list",
    tags=["File Management"],
    summary="List User Files",
    description="""Lists files (txt, json, md) in the authenticated user's dedicated directory.

Example Request:
```bash
curl -X GET 'http://localhost:8000/creator/files/list' \\
-H 'Authorization: Bearer <user_token>'
```

Example Success Response:
```json
[
  {
    "name": "document1.txt",
    "path": "1/document1.txt"
  },
  {
    "name": "notes.md",
    "path": "1/notes.md"
  }
]
```
    """,
    dependencies=[Depends(security)],
    response_model=list[FileInfo],
    responses={
    },
)
async def list_user_files(request: Request, auth: AuthContext = Depends(get_auth_context)):
    """Keep the original document-only selector separate from the image library."""
    from lamb.creator_files import documents
    from starlette.concurrency import run_in_threadpool
    return await run_in_threadpool(documents, auth.user["id"])


@router.post(
    "/files/upload",
    tags=["File Management"],
    summary="Upload File",
    description="""Uploads a file (txt, json, md) to the authenticated user's dedicated directory.

Example Request:
```bash
curl -X POST 'http://localhost:8000/creator/files/upload' \\
-H 'Authorization: Bearer <user_token>' \\
-F 'file=@/path/to/your/local/file.txt'
```

Example Success Response:
```json
{
  "path": "1/file.txt",
  "name": "file.txt"
}
```
    """,
    dependencies=[Depends(security)],
    response_model=UploadFileResponse,
    responses={
    },
)
async def upload_file(
    request: Request,
    file: UploadFile = File(...),
    auth: AuthContext = Depends(get_auth_context)
):
    """Upload a file to the authenticated user's directory."""
    from lamb.creator_files import save_document
    from starlette.concurrency import run_in_threadpool
    return await run_in_threadpool(save_document, current().STATIC_DIR, auth.user['id'], file.filename, file.file)


@router.delete(
    "/files/delete/{path:path}",
    tags=["File Management"],
    summary="Delete File",
    description="""Deletes a specific file belonging to the authenticated user.

Example Request:
```bash
# Assuming the file '1/document1.txt' exists and belongs to the user
curl -X DELETE 'http://localhost:8000/creator/files/delete/1/document1.txt' \\
-H 'Authorization: Bearer <user_token>'
```

Example Success Response:
```json
{
  "success": true,
  "message": "File deleted successfully"
}
```
    """,
    dependencies=[Depends(security)],
    response_model=DeleteFileResponse,
    responses={
    },
)
async def delete_file(request: Request, path: str, auth: AuthContext = Depends(get_auth_context)):
    """Reject referenced files and stale confirmations from the file manager."""
    from lamb.creator_files import delete_unused
    from starlette.concurrency import run_in_threadpool
    expected = getattr(request, "headers", {}).get("if-match")
    if expected is not None:
        expected = expected.strip('"')
    await run_in_threadpool(delete_unused, path, auth.user["id"], expected)
    return {"success": True, "message": "File deleted successfully"}
