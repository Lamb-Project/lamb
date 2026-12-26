"""School dashboard, installation totals, usage and quotas."""

import sqlite3, json
from starlette.concurrency import run_in_threadpool
from lamb.services.assistant_usage import add_profile_usage
from lamb.teams import team_owner
from fastapi import APIRouter, HTTPException, Depends, Request
from typing import Optional
from lamb.auth_context import AuthContext, get_auth_context
from .common import current, logger, security
from .schemas import ErrorResponse, ModelPrice, SystemStatsResponse, QuotaUpdate


dashboard = APIRouter()
router = APIRouter()
costs = APIRouter()


@dashboard.get(
    "/org-admin/dashboard",
    tags=["Organization Admin"],
    summary="Get Organization Dashboard Info",
    description="""Get dashboard information for organization admin including organization details, user count, and settings summary.

Example Request:
```bash
curl -X GET 'http://localhost:8000/creator/admin/org-admin/dashboard' \\
-H 'Authorization: Bearer <org_admin_token>'
```

Example Success Response:
```json
{
  "organization": {
    "id": 2,
    "name": "Engineering Department",\x20
    "slug": "engineering",
    "status": "active"
  },
  "stats": {
    "total_users": 15,
    "active_users": 12,
    "disabled_users": 3
  },
  "settings": {
    "signup_enabled": true,
    "api_configured": true,
    "total_assistants": 8
  }
}
```
    """,
    dependencies=[Depends(security)]
)
async def get_organization_dashboard(request: Request, org: Optional[str] = None):
    """Get organization admin dashboard information"""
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

        # Get organization statistics
        org_users = school.db_manager.get_organization_users(org_id)

        # A retired account can no longer sign in, so it is not active even while enabled.
        active_users = len([u for u in org_users if u.get('enabled', True) and u.get('user_type') != 'end_user'])
        disabled_users = len([u for u in org_users if not u.get('enabled', True)])

        # Get organization configuration
        config = organization.get('config', {})
        features = config.get('features', {})

        # Check API status
        from ..api_status_checker import check_organization_api_status
        try:
            api_status = await check_organization_api_status(config)
        except Exception as e:
            logger.error(f"Error checking API status: {e}")
            api_status = {
                "overall_status": "error",
                "providers": {},
                "summary": {"configured_count": 0, "working_count": 0, "total_models": 0}
            }

        # Get enabled models for each provider
        setups = config.get('setups', {})
        default_setup = setups.get('default', {})
        providers = default_setup.get('providers', {})

        for provider_name in api_status.get("providers", {}):
            if provider_name in providers:
                provider_config = providers[provider_name]
                enabled_models = provider_config.get('models', [])
                api_status["providers"][provider_name]["enabled_models"] = enabled_models
                api_status["providers"][provider_name]["default_model"] = provider_config.get('default_model', '')

        # Check LTI creator key status
        lti_creator_key = school.db_manager.get_lti_creator_key(org_id)
        lti_creator_enabled = bool(lti_creator_key and lti_creator_key.get('enabled', False))

        # Get assistant count
        org_assistants = school.db_manager.get_assistants_by_organization(org_id)
        total_assistants = len(org_assistants)
        published_assistants = len([a for a in org_assistants if a.get('published')])

        # Get default models from config
        global_default_model = default_setup.get('global_default_model', {})
        small_fast_model = default_setup.get('small_fast_model', {})

        # Get LTI activities count
        lti_activities = school.db_manager.get_lti_activities_by_org(org_id)
        total_lti_activities = len(lti_activities)

        dashboard_info = {
            "organization": {
                "id": organization['id'],
                "name": organization['name'],
                "slug": organization['slug'],
                "status": organization['status']
            },
            "stats": {
                "total_users": len(org_users),
                "active_users": active_users,
                "disabled_users": disabled_users,
                "total_assistants": total_assistants,
                "published_assistants": published_assistants,
                "total_lti_activities": total_lti_activities
            },
            "settings": {
                "signup_enabled": features.get('signup_enabled', False),
                "api_configured": api_status["overall_status"] in ["working", "partial"],
                "signup_key_set": bool(features.get('signup_key')),
                "lti_creator_enabled": lti_creator_enabled
            },
            "default_models": {
                "global_default": {
                    "provider": global_default_model.get('provider', ''),
                    "model": global_default_model.get('model', '')
                },
                "small_fast": {
                    "provider": small_fast_model.get('provider', ''),
                    "model": small_fast_model.get('model', '')
                }
            },
            "api_status": api_status
        }

        return dashboard_info

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting organization dashboard: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get(
    "/system-stats",
    tags=["System Administration"],
    summary="Get System-Wide Statistics",
    description="""Get comprehensive statistics for the entire LAMB system including counts
of users, organizations, assistants, knowledge bases, rubrics, and prompt templates.

**Requires:** System administrator privileges

Example Request:
```bash
curl -X GET 'http://localhost:8000/creator/admin/system-stats' \\
-H 'Authorization: Bearer <admin_token>'
```

Example Success Response:
```json
{
  "users": {
    "total": 150,
    "enabled": 145,
    "disabled": 5,
    "creators": 50
  },
  "organizations": {
    "total": 10,
    "active": 8,
    "inactive": 2
  },
  "assistants": {
    "total": 250,
    "published": 120,
    "unpublished": 130
  },
  "knowledge_bases": {
    "total": 80,
    "shared": 25
  },
  "rubrics": {
    "total": 45,
    "public": 15
  },
  "templates": {
    "total": 60,
    "shared": 20
  }
}
```
    """,
    response_model=SystemStatsResponse,
    dependencies=[Depends(security)],
    responses={
        200: {"model": SystemStatsResponse, "description": "System statistics retrieved successfully"},
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Admin privileges required"},
        500: {"model": ErrorResponse, "description": "Internal server error"}
    }
)
async def get_system_stats(request: Request):
    """Get system-wide statistics for admin dashboard"""
    school = current()
    try:
        # Verify admin access
        await school.verify_admin_access(request)

        connection = school.db_manager.get_connection()
        if not connection:
            raise HTTPException(status_code=500, detail="Database connection failed")

        try:
            cursor = connection.cursor()
            table_prefix = school.db_manager.table_prefix

            # Match the user directory. A Team identity exists to own resources.
            cursor.execute(f"""SELECT COUNT(*), COUNT(*) FILTER (WHERE enabled=1 AND COALESCE(user_type,'creator')!='end_user'),
                    COUNT(*) FILTER (WHERE enabled=0),
                    COUNT(*) FILTER (WHERE user_type='creator')
                FROM {table_prefix}Creator_users
                WHERE COALESCE(auth_provider,'password')!='team'""")
            total_users, enabled_users, disabled_users, creator_users = cursor.fetchone()

            # Organization statistics
            cursor.execute(f"SELECT COUNT(*) FROM {table_prefix}organizations")
            total_orgs = cursor.fetchone()[0]

            cursor.execute(f"SELECT COUNT(*) FROM {table_prefix}organizations WHERE status = 'active'")
            active_orgs = cursor.fetchone()[0]

            # Assistant statistics
            cursor.execute(f"SELECT COUNT(*) FROM {table_prefix}assistants")
            total_assistants = cursor.fetchone()[0]

            # Published assistants are those with a valid entry in assistant_publish table
            cursor.execute(f"""
                SELECT COUNT(DISTINCT a.id) FROM {table_prefix}assistants a
                INNER JOIN {table_prefix}assistant_publish p ON a.id = p.assistant_id
                WHERE p.oauth_consumer_name IS NOT NULL AND p.oauth_consumer_name != 'null'
            """)
            published_assistants = cursor.fetchone()[0]

            # Knowledge base statistics
            cursor.execute(f"SELECT COUNT(*) FROM {table_prefix}kb_registry")
            total_kbs = cursor.fetchone()[0]

            cursor.execute(f"SELECT COUNT(*) FROM {table_prefix}kb_registry WHERE is_shared = 1")
            shared_kbs = cursor.fetchone()[0]

            # Rubric statistics
            cursor.execute(f"SELECT COUNT(*) FROM {table_prefix}rubrics")
            total_rubrics = cursor.fetchone()[0]

            cursor.execute(f"SELECT COUNT(*) FROM {table_prefix}rubrics WHERE is_public = 1")
            public_rubrics = cursor.fetchone()[0]

            # Prompt template statistics
            cursor.execute(f"SELECT COUNT(*) FROM {table_prefix}prompt_templates")
            total_templates = cursor.fetchone()[0]

            cursor.execute(f"SELECT COUNT(*) FROM {table_prefix}prompt_templates WHERE is_shared = 1")
            shared_templates = cursor.fetchone()[0]

            return {
                "users": {
                    "total": total_users,
                    "enabled": enabled_users,
                    "disabled": disabled_users,
                    "creators": creator_users
                },
                "organizations": {
                    "total": total_orgs,
                    "active": active_orgs,
                    "inactive": total_orgs - active_orgs
                },
                "assistants": {
                    "total": total_assistants,
                    "published": published_assistants,
                    "unpublished": total_assistants - published_assistants
                },
                "knowledge_bases": {
                    "total": total_kbs,
                    "shared": shared_kbs
                },
                "rubrics": {
                    "total": total_rubrics,
                    "public": public_rubrics
                },
                "templates": {
                    "total": total_templates,
                    "shared": shared_templates
                }
            }

        finally:
            connection.close()

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting system stats: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get(
    "/users/{user_id}/profile",
    tags=["System Administration", "User Management"],
    summary="Get User Profile (Resource Overview)",
    description="""Get a comprehensive profile for a specific user, including all owned resources
(assistants, knowledge bases, rubrics, templates) and resources shared with them.

**Access control:**
- **System admin**: can view any user's profile
- **Org admin**: can view profiles of users in their organization
- **Regular user**: can view their own profile

Example Request:
```bash
curl -X GET 'http://localhost:9099/creator/admin/users/42/profile' \\
-H 'Authorization: Bearer <token>'
```
    """,
    dependencies=[Depends(security)],
    responses={
        200: {"description": "User profile retrieved successfully"},
        401: {"description": "Authentication required"},
        403: {"description": "Insufficient privileges"},
        404: {"description": "User not found"},
        500: {"description": "Internal server error"}
    }
)
async def get_user_profile(request: Request, user_id: int, auth: AuthContext = Depends(get_auth_context)):
    """Get comprehensive user profile with all resources."""
    school = current()
    try:
        caller = auth.user
        caller_id = caller.get('id')

        # Access control: system admin, org admin for their org, or self
        if auth.is_system_admin:
            pass
        elif caller_id == user_id:
            pass
        else:
            if auth.is_org_admin:
                target_user = school.db_manager.get_creator_user_by_id(user_id)
                if not target_user or target_user.get('organization_id') != auth.organization.get('id'):
                    raise HTTPException(
                        status_code=403,
                        detail="Can only view profiles of users in your organization"
                    )
            else:
                raise HTTPException(status_code=403, detail="Insufficient privileges")

        # Fetch the profile
        profile = await run_in_threadpool(school.db_manager.get_user_profile, user_id)
        if not profile:
            raise HTTPException(status_code=404, detail="User not found")

        if auth.is_system_admin or auth.is_org_admin:
            org_id = (profile.get("organization") or {}).get("id")
            if not auth.is_system_admin and (not org_id or org_id != auth.organization.get("id")):
                raise HTTPException(403, "Access denied for this organization")
            try:
                await run_in_threadpool(add_profile_usage, school.db_manager, profile)
            except sqlite3.Error:
                # The profile remains useful while statistics are temporarily unavailable.
                logger.warning("Could not read usage for the administrator's user detail view")
        return profile

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting user profile for user {user_id}: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Internal server error: {str(e)}")


