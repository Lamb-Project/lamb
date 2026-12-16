"""An organization transfer must keep the system prompt of an existing private chat."""
import json

from tests.test_admin_keys import place, assistant
from tests.test_organization_migration import pair, creator, rows, post


def test_whole_school_can_continue_a_pinned_chat_after_the_move(place, monkeypatch):
    from lamb.auth import create_token
    from lamb.completions import prompt_filters
    from tests.test_prompt_filters import config

    db, client = place["db"], place["client"]
    origin, target, src, dst = pair(place)
    uid, email = creator(db, src)
    aid = assistant(db, src, email, "Tutor", False)
    settings = dict(config(), connector="bypass", llm="full-conversation-bypass", rag_processor="no_rag")
    rows(db, "UPDATE {p}assistants SET api_callback=?,system_prompt=? WHERE id=?",
         json.dumps(settings), "Age {{RANDOM:25-70}}", aid)
    headers = {"Authorization": "Bearer " + create_token({"sub": str(uid), "email": email, "role": "user"})}
    url = f"/creator/assistant/{aid}/chat/completions"
    monkeypatch.setattr(prompt_filters.secrets, "randbelow", lambda n: 6)
    first = client.post(url, headers=headers,
                        json={"stream": False, "messages": [{"role": "user", "content": "Hello"}]})
    assert first.is_success and "Age 31" in first.text, first.text[:180]
    cid = first.json()["chat_id"]
    passed = post(place, origin, target)
    assert passed.is_success, passed.text[:140]
    monkeypatch.setattr(prompt_filters.secrets, "randbelow", lambda n: 10)
    another = client.post(url, headers=headers, json={"stream": False, "chat_id": cid,
                          "messages": [{"role": "user", "content": "Again"}]})
    assert another.is_success and "Age 31" in another.text and "Age 35" not in another.text, another.text[:180]
    assert rows(db, "SELECT organization_id FROM {p}prompt_filter_states WHERE chat_id=?", cid) == [(dst,)]
    assert rows(db, "SELECT organization_id FROM {p}call_log WHERE assistant_id=? ORDER BY id", aid) == [(src,), (dst,)]


def test_only_verified_private_prompts_follow_and_other_owners_keep_their_chat(place):
    db = place["db"]
    origin, target, src, dst = pair(place)
    uid, email = creator(db, src)
    aid = assistant(db, src, email, "Tutor", False)
    peer, other = creator(db, src)
    skipped = assistant(db, src, other, "Laboratory", False)
    assistant(db, dst, other, "Laboratory", False)
    from uuid import uuid4

    def seed(owner, item, stored):
        cid = str(uuid4())
        rows(db, "INSERT INTO {p}lamb_chats(id,user_id,assistant_id,title,created_at,updated_at) VALUES(?,?,?,'Chat',1,1)",
             cid, owner, item)
        rows(db, "INSERT INTO {p}prompt_filter_states VALUES(?,?,?,?,?,?)", cid, item, str(stored), src, "Pin", "test")
        return cid

    valid = seed(uid, aid, uid)
    unrelated = seed(uid, aid, peer)
    left = seed(peer, skipped, peer)
    assert post(place, origin, target, conflict_strategy="skip").is_success
    for cid, expected in ((valid, dst), (unrelated, src), (left, src)):
        assert rows(db, "SELECT organization_id,system_prompt FROM {p}prompt_filter_states WHERE chat_id=?",
                    cid) == [(expected, "Pin")]


def test_matching_core_prompts_retain_the_key_and_unrelated_ones_do_not_move(place):
    from uuid import uuid4
    db = place["db"]
    origin, target, src, dst = pair(place)
    uid, email = creator(db, src)
    aid = assistant(db, src, email, "Tutor", False)
    rows(db, "INSERT INTO {p}access_keys(origin,organization_id,owner_user_id,created_at,created_by) "
             "VALUES('creator_session',?,?,1,?)", src, uid, uid)
    key, = rows(db, "SELECT id FROM {p}access_keys WHERE owner_user_id=?", uid)[0]
    valid, mismatch = str(uuid4()), str(uuid4())
    for cid, stored in ((valid, str(key)), (mismatch, str(key + 100))):
        rows(db, "INSERT INTO {p}conversations(id,key_id,assistant_id,chat,created_at,updated_at) VALUES(?,?,?,'{{}}',1,1)",
             cid, key, aid)
        rows(db, "INSERT INTO {p}conversation_prompts VALUES(?,?,?,?,?,?)", cid, aid, stored, src, "Pin", "test")
    assert post(place, origin, target).is_success
    assert rows(db, "SELECT organization_id,owner FROM {p}conversation_prompts WHERE chat_id=?", valid) == [(dst, str(key))]
    assert rows(db, "SELECT organization_id FROM {p}conversation_prompts WHERE chat_id=?", mismatch) == [(src,)]
    assert rows(db, "SELECT key_id FROM {p}conversations WHERE id=?", valid) == [(key,)]


def test_a_valid_saved_prompt_alone_does_not_prevent_retiring_the_school(place):
    from uuid import uuid4

    db = place["db"]
    origin, target, src, dst = pair(place)
    uid, email = creator(db, src)
    aid = assistant(db, src, email, "Tutor", False)
    cid = str(uuid4())
    rows(db, "INSERT INTO {p}lamb_chats(id,user_id,assistant_id,title,created_at,updated_at) VALUES(?,?,?,'Chat',1,1)",
         cid, uid, aid)
    rows(db, "INSERT INTO {p}prompt_filter_states VALUES(?,?,?,?,?,?)", cid, aid, str(uid), src, "Pin", "test")
    before = post(place, origin, target, validate=True).json()
    assert before["retained_resources"] == {}
    assert post(place, origin, target, delete_source=True).is_success
    assert not db.get_organization_by_id(src)
    assert rows(db, "SELECT organization_id,system_prompt FROM {p}prompt_filter_states WHERE chat_id=?",
                cid) == [(dst, "Pin")]
