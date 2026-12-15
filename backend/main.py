from fastapi import FastAPI, Request, status, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.concurrency import run_in_threadpool
from fastapi.openapi.utils import get_openapi
from fastapi.staticfiles import StaticFiles

from starlette.responses import Response, FileResponse, JSONResponse



from utils.main_helpers import helper_get_assistant_id, helper_get_all_assistants
from lamb.completions.facade_request import (
    OPENAPI as CHAT_OPENAPI, InvalidRequest as InvalidChatRequest, read_request as read_chat_request,
)


from lamb.main import app as lamb_app
from lamb.completions.main import run_lamb_assistant
import config


from contextlib import asynccontextmanager

import os
import time
import json
import uuid

import asyncio
import re
from datetime import datetime, timedelta
from lamb.database_manager import LambDatabaseManager
from creator_interface.main import router as creator_router, start_news_cache_refresh_loop, stop_news_cache_refresh_loop
from lamb.modules import discover_modules
from lamb.modules.storage import install_module_schema
from lamb.logging_config import get_logger

# Set up centralized logging
logger = get_logger(__name__, component="MAIN")
multimodal_logger = get_logger('multimodal', component="MAIN")


def _resolve_facade_identity(request: Request):
    """The key the caller presents on the OpenAI-compatible routes, or None.

    Access design of 13 December 2026, decisions 1 and 31: every call carries a key that names
    its assistants, and the system token opens nothing here. A key is live while it is active,
    unexpired, its owner enabled and, for a teacher's key, its organization has API access.
    """
    auth_header = request.headers.get("Authorization", "")
    if not auth_header.startswith("Bearer "):
        return None
    from lamb import access_keys
    return access_keys.from_bearer(LambDatabaseManager(), auth_header.split("Bearer ", 1)[1].strip())


