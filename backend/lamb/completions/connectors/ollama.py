import json
from contextlib import asynccontextmanager
from typing import Dict, Any, Optional
import time
import asyncio
import aiohttp # Import aiohttp
import config as app_config
from lamb.completions.org_config_resolver import OrganizationConfigResolver
from lamb.logging_config import get_logger
from lamb.completions.generation_options import resolve_temperature
from lamb.completions.provider_error import ProviderFailure
from lamb.completions.ollama_context import DEFAULT_WINDOW, configured_windows
from utils.langsmith_config import traceable_llm_call, add_trace_metadata, is_tracing_enabled

logger = get_logger(__name__, component="API")

# ---------------------------------------------------------------------------
# Shared aiohttp session pool
# ---------------------------------------------------------------------------
# Sessions are cached by base_url so that all requests to the same Ollama
# instance reuse a single TCP connection pool instead of creating a new
# session per request.  This prevents connection exhaustion under concurrent
# load (see GitHub issue #255).
# ---------------------------------------------------------------------------
_ollama_sessions: Dict[str, aiohttp.ClientSession] = {}


def _get_ollama_session(base_url: str) -> aiohttp.ClientSession:
    """Return a shared aiohttp ClientSession for the given Ollama base URL.

    Creates a new session on the first call for each unique base_url and
    reuses it on subsequent calls.  If a previous session was closed, a
    new one is created transparently.
    """
    if base_url not in _ollama_sessions or _ollama_sessions[base_url].closed:
        timeout = aiohttp.ClientTimeout(total=app_config.OLLAMA_REQUEST_TIMEOUT)
        connector = aiohttp.TCPConnector(
            limit=app_config.LLM_MAX_CONNECTIONS,
            keepalive_timeout=30,
        )
        _ollama_sessions[base_url] = aiohttp.ClientSession(
            timeout=timeout,
            connector=connector,
        )
        logger.info(
            f"Created shared Ollama session for {base_url} "
            f"(timeout={app_config.OLLAMA_REQUEST_TIMEOUT}s, "
            f"max_conn={app_config.LLM_MAX_CONNECTIONS})"
        )
    return _ollama_sessions[base_url]

async def get_available_llms(assistant_owner: Optional[str] = None): # Make async
    """
    Return list of available LLMs from Ollama API

    Args:
        assistant_owner: Optional assistant owner email to get org-specific models
    """
    try:
        resolver = OrganizationConfigResolver(assistant_owner)
        settings = resolver.get_provider_config("ollama")
        if not settings or not settings.get("enabled", True):
            return []
        if "models" in settings:
            return settings["models"]
        base_url = settings.get("base_url")
        if not base_url:
            return []
    except Exception:
        logger.warning("Could not resolve organization Ollama configuration")
        return []

    try:
        session = _get_ollama_session(base_url)
        async with session.get(f"{base_url}/api/tags") as response:
            if response.status == 200:
                data = await response.json()
                models = data.get('models', [])
                return [model['name'] for model in models]
            else:
                logger.error(f"Failed to get models from Ollama: {response.status}")
                return []  # Return empty list on error
    except aiohttp.ClientError as e:
        logger.error(f"Error fetching Ollama models: {str(e)}")
        return []  # Return empty list on error
    except Exception as e:
        logger.error(f"Unexpected error fetching Ollama models: {str(e)}")
        return []

def _chat_payload(model, messages, stream, body, temperature_preset, provider):
    body = body or {}
    options = {key: body[key] for key in ("top_p", "top_k") if key in body}
    value = resolve_temperature(model, temperature_preset, body.get("temperature"))
    if value is not None:
        options["temperature"] = value
    options["num_ctx"] = configured_windows(provider).get(model, DEFAULT_WINDOW)
    return {"model": model, "messages": format_messages_for_ollama(messages),
            "stream": stream, "options": options}


def format_messages_for_ollama(messages: list) -> list:
    """Convert OpenAI message format to Ollama format"""
    return [
        {
            "role": msg["role"],
            "content": msg["content"]
        }
        for msg in messages
    ]

