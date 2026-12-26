"""
Creator Interface Router for Evaluaitor (Rubrics)
Direct business logic layer - no HTTP proxying.
"""

import logging
import json
import re
from urllib.parse import quote
from typing import Dict, Optional, Any, Literal
from pydantic import BaseModel, Field
from datetime import datetime

from fastapi import APIRouter, HTTPException, Depends, Query, Form, UploadFile, File, Request
from fastapi.security import HTTPBearer
# Note: Security is kept for backward compat but get_current_creator_user now uses AuthContext
from fastapi.responses import JSONResponse, Response


# Import business logic functions
from lamb.creation_request import CreationRequest
from lamb.evaluaitor import rubric_service
from lamb.evaluaitor.rubric_database import RubricChanged
from lamb.evaluaitor.ai_generator import generate_rubric_ai
from creator_interface.request_data import invalid, read_object, text_fields
from lamb.auth_context import allows_organization_shares, AuthContext, get_auth_context

# Initialize security context for dependency injection
security = HTTPBearer()

# Initialize router
router = APIRouter()

# Set up logger
logger = logging.getLogger(__name__)


# Dependency functions — now delegates to AuthContext
async def get_current_creator_user(auth: AuthContext = Depends(get_auth_context)) -> Dict[str, Any]:
    """Get current authenticated creator user via AuthContext"""
    return auth.user


def _rubric_download_disposition(filename: str) -> str:
    """Keep Unicode in RFC 5987 form and a safe ASCII fallback for older clients."""
    fallback = re.sub(r'[^A-Za-z0-9._-]', '_', filename)
    # Keep filename last for the existing frontend download helper's parser.
    return f"attachment; filename*=UTF-8''{quote(filename, safe='')}; filename=\"{fallback}\""


# Rubric CRUD Endpoints

@router.post("")
async def create_rubric(
    request: Request,
    title: str = Form(...),
    description: str = Form(""),
    subject: str = Form(""),
    gradeLevel: str = Form(""),
    scoringType: str = Form("points"),
    maxScore: float = Form(10.0),
    criteria: str = Form(...),  # JSON string
    auth: AuthContext = Depends(get_auth_context)
):
    """
    Create a new rubric

    POST /creator/rubrics
    """
    try:
        creator_user = auth.user

        # Parse criteria JSON
        criteria_data = json.loads(criteria)

        # Prepare metadata
        metadata = {
            "subject": subject,
            "gradeLevel": gradeLevel
        }

        # Call business logic function
        creation = CreationRequest.read(request, creator_user, 'rubric.create', [title, description, metadata, scoringType, maxScore, criteria_data])
        result = rubric_service.create_rubric_logic(
            title=title,
            description=description,
            metadata=metadata,
            criteria=criteria_data,
            scoring_type=scoringType,
            max_score=maxScore,
            user_email=creator_user['email'],
            organization_id=creator_user.get('organization_id', 1),
            **({'creation': creation} if creation else {})
        )
        from lamb.teams.workspace import created
        created(getattr(request.state, "team_auth", None), (result.get("rubric") or {}).get("rubric_id"))
        return result

    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="Invalid criteria JSON")
    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    except Exception as e:
        logger.error(f"Error creating rubric: {e}")
        raise HTTPException(status_code=500, detail="Failed to create rubric")


class RubricListQuery(BaseModel):
    limit: int = Field(10, ge=1, le=100)
    offset: int = Field(0, ge=0, lt=2**63)
    subject: Optional[str] = Field(None, max_length=256)
    grade_level: Optional[str] = Field(None, max_length=256)
    search: Optional[str] = Field(None, max_length=256)
    is_shared: Optional[bool] = None
    sort_by: Optional[Literal["name", "created_at", "updated_at"]] = None
    sort_order: Literal["asc", "desc"] = "desc"
    page_info: bool = False


@router.get("")
def list_rubrics(
    tab: Literal["my", "templates"] = "my",
    query: RubricListQuery = Depends(),
    auth: AuthContext = Depends(get_auth_context)
):
    """Filter owned rubrics or the public gallery. The name sort uses the rubric title."""
    if tab == "templates":
        return list_public_rubrics(query=query, auth=auth)
    return rubric_service.list_rubrics_logic(user_email=auth.user["email"], **query.model_dump())


@router.get("/public")
def list_public_rubrics(
    query: RubricListQuery = Depends(),
    auth: AuthContext = Depends(get_auth_context)
):
    """Public rubrics from the current organization and the system gallery."""
    organization_id = auth.user.get("organization_id")
    if not organization_id:
        raise HTTPException(status_code=400, detail="User not associated with an organization")
    return rubric_service.list_public_rubrics_logic(
        organization_id=organization_id, include_organization=allows_organization_shares(auth), **query.model_dump())