# Lifespan context manager for startup and shutdown
@asynccontextmanager
async def lifespan(app: FastAPI):
    """Handle startup and shutdown events and schedule DB maintenance jobs."""
    # Startup
    logger.info("Starting LAMB application")
    from lamb.private_storage import data_root
    # Fail visibly before serving if storage would fall back to cwd or static.
    private_data_root = await asyncio.to_thread(data_root)
    from lamb.moodle.storage import migrate_legacy_cache
    await asyncio.to_thread(migrate_legacy_cache)

    # Run database migrations once at startup (idempotent — the
    # schema_version table ensures each migration only runs once even
    # across multiple workers).
    try:
        from lamb.migrations import MigrationRunner
        db = LambDatabaseManager()
        MigrationRunner(db).apply_all()
        from lamb.aac.frontend import get_mailbox
        get_mailbox()
        logger.info("Database migrations checked/applied successfully")
    except Exception as e:
        logger.error(f"Failed to run database migrations: {e}")
        raise

    discover_modules()
    logger.info("Activity modules discovered")
    
    # --- LOG: Check which modules were discovered ---
    from lamb.modules import get_all_modules
    discovered = get_all_modules()
    logger.info(f"Discovered {len(discovered)} module(s): {[m.name for m in discovered]}")

    # --- Fix file_evaluation FKs if mod tables were created with wrong lti_activities name ---
    try:
        from lamb.modules.file_evaluation.migrations import (
            repair_file_eval_schema_if_needed,
            ensure_mod_file_eval_student_name_column,
        )

        _db_pre = LambDatabaseManager()
        _conn_pre = _db_pre.get_connection()
        if _conn_pre is None:
            raise RuntimeError("Cannot verify assessment storage without a database connection")
        try:
            repair_file_eval_schema_if_needed(_conn_pre, _db_pre.table_prefix)
            ensure_mod_file_eval_student_name_column(_conn_pre)
            _conn_pre.commit()
        finally:
            _conn_pre.close()
    except Exception:
        logger.exception("Assessment schema verification failed. Check the activity table prefix "
                         "and ownership before serving assessment records.")
        raise

    # Each installed module must finish its idempotent schema setup before serving.
    for module in discovered:
        install_module_schema(db, module)

    # Module HTTP routers are registered on lamb.main:app (see lamb/main.py) so they
    # are reachable under /lamb/v1/modules/{name}/...

    await start_news_cache_refresh_loop()
    logger.info("News cache refresh loop started")

    # --- DB maintenance background tasks (asyncio-based, no external deps) ---
    try:
        # DB maintenance is OFF by default to avoid duplicate background jobs when using --reload in dev.
        db_scheduler_enabled = os.getenv('DB_MAINTENANCE_ENABLED', 'false').lower() == 'true'
        if db_scheduler_enabled:
            # parse checkpoint interval from DB_CHECKPOINT_CRON (supports '*/N' or plain minutes)
            def _parse_checkpoint_minutes(val: str) -> int:
                try:
                    if val.isdigit():
                        return int(val)
                    m = re.match(r'^\*/(\d+)$', (val or '').strip())
                    if m:
                        return int(m.group(1))
                except Exception:
                    pass
                return 30

            checkpoint_minutes = _parse_checkpoint_minutes(os.getenv('DB_CHECKPOINT_CRON', '*/30'))
            optimize_hour = int(os.getenv('DB_OPTIMIZE_HOUR', '3'))
            optimize_minute = int(os.getenv('DB_OPTIMIZE_MINUTE', '0'))
            vacuum_day = os.getenv('DB_VACUUM_DAY', 'sun').lower()
            vacuum_hour = int(os.getenv('DB_VACUUM_HOUR', '3'))
            vacuum_minute = int(os.getenv('DB_VACUUM_MINUTE', '30'))

            async def _checkpoint_loop():
                try:
                    while True:
                        logger.info("DB maintenance: running checkpoint_wal job")
                        try:
                            await run_in_threadpool(LambDatabaseManager().checkpoint_wal)
                        except Exception as e:
                            logger.error(f"DB checkpoint task error: {e}")
                        await asyncio.sleep(checkpoint_minutes * 60)
                except asyncio.CancelledError:
                    logger.info("DB checkpoint loop cancelled")
                    return

            async def _daily_optimize_loop():
                try:
                    while True:
                        now = datetime.now()
                        target = now.replace(hour=optimize_hour, minute=optimize_minute, second=0, microsecond=0)
                        if target <= now:
                            target += timedelta(days=1)
                        delay = (target - now).total_seconds()
                        await asyncio.sleep(delay)
                        logger.info("DB maintenance: running daily optimize (ANALYZE + PRAGMA optimize, skip VACUUM)")
                        try:
                            await run_in_threadpool(LambDatabaseManager().optimize_database, False)
                        except Exception as e:
                            logger.error(f"DB daily optimize task error: {e}")
                except asyncio.CancelledError:
                    logger.info("DB daily optimize loop cancelled")
                    return

            async def _weekly_vacuum_loop():
                try:
                    dow_map = {'mon':0,'tue':1,'wed':2,'thu':3,'fri':4,'sat':5,'sun':6}
                    target_dow = dow_map.get(vacuum_day[:3], 6)
                    while True:
                        now = datetime.now()
                        days_ahead = (target_dow - now.weekday() + 7) % 7
                        if days_ahead == 0:
                            target = now.replace(hour=vacuum_hour, minute=vacuum_minute, second=0, microsecond=0)
                            if target <= now:
                                days_ahead = 7
                                target += timedelta(days=7)
                        else:
                            target = (now + timedelta(days=days_ahead)).replace(hour=vacuum_hour, minute=vacuum_minute, second=0, microsecond=0)

                        delay = (target - now).total_seconds()
                        await asyncio.sleep(delay)
                        logger.info("DB maintenance: running weekly VACUUM (ANALYZE + VACUUM + PRAGMA optimize)")
                        try:
                            await run_in_threadpool(LambDatabaseManager().optimize_database, True)
                        except Exception as e:
                            logger.error(f"DB weekly vacuum task error: {e}")
                except asyncio.CancelledError:
                    logger.info("DB weekly vacuum loop cancelled")
                    return

            # start background tasks and keep references for shutdown
            tasks = [
                asyncio.create_task(_checkpoint_loop(), name='db_checkpoint_loop'),
                asyncio.create_task(_daily_optimize_loop(), name='db_daily_optimize_loop'),
                asyncio.create_task(_weekly_vacuum_loop(), name='db_weekly_vacuum_loop'),
            ]
            app.state.db_maintenance_tasks = tasks
            logger.info(f"DB maintenance tasks started (checkpoint every {checkpoint_minutes} min; daily-optimize: {optimize_hour}:{optimize_minute}; weekly-vacuum: {vacuum_day} {vacuum_hour}:{vacuum_minute})")
        else:
            logger.info("DB maintenance disabled by env var DB_MAINTENANCE_ENABLED")
    except Exception as e:
        logger.error(f"Failed to start DB maintenance tasks: {e}")
    # --- end background-tasks setup ---

    from lamb.storage_lifecycle import cleanup_loop
    storage_cleanup = asyncio.create_task(cleanup_loop(private_data_root), name='private_storage_cleanup')
    try:
        yield
    finally:
        storage_cleanup.cancel()
        await asyncio.gather(storage_cleanup, return_exceptions=True)

    # Shutdown
    logger.info("Shutting down LAMB application")

    # Stop DB maintenance scheduler / cancel asyncio background tasks if running
    try:
        # APScheduler instance of earlier versions; current code never sets it
        scheduler = getattr(app.state, 'db_maintenance_scheduler', None)
        if scheduler:
            logger.info("Shutting down DB maintenance scheduler (legacy)")
            try:
                scheduler.shutdown(wait=False)
            except Exception:
                logger.exception("Error stopping legacy DB scheduler")

        # Cancel asyncio background tasks created by our lifespan
        tasks = getattr(app.state, 'db_maintenance_tasks', None)
        if tasks:
            logger.info("Cancelling DB maintenance background tasks")
            for t in tasks:
                try:
                    t.cancel()
                except Exception:
                    logger.exception("Failed to cancel DB maintenance task")

            # Give tasks a short moment to finish cancellation
            try:
                await asyncio.gather(*tasks, return_exceptions=True)
            except Exception:
                logger.debug("Exception while awaiting DB maintenance tasks cancellation")

    except Exception as e:
        logger.error(f"Error shutting down DB scheduler/tasks: {e}")

    await stop_news_cache_refresh_loop()
    logger.info("News cache refresh loop stopped")

