"""LTI 1.1 launches: weak secrets, comparison, logging, the public info route and the deployment's LMS list.

A launch is authenticated only by its OAuth
signature, so these tests sign real requests and send them through the routes.
"""
import logging
import time
import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from lamb import lti_access, lti_creator_router, lti_router, lti_security, lti_users_router
from lamb.lti_activity_manager import LtiActivityManager

STRONG = "c7f1e0a94b2d48e6a3f5-strong-test-secret"
KEY = "campus-moodle"
PUBLIC = "pepino-secret-key"          # printed in this repository's example environment file
UNIFIED_URL = "http://testserver/v1/lti/launch"
CREATOR_URL = "http://testserver/v1/lti_creator/launch"
LEGACY_URL = "http://testserver/v1/lti_users/lti"


def signed(url, secret, **fields):
    params = {
        "oauth_consumer_key": KEY, "oauth_nonce": uuid.uuid4().hex, "oauth_timestamp": str(int(time.time())),
        "oauth_signature_method": "HMAC-SHA1", "oauth_version": "1.0",
        "resource_link_id": "41234", "user_id": "77", "roles": "Learner",
        "ext_user_username": "student.one", "tool_consumer_instance_guid": "moodle.example.org",
    }
    params.update(fields)
    params["oauth_signature"] = LtiActivityManager._compute_oauth_signature(params, "POST", url, secret)
    return params


class Reached(Exception):
    """Raised by a stand-in to show that a launch got past the credential checks."""


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch):
    monkeypatch.delenv(lti_security.ALLOW_WEAK_ENV, raising=False)
    monkeypatch.delenv("LTI_ALLOWED_LMS", raising=False)


# --------------------------------------------------------------------------- the secret itself

@pytest.mark.parametrize("secret,key,expected", [
    (PUBLIC, KEY, "example value"),
    ("lamb-lti-secret-key-2024", KEY, "example value"),
    ("LAMB-LTI-SECRET-KEY-2024 ", KEY, "example value"),
    ("0p3n-w3bu!", KEY, "example value"),
    (KEY, KEY, "same as the consumer key"),
    ("abcd", KEY, "shorter than 8"),
    ("", KEY, "no secret"),
    (None, KEY, "no secret"),
])
def test_secret_problem_names_each_weakness(secret, key, expected):
    assert expected in lti_security.secret_problem(secret, key)


def test_a_strong_secret_has_no_problem_and_the_answer_never_quotes_the_secret():
    assert lti_security.secret_problem(STRONG, KEY) is None
    assert "tenchars10" not in lti_security.secret_problem("tenchars10", KEY, minimum=16)


def test_the_override_turns_a_refusal_into_a_warning(monkeypatch):
    assert lti_security.launch_refusal(PUBLIC, KEY)
    assert lti_security.weak_but_allowed(PUBLIC, KEY) is None
    monkeypatch.setenv(lti_security.ALLOW_WEAK_ENV, "true")
    assert lti_security.launch_refusal(PUBLIC, KEY) is None
    assert "example value" in lti_security.weak_but_allowed(PUBLIC, KEY)
    assert lti_security.weak_but_allowed(STRONG, KEY) is None


def test_signature_and_key_comparison():
    assert lti_security.signatures_match("abc=", "abc=")
    assert not lti_security.signatures_match("abc=", "abd=")
    assert not lti_security.signatures_match("abc=", None)
    assert not lti_security.signatures_match("abc=", ["abc="])
    assert lti_security.keys_match(KEY, KEY)
    assert not lti_security.keys_match(KEY, KEY + "x")
    assert not lti_security.keys_match(KEY, None)


# --------------------------------------------------------------------------- unified launch, LTI 1.1

@pytest.fixture
def unified(monkeypatch):
    app = FastAPI()
    app.include_router(lti_router.router, prefix="/v1/lti")
    credentials = {"value": (KEY, STRONG)}
    monkeypatch.setattr(lti_router.manager, "get_lti_credentials", lambda: credentials["value"])

    def stop(db, instance):
        raise ValueError("reached the admission check")

    # Everything after the credential checks is replaced by a refusal that names itself.
    monkeypatch.setattr(lti_router.lti_access, "require_global", stop)
    client = TestClient(app, follow_redirects=False)
    client.credentials = credentials
    return client


