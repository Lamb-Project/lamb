"""Discover the model catalog before attempting the dashboard's single streaming check."""

import asyncio

import aiohttp

from .base import catalog, timeout, unavailable


def _failure(base_url, message, code=None, *, configured=True):
    return unavailable(
        "openai", message, configured=configured, base_url=base_url,
        default_model_valid=False, needs_model_selection=False,
        **({"error_code": code} if code else {}),
    )


async def _discover(session, url, headers):
    try:
        async with session.get(f"{url}/models", headers=headers, timeout=timeout()) as response:
            if response.status == 401:
                return _failure(url, "Invalid API key. Please check your API key and try again.", "invalid_api_key")
            if response.status == 403:
                return _failure(url, "API key does not have permission to access models. "
                                "Check your API key permissions.", "forbidden")
            if response.status != 200:
                text = await response.text()
                message = f"Failed to fetch models list: HTTP {response.status}: {text[:200]}"
                return _failure(url, message, "models_fetch_failed")
            data = await response.json()
            return catalog("openai", url, [entry["id"] for entry in data.get("data", [])])
    except asyncio.TimeoutError:
        return _failure(url, f"Connection timeout while fetching models. Service at {url} "
                        "may be down or unreachable.", "timeout")
    except aiohttp.ClientError as error:
        return _failure(url, f"Connection error: {error}. Service at {url} may be down or unreachable.",
                        "connection_error")


def _selection(result, model):
    if model:
        # Some compatible endpoints omit their usable model from the list.
        qualifier = " or invalid" if not result["models"] else ""
        warning = f"Default model '{model}' is not available{qualifier}. Please select a different default model."
        result = {**result, "configured_default_model": model}
    else:
        suffix = " from the available models" if result["models"] else ""
        warning = f"No default model configured. Please select a default model{suffix}."
    return {**result, "default_model_valid": False, "needs_model_selection": True, "warning": warning}


async def _error_details(response):
    text = await response.text()
    try:
        data = await response.json()
    except (ValueError, aiohttp.ContentTypeError):
        return None, text
    detail = data.get("error") if isinstance(data, dict) else None
    if not isinstance(detail, dict):
        return None, text
    return detail.get("code"), str(detail.get("message", text))


async def _classify(response, result, model):
    valid = {**result, "default_model_valid": True, "needs_model_selection": False}
    if response.status == 200:
        return {**valid, "streaming": "enabled", "tested_model": model}
    if model not in result["models"]:
        return _selection(result, model)

    code, message = await _error_details(response)
    if code == "unsupported_value" and "stream" in message.lower():
        return {**valid, "streaming": "disabled",
                "warning": "Streaming is not available. Non-streaming requests will work."}
    if response.status == 429:
        return {**valid, "warning": "Rate limited. The API is accessible but you've hit usage limits."}
    if response.status == 402:
        return {**valid, "status": "error", "error_code": "payment_required",
                "error": "Payment required. Please check your billing status with the provider."}
    return {**valid, "status": "error", "tested_model": model, "error_code": code or "test_failed",
            "error": f"Model test failed: {message[:200]}"}


async def _verify(session, result, headers, model):
    payload = {"model": model, "messages": [{"role": "user", "content": "Hi"}], "stream": True}
    try:
        async with session.post(
            f"{result['api_base']}/chat/completions",
            headers={**headers, "Accept": "text/event-stream"}, json=payload, timeout=timeout(),
        ) as response:
            return await _classify(response, result, model)
    except asyncio.TimeoutError:
        valid = model in result["models"]
        return {**result, "default_model_valid": valid, "needs_model_selection": not valid,
                "warning": "Completion test timed out, but models list is available."}


async def check(config):
    url = config["base_url"]
    if not config.get("enabled", True):
        return _failure(url, "OpenAI is disabled for this organization", configured=False)
    if not config.get("api_key"):
        return _failure(None, "No API key configured", configured=False)
    headers = {"Authorization": f"Bearer {config['api_key']}", "Content-Type": "application/json"}
    model = config.get("default_model")
    try:
        async with aiohttp.ClientSession() as session:
            result = await _discover(session, url, headers)
            if result["status"] != "working":
                return result
            if not model or (result["models"] and model not in result["models"]):
                return _selection(result, model)
            return await _verify(session, result, headers, model)
    except asyncio.TimeoutError:
        return _failure(url, f"Connection timeout. Service at {url} may be down or unreachable.", "timeout")
    except Exception as error:
        return _failure(url, f"Connection error: {error}", "connection_error")