app = FastAPI(
    title="LAMB",
    description="Learning Assistant Manger and Builder (LAMB) https://lamb-project.org",
    version="0.1.0",
    # The schema lists every route of the installation; in production it is not served.
    docs_url=None if config.LAMB_ENVIRONMENT == "production" else "/docs",
    redoc_url=None if config.LAMB_ENVIRONMENT == "production" else "/redoc",
    openapi_url=None if config.LAMB_ENVIRONMENT == "production" else "/openapi.json",
    lifespan=lifespan
)

from lamb.document_static import DocumentAwareStaticFiles
app.mount("/static", DocumentAwareStaticFiles(directory="static"), name="static")
from lamb.aac.pack_loader import docs_root
app.mount("/agent-docs", StaticFiles(directory=str(docs_root())), name="agent_docs")

app.mount("/lamb", lamb_app)
app.include_router(creator_router, prefix="/creator", tags=["Creator"])

# Permalink proxy for Library Manager content (ACL-enforced)
from creator_interface.library_router import permalink_proxy_router  # noqa: E402
app.include_router(permalink_proxy_router, tags=["Library Permalinks"])


# --- Serve the new SvelteKit Frontend ---
# NOTE: This block is moved to the end of the file to ensure it runs AFTER all API routes.
# frontend_build_dir = "../frontend/build" # Relative to this file (backend/main.py)
# ... (rest of the original SPA block code is conceptually moved) ...
# --- End of original SPA block placeholder ---


def custom_openapi():
    if app.openapi_schema:
        return app.openapi_schema
    
    openapi_schema = get_openapi(
        title="LAMB API",
        version="0.1.0",
        description="Learning Assistants Manager and Builder (LAMB) https://lamb-project.org",
        routes=app.routes,
    )
    
    # Add lamb routes to the OpenAPI schema
    lamb_paths = {}
    for route in lamb_app.routes:
        if hasattr(route, 'path'):  # Check if it's a route with a path
            path = f"/lamb{route.path}"
            lamb_paths[path] = openapi_schema["paths"].get(route.path, {})
            
            # Only process if the route has methods
            if hasattr(route, 'methods'):
                for method in route.methods:
                    method_lower = method.lower()
                    lamb_paths[path][method_lower] = {
                        "summary": route.name if hasattr(route, 'name') else "",
                        "description": route.description if hasattr(route, 'description') else "",
                        "responses": getattr(route, 'responses', {}),
                        "tags": ["lamb"],
                    }
    
    openapi_schema["paths"].update(lamb_paths)
    
    app.openapi_schema = openapi_schema
    return app.openapi_schema