def test_unified_launch_with_a_strong_secret_passes_the_credential_checks(unified):
    response = unified.post("/v1/lti/launch", data=signed(UNIFIED_URL, STRONG))
    assert response.status_code == 403 and "reached the admission check" in response.text


@pytest.mark.parametrize("secret", [PUBLIC, "lamb-lti-secret-key-2024", KEY, "abcd"])
def test_unified_launch_is_refused_while_the_secret_is_weak(unified, secret):
    unified.credentials["value"] = (KEY, secret)
    response = unified.post("/v1/lti/launch", data=signed(UNIFIED_URL, secret))
    assert response.status_code == 503
    assert "its LTI secret is not safe" in response.text
    assert secret not in response.text or secret == KEY     # the page may name the key, never a secret


def test_the_refusal_page_speaks_the_language_of_the_launch(unified):
    unified.credentials["value"] = (KEY, PUBLIC)
    for locale, phrase in (("es", "su secreto LTI no es seguro"), ("ca", "el seu secret LTI no és segur"),
                           ("eu", "LTI sekretua ez delako segurua")):
        response = unified.post("/v1/lti/launch", data=signed(UNIFIED_URL, PUBLIC, launch_presentation_locale=locale))
        assert response.status_code == 503 and phrase in response.text


def test_unified_launch_with_a_weak_secret_passes_only_with_the_override(unified, monkeypatch, caplog):
    unified.credentials["value"] = (KEY, PUBLIC)
    monkeypatch.setenv(lti_security.ALLOW_WEAK_ENV, "true")
    with caplog.at_level(logging.WARNING):
        response = unified.post("/v1/lti/launch", data=signed(UNIFIED_URL, PUBLIC))
    assert response.status_code == 403 and "reached the admission check" in response.text
    assert any(lti_security.ALLOW_WEAK_ENV in record.getMessage() for record in caplog.records)


def test_wrong_key_and_wrong_signature_are_refused_and_nothing_secret_is_logged(unified, caplog):
    good = signed(UNIFIED_URL, STRONG)
    forged = dict(good, roles="Instructor")                       # signature no longer matches
    other_key = signed(UNIFIED_URL, STRONG, oauth_consumer_key="someone-else")
    valid_for_forged = LtiActivityManager._compute_oauth_signature(forged, "POST", UNIFIED_URL, STRONG)
    with caplog.at_level(logging.DEBUG):
        first = unified.post("/v1/lti/launch", data=forged)
        second = unified.post("/v1/lti/launch", data=other_key)
    assert first.status_code == second.status_code == 401
    logged = "\n".join(record.getMessage() for record in caplog.records)
    assert valid_for_forged not in logged       # the valid signature for the forged request
    assert KEY not in logged                    # the expected consumer key
    assert STRONG not in logged
    assert KEY not in second.text               # the page does not show the key LAMB expects


def test_the_public_info_route_names_neither_key_nor_secret(unified):
    body = unified.get("/v1/lti/info").text
    assert KEY not in body and STRONG not in body
    assert unified.get("/v1/lti/info").json()["consumer_key"] == "(configured by administrator)"


# --------------------------------------------------------------------------- creator launch

def creator_client(monkeypatch, secret):
    app = FastAPI()
    app.include_router(lti_creator_router.router, prefix="/v1/lti_creator")
    organization = {"id": 5, "slug": "physics", "name": "Physics", "is_system": False, "status": "active", "config": {},
                    "lti_creator": {"oauth_consumer_key": KEY, "oauth_consumer_secret": secret, "enabled": True}}

    class Database:
        def get_organization_by_lti_consumer_key(self, key):
            return organization if key == KEY else None

    monkeypatch.setattr(lti_creator_router, "db_manager", Database())
    return TestClient(app, follow_redirects=False)


@pytest.mark.parametrize("secret", [KEY, "abcd", PUBLIC])
def test_creator_launch_is_refused_while_the_secret_is_weak(monkeypatch, secret):
    client = creator_client(monkeypatch, secret)
    response = client.post("/v1/lti_creator/launch", data=signed(CREATOR_URL, secret))
    assert response.status_code == 503
    assert "the secret of that organization is not safe" in response.text


