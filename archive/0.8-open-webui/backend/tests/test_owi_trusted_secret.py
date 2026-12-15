"""The identity header to Open WebUI is believed only together with a shared secret.

December 2026: on installations whose proxy let the identity header through, anyone signed in
to Open WebUI as anyone, administrators included, with one request. The proxy rule stays; this
is the second lock, inside the sign-in itself. Open WebUI's fork lives in this repository, and
its check is kept in a module that imports nothing of Open WebUI so that it can run here.
"""
import importlib.util
import logging
import pathlib
import re
from unittest.mock import MagicMock, patch

import pytest

import config
from lamb.owi_bridge.owi_users import OwiUserManager
from tests.test_config_security import GOOD, load

REPO = pathlib.Path(__file__).resolve().parents[2]
FORK = REPO / "open-webui" / "backend" / "open_webui"
SECRET = "9c1e3f5a7b9d0c2e4f6a8b0d1c3e5f7a-shared-with-open-webui"
ADMIN = "admin@example.org"


def fork_check():
    spec = importlib.util.spec_from_file_location("trusted_header_under_test", FORK / "utils" / "trusted_header.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# --- Open WebUI's side -------------------------------------------------------------------

def test_without_the_variable_the_header_is_believed_as_before(monkeypatch):
    monkeypatch.delenv("WEBUI_AUTH_TRUSTED_SECRET", raising=False)
    assert fork_check().header_is_trusted({"X-User-Email": ADMIN}) is True


@pytest.mark.parametrize("presented", [
    None,                              # the request of December: the identity header and nothing else
    "",
    "x",
    "0p3n-w3bu!",                      # values the public repositories print
    "pepino-secret-key",
    SECRET[:-1],
    SECRET + "x",
    SECRET.upper(),
])
def test_naming_the_administrator_in_the_header_signs_nobody_in_without_the_secret(monkeypatch, presented):
    monkeypatch.setenv("WEBUI_AUTH_TRUSTED_SECRET", SECRET)
    headers = {"X-User-Email": ADMIN, "X-User-Name": "Admin"}
    if presented is not None:
        headers["X-Trusted-Auth-Secret"] = presented
    assert fork_check().header_is_trusted(headers) is False


def test_the_caller_that_holds_the_secret_is_believed(monkeypatch):
    monkeypatch.setenv("WEBUI_AUTH_TRUSTED_SECRET", SECRET)
    assert fork_check().header_is_trusted({"X-User-Email": ADMIN, "X-Trusted-Auth-Secret": SECRET}) is True


def test_open_webui_asks_for_the_secret_before_it_reads_who_the_header_names():
    source = (FORK / "routers" / "auths.py").read_text()
    signin = source[source.index("async def signin("):]
    signin = signin[:signin.index("\n@router.")]
    check = signin.index("trusted_header.header_is_trusted(request.headers)")
    refusal = signin.index("403", check)
    reads_identity = signin.index("trusted_email = request.headers[")
    creates_account = signin.index("await signup(")
    assert check < refusal < reads_identity < creates_account
    # Nothing else signs anyone in on the header. The LDAP route issues its session with the same
    # function, after a successful LDAP bind; LDAP is off unless an administrator turns it on.
    uses = [match.start() for match in re.finditer(r"authenticate_user_by_trusted_header\(", source)]
    ldap, sign_in = source.index("async def ldap_auth("), source.index("async def signin(")
    assert len(uses) == 2 and ldap < uses[0] < sign_in < uses[1]
    assert source.index("connection_user.bind()", ldap) < uses[0]


# --- LAMB's side -------------------------------------------------------------------------

@pytest.fixture
def manager():
    OwiUserManager._secret_enforcement_checked = False
    yield OwiUserManager()
    OwiUserManager._secret_enforcement_checked = False


def answer(status, token="an-open-webui-session"):
    response = MagicMock()
    response.status_code = status
    response.json.return_value = {"token": token}
    response.text = ""
    return response


def test_lamb_sends_the_secret_with_its_internal_sign_in(manager):
    with patch.object(config, "OWI_TRUSTED_SECRET", SECRET), \
            patch("lamb.owi_bridge.owi_users.requests.post", side_effect=[answer(200), answer(403)]) as post:
        assert manager.get_auth_token(ADMIN, "Admin") == "an-open-webui-session"
    sign_in, question = post.call_args_list
    assert sign_in.kwargs["headers"]["X-Trusted-Auth-Secret"] == SECRET
    assert sign_in.kwargs["headers"]["X-User-Email"] == ADMIN
    # The one question LAMB asks afterwards is the same sign-in without the secret.
    assert "X-Trusted-Auth-Secret" not in question.kwargs["headers"]
    assert question.kwargs["headers"]["X-User-Email"] == ADMIN


def test_without_a_secret_lamb_sends_none_and_asks_nothing(manager):
    with patch.object(config, "OWI_TRUSTED_SECRET", ""), \
            patch("lamb.owi_bridge.owi_users.requests.post", return_value=answer(200)) as post:
        assert manager.get_auth_token(ADMIN, "Admin") == "an-open-webui-session"
    assert post.call_count == 1
    assert "X-Trusted-Auth-Secret" not in post.call_args.kwargs["headers"]


def test_lamb_says_so_when_open_webui_does_not_ask_for_the_secret(manager, caplog):
    with patch.object(config, "OWI_TRUSTED_SECRET", SECRET), \
            patch("lamb.owi_bridge.owi_users.requests.post", return_value=answer(200)) as post, \
            caplog.at_level(logging.ERROR):
        manager.get_auth_token(ADMIN, "Admin")
        manager.get_auth_token(ADMIN, "Admin")
    assert post.call_count == 3                      # two sign-ins, one question: asked once per process
    said = [record.getMessage() for record in caplog.records if "identity header alone" in record.getMessage()]
    assert len(said) == 1
    assert SECRET not in "\n".join(record.getMessage() for record in caplog.records)


def test_lamb_stays_quiet_when_open_webui_refuses_the_header_without_the_secret(manager, caplog):
    with patch.object(config, "OWI_TRUSTED_SECRET", SECRET), \
            patch("lamb.owi_bridge.owi_users.requests.post", side_effect=[answer(200), answer(403)]), \
            caplog.at_level(logging.ERROR):
        manager.get_auth_token(ADMIN, "Admin")
    assert not [record for record in caplog.records if "identity header alone" in record.getMessage()]


def test_a_failed_question_is_asked_again_and_never_breaks_a_sign_in(manager):
    with patch.object(config, "OWI_TRUSTED_SECRET", SECRET), \
            patch("lamb.owi_bridge.owi_users.requests.post",
                  side_effect=[answer(200), ConnectionError("down"), answer(200), answer(403)]) as post:
        assert manager.get_auth_token(ADMIN, "Admin") == "an-open-webui-session"
        assert manager.get_auth_token(ADMIN, "Admin") == "an-open-webui-session"
    assert post.call_count == 4


# --- Start-up ----------------------------------------------------------------------------

def test_production_starts_with_a_strong_shared_secret_and_without_one():
    assert load(**GOOD, WEBUI_AUTH_TRUSTED_SECRET=SECRET).returncode == 0
    assert load(**GOOD, WEBUI_AUTH_TRUSTED_SECRET=None).returncode == 0


@pytest.mark.parametrize("value", [
    "short-secret",
    "0p3n-w3bu!",
    GOOD["LAMB_BEARER_TOKEN"],
    GOOD["WEBUI_SECRET_KEY"],
    GOOD["LAMB_KB_SERVER_TOKEN"],
    GOOD["LAMB_JWT_SECRET"],
])
def test_production_refuses_a_weak_or_reused_shared_secret(value):
    result = load(**GOOD, WEBUI_AUTH_TRUSTED_SECRET=value)
    assert result.returncode != 0
    assert "WEBUI_AUTH_TRUSTED_SECRET" in result.stderr
    assert value not in result.stderr


# --- Deployment files --------------------------------------------------------------------

def test_the_deployment_files_carry_the_secret_to_both_containers_and_stop_it_at_the_proxy():
    compose = (REPO / "docker-compose.next.yaml").read_text()
    lamb = compose[compose.index("\n  lamb:"):compose.index("\n  kb:")]
    openwebui = compose[compose.index("\n  openwebui:"):]
    for service in (lamb, openwebui):
        assert "WEBUI_AUTH_TRUSTED_SECRET: ${WEBUI_AUTH_TRUSTED_SECRET:-}" in service
    production = (REPO / "docker-compose.next.prod.yaml").read_text()
    assert production.count("WEBUI_AUTH_TRUSTED_SECRET: ${WEBUI_AUTH_TRUSTED_SECRET:?") == 2
    caddy = (REPO / "Caddyfile.next").read_text()
    owi_site = caddy[caddy.index("{$OWI_PUBLIC_HOST}"):]
    assert "header_up -X-Trusted-Auth-Secret" in owi_site
