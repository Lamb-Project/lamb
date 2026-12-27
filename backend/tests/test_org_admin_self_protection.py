"""An organization admin cannot disable or delete their own account.

These go through the real ``verify_organization_admin_access``: the guards compare the target
with what that function returns, and they once read a key it does not return.
"""
import asyncio
from types import SimpleNamespace as N
from unittest.mock import Mock, patch

import pytest
from fastapi import HTTPException

from creator_interface import organization_router as r

ORG = {'id': 7, 'slug': 'school', 'is_system': False}
SYSTEM = {'id': 1, 'slug': 'lamb', 'is_system': True}
USERS = {
    1: {'id': 1, 'user_email': 'root@lamb.example', 'organization_id': 1},
    11: {'id': 11, 'user_email': 'admin@school.example', 'organization_id': 7},
    12: {'id': 12, 'user_email': 'teacher@school.example', 'organization_id': 7},
}


def _auth(system_admin=False):
    if system_admin:  # acts in the system organization unless another one is named
        return N(user={'id': 1, 'email': 'root@lamb.example', 'name': 'Root'}, is_system_admin=True,
                 is_org_admin=True, organization=SYSTEM, organization_role='admin')
    return N(user={'id': 11, 'email': 'admin@school.example', 'name': 'Admin'}, is_system_admin=False,
             is_org_admin=True, organization=ORG, organization_role='admin')


def _call(endpoint, *args, system_admin=False, **kwargs):
    db = Mock()
    db.get_creator_user_by_id.side_effect = USERS.get
    db.get_organization_by_id.side_effect = {1: SYSTEM, 7: ORG}.get
    db.get_user_organization_role.side_effect = lambda user_id, org_id: 'admin' if user_id == 11 else 'member'
    db.delete_creator_user.return_value = True
    request = N(headers={'Authorization': 'Bearer token'})
    with patch.object(r, '_build_auth_context', return_value=_auth(system_admin)), \
            patch.object(r, 'db_manager', db):
        try:
            return asyncio.run(endpoint(request, *args, **kwargs)), db
        except HTTPException as refused:
            return refused, db


def _update(user_id, enabled, **kwargs):
    return _call(r.update_organization_user, user_id, r.OrgAdminUserUpdate(enabled=enabled), **kwargs)


@pytest.mark.parametrize('system_admin, own_id', [(False, 11), (True, 1)])
def test_an_admin_cannot_disable_their_own_account(system_admin, own_id):
    refused, db = _update(own_id, False, system_admin=system_admin)

    assert isinstance(refused, HTTPException) and refused.status_code == 403
    assert 'cannot disable your own account' in refused.detail
    db.update_creator_user.assert_not_called()


def test_an_admin_can_disable_another_user_and_enable_themselves():
    result, db = _update(12, False)
    assert result == {'message': 'User updated successfully'}
    db.update_creator_user.assert_called_once_with(12, user_name=None, enabled=False)

    result, db = _update(11, True)
    assert result == {'message': 'User updated successfully'}
    db.update_creator_user.assert_called_once_with(11, user_name=None, enabled=True)


def test_a_refused_change_does_not_leave_a_new_name_behind():
    refused, db = _call(r.update_organization_user, 11, r.OrgAdminUserUpdate(name='Another name', enabled=False))
    assert refused.status_code == 403
    db.update_creator_user.assert_not_called()

    _, db = _call(r.update_organization_user, 12, r.OrgAdminUserUpdate(name='Another name', enabled=False))
    db.update_creator_user.assert_called_once_with(12, user_name='Another name', enabled=False)


def test_an_admin_cannot_delete_their_own_account():
    refused, db = _call(r.delete_organization_user, 11)

    assert isinstance(refused, HTTPException) and refused.status_code == 403
    assert 'cannot delete your own account' in refused.detail
    db.delete_creator_user.assert_not_called()


def test_an_admin_can_delete_a_member():
    result, db = _call(r.delete_organization_user, 12)

    assert result == {'message': 'User teacher@school.example has been permanently deleted'}
    db.delete_creator_user.assert_called_once_with(12)
