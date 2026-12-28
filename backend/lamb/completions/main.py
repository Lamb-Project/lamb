from fastapi import APIRouter, HTTPException, Depends
from lamb.completions.prompt_starters import rag_prompt_starters
from fastapi.responses import StreamingResponse, Response
from lamb.completions import fixed_document
from lamb.completions.fixed_document import RequiredSourceError
from lamb.completions.image_input import ModelRefusal
from lamb.knowledge import figures
from fastapi.security import HTTPBearer
bearer_security = HTTPBearer()
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from typing import Any, Dict, Optional, Tuple
import importlib
import os
import glob
from lamb.database_manager import LambDatabaseManager
import json
from lamb.logging_config import get_logger
from lamb.auth_context import AuthContext, get_optional_auth_context
from lamb.completions.task_routing import require_chat_request
from lamb.completions.provider_error import IncompleteStream, MissingModelKey, ProviderFailure, upstream_error
from utils.langsmith_config import traceable_llm_call
import asyncio
import time
import uuid

# Set up logger for completions module
logger = get_logger('lamb.completions', component="API")

router = APIRouter(tags=["completions"])
security = HTTPBearer()
db_manager = LambDatabaseManager()

@router.get("/list")
async def list_processors_and_connectors(
    auth: Optional[AuthContext] = Depends(get_optional_auth_context)
):
    """
    List available Prompt Processors, Connectors, and RAG processors with their supported features
    Organization-aware: returns models enabled for the user's organization if authenticated
    
    Extended response includes:
    - Connector metadata (description, capabilities)
    - Model metadata (display_name, description, capabilities, forced_capabilities)
    - Backward compatible: available_llms still returns list of model IDs
    """
    pps = load_plugins('pps')
    connectors = load_plugins('connectors')
    rag_processors = load_plugins('rag')
    from lamb.services.assistant_config_rules import OLD_RAG
    
    # Determine assistant_owner (user email) from AuthContext for organization-aware model lists
    assistant_owner = auth.user['email'] if auth else None
    if assistant_owner:
        logger.info(f"Fetching capabilities for user: {assistant_owner}")
    
    # Get available LLMs for each connector (organization-aware if assistant_owner is set)
    connector_info = {}
    for connector_name, connector_module in connectors.items():
        module = importlib.import_module(f"lamb.completions.connectors.{connector_name}")
        available_llms = []
        models_with_metadata = []
        connector_metadata = {}
        
        # Get connector metadata if available
        if hasattr(module, 'get_connector_metadata'):
            try:
                connector_metadata = module.get_connector_metadata()
            except Exception as e:
                logger.warning(f"Could not get connector metadata for {connector_name}: {e}")
        
        # Get available LLMs
        if hasattr(module, 'get_available_llms'):
            get_llms_func = getattr(module, 'get_available_llms')
            
            # Call with assistant_owner if function signature supports it
            try:
                if asyncio.iscoroutinefunction(get_llms_func):
                    available_llms = await get_llms_func(assistant_owner=assistant_owner)
                else:
                    available_llms = get_llms_func(assistant_owner=assistant_owner)
            except TypeError:
                # Function doesn't accept assistant_owner parameter (e.g., bypass connector)
                if asyncio.iscoroutinefunction(get_llms_func):
                    available_llms = await get_llms_func()
                else:
                    available_llms = get_llms_func()
        
        # Get models with full metadata if available (extended API)
        if hasattr(module, 'get_available_llms_with_metadata'):
            try:
                get_meta_func = getattr(module, 'get_available_llms_with_metadata')
                if asyncio.iscoroutinefunction(get_meta_func):
                    models_with_metadata = await get_meta_func(assistant_owner=assistant_owner)
                else:
                    models_with_metadata = get_meta_func(assistant_owner=assistant_owner)
            except TypeError:
                try:
                    if asyncio.iscoroutinefunction(get_meta_func):
                        models_with_metadata = await get_meta_func()
                    else:
                        models_with_metadata = get_meta_func()
                except Exception as e:
                    logger.warning(f"Could not get model metadata for {connector_name}: {e}")
            except Exception as e:
                logger.warning(f"Could not get model metadata for {connector_name}: {e}")
        
        # Build connector info (backward compatible + extended)
        connector_info[connector_name] = {
            "name": connector_name,
            "available_llms": available_llms,  # Backward compatible: list of model IDs
        }
        
        # Add extended metadata if available
        if connector_metadata:
            connector_info[connector_name]["metadata"] = connector_metadata
        if models_with_metadata or available_llms:
            from .generation_options import accepts_temperature
            known = {row["id"]: row for row in models_with_metadata}
            for model in available_llms:
                known.setdefault(model, {"id": model})
            connector_info[connector_name]["models"] = [
                {**row, "accepts_temperature": connector_name in ("openai", "ollama")
                 and accepts_temperature(model)}
                for model, row in known.items()
            ]
    
    return {
        "prompt_processors": list(pps.keys()),
        "connectors": connector_info,
        "rag_processors": [name for name in rag_processors if name not in OLD_RAG],
        "rag_prompt_starters": rag_prompt_starters(name for name in rag_processors if name not in OLD_RAG)
    }