@router.get("/accessible")
def get_accessible_rubrics(
    limit: int = Query(50, ge=1, le=200),
    search: Optional[str] = Query(None, max_length=256),
    offset: int = Query(0, ge=0, lt=2**63),
    page_info: bool = Query(False),
    selected_id: Optional[str] = Query(None, max_length=128),
    sort_by: Literal["name", "created_at", "updated_at"] = Query("updated_at"),
    sort_order: Literal["asc", "desc"] = Query("desc"),
    auth: AuthContext = Depends(get_auth_context)
):
    """List rubrics an assistant may use. Enable page_info for one searchable page and the saved selection."""
    organization_id = auth.user.get("organization_id")
    if not organization_id:
        raise HTTPException(400, "User not associated with an organization")
    if not page_info and (offset or selected_id or sort_by != "updated_at" or sort_order != "desc"):
        raise HTTPException(422, "Set page_info=true for paging, sorting or a saved selection")
    try:
        return rubric_service.accessible_rubrics(
            auth.user["email"], organization_id, limit=limit, search=search, offset=offset,
            sort_by=sort_by, sort_order=sort_order, page_info=page_info, selected_id=selected_id,
            include_organization=allows_organization_shares(auth)
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Could not load the assistant rubric picker")
        raise HTTPException(503, "Unable to load available rubrics. Try again.") from exc


@router.get("/{rubric_id}")
async def get_rubric(
    rubric_id: str,
    request: Request,
    auth: AuthContext = Depends(get_auth_context)
):
    """
    Get a specific rubric

    GET /creator/rubrics/{rubric_id}
    """
    try:
        creator_user = auth.user

        result = rubric_service.get_rubric_logic(
            rubric_id=rubric_id,
            user_email=creator_user['email']
        )

        return result

    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        logger.error(f"Error getting rubric {rubric_id}: {e}")
        raise HTTPException(status_code=500, detail="Failed to get rubric")


@router.put("/{rubric_id}")
async def update_rubric(
    rubric_id: str,
    request: Request,
    title: str = Form(...),
    description: str = Form(""),
    subject: str = Form(""),
    gradeLevel: str = Form(""),
    scoringType: str = Form("points"),
    maxScore: float = Form(10.0),
    criteria: str = Form(...),  # JSON string
    auth: AuthContext = Depends(get_auth_context)
):
    """
    Update an existing rubric

    PUT /creator/rubrics/{rubric_id}
    """
    try:
        creator_user = auth.user

        # Parse criteria JSON
        criteria_data = json.loads(criteria)

        # First, get the existing rubric to preserve createdAt
        existing_rubric = rubric_service.get_rubric_logic(
            rubric_id=rubric_id,
            user_email=creator_user['email']
        )
        
        # Extract existing metadata
        existing_metadata = {}
        if existing_rubric and 'rubric_data' in existing_rubric:
            rubric_data_obj = existing_rubric['rubric_data']
            if isinstance(rubric_data_obj, str):
                rubric_data_obj = json.loads(rubric_data_obj)
            existing_metadata = rubric_data_obj.get('metadata', {})

        # Prepare metadata, preserving createdAt
        submitted = await request.form()
        metadata = dict(existing_metadata)
        metadata.setdefault("createdAt", datetime.now().isoformat())
        if "subject" in submitted:
            metadata["subject"] = subject
        if "gradeLevel" in submitted:
            metadata["gradeLevel"] = gradeLevel

        # Call business logic
        result = rubric_service.update_rubric_logic(
            rubric_id=rubric_id,
            title=title,
            description=description,
            metadata=metadata,
            criteria=criteria_data,
            scoring_type=scoringType,
            max_score=maxScore,
            user_email=creator_user['email'],
            expected_revision=submitted.get("revision", existing_rubric.get("revision")),
        )

        return result

    except RubricChanged as exc:
        raise HTTPException(409, detail=str(exc)) from exc
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="Invalid criteria JSON")
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    except Exception as e:
        logger.error(f"Error updating rubric {rubric_id}: {e}")
        raise HTTPException(status_code=500, detail="Failed to update rubric")


@router.put("/{rubric_id}/visibility")
async def update_rubric_visibility(
    rubric_id: str,
    request: Request,
    is_public: bool = Form(...),
    auth: AuthContext = Depends(get_auth_context)
):
    """
    Update rubric visibility

    PUT /creator/rubrics/{rubric_id}/visibility
    """
    try:
        creator_user = auth.user

        result = rubric_service.update_rubric_visibility_logic(
            rubric_id=rubric_id,
            is_public=is_public,
            user_email=creator_user['email'],
            user_id=creator_user['id']
        )

        return result

    except ValueError as e:
        raise HTTPException(status_code=403, detail=str(e))
    except Exception as e:
        logger.error(f"Error updating rubric visibility {rubric_id}: {e}")
        raise HTTPException(status_code=500, detail="Failed to update rubric visibility")


