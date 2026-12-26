"""Exercise the administrator's real migration routes on the installed SQLite schema."""
from contextlib import closing
from uuid import uuid4

import pytest

from tests.test_admin_keys import assistant, place


def post(place, source, target, *, validate=False, caller="system", **options):
    action = "migration/validate" if validate else "migrate"
    return place["client"].post(
        f"/creator/admin/organizations/{source}/{action}",
        headers=place["people"][caller][1] if caller else {},
        json={"target_organization_slug": target, **options},
    )


def pair(place):
    db = place["db"]
    src, dst = "from-" + uuid4().hex[:8], "to-" + uuid4().hex[:8]
    a, b = [db.create_organization(s, s, config={"features": {}}) for s in (src, dst)]
    assert a and b and a != b
    return src, dst, a, b


def creator(db, org, role="member"):
    address = f"transfer-{uuid4().hex[:8]}@example.invalid"
    db.create_creator_user(user_email=address, user_name=role, password="transfer-password-012", organization_id=org)
    user = db.get_creator_user_by_email(address)
    assert db.assign_organization_role(org, user["id"], role)
    return user["id"], address


def rows(db, sql, *params):
    with closing(db.get_connection()) as conn, conn:
        return conn.execute(sql.format(p=db.table_prefix), params).fetchall()


def template(db, org, address, name):
    key = db.create_prompt_template({"organization_id": org, "owner_email": address, "name": name,
                                     "prompt_template": "Try {user_input}", "is_shared": True})
    assert key
    return key


@pytest.mark.parametrize("preserve", [True, False])
def test_move_all_six_resources_and_keep_sign_in_shares_and_publication(place, preserve):
    db = place["db"]
    src, dst, a, b = pair(place)
    owner, address = creator(db, a, "admin")
    member, email = creator(db, a)
    aid = assistant(db, a, address, "Seminar", True)
    publication = db.get_publication_by_assistant_id(aid)
    assert publication and db.share_assistant(aid, member, owner)
    other = assistant(db, b, "different@example.invalid", "Seminar", False)
    tid = template(db, a, address, "Thesis")
    kb = uuid4().hex
    assert db.register_kb(kb, "Books", owner, a)
    rows(db, "INSERT INTO {p}usage_logs(organization_id,user_id,assistant_id,usage_data,created_at) "
             "VALUES(?,?,?,?,1)", a, owner, aid, "{}")
    plan = post(place, src, dst, validate=True)
    assert plan.status_code == 200 and plan.json()["can_migrate"], plan.text
    data = plan.json()
    assert data["conflicts"] == {"assistants": [], "templates": []}
    sizes = dict(users=2, assistants=1, templates=1, kbs=1, usage_logs=1)
    assert all(data["resources"][k] == v for k, v in sizes.items())
    assert db.get_creator_user_by_email(address)["organization_id"] == a
    moved = post(place, src, dst, preserve_admin_roles=preserve)
    assert moved.status_code == 200 and moved.json()["success"], moved.text
    assert all(moved.json()["resources_migrated"][k] == v for k, v in dict(sizes, roles=2).items())
    assert db.get_publication_by_assistant_id(aid) == publication
    assert db.is_assistant_shared_with_user(aid, member)
    assert rows(db, "SELECT id, organization_id, name FROM {p}assistants WHERE id IN (?,?) ORDER BY id", aid, other) == [
        (aid, b, "Seminar"), (other, b, "Seminar")]
    assert rows(db, "SELECT organization_id, is_shared FROM {p}prompt_templates WHERE id=?", tid) == [(b, 1)]
    assert rows(db, "SELECT organization_id, owner_user_id FROM {p}kb_registry WHERE kb_id=?", kb) == [(b, owner)]
    assert rows(db, "SELECT organization_id, user_id FROM {p}usage_logs WHERE assistant_id=?", aid) == [(b, owner)]
    for uid, who, role in [(owner, address, "admin" if preserve else "member"), (member, email, "member")]:
        signed = place["client"].post("/creator/login", data={"email": who, "password": "transfer-password-012"})
        assert signed.status_code == 200 and signed.json()["success"]
        assert db.get_creator_user_by_email(who)["organization_id"] == b
        assert db.get_user_organization_role(uid, b) == role
    assert db.get_organization_by_slug(src)
    assert rows(db, "SELECT role FROM {p}organization_roles WHERE organization_id=?", a) == []


