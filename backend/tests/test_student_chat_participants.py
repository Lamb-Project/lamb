"""Who a participant is in the native student chat, and what an archived conversation refuses.

Marc, 13 December 2026: a participant is the LMS user id in the activity; a launch is never
refused because two lines match; the name the LMS provides is remembered. The lines that match
twice exist in installations that came from Open WebUI, where the username named the participant.
"""
import json
import uuid

import pytest
from fastapi.testclient import TestClient

from lamb import auth
from lamb.database_manager import LambDatabaseManager
from lamb.lamb_classes import Assistant
from lamb.lti_activity_manager import LtiActivityManager
from lamb.modules.chat import student

API = "/lamb/v1/modules/chat/student"


@pytest.fixture(scope="module")
def place():
    import config
    import main
    db = LambDatabaseManager()
    owner = db.get_creator_user_by_email(config.LAMB_ADMIN_EMAIL)
    assistant = db.add_assistant(Assistant(
        name="Participants tutor " + uuid.uuid4().hex[:6], organization_id=owner["organization_id"], owner=owner["email"],
        api_callback=json.dumps({"prompt_processor": "simple_augment", "rag_processor": "no_rag",
                                 "connector": "bypass", "llm": "simple-bypass"}),
        description="", system_prompt="Teach.", prompt_template="{user_input}", pre_retrieval_endpoint="",
        post_retrieval_endpoint="", RAG_endpoint="", RAG_Top_k=0, RAG_collections=""))
    assert assistant
    activity = LtiActivityManager().configure_activity(
        "participants-" + uuid.uuid4().hex[:8], owner["organization_id"], [assistant], owner["email"],
        activity_name="Participants", chat_visibility_enabled=False)
    return {"db": db, "activity": activity, "assistant": assistant,
            "client": TestClient(main.app, raise_server_exceptions=False, follow_redirects=False)}


def line(place, uid):
    with student.database() as (db, p):
        return dict(db.execute(f"SELECT * FROM {p}lti_activity_users WHERE id=?", (uid,)).fetchone())


def old_line(place, email, name, subject, last_access):
    """A participant line as a release with Open WebUI wrote it."""
    uid = place["db"].create_lti_activity_user(place["activity"]["id"], email, user_name=name,
                                               user_display_name=name, lms_user_id=subject, owi_user_id="owi-" + uuid.uuid4().hex)
    with student.database() as (db, p):
        db.execute(f"UPDATE {p}lti_activity_users SET last_access_at=? WHERE id=?", (last_access, uid))
    return uid


def test_a_new_participant_is_one_line_and_comes_back_to_it(place):
    first = student.enrollment(place["activity"], "lms-100", "ana.garcia", "Ana Garcia", False)
    again = student.enrollment(place["activity"], "lms-100", "ana.garcia", "Ana Garcia", False)
    assert first == again and line(place, first)["access_count"] == 2


def test_a_launch_without_a_user_id_is_refused(place):
    with pytest.raises(Exception) as refused:
        student.enrollment(place["activity"], "", "someone", "Someone", False)
    assert getattr(refused.value, "status_code", None) == 403


def test_the_name_arrives_later_and_is_kept(place):
    uid = student.enrollment(place["activity"], "lms-200", "lms-200", "", False)   # the LMS shares no name
    assert line(place, uid)["user_name"] == "lms-200"
    assert student.enrollment(place["activity"], "lms-200", "bob.marti", "Bob Marti", False) == uid
    assert (line(place, uid)["user_name"], line(place, uid)["user_display_name"]) == ("bob.marti", "Bob Marti")
    # Sharing is switched off again: the launch brings the user id in place of a name, and nothing is erased.
    assert student.enrollment(place["activity"], "lms-200", "lms-200", "", False) == uid
    assert (line(place, uid)["user_name"], line(place, uid)["user_display_name"]) == ("bob.marti", "Bob Marti")
    # A changed name is refreshed.
    student.enrollment(place["activity"], "lms-200", "bob.marti", "Robert Marti", False)
    assert line(place, uid)["user_display_name"] == "Robert Marti"