@router.put("/{rubric_id}/showcase")
async def update_rubric_showcase(
    rubric_id: str,
    is_showcase: bool = Form(...),
    creator_user: Dict[str, Any] = Depends(get_current_creator_user)
):
    """
    Update rubric showcase status (admin only)

    PUT /creator/rubrics/{rubric_id}/showcase
    """
    try:
        # Check admin status
        from lamb.database_manager import LambDatabaseManager
        db = LambDatabaseManager()
        system_org = db.get_organization_by_slug("lamb")
        if not system_org:
            raise HTTPException(status_code=403, detail="Admin access required")

        admin_role = db.get_user_organization_role(system_org['id'], creator_user['id'])
        if admin_role != 'admin':
            raise HTTPException(status_code=403, detail="Admin access required")

        # Update showcase status
        from lamb.evaluaitor.rubric_database import RubricDatabaseManager
        db_manager = RubricDatabaseManager()
        success = db_manager.set_showcase_status(
            rubric_id=rubric_id,
            is_showcase=is_showcase,
            admin_email=creator_user['email']
        )

        if not success:
            raise HTTPException(status_code=404, detail="Rubric not found")

        return {"success": True, "is_showcase": is_showcase}

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating rubric showcase {rubric_id}: {e}")
        raise HTTPException(status_code=500, detail="Failed to update rubric showcase status")


@router.delete("/{rubric_id}")
async def delete_rubric(
    rubric_id: str,
    creator_user: Dict[str, Any] = Depends(get_current_creator_user)
):
    """
    Delete a rubric

    DELETE /creator/rubrics/{rubric_id}
    """
    try:
        rubric_service.delete_rubric_logic(
            rubric_id=rubric_id,
            user_email=creator_user['email']
        )

        return {"success": True}

    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        logger.error(f"Error deleting rubric {rubric_id}: {e}")
        raise HTTPException(status_code=500, detail="Failed to delete rubric")


@router.post("/{rubric_id}/duplicate")
async def duplicate_rubric(
    request: Request,
    rubric_id: str,
    creator_user: Dict[str, Any] = Depends(get_current_creator_user)
):
    """
    Duplicate a rubric as template

    POST /creator/rubrics/{rubric_id}/duplicate
    """
    try:
        creation = CreationRequest.read(request, creator_user, 'rubric.duplicate', rubric_id)
        result = rubric_service.duplicate_rubric_logic(
            rubric_id=rubric_id,
            user_email=creator_user['email'],
            organization_id=creator_user.get('organization_id', 1),
            **({'creation': creation} if creation else {})
        )
        from lamb.teams.workspace import created
        created(getattr(request.state, "team_auth", None), (result.get("rubric") or {}).get("rubric_id"))
        return result

    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        logger.error(f"Error duplicating rubric {rubric_id}: {e}")
        raise HTTPException(status_code=500, detail="Failed to duplicate rubric")


# Import/Export Endpoints

@router.post("/import")
async def import_rubric(
    request: Request,
    file: UploadFile = File(...),
    creator_user: Dict[str, Any] = Depends(get_current_creator_user)
):
    """
    Import a rubric from JSON file

    POST /creator/rubrics/import
    """
    try:
        # Read file content
        content = await file.read()

        import hashlib
        creation = CreationRequest.read(request, creator_user, 'rubric.import', [file.filename, hashlib.sha256(content).hexdigest()])
        result = rubric_service.import_rubric_logic(
            file_content=content,
            filename=file.filename,
            user_email=creator_user['email'],
            organization_id=creator_user.get('organization_id', 1),
            **({'creation': creation} if creation else {})
        )
        from lamb.teams.workspace import created
        created(getattr(request.state, "team_auth", None), (result.get("rubric") or {}).get("rubric_id"))
        return result

    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    except Exception as e:
        logger.error(f"Error importing rubric: {e}")
        raise HTTPException(status_code=500, detail="Failed to import rubric")


@router.get("/{rubric_id}/export/json")
async def export_rubric_json(
    rubric_id: str,
    auth: AuthContext = Depends(get_auth_context)
):
    """
    Export rubric as JSON file

    GET /creator/rubrics/{rubric_id}/export/json
    """
    try:
        creator_user = auth.user

        rubric_data, filename = rubric_service.export_rubric_json_logic(
            rubric_id=rubric_id,
            user_email=creator_user['email']
        )

        # Return JSON response with file headers
        return JSONResponse(
            content=rubric_data,
            headers={
                "Content-Disposition": _rubric_download_disposition(filename),
                "Content-Type": "application/json"
            }
        )

    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        logger.error(f"Error exporting rubric {rubric_id} as JSON: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to export rubric: {str(e)}")


