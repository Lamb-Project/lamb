"""An organization admin can rename a user (#597): LAMB stores the account name."""
import asyncio
import sqlite3
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException

from creator_interface import organization_router as r
from lamb.database_manager import LambDatabaseManager

ADMIN = {"organization_id": 7, "user_id": 1, "user_email": "admin@example.test"}


async def _admin(*_args, **_kwargs):
    return ADMIN


def _update(name, db=None):
    db = db or MagicMock()
    db.get_creator_user_by_id.return_value = {"id": 5, "organization_id": 7, "user_email": "ana@example.test"}
    db.update_creator_user.return_value = True
    with patch.object(r, "db_manager", db), patch.object(r, "verify_organization_admin_access", _admin):
        out = asyncio.run(r.update_organization_user(MagicMock(), 5, r.OrgAdminUserUpdate(name=name)))
    return out, db


def test_the_native_account_name_is_trimmed():
    out, db = _update("  Ana Ruiz ")
    assert out == {"message": "User updated successfully"}
    db.update_creator_user.assert_called_once_with(5, user_name="Ana Ruiz", enabled=None)


@pytest.mark.parametrize("name", ["", "   ", "x" * 256])
def test_an_empty_or_too_long_name_is_refused(name):
    with pytest.raises(HTTPException) as e:
        _update(name)
    assert e.value.status_code == 422


def test_no_name_leaves_the_name_alone():
    db = MagicMock()
    db.get_creator_user_by_id.return_value = {"id": 5, "organization_id": 7, "user_email": "ana@example.test"}
    with patch.object(r, "db_manager", db), patch.object(r, "verify_organization_admin_access", _admin):
        asyncio.run(r.update_organization_user(MagicMock(), 5, r.OrgAdminUserUpdate()))
    db.update_creator_user.assert_not_called()


def test_database_method_writes_the_name():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE T_Creator_users (id INTEGER PRIMARY KEY, user_name TEXT, enabled INTEGER, updated_at INTEGER)")
    conn.execute("INSERT INTO T_Creator_users VALUES (5, 'Old', 1, 0)")
    conn.commit()
    db = LambDatabaseManager.__new__(LambDatabaseManager)
    db.table_prefix = "T_"
    keep = MagicMock(wraps=conn)
    keep.close = MagicMock()
    with patch.object(LambDatabaseManager, "get_connection", return_value=keep):
        assert db.update_creator_user(5, user_name="Ana Ruiz") is True
        assert db.update_creator_user(99, user_name="Nobody") is False
        assert db.update_creator_user(5, enabled=False) is True
    assert conn.execute("SELECT user_name, enabled FROM T_Creator_users WHERE id = 5").fetchone() == ("Ana Ruiz", 0)


def test_no_always_true_rubric_access_check_remains():
    # #598: a placeholder that answered True for any rubric and any user, called by nothing.
    assert not hasattr(LambDatabaseManager, "user_can_access_rubric")