def bearer_key(credentials: HTTPAuthorizationCredentials = Depends(bearer_security)):
    """The key of LAMB the caller presents. The system token is not one.

    Until December 2026 this route took the system token (and before the June 2026 audit, any
    bearer at all), and ran its own copy of the pipeline without a call record.
    """
    from lamb import access_keys
    key = access_keys.from_bearer(db_manager, (credentials.credentials or "").strip())
    if key is None:
        raise HTTPException(status_code=401, detail="Invalid authentication token")
    return key


@router.post("/")
@traceable_llm_call(name="lamb_completion_pipeline", run_type="chain", tags=["lamb", "completion"])
async def create_completion(
    request: Dict[str, Any],
    assistant: int,
    key=Depends(bearer_key),
):
    """Run an assistant with an OpenAI-compatible body: the same runner, checks and call record
    as /v1/chat/completions. The key must open the assistant."""
    from lamb import access_keys
    if not access_keys.opens(db_manager, key, assistant):
        access_keys.refuse(db_manager, key, assistant)
        raise HTTPException(status_code=403, detail="This API key is not authorized for the requested assistant.")
    return await run_lamb_assistant(request, assistant, key=key)

def get_assistant_details(assistant: int) -> Any:
    """
    Fetch the assistant details from the database.
    """
    assistant_details = db_manager.get_assistant_by_id(assistant)
    if not assistant_details:
        logger.error(f"Assistant with ID '{assistant}' not found")
        raise HTTPException(status_code=404, detail=f"Assistant with ID '{assistant}' not found")
    return assistant_details


def _provider_for_connector(connector: str) -> str | None:
    """Map connector name to provider string used in model_pricing table."""
    return {"openai": "openai", "anthropic": "anthropic"}.get(connector)


def _free(plugin_config: dict, owner: str) -> bool:
    """The model of this call has no price in LAMB, so it spends nothing."""
    provider, model = _provider_for_connector(plugin_config["connector"]), plugin_config.get("llm")
    if not provider:
        return True
    if (provider, model) in db_manager.priced_models():
        return False
    # Another model answers instead of one that the organization does not offer, and it can have a price.
    from lamb.completions.org_config_resolver import OrganizationConfigResolver
    offered = OrganizationConfigResolver(owner).get_provider_config(provider) or {}
    return model in (offered.get("models") or [])


