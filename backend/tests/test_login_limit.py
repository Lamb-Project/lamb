"""Failed password sign-ins are limited, and the route says nothing about an account before the password is right.

Review of 13 December 2026: no limit existed on /creator/login, a production start accepted the
administrator password that the setup script prints, and the route told an anonymous caller
whether an address existed, was disabled or entered through its LMS.
"""
import os
import subprocess
import sys

import pytest
from fastapi.testclient import TestClient

from lamb import login_limit
from lamb.database_manager import LambDatabaseManager

PASSWORD = "the-right-password-0123"


@pytest.fixture()
def place(monkeypatch):
    import main
    monkeypatch.setenv("LAMB_LOGIN_MAX_FAILURES", "4")
    monkeypatch.setenv("LAMB_LOGIN_WINDOW_SECONDS", "600")
    db = LambDatabaseManager()
    system = db.get_organization_by_slug("lamb")

    def account(email, **changes):
        if not db.get_creator_user_by_email(email):
            db.create_creator_user(user_email=email, user_name=email.split("@")[0], password=PASSWORD,
                                   organization_id=system["id"])
        login_limit.clear(db, email)
        return db.get_creator_user_by_email(email)

    client = TestClient(main.app, raise_server_exceptions=False, follow_redirects=False)
    return db, client, account


def sign_in(client, email, password):
    return client.post("/creator/login", data={"email": email, "password": password})


def test_the_fifth_attempt_after_four_failures_is_refused_even_with_the_right_password(place):
    db, client, account = place
    email = "limit-one@example.org"
    account(email)
    for _ in range(4):
        answer = sign_in(client, email, "wrong")
        assert answer.status_code == 200 and answer.json() == {"success": False, "error": "Invalid credentials"}
    refused = sign_in(client, email, PASSWORD)
    assert refused.status_code == 429
    assert 0 < int(refused.headers["Retry-After"]) <= 600
    assert refused.json()["success"] is False and "token" not in refused.text
    login_limit.clear(db, email)
    assert sign_in(client, email, PASSWORD).json()["success"] is True


def test_a_correct_sign_in_clears_the_count(place):
    db, client, account = place
    email = "limit-two@example.org"
    account(email)
    for _ in range(3):
        sign_in(client, email, "wrong")
    assert sign_in(client, email, PASSWORD).json()["success"] is True
    for _ in range(3):
        assert sign_in(client, email, "wrong").status_code == 200
    assert sign_in(client, email, PASSWORD).json()["success"] is True


def test_the_limit_is_per_account_and_ignores_case_and_spaces(place):
    db, client, account = place
    account("limit-three@example.org")
    account("limit-four@example.org")
    for variant in ("limit-three@example.org", "LIMIT-THREE@example.org", " limit-three@example.org", "limit-three@example.org"):
        sign_in(client, variant, "wrong")
    assert sign_in(client, "limit-three@example.org", PASSWORD).status_code == 429
    assert sign_in(client, "limit-four@example.org", PASSWORD).json()["success"] is True
    login_limit.clear(db, "limit-three@example.org")


def test_unknown_lti_and_wrong_password_get_the_same_answer(place):
    db, client, account = place
    known = account("limit-five@example.org")
    lti = "limit-lti-creator@example.org"
    if not db.get_creator_user_by_email(lti):
        db.create_creator_user(user_email=lti, user_name="LTI", password=PASSWORD, organization_id=known["organization_id"])
    connection = db.get_connection()
    with connection:
        connection.execute(f"UPDATE {db.table_prefix}Creator_users SET auth_provider='lti_creator', password_hash=NULL WHERE user_email=?", (lti,))
    connection.close()
    login_limit.clear(db, lti)
    answers = [sign_in(client, address, "whatever-0123456789") for address in
               ("nobody-at-all@example.org", lti, "limit-five@example.org")]
    assert {a.status_code for a in answers} == {200}
    assert len({a.text for a in answers}) == 1 and answers[0].json()["error"] == "Invalid credentials"
    for address in ("nobody-at-all@example.org", lti, "limit-five@example.org"):
        login_limit.clear(db, address)