def test_a_name_that_equals_the_user_id_is_still_the_name_on_the_first_entry(place):
    """Some platforms use the same value for both. Found by the browser suite, whose synthetic
    LMS does: the teacher's dashboard showed no name where the activity identifies students."""
    uid = student.enrollment(place["activity"], "River Student", "River Student", "River Student", False)
    assert (line(place, uid)["user_name"], line(place, uid)["user_display_name"]) == ("River Student", "River Student")
    assert student.enrollment(place["activity"], "River Student", "River Student", "River Student", False) == uid
    assert line(place, uid)["user_display_name"] == "River Student"


def test_two_lines_of_one_person_never_refuse_the_launch(place):
    by_id = old_line(place, "lms-300_link@lamb-lti.local", "lms-300", "lms-300", last_access=1_000)
    by_name = old_line(place, "carla.pons_link@lamb-lti.local", "carla.pons", "lms-300", last_access=2_000)
    # The launch that carries the username gets the line of that username.
    assert student.enrollment(place["activity"], "lms-300", "carla.pons", "Carla Pons", False) == by_name
    # Without a username it gets the line used last, and that line keeps its name.
    assert student.enrollment(place["activity"], "lms-300", "lms-300", "", False) == by_name
    assert line(place, by_name)["user_name"] == "carla.pons"
    assert line(place, by_id)["user_name"] == "lms-300"


def session(place, subject):
    uid = student.enrollment(place["activity"], subject, subject + ".name", subject.title(), False)
    token = auth.create_token({"scope": "activity_chat", "type": "native_student_chat",
                               "activity": place["activity"]["id"], "participant": uid, "lms_instance": ""})
    place["client"].cookies.set(student.COOKIE, token)
    return f"{API}/{place['activity']['id']}"


def turn(place, api, chat, text, revision=None):
    """A turn at the conversation's current revision, as the page sends it."""
    if revision is None:
        revision = place["client"].get(f"{api}/chats/{chat}").json()["revision"]
    return place["client"].post(f"{api}/chats/{chat}/turn", headers={"x-lamb-chat": "1"},
                                json={"content": text, "revision": revision, "request_id": str(uuid.uuid4())})


def test_an_archived_conversation_takes_no_turn_until_it_is_restored(place):
    api = session(place, "lms-400")
    headers = {"x-lamb-chat": "1"}
    chat = place["client"].post(f"{api}/chats", headers=headers, json={"assistant_id": place["assistant"]}).json()["id"]
    first = turn(place, api, chat, "first question")
    assert first.status_code == 200 and '"done":true' in first.text
    assert place["client"].patch(f"{api}/chats/{chat}", headers=headers, json={"archived": True}).status_code == 200
    refused = turn(place, api, chat, "written into the archive")
    assert refused.status_code == 409
    stored = place["client"].get(f"{api}/chats/{chat}").json()
    assert stored["archived"] is True and len(stored["messages"]) == 2
    assert place["client"].patch(f"{api}/chats/{chat}", headers=headers, json={"archived": False}).status_code == 200
    assert turn(place, api, chat, "second question").status_code == 200
    assert len(place["client"].get(f"{api}/chats/{chat}").json()["messages"]) == 4


def test_another_participant_cannot_open_the_conversation(place):
    api = session(place, "lms-500")
    headers = {"x-lamb-chat": "1"}
    chat = place["client"].post(f"{api}/chats", headers=headers, json={"assistant_id": place["assistant"]}).json()["id"]
    turn(place, api, chat, "a private question")
    session(place, "lms-501")
    for answer in (place["client"].get(f"{api}/chats/{chat}"),
                   place["client"].patch(f"{api}/chats/{chat}", headers=headers, json={"title": "mine"}),
                   turn(place, api, chat, "intruding", 0)):
        assert answer.status_code == 404 and "private question" not in answer.text
    assert chat not in place["client"].get(f"{api}/history").text
    place["client"].cookies.clear()
    assert place["client"].get(f"{api}/history").status_code == 401