@pytest.mark.parametrize("action", ["rename", "skip", "fail"])
def test_name_clashes_under_the_same_owner(place, action):
    db = place["db"]
    src, dst, a, b = pair(place)
    uid, address = creator(db, a)
    aid, existing = [assistant(db, org, address, "Lab", False) for org in (a, b)]
    tid, original = [template(db, org, address, "Intro") for org in (a, b)]
    preview = post(place, src, dst, validate=True).json()
    assert [r["id"] for r in preview["conflicts"]["assistants"]] == [aid]
    assert [r["id"] for r in preview["conflicts"]["templates"]] == [tid]
    result = post(place, src, dst, conflict_strategy=action)
    if action == "fail":
        assert db.get_creator_user_by_email(address)["organization_id"] == a
        assert db.get_user_organization_role(uid, a) == "member"
        assert not rows(db, "SELECT role FROM {p}organization_roles WHERE organization_id=?", b)
        assert result.status_code == 409, result.text
    else:
        assert result.status_code == 200 and result.json()["success"], result.text
        assert db.get_creator_user_by_email(address)["organization_id"] == b
        for key in ["assistants", "templates"]:
            assert result.json()["conflicts_resolved"][key + "_renamed"] == int(action == "rename")
            assert result.json()["resources_migrated"][key] == int(action == "rename")
        if action == "skip":
            assert result.json()["warnings"]
    for table, moved, old, name in [("assistants", aid, existing, "Lab"), ("prompt_templates", tid, original, "Intro")]:
        sql = "SELECT organization_id,name FROM {p}" + table + " WHERE id=?"
        assert rows(db, sql, old) == [(b, name)]
        assert rows(db, sql, moved) == ([(b, src + "_" + name)] if action == "rename" else [(a, name)])


@pytest.mark.parametrize("validate", [True, False])
def test_reject_bad_endpoints_and_non_system_operators(place, validate):
    db = place["db"]
    src, dst, a, _ = pair(place)
    root = rows(db, "SELECT slug FROM {p}organizations WHERE is_system=1")[0][0]
    for caller in [None, "member", "orgadmin"]:
        assert post(place, src, dst, caller=caller, validate=validate).status_code in (401, 403)
    assert post(place, root, dst, validate=validate).status_code == 400
    assert post(place, src, "absent-" + dst, validate=validate).status_code == 404
    assert post(place, "absent-" + src, dst, validate=validate).status_code == 404
    same = post(place, src, src, validate=validate)
    assert same.status_code == 400 or (validate and not same.json()["can_migrate"])
    assert db.get_organization_by_slug(src)["id"] == a


def test_empty_source_can_be_retired(place):
    db = place["db"]
    src, dst, _, b = pair(place)
    result = post(place, src, dst, delete_source=True)
    assert result.status_code == 200 and result.json()["success"], result.text
    assert not db.get_organization_by_slug(src) and db.get_organization_by_slug(dst)["id"] == b


def test_skipped_items_must_never_be_destroyed_by_optional_cleanup(place):
    db = place["db"]
    src, dst, a, b = pair(place)
    _, address = creator(db, a)
    originals = [assistant(db, org, address, "Lab", False) for org in (a, b)]
    templates = [template(db, org, address, "Intro") for org in (a, b)]
    result = post(place, src, dst, conflict_strategy="skip", delete_source=True)
    for table, ids in [("assistants", originals), ("prompt_templates", templates)]:
        assert rows(db, "SELECT id,organization_id FROM {p}" + table + " WHERE id IN (?,?) ORDER BY id", *ids) == [
            (ids[0], a), (ids[1], b)]
    assert db.get_organization_by_slug(src)
    assert result.status_code == 409 or (result.status_code == 200 and result.json()["warnings"])


