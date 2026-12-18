"""Organization dashboard and API settings. Keep the existing public entry points."""

import asyncio
import logging
from typing import Any, Dict, Optional

import aiohttp as aiohttp  # Existing callers substitute the HTTP transport here.

from lamb.completions.provider_config import effective_openai_config
from .provider_status import ollama, openai_compatible

logger = logging.getLogger(__name__)


class APIStatusChecker:
    """Check all configured providers independently and summarize their responses."""

    def __init__(self, organization_config: Dict[str, Any]):
        self.config = organization_config

    async def check_all_apis(self) -> Dict[str, Any]:
        configured = self.config.get("setups", {}).get("default", {}).get("providers", {})
        checks = {"openai": self._check_openai, "ollama": self._check_ollama}
        tasks = [check(configured[name]) for name, check in checks.items() if name in configured]
        providers = {}
        for result in await asyncio.gather(*tasks, return_exceptions=True):
            if isinstance(result, asyncio.CancelledError):
                raise result
            if isinstance(result, Exception):
                logger.error("API check failed (%s)", type(result).__name__)
            elif result:
                providers[result["provider"]] = result

        working = [entry for entry in providers.values() if entry["status"] == "working"]
        if not tasks:
            status = "not_configured"
        elif not working:
            status = "error"
        elif len(working) == len(tasks):
            status = "working"
        else:
            status = "partial"

        return {
            "overall_status": status,
            "providers": providers,
            "summary": {
                "configured_count": len(tasks),
                "working_count": len(working),
                "total_models": sum(len(entry.get("models", [])) for entry in working),
            },
        }

    async def _check_openai(self, config: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        return await openai_compatible.check(effective_openai_config(config))

    async def _check_ollama(self, config: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        return await ollama.check(config)


async def check_organization_api_status(organization_config: Dict[str, Any]) -> Dict[str, Any]:
    """Return the individual provider states and combined counts for one organization."""
    return await APIStatusChecker(organization_config).check_all_apis()