@router.get("/{rubric_id}/export/markdown")
async def export_rubric_markdown(
    rubric_id: str,
    auth: AuthContext = Depends(get_auth_context)
):
    """
    Export rubric as Markdown document

    GET /creator/rubrics/{rubric_id}/export/markdown
    """
    try:
        creator_user = auth.user

        markdown_content, filename = rubric_service.export_rubric_markdown_logic(
            rubric_id=rubric_id,
            user_email=creator_user['email']
        )

        # Return Markdown response
        return Response(
            content=markdown_content,
            media_type="text/markdown",
            headers={
                "Content-Disposition": _rubric_download_disposition(filename),
                "Content-Type": "text/markdown"
            }
        )

    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        logger.error(f"Error exporting rubric {rubric_id} as markdown: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to export rubric: {str(e)}")


# AI Integration Endpoints

@router.post("/ai-generate")
async def ai_generate_rubric(request: Request, auth: AuthContext = Depends(get_auth_context)):
    """
    Generate a rubric using AI (preview only, does not save)

    POST /creator/rubrics/ai-generate
    
    Request body (JSON):
        {
            "prompt": "User's natural language request",
            "language": "en" (optional: en, es, eu, ca),
            "model": "gpt-4o-mini" (optional override)
        }
    
    Response:
        {
            "success": true/false,
            "rubric": { ... complete rubric JSON ... },
            "markdown": "# Rubric Title\n\n...",
            "explanation": "AI's explanation",
            "prompt_used": "Complete prompt (for debugging)",
            // OR if failed:
            "error": "Error message",
            "raw_response": "...",
            "allow_manual_edit": true/false
        }
    """
    try:
        creator_user = auth.user

        # Parse JSON body
        body = await read_object(request)
        text_fields(body, "prompt", "language")
        if body.get("model") is not None:
            text_fields(body, "model")
        prompt = body.get('prompt')
        language = body.get('language', 'en')
        model = body.get('model')
        
        if not prompt or not prompt.strip():
            invalid("prompt", "Provide instructions for generating the rubric.")

        def generate():
            return generate_rubric_ai(user_prompt=prompt, user_email=creator_user['email'],
                                      language=language, model=model)

        creation = CreationRequest.read(request, creator_user, 'rubric.generate', [prompt, language, model])
        if creation is None:
            return generate()
        from lamb.database_manager import LambDatabaseManager
        from lamb.evaluaitor.drafts import generate_once
        from starlette.concurrency import run_in_threadpool
        return await run_in_threadpool(generate_once, LambDatabaseManager(), creation, generate)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error generating rubric with AI: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to generate rubric with AI: {str(e)}")


@router.post("/{rubric_id}/ai-modify")
def ai_modify_rubric(
    request: Request,
    rubric_id: str,
    prompt: str = Form(..., min_length=10, max_length=1000),
    creator_user: Dict[str, Any] = Depends(get_current_creator_user)
):
    """Preview a revision of an accessible saved rubric. The usual PUT saves it."""
    from lamb.evaluaitor.ai_generator import AIRubricGenerator

    # This route uses a blocking model client, so FastAPI runs it in a worker.
    instruction = prompt.strip()
    if len(instruction) < 10:
        raise HTTPException(status_code=422, detail="Provide at least 10 characters of instructions")
    try:
        rubric = rubric_service.get_rubric_logic(rubric_id, creator_user["email"])
    except ValueError:
        raise HTTPException(status_code=404, detail="Rubric not found or access denied") from None
    if not rubric:
        raise HTTPException(status_code=404, detail="Rubric not found or access denied")

    creation = CreationRequest.read(request, creator_user, 'rubric.modify', [rubric_id, instruction])
    if creation:
        from lamb.database_manager import LambDatabaseManager
        from lamb.evaluaitor.drafts import generate_once
        from lamb.evaluaitor.rubric_revision import validated_revision

        def preview():
            # Report a failure as a result. The number then stays settled and the next try uses a new one.
            try:
                return AIRubricGenerator(creator_user["email"]).preview_revision(rubric, instruction)
            except Exception as exc:
                logger.warning("Rubric revision failed (%s)", type(exc).__name__)
                return {"success": False, "error": "Could not generate a valid rubric revision"}

        return generate_once(LambDatabaseManager(), creation, preview,
                             reopen=lambda draft, explanation: validated_revision(rubric, draft, explanation))

    try:
        generator = AIRubricGenerator(creator_user["email"])
    except Exception:
        raise HTTPException(status_code=503, detail="Rubric generation unavailable") from None
    try:
        return generator.preview_revision(rubric, instruction)
    except Exception as exc:
        logger.warning("Rubric revision failed (%s)", type(exc).__name__)
        raise HTTPException(status_code=502, detail="Could not generate a valid rubric revision") from None