app.openapi = custom_openapi

# Administrators acting as a creator (#523): mark the request, audit its writes.
from lamb.services.takeover import TakeoverMiddleware
app.add_middleware(TakeoverMiddleware)

from lamb.browser_policy import ContentPolicy, Policy, receive_report, spa_page
app.add_middleware(ContentPolicy, policy=Policy.from_env())
app.add_api_route("/csp-report", receive_report, methods=["POST"], include_in_schema=False)

# Minimal CORS: allow everything (no credentials). Keep it tiny.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
    # Note: allow_credentials intentionally omitted (defaults to False) so '*' is valid.
)


# Add GZIP compression for better performance
# Removed because of buffering issues with streaming responses
# app.add_middleware(GZipMiddleware, minimum_size=1000)




def _module_chat_headers(full_path: str, request: Request) -> dict:
    """The student chat's pages get their content policy from the server: pictures and video from
    the sites listed for the activity's organization (access design, decisions 20 and 34)."""
    from lamb import media_policy
    sites = []
    page = full_path.rstrip("/")
    activity = request.query_params.get("activity", "")
    link = request.query_params.get("resource_link_id", "")
    query = None
    if page == "m/chat/student" and activity.isdigit():
        query = ("id=?", int(activity))
    elif page == "m/chat/dashboard" and link:
        query = ("resource_link_id=?", link)
    if query:
        db = LambDatabaseManager()
        from contextlib import closing
        with closing(db.get_connection()) as c:
            row = c.execute(f"SELECT organization_id FROM {db.table_prefix}lti_activities WHERE {query[0]}", (query[1],)).fetchone()
        if row:
            sites = media_policy.allowed_sites(db, row[0])
    return {"Content-Security-Policy": media_policy.page_csp(sites), "Referrer-Policy": "no-referrer",
            "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"}


def _get_assistant_capabilities(assistant: dict) -> dict:
    """
    Extract capabilities from assistant metadata

    Args:
        assistant: Assistant dictionary with api_callback field

    Returns:
        Capabilities dictionary with defaults
    """
    capabilities = {
        "vision": False,  # Default to False for backward compatibility
        "image_generation": False  # Support for image generation models
    }

    # Parse metadata from api_callback
    if assistant.get('api_callback'):
        try:
            metadata = json.loads(assistant['api_callback'])
            if metadata.get('capabilities'):
                capabilities.update(metadata['capabilities'])
        except json.JSONDecodeError:
            # Invalid JSON, keep defaults
            pass
        except Exception as e:
            # Any other error, keep defaults
            logger.warning(f"Error parsing assistant capabilities: {e}")

    return capabilities


@app.get("/v1/models")
@app.get("/models")
async def get_models(request: Request):
    """
    Get Available Models (Pipelines).

    Returns a list of available LAMB pipelines formatted similarly to the OpenAI models endpoint.
    This allows compatibility with tools expecting an OpenAI-like API structure.
    Requires API key authentication via the Authorization header.

    **Example curl:**
    ```bash
    curl -X GET "http://localhost:8000/v1/models" -H "Authorization: Bearer YOUR_API_KEY"
    ```

    **Example Response:**
    ```json
    {
      "object": "list",
      "data": [
        {
          "id": "model_id",
          "object": "model",
          "created": 1677609600,
          "owned_by": "lamb_v4"
        },
        {
          "id": "model_id",
          "object": "model",
          "created": 1677609600,
          "owned_by": "lamb_v4"
        }
      ]
    }
    ```
    """
  
    # Only published assistants (not deleted), and of those only what the key opens.
    identity = _resolve_facade_identity(request)
    if identity is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or missing API key")
    from lamb import access_keys
    db = LambDatabaseManager()
    call = access_keys.Call(db, identity, "models")
    allowed = access_keys.assistant_ids(db, identity)
    assistants = [a for a in helper_get_all_assistants(filter_deleted=True, filter_unpublished=True) if a["id"] in allowed]
    call.finish("completed", detail=f"{len(assistants)} listed")

    # Prepare response body
    response_body = {
        "object": "list",
        "data": [
            {
                "id": "lamb_assistant."+str(assistant["id"]),
                "object": "model",
                "created": int(time.time()),
                "owned_by": "lamb_v4",
                "parent": None,
                "capabilities": _get_assistant_capabilities(assistant),
                "pipeline": {"type": "pipe"}
            }
            for assistant in assistants
        ]
    }
    
    # Generate Request ID and set headers
    request_id = f"req_{uuid.uuid4()}"
    # CORSMiddleware will set the correct Access-Control-Allow-Origin header.
    # We only need to expose additional headers (already configured globally) and
    # include request-specific IDs here.
    headers = {"X-Request-Id": request_id}

    # Return JSONResponse with body and headers
    return JSONResponse(content=response_body, headers=headers)

 


