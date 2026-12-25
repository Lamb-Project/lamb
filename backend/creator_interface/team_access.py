"""An explicit surface for Team sessions. Personal Creator routes stay closed by default."""
import re

from fastapi import HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from starlette.concurrency import run_in_threadpool

from lamb.database_manager import LambDatabaseManager
from lamb.services import takeover
from lamb.teams import service as teams
from lamb.teams.workspace import PREFIX, expired, resolve


# Matched FastAPI templates, never client-supplied paths or query strings.
MEMBER = {
    "POST /assistant/prompt-filters/preview",
    "PATCH /assistant/{assistant_id}/enabled",
    "GET /assistant/capabilities",
    "POST /assistant/create_assistant",
    "GET /assistant/get_assistant/{assistant_id}",
    "GET /assistant/get_assistants",
    "PUT /assistant/update_assistant/{assistant_id}",
    "DELETE /assistant/delete_assistant/{assistant_id}",
    "GET /assistant/export/{assistant_id}",
    "GET /assistant/defaults",
    "GET /knowledgebases/list",
    "GET /knowledgebases/user",
    "GET /knowledgebases/shared",
    "POST /knowledgebases",
    "GET /knowledgebases/kb/{kb_id}",
    "PATCH /knowledgebases/kb/{kb_id}",
    "DELETE /knowledgebases/kb/{kb_id}",
    "POST /knowledgebases/kb/{kb_id}/query",
    "POST /knowledgebases/kb/{kb_id}/files",
    "DELETE /knowledgebases/kb/{kb_id}/files/{file_id}",
    "PATCH /knowledgebases/kb/{kb_id}/files/{file_id}/metadata",
    "POST /knowledgebases/kb/{kb_id}/files/{file_id}/rebuild",
    "GET /knowledgebases/ingestion-plugins",
    "POST /knowledgebases/kb/{kb_id}/plugin-ingest-file",
    "POST /knowledgebases/kb/{kb_id}/plugin-ingest-base",
    "GET /knowledgebases/query-plugins",
    "POST /knowledgebases/kb/{kb_id}/documents",
    "DELETE /knowledgebases/kb/{kb_id}/documents/{item_id}",
    "GET /knowledgebases/kb/{kb_id}/documents/{item_id}/passages",
    "POST /knowledgebases/kb/{kb_id}/rebuild",
    "DELETE /knowledgebases/kb/{kb_id}/rebuild",
    "GET /knowledgebases/kb/{kb_id}/ingestion-jobs",
    "GET /knowledgebases/kb/{kb_id}/ingestion-jobs/{job_id}",
    "GET /knowledgebases/kb/{kb_id}/ingestion-status",
    "POST /knowledgebases/kb/{kb_id}/ingestion-jobs/{job_id}/retry",
    "POST /knowledgebases/kb/{kb_id}/ingestion-jobs/{job_id}/cancel",
    "POST /assistant/{assistant_id}/chat/completions",
    "GET /assistant/{assistant_id}/info",
    "GET /models",
    "POST /rubrics",
    "GET /rubrics",
    "GET /rubrics/public",
    "GET /rubrics/accessible",
    "GET /rubrics/{rubric_id}",
    "PUT /rubrics/{rubric_id}",
    "DELETE /rubrics/{rubric_id}",
    "POST /rubrics/{rubric_id}/duplicate",
    "POST /rubrics/import",
    "GET /rubrics/{rubric_id}/export/json",
    "GET /rubrics/{rubric_id}/export/markdown",
    "POST /rubrics/ai-generate",
    "POST /rubrics/{rubric_id}/ai-modify",
    "GET /prompt-templates/list",
    "GET /notepads",
    "POST /notepads",
    "GET /notepads/{notepad_id}",
    "PUT /notepads/{notepad_id}",
    "DELETE /notepads/{notepad_id}",
    "GET /prompt-templates/shared",
    "GET /prompt-templates/{template_id}",
    "POST /prompt-templates/create",
    "PUT /prompt-templates/{template_id}",
    "DELETE /prompt-templates/{template_id}",
    "POST /prompt-templates/{template_id}/duplicate",
    "POST /prompt-templates/export",
    "POST /assistant/{assistant_id}/tests/scenarios",
    "GET /assistant/{assistant_id}/tests/scenarios",
    "GET /assistant/{assistant_id}/tests/scenarios/{scenario_id}",
    "PUT /assistant/{assistant_id}/tests/scenarios/{scenario_id}",
    "DELETE /assistant/{assistant_id}/tests/scenarios/{scenario_id}",
    "POST /assistant/{assistant_id}/tests/run",
    "GET /assistant/{assistant_id}/tests/runs",
    "GET /assistant/{assistant_id}/tests/runs/{run_id}",
    "POST /assistant/{assistant_id}/tests/runs/{run_id}/evaluate",
    "GET /assistant/{assistant_id}/tests/evaluations",
    "GET /libraries/plugins",
    "POST /libraries/import",
    "POST /libraries",
    "GET /libraries",
    "GET /libraries/{library_id}",
    "PUT /libraries/{library_id}",
    "DELETE /libraries/{library_id}",
    "POST /libraries/{library_id}/upload",
    "POST /libraries/{library_id}/import-url",
    "POST /libraries/{library_id}/import-youtube",
    "GET /libraries/{library_id}/items",
    "GET /libraries/{library_id}/items/{item_id}",
    "GET /libraries/{library_id}/items/{item_id}/status",
    "DELETE /libraries/{library_id}/items/{item_id}",
    "GET /libraries/{library_id}/import-config",
    "PUT /libraries/{library_id}/import-config",
    "GET /libraries/{library_id}/export",
    "GET /docs/{org_id}/{library_id}/{item_id}/{subpath:path}",
    "GET /config/ingestion",
    "GET /me",
    "GET /files/list",
    "POST /files/upload",
    "DELETE /files/delete/{path:path}",
    "GET /user/current",
    "GET /lamb/assistant-sharing/shared-with-me",
    "GET /lamb/assistant-sharing/check-permission",
    "GET /teams/session",
    "DELETE /teams/session",
    "GET /assistant/{assistant_id}/chat/attachments",
    "GET /files/manage",
    "GET /files/content/{path:path}",
}
OWNER = {
    "PUT /assistant/publish/{assistant_id}",
    "PUT /knowledgebases/kb/{kb_id}/share",
    "PUT /rubrics/{rubric_id}/visibility",
    "PUT /rubrics/{rubric_id}/showcase",
    "PUT /prompt-templates/{template_id}/share",
    "PUT /notepads/{notepad_id}/sharing",
    "PUT /libraries/{library_id}/share",
    "GET /lamb/assistant-sharing/organization-users",
    "GET /lamb/assistant-sharing/shares/{assistant_id}",
    "PUT /lamb/assistant-sharing/shares/{assistant_id}",
}