def test_a_launch_without_a_user_identifier_gets_a_page_that_says_what_is_missing(place):
    """Juanan, 13 December: without a stable identifier, refuse, and tell the administrator what is missing."""
    import base64, hashlib, hmac, time as clock
    from urllib.parse import quote
    from lamb.database_manager import LambDatabaseManager
    db = LambDatabaseManager()
    secret = "a-strong-launch-secret-for-this-test-0123456789"
    previous = db.get_lti_global_config()
    db.set_lti_global_config("missing-id-key", secret, updated_by="test")
    try:
        fields = {"oauth_consumer_key": "missing-id-key", "oauth_nonce": uuid.uuid4().hex, "oauth_signature_method": "HMAC-SHA1",
                  "oauth_timestamp": str(int(clock.time())), "oauth_version": "1.0", "lti_message_type": "basic-lti-launch-request",
                  "lti_version": "LTI-1p0", "resource_link_id": place["activity"]["resource_link_id"], "roles": "Learner",
                  "tool_consumer_instance_guid": "fixture"}
        url = "http://testserver/lamb/v1/lti/launch"
        enc = lambda v: quote(str(v), safe="-._~")
        base = "&".join(enc(x) for x in ("POST", url, "&".join(enc(k) + "=" + enc(fields[k]) for k in sorted(fields))))
        fields["oauth_signature"] = base64.b64encode(hmac.new((enc(secret) + "&").encode(), base.encode(), hashlib.sha1).digest()).decode()
        page = place["client"].post("/lamb/v1/lti/launch", data=fields)
        assert page.status_code == 400
        assert "user identifier" in page.text and "user_id" in page.text
    finally:
        if previous:
            db.set_lti_global_config(previous["oauth_consumer_key"], previous["oauth_consumer_secret"], updated_by="test")


def test_the_pass_ends_with_the_browser_and_with_exit(place):
    """Decision 25: an exit button, and an entry ends when the browser is closed."""
    response = student.launch(place["activity"], "lms-600", "Pat Exit", "lms-600")
    cookie = response.headers["set-cookie"]
    assert "max-age" not in cookie.lower() and "expires" not in cookie.lower() and "httponly" in cookie.lower()
    api = session(place, "lms-600")
    assert place["client"].post(f"{api}/exit", json={}).status_code == 403          # only from the page
    left = place["client"].post(f"{api}/exit", headers={"x-lamb-chat": "1"}, json={})
    assert left.status_code == 200
    gone = left.headers["set-cookie"].lower()
    assert student.COOKIE in gone and ("max-age=0" in gone or "expires=" in gone)


def test_a_teacher_who_came_from_the_dashboard_goes_back_to_it(place):
    from datetime import timedelta
    from lamb.modules.base import module_public_base
    activity = place["activity"]
    uid = student.enrollment(activity, "lms-700", "teacher.t", "Teacher T", True)
    back = {"lti_resource_link_id": activity["resource_link_id"], "lti_activity_id": activity["id"],
            "lti_user_email": "teacher@example.invalid", "lti_display_name": "Teacher T", "lti_lms_user_id": "lms-700",
            "lti_type": "dashboard", "exp": 1}
    response = student.launch(activity, "teacher.t", "Teacher T", "lms-700", True, back=back)
    token = response.headers["set-cookie"].split(";")[0].split("=", 1)[1]
    place["client"].cookies.set(student.COOKIE, token)
    api = f"{API}/{activity['id']}"
    assert place["client"].get(f"{api}/history").json()["dashboard"] is True
    went = place["client"].get(f"{api}/dashboard")
    assert went.status_code == 303
    target = went.headers["location"]
    assert target.startswith(f"{module_public_base()}/m/chat/dashboard?resource_link_id=")
    from urllib.parse import parse_qs, urlparse
    minted = auth.decode_token(parse_qs(urlparse(target).query)["token"][0])
    assert minted["lti_type"] == "dashboard" and minted["lti_resource_link_id"] == activity["resource_link_id"]
    assert "exp" in minted and minted["exp"] > 1
    # A student, who did not come from the dashboard, has no way there.
    session(place, "lms-701")
    assert place["client"].get(f"{api}/history").json()["dashboard"] is False
    assert place["client"].get(f"{api}/dashboard").status_code == 403