@app.get("/v1")
# @app.get("/") # Remove this conflicting root route
# async def get_status(): ... # Remove or move this function if it conflicts with SPA serving

# It's generally better to have a dedicated /status or /health endpoint
@app.get("/status")
async def get_api_status():
    """
    Get API Status.

    Returns a simple status message indicating the API is running.

    **Example curl:**
    ```bash
    curl -X GET "http://localhost:8000/status"
    ```

    **Example Response:**
    ```json
    {
      "status": true
    }
    ```
    """
    return {"status": True}




@app.post("/v1/conversations")
async def create_api_conversation(request: Request):
    """Create a conversation under the caller's key, in the one store (access design, decision 15).
    Pass its id as conversation_id on /v1/chat/completions; read it back with GET."""
    identity = _resolve_facade_identity(request)
    if not identity:
        raise HTTPException(401, "An API key is required.")
    body = await request.json()
    assistant_id = int(helper_get_assistant_id(str(body.get("model", ""))))
    from lamb import access_keys, conversations
    db = LambDatabaseManager()
    if not access_keys.opens(db, identity, assistant_id):
        raise HTTPException(403, "This API key is not authorized for the requested assistant.")
    from contextlib import closing
    with closing(db.get_connection()) as c, c:
        conversation_id = conversations.new(c, db.table_prefix, identity, assistant_id)
    return {"id": conversation_id, "model": body["model"]}


@app.get("/v1/conversations/{conversation_id}")
async def read_api_conversation(conversation_id: str, request: Request):
    """The conversation as the key it belongs to reads it back: its messages, never its starting prompt."""
    identity = _resolve_facade_identity(request)
    if not identity:
        raise HTTPException(401, "An API key is required.")
    import sqlite3
    from contextlib import closing
    from lamb import conversations
    db = LambDatabaseManager()
    with closing(db.get_connection()) as c:
        c.row_factory = sqlite3.Row
        found = conversations.read(c, db.table_prefix, identity, conversation_id)
    if not found:
        raise HTTPException(404, "Conversation not found.")
    return found


@app.delete("/v1/conversations/{conversation_id}")
async def delete_api_conversation(conversation_id: str, request: Request):
    identity = _resolve_facade_identity(request)
    if not identity:
        raise HTTPException(401, "An API key is required.")
    import sqlite3
    from contextlib import closing
    from lamb import conversations
    db = LambDatabaseManager()
    with closing(db.get_connection()) as c, c:
        c.row_factory = sqlite3.Row
        if not conversations.remove(c, db.table_prefix, identity, conversation_id):
            raise HTTPException(404, "Conversation not found.")
    return {"deleted": True, "id": conversation_id}