def _check_quota(assistant_id: int, assistant_details, free: bool = False) -> None:
    """Raise HTTP 429 if the assistant has exceeded its configured cost limit or is blocked in quota alerts."""
    # First check the new fast checking table
    is_under_quota = db_manager.check_assistant_quota(assistant_id, free=free)
    if not is_under_quota:
        raise HTTPException(
            status_code=429,
            detail={
                "error": {
                    "message": "This assistant has been blocked due to exceeding its usage quota.",
                    "type": "quota_exceeded",
                    "code": "assistant_quota_exceeded"
                }
            }
        )

    if free:
        return

    # Legacy check for quota defined in metadata (assistant_details.metadata)
    try:
        metadata = json.loads(assistant_details.metadata or "{}")
    except Exception:
        return  # malformed metadata — skip check silently

    quota = metadata.get("quota", {})
    if not quota.get("enabled"):
        return

    limit = float(quota.get("cost_limit_usd") or 0)
    if not limit:
        return  # zero and blank are no limit

    spent = db_manager.get_assistant_cost_usd(assistant_id)
    if spent >= limit:
        raise HTTPException(
            status_code=429,
            detail={
                "error": {
                    "message": f"This assistant has reached its usage quota (${float(limit):.2f} USD).",
                    "type": "quota_exceeded",
                    "code": "assistant_quota_exceeded"
                }
            }
        )

def parse_plugin_config(assistant_details) -> Dict[str, str]:
    """
    Parse the metadata field from the assistant record.
    Expects a JSON string with keys: prompt_processor, connector, llm, rag_processor.
    """
    try:
        # Handle empty string case by defaulting to an empty JSON object
        if not assistant_details.metadata or assistant_details.metadata.strip() == '':
            logger.warning(f"Empty metadata for assistant {assistant_details.id}, using default values")
            callback = {}
        else:
            callback = json.loads(assistant_details.metadata)
    except Exception as e:
        logger.error(f"Failed to parse metadata for assistant {assistant_details.id}: {e}")
        raise HTTPException(status_code=400, detail=f"Assistant metadata cannot be parsed: {e}")

    # Set default values if keys are missing
    defaults = {
        "prompt_processor": "simple_augment",
        "connector": "",
        "llm": "",
        "rag_processor": ""
    }
    
    # Apply defaults for missing keys
    for key in defaults:
        if key not in callback:
            callback[key] = defaults[key]
            logger.info(f"Using default {key}={defaults[key]} for assistant {assistant_details.id}")

    return callback

def resolve_completion_config(assistant, preference):
    from lamb.completions.org_config_resolver import OrganizationConfigResolver
    # Debug bypass is an explicit diagnostic connector, not a fallback provider.
    if preference.get('connector') == 'bypass':
        return dict(preference)
    try:
        resolver = OrganizationConfigResolver(assistant.owner)
        installed = set(load_plugins("connectors"))
        if "model_role" in preference:
            resolved = resolver.resolve_model_for_completion(
                requested_provider=preference.get("connector"),
                available_providers=installed, model_role=preference["model_role"])
        else:
            resolved = resolver.resolve_model_for_completion(
                preference.get("llm"), preference.get("connector"), available_providers=installed)
    except ValueError as error:
        raise HTTPException(503, str(error))
    logger.info('Completion model resolution: preferred=%s/%s effective=%s/%s',
                preference.get('connector'), preference.get('llm'), resolved['provider'], resolved['model'])
    return {**preference, 'connector': resolved['provider'], 'llm': resolved['model']}


