import json
from typing import Dict, Any, Optional, List
# import openai
from openai import AsyncOpenAI, APIError, APIConnectionError, RateLimitError, AuthenticationError
from httpx import Timeout
import config as app_config
from lamb.logging_config import get_logger
from lamb.aac.context_metrics import is_context_rejection
from lamb.completions.generation_options import resolve_temperature
from lamb.completions.image_input import ImageInputRejected, RequestTooLong
from lamb.completions.provider_error import IncompleteStream, MissingModelKey
from lamb.completions.org_config_resolver import OrganizationConfigResolver
from lamb.completions.provider_config import effective_openai_config
from lamb.knowledge import figures
from utils.langsmith_config import traceable_llm_call, add_trace_metadata, is_tracing_enabled

logger = get_logger(__name__, component="API")

# Set up multimodal logging using centralized config
multimodal_logger = get_logger('multimodal.openai', component="API")

# ---------------------------------------------------------------------------
# Shared AsyncOpenAI client pool
# ---------------------------------------------------------------------------
# Clients are cached by (api_key, base_url) so that all requests sharing the
# same credentials reuse a single HTTP connection pool instead of creating a
# new one per request.  This prevents TCP connection exhaustion under
# concurrent load (see GitHub issue #255).
# ---------------------------------------------------------------------------
_openai_clients: Dict[tuple, AsyncOpenAI] = {}


def _get_openai_client(api_key: str, base_url: str = None) -> AsyncOpenAI:
    """Return a shared AsyncOpenAI client for the given credentials.

    Creates a new client on the first call for each unique (api_key, base_url)
    pair and reuses it on subsequent calls.  Timeout and connection-pool
    parameters are read from config (backed by environment variables).
    """
    key = (api_key, base_url)
    if key not in _openai_clients:
        _openai_clients[key] = AsyncOpenAI(
            api_key=api_key,
            base_url=base_url,
            timeout=Timeout(
                app_config.LLM_REQUEST_TIMEOUT,
                connect=app_config.LLM_CONNECT_TIMEOUT,
            ),
            max_retries=2,
        )
        logger.info(
            f"Created shared OpenAI client for base_url={base_url} "
            f"(timeout={app_config.LLM_REQUEST_TIMEOUT}s, "
            f"connect={app_config.LLM_CONNECT_TIMEOUT}s)"
        )
    return _openai_clients[key]

def get_available_llms(assistant_owner: Optional[str] = None):
    """
    Return list of available LLMs for this connector
    
    Args:
        assistant_owner: Optional assistant owner email to get org-specific models
    """
    # Use organization-specific configuration
    try:
        config_resolver = OrganizationConfigResolver(assistant_owner)
        openai_config = config_resolver.get_provider_config("openai")
        
        if not openai_config or not openai_config.get("enabled", True):
            logger.info(f"OpenAI disabled for organization of user {assistant_owner}")
            return []
            
        models = openai_config.get("models", [])
        if not models:
            # Only fall back to org-level default_model, never to system env vars
            default_model = openai_config.get("default_model")
            if default_model:
                models = [default_model]
            else:
                logger.warning(f"No models configured for OpenAI in organization of user {assistant_owner}")
                return []
            
        return models
    except Exception as e:
        logger.error(f"Error resolving organization OpenAI models for {assistant_owner}: {e}. "
                     f"Returning empty model list instead of falling back to system defaults.")
        return []

def format_debug_response(messages: list, body: Dict[str, Any]) -> str:
    """Format debug response showing messages and body"""
    return f"Messages:\n{json.dumps(messages, indent=2)}\n\nBody:\n{json.dumps(body, indent=2)}"

def format_simple_response(messages: list) -> str:
    """Get the last message content"""
    return messages[-1]["content"] if messages else "No messages provided"

def format_conversation_response(messages: list) -> str:
    """Format all messages as a conversation"""
    return "\n".join([f"{msg['role']}: {msg['content']}" for msg in messages])


def _refused(error):
    """A provider that cannot use a request. It often does not say which part, so the figures may be the cause."""
    return getattr(error, "status_code", None) in (400, 404, 413, 415, 422) and getattr(error, "code", None) != "model_not_found"


def _rejected_image(error):
    """Distinguish a refused image from a timeout, missing credential or overloaded model."""
    status = getattr(error, "status_code", None)
    if status == 415:
        return True
    if status not in (400, 422):
        return False
    body = getattr(error, "body", None)
    if isinstance(body, dict) and isinstance(body.get("error"), dict):
        body = body["error"]
    if isinstance(body, dict):
        reason = " ".join(str(body.get(field, "")) for field in ("code", "param", "message", "type"))
    else:
        reason = str(getattr(error, "message", ""))
    return any(term in reason.casefold() for term in
               ("image", "vision", "multimodal", "only text", "text-only", "text only"))