def test_late_write_error_rolls_back_users_roles_and_all_resources(place):
    db = place["db"]
    src, dst, a, b = pair(place)
    uid, address = creator(db, a, "admin")
    aid = assistant(db, a, address, "Initial", False)
    tid = template(db, a, address, "Intro")
    kb = uuid4().hex
    assert db.register_kb(kb, "History", uid, a)
    rows(db, f"CREATE TRIGGER abort_transfer_{a} BEFORE UPDATE ON {{p}}kb_registry "
             f"WHEN OLD.organization_id={a} BEGIN SELECT RAISE(ABORT, 'synthetic write failure'); END")
    try:
        result = post(place, src, dst, delete_source=True)
    finally:
        rows(db, f"DROP TRIGGER abort_transfer_{a}")
    assert result.status_code == 500
    assert db.get_creator_user_by_email(address)["organization_id"] == a
    assert db.get_user_organization_role(uid, a) == "admin"
    assert not rows(db, "SELECT role FROM {p}organization_roles WHERE organization_id=?", b)
    for table, key, value in [("assistants", "id", aid), ("prompt_templates", "id", tid), ("kb_registry", "kb_id", kb)]:
        assert rows(db, f"SELECT organization_id FROM {{p}}{table} WHERE {key}=?", value) == [(a,)]
    assert "synthetic write failure" not in result.text

@pytest.mark.parametrize("options", [
    {"conflict_strategy": "invalid"}, {"delete_source": "yes"}, {"preserve_admin_roles": 1},
])
def test_bad_options_never_move_anything(place, options):
    db = place["db"]
    src, dst, a, _ = pair(place)
    aid = assistant(db, a, "owner@example.invalid", "Draft", False)
    assert post(place, src, dst, **options).status_code == 422
    assert rows(db, "SELECT organization_id FROM {p}assistants WHERE id=?", aid) == [(a,)]


def test_removing_an_organization_is_part_of_the_same_transaction(place):
    db = place["db"]
    src, dst, a, _ = pair(place)
    aid = assistant(db, a, "owner@example.invalid", "Draft", False)
    rows(db, f"CREATE TRIGGER reject_cleanup_{a} BEFORE DELETE ON {{p}}organizations "
             f"WHEN OLD.id={a} BEGIN SELECT RAISE(ABORT, 'retirement failure'); END")
    try:
        result = post(place, src, dst, delete_source=True)
    finally:
        rows(db, f"DROP TRIGGER reject_cleanup_{a}")
    assert rows(db, "SELECT organization_id FROM {p}assistants WHERE id=?", aid) == [(a,)]
    assert result.status_code == 500 and "retirement failure" not in result.text


def test_cannot_delete_the_same_organization_and_lose_all_resources(place):
    db = place["db"]
    src, _, a, _ = pair(place)
    aid = assistant(db, a, "owner@example.invalid", "Draft", False)
    result = post(place, src, src, delete_source=True)
    assert rows(db, "SELECT organization_id,name FROM {p}assistants WHERE id=?", aid) == [(a, "Draft")]
    assert result.status_code == 400


@pytest.mark.parametrize("table,columns,values", [
    ("rubrics", "rubric_id,owner_email,title,rubric_data,created_at,updated_at",
     ("staff@example.invalid", "Assessment", "{}", 1, 1)),
    ("lti_activities", "resource_link_id,owi_group_id,owi_group_name,owner_email,configured_by_email,created_at,updated_at",
     ("group", "Group", "staff@example.invalid", "staff@example.invalid", 1, 1)),
    ("collections", "id,owner,collection_name,created_at,updated_at", ("staff@example.invalid", "Topics", 1, 1)),
])
def test_unmoved_resources_survive_even_if_added_after_preview(place, table, columns, values):
    db = place["db"]
    src, dst, a, _ = pair(place)
    aid = assistant(db, a, "staff@example.invalid", "Draft", False)
    plan = post(place, src, dst, validate=True).json()
    assert plan["can_migrate"]
    params = (a, uuid4().hex) + values
    rows(db, f"INSERT INTO {{p}}{table}(organization_id,{columns}) VALUES ({','.join('?' for _ in params)})", *params)
    result = post(place, src, dst, delete_source=True)
    assert rows(db, f"SELECT COUNT(*) FROM {{p}}{table} WHERE organization_id=?", a) == [(1,)]
    assert result.status_code == 409, result.text
    assert rows(db, "SELECT organization_id FROM {p}assistants WHERE id=?", aid) == [(a,)]
    assert post(place, src, dst, validate=True).json()["retained_resources"][table] == 1


