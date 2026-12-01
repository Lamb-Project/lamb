"""Organization-admin bulk enable and disable (#615): the module imports where the backend runs, and the
endpoints act only on users of the admin's organization and never on the admin."""
import asyncio
from unittest.mock import MagicMock, patch

from creator_interface import bulk_operations, organization_router as r
from schemas import BulkUserActionRequest

ADMIN = {"organization_id": 7, "user_id": 1, "user_email": "admin@example.test"}


def _db():
    db = MagicMock()
    db.get_creator_user_by_id.side_effect = lambda uid: {"id": uid, "organization_id": 7 if uid != 9 else 8}
    db.disable_users_bulk.side_effect = lambda ids: {"success": list(ids), "failed": [], "already_disabled": []}
    db.enable_users_bulk.side_effect = lambda ids: {"success": list(ids), "failed": [], "already_enabled": []}
    return db


async def _admin(*_args, **_kwargs):
    return ADMIN


def test_bulk_operations_imports_from_the_backend_root():
    assert callable(bulk_operations.log_bulk_operation)


def test_disable_skips_the_admin_and_other_organizations_and_logs():
    db = _db()
    with patch.object(r, "db_manager", db), patch.object(r, "verify_organization_admin_access", _admin), \
         patch.object(bulk_operations, "log_bulk_operation") as log:
        out = asyncio.run(r.org_admin_bulk_disable_users(MagicMock(), BulkUserActionRequest(user_ids=[1, 2, 3, 9])))
    assert out["success"] is True and out["disabled"] == 2
    db.disable_users_bulk.assert_called_once_with([2, 3])
    log.assert_called_once()
    assert log.call_args.kwargs["operation_type"] == "user_deactivation"
    assert log.call_args.kwargs["organization_id"] == 7


def test_enable_acts_only_inside_the_organization():
    db = _db()
    with patch.object(r, "db_manager", db), patch.object(r, "verify_organization_admin_access", _admin), \
         patch.object(bulk_operations, "log_bulk_operation"):
        out = asyncio.run(r.org_admin_bulk_enable_users(MagicMock(), BulkUserActionRequest(user_ids=[2, 9])))
    assert out["success"] is True and out["enabled"] == 1
    db.enable_users_bulk.assert_called_once_with([2])