@app.post("/v1/chat/completions", openapi_extra=CHAT_OPENAPI)
@app.post("/chat/completions", openapi_extra=CHAT_OPENAPI)
async def generate_openai_chat_completion(request: Request):
    """Call a LAMB assistant with a bearer key authorized for that assistant.

    Send `model` and `messages`. Each message has `role` and `content`. Use text or
    arrays of `text` and `image_url` parts. Legacy callers may replace `messages`
    with `prompt` or `params.prompt`. Set `stream` to true for server-sent events
    and optionally set `stream_options.include_usage`.

    For stored history send `conversation_id` and the new user message last.
    Stateless clients can use `return_prompt_context` and `prompt_context`.
    Multipart requests take a JSON `data` field or individual model, messages
    and stream fields. Images attach to the final user message.

    Unsupported fields such as `tools`, `temperature` and `max_tokens` return
    HTTP 400 with a field path in `error.param`. The instructor sets sampling
    on the assistant. Each successful request receives its own X-Request-Id.
    """

    # Auth: a key of LAMB that names its assistants (access design, decisions 1 and 31). Which
    # assistant it may call is checked below, once the assistant id is resolved from the model.
    facade_identity = _resolve_facade_identity(request)
    if facade_identity is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing API key",
        )

    multipart = request.headers.get("content-type", "").partition(";")[0].strip().lower() == "multipart/form-data"
    multimodal_logger.debug("=== NEW CHAT COMPLETIONS REQUEST ===")
    multimodal_logger.info("=== %s REQUEST DETECTED ===", "MULTIPART" if multipart else "JSON")
    try:
        transport_data = await read_chat_request(request, multipart=multipart)
    except InvalidChatRequest as exc:
        return JSONResponse(exc.envelope(), status_code=400)

    try:
        model = transport_data["model"]
        assistant_id = helper_get_assistant_id(model)
        logger.info(f"Processing assistant: {assistant_id}")

        # The key must open this assistant; the runner checks it again and records the refusal.
        from lamb import access_keys
        if not access_keys.opens(LambDatabaseManager(), facade_identity, int(assistant_id)):
            access_keys.refuse(LambDatabaseManager(), facade_identity, int(assistant_id))
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="This API key is not authorized for the requested assistant.",
            )

        common_headers = {
            "X-Request-Id": f"req_{uuid.uuid4()}",
            "Access-Control-Expose-Headers": "X-Request-Id",
            "Cache-Control": "no-cache",
        }
        stream = transport_data.get("stream", False)
        options = transport_data.get("stream_options")
        conversation_id = transport_data.get("conversation_id")
        if conversation_id is not None:
            from lamb.conversations import api_turn
            return await api_turn(LambDatabaseManager(), facade_identity, int(assistant_id), conversation_id,
                                  transport_data["messages"], stream=stream, model=model, headers=common_headers,
                                  include_usage=(options or {}).get("include_usage", False))

        from lamb.completions.conversation_bridge import facade_prompt_context
        context, export_context, messages = facade_prompt_context(transport_data, assistant_id, None)
        # Keep transport and identity fields outside connector input.
        request_data = {"model": model, "messages": messages, "stream": stream}
        if options is not None:
            request_data["stream_options"] = options
        return await run_lamb_assistant(
            request=request_data, assistant=assistant_id, headers=common_headers,
            conversation=None, prompt_context=context, return_prompt_context=export_context,
            key=facade_identity,
        )

    except HTTPException:
        # Auth/authorization decisions (401/403) must reach the client as-is,
        # not be reshaped into a 422 by the generic handler below.
        raise
    except Exception:
        # The stack trace is for the log. Until December 2026 it was also sent to the caller, so that
        # any key holder could read server paths and code from a failed request.
        logger.error("Error occurred in chat completions", exc_info=True)
        return Response(
            content=json.dumps({"error": {"message": "Internal server error", "type": "internal_server_error"}}),
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            media_type="application/json"
        )

# --- Serve the new SvelteKit Frontend (MOVED HERE) ---
frontend_build_dir = "../frontend/build" # Relative to this file (backend/main.py)
abs_frontend_build_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), frontend_build_dir))
frontend_index_html = os.path.join(abs_frontend_build_dir, 'index.html')

