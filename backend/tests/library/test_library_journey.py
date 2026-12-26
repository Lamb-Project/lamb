"""A teacher's import through Creator's own routes, with the real store and a real converter process."""
import asyncio
import io
import zipfile
from pathlib import Path

import pytest

from lamb.library import settings
from lamb.library.tasks import worker
from tests.test_admin_keys import place  # noqa: F401

TEXT = "# Lliçó 3\n\nEl circuit RC es carrega en cinc constants de temps."


@pytest.fixture
def people(place, monkeypatch):  # noqa: F811
    monkeypatch.setenv("LAMB_LIBRARY_IMPORTS_PER_USER_MINUTE", "1000")
    db, client = place["db"], place["client"]
    tag = place["slug"]
    email = f"colleague-{tag}-{id(monkeypatch)}@example.invalid"
    db.create_creator_user(user_email=email, user_name="Colleague", password="a-password-0123456789",
                           organization_id=place["orgs"]["home"])
    colleague = db.get_creator_user_by_email(email)
    db.assign_organization_role(place["orgs"]["home"], colleague["id"], "member")
    from lamb import auth as lamb_auth
    headers = {name: place["people"][name][1] for name in ("member", "stranger")}
    headers["colleague"] = {"Authorization": "Bearer " + lamb_auth.create_token(
        {"sub": str(colleague["id"]), "email": email, "role": "user"})}

    def call(who, method, path, **options):
        return client.request(method, path, headers=headers[who], **options)
    return call


def convert_waiting():
    async def run():
        for job in worker._pending():
            await worker._process_job_async(job)
    asyncio.run(run())


def imported(call, name="Física"):
    made = call("member", "POST", "/creator/libraries", json={"name": name})
    assert made.status_code == 200, made.text
    library = made.json()["id"]
    sent = call("member", "POST", f"/creator/libraries/{library}/upload", data={"title": "Lliçó 3"},
                files={"file": ("lliçó 3.md", TEXT.encode(), "text/markdown")})
    assert sent.status_code == 200, sent.text
    item = sent.json()["item_id"]
    base = f"/creator/libraries/{library}/items/{item}"
    assert call("member", "GET", base + "/status").json()["status"] == "pending"
    convert_waiting()
    assert call("member", "GET", base + "/status").json()["status"] == "ready"
    return library, item, base


def test_private_import_stays_private_until_shared_and_after(people):
    library, item, base = imported(people)
    detail = people("member", "GET", base).json()
    links = detail["metadata"]["permalinks"]
    page = people("member", "GET", links["full_markdown"])
    assert page.status_code == 200 and page.text == TEXT
    original = people("member", "GET", links["original"])
    assert original.content == TEXT.encode()
    assert original.headers["content-disposition"].startswith("attachment")
    assert original.headers["x-content-type-options"] == "nosniff"

    private = [f"/creator/libraries/{library}", base, base + "/status", f"/creator/libraries/{library}/export",
               links["full_markdown"], links["original"]]

    def seen(who):
        return {people(who, "GET", path).status_code for path in private}

    assert seen("colleague") == seen("stranger") == {404}
    share = f"/creator/libraries/{library}/share"
    assert people("member", "PUT", share, json={"is_shared": True}).status_code == 200
    assert seen("colleague") == {200} and seen("stranger") == {404}
    assert people("colleague", "DELETE", base).status_code == 403
    assert people("member", "PUT", share, json={"is_shared": False}).status_code == 200
    assert seen("colleague") == {404} and seen("member") == {200}


def test_export_and_restore_keep_the_text_and_the_original(people):
    library, _, _ = imported(people, "Química")
    archive = people("member", "GET", f"/creator/libraries/{library}/export")
    assert archive.headers["content-type"] == "application/zip"
    assert archive.headers["content-disposition"].endswith("filename*=UTF-8''Qu%C3%ADmica.zip")
    names = zipfile.ZipFile(io.BytesIO(archive.content)).namelist()
    assert any(name.endswith("/original/lliçó 3.md") for name in names)
    taken = people("member", "POST", "/creator/libraries/import",
                   files={"file": ("quimica.zip", archive.content, "application/zip")})
    assert taken.status_code == 409, "the name is in use"
    assert people("member", "DELETE", f"/creator/libraries/{library}").status_code == 200
    restored = people("member", "POST", "/creator/libraries/import",
                      files={"file": ("quimica.zip", archive.content, "application/zip")})
    assert restored.status_code == 200, restored.text
    copy = restored.json()["library_id"]
    [entry] = people("member", "GET", f"/creator/libraries/{copy}/items").json()["items"]
    links = people("member", "GET", f"/creator/libraries/{copy}/items/{entry['id']}").json()["metadata"]["permalinks"]
    assert people("member", "GET", links["full_markdown"]).text == TEXT
    assert people("member", "GET", links["original"]).content == TEXT.encode()


