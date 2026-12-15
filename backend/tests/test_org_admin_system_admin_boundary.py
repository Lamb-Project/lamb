"""An organization admin of the system organization is not a system administrator and cannot become one.

Review of 13 December 2026: the organization-admin user routes checked only that the target account
belonged to the same organization. System administrators belong to the system organization, so one
of its organization admins could reset the administrator's password and sign in as administrator.
"""
import pytest
from fastapi.testclient import TestClient

import config
from lamb.database_manager import LambDatabaseManager

ORG_ADMIN = "boundary-orgadmin@example.org"
ORG_ADMIN_PASSWORD = "org-admin-password-0123"
MEMBER = "boundary-member@example.org"


@pytest.fixture(scope="module")
def place():
    import main
    db = LambDatabaseManager()
    system = db.get_organization_by_slug("lamb")
    for email in (ORG_ADMIN, MEMBER):
        if not db.get_creator_user_by_email(email):
            db.create_creator_user(user_email=email, user_name=email.split("@")[0],
                                   password=ORG_ADMIN_PASSWORD, organization_id=system["id"])
    org_admin = db.get_creator_user_by_email(ORG_ADMIN)
    db.assign_organization_role(system["id"], org_admin["id"], "admin")
    client = TestClient(main.app, raise_server_exceptions=False, follow_redirects=False)
    login = client.post("/creator/login", data={"email": ORG_ADMIN, "password": ORG_ADMIN_PASSWORD}).json()
    assert login["success"] and login["data"]["role"] != "admin"
    bearer = {"Authorization": "Bearer " + login["data"]["token"]}
    administrator = db.get_creator_user_by_email(config.LAMB_ADMIN_EMAIL)
    assert administrator and administrator["role"] == "admin"
    return {"db": db, "client": client, "bearer": bearer, "administrator": administrator,
            "member": db.get_creator_user_by_email(MEMBER)}


def test_the_caller_is_an_organization_admin_and_not_a_system_administrator(place):
    assert place["client"].get("/creator/admin/organizations", headers=place["bearer"]).status_code == 403


def test_it_cannot_reset_the_administrators_password(place):
    target = place["administrator"]
    before = place["db"].get_creator_user_by_email(target["email"])["password_hash"]
    answer = place["client"].post(f"/creator/admin/org-admin/users/{target['id']}/password",
                                  headers=place["bearer"], json={"new_password": "taken-over-0123456789"})
    assert answer.status_code == 403
    assert place["db"].get_creator_user_by_email(target["email"])["password_hash"] == before
    taken = place["client"].post("/creator/login", data={"email": target["email"], "password": "taken-over-0123456789"}).json()
    assert not taken.get("success")


def test_it_cannot_disable_or_rename_the_administrator(place):
    target = place["administrator"]
    for body in ({"enabled": False}, {"name": "Renamed"}):
        answer = place["client"].put(f"/creator/admin/org-admin/users/{target['id']}", headers=place["bearer"], json=body)
        assert answer.status_code == 403, body
    account = place["db"].get_creator_user_by_email(target["email"])
    assert account["enabled"] and account["name"] != "Renamed"


def test_it_cannot_delete_the_administrator(place):
    target = place["administrator"]
    answer = place["client"].delete(f"/creator/admin/org-admin/users/{target['id']}", headers=place["bearer"])
    assert answer.status_code == 403
    assert place["db"].get_creator_user_by_email(target["email"])


def test_a_bulk_disable_leaves_the_administrator_enabled(place):
    target, member = place["administrator"], place["member"]
    place["client"].post("/creator/admin/org-admin/users/disable-bulk", headers=place["bearer"],
                         json={"user_ids": [target["id"], member["id"]]})
    assert place["db"].get_creator_user_by_email(target["email"])["enabled"]
    assert not place["db"].get_creator_user_by_email(MEMBER)["enabled"]
    place["db"].enable_user(member["id"])


def test_it_still_manages_ordinary_members_of_its_organization(place):
    member = place["member"]
    answer = place["client"].post(f"/creator/admin/org-admin/users/{member['id']}/password",
                                  headers=place["bearer"], json={"new_password": "a-new-member-password-01"})
    assert answer.status_code == 200