def has_images_in_messages(messages: List[Dict[str, Any]]) -> bool:
    """
    Check if any message contains image content

    Args:
        messages: List of message dictionaries

    Returns:
        bool: True if any message contains images
    """
    multimodal_logger.debug(f"Checking {len(messages)} messages for images")

    for i, message in enumerate(messages):
        content = message.get('content', [])
        multimodal_logger.debug(f"Message {i}: role={message.get('role')}, content_type={type(content).__name__}")

        if isinstance(content, list):
            # Multimodal format
            multimodal_logger.debug(f"Message {i} has list content with {len(content)} items")
            for j, item in enumerate(content):
                item_type = item.get('type')
                multimodal_logger.debug(f"Item {j}: type={item_type}")
                if item_type == 'image_url':
                    multimodal_logger.info(f"Found image_url in message {i}, item {j}")
                    return True
                elif item_type == 'image':
                    multimodal_logger.info(f"Found image in message {i}, item {j}")
                    return True
        elif isinstance(content, str):
            # Legacy text format - no images
            multimodal_logger.debug(f"Message {i} has string content (legacy format)")
            continue

    multimodal_logger.debug("No images detected in any messages")
    return False


def transform_multimodal_to_vision_format(messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Transform multimodal messages to OpenAI Vision API format

    Args:
        messages: Messages in LAMB multimodal format

    Returns:
        Messages in OpenAI Vision format
    """
    transformed_messages = []

    for message in messages:
        content = message.get('content', [])

        if isinstance(content, list):
            # Multimodal format - transform to vision format
            vision_content = []
            for item in content:
                if item.get('type') == 'text':
                    vision_content.append({
                        'type': 'text',
                        'text': item.get('text', '')
                    })
                elif item.get('type') == 'image':
                    # This part cannot be sent as-is. Do not silently drop it.
                    raise ImageInputRejected()
                elif item.get('type') == 'image_url':
                    vision_content.append({
                        'type': 'image_url',
                        'image_url': item.get('image_url', {})
                    })

            transformed_message = {
                'role': message.get('role', 'user'),
                'content': vision_content
            }
        else:
            # Plain-text content: unchanged
            transformed_message = message.copy()

        transformed_messages.append(transformed_message)

    return transformed_messages


def extract_text_from_multimodal_messages(messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Extract only text content from multimodal messages for fallback

    Args:
        messages: Messages in multimodal format

    Returns:
        Messages with only text content, first message prefixed with warning
    """
    text_only_messages = []

    for i, message in enumerate(messages):
        content = message.get('content', [])

        if isinstance(content, list):
            # Multimodal format - extract text only
            text_parts = []
            for item in content:
                if item.get('type') == 'text':
                    text_parts.append(item.get('text', ''))

            text_content = ' '.join(text_parts)

            # Add warning to first user message
            if i == 0 and message.get('role') == 'user':
                text_content = f"Unable to send image to the base LLM, multimodality is not supported. {text_content}"

            text_only_message = {
                'role': message.get('role', 'user'),
                'content': text_content
            }
        else:
            # Plain-text content, with a warning on the first user message
            text_content = content
            if i == 0 and message.get('role') == 'user':
                text_content = f"Unable to send image to the base LLM, multimodality is not supported. {text_content}"

            text_only_message = {
                'role': message.get('role', 'user'),
                'content': text_content
            }

        text_only_messages.append(text_only_message)

    return text_only_messages


def validate_image_urls(messages: List[Dict[str, Any]]) -> List[str]:
    """
    Validate image URLs in messages

    Args:
        messages: Messages to validate

    Returns:
        List of validation error messages (empty if all valid)
    """
    errors = []

    for message in messages:
        content = message.get('content', [])
        if isinstance(content, list):
            for item in content:
                if item.get('type') == 'image_url':
                    image_url = item.get('image_url', {})
                    url = image_url.get('url', '')

                    # Basic URL validation
                    if not url:
                        errors.append("Empty image URL found")
                        continue

                    # Check if it's a data URL or HTTP URL
                    if not (url.startswith('http://') or url.startswith('https://') or url.startswith('data:')):
                        errors.append(f"Invalid image URL format: {url[:50]}...")

                    # Basic size check for data URLs (rough estimate)
                    if url.startswith('data:'):
                        # Extract base64 part after comma
                        try:
                            base64_part = url.split(',')[1]
                            # Each base64 char represents ~6 bits, rough size check
                            estimated_bytes = len(base64_part) * 6 // 8
                            if estimated_bytes > 20 * 1024 * 1024:  # 20MB limit
                                errors.append("Image data too large (>20MB)")
                        except:
                            errors.append("Invalid base64 image data")

    return errors

class _ProviderResult(dict):
    """The configured serving model is billing metadata. Keep it out of the wire payload."""
    served_model = None


@traceable_llm_call(name="openai_completion", run_type="llm", tags=["openai", "lamb"])
async def llm_connect(messages: list, stream: bool = False, body: Dict[str, Any] = None, llm: str = None, assistant_owner: Optional[str] = None, use_small_fast_model: bool = False, *, temperature_preset: str = "standard"):
    """Return a completion dict, or a pair of SSE iterator and live usage dict.

    Both record the configured model that served the request outside the wire payload.
    Image and text requests share accounting. Never retry the user's pictures as text. The figures
    that LAMB adds from the documents are optional: a model that refuses them answers without them.
    """

    # --- Helper function for VISION stream generation ---
    config_resolver = OrganizationConfigResolver(assistant_owner)
    org_name = config_resolver.organization.get('name', 'Unknown')
    openai_config = config_resolver.get_provider_config("openai")
    if not openai_config or not openai_config.get("enabled", True):
        raise ValueError("OpenAI is not enabled for this organization")
    openai_config = effective_openai_config(openai_config)
    api_key = openai_config.get("api_key")
    base_url = openai_config.get("base_url")
    default_model = openai_config.get("default_model")
    config_source = "organization"
    if use_small_fast_model:
        small_fast = config_resolver.get_small_fast_model_config()
        if small_fast.get("provider") == "openai" and small_fast.get("model"):
            llm = small_fast["model"]
    if not api_key:
        raise MissingModelKey()

    # Phase 3: Model resolution and fallback logic
    resolved_model = llm or default_model
    fallback_used = False
    
    if assistant_owner and config_source == "organization":
        try:
            config_resolver = OrganizationConfigResolver(assistant_owner)
            openai_config = config_resolver.get_provider_config("openai")
            available_models = openai_config.get("models", [])
            org_default_model = openai_config.get("default_model")
            
            # Check if requested model is available
            if resolved_model not in available_models:
                original_model = resolved_model

                # Try organization's default model first
                if org_default_model and org_default_model in available_models:
                    resolved_model = org_default_model
                    fallback_used = True
                    logger.warning(f"Model '{original_model}' not available for org '{org_name}', using org default: '{resolved_model}'")
                    multimodal_logger.warning(f"Model '{original_model}' not enabled, using org default: '{resolved_model}'")

                # If org default is also not available, use first available model
                elif available_models:
                    resolved_model = available_models[0]
                    fallback_used = True
                    logger.warning(f"Model '{original_model}' and default '{org_default_model}' not available for org '{org_name}', using first available: '{resolved_model}'")
                    multimodal_logger.warning(f"Model '{original_model}' not enabled, using first available: '{resolved_model}'")

                else:
                    # No models available - this should not happen if provider is enabled
                    logger.error(f"No models available for OpenAI provider in org '{org_name}'")
                    raise ValueError(f"No OpenAI models are enabled for organization '{org_name}'")
        
        except Exception as e:
            logger.error(f"Error during model resolution for {assistant_owner}: {e}")
            # Continue with original model if resolution fails

    multimodal_logger.info(f"Model: {resolved_model}{' (fallback)' if fallback_used else ''} | Config: {config_source} | Organization: {org_name}")

    # Add trace metadata if LangSmith tracing is enabled
    if is_tracing_enabled():
        add_trace_metadata("provider", "openai")
        add_trace_metadata("model", resolved_model)
        add_trace_metadata("organization", org_name)
        add_trace_metadata("assistant_owner", assistant_owner or "none")
        add_trace_metadata("config_source", config_source)
        add_trace_metadata("stream", stream)
        add_trace_metadata("message_count", len(messages))
        add_trace_metadata("use_small_fast_model", use_small_fast_model)
        if fallback_used:
            add_trace_metadata("fallback_used", True)

    # Store original model and get org default for potential runtime fallback
    org_default_for_fallback = None
    if assistant_owner and config_source == "organization":
        try:
            org_default_for_fallback = OrganizationConfigResolver(assistant_owner).default_model_on("openai")
        except:
            pass

    # Check for multimodal content and prepare messages accordingly
    multimodal_logger.debug(f"About to check for images in {len(messages)} messages")
    # The user's own pictures. The figures of the documents do not count here.
    plain = figures.without(messages)
    with_figures = plain != messages
    has_images = has_images_in_messages(plain)
    if has_images or with_figures:
        # Keep a vision request intact. A failed image call must not silently answer
        # a different question with only the text or substitute a diagnostic as an answer.
        messages = transform_multimodal_to_vision_format(messages)
        plain = transform_multimodal_to_vision_format(plain)

    served_model = resolved_model
    params = body.copy() if body else {}
    params["model"] = resolved_model
    params["messages"] = messages
    params["stream"] = stream

    # Get shared client from pool
    client = _get_openai_client(api_key, base_url)

    logger.debug(f"OpenAI client acquired from pool")

    # Helper function to make API call with runtime fallback
    async def _make_api_call_with_fallback(params_to_use: dict, attempt_fallback: bool = True):
        """
        Make OpenAI API call with fallback to org default model on failure.
        
        Args:
            params_to_use: Parameters for the API call
            attempt_fallback: Whether to attempt fallback on error (False for retry attempts)
            
        Returns:
            API response or stream object
            
        Raises:
            ValueError: If the provider rejects the request and any retry
        """
        nonlocal served_model
        current_model = params_to_use["model"]
        
        try:
            logger.debug(f"Attempting API call with model: {current_model}")
            # Keep the original client preference intact for a retry on another model.
            attempt = params_to_use.copy()
            value = resolve_temperature(current_model, temperature_preset, attempt.pop("temperature", None))
            if value is not None:
                attempt["temperature"] = value
            # The SDK merges extra_body after its normal keyword parameters.
            extra = attempt.get("extra_body")
            if isinstance(extra, dict) and "temperature" in extra:
                attempt["extra_body"] = {key: val for key, val in extra.items() if key != "temperature"}
            result = await client.chat.completions.create(**attempt)
            served_model = current_model
            return result
        
        except (APIError, APIConnectionError, RateLimitError, AuthenticationError) as e:
            # The SDK error text can include request data. Use the exception type
            # for diagnostics and return only a short failure if retry is exhausted.
            logger.warning("OpenAI request failed for %s (%s)", current_model, type(e).__name__)
            if with_figures and params_to_use["messages"] is messages and _refused(e):
                logger.warning("The model refused the figures of the documents. Asking without them")
                return await _make_api_call_with_fallback({**params_to_use, "messages": plain}, attempt_fallback)
            if has_images and _rejected_image(e):
                raise ImageInputRejected() from None
            # A model that the provider no longer has never saw the pictures, so another one can answer.
            gone = getattr(e, "status_code", None) == 404
            if (attempt_fallback or gone) and org_default_for_fallback and current_model != org_default_for_fallback:
                return await _make_api_call_with_fallback(
                    {**params_to_use, "model": org_default_for_fallback}, attempt_fallback=False)
            if is_context_rejection(e):
                raise RequestTooLong() from None
            raise ValueError("The configured model could not answer") from None
        except Exception as problem:
            logger.warning("Model request failed (%s)", type(problem).__name__)
            raise ValueError("The configured model could not answer") from None

    if stream:
        usage = _ProviderResult()

        async def chunks():
            # Use the same accounting path for text and pictures. The SDK consumes
            # [DONE] itself, so a clean transport EOF alone cannot prove completion.
            options = {**(params.get("stream_options") or {}), "include_usage": True}
            stream_obj = await _make_api_call_with_fallback(
                {**params, "stream_options": options}, attempt_fallback=not has_images)
            usage.served_model = served_model
            finished = False
            try:
                async for chunk in stream_obj:
                    if getattr(chunk, "usage", None):
                        for field in ("prompt_tokens", "completion_tokens", "total_tokens"):
                            usage[field] = getattr(chunk.usage, field, None)
                    raw = chunk.model_dump_json()
                    event = json.loads(raw)
                    if event.get("error"):
                        raise RuntimeError("The provider rejected the request")
                    if any(choice.get("finish_reason") is not None for choice in event.get("choices") or []):
                        finished = True
                    yield f"data: {raw}\n\n"
                if not finished:
                    raise IncompleteStream("Incomplete provider stream")
                yield "data: [DONE]\n\n"
            finally:
                if hasattr(stream_obj, "close"):
                    await stream_obj.close()
                elif hasattr(stream_obj, "aclose"):
                    await stream_obj.aclose()

        return chunks(), usage

    response = await _make_api_call_with_fallback(params, attempt_fallback=not has_images)
    result = _ProviderResult(response.model_dump())
    result.served_model = served_model
    return result

AAC_DESCRIPTION = 'Sends completions to the configured OpenAI-compatible endpoint.'
