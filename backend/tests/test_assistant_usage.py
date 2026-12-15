"""Exercise real activity membership, grouping and the two administrator projections."""
from contextlib import closing
import json
import sqlite3
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from creator_interface import organization_router as router
from lamb import conversations
from lamb.services.assistant_usage import assistant_usage

ROUTE = "/creator/admin/org-admin/assistants"
DETAIL = "/creator/admin/users/8/profile"


def history(n):
    return json.dumps({"history": {"messages": {
        str(i): {"role": "user", "content": "private text"} for i in range(n)
    }}})


@pytest.fixture(params=["", "school_"])
def db(tmp_path, request):
    p = request.param
    path = tmp_path / "usage.db"
    with closing(sqlite3.connect(path)) as c:
        c.executescript(f"""
            CREATE TABLE {p}organizations(id INTEGER PRIMARY KEY, slug TEXT);
            INSERT INTO {p}organizations VALUES (1,'system'), (2,'east'), (3,'west');
            CREATE TABLE {p}assistants(id INTEGER PRIMARY KEY, organization_id, name, description,
                owner, created_at, system_prompt TEXT DEFAULT 'private instruction');
            INSERT INTO {p}assistants(id,organization_id,name,description,owner,created_at) VALUES
                (1,2,'Rocks','Limestone','author@example.org',7),
                (2,2,'Clouds',NULL,'other@example.org',7),
                (3,3,'Water',NULL,'west@example.org',6),
                (4,2,'Draft',NULL,'author@example.org',5),
                (5,1,'Global',NULL,'system@example.org',5);
            CREATE TABLE {p}assistant_publish(assistant_id PRIMARY KEY, group_id, oauth_consumer_name);
            INSERT INTO {p}assistant_publish VALUES (1,'group_1','private key'), (2,'group_2','null');
            CREATE TABLE {p}Creator_users(id INTEGER PRIMARY KEY, organization_id);
            INSERT INTO {p}Creator_users VALUES (7,2), (8,2), (9,3);
            CREATE TABLE {p}assistant_shares(assistant_id, shared_with_user_id, shared_by_user_id);
            INSERT INTO {p}assistant_shares VALUES (1,7,8), (1,9,8);
            CREATE TABLE {p}lamb_chats(id TEXT PRIMARY KEY,assistant_id,user_id,updated_at,chat);
            CREATE TABLE {p}lti_activities(id INTEGER PRIMARY KEY, organization_id, status, identify_chat_originator);
            INSERT INTO {p}lti_activities VALUES (11,2,'active',1),(12,2,'disabled',1),
                (13,3,'active',1), (14,2,'active',0);
            CREATE TABLE {p}lti_activity_users(id INTEGER PRIMARY KEY,activity_id,user_display_name);
            INSERT INTO {p}lti_activity_users VALUES (7,11,'private learner'),(8,12,'disabled'),
                (9,13,'other school'), (10,14,'anonymous');
        """)
        conversations.migrate(c.cursor(), p)
        c.executemany(f"INSERT INTO {p}lamb_chats VALUES (?,?,?,?,?)", [
            ("i1", 1, 7, 101, history(2)), ("i2", 1, 7, 102, history(1)),
            ("i3", 1, 9, 200, history(20)), ("i4", 3, 9, 210, history(4))])
        for uid, stamp, n in [(7, 103, 2), (8, 201, 30), (9, 202, 40), (10, 104, 0)]:
            c.execute(f"""INSERT INTO {p}conversations(id,key_id,assistant_id,chat,created_at,updated_at)
                      VALUES (?,1,1,?,1,?)""", (f"c{uid}", history(n), stamp))
            c.execute(f"INSERT INTO {p}activity_conversations VALUES (?,?,?,?,1)",
                      (f"c{uid}", uid, "private title", int(uid == 7)))
        c.executemany(f"INSERT INTO {p}conversation_assistants VALUES (?,?)",
                      [("c7", 1), ("c7", 2), ("c7", 3)])
        c.commit()

    reads = []

    def connection():
        conn = sqlite3.connect(path)
        conn.set_trace_callback(reads.append)
        return conn

    return SimpleNamespace(
        get_connection=connection, table_prefix=p, reads=reads,
        get_organization_by_slug=lambda slug: {"id": {"east": 2, "west": 3}[slug]}
        if slug in ("east", "west") else None,
        get_creator_user_by_id=lambda uid: {"organization_id": 2},
        get_user_profile=lambda uid: {
            "user": {"id": uid, "email": "author@example.org"}, "organization": {"id": 2},
            "owned": {"assistants": {"items": [{"id": 1}, {"id": 4}]}},
        },
    )


@pytest.fixture
def api(db, monkeypatch):
    app = FastAPI()
    auth = SimpleNamespace(is_system_admin=False, is_org_admin=True,
                           user={"id": 7}, organization={"id": 2})
    monkeypatch.setattr(router, "db_manager", db)
    app.include_router(router.router, prefix="/creator/admin")
    app.dependency_overrides[router.get_auth_context] = lambda: auth
    with TestClient(app, headers={"Authorization": "Bearer test-admin"}) as client:
        yield client, auth