def require_share_permission(db, workspace):
    """The owner must still be able to share under the host's ordinary rules."""
    from lamb.services.assistant_sharing_service import AssistantSharingService

    if (workspace.team["role"] != "owner" or not workspace.features.get("sharing_enabled", True)
            or not AssistantSharingService().check_sharing_permission(workspace.team["team_id"])):
        raise HTTPException(403, "Sharing is unavailable for this Team")
    with teams.connection(db) as (c, p):
        owner = c.execute(f"SELECT creator_user_id FROM {p}team_members WHERE id=?",
                          (workspace.team["member_id"],)).fetchone()
    if not owner or not owner[0] or not AssistantSharingService().check_sharing_permission(owner[0]):
        raise HTTPException(403, "Team owner cannot share")


def authorize(db, token, endpoint, params):
    auth = resolve(db, token)
    if auth.support_id and endpoint != "DELETE /teams/session":
        if not endpoint.startswith("GET ") or endpoint not in MEMBER:
            raise HTTPException(403, "Team support is read-only")
    owner = auth.team["role"] == "owner"
    if endpoint in OWNER:
        if not owner:
            raise HTTPException(403, "Only the Team owner may do this")
        # The Notepad route checks organization, Team and owner when granting.
        # It must still be possible to withdraw a share after a policy change.
        if not endpoint.startswith("PUT /assistant/publish/") and endpoint != "PUT /notepads/{notepad_id}/sharing":
            require_share_permission(db, auth)
    elif endpoint not in MEMBER:
        raise HTTPException(403, "This operation is outside the Team workspace")

    if "assistant_id" in params:
        try:
            assistant_id = int(params["assistant_id"])
        except (ValueError, TypeError):
            raise HTTPException(422, "Invalid assistant id")
        level = auth.can_access_assistant(assistant_id)
        if level == "none":
            raise HTTPException(404, "Assistant unavailable")
        if level != "owner" and not (endpoint.endswith("/chat/completions")
                or endpoint.endswith("/chat/attachments") or endpoint.endswith("/info")
                or endpoint == "GET /assistant/get_assistant/{assistant_id}"):
            raise HTTPException(403, "Shared assistant is read only")
        if not owner and endpoint.startswith(("DELETE /assistant/delete_assistant/", "PATCH /assistant/")):
            assistant = db.get_assistant_by_id_with_publication(assistant_id)
            if assistant and assistant["published"]:
                raise HTTPException(403, "Ask the Team owner to unpublish this assistant first")
    if "rubric_id" in params and not auth.is_host_creator:
        from lamb.evaluaitor.rubric_database import RubricDatabaseManager
        rubric = RubricDatabaseManager().get_rubric_by_id(params["rubric_id"], auth.user["email"])
        if not rubric or rubric["owner_email"] != auth.user["email"]:
            raise HTTPException(404, "Rubric unavailable")
    if "kb_id" in params:
        access = auth.can_access_kb(params["kb_id"])
        if access == "none":
            raise HTTPException(404, "Knowledge base unavailable")
        if access != "owner" and not (endpoint.endswith("/query") or endpoint == "GET /knowledgebases/kb/{kb_id}"):
            raise HTTPException(403, "Shared knowledge base is read only")
        if access == "shared" and not auth.is_host_creator:
            raise HTTPException(404, "Knowledge base unavailable")
    return auth


