"""A teacher's import through Creator's own routes, with the real store and a real converter process."""
import asyncio
import io
import zipfile

import pytest

from lamb.library import settings
from lamb.library.tasks import worker
from tests.test_admin_keys import place  # noqa: F401

TEXT = "# Lliçó 3\n\nEl circuit RC es carrega en cinc constants de temps."


@pytest.fixture
def people(place, monkeypatch):  # noqa: F811
    monkeypatch.setattr(settings, "ENABLED", True)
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
