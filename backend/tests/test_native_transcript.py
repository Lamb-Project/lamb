"""A saved conversation must tell the same story in every view."""
import json
from contextlib import closing

import pytest

from creator_interface.chats_router import parse_messages_from_chat
from lamb import conversations, native_chat
from lamb.modules.chat.service import ChatModuleService
from lamb.services.chat_csv import COLUMNS, records
from tests.test_teacher_access import place


def dialogue(when=1700000000):
    return {"history": {"currentId": "a", "messages": {
        "a": {"id": "a", "parentId": "z", "role": "assistant", "content": "partial",
              "timestamp": when, "interrupted": True},
        "other": {"id": "other", "parentId": "z", "role": "assistant", "content": "alternative",
                  "timestamp": 1900000000},
        "z": {"id": "z", "role": "user", "content": [
            {"type": "text", "text": "Question"},
            {"type": "image_url", "image_url": {"url": "data:private"}}],
            "timestamp": 1700000000, "childrenIds": ["a", "other"]},
    }}}


@pytest.fixture(scope="module")
def files(place):
    _, cid = place["courses"]["first course"]
    db = place["db"]
    p = db.table_prefix
    with closing(db.get_connection()) as c, c:
        row = conversations.add_attachment(c, p, cid, "identifying-student.pdf", "application/pdf", b"private file")
        c.execute(f"UPDATE {p}conversation_attachments SET message_id='z' WHERE id=?", (row,))
        conversations.add_attachment(c, p, cid, "pending.txt", "text/plain", b"pending")
    return place


@pytest.mark.parametrize("when", [None, 1700000000, 1700000000000, "2023-11-14T22:13:20Z", "invalid"])
def test_dashboard_creator_analysis_and_student_agree_on_selected_line(files, when):
    place = files
    activity, cid = place["courses"]["first course"]
    graph = native_chat.pack(dialogue(when))
    db = place["db"]
    with closing(db.get_connection()) as c, c:
        c.execute(f"UPDATE {db.table_prefix}conversations SET chat=? WHERE id=?", (graph, cid))
    dashboard = ChatModuleService().get_dashboard_chat_detail(activity, cid)["messages"]
    prefix = f"/creator/analytics/assistant/{place['tutor']}"
    auth = place["people"]["second"][1]
    result = place["client"].get(f"{prefix}/chats/{cid}", headers=auth)
    assert result.status_code == 200
    creator = result.json()["messages"]
    analysis = place["client"].get(f"{prefix}/analysis-context", headers=auth)
    assert analysis.status_code == 200
    # The explicit share now includes other courses and Creator conversations.
    thread = next(row for row in analysis.json()["conversations"]
                  if row["source"] == "activity" and row["chat_id"] == cid)
    context = thread["messages"]
    for messages in [dashboard, creator, context]:
        assert messages[0]["attachment_count"] == 1
        assert messages[0]["attachment_types"] == ["PDF"]
        assert "identifying-student" not in json.dumps(messages)
    for messages in [dashboard, creator, context, conversations.messages({"chat": graph}),
                     parse_messages_from_chat(json.loads(graph))]:
        assert [m["id"] for m in messages] == ["z", "a"]
        assert [m["content"] for m in messages] == ["Question", "partial"]
        assert messages[-1]["interrupted"] is True
    assert dashboard[1]["timestamp"] in (None, 1700000000)


def test_creator_continuation_keeps_the_selected_parent_and_moves_the_tip(place):
    db, cid = place["db"], place["creator_chat"]
    assert db.update_lamb_chat(cid, chat_json=dialogue(None))
    assert db.add_message_to_lamb_chat(cid, "new", "user", "follow-up")
    chat = db.get_lamb_chat(cid)["chat"]
    assert chat["history"]["currentId"] == "new"
    assert chat["history"]["messages"]["new"]["parentId"] == "a"
    messages = parse_messages_from_chat(chat)
    assert messages[0]["childrenIds"] == ["a"]
    assert [m["content"] for m in messages] == ["Question", "partial", "follow-up"]


def test_csv_orders_the_dialogue_before_marked_alternatives_and_keeps_interruption():
    row = dict(chat=native_chat.pack(dialogue()), assistant_id=1, assistant_name="Teacher", id="c",
               title="Lesson", created_at=1, updated_at=2, user_label="User_001")
    rows = [dict(zip(COLUMNS, line)) for line in records(row)]
    assert [r["message_id"] for r in rows] == ["z", "a", "other"]
    assert rows[1]["interrupted"] == 1 and rows[-1]["on_current_branch"] == 0
    assert "data:private" not in str(rows)


def test_flat_creator_histories_without_a_tip_and_cyclic_selections():
    flat = {"history": {"messages": {
        "a": {"role": "assistant", "timestamp": 2}, "z": {"role": "user", "timestamp": 1}}}}
    assert [m["id"] for m in native_chat.transcript(flat)] == ["z", "a"]
    cyclic = dialogue()
    cyclic["history"]["messages"]["z"]["parentId"] = "a"
    with pytest.raises(ValueError):
        native_chat.transcript(cyclic)