def load_and_validate_plugins(plugin_config: Dict[str, str]) -> Tuple[Dict[str, Any], Dict[str, Any], Dict[str, Any]]:
    """
    Load plugin modules and verify that the requested plugins exist.
    """
    pps = load_plugins('pps')
    connectors = load_plugins('connectors')
    rag_processors = load_plugins('rag')

    if plugin_config["prompt_processor"] not in pps:
        logger.error(f"Prompt processor '{plugin_config['prompt_processor']}' not found")
        raise HTTPException(status_code=400, detail=f"Prompt processor '{plugin_config['prompt_processor']}' not found")
    if plugin_config["connector"] not in connectors:
        logger.error(f"Connector '{plugin_config['connector']}' not found")
        raise HTTPException(status_code=400, detail=f"Connector '{plugin_config['connector']}' not found")
    if plugin_config["rag_processor"] and plugin_config["rag_processor"] not in rag_processors:
        logger.error(f"RAG processor '{plugin_config['rag_processor']}' not found")
        raise HTTPException(status_code=400, detail=f"RAG processor '{plugin_config['rag_processor']}' not found")

    return pps, connectors, rag_processors

def _check_required_source(processor, result):
    # A vector search may legitimately return zero matches. These two processors
    # promise a particular document, which may have changed since configuration.
    kind = {"single_file_rag": "file", "rubric_rag": "rubric"}.get(processor)
    if kind is None:
        return
    if isinstance(result, dict) and not result.get("error"):
        # A rubric can be inserted in either the user or the system prompt.
        fields = ("context", "system_context") if processor == "rubric_rag" else ("context",)
        if any(isinstance(result.get(field), str) and result[field].strip() for field in fields):
            return
    # The plugin's error can contain private paths, identifiers or parser output.
    raise RequiredSourceError(f"The required {kind} is unavailable or empty. Ask the assistant owner to check it.")


async def get_rag_context(request: Dict[str, Any], rag_processors: Dict[str, Any], rag_processor: str, assistant_details: Any) -> Any:
    """
    If a RAG processor is specified, process the RAG context using the plugin.
    Supports both sync and async RAG processors.
    """
    if rag_processor:
        logger.info("Processing RAG request")
        messages = request.get('messages', [])
        rag_func = rag_processors[rag_processor]
        
        # Check if the RAG processor is async
        if asyncio.iscoroutinefunction(rag_func):
            logger.debug(f"RAG processor '{rag_processor}' is async, awaiting...")
            rag_context = await rag_func(messages=messages, assistant=assistant_details, request=request)
        else:
            logger.debug(f"RAG processor '{rag_processor}' is sync, calling in a thread...")
            # It may wait for the old KB Server. Other chats go on meanwhile.
            rag_context = await asyncio.to_thread(rag_func, messages=messages, assistant=assistant_details, request=request)
        
        _check_required_source(rag_processor, rag_context)
        logger.debug("RAG context prepared by %s", rag_processor)
        return rag_context
    logger.debug("No RAG processor requested")
    return None

def process_completion_request(request: Dict[str, Any], assistant_details: Any, plugin_config: Dict[str, str], rag_context: Any, pps: Dict[str, Any],
                               document: Any = None) -> Any:
    """
    Process the prompt using the specified prompt processor and return prepared messages.
    """
    logger.info("Processing completion request")
    messages = pps[plugin_config["prompt_processor"]](request=request, assistant=assistant_details, rag_context=rag_context)
    # The workflow owns the base instruction message for every processor. Legacy
    # processors may still emit it; collapse exact duplicates and preserve their
    # separate, turn-specific system messages. No filter runs on assembled content.
    base = assistant_details.system_prompt or ""
    # A plugin that places its content at the end of the system prompt (the rubric, #577) extends that one
    # message: the instructions are never sent twice.
    # The fixed document goes between them (#663): a rubric ends with the line that asks for the score.
    extra = rag_context.get("system_context") if isinstance(rag_context, dict) else None

    def ending_with(*parts):
        parts = [part for part in parts if part]
        return "\n\n".join(([base.rstrip()] if base.rstrip() else []) + parts) if parts else base

    emitted = ending_with(extra)
    owned = ending_with(document and fixed_document.as_instructions(document), extra)
    if owned:
        messages = [{"role": "system", "content": owned}] + [
            message for message in messages
            if not (message.get("role") == "system" and message.get("content") in (base, emitted))
        ]
    if (plugin_config.get("rag_processor") == "single_file_rag" and isinstance(rag_context, dict)
            and rag_context.get("reference_picture")):
        from lamb.reference_files import with_picture
        messages = with_picture(messages, rag_context["reference_picture"])
    logger.debug("Prepared %d messages", len(messages))
    return messages

