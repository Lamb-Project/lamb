"""An individual correction must not migrate the rest of the organization (#424)."""
import json
from uuid import uuid4

import pytest

from tests.test_admin_keys import place, assistant
from tests.test_organization_migration import pair, creator, rows, template


def send(place, user, target, ticket=None, caller="system", **body):
    suffix = "/move"
    if ticket is None:
        suffix += "/preview"
    else:
        body["preview_id"] = ticket
    return place["client"].post(
        f"/creator/admin/users/{user}{suffix}", json={"target_organization_slug": target, **body},
        headers=place["people"][caller][1] if caller else {},
    )


def preview(place, user, target, **options):
    reply = send(place, user, target, **options)
    assert reply.status_code == 200, reply.text[:250]
    return reply.json()


def location(db, uid):
    return rows(db, "SELECT organization_id FROM {p}Creator_users WHERE id=?", uid)[0][0]


def test_empty_password_account_can_leave_system_and_keep_its_id_and_password(place):
    db = place["db"]
    _, target, _, dst = pair(place)
    src = place["people"]["system"][0]["organization_id"]
    uid, email = creator(db, src)
    plan = preview(place, uid, target)
    assert plan["can_move"] and plan["source"]["id"] == src and plan["destination"]["id"] == dst
    assert location(db, uid) == src
    assert not any(key in json.dumps(plan) for key in ["password_hash", "api_key", "user_config"])
    success = send(place, uid, target, plan["preview_id"])
    assert success.is_success and success.json()["success"]
    assert location(db, uid) == dst
    assert rows(db, "SELECT organization_id,role FROM {p}organization_roles WHERE user_id=?", uid) == [(dst, "member")]
    assert send(place, uid, target, plan["preview_id"]).status_code == 409
    login = place["client"].post("/creator/login", data={"email": email, "password": "transfer-password-012"})
    assert login.status_code == 200, login.text[:100]
    assert db.get_creator_user_by_email(email)["id"] == uid


def test_private_assets_and_own_chat_follow_the_creator_only(place):
    db = place["db"]
    _, target, src, dst = pair(place)
    uid, email = creator(db, src)
    peer, other = creator(db, src)
    aid = assistant(db, src, email, "Private notebook", False)
    peer_aid = assistant(db, src, other, "Other notebook", False)
    tid = template(db, src, email, "Private prompt")
    rows(db, "UPDATE {p}prompt_templates SET is_shared=0 WHERE id=?", tid)
    kb = uuid4().hex
    assert db.register_kb(kb, "Books", uid, src)
    chat = str(uuid4())
    rows(db, "INSERT INTO {p}lamb_chats(id,user_id,assistant_id,title,created_at,updated_at) VALUES(?,?,?,'Chat',1,1)",
         chat, uid, aid)
    rows(db, "INSERT INTO {p}prompt_filter_states VALUES(?,?,?,?,?,?)", chat, aid, str(uid), src, "Pinned", "test")
    rows(db, "INSERT INTO {p}usage_logs(organization_id,user_id,assistant_id,usage_data,created_at) VALUES(?,?,?,?,1)",
         src, uid, aid, "{}")
    plan = preview(place, uid, target)
    assert plan["can_move"], plan
    for name in ("assistants", "prompt_templates", "kb_registry", "usage_logs", "chats"):
        assert plan["counts"][name] == 1
    assert send(place, uid, target, plan["preview_id"]).status_code == 200
    assert location(db, peer) == src
    assert rows(db, "SELECT id, organization_id FROM {p}assistants WHERE id IN (?,?) ORDER BY id",
                aid, peer_aid) == [(aid, dst), (peer_aid, src)]
    assert rows(db, "SELECT organization_id FROM {p}prompt_templates WHERE id=?", tid) == [(dst,)]
    assert rows(db, "SELECT organization_id,owner_user_id FROM {p}kb_registry WHERE kb_id=?", kb) == [(dst, uid)]
    assert rows(db, "SELECT organization_id FROM {p}usage_logs WHERE assistant_id=?", aid) == [(dst,)]
    assert rows(db, "SELECT organization_id,system_prompt FROM {p}prompt_filter_states WHERE chat_id=?", chat) == [(dst, "Pinned")]
    assert rows(db, "SELECT user_id,assistant_id FROM {p}lamb_chats WHERE id=?", chat) == [(uid, aid)]