def test_creator_launch_refuses_a_wrong_signature_and_logs_no_signature(monkeypatch, caplog):
    client = creator_client(monkeypatch, STRONG)
    forged = dict(signed(CREATOR_URL, STRONG), user_id="1")
    valid_for_forged = LtiActivityManager._compute_oauth_signature(forged, "POST", CREATOR_URL, STRONG)
    with caplog.at_level(logging.DEBUG):
        wrong_signature = client.post("/v1/lti_creator/launch", data=forged)
        unknown_key = client.post("/v1/lti_creator/launch", data=signed(CREATOR_URL, STRONG, oauth_consumer_key="nobody"))
    assert wrong_signature.status_code == unknown_key.status_code == 401
    logged = "\n".join(record.getMessage() for record in caplog.records)
    assert valid_for_forged not in logged and STRONG not in logged


# --------------------------------------------------------------------------- per-assistant launch

@pytest.fixture
def legacy():
    app = FastAPI()
    app.include_router(lti_users_router.router, prefix="/v1/lti_users")
    return TestClient(app, follow_redirects=False)


def test_legacy_launch_is_refused_with_the_public_default_secret(legacy, monkeypatch):
    monkeypatch.setenv("LTI_SECRET", "lamb-lti-secret-key-2024")
    response = legacy.post("/v1/lti_users/lti", data=signed(LEGACY_URL, "lamb-lti-secret-key-2024"))
    assert response.status_code == 503


def test_legacy_launch_refuses_a_wrong_signature_with_401_and_logs_no_signature(legacy, monkeypatch, caplog):
    monkeypatch.setenv("LTI_SECRET", STRONG)
    forged = dict(signed(LEGACY_URL, STRONG), ext_user_username="someone.else")
    valid_for_forged = LtiActivityManager._compute_oauth_signature(forged, "POST", LEGACY_URL, STRONG)
    with caplog.at_level(logging.DEBUG):
        response = legacy.post("/v1/lti_users/lti", data=forged)
    assert response.status_code == 401
    logged = "\n".join(record.getMessage() for record in caplog.records)
    assert valid_for_forged not in logged and STRONG not in logged


# --------------------------------------------------------------------------- the list of the deployment

class NoStoredPolicy:
    def get_organization_by_slug(self, slug):
        return {"id": 1, "slug": "lamb", "config": {}}


def test_the_deployment_list_is_checked_before_what_an_administrator_stored(monkeypatch):
    database = NoStoredPolicy()
    assert lti_access.require_global(database, "anything.example.org") == "anything.example.org"
    monkeypatch.setenv("LTI_ALLOWED_LMS", " atenea.example.edu ,, artemis.example.edu ")
    assert lti_access.environment_instances() == ["atenea.example.edu", "artemis.example.edu"]
    assert lti_access.require_global(database, "atenea.example.edu") == "atenea.example.edu"
    for refused in ("moodle.example.org", ""):
        with pytest.raises(ValueError):
            lti_access.require_global(database, refused)


# --------------------------------------------------------------------------- Launch validation

def test_legacy_launch_is_refused_when_the_secret_equals_the_presented_consumer_key(legacy, monkeypatch):
    shared = "assistant-key-also-used-as-secret"
    monkeypatch.setenv("LTI_SECRET", shared)
    response = legacy.post("/v1/lti_users/lti", data=signed(LEGACY_URL, shared, oauth_consumer_key=shared))
    assert response.status_code == 503


def test_legacy_launch_keeps_the_consumer_key_out_of_the_debug_log(legacy, monkeypatch, caplog):
    monkeypatch.setenv("LTI_SECRET", STRONG)
    forged = dict(signed(LEGACY_URL, STRONG, oauth_consumer_key="published-assistant-key-77"), user_id="2")
    with caplog.at_level(logging.DEBUG):
        assert legacy.post("/v1/lti_users/lti", data=forged).status_code == 401
    logged = "\n".join(record.getMessage() for record in caplog.records)
    assert "published-assistant-key-77" not in logged and "n-1" not in logged