def load_plugins(plugin_type: str) -> Dict[str, Any]:
    """
    Dynamically load plugins from the specified directory
    plugin_type can be 'pps', 'connectors', or 'rag'
    """
    plugins = {}
    plugin_dir = os.path.join(os.path.dirname(__file__), plugin_type)

    def _is_plugin_enabled(module_name: str) -> bool:
        """
        Temporary plugin governance for connectors/rag via env vars.
        Accepted values:
        - DISABLE -> plugin disabled
        - ENABLE -> plugin enabled
        Any other value falls back to ENABLE.
        """
        if plugin_type not in {"connectors", "rag"}:
            return True

        env_var_name = f"PLUGIN_{module_name.upper()}"
        env_value = os.getenv(env_var_name, "ENABLE").upper().strip()

        if env_value == "DISABLE":
            logger.info(
                "Skipping %s plugin '%s' via %s=DISABLE",
                plugin_type,
                module_name,
                env_var_name
            )
            return False

        if env_value != "ENABLE":
            logger.warning(
                "Unknown %s value '%s' for %s. Supported values: ENABLE|DISABLE. Treating as ENABLE.",
                env_var_name,
                env_value,
                module_name
            )

        return True
    
    # Get all .py files in the directory
    plugin_files = glob.glob(os.path.join(plugin_dir, "*.py"))
    
    for plugin_file in plugin_files:
        if "__init__" in plugin_file:
            continue
            
        module_name = os.path.basename(plugin_file)[:-3]  # Remove .py
        if not _is_plugin_enabled(module_name):
            continue

        try:
            module = importlib.import_module(f"lamb.completions.{plugin_type}.{module_name}")
            if plugin_type == 'pps' and hasattr(module, 'prompt_processor'):
                plugins[module_name] = module.prompt_processor
            elif plugin_type == 'connectors' and hasattr(module, 'llm_connect'):
                plugins[module_name] = module.llm_connect
            elif plugin_type == 'rag' and hasattr(module, 'rag_processor'):
                plugins[module_name] = module.rag_processor
        except Exception as e:
            logger.error(f"Error loading plugin {module_name}: {str(e)}")            
    return plugins