def test_old_publication_limits_do_not_keep_an_empty_organization(place):
    db = place["db"]
    src, dst, a, _ = pair(place)
    user, _ = creator(db, a)
    for limited in (None, user):
        rows(db, "INSERT INTO {p}publication_limits VALUES (?,?,3)", a, limited)
    assert post(place, src, dst, validate=True).json()["retained_resources"] == {}
    result = post(place, src, dst, delete_source=True)
    assert result.status_code == 200, result.text
    assert rows(db, "SELECT COUNT(*) FROM {p}publication_limits WHERE organization_id=?", a) == [(0,)]


def test_conflicting_prefix_never_overwrites_or_renames_nonconflicting_items(place):
    db = place["db"]
    src, dst, a, b = pair(place)
    _, email = creator(db, a)
    for org, name in [(a, "Lab"), (b, "Lab"), (b, src + "_Lab"), (a, src + "_Lab_2")]:
        assert assistant(db, org, email, name, False)
        template(db, org, email, name)
    result = post(place, src, dst, delete_source=True)
    assert result.status_code == 200 and result.json()["success"], result.text
    assert not db.get_organization_by_slug(src)
    for table in ("assistants", "prompt_templates"):
        assert [x[0] for x in rows(db, f"SELECT name FROM {{p}}{table} WHERE organization_id=? ORDER BY id", b)] == [
            src + "_Lab_3", "Lab", src + "_Lab", src + "_Lab_2"]


def test_preserve_target_memberships_even_when_incoming_roles_differ(place):
    db = place["db"]
    src, dst, a, b = pair(place)
    uid, _ = creator(db, a)
    assert db.assign_organization_role(b, uid, "admin")
    result = post(place, src, dst)
    assert result.status_code == 200 and result.json()["success"]
    assert db.get_user_organization_role(uid, b) == "admin"
    assert db.get_user_organization_role(uid, a) is None

def test_lms_account_cannot_be_separated_from_its_organization(place):
    db = place["db"]
    src, dst, a, _ = pair(place)
    k = uuid4().hex
    uid = db.create_lti_creator_user(a, k, f"account-{k}@example.invalid", "Teacher")
    assert uid
    preview = post(place, src, dst, validate=True).json()
    assert not preview["can_migrate"] and preview["blocking_resources"] == {"lti_creator_accounts": 1}
    assert post(place, src, dst).status_code == 409
    assert db.get_creator_user_by_lti(a, k)["id"] == uid


def test_registration_allow_lists_stay_in_place_and_are_not_dangling(place):
    from lamb.lti13.store import Store

    db = place["db"]
    src, dst, a, b = pair(place)
    other, another, _, _ = pair(place)
    config = dict(name="Platform", issuer="https://school.example", client_id=uuid4().hex,
                  authorization_url="https://school.example/authorize", token_url="https://school.example/token",
                  jwks_url="https://school.example/jwks", deployment_ids=["deployment-1"],
                  organization_ids=[a], service_origins=["https://school.example"], enabled=True)
    store = Store(db)
    rid = store.save_registration(config)
    assert rid
    assert post(place, src, dst, validate=True).json()["retained_resources"] == {"lti13_registrations": 1}
    assert post(place, src, dst, delete_source=True).status_code == 409
    assert post(place, other, another, delete_source=True).status_code == 200
    moved = post(place, src, dst)
    assert moved.status_code == 200 and moved.json()["warnings"]
    assert store.registration(rid)["organization_ids"] == [a]
    assert db.get_organization_by_slug(src) and db.get_organization_by_slug(dst)["id"] == b


