"""An organization admin can rename a user (#597): LAMB and the student chat (Open WebUI) both get the name."""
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


def _update(name, db=None, owi=None):
    db = db or MagicMock()
    db.get_creator_user_by_id.return_value = {"id": 5, "organization_id": 7, "user_email": "ana@example.test"}
    db.update_creator_user_name.return_value = True
    owi = owi or MagicMock()
    owi.update_user_name.return_value = True
    with patch.object(r, "db_manager", db), patch.object(r, "verify_organization_admin_access", _admin), \
         patch.object(r, "OwiUserManager", return_value=owi):
        out = asyncio.run(r.update_organization_user(MagicMock(), 5, r.OrgAdminUserUpdate(name=name)))
    return out, db, owi


def test_the_name_reaches_lamb_and_the_student_chat_trimmed():
    out, db, owi = _update("  Ana Ruiz ")
    assert out == {"message": "User updated successfully"}
    db.update_creator_user_name.assert_called_once_with(5, "Ana Ruiz")
    owi.update_user_name.assert_called_once_with("ana@example.test", "Ana Ruiz")


@pytest.mark.parametrize("name", ["", "   ", "x" * 256])
def test_an_empty_or_too_long_name_is_refused(name):
    with pytest.raises(HTTPException) as e:
        _update(name)
    assert e.value.status_code == 422


def test_no_name_leaves_the_name_alone():
    db, owi = MagicMock(), MagicMock()
    db.get_creator_user_by_id.return_value = {"id": 5, "organization_id": 7, "user_email": "ana@example.test"}
    with patch.object(r, "db_manager", db), patch.object(r, "verify_organization_admin_access", _admin), \
         patch.object(r, "OwiUserManager", return_value=owi):
        asyncio.run(r.update_organization_user(MagicMock(), 5, r.OrgAdminUserUpdate()))
    db.update_creator_user_name.assert_not_called()
    owi.update_user_name.assert_not_called()


def test_database_method_writes_the_name():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE T_Creator_users (id INTEGER PRIMARY KEY, user_name TEXT, updated_at INTEGER)")
    conn.execute("INSERT INTO T_Creator_users VALUES (5, 'Old', 0)")
    conn.commit()
    db = LambDatabaseManager.__new__(LambDatabaseManager)
    db.table_prefix = "T_"
    keep = MagicMock(wraps=conn)
    keep.close = MagicMock()
    with patch.object(LambDatabaseManager, "get_connection", return_value=keep):
        assert db.update_creator_user_name(5, "Ana Ruiz") is True
        assert db.update_creator_user_name(99, "Nobody") is False
    assert conn.execute("SELECT user_name FROM T_Creator_users WHERE id = 5").fetchone()[0] == "Ana Ruiz"


def test_no_always_true_rubric_access_check_remains():
    # #598: a placeholder that answered True for any rubric and any user, called by nothing.
    assert not hasattr(LambDatabaseManager, "user_can_access_rubric")