if os.path.isdir(abs_frontend_build_dir):
    logger.info(f"Frontend build directory found: {abs_frontend_build_dir}")

    # 1. Mount specific directories generated by SvelteKit build (e.g., app, img)
    # Adjust '/app' and 'app' based on your actual build output structure
    svelte_app_dir = os.path.join(abs_frontend_build_dir, "app")
    if os.path.isdir(svelte_app_dir):
        logger.info(f"Mounting SvelteKit assets from: {svelte_app_dir} at /app")
        app.mount("/app", StaticFiles(directory=svelte_app_dir), name="svelte_assets")
    else:
        logger.warning(f"SvelteKit app directory not found: {svelte_app_dir}")

    # For module-chat
    module_chat_dir = os.path.join(abs_frontend_build_dir, "m", "chat")
    module_chat_app_dir = os.path.join(module_chat_dir, "app")
    
    # LOG: Check if module-chat build exists
    if os.path.isdir(module_chat_dir):
        logger.info(f"✓ Module-chat build directory found at {module_chat_dir}")
        try:
            contents = os.listdir(module_chat_dir)
            logger.info(f"  Contents: {contents}")
        except Exception as e:
            logger.warning(f"  Could not list contents: {e}")
    else:
        logger.error(f"✗ Module-chat build directory NOT found at {module_chat_dir}")
        logger.error(f"  Available in frontend/build: {os.listdir(abs_frontend_build_dir)}")
    
    if os.path.isdir(module_chat_app_dir):
        logger.info(f"Mounting module-chat SvelteKit assets from: {module_chat_app_dir} at /m/chat/app")
        app.mount("/m/chat/app", StaticFiles(directory=module_chat_app_dir), name="module_chat_assets")
    else:
        logger.error(f"Module-chat app directory not found: {module_chat_app_dir}")

    # For module-file-eval
    module_file_eval_dir = os.path.join(abs_frontend_build_dir, "m", "file-eval")
    module_file_eval_app_dir = os.path.join(module_file_eval_dir, "app")

    if os.path.isdir(module_file_eval_app_dir):
        logger.info(f"Mounting module-file-eval assets from: {module_file_eval_app_dir} at /m/file-eval/app")
        app.mount("/m/file-eval/app", StaticFiles(directory=module_file_eval_app_dir), name="module_file_eval_assets")
    else:
        logger.info(f"Module-file-eval app directory not found (not built yet?): {module_file_eval_app_dir}")

    svelte_img_dir = os.path.join(abs_frontend_build_dir, "img")
    if os.path.isdir(svelte_img_dir):
        logger.info(f"Mounting images from: {svelte_img_dir} at /img")
        app.mount("/img", StaticFiles(directory=svelte_img_dir), name="svelte_images")
    else:
        logger.info(f"Image directory not found, skipping mount: {svelte_img_dir}")

    # RESTORE specific routes for root files
    favicon_path = os.path.join(abs_frontend_build_dir, "favicon.png")
    if os.path.isfile(favicon_path):
        @app.get("/favicon.png", include_in_schema=False)
        async def get_favicon():
            return FileResponse(favicon_path)
        logger.info(f"Serving favicon.png from: {favicon_path}")
    else:
        logger.warning(f"favicon.png not found: {favicon_path}")

    config_js_path = os.path.join(abs_frontend_build_dir, "config.js")
    if os.path.isfile(config_js_path):
        @app.get("/config.js", include_in_schema=False)
        async def get_config_js():
            # Ensure correct MIME type for JavaScript
            return FileResponse(config_js_path, media_type="application/javascript")
        logger.info(f"Serving config.js from: {config_js_path}")
    else:
        logger.warning(f"config.js not found: {config_js_path}")

    # Module SPAs: static/config.js is emitted next to index.html (not under app/), so it is not
    # covered by StaticFiles mounts at /m/chat/app and /m/file-eval/app. The catch-all would 404
    # paths like m/file-eval/config.js. Serve explicitly (same pattern as /config.js for root SPA).
    _minimal_lamb_config_js = b"window.LAMB_CONFIG = window.LAMB_CONFIG || {};\n"

    module_chat_config_js = os.path.join(module_chat_dir, "config.js")

    @app.get("/m/chat/config.js", include_in_schema=False)
    async def get_module_chat_config_js():
        if os.path.isfile(module_chat_config_js):
            return FileResponse(module_chat_config_js, media_type="application/javascript")
        logger.warning(
            "module-chat build has no config.js at %s; serving minimal inline LAMB_CONFIG",
            module_chat_config_js,
        )
        return Response(content=_minimal_lamb_config_js, media_type="application/javascript")

    if os.path.isfile(module_chat_config_js):
        logger.info(f"Serving module-chat config.js from: {module_chat_config_js}")
    else:
        logger.warning(
            "Add frontend/packages/module-chat/static/config.js and rebuild m/chat to persist config on disk."
        )

    module_file_eval_config_js = os.path.join(module_file_eval_dir, "config.js")

    @app.get("/m/file-eval/config.js", include_in_schema=False)
    async def get_module_file_eval_config_js():
        if os.path.isfile(module_file_eval_config_js):
            return FileResponse(module_file_eval_config_js, media_type="application/javascript")
        logger.warning(
            "module-file-eval build has no config.js at %s; serving minimal inline LAMB_CONFIG",
            module_file_eval_config_js,
        )
        return Response(content=_minimal_lamb_config_js, media_type="application/javascript")

    if os.path.isfile(module_file_eval_config_js):
        logger.info(f"Serving module-file-eval config.js from: {module_file_eval_config_js}")
    else:
        logger.warning(
            "Add frontend/packages/module-file-eval/static/config.js and rebuild m/file-eval to persist config on disk."
        )

    # 3. SPA Catch-all Route (Defined last to avoid overriding API routes)
    if os.path.isfile(frontend_index_html):
        logger.info(f"SPA index.html found: {frontend_index_html}. Enabling catch-all route.")
        @app.get("/{full_path:path}", include_in_schema=False)
        async def serve_spa(request: Request, full_path: str):
            # Skip API routes - let FastAPI handle these
            # Check against all known API prefixes
            api_prefixes = (
                'v1/', 'models', 'status', 'pipelines/', 'chat/', # General API routes
                'creator/',                                      # Creator interface routes
                'lamb/',                                         # LAMB core routes
                'docs', 'openapi.json', 'redoc'                   # FastAPI docs routes
            )
            # Also check for specific static files we serve from root
            static_files = ('favicon.png', 'config.js')

            if full_path.startswith(api_prefixes) or full_path in static_files:
                # Let FastAPI handle this path; if no specific route matches, it will 404.
                logger.debug(f"SPA Catch-all: Path '{full_path}' is an API route or static file, letting FastAPI handle.")
                # If FastAPI finds no matching route, it will handle the 404.
                # We need to explicitly return a 404 here if the intention is *not* to serve index.html
                # for unmatched API-like or static file paths.
                return Response(content=f"Resource not found at '{full_path}'", status_code=404)


            # Check if the path looks like a file extension commonly used for assets served by static mounts
            # e.g. /app/xxx.js, /img/yyy.png
            if '.' in full_path.split('/')[-1] and not full_path.endswith(".html"):
                 # Check if it's likely served by '/app' or '/img' mounts
                 if full_path.startswith(('app/', 'img/', 'm/chat/app/', 'm/file-eval/app/')):
                      # Let the StaticFiles mount handle this (FastAPI does this automatically if the route isn't matched)
                      logger.debug(f"SPA Catch-all: Path '{full_path}' looks like a mounted asset, letting StaticFiles handle.")
                      # Return 404 here because if we reached this point, StaticFiles didn't find it.
                      return Response(content=f"Static asset not found at '{full_path}'", status_code=404)
                 else:
                      # It looks like a file but isn't under a known static mount or API prefix
                      logger.debug(f"SPA Catch-all: Path '{full_path}' looks like an unhandled file, returning 404.")
                      return Response(content=f"File not found at '{full_path}'", status_code=404)
            else:
                # If the path doesn't look like a static file asset (or is .html) and wasn't an API/static path,
                # assume it's an SPA route and serve the main index.html file.
                if full_path.startswith("m/chat"):
                    module_chat_index = os.path.join(abs_frontend_build_dir, "m", "chat", "index.html")
                    if os.path.isfile(module_chat_index):
                        logger.debug(f"SPA Catch-all triggered for module-chat path: {full_path}. Serving m/chat/index.html")
                        return spa_page(request, module_chat_index, headers=_module_chat_headers(full_path, request))
                    else:
                        logger.warning(f"module-chat index.html not found at {module_chat_index}")

                if full_path.startswith("m/file-eval"):
                    module_fe_index = os.path.join(abs_frontend_build_dir, "m", "file-eval", "index.html")
                    if os.path.isfile(module_fe_index):
                        logger.debug(f"SPA Catch-all triggered for module-file-eval path: {full_path}. Serving m/file-eval/index.html")
                        return spa_page(request, module_fe_index)
                    else:
                        logger.warning(f"module-file-eval index.html not found at {module_fe_index}")

                logger.debug(f"SPA Catch-all triggered for path: {full_path}. Serving root index.html")
                return spa_page(request, frontend_index_html)
    else:
        logger.error(f"index.html not found in frontend build directory: {frontend_index_html}")

else:
    logger.warning(f"Frontend build directory not found, SPA serving disabled: {abs_frontend_build_dir}")
    # Optional: Add a simple fallback if the whole build dir is missing
    @app.get("/{full_path:path}", include_in_schema=False)
    async def frontend_build_missing(full_path: str):
         return Response(content="Frontend build directory not found. Build the frontend application.", status_code=404)

# --- End of MOVED Frontend Serve Block ---
