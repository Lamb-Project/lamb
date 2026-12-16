"""Outside sites and uploads in the student chat (access design of 13 December 2026, decisions 19, 20, 26, 33, 34).

The site keeps a list of sites the student chat may show pictures and video from (YouTube,
Wikipedia and Wikimedia to start), each organization adds to it, and the page's content
policy is computed from that list by the server. Uploads are switched on per organization,
2 MB by default, and the system and organization administrators can change the limit.
"""
import uuid
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import config
from lamb import auth as lamb_auth
from lamb import media_policy
from lamb.database_manager import LambDatabaseManager
from lamb.lamb_classes import Assistant
from lamb.lti_activity_manager import LtiActivityManager


@pytest.mark.parametrize("typed, stored", [
    ("https://Upload.Wikimedia.org/wikipedia/commons/x.png", "upload.wikimedia.org"),
    ("*.example.org", "example.org"),
    ("www.khanacademy.org:443/path?x=1", "www.khanacademy.org"),
    ("user@videos.example.edu", "videos.example.edu"),
])
def test_a_site_is_kept_as_its_bare_name(typed, stored):
    assert media_policy.normalize(typed) == stored


@pytest.mark.parametrize("typed", ["javascript:alert(1)", "localhost", "", "not a site", "example", "a..b.org", "-x.org"])
def test_what_is_not_a_site_is_refused(typed):
    with pytest.raises(ValueError):
        media_policy.normalize(typed)


def test_the_policy_names_the_sites_and_lets_youtube_play_from_its_cookie_free_address():
    policy = media_policy.page_csp(["wikimedia.org", "youtube.com"])
    assert "img-src 'self' data: blob: https://wikimedia.org https://*.wikimedia.org" in policy
    assert "media-src 'self' blob: https://wikimedia.org https://*.wikimedia.org" in policy
    assert "frame-src https://www.youtube-nocookie.com" in policy
    plain = media_policy.page_csp([])
    assert "img-src 'self' data: blob:;" in plain and "frame-src 'none'" in plain and "object-src 'none'" in plain


@pytest.fixture(scope="module")
def place():
    import main
    db = LambDatabaseManager()
    tag = uuid.uuid4().hex[:8]
    org = db.create_organization(f"media-{tag}", "Media", config={"features": {}})
    people = {}
    for name, role in (("orgadmin", "admin"), ("member", "member")):
        email = f"{name}-{tag}@example.invalid"
        db.create_creator_user(user_email=email, user_name=name, password="a-password-0123456789", organization_id=org)
        user = db.get_creator_user_by_email(email)
        db.assign_organization_role(org, user["id"], role)
        people[name] = {"Authorization": "Bearer " + lamb_auth.create_token({"sub": str(user["id"]), "email": email, "role": "user"})}
    admin = db.get_creator_user_by_email(config.LAMB_ADMIN_EMAIL)
    people["system"] = {"Authorization": "Bearer " + lamb_auth.create_token(
        {"sub": str(admin["id"]), "email": admin["email"], "role": "admin"})}
    owner = db.get_creator_user_by_email(f"orgadmin-{tag}@example.invalid")
    tutor = db.add_assistant(Assistant(name=f"Media-{tag}", organization_id=org, owner=owner["email"], api_callback="{}",
                                       description="", system_prompt="", prompt_template="{user_input}",
                                       pre_retrieval_endpoint="", post_retrieval_endpoint="", RAG_endpoint="",
                                       RAG_Top_k=0, RAG_collections=""))
    activity = LtiActivityManager().configure_activity(f"media-{tag}", org, [tutor], owner["email"], activity_name="Media")
    return {"db": db, "org": org, "people": people, "activity": activity, "slug": f"media-{tag}",
            "client": TestClient(main.app, raise_server_exceptions=False)}


ROUTE = "/creator/admin/org-admin/settings/media"


def test_an_organization_starts_with_the_sites_list_and_no_uploads(place):
    seen = place["client"].get(ROUTE, headers=place["people"]["orgadmin"])
    assert seen.status_code == 200, seen.text
    body = seen.json()
    assert body["site_sites"] == sorted(media_policy.DEFAULT_SITES) and body["extra_sites"] == []
    assert body["uploads_enabled"] is False and body["effective_upload_limit_bytes"] == media_policy.DEFAULT_UPLOAD_LIMIT


def test_an_organization_adds_sites_and_switches_uploads_on(place):
    changed = place["client"].put(ROUTE, headers=place["people"]["orgadmin"], json={
        "extra_sites": ["https://www.khanacademy.org/", "khanacademy.org"], "uploads_enabled": True,
        "upload_limit_bytes": 512 * 1024})
    assert changed.status_code == 200, changed.text
    body = changed.json()
    assert body["extra_sites"] == ["khanacademy.org", "www.khanacademy.org"]
    assert {"wikipedia.org", "khanacademy.org"} <= set(body["allowed_sites"])
    assert media_policy.upload_policy(place["db"], place["org"]) == {"enabled": True, "limit_bytes": 512 * 1024}
    assert place["client"].put(ROUTE, headers=place["people"]["orgadmin"],
                               json={"extra_sites": ["javascript:alert(1)"]}).status_code == 400


