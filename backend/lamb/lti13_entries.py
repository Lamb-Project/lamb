"""The other two LAMB entries on LTI 1.3: the organization's Creator link and one published assistant (#590).

On LTI 1.1 each has its own launch address and is named by its own key. LTI 1.3 has one registration per
LMS and one launch address, so the tool in the LMS names the entry with custom parameters:

    lamb_tool=creator    organization=<the organization's short name in LAMB>
    lamb_tool=assistant  assistant=<the LTI key shown when the assistant was published>

The account and the conversations are those of LTI 1.1: the LMS user and the login name are the same on
both versions (#579). A registration reaches only the organizations it lists.
"""
from fastapi import HTTPException, Request
from starlette.concurrency import run_in_threadpool

from lamb import lms_identity, lms_review, lti_access, lti_problem
from lamb.database_manager import LambDatabaseManager

db_manager = LambDatabaseManager()


def entry_of(verified) -> str:
    """The entry an LTI 1.3 launch asks for, or '' for a LAMB activity."""
    return str((verified.get('custom') or {}).get('lamb_tool') or '').strip().lower()


def _require_organization(organization, instance):
    """An organization that waits after an upgrade says so, as on LTI 1.1, instead of seeming unknown."""
    try:
        lti_access.require_organization(db_manager, organization, instance)
    except lms_identity.PendingOrigin as exc:
        lms_review.refused(db_manager, instance, org=organization["id"])
        raise HTTPException(403, str(exc)) from exc


async def open_entry(request: Request, verified: dict, entry: str):
    custom = verified.get('custom') or {}
    instance = verified['lms_instance']
    name = lti_access.other_name(db_manager, instance)
    if name:
        return lti_problem.page(request, {}, 'other_lms_name', 403, name)
    if entry == 'creator':
        slug = str(custom.get('organization') or '').strip()
        organization = db_manager.get_organization_by_slug(slug) if slug else None
        try:
            if not organization or organization.get('is_system'):
                raise ValueError('unknown organization')
            _require_organization(organization, instance)
        except ValueError:
            return lti_problem.page(request, {}, 'unknown_organization', 404, slug)
        if not verified.get('is_instructor'):
            return lti_problem.page(request, {}, 'not_instructor', 403, '')
        from lamb.lti_creator_router import creator_redirect
        return await run_in_threadpool(creator_redirect, request, organization, verified['lms_user_id'],
                                       verified.get('display_name') or 'LTI User', verified.get('lms_email') or '', instance)
    if entry == 'assistant':
        from lamb import lti_users_router
        key = str(custom.get('assistant') or '').strip()
        try:
            if not key or not db_manager.get_published_assistant_by_oauth_consumer(key):
                raise ValueError('unknown assistant')
            organization = lti_users_router._published_organization(key)
            if not organization:
                raise ValueError('unknown organization')
            _require_organization(organization, instance)
        except ValueError:
            return lti_problem.page(request, {}, 'unknown_assistant', 404, key)
        from lamb.modules.chat.student import in_frame
        return await lti_users_router.open_published_assistant(verified['username'], key,
            subject=verified['lms_user_id'], installation=verified['installation'],
            resource=verified['external_resource_link_id'], session_instance=instance, embedded=in_frame(request),
            locale=verified.get('launch_locale', ''))
    return lti_problem.page(request, {}, 'unknown_entry', 400, entry)