def test_a_concurrent_change_after_validation_cannot_split_owners_from_work(place, monkeypatch):
    from lamb.database_manager import LambDatabaseManager

    db = place["db"]
    src, dst, a, _ = pair(place)
    owner, address = creator(db, a)
    original = LambDatabaseManager.validate_migration

    def change_after_read(self, source, target):
        result = original(self, source, target)
        assert result["can_migrate"]
        rows(db, "INSERT INTO {p}rubrics(organization_id,rubric_id,owner_email,title,rubric_data,created_at,updated_at) "
                 "VALUES(?,?,?,?,?,1,1)", a, uuid4().hex, address, "Grading", "{}")
        return result

    monkeypatch.setattr(LambDatabaseManager, "validate_migration", change_after_read)
    assert post(place, src, dst).status_code == 409
    assert db.get_creator_user_by_email(address)["organization_id"] == a
    assert db.get_user_organization_role(owner, a) == "member"


@pytest.mark.parametrize("prefix", ["", "academy_"])
def test_new_features_and_custom_prefixes_do_not_enable_implicit_cascades(prefix):
    import sqlite3
    from lamb.organization_migration import retained_resources

    with closing(sqlite3.connect(":memory:")) as conn:
        conn.executescript(f"""
            CREATE TABLE {prefix}organizations(id INTEGER PRIMARY KEY);
            CREATE TABLE {prefix}example(organization_id INTEGER);
            CREATE TABLE addon(school INTEGER REFERENCES {prefix}organizations(id) ON DELETE CASCADE);
            INSERT INTO {prefix}organizations VALUES(1);
            INSERT INTO {prefix}example VALUES(1), (2);
            INSERT INTO addon VALUES(1), (1);
        """)
        assert retained_resources(conn.cursor(), prefix, 1) == {"example": 1, "addon": 2}


def test_incoming_names_do_not_change_publication_links(place):
    db = place["db"]
    src, dst, a, b = pair(place)
    _, email = creator(db, a)
    aid = assistant(db, a, email, "Seminar", True)
    publication = db.get_publication_by_assistant_id(aid)
    assert assistant(db, b, email, "Seminar", False)
    result = post(place, src, dst)
    assert result.status_code == 200 and result.json()["success"]
    updated = db.get_publication_by_assistant_id(aid)
    assert updated["oauth_consumer_name"] == publication["oauth_consumer_name"]
    assert rows(db, "SELECT assistant_name FROM {p}assistant_publish WHERE assistant_id=?", aid) == [(src + "_Seminar",)]


def test_a_kb_id_has_meaning_only_on_the_same_server(place, monkeypatch):
    db = place["db"]
    src, dst, a, b = pair(place)
    uid, _ = creator(db, a)
    kb = uuid4().hex
    assert db.register_kb(kb, "Seminar", uid, a)
    original = "https://kb-one.example/storage"
    other = "https://kb-two.example/storage"
    monkeypatch.setenv("LAMB_KB_SERVER", original)
    monkeypatch.setenv("LAMB_KB_SERVER_ALIASES", "http://kb:8000")
    assert db.update_organization_config(a, {"setups": {"default": {"knowledge_base": {
        "server_url": original, "api_token": "fixture-key-one"}}}})
    for url in (other, "", "https://kb-one.example/different"):
        assert db.update_organization_config(b, {
            "setups": {"default": {"knowledge_base": {"server_url": original}}},
            "kb_server": {"url": url, "api_key": "fixture-key-two"}})
        plan = post(place, src, dst, validate=True)
        assert not plan.json()["can_migrate"] and plan.json()["blocking_resources"]["kb_server_mismatch"] == 1
        assert "fixture-key" not in plan.text and original not in plan.text and other not in plan.text
        assert post(place, src, dst).status_code == 409
        assert db.get_kb_registry_entry(kb)["organization_id"] == a
    assert db.update_organization_config(b, {"kb_server": {"url": "http://kb:8000/", "api_key": "fixture-key-two"}})
    assert post(place, src, dst, validate=True).json()["can_migrate"]
    assert post(place, src, dst).status_code == 200
    assert db.get_kb_registry_entry(kb)["organization_id"] == b