@costs.get(
    "/cost-overview",
    tags=["Organization Management"],
    summary="Get costs for personal assistants and aggregate Team usage (Admin Only)",
    description="Shows personal assistants. If Teams have usage, adds their combined costs and tokens to team_totals.",
    dependencies=[Depends(security)],
    responses={
        401: {"description": "Invalid authentication"},
        403: {"description": "System admin required"},
    }
)
async def get_cost_overview(request: Request):
    """Keep Team consumption in the totals without identifying private resources."""
    school = current()
    try:
        await school.verify_admin_access(request)

        rows = school.db_manager.get_all_assistants_with_usage()

        priced = school.db_manager.priced_models()

        result = []
        team_totals = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0, "cost_usd": 0.0}
        for row in rows:
            if team_owner(row.get("owner")):
                for key in team_totals:
                    team_totals[key] += row[key] or 0
                continue
            # Parse quota fields from api_callback JSON
            raw_meta = row.get("api_callback") or "{}"
            try:
                metadata = json.loads(raw_meta) if isinstance(raw_meta, str) else (raw_meta or {})
            except Exception:
                metadata = {}

            quota_obj = metadata.get("quota", {})
            if isinstance(quota_obj, bool):
                quota_enabled = quota_obj
                cost_limit_usd = None
            else:
                quota_enabled = bool(quota_obj.get("enabled", False))
                # Safely parse the DB stored limit
                raw_cl = quota_obj.get("cost_limit_usd")
                if raw_cl is not None and str(raw_cl).strip() != "":
                    try:
                        cost_limit_usd = float(raw_cl)
                    except ValueError:
                        cost_limit_usd = None
                else:
                    cost_limit_usd = None

            cost_usd = row["cost_usd"]
            quota_exceeded = (
                quota_enabled
                and cost_limit_usd is not None
                and cost_usd >= cost_limit_usd
            )

            # Determine model/provider from metadata connector config
            model_name = metadata.get("llm") or ""
            connector = metadata.get("connector") or ""

            alert_thresholds = []
            if row.get("thresholds_config"):
                try:
                    tc = json.loads(row["thresholds_config"])
                    if isinstance(tc, list):
                        alert_thresholds = tc
                    elif isinstance(tc, dict):
                        alert_thresholds = tc.get("alert_percentages", [])
                except Exception:
                    pass

            if not alert_thresholds and isinstance(quota_obj, dict):
                alert_thresholds = quota_obj.get("alert_thresholds", [])

            result.append({
                "id": row["id"],
                "name": row["name"],
                "owner": row["owner"],
                "organization_name": row["organization_name"],
                "model_name": model_name,
                "provider": connector,
                "prompt_tokens": row["prompt_tokens"],
                "completion_tokens": row["completion_tokens"],
                "total_tokens": row["total_tokens"],
                "cost_usd": round(cost_usd, 6),
                "price_known": (connector, model_name) in priced,
                "quota_enabled": quota_enabled,
                "cost_limit_usd": cost_limit_usd,
                "alert_thresholds": alert_thresholds,
                "quota_exceeded": quota_exceeded,
            })

        team_totals["cost_usd"] = round(team_totals["cost_usd"], 6)
        overview = {"assistants": result, "count": len(result)}
        if any(team_totals.values()):
            overview["team_totals"] = team_totals
        return overview
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error fetching cost overview: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@costs.put(
    "/assistant/{assistant_id}/quota",
    tags=["Organization Management"],
    summary="Update quota config for an assistant (Admin Only)",
    description="Enable or disable quota enforcement, set the USD cost cap, and configure alert thresholds. System admin only.",
    dependencies=[Depends(security)],
    responses={
        401: {"description": "Invalid authentication"},
        403: {"description": "System admin required"},
        404: {"description": "Assistant not found"},
    }
)
async def update_assistant_quota(assistant_id: int, body: QuotaUpdate, request: Request):
    """Set or update the quota configuration for a single assistant. System admin only."""
    school = current()
    try:
        await school.verify_admin_access(request)

        # Verify assistant exists
        assistant_data = school.db_manager.get_assistant_by_id_with_publication(assistant_id)
        if not assistant_data or team_owner(assistant_data.get("owner")):
            raise HTTPException(status_code=404, detail="Assistant not found")
        if body.enabled and body.cost_limit_usd is not None:
            try:
                chosen = json.loads(assistant_data.get("api_callback") or "{}")
                chosen = chosen if isinstance(chosen, dict) else {}
            except (TypeError, ValueError):
                chosen = {}
            if (chosen.get("connector"), chosen.get("llm")) not in school.db_manager.priced_models():
                raise HTTPException(status_code=409, detail=(
                    f"LAMB does not know the price of the model '{chosen.get('llm') or ''}', so it cannot apply a "
                    "limit in USD. Enter the price of the model first."))

        success = school.db_manager.update_assistant_quota(
            assistant_id=assistant_id,
            enabled=body.enabled,
            cost_limit_usd=body.cost_limit_usd,
            alert_thresholds=body.alert_thresholds
        )
        if not success:
            raise HTTPException(status_code=500, detail="Failed to update quota")

        # Return the updated usage+quota state
        cost_usd = school.db_manager.get_assistant_cost_usd(assistant_id)
        quota_exceeded = body.enabled and body.cost_limit_usd is not None and cost_usd >= body.cost_limit_usd
        return {
            "success": True,
            "assistant_id": assistant_id,
            "quota": {
                "enabled": body.enabled,
                "cost_limit_usd": body.cost_limit_usd,
                "alert_thresholds": body.alert_thresholds or [],
            },
            "quota_exceeded": quota_exceeded,
            "spend_usd": round(cost_usd, 6),
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating quota for assistant {assistant_id}: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@costs.put(
    "/model-price",
    tags=["Organization Management"],
    summary="Set the price of a model (Admin Only)",
    description="USD per million tokens, for every organization and from now on. Earlier calls keep their cost.",
    dependencies=[Depends(security)],
    responses={
        401: {"description": "Invalid authentication"},
        403: {"description": "System admin required"},
    }
)
async def set_model_price(body: ModelPrice, request: Request):
    school = current()
    await school.verify_admin_access(request)
    await run_in_threadpool(school.db_manager.set_model_price, body.provider, body.model.strip(),
                            body.input_per_1m, body.output_per_1m)
    return {"success": True, **body.model_dump()}