def test_deleting_the_item_removes_its_files_and_links(people):
    library, item, base = imported(people, "Biologia")
    link = people("member", "GET", base).json()["metadata"]["permalinks"]["full_markdown"]
    [folder] = settings.CONTENT_DIR.glob(f"*/{library}/{item}")
    assert people("member", "DELETE", base).status_code == 200
    assert not folder.exists()
    assert people("member", "GET", link).status_code == 404 == people("member", "GET", base).status_code


def test_storage_failure_is_an_answer_the_interface_can_show(people, monkeypatch):
    library, _, base = imported(people, "Història")
    from lamb.library import operations

    def broken():
        raise RuntimeError("Database not initialized: /data/private")

    monkeypatch.setattr(operations, "get_session_direct", broken)
    for path in (f"/creator/libraries/{library}", base):
        response = people("member", "GET", path)
        assert response.status_code == 503 and "/data/private" not in response.text


def send(call, library, *, who="member", text=TEXT, name="lliçó 3.md", title="Another title", plugin="simple_import"):
    sent = call(who, "POST", f"/creator/libraries/{library}/upload", data={"title": title, "plugin_name": plugin},
                files={"file": (name, text.encode(), "text/markdown")})
    assert sent.status_code == 200, sent.text
    return sent.json()


def stored(library):
    return [path for path in settings.CONTENT_DIR.glob(f"*/{library}/*/original/*")], list(settings.UPLOAD_DIR.iterdir())


def test_the_same_file_again_returns_its_item_without_another_copy(people):
    library, item, base = imported(people, "Repeated")
    before = stored(library)
    again = send(people, library, name="copy.md")
    assert again["item_id"] == item and again["already_present"] and again["status"] == "ready"
    assert again["title"] == "Lliçó 3" and stored(library) == before and not worker._pending()
    corrected = send(people, library, text=TEXT + " Corregit.")
    assert corrected["item_id"] != item and not corrected["already_present"]
    waiting = send(people, library, text=TEXT + " Corregit.")
    assert waiting["item_id"] == corrected["item_id"] and waiting["job_id"] == corrected["job_id"]
    assert waiting["already_present"] and waiting["status"] == "processing"
    convert_waiting()
    assert people("member", "GET", f"/creator/libraries/{library}/items").json()["total"] == 2
    # A deleted document can come back, and another library keeps its own.
    assert people("member", "DELETE", base).status_code in (200, 202)
    assert send(people, library)["item_id"] != item
    other = people("member", "POST", "/creator/libraries", json={"name": "Repeated elsewhere"}).json()["id"]
    assert not send(people, other)["already_present"]
    convert_waiting()


def test_two_simultaneous_uploads_make_one_item(people):
    from concurrent.futures import ThreadPoolExecutor
    library = people("member", "POST", "/creator/libraries", json={"name": "Impatient"}).json()["id"]
    with ThreadPoolExecutor(4) as pool:
        sent = list(pool.map(lambda _: send(people, library), range(4)))
    assert len({one["item_id"] for one in sent}) == 1
    assert sorted(one["already_present"] for one in sent) == [False, True, True, True]
    convert_waiting()
    assert len(stored(library)[0]) == 1


def test_uploading_a_failed_document_again_retries_the_same_item(people, monkeypatch):
    library = people("member", "POST", "/creator/libraries", json={"name": "Second try"}).json()["id"]
    run = worker._run_plugin

    async def broken(*_):
        raise RuntimeError("synthetic")

    monkeypatch.setattr(worker, "_run_plugin", broken)
    first = send(people, library, title="First title")
    convert_waiting()
    base = f"/creator/libraries/{library}/items/{first['item_id']}"
    assert people("member", "GET", base).json()["status"] == "failed"
    monkeypatch.setattr(worker, "_run_plugin", run)
    second = send(people, library)
    assert second["item_id"] == first["item_id"] and second["job_id"] != first["job_id"]
    assert not second["already_present"] and second["retried"] and second["title"] == "First title"
    convert_waiting()
    detail = people("member", "GET", base).json()
    assert detail["status"] == "ready" and not detail["error_message"]
    assert people("member", "GET", detail["metadata"]["permalinks"]["full_markdown"]).text == TEXT