def record(db, auth, name, params, status):
    # No uploaded contents, filenames, user prompts, invitation codes or chat turns.
    target = "/".join(str(v) for key, v in params.items()
                      if key.endswith("_id") and re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", str(v)))
    if auth.created_id and re.fullmatch(r"[\w-]{1,120}", auth.created_id):
        target = (target + "/" if target else "") + auth.created_id
    with teams.connection(db, write=True) as (c, p):
        teams.event(c, p, auth.team, name, target or None, status)


async def team_request(request: Request, response: Response):
    """Only requests authenticated here can resolve a Team as the acting resource owner."""
    raw = request.headers.get("authorization", "")
    scheme, _, token = raw.partition(" ")
    if scheme.lower() != "bearer" or not token.startswith(PREFIX):
        yield
        return
    if len(request.headers.getlist("authorization")) != 1:
        raise expired()
    route = request.scope["route"]
    endpoint = request.method + " " + route.path.removeprefix("/creator")
    db = LambDatabaseManager()
    params = request.path_params
    auth = await run_in_threadpool(authorize, db, token, endpoint, params)
    if auth.support_id:
        # Audit the administrator against the support record. Store the route
        # template so filenames, question text and request bodies stay out.
        path = f"/creator/teams/{auth.team['team_id']}" + route.path.removeprefix("/creator")
        await run_in_threadpool(takeover.audit_request, {"id": auth.support_id}, request.method, path)
    request.state.team_auth = auth
    response.headers["Cache-Control"] = "private, no-store"
    status = 500
    try:
        yield
        status = response.status_code or route.status_code or 200
    except RequestValidationError:
        status = 422
        raise
    except HTTPException as error:
        status = error.status_code
        raise
    finally:
        if (request.method != "GET" or auth.team["kind"] == "student") and endpoint != "DELETE /teams/session":
            await run_in_threadpool(record, db, auth, route.name, params, status)
