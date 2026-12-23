"""Current administrative reminders, independent of saved conversations and packs."""
from urllib.parse import urlencode

from lamb import lti_access, lms_review


def _database():
    from lamb.database_manager import LambDatabaseManager
    return LambDatabaseManager()


def admin_reminders(auth, db=None):
    """Direct a global administrator to unresolved assignments after an upgrade."""
    if not (auth.is_org_admin or auth.is_system_admin):
        return []
    db = db or _database()
    if auth.is_system_admin:
        pending = lms_review.first_pending(db)
        if pending:
            return [{'id': 'lms_origin_unset', 'organization_id': pending[0],
                     'settings_path': '/admin?view=lti-settings'}]
    organization = auth.organization
    if (not organization
            or organization.get('is_system') or organization.get('status', 'active') != 'active'
            or lti_access.locked_instances(organization)):
        return []
    if lms_review.state(db, organization['id'])[0]:
        return []
    if not lti_access.session_instance(getattr(auth, 'token_payload', None)):
        try:
            if not lti_access.seen_instances(db or _database(), organization['id']):
                return []
        except Exception:
            return []
    query = {'view': 'settings', 'section': 'lti-creator'}
    if auth.is_system_admin:
        query['org'] = organization['slug']
    return [{'id': 'lms_origin_unset', 'organization_id': organization['id'],
             'settings_path': '/org-admin?' + urlencode(query)}]


def reminder_context(auth, db=None):
    if not admin_reminders(auth, db):
        return ''
    return ('\n\nEach organization uses one LMS origin. The global administrator confirms migrated '
            'organizations under Admin > LTI Settings. Until confirmed, existing accounts and activities '
            'are unavailable through LTI. A refused launch can suggest an identifier but can never assign it. '
            'The system allowlist still applies. Never guess an origin or change settings without a request. '
            'Do not repeat this reminder in unrelated answers.')
