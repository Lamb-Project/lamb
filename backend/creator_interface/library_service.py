"""Library operations under the organization's rules.

The Library runs inside LAMB (``lamb.library``). This layer applies the
organization's import plugin policy, keeps blocking work off the event loop and
turns a storage failure into an answer the interface can show.
"""

import logging
import re
from typing import Any, Dict

from fastapi import HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.exc import SQLAlchemyError

from lamb.completions.org_config_resolver import OrganizationConfigResolver
from lamb.knowledge import operations as knowledge
from lamb.library import operations, summaries

logger = logging.getLogger(__name__)

UNAVAILABLE = "The Library storage is not available. Try again later."


class LibraryService:
    """Library calls on behalf of a signed-in Creator."""

    def _settings(self, creator_user: Dict[str, Any]) -> Dict[str, Any]:
        """The Library settings of the Creator's organization."""
        email = (creator_user or {}).get("email")
        if not isinstance(email, str) or not email.strip():
            raise HTTPException(status_code=403, detail="A creator account is required for Libraries.")
        return OrganizationConfigResolver(email).get_library_config()

    @staticmethod
    def _plugin_policy(config: Dict[str, Any]) -> tuple[str, frozenset[str] | None]:
        """Only omission inherits. Invalid overrides must never widen access."""
        if "allowed_import_plugins" not in config:
            return "inherited", None
        names = config["allowed_import_plugins"]
        if not isinstance(names, list) or not all(
            isinstance(name, str) and name.strip() and name == name.strip() and name.isprintable()
            for name in names
        ):
            return "invalid", frozenset()
        return ("restricted" if names else "blocked"), frozenset(names)

    def _require_plugin(self, creator_user: Dict[str, Any], plugin: str) -> None:
        """Resolve again on submission, even when the caller skipped the plugin list."""
        _, allowed = self._plugin_policy(self._settings(creator_user))
        if allowed is not None and plugin not in allowed:
            label = f" '{plugin}'" if re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", plugin) else ""
            raise HTTPException(
                status_code=403,
                detail=f"Import plugin{label} is disabled for this organization. "
                       "Ask your organization administrator to check allowed_import_plugins.",
                headers={"X-LAMB-Error": "library_plugin_denied"},
            )

    async def _call(self, operation: str, *args: Any, **kwargs: Any) -> Any:
        """Run one operation of ``lamb.library.operations`` in a thread."""
        try:
            return await run_in_threadpool(getattr(operations, operation), *args, **kwargs)
        except HTTPException:
            raise
        except (SQLAlchemyError, OSError, RuntimeError) as exc:
            logger.exception("Library operation %s failed", operation)
            raise HTTPException(status_code=503, detail=UNAVAILABLE) from exc

    # --- Libraries ---

    async def create_library(self, library_id: str, organization_id: int, name: str) -> Dict:
        return await self._call("create_library", library_id, str(organization_id), name)

    async def get_library(self, library_id: str) -> Dict:
        return await self._call("get_library", library_id)

    async def get_cleanup_status(self, ticket: str) -> Dict:
        """Read a ticket previously recorded in the deletion audit."""
        return await self._call("cleanup_status", ticket)

    async def delete_library(self, library_id: str) -> Dict:
        return await self._call("delete_library", library_id)

    async def get_import_config(self, library_id: str) -> Dict:
        return await self._call("get_import_config", library_id)

    async def update_import_config(self, library_id: str, import_config: Dict) -> Dict:
        return await self._call("update_import_config", library_id, import_config)

    # --- Imports ---

    async def import_file(self, library_id: str, file: UploadFile, plugin_name: str, title: str,
                          creator_user: Dict[str, Any], source_url: str | None = None) -> Dict:
        self._require_plugin(creator_user, plugin_name)
        return await self._call("import_file", library_id, file.file, file.filename, file.content_type,
                                plugin_name, title, source_url=source_url)

    async def import_url(self, library_id: str, url: str, plugin_name: str, title: str,
                         creator_user: Dict[str, Any], plugin_params: Dict | None = None) -> Dict:
        self._require_plugin(creator_user, plugin_name)
        return await self._call("import_url", library_id, url, plugin_name, title, plugin_params)

    async def import_youtube(self, library_id: str, video_url: str, plugin_name: str, title: str,
                             creator_user: Dict[str, Any], language: str = "en") -> Dict:
        self._require_plugin(creator_user, plugin_name)
        return await self._call("import_youtube", library_id, video_url, plugin_name, title, language)

    # --- Items ---

    async def get_items(self, library_id: str, **params: Any) -> Dict:
        return await self._call("list_items", library_id, **params)

    async def item_ids(self, library_id: str) -> list[str]:
        return await self._call("item_ids", library_id)

    async def get_item(self, library_id: str, item_id: str) -> Dict:
        return await self._call("get_item", library_id, item_id)

    async def get_item_status(self, library_id: str, item_id: str) -> Dict:
        return await self._call("get_item_status", library_id, item_id)

    async def list_figures(self, library_id: str, item_id: str) -> Dict:
        return await self._call("list_figures", library_id, item_id)

    async def describe_figure(self, library_id: str, item_id: str, name: str) -> Dict:
        return await operations.describe_figure(library_id, item_id, name)

    async def correct_item(self, library_id: str, item_id: str, title: str | None,
                           figures: Dict[str, str | None] | None, summary: str | None = None) -> Dict:
        return await self._call("correct_item", library_id, item_id, title, figures, summary)

    async def summarize(self, library_id: str, item_id: str) -> Dict:
        return await self._call("summarize", library_id, item_id)

    async def summary_service(self, organization_id: int) -> Dict | None:
        """The model that may write summaries, or ``None`` if the administrator has not allowed it."""
        return await run_in_threadpool(summaries.service, str(organization_id))

    async def delete_item(self, library_id: str, item_id: str) -> Dict:
        return await self._call("delete_item", library_id, item_id)

    async def used_by(self, library_id: str, item_id: str | None) -> list[str]:
        return await run_in_threadpool(knowledge.used_by, library_id, item_id)

    async def read(self, library_id: str, item_id: str, subpath: str) -> Any:
        """The content a permalink names: a response with a file, or a plain dict."""
        if ".." in subpath or subpath.startswith("/"):
            raise HTTPException(status_code=400, detail="Invalid content path")
        return await self._call("read", library_id, item_id, subpath)

    # --- Plugins ---

    async def get_plugins(self, creator_user: Dict[str, Any]) -> Dict:
        """List available import plugins, filtered by the organization's policy."""
        return await self._enabled_plugins(self._settings(creator_user))

    async def get_admin_plugins(self, organization: Dict[str, Any]) -> Dict:
        """Show only effective names for an administrator's authorized target."""
        try:
            config = OrganizationConfigResolver.library_setup(organization)
            catalog = await self._enabled_plugins(config)
        except (AttributeError, TypeError) as exc:
            raise HTTPException(status_code=503, detail="Check the Library settings of this organization.") from exc
        return {"plugins": [plugin["name"] for plugin in catalog["plugins"]],
                "plugin_policy": catalog["plugin_policy"]}

    async def _enabled_plugins(self, config: Dict[str, Any]) -> Dict:
        mode, allowed = self._plugin_policy(config)
        if allowed is not None and not allowed:
            return {"plugins": [], "plugin_policy": mode}
        plugins = (await self._call("list_plugins"))["plugins"]
        if allowed is not None:
            plugins = [p for p in plugins if p["name"] in allowed]
        return {"plugins": plugins, "plugin_policy": mode}

    # --- Whole libraries ---

    async def export_library(self, library_id: str) -> Any:
        """A file object with the ZIP archive."""
        return await self._call("export_library", library_id)

    async def import_library_zip(self, organization_id: int, file: UploadFile) -> Dict:
        return await self._call("import_library", str(organization_id), file.file, file.filename)