def test_a_member_changes_nothing(place):
    assert place["client"].get(ROUTE, headers=place["people"]["member"]).status_code == 403
    assert place["client"].put(ROUTE, headers=place["people"]["member"], json={"extra_sites": ["evil.example"]}).status_code == 403


def test_only_the_system_administrator_sets_the_sites_list(place):
    site = {"sites": ["wikipedia.org", "wikimedia.org", "youtube.com", "openstax.org"], "upload_limit_bytes": 3 * 1024 * 1024}
    assert place["client"].put(ROUTE + "/site", headers=place["people"]["orgadmin"], json=site).status_code == 403
    before = media_policy.site_sites(place["db"]), media_policy.site_upload_limit(place["db"])
    try:
        changed = place["client"].put(ROUTE + "/site", headers=place["people"]["system"], json=site)
        assert changed.status_code == 200, changed.text
        assert "openstax.org" in media_policy.allowed_sites(place["db"], place["org"])
        assert media_policy.site_upload_limit(place["db"]) == 3 * 1024 * 1024
    finally:
        place["client"].put(ROUTE + "/site", headers=place["people"]["system"],
                            json={"sites": before[0], "upload_limit_bytes": before[1]})


def test_the_student_page_gets_its_organizations_policy_from_the_server(place):
    import main
    student = main._module_chat_headers("m/chat/student", SimpleNamespace(query_params={"activity": str(place["activity"]["id"])}))
    policy = student["Content-Security-Policy"]
    assert "https://*.khanacademy.org" in policy and "https://*.wikimedia.org" in policy
    assert student["Referrer-Policy"] == "no-referrer"
    other = main._module_chat_headers("m/chat/dashboard", SimpleNamespace(query_params={"activity": str(place["activity"]["id"])}))
    assert "khanacademy" not in other["Content-Security-Policy"]
    unknown = main._module_chat_headers("m/chat/student", SimpleNamespace(query_params={"activity": "999999999"}))
    assert "khanacademy" not in unknown["Content-Security-Policy"]


def test_the_dashboard_gets_its_organizations_policy_and_the_student_page_its_list(place):
    import time
    import main
    from lamb.modules.chat import student
    dashboard = main._module_chat_headers("m/chat/dashboard",
                                          SimpleNamespace(query_params={"resource_link_id": place["activity"]["resource_link_id"]}))
    assert "https://*.khanacademy.org" in dashboard["Content-Security-Policy"]
    uid = student.enrollment(place["activity"], "lms-m1", "m.one", "M One", False)
    with student.database() as (db, p):
        db.execute(f"UPDATE {p}lti_activity_users SET consent_given_at=? WHERE id=?", (int(time.time()), uid))
    place["client"].cookies.set(student.COOKIE, lamb_auth.create_token({
        "scope": "activity_chat", "type": "native_student_chat", "activity": place["activity"]["id"],
        "participant": uid, "lms_instance": ""}))
    history = place["client"].get(f"/lamb/v1/modules/chat/student/{place['activity']['id']}/history")
    assert history.status_code == 200, history.text
    assert {"khanacademy.org", "wikimedia.org", "youtube.com"} <= set(history.json()["sites"])


@pytest.mark.parametrize("first_write", ["organization", "site"])
def test_system_organization_can_override_and_clear_a_separate_site_default(place, first_write):
    db, client, headers = place["db"], place["client"], place["people"]["system"]
    root = db.get_organization_by_slug("lamb")
    mb = 1024 * 1024
    tag = uuid.uuid4().hex[:8]
    inheriting = db.create_organization("inherits-" + tag, "Inherited", config={"features": {}})
    custom = db.create_organization("custom-" + tag, "Custom", config={"features": {}, "upload_limit_bytes": 4 * mb})
    original = root["config"]
    legacy = {**original, "upload_limit_bytes": 3 * mb}
    legacy.pop("site_upload_limit_bytes", None)
    db.update_organization_config(root["id"], legacy)

    def effective():
        return [media_policy.upload_policy(db, org)["limit_bytes"] for org in (root["id"], inheriting, custom)]

    def local(value):
        response = client.put(ROUTE, params={"org": "lamb"}, headers=headers, json={
            "extra_sites": [], "uploads_enabled": True, "upload_limit_bytes": value})
        assert response.status_code == 200 and response.json()["upload_limit_bytes"] == value

    def site(value):
        response = client.put(ROUTE + "/site", headers=headers, json={
            "sites": ["wikipedia.org"], "upload_limit_bytes": value})
        assert response.status_code == 200

    try:
        assert effective() == [3 * mb, 3 * mb, 4 * mb]
        assert client.get(ROUTE, params={"org": "lamb"}, headers=headers).json()["upload_limit_bytes"] is None
        assert "site_upload_limit_bytes" not in db.get_organization_by_id(root["id"])["config"]
        if first_write == "site":
            site(2 * mb)
            assert effective() == [2 * mb, 2 * mb, 4 * mb]
        local(mb)
        assert effective() == [mb, (3 if first_write == "organization" else 2) * mb, 4 * mb]
        site(5 * mb)
        assert effective() == [mb, 5 * mb, 4 * mb]
        local(None)
        assert effective() == [5 * mb, 5 * mb, 4 * mb]
    finally:
        db.update_organization_config(root["id"], original)
