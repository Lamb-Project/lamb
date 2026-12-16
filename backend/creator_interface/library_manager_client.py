"""HTTP client for the Library Manager microservice.

Follows the same pattern as ``kb_server_manager.py``: resolves org-specific
config, uses async httpx, and maps Library Manager responses to LAMB's
enriched format.
"""

import json
import logging
import os
import re
from typing import Any, Dict
from urllib.parse import quote

import httpx
from fastapi import HTTPException, UploadFile

from lamb.completions.org_config_resolver import OrganizationConfigResolver

logger = logging.getLogger(__name__)

LAMB_LIBRARY_SERVER = os.getenv("LAMB_LIBRARY_SERVER", "")
LAMB_LIBRARY_TOKEN = os.getenv("LAMB_LIBRARY_TOKEN", "")
LAMB_LIBRARY_SERVER_ENABLE = os.getenv(
    "LAMB_LIBRARY_SERVER_ENABLE", "DISABLE").upper().strip()


class LibraryManagerClient:
    """Async HTTP client for Library Manager service calls."""

    def __init__(self):
        self.global_server_url = LAMB_LIBRARY_SERVER
        self.global_token = LAMB_LIBRARY_TOKEN

    def _get_library_config(self, creator_user: Dict[str, Any]) -> Dict[str, Any]:
        """Resolve Library Manager URL and token for the user's organization.

        Args:
            creator_user: LAMB creator user dict with at least ``email``.

        Returns:
            Connection settings and an optional organization plugin list.

        Raises:
            ValueError: If no Library Manager is configured.
            HTTPException(503): If Library Manager is disabled via env var.
        """
        self._require_enabled()
        email = (creator_user or {}).get("email")
        if not isinstance(email, str) or not email.strip():
            raise HTTPException(status_code=403, detail="A creator account is required for Libraries.")
        resolver = OrganizationConfigResolver(email)
        return self._connection_settings(resolver.get_library_config())

    @staticmethod
    def _require_enabled() -> None:
        if LAMB_LIBRARY_SERVER_ENABLE == "DISABLE":
            raise HTTPException(
                status_code=503,
                detail="Library Manager is disabled (LAMB_LIBRARY_SERVER_ENABLE=DISABLE)",
            )

    @staticmethod
    def _connection_settings(lib_config: Dict[str, Any]) -> Dict[str, Any]:
        if not lib_config.get("server_url") or not lib_config.get("api_token"):
            raise ValueError("Library Manager connection is not configured for this organization")
        config = {
            "url": lib_config["server_url"], "token": lib_config["api_token"],
            "external_keys": lib_config.get("external_service_keys", {}),
        }
        if "allowed_import_plugins" in lib_config:
            config["allowed_plugins"] = lib_config["allowed_import_plugins"]
        return config

    @staticmethod
    def _plugin_policy(config: Dict[str, Any]) -> tuple[str, frozenset[str] | None]:
        """Only omission inherits. Invalid overrides must never widen access."""
        if "allowed_plugins" not in config:
            return "inherited", None
        names = config["allowed_plugins"]
        if not isinstance(names, list) or not all(
            isinstance(name, str) and name.strip() and name == name.strip() and name.isprintable()
            for name in names
        ):
            return "invalid", frozenset()
        return ("restricted" if names else "blocked"), frozenset(names)

    def _import_settings(self, creator_user: Dict[str, Any], plugin: str) -> Dict[str, Any]:
        """Resolve again on submission, even when the caller skipped the plugin list."""
        config = self._get_library_config(creator_user)
        _, allowed = self._plugin_policy(config)
        if allowed is not None and plugin not in allowed:
            label = f" '{plugin}'" if re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", plugin) else ""
            raise HTTPException(
                status_code=403,
                detail=f"Import plugin{label} is disabled for this organization. "
                       "Ask your organization administrator to check allowed_import_plugins.",
                headers={"X-LAMB-Error": "library_plugin_denied"},
            )
        return config

    def _headers(self, token: str) -> Dict[str, str]:
        """Return authorization headers for Library Manager requests."""
        if not token:
            raise ValueError(
                "Library Manager token is not configured. "
                "Set LAMB_LIBRARY_TOKEN in backend/.env"
            )
        return {"Authorization": f"Bearer {token}"}

    async def _request(self, method: str, path: str, config: Dict[str, str],
                       **kwargs) -> Any:
        """Make an HTTP request to the Library Manager.

        Args:
            method: HTTP method.
            path: URL path (appended to server URL).
            config: Resolved config dict with ``url`` and ``token``.
            **kwargs: Passed to httpx request.

        Returns:
            Parsed JSON response.

        Raises:
            HTTPException: On non-2xx responses or connection errors.
        """
        url = f"{config['url'].rstrip('/')}{path}"
        headers = self._headers(config["token"])
        try:
            async with httpx.AsyncClient(timeout=120.0) as client:
                response = await client.request(method, url, headers=headers, **kwargs)
                if response.is_success:
                    if not response.content:
                        return {}
                    return response.json()
                detail = "Unknown error"
                try:
                    detail = response.json().get("detail", response.text)
                except Exception:
                    detail = response.text or f"HTTP {response.status_code}"
                raise HTTPException(
                    status_code=response.status_code,
                    detail=f"Library Manager error: {detail}",
                )
        except httpx.RequestError as exc:
            logger.error(f"Library Manager connection error: {exc}")
            raise HTTPException(
                status_code=503,
                detail="Unable to connect to Library Manager",
            )

    async def _fetch_bytes(self, method: str, path: str,
                           config: Dict[str, str], **kwargs) -> httpx.Response:
        """Make a request and return the full response with body read.

        Used for export/proxy where we need the raw bytes. The httpx client
        is properly closed via context manager after reading.

        Args:
            method: HTTP method.
            path: URL path.
            config: Resolved config dict.
            **kwargs: Passed to httpx request.

        Returns:
            httpx.Response with body already read.

        Raises:
            HTTPException: On non-2xx or connection error.
        """
        url = f"{config['url'].rstrip('/')}{path}"
        headers = self._headers(config["token"])
        try:
            async with httpx.AsyncClient(timeout=300.0) as client:
                response = await client.request(method, url, headers=headers, **kwargs)
                if not response.is_success:
                    raise HTTPException(
                        status_code=response.status_code,
                        detail="Library Manager request failed",
                    )
                return response
        except httpx.RequestError as exc:
            logger.error(f"Library Manager connection error: {exc}")
            raise HTTPException(
                status_code=503,
                detail="Unable to connect to Library Manager",
            )

    # ------------------------------------------------------------------
    # Library CRUD
    # ------------------------------------------------------------------

    async def create_library(self, library_id: str, organization_id: int,
                             name: str, import_config: Dict = None,
                             creator_user: Dict[str, Any] = None) -> Dict:
        """Create a library on the Library Manager."""
        config = self._get_library_config(creator_user)
        return await self._request("POST", "/libraries", config, json={
            "id": library_id,
            "organization_id": str(organization_id),
            "name": name,
            "import_config": import_config,
        })

    async def get_library(self, library_id: str,
                          creator_user: Dict[str, Any] = None) -> Dict:
        """Get library details from the Library Manager."""
        config = self._get_library_config(creator_user)
        return await self._request("GET", f"/libraries/{library_id}", config)

    async def get_cleanup_status(self, ticket: str,
                                 creator_user: Dict[str, Any] = None) -> Dict:
        """Read a manager ticket previously recorded in the deletion audit."""
        config = self._get_library_config(creator_user)
        return await self._request("GET", f"/libraries/cleanup/{ticket}", config)

    async def delete_library(self, library_id: str,
                             creator_user: Dict[str, Any] = None) -> Dict:
        """Delete a library from the Library Manager."""
        config = self._get_library_config(creator_user)
        return await self._request("DELETE", f"/libraries/{library_id}", config)

    # ------------------------------------------------------------------
    # Content importing
    # ------------------------------------------------------------------

    async def import_file(self, library_id: str, file: UploadFile,
                          plugin_name: str, title: str,
                          plugin_params: Dict = None,
                          api_keys: Dict[str, str] = None,
                          creator_user: Dict[str, Any] = None) -> Dict:
        """Upload a file for import into a library."""
        config = self._import_settings(creator_user, plugin_name)
        file_content = await file.read()
        await file.seek(0)
        files = {"file": (file.filename, file_content, file.content_type)}
        data = {
            "plugin_name": plugin_name,
            "title": title,
            "plugin_params": json.dumps(plugin_params or {}),
            "api_keys": json.dumps(api_keys or {}),
        }
        return await self._request("POST", f"/libraries/{library_id}/import/file",
                                   config, files=files, data=data)

    async def import_url(self, library_id: str, url: str, plugin_name: str,
                         title: str, plugin_params: Dict = None,
                         api_keys: Dict[str, str] = None,
                         creator_user: Dict[str, Any] = None) -> Dict:
        """Import content from a URL into a library."""
        config = self._import_settings(creator_user, plugin_name)
        return await self._request("POST", f"/libraries/{library_id}/import/url", config, json={
            "url": url,
            "plugin_name": plugin_name,
            "title": title,
            "plugin_params": plugin_params,
            "api_keys": api_keys,
        })

    async def import_youtube(self, library_id: str, video_url: str,
                             plugin_name: str, title: str,
                             language: str = "en",
                             plugin_params: Dict = None,
                             api_keys: Dict[str, str] = None,
                             creator_user: Dict[str, Any] = None) -> Dict:
        """Import a YouTube video transcript into a library."""
        config = self._import_settings(creator_user, plugin_name)
        params = plugin_params or {}
        params["language"] = language
        return await self._request("POST", f"/libraries/{library_id}/import/youtube", config, json={
            "video_url": video_url,
            "plugin_name": plugin_name,
            "title": title,
            "plugin_params": params,
            "api_keys": api_keys,
            "language": language,
        })

    # ------------------------------------------------------------------
    # Content retrieval
    # ------------------------------------------------------------------

    async def get_items(self, library_id: str, creator_user: Dict[str, Any] = None,
                        **params) -> Dict:
        """List items in a library with optional filters."""
        config = self._get_library_config(creator_user)
        return await self._request("GET", f"/libraries/{library_id}/items",
                                   config, params=params)

    async def get_item(self, library_id: str, item_id: str,
                       creator_user: Dict[str, Any] = None) -> Dict:
        """Get details of a single library item."""
        config = self._get_library_config(creator_user)
        return await self._request("GET", f"/libraries/{library_id}/items/{item_id}", config)

    async def get_item_status(self, library_id: str, item_id: str,
                              creator_user: Dict[str, Any] = None) -> Dict:
        """Get the import status for an item."""
        config = self._get_library_config(creator_user)
        return await self._request("GET", f"/libraries/{library_id}/items/{item_id}/status", config)

    async def delete_item(self, library_id: str, item_id: str,
                          creator_user: Dict[str, Any] = None) -> Dict:
        """Delete an item from a library."""
        config = self._get_library_config(creator_user)
        return await self._request("DELETE", f"/libraries/{library_id}/items/{item_id}", config)

    # ------------------------------------------------------------------
    # Plugins & config
    # ------------------------------------------------------------------

    async def get_plugins(self, creator_user: Dict[str, Any] = None) -> Dict:
        """List available import plugins, filtered by org config."""
        return await self._enabled_plugins(self._get_library_config(creator_user))

    async def get_admin_plugins(self, organization: Dict[str, Any]) -> Dict:
        """Show only effective names for an administrator's authorized target."""
        self._require_enabled()
        try:
            config = self._connection_settings(OrganizationConfigResolver.library_setup(organization))
        except (ValueError, AttributeError, TypeError) as exc:
            raise HTTPException(status_code=503, detail="Library Manager is not configured.") from exc

        try:
            catalog = await self._enabled_plugins(config)
            names = [plugin["name"] for plugin in catalog["plugins"]]
        except (HTTPException, KeyError, TypeError, ValueError, AttributeError) as exc:
            # Service credentials and manager diagnostics must stay on the server.
            raise HTTPException(status_code=502, detail="Library plugin list unavailable.") from exc
        return {"plugins": names, "plugin_policy": catalog["plugin_policy"]}

    async def _enabled_plugins(self, config: Dict[str, Any]) -> Dict:
        mode, allowed = self._plugin_policy(config)
        if allowed is not None and not allowed:
            return {"plugins": [], "plugin_policy": mode}
        result = await self._request("GET", "/plugins", config)
        plugins = result.get("plugins")
        if not isinstance(plugins, list) or not all(
            isinstance(plugin, dict) and isinstance(plugin.get("name"), str)
            and plugin["name"].strip() for plugin in plugins
        ):
            raise HTTPException(status_code=502, detail="Invalid Library Manager plugin list.")
        if allowed is not None:
            plugins = [p for p in plugins if p["name"] in allowed]
        return {"plugins": plugins, "plugin_policy": mode}

    async def get_import_config(self, library_id: str,
                                creator_user: Dict[str, Any] = None) -> Dict:
        """Get a library's import configuration."""
        config = self._get_library_config(creator_user)
        return await self._request("GET", f"/libraries/{library_id}/import-config", config)

    async def update_import_config(self, library_id: str, import_config: Dict,
                                   creator_user: Dict[str, Any] = None) -> Dict:
        """Update a library's import configuration."""
        config = self._get_library_config(creator_user)
        return await self._request("PUT", f"/libraries/{library_id}/import-config",
                                   config, json=import_config)

    # ------------------------------------------------------------------
    # Export / Import
    # ------------------------------------------------------------------

    async def export_library(self, library_id: str,
                             creator_user: Dict[str, Any] = None) -> httpx.Response:
        """Export a library as a ZIP archive."""
        config = self._get_library_config(creator_user)
        return await self._fetch_bytes("GET", f"/libraries/{library_id}/export", config)

    async def import_library_zip(self, organization_id: int, zip_data: bytes,
                                 creator_user: Dict[str, Any] = None) -> Dict:
        """Import a library from a ZIP archive."""
        config = self._get_library_config(creator_user)
        files = {"file": ("library.zip", zip_data, "application/zip")}
        return await self._request(
            "POST", "/libraries/import",
            config, files=files,
            params={"organization_id": str(organization_id)},
        )

    # ------------------------------------------------------------------
    # Permalink proxy
    # ------------------------------------------------------------------

    async def proxy_content(self, library_id: str, item_id: str, subpath: str,
                            creator_user: Dict[str, Any] = None) -> httpx.Response:
        """Proxy a permalink content request to the Library Manager.

        Args:
            library_id: Library UUID.
            item_id: Content item UUID.
            subpath: Remaining path after the item ID (e.g. ``content/full.md``).
            creator_user: LAMB user dict.

        Returns:
            httpx.Response with body already read.

        Raises:
            HTTPException: If subpath contains path traversal sequences.
        """
        if ".." in subpath or subpath.startswith("/"):
            raise HTTPException(status_code=400, detail="Invalid content path")
        config = self._get_library_config(creator_user)
        # Metadata publishes the storage filename. The manager serves the full
        # Markdown at /content. Other files (including originals named full.md)
        # already have an exact route.
        if subpath == "content/full.md":
            subpath = "content"
        # FastAPI decoded the incoming path. Restore the escaping so characters
        # such as ? and # remain part of the filename at the next HTTP hop.
        path = f"/libraries/{library_id}/items/{item_id}/{quote(subpath, safe='/')}"
        return await self._fetch_bytes("GET", path, config)
