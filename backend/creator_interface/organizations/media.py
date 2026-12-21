"""Images, file policies and available library plugins."""

from fastapi import APIRouter, HTTPException, Depends, Request
from typing import Dict, Any, Optional
from .. import image_settings
from lamb.attachment_rules import site_ceiling
from lamb.completions import image_access
from .common import current, security
from .schemas import OrgMediaSettings, SiteMediaSettings


router = APIRouter()


@router.get("/org-admin/settings/images", tags=["Organization Admin - Settings"], dependencies=[Depends(security)])
async def get_image_settings(request: Request, org: Optional[str] = None):
    school = current()
    info = await school._settings_admin(request, org)
    return image_settings.status(info["organization"].get("config") or {})


@router.put("/org-admin/settings/images", tags=["Organization Admin - Settings"], dependencies=[Depends(security)])
async def set_image_settings(request: Request, body: image_settings.ImageSettings, org: Optional[str] = None):
    school = current()
    info = await school._settings_admin(request, org)
    return image_settings.update(school.db_manager, info["organization_id"], body)


@router.put("/org-admin/users/{user_id}/image-access", tags=["Organization Admin - User Management"],
            dependencies=[Depends(security)])
async def set_creator_image_access(request: Request, user_id: int, body: image_settings.ImageAccess,
                                   org: Optional[str] = None):
    school = current()
    info = await school._settings_admin(request, org)
    image_access.set_access(school.db_manager, info["organization_id"], user_id, body.enabled,
                            info.get("role") == "system_admin")
    return {"image_access": body.enabled}


def _media_view(organization_id: int) -> Dict[str, Any]:
    school = current()
    from lamb import media_policy
    config = media_policy.media_settings(school.db_manager.get_organization_by_id(organization_id))
    own_limit = config.get('upload_limit_bytes')
    policy = media_policy.upload_policy(school.db_manager, organization_id)
    return {"site_sites": media_policy.site_sites(school.db_manager),
            "creator_uploads_enabled": (config.get("features") or {}).get("creator_uploads") is True,
            "max_upload_bytes": site_ceiling(school.db_manager),
            "extra_sites": media_policy.organization_sites(school.db_manager, organization_id),
            "allowed_sites": media_policy.allowed_sites(school.db_manager, organization_id),
            "uploads_enabled": policy["enabled"],
            "upload_limit_bytes": own_limit if isinstance(own_limit, int) else None,
            "effective_upload_limit_bytes": policy["limit_bytes"],
            "site_upload_limit_bytes": media_policy.site_upload_limit(school.db_manager)}


@router.get("/org-admin/settings/library-plugins", tags=["Organization Admin - Settings"],
            summary="Effective Library import plugins", dependencies=[Depends(security)])
async def get_library_plugins(request: Request, org: Optional[str] = None):
    """Resolve permissions for the same selected organization as other admin settings."""
    school = current()
    from creator_interface.library_manager_client import LibraryManagerClient

    admin = await school._settings_admin(request, org)
    return await LibraryManagerClient().get_admin_plugins(admin["organization"])


@router.get("/org-admin/settings/media", tags=["Organization Admin - Settings"],
            summary="Outside sites and uploads in the student chat", dependencies=[Depends(security)])
async def get_media_settings(request: Request, org: Optional[str] = None):
    """The site's list of outside sites, what this organization adds, and whether students may upload."""
    school = current()
    admin_info = await school._settings_admin(request, org)
    return _media_view(admin_info['organization_id'])


@router.put("/org-admin/settings/media", tags=["Organization Admin - Settings"],
            summary="Update this organization's outside sites and uploads", dependencies=[Depends(security)])
async def update_media_settings(request: Request, settings: OrgMediaSettings, org: Optional[str] = None):
    school = current()
    from lamb import media_policy
    admin_info = await school._settings_admin(request, org)
    try:
        extra = media_policy.normalize_list(settings.extra_sites)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    config = media_policy.media_settings(school.db_manager.get_organization_by_id(admin_info['organization_id']))
    config['media_sites_extra'] = extra
    config.setdefault('features', {})['student_uploads'] = settings.uploads_enabled
    if settings.creator_uploads_enabled is not None:
        config['features']['creator_uploads'] = settings.creator_uploads_enabled
    if settings.upload_limit_bytes is None:
        config.pop('upload_limit_bytes', None)
    else:
        config['upload_limit_bytes'] = settings.upload_limit_bytes
    if not school.db_manager.update_organization_config(admin_info['organization_id'], config):
        raise HTTPException(status_code=500, detail="Failed to update the media settings")
    return _media_view(admin_info['organization_id'])


@router.put("/org-admin/settings/media/site", tags=["Organization Admin - Settings"],
            summary="Update the site's outside sites and upload limit (system administrator)", dependencies=[Depends(security)])
async def update_site_media_settings(request: Request, settings: SiteMediaSettings):
    school = current()
    from lamb import media_policy
    admin_info = await school._settings_admin(request, None)
    if admin_info.get('role') != 'system_admin':
        raise HTTPException(status_code=403, detail="Only a system administrator sets the site's list")
    try:
        sites = media_policy.normalize_list(settings.sites)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    system = school.db_manager.get_organization_by_slug("lamb")
    config = media_policy.media_settings(system)
    if settings.max_upload_bytes is not None:
        config['max_upload_bytes'] = settings.max_upload_bytes
    config['media_sites'] = sites
    config['site_upload_limit_bytes'] = settings.upload_limit_bytes
    if not school.db_manager.update_organization_config(system['id'], config):
        raise HTTPException(status_code=500, detail="Failed to update the site's media settings")
    return {"sites": media_policy.site_sites(school.db_manager), "upload_limit_bytes": media_policy.site_upload_limit(school.db_manager)}
