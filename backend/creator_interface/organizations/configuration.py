"""Organization configuration, usage, export and system synchronization."""

from fastapi import APIRouter, HTTPException, Depends, Request
from typing import Dict, Any
from datetime import datetime
from .common import current, logger, security
from .schemas import OrganizationUsage, ErrorResponse
from .views import sanitize_org_config, export_org_config, sanitize_organization


router = APIRouter()


@router.get(
    "/organizations/{slug}/config",
    tags=["Organization Management"],
    summary="Get Organization Configuration",
    description="""Get the full configuration of an organization.

Example Request:
```bash
curl -X GET 'http://localhost:8000/creator/admin/organizations/engineering/config' \\
-H 'Authorization: Bearer <admin_token>'
```

Example Success Response:
```json
{
  "version": "1.0",
  "setups": {
    "default": {
      "name": "Production Setup",
      "providers": {
        "openai": {
          "api_key": "encrypted:...",
          "models": ["gpt-4o-mini"]
        }
      }
    }
  },
  "features": {
    "rag_enabled": true,
    "mcp_enabled": true
  },
  "limits": {
    "usage": {
      "tokens_per_month": 1000000
    }
  }
}
```
    """,
    dependencies=[Depends(security)],
    responses={
        200: {"description": "Organization configuration retrieved"},
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Admin privileges required"},
        404: {"model": ErrorResponse, "description": "Organization not found"},
        500: {"model": ErrorResponse, "description": "Internal server error"}
    }
)
async def get_organization_config(
    request: Request,
    slug: str
):
    """Get organization configuration"""
    school = current()
    try:
        await school.verify_admin_access(request)

        # Call database manager directly (same as core function)
        logger.info(f"Getting organization config for: {slug}")
        org = school.db_manager.get_organization_by_slug(slug)
        if not org:
            raise HTTPException(status_code=404, detail=f"Organization '{slug}' not found")

        # SECURITY: Sanitize config to remove API keys before sending to frontend
        return sanitize_org_config(org['config'])

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting organization config: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.put(
    "/organizations/{slug}/config",
    tags=["Organization Management"],
    summary="Update Organization Configuration",
    description="""Update the full configuration of an organization.

Example Request:
```bash
curl -X PUT 'http://localhost:8000/creator/admin/organizations/engineering/config' \\
-H 'Authorization: Bearer <admin_token>' \\
-H 'Content-Type: application/json' \\
-d '{
  "config": {
    "version": "1.0",
    "setups": {
      "default": {
        "name": "Updated Setup",
        "providers": {
          "openai": {
            "api_key": "sk-new-key",
            "models": ["gpt-4o-mini", "gpt-4o"]
          }
        }
      }
    }
  }
}'
```

Example Success Response:
```json
{
  "message": "Configuration updated successfully",
  "config": {...}
}
```
    """,
    dependencies=[Depends(security)],
    responses={
        200: {"description": "Configuration updated successfully"},
        400: {"model": ErrorResponse, "description": "Invalid configuration"},
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Admin privileges required"},
        404: {"model": ErrorResponse, "description": "Organization not found"},
        500: {"model": ErrorResponse, "description": "Internal server error"}
    }
)
async def update_organization_config(
    request: Request,
    slug: str,
    config_data: Dict[str, Any]
):
    """Update organization configuration"""
    school = current()
    try:
        await school.verify_admin_access(request)

        # Call database manager directly (same as core function)
        logger.info(f"Updating organization config for: {slug}")

        # Get organization
        org = school.db_manager.get_organization_by_slug(slug)
        if not org:
            raise HTTPException(status_code=404, detail=f"Organization '{slug}' not found")

        # Update config
        success = school.db_manager.update_organization_config(org['id'], config_data)
        if not success:
            raise HTTPException(status_code=500, detail="Failed to update configuration")

        # SECURITY: Do not echo back the full config with API keys
        # Return sanitized version instead
        return {"message": "Configuration updated successfully", "config": sanitize_org_config(config_data)}

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating organization config: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get(
    "/organizations/{slug}/usage",
    tags=["Organization Management"],
    summary="Get Organization Usage",
    description="""Get current usage statistics for an organization.

Example Request:
```bash
curl -X GET 'http://localhost:8000/creator/admin/organizations/engineering/usage' \\
-H 'Authorization: Bearer <admin_token>'
```

Example Success Response:
```json
{
  "limits": {
    "tokens_per_month": 1000000,
    "max_assistants": 100,
    "storage_gb": 10
  },
  "current": {
    "tokens_this_month": 150000,
    "storage_used_gb": 2.5,
    "last_reset": "2024-01-01T00:00:00Z"
  },
  "organization": {
    "id": 2,
    "slug": "engineering",
    "name": "Engineering Department"
  }
}
```
    """,
    response_model=OrganizationUsage,
    dependencies=[Depends(security)],
    responses={
        200: {"model": OrganizationUsage, "description": "Usage statistics retrieved"},
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Admin privileges required"},
        404: {"model": ErrorResponse, "description": "Organization not found"},
        500: {"model": ErrorResponse, "description": "Internal server error"}
    }
)
async def get_organization_usage(
    request: Request,
    slug: str
):
    """Get organization usage statistics"""
    school = current()
    try:
        await school.verify_admin_access(request)

        # Call database manager directly (same as core function)
        logger.info(f"Getting organization usage for: {slug}")

        # Get organization
        org = school.db_manager.get_organization_by_slug(slug)
        if not org:
            raise HTTPException(status_code=404, detail=f"Organization '{slug}' not found")

        # Get usage from config
        usage_limits = org['config'].get('limits', {}).get('usage', {})
        current_usage = org['config'].get('limits', {}).get('current_usage', {})

        return {
            "limits": usage_limits,
            "current": current_usage,
            "organization": {
                "id": org['id'],
                "slug": org['slug'],
                "name": org['name']
            }
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting organization usage: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get(
    "/organizations/{slug}/export",
    tags=["Organization Management"],
    summary="Export Organization Configuration",
    description="""Export portable organization settings and resource counts as JSON.

Example Request:
```bash
curl -X GET 'http://localhost:8000/creator/admin/organizations/engineering/export' \\
-H 'Authorization: Bearer <admin_token>'
```

Example Success Response:
```json
{
  "export_version": "1.0",
  "export_date": "2024-01-15T10:00:00Z",
  "organization": {
    "slug": "engineering",
    "name": "Engineering Department",
    "config": {...}
  },
  "statistics": {
    "users_count": 25,
    "assistants_count": 150,
    "collections_count": 30
  }
}
```
    """,
    dependencies=[Depends(security)],
    responses={
        200: {"description": "Organization configuration exported"},
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Admin privileges required"},
        404: {"model": ErrorResponse, "description": "Organization not found"},
        500: {"model": ErrorResponse, "description": "Internal server error"}
    }
)
async def export_organization(
    request: Request,
    slug: str
):
    """Export organization configuration"""
    school = current()
    try:
        await school.verify_admin_access(request)

        # Call database manager directly (same as core function)
        logger.info(f"Exporting organization: {slug}")

        org = school.db_manager.get_organization_by_slug(slug)
        if not org:
            raise HTTPException(status_code=404, detail=f"Organization '{slug}' not found")

        export_data = {
            "export_version": "1.0",
            "export_date": datetime.now().isoformat(),
            "organization": {
                "slug": org['slug'],
                "name": org['name'],
                "config": export_org_config(org['config'])
            },
            "statistics": school.db_manager.count_organization_resources(org['id'])
        }

        return export_data

    except HTTPException:
        raise
    except Exception:
        logger.exception("Error exporting organization")
        raise HTTPException(status_code=500, detail="Failed to export organization") from None


@router.post(
    "/organizations/system/sync",
    tags=["Organization Management"],
    summary="Sync System Organization",
    description="""Sync the system organization ('lamb') with environment variables.

Example Request:
```bash
curl -X POST 'http://localhost:8000/creator/admin/organizations/system/sync' \\
-H 'Authorization: Bearer <admin_token>'
```

Example Success Response:
```json
{
  "message": "System organization synced successfully",
  "organization": {
    "id": 1,
    "slug": "lamb",
    "name": "LAMB System Organization",
    "config": {...}
  }
}
```
    """,
    dependencies=[Depends(security)],
    responses={
        200: {"description": "System organization synced successfully"},
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Admin privileges required"},
        404: {"model": ErrorResponse, "description": "System organization not found"},
        500: {"model": ErrorResponse, "description": "Internal server error"}
    }
)
async def sync_system_organization(
    request: Request
):
    """Sync system organization with environment variables"""
    school = current()
    try:
        await school.verify_admin_access(request)

        # Call database manager directly (same as core function)
        logger.info("Syncing system organization with environment variables")

        # Get system organization
        system_org = school.db_manager.get_organization_by_slug("lamb")
        if not system_org:
            raise HTTPException(status_code=404, detail="System organization not found")

        # Sync with environment
        school.db_manager.sync_system_org_with_env(system_org['id'])

        # Get updated organization
        updated_org = school.db_manager.get_organization_by_id(system_org['id'])

        return {
            "message": "System organization synced successfully",
            "organization": sanitize_organization(updated_org)
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error syncing system organization: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))