def test_files_left_by_a_crash_do_not_block_the_document(people):
    from lamb.library.database.connection import get_session_direct
    from lamb.library.database.models import ContentItem, ImportJob
    library = people("member", "POST", "/creator/libraries", json={"name": "Power cut"}).json()["id"]
    sent = send(people, library)
    # LAMB stopped after it moved the files into place and before it recorded them.
    with get_session_direct() as db:
        folder = Path(db.get(ContentItem, sent["item_id"]).base_path)
        db.get(ImportJob, sent["job_id"]).status = "processing"
        db.commit()
    (folder / "content").mkdir(parents=True)
    (folder / "content/unrecorded.md").write_text("half")
    worker.recover_stale_jobs()
    convert_waiting()
    detail = people("member", "GET", f"/creator/libraries/{library}/items/{sent['item_id']}").json()
    assert detail["status"] == "ready", detail["error_message"]
    assert not (folder / "content/unrecorded.md").exists() and (folder / "content/full.md").read_text() == TEXT


def test_the_first_upload_is_not_recorded_as_a_retry(people, place, monkeypatch):  # noqa: F811
    """A colleague's identical file can reach the catalogue while the first upload is still answering."""
    from creator_interface import library_router
    library = people("member", "POST", "/creator/libraries", json={"name": "At once"}).json()["id"]
    imported_file, recorded = library_router._client.import_file, []

    async def overtaken(**options):
        result = await imported_file(**options)
        place["db"].register_library_item(result["item_id"], library, place["orgs"]["home"], "Lliçó 3", "file",
                                          "simple_import", options["creator_user"]["id"])
        return result

    monkeypatch.setattr(library_router._client, "import_file", overtaken)
    monkeypatch.setattr(library_router, "_audit", lambda auth, action, *_: recorded.append(action))
    assert not send(people, library)["retried"]
    assert recorded == []
    convert_waiting()


def test_no_address_leaves_the_folder_of_the_document(people):
    library, item, base = imported(people, "Fences")
    organization = people("member", "GET", base).json()["metadata"]["permalinks"]["full_markdown"].split("/")[2]
    for path in ("original/%2e%2e/metadata.json", "content/pages/%2e%2e/%2e%2e/metadata.json",
                 "content/images/..%2f..%2fmetadata.json", "original/..%2F..%2F..%2F..%2Flibrary-manager.db"):
        response = people("member", "GET", f"/docs/{organization}/{library}/{item}/{path}")
        assert response.status_code in (400, 404), (path, response.status_code)


def test_an_item_from_before_the_digest_is_recognised(people):
    from lamb.library.database.connection import get_session_direct
    from lamb.library.database.models import ContentItem
    library, item, _ = imported(people, "Older")
    with get_session_direct() as db:
        db.get(ContentItem, item).content_sha256 = None
        db.commit()
    assert send(people, library)["item_id"] == item
    with get_session_direct() as db:
        assert len(db.get(ContentItem, item).content_sha256) == 64


def test_a_team_library_opens_for_members_and_closes_at_once_for_a_removed_one(people, place):  # noqa: F811
    from uuid import uuid4

    from lamb.teams import service as teams, workspace
    db, client = place["db"], place["client"]
    teams.set_enabled(db, place["orgs"]["home"], True)
    owner, member = (teams.lms_actor("training.example", uuid4().hex, "Teacher", user_id=user) for user in (
        place["people"]["orgadmin"][0]["id"], place["people"]["member"][0]["id"]))
    team = teams.create(db, owner, "Laboratory")["team_id"]
    joined = teams.join(db, member, teams.invite(db, owner, team))

    def enter(actor):
        token = workspace.open_workspace(db, actor, team, until=teams.now() + 600)["token"]
        return lambda method, path, **options: client.request(
            method, path, headers={"Authorization": f"Bearer {token}"}, **options)

    as_owner, as_member = enter(owner), enter(member)
    made = as_owner("POST", "/creator/libraries", json={"name": "Shared practice"})
    assert made.status_code == 200, made.text
    library = made.json()["id"]
    item = send(lambda _who, *args, **options: as_member(*args, **options), library)["item_id"]
    convert_waiting()
    base = f"/creator/libraries/{library}"
    links = as_owner("GET", f"{base}/items/{item}").json()["metadata"]["permalinks"]
    paths = [base, f"{base}/items/{item}", links["full_markdown"], links["original"], f"{base}/export"]
    assert [as_member("GET", path).status_code for path in paths] == [200] * 5
    # Outside the Team, the same person and a colleague do not see it.
    for who in ("member", "colleague", "stranger"):
        assert {people(who, "GET", path).status_code for path in paths} == {404}, who
    teams.remove(db, owner, team, joined["member_id"])
    assert {as_member("GET", path).status_code for path in paths} == {401}
    assert as_owner("GET", links["full_markdown"]).text == TEXT
