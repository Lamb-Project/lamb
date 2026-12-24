"""Read-only course catalogue. Only an LTI launch can open an activity."""
from fastapi import APIRouter, Depends

from lamb import activity_access
from lamb.auth_context import AuthContext, get_auth_context
from lamb.database_manager import LambDatabaseManager

router = APIRouter(tags=['Activities'])
db = LambDatabaseManager()


@router.get('')
def list_activities(auth: AuthContext = Depends(get_auth_context)):
    rows = []
    for activity in db.get_lti_activities_by_org(auth.organization.get('id')):
        relationship = activity_access.relationship(db, activity, auth.user)
        rows.append({**activity_access.context(db, activity),
                     'id': activity['id'], 'activity_type': activity.get('activity_type') or 'chat',
                     'status': activity['status'], 'owner_name': activity.get('owner_name') or activity.get('owner_email'),
                     'relationship': relationship,
                     'can_manage': False})
    return {'activities': rows}
