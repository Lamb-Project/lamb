"""A private or shared grading rubric can be larger than LEGATUS's tool preview."""
import copy
from contextlib import closing
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest

from lamb.aac.liteshell.shell import LiteShell, ShellResult
from lamb.aac.result_authority import authority
from lamb.aac.result_reader import read_result
from lamb.aac.result_store import ResultStore
from lamb.evaluaitor.rubric_database import RubricDatabaseManager
from tests.test_admin_keys import place


@pytest.fixture
def lesson(tmp_path, monkeypatch):
    monkeypatch.setenv("LAMB_DB_PATH", str(tmp_path.resolve()))
    user = {"email": "teacher@example.invalid", "id": 42}
    auth = SimpleNamespace(user=user, organization={"id": 5, "config": {}})
    shell = LiteShell("", "fixture", user["email"], 5, user_id=42)
    row = {"id": 12, "rubric_id": str(uuid4()), "organization_id": 5, "owner_email": user["email"],
           "is_public": 0, "title": "Measurements",
           "rubric_data": {"rubricId": str(uuid4()), "criteria": [
               {"description": "First " * 2200}, {"description": "Identify the units."}]}}
    with patch("lamb.aac.brief.role_axes", return_value={"layers": ["creator"]}):
        yield auth, shell, row


def save(shell, row):
    got = shell.model_result("lamb rubric get " + row["rubric_id"], ShellResult(True, data=row).to_dict())
    meta = got["context_result"]
    assert meta["truncated"] and meta["stored"] and "Identify the units." not in json.dumps(got)
    return meta["result_id"]


def last(auth, handle):
    return read_result(auth, handle, "/data/rubric_data/criteria/1/description")["text"]


@pytest.mark.parametrize("access", ["mine", "shared"])
def test_open_last_row_after_original_version_was_edited(lesson, access):
    auth, shell, row = lesson
    if access == "shared":
        row.update(owner_email="owner@example.invalid", is_public=1)
    handle = save(shell, row)
    current = copy.deepcopy(row)
    current["rubric_data"]["criteria"][1]["description"] = "New description"
    with patch.object(RubricDatabaseManager, "get_rubric_by_id", return_value=current) as look:
        assert last(auth, handle) == "Identify the units."
        assert [x.args for x in look.call_args_list] == [(row["rubric_id"], auth.user["email"])] * 2
    stored = ResultStore(5, 42).read(handle)
    assert stored["origin"]["authority"]["resources"] == [{"kind": "rubric", "id": row["rubric_id"]}]
    assert row["rubric_data"]["rubricId"] != row["rubric_id"]


@pytest.mark.parametrize("reason", ["deleted", "unshared", "role", "other_org", "changed_owner", "after_page"])
def test_recheck_current_access_on_every_page(lesson, reason):
    auth, shell, row = lesson
    row.update(owner_email="owner@example.invalid", is_public=1)
    handle = save(shell, row)
    current = copy.deepcopy(row)
    if reason == "unshared":
        current["is_public"] = 0
    elif reason == "role":
        auth.team, auth.is_host_creator = {}, False
    elif reason == "other_org":
        current["organization_id"] += 1
    elif reason == "changed_owner":
        current["owner_email"] = "someone@example.invalid"
    elif reason == "deleted":
        current = None
    second = None if reason == "after_page" else current
    with patch.object(RubricDatabaseManager, "get_rubric_by_id", side_effect=[current, second]):
        with pytest.raises(PermissionError):
            last(auth, handle)


@pytest.mark.parametrize("source", ["missing", "different", "embedded_id", "title", "write", "list", "failure"])
def test_only_successful_reads_by_matching_storage_identifier_have_a_receipt(lesson, source):
    _, _, row = lesson
    arg = {"missing": "", "different": str(uuid4()), "embedded_id": row["rubric_data"]["rubricId"],
           "title": row["title"]}.get(source, row["rubric_id"])
    command = {"write": "rubric.update", "list": "rubric.list"}.get(source, "rubric.get")
    payload = {"success": source != "failure", "data": row}
    assert authority(command, [arg] if arg else [], payload) is None


@pytest.mark.parametrize("role", ["member", "orgadmin"])
def test_open_a_saved_rubric_through_creator(place, role):
    db, client = place["db"], place["client"]
    org = place["orgs"]["home"]
    who, headers = place["people"][role]
    teacher = place["people"]["member"][0]
    table = db.table_prefix + "rubrics"
    payload = {"title": "Measuring height", "rubricId": str(uuid4()), "criteria": [
        {"description": "First " * 2200}, {"description": "Identify the units."}]}
    row = RubricDatabaseManager().create_rubric(payload, teacher["email"], org, is_public=True)
    identity = row["rubric_id"]
    assert identity != payload["rubricId"]
    try:
        detail = client.get("/creator/rubrics/" + identity, headers=headers)
        assert detail.status_code == 200
        shell = LiteShell("", "fixture", who["email"], org, user_id=who["id"])
        handle = save(shell, detail.json())
        route = "/creator/aac/results/" + handle
        params = {"path": "/data/rubric_data/criteria/1/description"}
        page = client.get(route, params=params, headers=headers)
        assert page.status_code == 200 and page.json()["text"] == "Identify the units."
        with closing(db.get_connection()) as c, c:
            c.execute(f"UPDATE {table} SET is_public=0 WHERE rubric_id=?", (identity,))
        after = client.get(route, params=params, headers=headers)
        assert after.status_code == (200 if role == "member" else 404)
    finally:
        with closing(db.get_connection()) as c, c:
            c.execute(f"DELETE FROM {table} WHERE rubric_id=?", (identity,))


@pytest.mark.asyncio
@pytest.mark.parametrize("lookup,code,hint", [("Measuring height", 404, True), (str(uuid4()), 404, False),
                                             ("Height", 503, False)])
async def test_failed_title_lookup_offers_a_search_without_guessing(lesson, lookup, code, hint):
    from lamb.aac.liteshell.http_client import APIResponseError

    _, shell, _ = lesson
    shell._http_client = SimpleNamespace(get=AsyncMock(side_effect=APIResponseError(code, "Unavailable")))
    seen = await shell.execute(f'lamb rubric get "{lookup}"')
    assert not seen.success
    assert ("rubric list --search" in seen.error) is hint
    assert ("rubric_id" in seen.error) is hint
    assert "Unavailable" in seen.error and str(code) in seen.error
    shell._http_client.get.assert_awaited_once_with(f"/creator/rubrics/{lookup}")