def test_one_query_counts_stored_messages_and_scoped_accounts(api, db):
    response = api[0].get(ROUTE)
    assert response.status_code == 200 and "no-store" in response.headers["cache-control"]
    assert len(db.reads) == 1
    assert "private" not in response.text and "west" not in response.text
    second, first, draft = response.json()["assistants"]
    assert first == {
        "id": 1, "name": "Rocks", "description": "Limestone", "owner": "author@example.org",
        "organization": "east", "published": True, "group_id": "group_1", "share_count": 1,
        "created_at": 7, "chat_count": 4, "message_count": 5, "unique_users": 3, "last_activity": 104,
    }
    assert second["id"] == 2 and second["chat_count"] == 1 and second["message_count"] == 2
    assert second["published"] is False
    assert draft["chat_count"] == draft["unique_users"] == draft["message_count"] == 0
    assert draft["last_activity"] is None


def test_only_system_admin_may_select_another_org_or_every_org(api, db):
    client, auth = api
    assert client.get(ROUTE + "?org=west").status_code == 403
    assert client.get(ROUTE + "?all_organizations=true").status_code == 403
    auth.is_org_admin = False
    assert client.get(ROUTE).status_code == 403
    assert db.reads == []
    auth.is_system_admin = True
    assert [a["id"] for a in client.get(ROUTE).json()["assistants"]] == [5]
    assert client.get(ROUTE + "?org=missing").status_code == 404
    assert client.get(ROUTE + "?org=east&all_organizations=true").status_code == 422
    west, = client.get(ROUTE + "?org=west").json()["assistants"]
    assert west["id"] == 3 and west["message_count"] == 4 and west["unique_users"] == 1
    rows = client.get(ROUTE + "?all_organizations=true").json()["assistants"]
    assert [a["id"] for a in rows] == [2, 1, 3, 5, 4]
    assert rows[2] == west and len(db.reads) == 3


def test_missing_scope_does_not_mean_global(api, db):
    client, auth = api
    auth.organization = {}
    assert client.get(ROUTE).status_code == 403
    with pytest.raises(ValueError):
        assistant_usage(db, None)
    with pytest.raises(ValueError):
        assistant_usage(db, 2, all_organizations=True)
    assert db.reads == []


@pytest.mark.parametrize("old", ["broken", '{"history":{"messages":"not a map"}}'])
def test_unreadable_history_is_unknown_not_zero(api, db, old):
    with closing(db.get_connection()) as c:
        c.execute(f"UPDATE {db.table_prefix}lamb_chats SET chat=? WHERE id='i1'", (old,))
        c.commit()
    second, first, draft = api[0].get(ROUTE).json()["assistants"]
    assert first["message_count"] is None and first["chat_count"] == 4
    assert second["message_count"] == 2 and draft["message_count"] == 0


def test_profile_aggregates_only_for_admin_and_current_target_org(api, db):
    client, auth = api
    response = client.get(DETAIL)
    assert response.status_code == 200, response.text
    rows = response.json()["owned"]["assistants"]["items"]
    assert rows[0] == {"id": 1, "chat_count": 4, "message_count": 5, "unique_users": 3, "last_activity": 104}
    assert rows[1]["message_count"] == 0
    assert len(db.reads) == 1 and "author@example.org" in db.reads[0]
    auth.organization = {"id": 3}
    assert client.get(DETAIL).status_code == 403
    auth.is_org_admin = False
    auth.user = {"id": 8}
    assert client.get(DETAIL).json()["owned"]["assistants"]["items"] == [{"id": 1}, {"id": 4}]
    assert len(db.reads) == 1


def test_read_failure_is_not_an_empty_organization(api, db):
    db.get_connection = lambda: None
    assert api[0].get(ROUTE).status_code == 503
    rows = api[0].get(DETAIL).json()["owned"]["assistants"]["items"]
    assert rows == [{"id": 1}, {"id": 4}]


def test_large_scope_still_uses_one_read(db):
    p = db.table_prefix
    with closing(db.get_connection()) as c:
        c.executemany(f"""INSERT INTO {p}assistants(id,organization_id,name,description,owner,created_at)
                       VALUES (?,2,?,NULL,'other@example.org',1)""",
                      ((i, f"s{i}") for i in range(10, 1010)))
        c.executemany(f"INSERT INTO {p}lamb_chats VALUES (?,?,7,123,?)",
                      ((f"i{i}", i, history(i % 5)) for i in range(10, 1010)))
        c.commit()
    db.reads.clear()
    rows = assistant_usage(db, 2)
    assert len(db.reads) == 1
    assert len(rows) == 1003
    assert sum(row["chat_count"] for row in rows) == 1005
    assert sum(row["message_count"] for row in rows) == 2007
    assert sum(row["unique_users"] for row in rows) == 1004


def test_profile_scope_checked_again_after_read(api, db):
    old = db.get_user_profile
    db.get_user_profile = lambda uid: {**old(uid), "organization": {"id": 3}}
    assert api[0].get(DETAIL).status_code == 403
    assert db.reads == []