@pytest.mark.parametrize("caller", [None, "member", "orgadmin", "stranger"])
def test_only_system_administrators_have_preview_or_transfer(place, caller):
    db = place["db"]
    _, target, src, _ = pair(place)
    uid, _ = creator(db, src)
    plan = preview(place, uid, target)
    for ticket in (None, plan["preview_id"]):
        assert send(place, uid, target, ticket, caller=caller).status_code in {401, 403}
    assert location(db, uid) == src


def test_system_admin_same_org_and_invalid_options_are_refused(place):
    db = place["db"]
    origin, target, src, _ = pair(place)
    uid, _ = creator(db, src)
    assert send(place, place["people"]["system"][0]["id"], target).status_code == 409
    assert send(place, uid, origin).status_code == 409
    assert send(place, uid, "no-such-school").status_code == 404
    assert send(place, uid, target, migrate_resources={"unexpected": True}).status_code == 422
    assert send(place, uid, target, migrate_resources={"assistants": "false"}).status_code == 422
    assert send(place, uid, target, conflict_strategy="overwrite").status_code == 422
    assert send(place, uid, target, preserve_admin_role="yes").status_code == 422
    assert send(place, uid, target, preview_id="fake").status_code == 422


@pytest.mark.parametrize("keep", [False, True])
def test_last_admin_is_warned_and_the_target_role_is_explicit(place, keep):
    db = place["db"]
    _, target, src, dst = pair(place)
    uid, _ = creator(db, src, "admin")
    plan = preview(place, uid, target, preserve_admin_role=keep)
    assert plan["can_move"] and plan["last_admin"]
    assert plan["destination_role"] == ("admin" if keep else "member")
    assert send(place, uid, target, plan["preview_id"], preserve_admin_role=not keep).status_code == 409
    assert send(place, uid, target, plan["preview_id"], preserve_admin_role=keep).status_code == 200
    assert db.get_user_organization_role(uid, dst) == plan["destination_role"]


def test_changes_between_preview_and_commit_require_a_new_preview(place):
    db = place["db"]
    _, target, src, _ = pair(place)
    uid, email = creator(db, src)
    plan = preview(place, uid, target)
    assistant(db, src, email, "New", False)
    assert send(place, uid, target, plan["preview_id"]).status_code == 409
    assert location(db, uid) == src
    excluded = preview(place, uid, target, migrate_resources={"assistants": False})
    assert not excluded["can_move"] and "excluded" in excluded["blockers"]


@pytest.mark.parametrize("kind", ["lms", "moodle", "link", "published", "shares", "template",
                                  "peer_chat", "library", "usage_key", "external_kb", "aac", "page", "bad_config"])