@traceable_llm_call(name="ollama_completion", run_type="llm", tags=["ollama", "lamb"])
async def llm_connect(messages: list, stream: bool = False, body: Dict[str, Any] = None, llm: str = None, assistant_owner: Optional[str] = None, use_small_fast_model: bool = False, *, temperature_preset: str = "standard"): # Make async
    """
    Ollama connector that returns OpenAI-compatible responses

    Args:
        messages: List of conversation messages
        stream: Whether to stream the response
        body: Additional parameters for the request
        llm: Specific model to use
        assistant_owner: Email of assistant owner for org config
        use_small_fast_model: If True, use organization's small-fast-model
    """
    config_resolver = OrganizationConfigResolver(assistant_owner)
    org_name = config_resolver.organization.get('name', 'Unknown')
    ollama_config = config_resolver.get_provider_config("ollama")
    if not ollama_config or not ollama_config.get("enabled", True):
        raise ValueError("Ollama is not enabled for this organization")
    base_url = ollama_config.get("base_url")
    if not base_url:
        raise ValueError("Ollama endpoint missing from organization configuration")
    config_source = "organization"
    if use_small_fast_model:
        small_fast = config_resolver.get_small_fast_model_config()
        if small_fast.get("provider") == "ollama" and small_fast.get("model"):
            llm = small_fast["model"]
    model = llm or ollama_config.get("default_model")
    if not model and ollama_config.get("models"):
        model = ollama_config["models"][0]

    # Phase 3: Model resolution and fallback logic following the hierarchy:
    # 1. Explicit model specified → use that (if available)
    # 2. Global default model → use that (if provider matches and available)
    # 3. Per-provider default model → use that (if available)
    # 4. First available model → use that
    resolved_model = model
    fallback_used = False

    if assistant_owner and config_source == "organization":
        try:
            config_resolver = OrganizationConfigResolver(assistant_owner)
            ollama_config = config_resolver.get_provider_config("ollama")
            available_models = ollama_config.get("models", [])
            org_default_model = ollama_config.get("default_model")

            # Get global default model configuration
            global_default_config = config_resolver.get_global_default_model_config()
            global_default_provider = global_default_config.get('provider', '')
            global_default_model = global_default_config.get('model', '')

            # Check if requested model is available
            if resolved_model not in available_models and available_models:
                original_model = resolved_model

                # Try global default model first (if it's configured for Ollama)
                if global_default_provider == 'ollama' and global_default_model and global_default_model in available_models:
                    resolved_model = global_default_model
                    fallback_used = True
                    logger.warning(f"Model '{original_model}' not available for org '{org_name}', using global default: '{resolved_model}'")
                    print(f"⚠️  [Ollama] Model '{original_model}' not enabled, using global default: '{resolved_model}'")

                # Try organization's per-provider default model
                elif org_default_model and org_default_model in available_models:
                    resolved_model = org_default_model
                    fallback_used = True
                    logger.warning(f"Model '{original_model}' not available for org '{org_name}', using org default: '{resolved_model}'")
                    print(f"⚠️  [Ollama] Model '{original_model}' not enabled, using org default: '{resolved_model}'")

                # If org default is also not available, use first available model
                elif available_models:
                    resolved_model = available_models[0]
                    fallback_used = True
                    logger.warning(f"Model '{original_model}' and defaults not available for org '{org_name}', using first available: '{resolved_model}'")
                    print(f"⚠️  [Ollama] Model '{original_model}' not enabled, using first available: '{resolved_model}'")

                # Note: Unlike OpenAI, we don't raise an error if no models are configured
                # because Ollama might have models available that aren't in the config

        except Exception as e:
            logger.error(f"Error during model resolution for {assistant_owner}: {e}")
            # Continue with original model if resolution fails

    print(f"🚀 [Ollama] Model: {resolved_model}{' (fallback)' if fallback_used else ''} | Config: {config_source} | Organization: {org_name} | URL: {base_url}")

    # Add trace metadata if LangSmith tracing is enabled
    if is_tracing_enabled():
        add_trace_metadata("provider", "ollama")
        add_trace_metadata("model", resolved_model)
        add_trace_metadata("organization", org_name)
        add_trace_metadata("assistant_owner", assistant_owner or "none")
        add_trace_metadata("config_source", config_source)
        add_trace_metadata("base_url", base_url)
        add_trace_metadata("stream", stream)
        add_trace_metadata("message_count", len(messages))
        add_trace_metadata("use_small_fast_model", use_small_fast_model)
        if fallback_used:
            add_trace_metadata("fallback_used", True)

    payload = _chat_payload(resolved_model, messages, stream, body, temperature_preset, ollama_config)
    created = int(time.time())
    identity = {"id": f"ollama-{created}", "created": created, "model": resolved_model}

    def post():
        session = _get_ollama_session(base_url)
        url = f"{base_url.rstrip('/')}/api/chat"
        if stream:
            # Progress resets the read timeout. A slow but steadily answering
            # model should not lose the entire turn at a fixed wall-clock limit.
            delay = app_config.OLLAMA_REQUEST_TIMEOUT
            return session.post(url, json=payload, timeout=aiohttp.ClientTimeout(
                total=None, connect=delay, sock_read=delay))
        return session.post(url, json=payload)

    usage = _Result(resolved_model)

    @asynccontextmanager
    async def open_chat():
        nonlocal payload
        async with post() as response:
            try:
                response.raise_for_status()
            except aiohttp.ClientResponseError as problem:
                default = config_resolver.default_model_on("ollama")
                if problem.status != 404 or default in (None, resolved_model):
                    raise
            else:
                yield response
                return
        # The server no longer has the model of this assistant.
        logger.warning("Ollama no longer has %s. Using the default model %s", resolved_model, default)
        payload = _chat_payload(default, messages, stream, body, temperature_preset, ollama_config)
        identity["model"] = usage.served_model = default
        async with post() as response:
            response.raise_for_status()
            yield response

    if stream:
        include = ((body or {}).get("stream_options") or {}).get("include_usage") is True

        async def generate_stream():
            started = answered = False

            def chunk(delta, reason=None):
                event = {**identity, "object": "chat.completion.chunk", "choices": [{
                    "index": 0, "delta": delta, "logprobs": None, "finish_reason": reason}]}
                if include:
                    event["usage"] = None
                return f"data: {json.dumps(event)}\n\n"

            try:
                async with open_chat() as response:
                    async for line in response.content:
                        if not line.strip():
                            continue
                        part = json.loads(line)
                        if not isinstance(part, dict) or part.get("error"):
                            raise ProviderFailure()
                        content = part.get("message", {}).get("content", "")
                        if not isinstance(content, str):
                            raise ProviderFailure()
                        if content:
                            answered |= bool(content.strip())
                            yield chunk({"content": content, **({} if started else {"role": "assistant"})})
                            started = True
                        if part.get("done") is True:
                            if not answered:
                                raise ProviderFailure()
                            reason = _finish_reason(part)
                            break
                    else:
                        # HTTP 200 without an explicit terminal chunk is a truncated response.
                        raise ProviderFailure()
            except asyncio.TimeoutError:
                raise ProviderFailure(timeout=True) from None
            except Exception:
                raise ProviderFailure() from None
            # Emit success only after the upstream response has closed cleanly.
            usage.update(_usage(part) or {})
            yield chunk({}, reason)
            if include and usage:
                event = {**identity, "object": "chat.completion.chunk", "choices": [], "usage": usage}
                yield f"data: {json.dumps(event)}\n\n"
            yield "data: [DONE]\n\n"

        return generate_stream(), usage

    try:
        async with open_chat() as response:
            result = await response.json()
            content = result.get("message", {}).get("content")
            if (result.get("error") or result.get("done") is not True
                    or not isinstance(content, str) or not content.strip()):
                raise ProviderFailure()
            reason = _finish_reason(result)
    except asyncio.TimeoutError:
        raise ProviderFailure(timeout=True) from None
    except Exception:
        raise ProviderFailure() from None

    return _Result(usage.served_model, {
        **identity,
        "object": "chat.completion",
        "choices": [{"index": 0, "message": {"role": "assistant", "content": content},
                     "finish_reason": reason}],
        "usage": _usage(result),
    })


class _Result(dict):
    """Keep the effective model for accounting without adding fields to the API."""
    def __init__(self, served_model, values=None):
        super().__init__(values or {})
        self.served_model = served_model


def _usage(data):
    prompt, completion = data.get("prompt_eval_count"), data.get("eval_count")
    # Missing or corrupt counters are unknown. Never invent zero, -1 or an estimate.
    if not all(type(count) is int and count >= 0 for count in (prompt, completion)):
        return None
    if prompt + completion > 2**63 - 1:
        return None
    return {"prompt_tokens": prompt, "completion_tokens": completion, "total_tokens": prompt + completion}


def _finish_reason(result):
    reason = result.get("done_reason") or "stop"
    if reason not in ("stop", "length"):
        raise ProviderFailure()
    return reason


AAC_DESCRIPTION = 'Sends completions to the configured Ollama endpoint.'
