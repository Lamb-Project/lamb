"""Instructor page labels follow transcript visibility and never include the system prompt."""
from contextlib import closing
import json

import pytest

from lamb import lti_router
from lamb.modules.chat.service import page_labels
from tests.test_teacher_access import place


def test_only_the_recorded_page_label_goes_to_an_authorized_teacher(place):
    db = place["db"]
    p = db.table_prefix
    activity, cid = place["courses"]["first course"]
    other, other_id = place["courses"]["second course"]
    prompt = "Hidden text should never be part of a page label"
    page = {"number": 7, "alias": "exercises", "title": "Equilibrium", "revision": 4}
    payload = {"items": [{"options": {"notepads": {"exercises": "internal-id"}}}],
               "assigned_pages": [{**page, "content": prompt, "secret": "internal-id"}]}
    path = "/lamb/v1/lti/dashboard/chats"
    token = lti_router._create_dashboard_jwt(activity, {"email": "t@invalid", "display_name": "Teacher"}, "lms-teacher")
    params = {"resource_link_id": activity["resource_link_id"], "token": token}
    client = place["client"]
    with closing(db.get_connection()) as conn, conn:
        conn.execute(f"""INSERT INTO {p}conversation_prompts
            SELECT id,assistant_id,CAST(key_id AS TEXT),?,?,? FROM {p}conversations WHERE id=?""",
                     (activity["organization_id"], prompt, json.dumps(payload), cid))
    assert client.get(path, params={**params, "resource_link_id": other["resource_link_id"]}).status_code == 403
    assert client.get(path + "/" + other_id, params=params).status_code == 404
    for identify in [0, 1]:
        with closing(db.get_connection()) as conn, conn:
            conn.execute(f"UPDATE {p}lti_activities SET identify_chat_originator=? WHERE id=?", (identify, activity["id"]))
        for detail in ["", "/" + cid]:
            response = client.get(path + detail, params=params)
            assert response.status_code == 200, response.text
            assert prompt not in response.text and "internal-id" not in response.text
            row = response.json() if detail else response.json()["chats"][0]
            assert row["assigned_pages"] == [page]
            assert row["student_name"] == ("Ana Student" if identify else None)
    with closing(db.get_connection()) as conn, conn:
        conn.execute(f"UPDATE {p}conversation_prompts SET owner='another-owner' WHERE chat_id=?", (cid,))
    assert not client.get(path, params=params).json()["chats"][0].get("assigned_pages")


@pytest.mark.parametrize("value", [None, "", "null", "{}", "bad", "[false, {}, null, 2]", "42",
                                     '[{"alias":"a","title":"B","number":true,"revision":1}]'])
def test_legacy_or_invalid_receipts_do_not_break_transcripts(value):
    assert page_labels(value) == []
