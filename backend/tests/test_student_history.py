"""An active class keeps a student's own work when the assigned tutors change."""
from contextlib import closing

import pytest

from lamb.lti_activity_manager import LtiActivityManager
from lamb.modules.chat.service import ChatModuleService
from tests.test_identity_not_sent import place as publication
from tests.test_student_uploads import PAGE, attach, enter, new_chat, place, send


@pytest.mark.parametrize("earlier_only", [False, True])
def test_read_back_in_an_active_activity_and_resume_after_reassignment(place, earlier_only):
    db, client = place["db"], place["client"]
    manager, activity = LtiActivityManager(), place["activity"]
    subject = f"removed-tutor-{earlier_only}"
    api = enter(place, subject)
    cid = new_chat(place, api, which="blind" if earlier_only else "sees")
    base = f"{api}/chats/{cid}"
    sent = attach(place, api, cid, "first.txt", b"Original").json()["id"]
    assert send(place, api, cid, "Earlier question", [sent])[0].status_code == 200
    draft = attach(place, api, cid, "draft.txt", b"Unsent").json()["id"]
    if earlier_only:
        with closing(db.get_connection()) as conn, conn:
            conn.execute(f"INSERT INTO {db.table_prefix}conversation_assistants VALUES (?,?)", (cid, place["sees"]))
    assert client.get(base).json()["read_only"] is False
    try:
        manager.reconfigure_activity(activity, [place["blind"]])
        data = client.get(f"{api}/history").json()
        assert {a["id"] for a in data["assistants"]} == {place["blind"]}
        assert [c["read_only"] for c in data["chats"] if c["id"] == cid] == [True]
        assert ChatModuleService().get_dashboard_chat_detail(activity, cid)
        saved = client.get(base).json()
        assert saved["read_only"] and saved["messages"][0]["content"] == "Earlier question"
        assert client.get(f"{base}/files/{sent}").content == b"Original"
        assert client.delete(f"{base}/files/{draft}", headers=PAGE).status_code == 204
        assert send(place, api, cid, "New question")[0].status_code == 409
        assert attach(place, api, cid, "extra.txt", b"Extra").status_code == 409
        assert client.post(f"{api}/chats", headers=PAGE, json={"assistant_id": place["sees"]}).status_code == 403
        assert client.get(base).json()["revision"] == saved["revision"]
        assert client.patch(base, headers=PAGE, json={"archived": True}).status_code == 200
        assert client.patch(base, headers=PAGE, json={"archived": False}).status_code == 200

        enter(place, subject + "-peer")
        assert client.get(base).status_code == 404
        assert client.get(f"{base}/files/{sent}").status_code == 404
        assert cid not in [c["id"] for c in client.get(f"{api}/history").json()["chats"]]
        enter(place, subject)
    finally:
        manager.reconfigure_activity(activity, [place["sees"], place["blind"]])
    assert client.get(base).json()["read_only"] is False
    assert send(place, api, cid, "Continue")[0].status_code == 200


def test_history_still_requires_the_owner_and_its_active_class_key(place):
    db, p, client = place["db"], place["db"].table_prefix, place["client"]
    api = enter(place, "owner-key")
    cid = new_chat(place, api)
    with closing(db.get_connection()) as conn, conn:
        old = conn.execute(f"SELECT key_id FROM {p}conversations WHERE id=?", (cid,)).fetchone()[0]
        other = conn.execute(f"INSERT INTO {p}access_keys (label,origin,organization_id,created_at) "
                             "VALUES ('Another key','creator_session',?,0)", (place["org"],)).lastrowid
        conn.execute(f"UPDATE {p}conversations SET key_id=? WHERE id=?", (other, cid))
    try:
        assert client.get(f"{api}/chats/{cid}").status_code == 404
        assert client.get(f"{api}/history").json()["chats"] == []
    finally:
        with closing(db.get_connection()) as conn, conn:
            conn.execute(f"UPDATE {p}conversations SET key_id=? WHERE id=?", (old, cid))
    with closing(db.get_connection()) as conn, conn:
        conn.execute(f"UPDATE {p}lti_activities SET status='inactive' WHERE id=?", (place["activity"]["id"],))
    try:
        for path in ["history", f"chats/{cid}"]:
            assert client.get(f"{api}/{path}").status_code == 403
    finally:
        with closing(db.get_connection()) as conn, conn:
            conn.execute(f"UPDATE {p}lti_activities SET status='active' WHERE id=?", (place["activity"]["id"],))


@pytest.mark.parametrize("kind", ["direct", "publication"])
def test_removed_direct_grant_or_withdrawn_publication_stays_private(publication, kind):
    from http.cookies import SimpleCookie
    from uuid import uuid4
    from fastapi import Response
    from lamb.modules.chat import student

    db, client, aid = publication["db"], publication["client"], publication["aid"]
    p = db.table_prefix
    with closing(db.get_connection()) as conn:
        key = conn.execute(f"SELECT oauth_consumer_name FROM {p}assistant_publish WHERE assistant_id=?", (aid,)).fetchone()[0]
        org = conn.execute(f"SELECT organization_id FROM {p}assistants WHERE id=?", (aid,)).fetchone()[0]
    if kind == "direct":
        email = f"reader-{uuid4().hex}@example.invalid"
        uid = db.create_creator_user(email, "Direct reader", "a-password-0123456789",
                                     organization_id=org, user_type="end_user")
        with closing(db.get_connection()) as conn, conn:
            conn.execute(f"INSERT INTO {p}assistant_chat_grants VALUES (?,?)", (aid, uid))
        response = Response()
        student.direct_login(response, {"user_id": uid, "email": email, "name": "Direct reader"})
    else:
        response = student.published_launch("Reader", key, "Learner", "School", "History")
    # Python before 3.14 cannot parse the HTTPS Partitioned attribute.
    # test_chat_entry checks the attribute itself on the original header.
    token = SimpleCookie(response.headers["set-cookie"].replace("; Partitioned", ""))[student.COOKIE].value
    client.cookies.set(student.COOKIE, token)
    api = f"{student.PREFIX}/{student.auth.decode_token(token)['activity']}"
    chat = client.post(f"{api}/chats", headers=PAGE, json={"assistant_id": aid}).json()["id"]
    assert client.get(f"{api}/chats/{chat}").status_code == 200
    try:
        with closing(db.get_connection()) as conn, conn:
            if kind == "direct":
                conn.execute(f"DELETE FROM {p}assistant_chat_grants WHERE account_id=?", (uid,))
            else:
                conn.execute(f"UPDATE {p}assistant_publish SET oauth_consumer_name=? WHERE assistant_id=?",
                             (key + "-changed", aid))
        listed = client.get(f"{api}/history")
        if kind == "direct":
            assert listed.json()["chats"] == []
            assert client.get(f"{api}/chats/{chat}").status_code == 404
        else:
            assert listed.status_code == client.get(f"{api}/chats/{chat}").status_code == 403
    finally:
        if kind == "publication":
            with closing(db.get_connection()) as conn, conn:
                conn.execute(f"UPDATE {p}assistant_publish SET oauth_consumer_name=? WHERE assistant_id=?", (key, aid))