def test_never_transfer_across_live_or_shared_boundaries(place, kind):
    db = place["db"]
    _, target, src, _ = pair(place)
    uid, email = creator(db, src)
    peer, other = creator(db, src)
    aid = assistant(db, src, email, "Lesson", kind == "published")
    if kind == "lms":
        rows(db, "UPDATE {p}Creator_users SET auth_provider='lti_creator' WHERE id=?", uid)
    if kind == "moodle":
        rows(db, "UPDATE {p}Creator_users SET user_config=? WHERE id=?",
             json.dumps({"moodle_connection": {"ciphertext": "PRIVATE_CREDENTIAL"}}), uid)
    if kind == "link":
        rows(db, "INSERT INTO {p}lti_identity_links(lms_user_id,creator_user_id,linked_at) VALUES(?,?,1)",
             "lms-" + uuid4().hex, uid)
    if kind == "shares":
        assert db.share_assistant(aid, peer, uid)
    if kind == "template":
        template(db, src, email, "Shared")
    if kind == "peer_chat":
        rows(db, "INSERT INTO {p}lamb_chats(id,user_id,assistant_id,title,created_at,updated_at) VALUES(?,?,?,'Chat',1,1)",
             str(uuid4()), peer, aid)
    if kind == "library":
        rows(db, "INSERT INTO {p}libraries(organization_id,name,owner_user_id,created_at,updated_at) VALUES(?,?,?,1,1)",
             src, "Books", uid)
    if kind == "usage_key":
        rows(db, "INSERT INTO {p}access_keys(origin,organization_id,owner_user_id,created_at,created_by,key_hash) "
                 "VALUES('teacher',?,?,1,?,?)", src, uid, uid, uuid4().hex)
    if kind == "page":
        rows(db, "UPDATE {p}assistants SET system_prompt=? WHERE id=?", "Open {{PAGE:field:2}}", aid)
    if kind == "bad_config":
        rows(db, "UPDATE {p}assistants SET api_callback=? WHERE id=?", "invalid JSON", aid)
    if kind == "external_kb":
        rows(db, "UPDATE {p}assistants SET RAG_collections=? WHERE id=?", "99999999", aid)
    if kind == "aac":
        rows(db, "INSERT INTO {p}aac_sessions(id,user_email,organization_id,status,conversation,created_at,updated_at) "
                 "VALUES(?,?,?,'active','[]',1,1)", uuid4().hex, email, src)
    plan = preview(place, uid, target)
    assert not plan["can_move"] and plan["blockers"]
    assert "PRIVATE_CREDENTIAL" not in json.dumps(plan)
    assert send(place, uid, target, plan["preview_id"]).status_code == 409
    assert location(db, uid) == src


def test_late_write_failure_rolls_back_every_resource(place):
    db = place["db"]
    _, target, src, _ = pair(place)
    uid, email = creator(db, src)
    aid = assistant(db, src, email, "Private", False)
    plan = preview(place, uid, target)
    rows(db, """CREATE TRIGGER stop_creator_move BEFORE UPDATE OF organization_id ON {p}Creator_users
        WHEN OLD.id=%d BEGIN SELECT RAISE(ABORT,'PRIVATE_SQL_DETAIL'); END""" % uid)
    reply = send(place, uid, target, plan["preview_id"])
    assert reply.status_code == 500 and "PRIVATE_SQL_DETAIL" not in reply.text
    assert location(db, uid) == src
    assert rows(db, "SELECT organization_id FROM {p}assistants WHERE id=?", aid) == [(src,)]
    assert rows(db, "SELECT organization_id FROM {p}organization_roles WHERE user_id=?", uid) == [(src,)]


@pytest.mark.parametrize("strategy", ["rename", "fail", "skip"])
def test_name_clashes_never_displace_an_existing_resource(place, strategy):
    db = place["db"]
    origin, target, src, dst = pair(place)
    uid, email = creator(db, src)
    aid, existing = [assistant(db, org, email, "Tutor", False) for org in (src, dst)]
    assistant(db, dst, email, origin + "_Tutor", False)
    first, second = [template(db, org, email, "Prompt") for org in (src, dst)]
    rows(db, "UPDATE {p}prompt_templates SET is_shared=0 WHERE owner_email=?", email)
    plan = preview(place, uid, target, conflict_strategy=strategy)
    assert plan["conflicts"] == {"assistants": 1, "prompt_templates": 1}
    reply = send(place, uid, target, plan["preview_id"], conflict_strategy=strategy)
    assert rows(db, "SELECT name FROM {p}assistants WHERE id=?", existing) == [("Tutor",)]
    assert rows(db, "SELECT name FROM {p}prompt_templates WHERE id=?", second) == [("Prompt",)]
    if strategy == "rename":
        assert reply.status_code == 200 and location(db, uid) == dst
        assert rows(db, "SELECT name FROM {p}assistants WHERE id=?", aid) == [(origin + "_Tutor_2",)]
        assert rows(db, "SELECT name FROM {p}prompt_templates WHERE id=?", first) == [(origin + "_Prompt",)]
    else:
        assert reply.status_code == 409 and location(db, uid) == src
        assert rows(db, "SELECT name,organization_id FROM {p}assistants WHERE id=?", aid) == [("Tutor", src)]


