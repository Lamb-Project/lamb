"""Deletion of a Creator's own file. The files were sources of single_file_rag."""

from fastapi import APIRouter, Request, Depends
from lamb.auth_context import AuthContext, get_auth_context
from .schemas import DeleteFileResponse
from .common import security


router = APIRouter()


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