async def run_lamb_assistant(
    request: Dict[str, Any],
    assistant: int,  # now expect only an assistant id as int
    headers: Optional[Dict[str, str]] = None,
    conversation=None,
    prompt_context=None,
    return_prompt_context=False,
    *,
    key,
    scenario_snapshot: dict | None = None,
    defer_stream_finish: bool = False,
    show_figures: bool = False,
):
    """
    Implements a non WS version of create completion.

    ``show_figures`` is for a reader that can open the figures an answer links to (lamb.figure_links).
    ``key`` is the access key the call is made with (lamb.access_keys): the activity's for the
    student chat and file evaluation, the Creator session's for the Creator chat, a teacher's
    or an administrator's for the OpenAI-compatible routes. It must open the assistant. The
    call leaves one line in the call log, closed as completed, interrupted, refused or failed.
    Retrieves the assistant, applies plugins, and calls the connector.
    Returns a format compatible with OpenAI API, including headers.
    Assumes the connector (like openai.py) returns OpenAI-compatible output.
    """
    final_headers = headers if headers is not None else {}
    from lamb import access_keys
    call = access_keys.Call(db_manager, key, "chat", assistant_id=int(assistant),
                            conversation_id=getattr(conversation, "id", None))
    if not access_keys.opens(db_manager, key, assistant):
        call.finish("refused", detail=access_keys.NOT_OPENED)
        raise HTTPException(status_code=403, detail="This key does not open this assistant.")

    try:
        require_chat_request(request)
        assistant_details = get_assistant_details(assistant)
        logger.debug("Run assistant %s", assistant)
        from lamb import service_log
        org_id = assistant_details.organization_id
        with service_log.monitor(db_manager, org_id, "model", reason="configuration"):
            plugin_config = resolve_completion_config(assistant_details, parse_plugin_config(assistant_details))

        # Debug bypass: override connector to show what the LLM would see.
        # Only honored when called via the creator interface (user-authenticated).
        # The raw /v1/chat/completions endpoint never passes this flag.
        answering = plugin_config["connector"]
        if request.get("debug_bypass"):
            logger.info(f"Debug bypass enabled for assistant {assistant}")
            plugin_config["connector"] = "bypass"
            plugin_config["llm"] = "debug-bypass"

        # Only the internal saved-test runner requests a snapshot. Capture
        # the same resolved settings that this call uses before preprocessing.
        if scenario_snapshot is not None:
            scenario_snapshot.update({
                "system_prompt": (assistant_details.system_prompt or "")[:500],
                "debug_bypass": bool(request.get("debug_bypass")),
                **{name: plugin_config.get(name, "") for name in
                   ("llm", "connector", "rag_processor", "prompt_processor")},
            })
            if "temperature" in plugin_config:
                scenario_snapshot["temperature"] = plugin_config["temperature"]

        connector = plugin_config["connector"]
        # Ollama has a token ledger even without a price or a dollar quota.
        provider = "ollama" if connector == "ollama" else _provider_for_connector(connector)
        call.note(organization_id=assistant_details.organization_id, model=plugin_config.get("llm"),
                  provider=provider or connector)
        if connector != "ollama":
            _check_quota(assistant, assistant_details, free=_free(plugin_config, assistant_details.owner))

        from .conversation_state import prepare_assistant, PromptContext
        if return_prompt_context and prompt_context is None and conversation is None:
            from .conversation_state import has_prior_answer
            if has_prior_answer(request.get("messages", [])):
                raise HTTPException(409, "Continuation requires initialized prompt context or a saved conversation.")
            prompt_context = PromptContext()
        assistant_details = prepare_assistant(assistant_details, plugin_config, request, conversation,
                                              prompt_context=prompt_context)
        if return_prompt_context and prompt_context is not None:
            # Ensure an exported context can be accepted again before any provider call.
            PromptContext.from_payload(prompt_context.export())
        with service_log.monitor(db_manager, org_id, "connector", reason="configuration"):
            pps, connectors, rag_processors = load_and_validate_plugins(plugin_config)
        document = await fixed_document.for_completion(plugin_config, assistant_details, conversation)
        # Only the two saved chats can open a source. Never trust a flag in the caller's request.
        from lamb import figure_links
        from lamb.knowledge.documents import enabled as documents_enabled
        link_documents = show_figures and documents_enabled(plugin_config)
        if show_figures and not link_documents:
            # A teacher can switch access off between turns. Keep the titles in the saved history.
            request = {**request, "messages": [
                {**m, "content": figure_links.document_words(m["content"])}
                if m.get("role") == "assistant" and isinstance(m.get("content"), str) else m
                for m in request["messages"]]}
        rag_request = {**request, "_cited_documents": link_documents}
        rag_context = await get_rag_context(rag_request, rag_processors, plugin_config["rag_processor"], assistant_details)
        if show_figures and isinstance(rag_context, dict) and rag_context.get("linked_context"):
            rag_context = {**rag_context, "context": rag_context["linked_context"]}
        messages = process_completion_request(request, assistant_details, plugin_config, rag_context, pps, document)
        if document:
            await fixed_document.check_window(plugin_config, assistant_details, messages)
        found = rag_context.get("figures") if isinstance(rag_context, dict) else None
        if found and await asyncio.to_thread(figures.wanted, db_manager, org_id, plugin_config, answering):
            messages = await asyncio.to_thread(figures.attach, messages, found, preview=connector != answering,
                                               links=show_figures)
        stream = request.get("stream", False)
        llm = plugin_config.get("llm") # Get LLM from config

        logger.debug(f"Calling connector '{connector}' with stream={stream}, llm={llm}")

        # Get the connector function
        connector_func = service_log.monitored_connector(db_manager, org_id, connectors[connector])

        # Call the connector function, passing all necessary arguments
        # The openai.py connector expects: messages, stream, body (original request), llm, assistant_owner
        # Pull the preset from the stored assistant, never from chat input.
        sampling = {}
        if connector in ("openai", "ollama") and "temperature" in plugin_config:
            sampling["temperature_preset"] = plugin_config["temperature"]
        try:
            llm_response = await connector_func(
                messages=messages,
                stream=stream,
                body=request, # Pass the original request dict as body
                llm=llm,
                assistant_owner=assistant_details.owner,
                **sampling,
            )
        except (HTTPException, MissingModelKey, ProviderFailure):
            raise
        except Exception as problem:
            raise upstream_error(problem) from None

        if stream:
            # Tracked connectors return (generator, usage_out); others return the generator directly
            if isinstance(llm_response, tuple):
                generator, usage_out = llm_response
            else:
                generator, usage_out = llm_response, None

            durable = getattr(conversation, "source", None) == "core"
            # Creator still receives sanitized SSE errors, but acknowledges storage before
            # settling the call just like the native chat writer.
            settle_after_save = durable or defer_stream_finish

            def finish_stream(outcome, detail=None):
                """Persistent callers finalize after storage. The HTTP stream owns other calls."""
                model = getattr(usage_out, "served_model", None) or llm
                closed = call.finish(outcome, detail=detail, usage=usage_out, model=model)
                if (closed and usage_out and provider
                        and assistant_details.organization_id is not None):
                    db_manager.log_token_usage(assistant_id=assistant, org_id=assistant_details.organization_id,
                                               model_name=model, provider=provider, usage_data=usage_out)

            async def _tracked_stream():
                outcome, detail = "interrupted", None
                try:
                    if return_prompt_context and prompt_context is not None:
                        yield "data: " + json.dumps({"id": "chatcmpl-" + uuid.uuid4().hex,
                                                    "object": "chat.completion.chunk", "created": int(time.time()),
                                                    "model": request.get("model", f"lamb_assistant.{assistant}"), "choices": [],
                                                    "prompt_context": prompt_context.export()}) + "\n\n"
                    async for chunk in service_log.monitored_stream(db_manager, org_id, generator):
                        yield chunk
                    outcome = "completed"
                except ModelRefusal as problem:
                    outcome, detail = "refused", problem.code
                    if durable:
                        raise
                    yield "data: " + json.dumps({"error": problem.error()}) + "\n\n"
                except Exception as problem:
                    outcome, detail = "failed", type(problem).__name__
                    if durable and isinstance(problem, IncompleteStream):
                        raise
                    # Provider diagnostics can contain URLs, credentials or student material.
                    error = upstream_error(problem)
                    if durable:
                        raise error from None
                    yield "data: " + json.dumps({"error": error.error()}) + "\n\n"
                finally:
                    if not settle_after_save:
                        finish_stream(outcome, detail)
                    if hasattr(generator, "aclose"):
                        await generator.aclose()

            # The openai.py connector returns an async generator yielding SSE strings
            # Wrap this directly in StreamingResponse
            logger.debug("Returning StreamingResponse for async generator from connector.")
            streamed = StreamingResponse(
                _tracked_stream(),
                media_type="text/event-stream",
                headers=final_headers
            )
            if show_figures:
                documents = rag_context.get("documents", []) if isinstance(rag_context, dict) else []
                streamed.figures = [*(found or []), *documents]
            if settle_after_save:
                streamed.finish_stream = finish_stream
                streamed.usage_out = usage_out
            return streamed
        else:
            # The openai.py connector returns a dictionary (result of model_dump())
            # Wrap this directly in a Response
            logger.debug("Returning Response with dictionary from connector.")
            if not isinstance(llm_response, dict):
                 service_log.record(org_id, "model", reason="unexpected", db=db_manager)
                 logger.error(f"Non-streaming connector did not return a dict, got: {type(llm_response)}")
                 raise HTTPException(status_code=500, detail="Internal server error: Connector returned unexpected type for non-streaming response.")

            # Price the configured model actually served, including a successful fallback.
            served = getattr(llm_response, "served_model", None) or llm
            if llm_response.get("usage") and provider and assistant_details.organization_id is not None:
                db_manager.log_token_usage(
                    assistant_id=assistant,
                    org_id=assistant_details.organization_id,
                    model_name=served,
                    provider=provider,
                    usage_data=llm_response["usage"]
                )

            call.finish("completed", usage=llm_response.get("usage"), model=served)
            if return_prompt_context and prompt_context is not None:
                llm_response = {**llm_response, "prompt_context": prompt_context.export()}
            return Response(
                content=json.dumps(llm_response, indent=2), # Ensure pretty printing if desired
                media_type="application/json",
                headers=final_headers
            )

    except RequiredSourceError as exc:
        call.finish("refused", detail="required_source_unavailable")
        if getattr(conversation, "source", None) == "core":
            # Saved chats start their own stream after this call succeeds.
            raise HTTPException(422, str(exc)) from exc
        error = {"error": {"message": str(exc), "type": "invalid_request_error",
                           "param": exc.source, "code": "required_source_unavailable"}}
        if request.get("stream"):
            return StreamingResponse(iter([f"data: {json.dumps(error)}\n\n"]),
                                     status_code=422, media_type="text/event-stream", headers=final_headers)
        return Response(content=json.dumps(error), status_code=422,
                        media_type="application/json", headers=final_headers)
    except asyncio.CancelledError:
        # Cancellation during connector setup precedes the stream's finally block.
        call.finish("interrupted")
        raise
    except ProviderFailure as problem:
        call.finish("failed", detail=problem.code)
        if getattr(conversation, "source", None) == "core":
            # The saved conversation owns draft recovery and any retry.
            raise
        return Response(content=json.dumps({"error": problem.error()}), media_type="application/json",
                        headers=final_headers, status_code=problem.status)
    except HTTPException as http_exc:
        # Re-raise known HTTP exceptions from helpers or connector
        logger.warning("Completion refused (%s)", http_exc.status_code)
        call.finish("refused" if http_exc.status_code < 500 else "failed", detail=f"{http_exc.status_code}")
        raise http_exc
    except Exception as e:
        logger.error("Completion failed (%s)", type(e).__name__)
        call.finish("failed", detail=type(e).__name__)
        stream = request.get("stream", False) # Check stream flag again for error response
        error_detail = {
             "error": {
                 "message": str(e) if isinstance(e, MissingModelKey) else "The assistant could not answer.",
                 "type": "internal_server_error",
                 "param": None,
                 "code": None
                 },
        }
        error_status_code = 500

        if stream:
             # For streaming errors, return a SSE error message if possible
             sse_error = "data: " + json.dumps({"error": error_detail['error']}) + "\n\n"
             return StreamingResponse(
                 iter([sse_error.encode()]),
                 media_type="text/event-stream",
                 headers=final_headers, # Include headers even for errors
                 status_code=error_status_code
             )
        else:
             # For non-streaming errors, return a JSON error response
             return Response(
                 content=json.dumps(error_detail), # Send full detail for non-streaming
                 status_code=error_status_code,
                 media_type="application/json",
                 headers=final_headers # Include headers even for errors
             )