@pytest.mark.parametrize("placeholder", [None, "null"])
def test_a_draft_publication_row_is_not_a_published_activity(place, placeholder):
    db = place["db"]
    _, target, src, dst = pair(place)
    uid, email = creator(db, src)
    aid = assistant(db, src, email, "Draft", False)
    try:
        assert db.publish_assistant(aid, "Draft", email, f"g-{aid}", "Draft", placeholder)
        plan = preview(place, uid, target)
        assert plan["can_move"], plan["blockers"]
        assert send(place, uid, target, plan["preview_id"]).status_code == 200
        assert rows(db, "SELECT organization_id FROM {p}assistants WHERE id=?", aid) == [(dst,)]
        assert rows(db, "SELECT oauth_consumer_name FROM {p}assistant_publish WHERE assistant_id=?", aid) == [(placeholder,)]
    finally:
        # A separate quota test may also need the sole legacy string 'null' in this test DB.
        assert db.update_assistant_publication(aid, f"g-{aid}", "Draft", None)


def test_usage_may_stay_as_history_in_the_old_organization(place):
    db = place["db"]
    _, target, src, dst = pair(place)
    uid, email = creator(db, src)
    aid = assistant(db, src, email, "Tutor", False)
    rows(db, "INSERT INTO {p}usage_logs(organization_id,assistant_id,usage_data,created_at) VALUES(?,?,?,1)",
         src, aid, "{}")
    options = dict(migrate_resources={"usage_logs": False})
    plan = preview(place, uid, target, **options)
    assert plan["can_move"] and plan["counts"]["usage_logs"] == 1
    assert send(place, uid, target, plan["preview_id"], **options).status_code == 200
    assert location(db, uid) == dst
    assert rows(db, "SELECT organization_id FROM {p}usage_logs WHERE assistant_id=?", aid) == [(src,)]


def test_only_one_of_two_confirmations_can_commit(place):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    db = place["db"]
    _, target, src, dst = pair(place)
    uid, email = creator(db, src)
    aid = assistant(db, src, email, "Tutor", False)
    plan = preview(place, uid, target)
    both = Barrier(2)

    def transfer():
        both.wait(5)
        return send(place, uid, target, plan["preview_id"]).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(transfer) for _ in range(2)]
        assert sorted(f.result(10) for f in futures) == [200, 409]
    assert location(db, uid) == dst
    assert rows(db, "SELECT organization_id FROM {p}assistants WHERE id=?", aid) == [(dst,)]
    assert rows(db, "SELECT organization_id FROM {p}organization_roles WHERE user_id=?", uid) == [(dst,)]


def test_a_different_kb_server_is_not_a_file_transfer(place):
    db = place["db"]
    _, target, src, dst = pair(place)
    uid, _ = creator(db, src)
    assert db.register_kb(uuid4().hex, "Lab", uid, src)
    db.update_organization_config(dst, {"kb_server": {"url": "https://different.example", "api_key": "PRIVATE"}})
    plan = preview(place, uid, target)
    assert not plan["can_move"] and plan["blockers"]["kb_server"] == 1
    assert "PRIVATE" not in json.dumps(plan)


def test_creator_can_continue_a_pinned_chat_after_the_move(place, monkeypatch):
    from lamb.auth import create_token
    from lamb.completions import prompt_filters
    from tests.test_prompt_filters import config

    db, client = place["db"], place["client"]
    _, target, src, dst = pair(place)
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
    plan = preview(place, uid, target)
    assert plan["can_move"], plan
    assert send(place, uid, target, plan["preview_id"]).status_code == 200
    monkeypatch.setattr(prompt_filters.secrets, "randbelow", lambda n: 10)
    another = client.post(url, headers=headers, json={"stream": False, "chat_id": cid,
                          "messages": [{"role": "user", "content": "Again"}]})
    assert another.is_success and "Age 31" in another.text and "Age 35" not in another.text, another.text[:180]
    assert rows(db, "SELECT organization_id FROM {p}prompt_filter_states WHERE chat_id=?", cid) == [(dst,)]
    assert rows(db, "SELECT organization_id FROM {p}call_log WHERE assistant_id=? ORDER BY id", aid) == [(src,), (dst,)]
