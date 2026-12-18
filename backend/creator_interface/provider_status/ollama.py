"""An Ollama dashboard check only needs to list the installed models."""

import asyncio

import aiohttp

from .base import catalog, timeout, unavailable


async def check(config):
    if not config.get("enabled", True):
        return unavailable("ollama", "Ollama is disabled for this organization", configured=False)
    base_url = config.get("base_url")
    if not base_url:
        return unavailable("ollama", "No base URL configured", configured=False)

    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(f"{base_url}/api/tags", timeout=timeout()) as response:
                if response.status != 200:
                    error = f"HTTP {response.status}: {await response.text()}"
                    return unavailable("ollama", error, base_url=base_url)
                data = await response.json()
                models = [model["name"] for model in data.get("models", [])]
                return catalog("ollama", base_url, models)
    except asyncio.TimeoutError:
        return unavailable("ollama", "Connection timeout", base_url=base_url)
    except Exception as error:
        return unavailable("ollama", str(error), base_url=base_url)
