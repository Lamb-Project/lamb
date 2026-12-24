"""School sign-up and access to the application API."""

from fastapi import APIRouter, HTTPException, Depends, Request
from typing import Optional
from .common import current, logger, security
from .schemas import OrgAdminSignupSettings, OrgAdminApiAccessSettings


router = APIRouter()


@router.get(
    "/org-admin/settings/signup",
    tags=["Organization Admin - Settings"],
    summary="Get Signup Settings",
    description="Get current signup settings for the organization",
    dependencies=[Depends(security)]
)
async def get_signup_settings(request: Request, org: Optional[str] = None):
    """Get organization signup settings"""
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
        features = config.get('features', {})

        return {
            "signup_enabled": features.get('signup_enabled', False),
            "signup_key": features.get('signup_key', ''),
            "signup_key_masked": bool(features.get('signup_key'))
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting signup settings: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.put(
    "/org-admin/settings/signup",
    tags=["Organization Admin - Settings"],
    summary="Update Signup Settings",
    description="""Update signup settings for the organization.

Example Request:
```bash
curl -X PUT 'http://localhost:8000/creator/admin/org-admin/settings/signup' \\
-H 'Authorization: Bearer <org_admin_token>' \\
-H 'Content-Type: application/json' \\
-d '{
  "signup_enabled": true,
  "signup_key": "my-org-signup-key-2024"
}'
```
    """,
    dependencies=[Depends(security)]
)
async def update_signup_settings(request: Request, settings: OrgAdminSignupSettings, org: Optional[str] = None):
    """Update organization signup settings"""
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

        # Validate signup key if signup is enabled
        if settings.signup_enabled:
            if not settings.signup_key or len(settings.signup_key.strip()) == 0:
                raise HTTPException(status_code=400, detail="Signup key is required when signup is enabled")

            # Validate signup key format
            is_valid, error_msg = school.db_manager.validate_signup_key_format(settings.signup_key)
            if not is_valid:
                raise HTTPException(status_code=400, detail=f"Invalid signup key: {error_msg}")

            # Check uniqueness (excluding current organization)
            if not school.db_manager.validate_signup_key_uniqueness(settings.signup_key, exclude_org_id=org_id):
                raise HTTPException(status_code=400, detail="Signup key already exists in another organization")

        # Update organization configuration
        config = organization.get('config', {})
        if 'features' not in config:
            config['features'] = {}

        config['features']['signup_enabled'] = settings.signup_enabled
        if settings.signup_enabled and settings.signup_key:
            config['features']['signup_key'] = settings.signup_key.strip()
        elif 'signup_key' in config['features']:
            del config['features']['signup_key']

        # Save configuration
        if not school.db_manager.update_organization_config(org_id, config):
            raise HTTPException(status_code=500, detail="Failed to update signup settings")

        return {"message": "Signup settings updated successfully"}

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating signup settings: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get(
    "/org-admin/settings/api-access",
    tags=["Organization Admin - Settings"],
    summary="Get Creator API Access",
    description="Whether creators of the organization may create personal API keys for the OpenAI-compatible API.",
    dependencies=[Depends(security)]
)
async def get_api_access_settings(request: Request, org: Optional[str] = None):
    school = current()
    target_org_id = None
    if org:
        target_organization = school.db_manager.get_organization_by_slug(org)
        if not target_organization:
            raise HTTPException(status_code=404, detail=f"Organization '{org}' not found")
        target_org_id = target_organization['id']
    admin_info = await school.verify_organization_admin_access(request, target_org_id)
    features = admin_info['organization'].get('config', {}).get('features', {})
    return {"api_access": bool(features.get('api_access', False))}


@router.put(
    "/org-admin/settings/api-access",
    tags=["Organization Admin - Settings"],
    summary="Update Creator API Access",
    description="""Enable or disable personal API keys for the organization's creators. Disabling stops every existing key of the organization at once; keys are not deleted.

Example Request:
```bash
curl -X PUT 'http://localhost:8000/creator/admin/org-admin/settings/api-access' \\
-H 'Authorization: Bearer <org_admin_token>' -H 'Content-Type: application/json' \\
-d '{"api_access": true}'
```
""",
    dependencies=[Depends(security)]
)
async def update_api_access_settings(request: Request, settings: OrgAdminApiAccessSettings, org: Optional[str] = None):
    school = current()
    target_org_id = None
    if org:
        target_organization = school.db_manager.get_organization_by_slug(org)
        if not target_organization:
            raise HTTPException(status_code=404, detail=f"Organization '{org}' not found")
        target_org_id = target_organization['id']
    admin_info = await school.verify_organization_admin_access(request, target_org_id)
    config = admin_info['organization'].get('config', {})
    config.setdefault('features', {})['api_access'] = settings.api_access
    if not school.db_manager.update_organization_config(admin_info['organization_id'], config):
        raise HTTPException(status_code=500, detail="Failed to update API access")
    return {"api_access": settings.api_access}