def test_only_the_holder_of_the_password_learns_that_an_account_is_disabled(place):
    db, client, account = place
    user = account("limit-six@example.org")
    db.disable_user(user["id"])
    try:
        assert sign_in(client, "limit-six@example.org", "wrong").json()["error"] == "Invalid credentials"
        told = sign_in(client, "limit-six@example.org", PASSWORD).json()
        assert told["success"] is False and "disabled" in told["error"].lower()
    finally:
        db.enable_user(user["id"])
        login_limit.clear(db, "limit-six@example.org")


PRODUCTION = {
    "LAMB_ENVIRONMENT": "production",
    "LAMB_JWT_SECRET": "5d1f0c9a7b3e4f6a8c2d0e1f3a5b7c9d1e3f5a7b9c0d2e4f6a8b0c1d3e5f7a9b",
    "LAMB_BEARER_TOKEN": "bearer-3f9a1c7e5b2d4f6a8c0e1b3d5f7a9c1e",
    "LAMB_KB_SERVER_TOKEN": "kb-9c1e3f5a7b9d0c2e4f6a8b0d1c3e5f7a",
    "LAMB_LIBRARY_TOKEN": "library-1b3d5f7a9c1e3f5a7b9d0c2e4f6a8b0d",
    "SIGNUP_SECRET_KEY": "signup-7a9c1e3f5a7b9d0c2e4f6a8b0d1c3e5f",
    "LAMB_ADMIN_EMAIL": "admin@owi.com",
}


def start(**overrides):
    env = {k: v for k, v in os.environ.items() if k not in {"LTI_SECRET", "LTI_GLOBAL_SECRET", "WEBUI_SECRET_KEY"}}
    env.update(PRODUCTION)
    env.update(overrides)
    return subprocess.run([sys.executable, "-c", "import config"], env=env, capture_output=True, text=True, timeout=120)


@pytest.mark.parametrize("password", ["admin", "lamb", "Admin", "password", "0p3n-w3bu!", "short-11chr", "admin@owi.com"])
def test_production_does_not_start_with_a_published_or_short_administrator_password(password):
    result = start(LAMB_ADMIN_PASSWORD=password)
    assert result.returncode != 0 and "LAMB_ADMIN_PASSWORD" in result.stderr


def test_production_starts_with_a_strong_administrator_password():
    result = start(LAMB_ADMIN_PASSWORD="a-long-unpublished-passphrase-41")
    assert result.returncode == 0, result.stderr[-400:]


def test_local_use_keeps_accepting_a_simple_administrator_password():
    result = start(LAMB_ENVIRONMENT="local", LAMB_ADMIN_PASSWORD="admin")
    assert result.returncode == 0, result.stderr[-400:]


def test_an_end_user_signs_in_with_a_password_only_where_the_installation_allows_it(place, monkeypatch):
    """Decision 32 of the access design: off by default, an administrator may switch it on at their own risk."""
    import config
    db, client, account = place
    user = account("limit-end-user@example.org")
    connection = db.get_connection()
    with connection:
        connection.execute(f"UPDATE {db.table_prefix}Creator_users SET user_type='end_user' WHERE id=?", (user["id"],))
    connection.close()
    monkeypatch.setattr(config, "LAMB_ALLOW_END_USER_PASSWORD_SIGNIN", False)
    refused = sign_in(client, "limit-end-user@example.org", PASSWORD).json()
    assert refused["success"] is False and "not enabled" in refused["error"]
    assert sign_in(client, "limit-end-user@example.org", "wrong").json()["error"] == "Invalid credentials"
    monkeypatch.setattr(config, "LAMB_ALLOW_END_USER_PASSWORD_SIGNIN", True)
    assert sign_in(client, "limit-end-user@example.org", PASSWORD).json()["success"] is True
    login_limit.clear(db, "limit-end-user@example.org")
