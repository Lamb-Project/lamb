"""School service records and administration keys."""

from fastapi import APIRouter, HTTPException, Depends, Query, Request
from typing import Dict, Any, Optional
from lamb.auth_context import AuthContext, get_auth_context
from .common import current, logger, security
from .schemas import AdminKeyBody


router = APIRouter()


@router.get("/org-admin/service-log", dependencies=[Depends(security)])
async def organization_service_log(request: Request, org: Optional[str] = None,
                                   limit: int = Query(20, ge=1, le=100),
                                   offset: int = Query(0, ge=0, le=2**31 - 1)):
    """Aggregated service failures for a verified organization administrator."""
    school = current()
    from lamb.service_log import page
    admin = await school._settings_admin(request, org)
    if not admin.get("organization_id"):
        raise HTTPException(403, "An organization is required")
    return page(school.db_manager, admin["organization_id"], limit=limit, offset=offset)


@router.get("/service-log", dependencies=[Depends(security)])
async def site_service_log(auth: AuthContext = Depends(get_auth_context),
                           limit: int = Query(20, ge=1, le=100),
                           offset: int = Query(0, ge=0, le=2**31 - 1)):
    """Cross-organization counters for site administrators only."""
    school = current()
    from lamb.service_log import page
    if not auth.is_system_admin:
        raise HTTPException(403, "Site administrator required")
    return page(school.db_manager, None, limit=limit, offset=offset)


def _admin_key_view(key: Dict[str, Any]) -> Dict[str, Any]:
    return {k: key.get(k) for k in ("id", "origin", "key_prefix", "label", "status", "created_at", "created_by",
                                    "expires_at", "last_used_at", "revoked_at", "assistant_ids")}


@router.get("/org-admin/keys", tags=["Organization Admin - Settings"],
            summary="Keys administrators issued for applications", dependencies=[Depends(security)])
async def list_admin_keys(request: Request, org: Optional[str] = None):
    """The organization's administrator keys and the published assistants a new one may name. Never the secret."""
    school = current()
    from lamb import access_keys
    admin_info = await school._settings_admin(request, org)
    org_id = admin_info['organization_id']
    return {"assistants": access_keys.organization_published(school.db_manager, org_id),
            "keys": [_admin_key_view(k) for k in access_keys.organization_keys(school.db_manager, org_id)]}


@router.post("/org-admin/keys", status_code=201, tags=["Organization Admin - Settings"],
             summary="Issue a key for an application", dependencies=[Depends(security)])
async def issue_admin_key(request: Request, body: AdminKeyBody, org: Optional[str] = None):
    """A key that names some of the organization's published assistants and expires. The secret
    is shown once. A system administrator's key stops when that account stops being one; an
    organization administrator's, when the account loses that role."""
    school = current()
    import time
    from lamb import access_keys
    admin_info = await school._settings_admin(request, org)
    caller = school._build_auth_context(request.headers.get("Authorization", "").replace("Bearer ", "", 1))
    if caller is not None and (caller.token_payload or {}).get("takeover"):
        raise HTTPException(status_code=403, detail="Keys cannot be issued while acting as another user")
    org_id = admin_info['organization_id']
    published = {a["id"] for a in access_keys.organization_published(school.db_manager, org_id)}
    named = set(body.assistant_ids)
    if named - published:
        raise HTTPException(status_code=400, detail=f"Not published in this organization: {sorted(named - published)}")
    origin = "system_admin" if admin_info.get('role') == 'system_admin' else "org_admin"
    expires_at = int(time.time()) + body.expires_in_days * 86400
    try:
        created, secret = access_keys.issue(school.db_manager, origin=origin, organization_id=org_id,
                                            owner_user_id=admin_info['user_id'], assistant_ids=named, label=body.label,
                                            expires_at=expires_at, created_by=admin_info['user_id'])
    except access_keys.KeyScopeChanged as exc:
        raise HTTPException(409, "The organization or selection changed. Review the assistants again.") from exc
    logger.info(f"{origin} key {created['id']} issued for organization {org_id}, {len(named)} assistants")
    return {**_admin_key_view(created), "api_key": secret}


@router.delete("/org-admin/keys/{key_id}", status_code=204, tags=["Organization Admin - Settings"],
               summary="Revoke an administrator's key", dependencies=[Depends(security)])
async def revoke_admin_key(request: Request, key_id: int, org: Optional[str] = None):
    school = current()
    from lamb import access_keys
    admin_info = await school._settings_admin(request, org)
    key = access_keys.describe(school.db_manager, key_id)
    if not key or key["organization_id"] != admin_info['organization_id'] or key["origin"] not in ("org_admin", "system_admin"):
        raise HTTPException(status_code=404, detail="Key not found")
    if not access_keys.revoke(school.db_manager, key_id, by=admin_info['user_id']):
        raise HTTPException(status_code=404, detail="Key not found or already revoked")
    from fastapi import Response
    return Response(status_code=204)
