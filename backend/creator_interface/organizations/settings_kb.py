"""Current knowledge base server and embedding choices."""

from fastapi import APIRouter, HTTPException, Depends, Request
from typing import Dict, Any, Optional
import httpx
from .common import current, logger, security
from .schemas import OrgAdminKBSettings, KBTestRequest, KbEmbeddingsConfigUpdate


router = APIRouter()


def _kb_token(kb_url: str, kb_server: Dict[str, Any], organization: Dict[str, Any]) -> str:
    """The token for a request this router sends to an organization's KB server (lamb.kb_destination)."""
    from lamb import kb_destination
    return kb_destination.token_for(kb_url, (kb_server or {}).get('api_key'), (organization or {}).get('slug', '')) or ""


@router.get(
    "/org-admin/settings/kb",
    tags=["Organization Admin - Settings"],
    summary="Get KB Server Settings",
    description="""Get Knowledge Base server configuration for the organization.
\x20\x20\x20\x20
Example Request:
```bash
curl -X GET 'http://localhost:8000/creator/admin/org-admin/settings/kb' \\
-H 'Authorization: Bearer <org_admin_token>'
```

Example Success Response:
```json
{
  "url": "http://kb:9090",
  "api_key_set": true,
  "embedding_model": "all-MiniLM-L6-v2",
  "collection_defaults": {
    "chunk_size": 1000,
    "chunk_overlap": 200
  }
}
```
    """,
    dependencies=[Depends(security)]
)
async def get_kb_settings(request: Request, org: Optional[str] = None):
    """Get organization KB server settings"""
    school = current()
    try:
        # If org parameter is provided, get organization by slug
        target_org_id = None
        if org:
            target_organization = school.db_manager.get_organization_by_slug(org)
            if not target_organization:
                raise HTTPException(status_code=404, detail=f"Organization '{org}' not found")
            target_org_id = target_organization['id']

        admin_info = await school.verify_organization_admin_access(request, target_org_id)
        organization = admin_info['organization']

        config = organization.get('config', {})
        kb_server = config.get('kb_server', {})

        return {
            "url": kb_server.get('url', ''),
            "api_key_set": bool(kb_server.get('api_key')),
            "embedding_model": kb_server.get('embedding_model', ''),
            "collection_defaults": kb_server.get('collection_defaults', {})
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting KB settings: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post(
    "/org-admin/settings/kb/test",
    tags=["Organization Admin - Settings"],
    summary="Test KB Server Connection",
    description="""Test connection to Knowledge Base server before saving configuration.
\x20\x20\x20\x20
Tests both the health endpoint and API authentication.

Example Request:
```bash
curl -X POST 'http://localhost:8000/creator/admin/org-admin/settings/kb/test' \\
-H 'Authorization: Bearer <org_admin_token>' \\
-H 'Content-Type: application/json' \\
-d '{
  "url": "http://kb:9090",
  "api_key": "your-api-key"
}'
```

Example Success Response:
```json
{
  "success": true,
  "message": "Successfully connected to KB server",
  "version": "1.0.0",
  "collections_count": 5
}
```

Example Error Response:
```json
{
  "success": false,
  "message": "Connection timeout - check if KB server is running and URL is correct"
}
```
    """,
    dependencies=[Depends(security)]
)
async def test_kb_connection(
    request: Request,
    test_data: KBTestRequest,
    org: Optional[str] = None
):
    """Test connection to KB server"""
    school = current()
    try:
        # Verify admin access and get organization config
        target_org_id = None
        if org:
            target_organization = school.db_manager.get_organization_by_slug(org)
            if not target_organization:
                raise HTTPException(status_code=404, detail=f"Organization '{org}' not found")
            target_org_id = target_organization['id']

        admin_info = await school.verify_organization_admin_access(request, target_org_id)
        organization = admin_info['organization']

        # Get existing KB config to use existing API key if requested
        config = organization.get('config', {})
        existing_kb_config = config.get('kb_server', {})

        # Use existing API key if placeholder is sent
        api_key_to_test = test_data.api_key
        if test_data.api_key == 'USE_EXISTING':
            # The stored key is tried against the address in this request, which the caller chooses:
            # a stored copy of the deployment's token is not sent to an address that is not the
            # deployment's KB server (lamb.kb_destination).
            from lamb import kb_destination
            api_key_to_test = kb_destination.withhold_deployment_copy(
                test_data.url, existing_kb_config.get('api_key', ''), organization.get('slug', '')) or ''
            if not api_key_to_test:
                return {
                    "success": False,
                    "message": "No existing API key found. Please enter one to test."
                }

        # Validate URL format
        url = test_data.url.rstrip('/')
        if not url.startswith(('http://', 'https://')):
            return {
                "success": False,
                "message": "URL must start with http:// or https://"
            }

        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                # Test 1: Health endpoint
                health_response = await client.get(f"{url}/health")

                if health_response.status_code != 200:
                    return {
                        "success": False,
                        "message": f"KB server health check failed (status: {health_response.status_code})"
                    }

                health_data = health_response.json()

                # Test 2: Collections endpoint (verifies API key)
                # Use an endpoint that requires authentication to properly validate the API key
                # Try /api/collections first, if that doesn't work, try /database/status
                collections_response = await client.get(
                    f"{url}/api/collections",
                    headers={"Authorization": f"Bearer {api_key_to_test}"}
                )

                # If collections endpoint returns 404, try database/status as alternative auth test
                if collections_response.status_code == 404:
                    # Try alternative endpoint that requires auth
                    db_status_response = await client.get(
                        f"{url}/database/status",
                        headers={"Authorization": f"Bearer {api_key_to_test}"}
                    )

                    if db_status_response.status_code == 401:
                        return {
                            "success": False,
                            "message": "API key authentication failed - invalid key"
                        }
                    elif db_status_response.status_code == 403:
                        return {
                            "success": False,
                            "message": "API key authentication failed - insufficient permissions"
                        }
                    elif db_status_response.status_code != 200:
                        return {
                            "success": False,
                            "message": f"API key validation failed (status: {db_status_response.status_code})"
                        }
                    # If database/status returns 200, API key is valid
                    # Collections endpoint might not exist or return 404 for empty collections
                elif collections_response.status_code == 401:
                    return {
                        "success": False,
                        "message": "API key authentication failed - invalid key"
                    }
                elif collections_response.status_code == 403:
                    return {
                        "success": False,
                        "message": "API key authentication failed - insufficient permissions"
                    }
                elif collections_response.status_code != 200:
                    return {
                        "success": False,
                        "message": f"API endpoint test failed (status: {collections_response.status_code})"
                    }

                # Success - extract info (only if collections endpoint returned 200)
                if collections_response.status_code == 200:
                    try:
                        collections_response.json()
                    except:
                        pass

                return {
                    "success": True,
                    "message": "Successfully connected to KB server",
                    "version": health_data.get('version', 'unknown')
                }

        except httpx.TimeoutException:
            return {
                "success": False,
                "message": "Connection timeout - check if KB server is running and URL is correct"
            }
        except httpx.ConnectError:
            return {
                "success": False,
                "message": "Connection refused - check if KB server is running at this URL"
            }
        except Exception as e:
            return {
                "success": False,
                "message": f"Connection test failed: {str(e)}"
            }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error testing KB connection: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.put(
    "/org-admin/settings/kb",
    tags=["Organization Admin - Settings"],
    summary="Update KB Server Settings",
    description="""Update Knowledge Base server configuration.
\x20\x20\x20\x20
Connection is tested before saving. If test fails, update is rejected.

Example Request:
```bash
curl -X PUT 'http://localhost:8000/creator/admin/org-admin/settings/kb' \\
-H 'Authorization: Bearer <org_admin_token>' \\
-H 'Content-Type: application/json' \\
-d '{
  "url": "http://kb:9090",
  "api_key": "new-api-key",
  "embedding_model": "all-MiniLM-L6-v2",
  "collection_defaults": {
    "chunk_size": 1000,
    "chunk_overlap": 200
  }
}'
```

Example Success Response:
```json
{
  "message": "KB server settings updated successfully"
}
```
    """,
    dependencies=[Depends(security)]
)
async def update_kb_settings(
    request: Request,
    settings: OrgAdminKBSettings,
    org: Optional[str] = None
):
    """Update organization KB server settings"""
    school = current()
    try:
        # If org parameter is provided, get organization by slug
        target_org_id = None
        if org:
            target_organization = school.db_manager.get_organization_by_slug(org)
            if not target_organization:
                raise HTTPException(status_code=404, detail=f"Organization '{org}' not found")
            target_org_id = target_organization['id']

        admin_info = await school.verify_organization_admin_access(request, target_org_id)
        org_id = admin_info['organization_id']
        organization = admin_info['organization']

        # Validate URL format
        url = settings.url.rstrip('/')
        if not url.startswith(('http://', 'https://')):
            raise HTTPException(status_code=400, detail="URL must start with http:// or https://")

        # Get existing config to preserve API key if not provided
        config = organization.get('config', {})
        existing_kb_config = config.get('kb_server', {})
        # Without a new key the stored one is tried against the new address, which the caller chooses:
        # a stored copy of the deployment's token is not sent to an address that is not the
        # deployment's KB server (lamb.kb_destination).
        from lamb import kb_destination
        api_key_to_test = settings.api_key if settings.api_key else (kb_destination.withhold_deployment_copy(
            url, existing_kb_config.get('api_key', ''), organization.get('slug', '')) or '')

        # Mandatory connection test before saving
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                # Test health endpoint
                health_response = await client.get(f"{url}/health")

                if health_response.status_code != 200:
                    raise HTTPException(
                        status_code=400,
                        detail=f"KB server health check failed (status: {health_response.status_code})"
                    )

                # Test collections endpoint (verifies API key)
                # Use an endpoint that requires authentication to properly validate the API key
                collections_response = await client.get(
                    f"{url}/api/collections",
                    headers={"Authorization": f"Bearer {api_key_to_test}"}
                )

                # If collections endpoint returns 404, try database/status as alternative auth test
                if collections_response.status_code == 404:
                    # Try alternative endpoint that requires auth
                    db_status_response = await client.get(
                        f"{url}/database/status",
                        headers={"Authorization": f"Bearer {api_key_to_test}"}
                    )

                    if db_status_response.status_code == 401:
                        raise HTTPException(
                            status_code=400,
                            detail="API key authentication failed - invalid key"
                        )
                    elif db_status_response.status_code == 403:
                        raise HTTPException(
                            status_code=400,
                            detail="API key authentication failed - insufficient permissions"
                        )
                    elif db_status_response.status_code != 200:
                        raise HTTPException(
                            status_code=400,
                            detail=f"API key validation failed (status: {db_status_response.status_code})"
                        )
                    # If database/status returns 200, API key is valid
                elif collections_response.status_code == 401:
                    raise HTTPException(
                        status_code=400,
                        detail="API key authentication failed - invalid key"
                    )
                elif collections_response.status_code == 403:
                    raise HTTPException(
                        status_code=400,
                        detail="API key authentication failed - insufficient permissions"
                    )
                elif collections_response.status_code != 200:
                    raise HTTPException(
                        status_code=400,
                        detail=f"API endpoint test failed (status: {collections_response.status_code})"
                    )

        except httpx.TimeoutException:
            raise HTTPException(
                status_code=400,
                detail="Connection timeout - check if KB server is running and URL is correct"
            )
        except httpx.ConnectError:
            raise HTTPException(
                status_code=400,
                detail="Connection refused - check if KB server is running at this URL"
            )
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"Connection test failed: {str(e)}")

        # Connection test passed - update configuration
        if 'kb_server' not in config:
            config['kb_server'] = {}

        config['kb_server']['url'] = url

        # Update API key only if provided
        if settings.api_key:
            config['kb_server']['api_key'] = settings.api_key

        # Update embedding model if provided
        if settings.embedding_model:
            config['kb_server']['embedding_model'] = settings.embedding_model

        # Update collection defaults if provided
        if settings.collection_defaults:
            config['kb_server']['collection_defaults'] = settings.collection_defaults

        # Save configuration
        if not school.db_manager.update_organization_config(org_id, config):
            raise HTTPException(status_code=500, detail="Failed to update KB settings")

        logger.info(f"Organization admin {admin_info['user_email']} updated KB server settings")
        return {"message": "KB server settings updated successfully"}

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating KB settings: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get(
    "/org-admin/settings/kb/embeddings-config",
    tags=["Organization Admin - Settings"],
    summary="Get KB Server Embeddings Configuration",
    description="""Get the current embeddings configuration from the Knowledge Base server.
\x20\x20\x20\x20
This endpoint proxies the request to the KB server's /config/embeddings endpoint.

Example Request:
```bash
curl -X GET 'http://localhost:8000/creator/admin/org-admin/settings/kb/embeddings-config' \\
-H 'Authorization: Bearer <org_admin_token>'
```

Example Success Response:
```json
{
  "vendor": "openai",
  "model": "text-embedding-3-small",
  "api_endpoint": "https://api.openai.com/v1/embeddings",
  "apikey_configured": true,
  "apikey_masked": "sk-proj-********************************OuIbNA",
  "config_source": "env"
}
```
    """,
    dependencies=[Depends(security)]
)
async def get_kb_embeddings_config(request: Request, org: Optional[str] = None):
    """Get KB server embeddings configuration (proxied to KB server)"""
    school = current()
    try:
        # Get organization
        target_org_id = None
        if org:
            target_organization = school.db_manager.get_organization_by_slug(org)
            if not target_organization:
                raise HTTPException(status_code=404, detail=f"Organization '{org}' not found")
            target_org_id = target_organization['id']

        admin_info = await school.verify_organization_admin_access(request, target_org_id)
        organization = admin_info['organization']

        # Get KB server config
        config = organization.get('config', {})
        kb_server = config.get('kb_server', {})
        kb_url = kb_server.get('url', '')

        if not kb_url:
            raise HTTPException(
                status_code=400,
                detail="KB server URL not configured"
            )

        # Proxy request to KB server
        async with httpx.AsyncClient() as client:
            response = await client.get(
                f"{kb_url}/config/embeddings",
                headers={"Authorization": f"Bearer {_kb_token(kb_url, kb_server, organization)}"}
            )

            if response.status_code != 200:
                raise HTTPException(
                    status_code=response.status_code,
                    detail=f"KB server returned error: {response.text}"
                )

            return response.json()

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting KB embeddings config: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.put(
    "/org-admin/settings/kb/embeddings-config",
    tags=["Organization Admin - Settings"],
    summary="Update KB Server Embeddings Configuration",
    description="""Update the embeddings configuration on the Knowledge Base server.
\x20\x20\x20\x20
This endpoint proxies the request to the KB server's PUT /config/embeddings endpoint.

Example Request:
```bash
curl -X PUT 'http://localhost:8000/creator/admin/org-admin/settings/kb/embeddings-config' \\
-H 'Authorization: Bearer <org_admin_token>' \\
-H 'Content-Type: application/json' \\
-d '{"apikey": "sk-new-key-here"}'
```

Example Success Response:
```json
{
  "message": "Embeddings configuration updated successfully"
}
```
    """,
    dependencies=[Depends(security)]
)
async def update_kb_embeddings_config(
    request: Request,
    config_update: KbEmbeddingsConfigUpdate,
    org: Optional[str] = None
):
    """Update KB server embeddings configuration (proxied to KB server)"""
    school = current()
    try:
        # Get organization
        target_org_id = None
        if org:
            target_organization = school.db_manager.get_organization_by_slug(org)
            if not target_organization:
                raise HTTPException(status_code=404, detail=f"Organization '{org}' not found")
            target_org_id = target_organization['id']

        admin_info = await school.verify_organization_admin_access(request, target_org_id)
        organization = admin_info['organization']

        # Get KB server config
        config = organization.get('config', {})
        kb_server = config.get('kb_server', {})
        kb_url = kb_server.get('url', '')

        if not kb_url:
            raise HTTPException(
                status_code=400,
                detail="KB server URL not configured"
            )

        # The embeddings configuration of a KB server applies to every organization that uses it.
        # On the deployment's own KB server only the system administrator changes it.
        from lamb import kb_destination
        if kb_destination.is_deployment_kb(kb_url) and admin_info.get('role') != 'system_admin':
            raise HTTPException(
                status_code=403,
                detail="The embeddings configuration of the shared KB server is changed by the system administrator"
            )

        # Build payload with only provided fields
        payload = {}
        if config_update.vendor is not None:
            payload['vendor'] = config_update.vendor
        if config_update.model is not None:
            payload['model'] = config_update.model
        if config_update.api_endpoint is not None:
            payload['api_endpoint'] = config_update.api_endpoint
        if config_update.apikey is not None:
            payload['apikey'] = config_update.apikey
        if config_update.apply_to_all_kb is not None:
            payload['apply_to_all_kb'] = config_update.apply_to_all_kb

        # Proxy request to KB server
        async with httpx.AsyncClient() as client:
            # First, update the config
            response = await client.put(
                f"{kb_url}/config/embeddings",
                json=payload,
                headers={"Authorization": f"Bearer {_kb_token(kb_url, kb_server, organization)}"}
            )

            if response.status_code != 200:
                raise HTTPException(
                    status_code=response.status_code,
                    detail=f"KB server returned error: {response.text}"
                )

            # If apply_to_all_kb is True, also update all existing KB collections
            bulk_update_result = None
            if config_update.apply_to_all_kb and config_update.apikey:
                bulk_response = await client.put(
                    f"{kb_url}/collections/owner/{organization['id']}/embeddings",
                    json={
                        "embeddings_model": {
                            "apikey": config_update.apikey
                        }
                    },
                    headers={"Authorization": f"Bearer {_kb_token(kb_url, kb_server, organization)}"}
                )

                if bulk_response.status_code == 200:
                    bulk_update_result = bulk_response.json()
                    logger.info(f"Organization admin {admin_info['user_email']} applied new API key to {bulk_update_result.get('updated', 0)} KB collections")
                else:
                    logger.warning(f"Bulk update failed with status {bulk_response.status_code}: {bulk_response.text}")

            logger.info(f"Organization admin {admin_info['user_email']} updated KB server embeddings config")
            return {
                "message": "Embeddings configuration updated successfully",
                "bulk_update": bulk_update_result
            }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating KB embeddings config: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))
