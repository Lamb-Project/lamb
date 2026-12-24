"""Creator links, installation settings and learning activities."""

from fastapi import APIRouter, HTTPException, Depends, Request
from typing import Optional
from creator_interface.request_data import invalid, read_object, text_fields
from lamb.auth_context import AuthContext, get_auth_context
from .common import current, logger, security
from .schemas import LtiCreatorKeySettings, LtiCreatorKeyResponse


creator = APIRouter()
router = APIRouter()


@creator.get(
    "/org-admin/settings/lti-creator",
    tags=["Organization Admin - Settings"],
    summary="Get LTI Creator Key Settings",
    description="""Get the current LTI creator key configuration for the organization.
\x20\x20\x20\x20
LTI creator keys allow users to log into the LAMB Creator Interface via LTI from their LMS.

Example Request:
```bash
curl -X GET 'http://localhost:8000/creator/admin/org-admin/settings/lti-creator' \\
-H 'Authorization: Bearer <org_admin_token>'
```

Example Response:
```json
{
  "has_key": true,
  "oauth_consumer_key": "myorg_creator",
  "enabled": true,
  "launch_url": "https://lamb.example.edu/lamb/v1/lti_creator/launch",
  "created_at": 1678886400
}
```
    """,
    dependencies=[Depends(security)]
)
async def get_lti_creator_settings(request: Request, org: Optional[str] = None):
    """Get LTI creator key settings for the organization"""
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
        org_id = admin_info['organization_id']
        organization = admin_info['organization']

        # System org cannot have LTI creator keys
        if organization.get('is_system'):
            return LtiCreatorKeyResponse(
                has_key=False,
                enabled=False,
                launch_url=None
            )

        # Get LTI creator key
        lti_key = school.db_manager.get_lti_creator_key(org_id)

        if not lti_key:
            return LtiCreatorKeyResponse(
                has_key=False,
                enabled=False,
                launch_url=None
            )

        # Build launch URL
        import os
        public_base_url = os.getenv("LAMB_PUBLIC_BASE_URL", "").strip().rstrip("/")
        launch_url = f"{public_base_url}/lamb/v1/lti_creator/launch" if public_base_url else None

        return LtiCreatorKeyResponse(
            has_key=True,
            oauth_consumer_key=lti_key['oauth_consumer_key'],
            enabled=lti_key['enabled'],
            launch_url=launch_url,
            created_at=lti_key['created_at']
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting LTI creator settings: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@creator.put(
    "/org-admin/settings/lti-creator",
    tags=["Organization Admin - Settings"],
    summary="Update LTI Creator Key Settings",
    description="""Create or update LTI creator key for the organization.

The oauth_consumer_key must be unique across all organizations. A recommended format is:
`{org_slug}_{custom_name}` (e.g., "engineering_creator").

Note: System organization cannot have LTI creator keys.

Example Request:
```bash
curl -X PUT 'http://localhost:8000/creator/admin/org-admin/settings/lti-creator' \\
-H 'Authorization: Bearer <org_admin_token>' \\
-H 'Content-Type: application/json' \\
-d '{
  "oauth_consumer_key": "myorg_creator",
  "oauth_consumer_secret": "my-secret-key-here",
  "enabled": true
}'
```

Example Response:
```json
{
  "message": "LTI creator key updated successfully",
  "oauth_consumer_key": "myorg_creator",
  "launch_url": "https://lamb.example.edu/lamb/v1/lti_creator/launch"
}
```
    """,
    dependencies=[Depends(security)]
)
async def update_lti_creator_settings(
    request: Request,
    settings: LtiCreatorKeySettings,
    org: Optional[str] = None
):
    """Create or update LTI creator key for the organization"""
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
        org_id = admin_info['organization_id']
        organization = admin_info['organization']

        # System org cannot have LTI creator keys
        if organization.get('is_system'):
            raise HTTPException(
                status_code=400,
                detail="System organization cannot have LTI creator keys"
            )

        # Check if key already exists
        existing_key = school.db_manager.get_lti_creator_key(org_id)

        # A new secret, or a new key next to the stored secret, must leave a secret that proves something.
        from lamb import lti_security
        candidate_key = settings.oauth_consumer_key or (existing_key or {}).get('oauth_consumer_key')
        candidate_secret = settings.oauth_consumer_secret or (existing_key or {}).get('oauth_consumer_secret')
        if (settings.oauth_consumer_secret or settings.oauth_consumer_key) and candidate_secret:
            minimum = (lti_security.MIN_SECRET_LENGTH if settings.oauth_consumer_secret
                       else lti_security.MIN_ACCEPTED_SECRET_LENGTH)
            problem = lti_security.secret_problem(candidate_secret, candidate_key, minimum=minimum)
            if problem:
                raise HTTPException(status_code=400, detail=f"This LTI secret cannot be used: {problem}.")

        if existing_key:
            # Update existing key
            success = school.db_manager.update_lti_creator_key(
                organization_id=org_id,
                oauth_consumer_key=settings.oauth_consumer_key,
                oauth_consumer_secret=settings.oauth_consumer_secret,
                enabled=settings.enabled
            )

            if not success:
                raise HTTPException(
                    status_code=400,
                    detail="Failed to update LTI creator key. The consumer key may already be in use."
                )

            message = "LTI creator key updated successfully"
        else:
            # Create new key
            if not settings.oauth_consumer_key or not settings.oauth_consumer_secret:
                raise HTTPException(
                    status_code=400,
                    detail="Both oauth_consumer_key and oauth_consumer_secret are required to create a new LTI creator key"
                )

            key_id = school.db_manager.create_lti_creator_key(
                organization_id=org_id,
                oauth_consumer_key=settings.oauth_consumer_key,
                oauth_consumer_secret=settings.oauth_consumer_secret,
                enabled=settings.enabled if settings.enabled is not None else True
            )

            if not key_id:
                raise HTTPException(
                    status_code=400,
                    detail="Failed to create LTI creator key. The consumer key may already be in use."
                )

            message = "LTI creator key created successfully"

        # Build launch URL
        import os
        public_base_url = os.getenv("LAMB_PUBLIC_BASE_URL", "").strip().rstrip("/")
        launch_url = f"{public_base_url}/lamb/v1/lti_creator/launch" if public_base_url else None

        # Get final key for response
        final_key = school.db_manager.get_lti_creator_key(org_id)

        logger.info(f"Organization admin {admin_info['user_email']} updated LTI creator key")
        return {
            "message": message,
            "oauth_consumer_key": final_key['oauth_consumer_key'] if final_key else settings.oauth_consumer_key,
            "launch_url": launch_url
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating LTI creator settings: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@creator.delete(
    "/org-admin/settings/lti-creator",
    tags=["Organization Admin - Settings"],
    summary="Delete LTI Creator Key",
    description="""Delete the LTI creator key for the organization.

This will disable LTI creator access for the organization.
Existing LTI creator users will no longer be able to log in via LTI.

Example Request:
```bash
curl -X DELETE 'http://localhost:8000/creator/admin/org-admin/settings/lti-creator' \\
-H 'Authorization: Bearer <org_admin_token>'
```
    """,
    dependencies=[Depends(security)]
)
async def delete_lti_creator_settings(request: Request, org: Optional[str] = None):
    """Delete LTI creator key for the organization"""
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
        org_id = admin_info['organization_id']

        # Delete the key
        success = school.db_manager.delete_lti_creator_key(org_id)

        if not success:
            raise HTTPException(
                status_code=404,
                detail="No LTI creator key found for this organization"
            )

        logger.info(f"Organization admin {admin_info['user_email']} deleted LTI creator key")
        return {"message": "LTI creator key deleted successfully"}

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error deleting LTI creator settings: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get(
    "/lti-global-config",
    tags=["Admin - LTI"],
    summary="Get global LTI configuration",
    description="Get the global LTI consumer key/secret. System admin only.",
    dependencies=[Depends(security)]
)
async def get_lti_global_config(request: Request, auth: AuthContext = Depends(get_auth_context)):
    """Get global LTI credentials (secret is masked)."""
    school = current()
    try:
        auth.require_system_admin()

        import os
        public_base = os.getenv("LAMB_PUBLIC_BASE_URL", "").strip().rstrip("/")
        launch_url = f"{public_base}/lamb/v1/lti/launch" if public_base else None
        config = school.db_manager.get_lti_global_config()
        if config:
            return {
                "source": "database",
                "launch_url": launch_url,
                "oauth_consumer_key": config["oauth_consumer_key"],
                "oauth_consumer_secret_masked": "********",   # no part of the secret leaves the server
                "oauth_consumer_secret_set": bool(config["oauth_consumer_secret"]),
                "updated_at": config.get("updated_at"),
                "updated_by": config.get("updated_by"),
            }

        env_key = os.getenv("LTI_GLOBAL_CONSUMER_KEY", "lamb")
        env_secret = os.getenv("LTI_GLOBAL_SECRET") or os.getenv("LTI_SECRET", "")
        return {
            "source": "environment",
            "launch_url": launch_url,
            "oauth_consumer_key": env_key,
            "oauth_consumer_secret_masked": "********" if env_secret else "(not set)",
            "oauth_consumer_secret_set": bool(env_secret),
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting LTI global config: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.put(
    "/lti-global-config",
    tags=["Admin - LTI"],
    summary="Update global LTI configuration",
    description="Set or update the global LTI consumer key/secret. System admin only. DB values override .env.",
    dependencies=[Depends(security)]
)
async def update_lti_global_config(request: Request, auth: AuthContext = Depends(get_auth_context)):
    """Update global LTI credentials in the database."""
    school = current()
    try:
        auth.require_system_admin()

        body = await read_object(request)
        text_fields(body, "oauth_consumer_key", "oauth_consumer_secret")
        key = body.get("oauth_consumer_key", "").strip()
        secret = body.get("oauth_consumer_secret", "").strip()
        if not key or not secret:
            raise HTTPException(status_code=400, detail="Both oauth_consumer_key and oauth_consumer_secret are required")

        from lamb import lti_security
        problem = lti_security.secret_problem(secret, key, minimum=lti_security.MIN_SECRET_LENGTH)
        if problem:
            raise HTTPException(status_code=400, detail=f"This LTI secret cannot be used: {problem}.")

        admin_email = auth.user.get("email", "")
        success = school.db_manager.set_lti_global_config(key, secret, updated_by=admin_email)
        if not success:
            raise HTTPException(status_code=500, detail="Failed to update LTI config")

        return {"success": True, "oauth_consumer_key": key}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating LTI global config: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get(
    "/lti-activities",
    tags=["Organization Admin - LTI"],
    summary="List LTI activities for organization",
    description="Get all unified LTI activities bound to the admin's organization.",
    dependencies=[Depends(security)]
)
async def list_lti_activities(request: Request, org: Optional[str] = None, auth: AuthContext = Depends(get_auth_context)):
    """List all LTI activities for the org admin's organization."""
    school = current()
    try:
        # Determine target org
        if org:
            target_org = school.db_manager.get_organization_by_slug(org)
            if not target_org:
                raise HTTPException(status_code=404, detail="Organization not found")
            org_id = target_org['id']
        else:
            org_id = auth.organization.get('id')

        # Check admin access via AuthContext
        if not (auth.is_system_admin or auth.is_org_admin):
            raise HTTPException(status_code=403, detail="Organization admin required")

        if org_id != auth.organization.get('id') and not auth.is_system_admin:
            raise HTTPException(403, 'Organization access required')
        activities = school.db_manager.get_lti_activities_by_org(org_id)

        # Enrich with assistant counts
        for act in activities:
            assistants = school.db_manager.get_activity_assistants(act['id'])
            act['assistant_count'] = len(assistants)
            act['assistants'] = [{'id': a['id'], 'name': a['name']} for a in assistants]

        return {"activities": activities, "count": len(activities)}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error listing LTI activities: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.put(
    "/lti-activities/{activity_id}",
    tags=["Organization Admin - LTI"],
    summary="Update LTI activity",
    description="Update an LTI activity's name or status. Org admin only.",
    dependencies=[Depends(security)]
)
async def update_lti_activity(activity_id: int, request: Request, auth: AuthContext = Depends(get_auth_context)):
    """Update an LTI activity (name, status)."""
    try:
        body = await read_object(request)

        # Get activity and verify org admin access
        from lamb.database_manager import LambDatabaseManager
        _db = LambDatabaseManager()
        connection = _db.get_connection()
        if not connection:
            raise HTTPException(status_code=500, detail="Database error")
        try:
            cursor = connection.cursor()
            cursor.execute(f"SELECT * FROM {_db.table_prefix}lti_activities WHERE id = ?", (activity_id,))
            row = cursor.fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Activity not found")
            columns = [col[0] for col in cursor.description]
            activity = dict(zip(columns, row))
        finally:
            connection.close()

        # Check admin access via AuthContext
        if not (auth.is_system_admin or auth.is_org_admin):
            raise HTTPException(status_code=403, detail="Organization admin required")

        from lamb.activity_access import is_owner
        if not is_owner(activity, auth.user):
            raise HTTPException(403, 'Only the activity owner can change settings')

        text_fields(body, "activity_name", "status")
        if "activity_name" in body and not body["activity_name"].strip():
            invalid("activity_name", "Give this learning activity a name.")
        if "status" in body and body["status"] not in ("active", "disabled"):
            invalid("status", "Use active or disabled for the activity status.")
        updates = {key: body[key] for key in ("activity_name", "status") if key in body}
        if not updates:
            invalid("body", "Provide a learning activity name or status.")
        _db.update_lti_activity(activity_id, **updates)

        return {"success": True, "activity_id": activity_id}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating LTI activity: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))
