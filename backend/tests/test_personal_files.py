"""Owner-only file management and the assistant deletion guard."""
from contextlib import closing
import json
from urllib.parse import quote

from fastapi import HTTPException
import pytest

from lamb import creator_files, uploaded_files
from tests.test_admin_keys import place


@pytest.fixture
def space(place, tmp_path, monkeypatch):
    from creator_interface import main
    monkeypatch.setattr(uploaded_files, "ROOT", tmp_path)
    monkeypatch.setattr(main, "STATIC_DIR", tmp_path)
    user, headers = place["people"]["member"]
    folder = tmp_path / str(user["id"])
    images = folder / "img"
    images.mkdir(parents=True)
    (folder / "reading à 100%.md").write_text("<p>Show as text.</p>")
    (folder / "obsolete.json").write_text("{}")
    (folder / "page.html").write_text("outside the list")
    (folder / ".internal.txt").write_text("outside the list")
    (images / "drawing 1.png").write_bytes(b"synthetic-image")
    (images / "excluded.txt").write_text("outside the list")
    (folder / "camera.JPG").write_bytes(b"synthetic-image")
    (folder / "folder.txt").mkdir()
    other = tmp_path / str(place["people"]["orgadmin"][0]["id"])
    other.mkdir()
    (other / "other.md").write_text("outside the list")
    (folder / "linked.md").symlink_to(other / "other.md")
    (images / "link.png").symlink_to(folder / "camera.JPG")
    db = place["db"]
    with closing(db.get_connection()) as c, c:
        c.execute(f"UPDATE {db.table_prefix}assistants SET api_callback='{{}}', system_prompt='' WHERE id=?",
                  (place["assistants"]["draft"],))
    return dict(place, folder=folder, user=user, headers=headers)


def request(space, operation, name=None, who="member", **kwargs):
    link = "/creator/files/" + operation
    if name:
        link += "/" + quote(name)
    method = space["client"].delete if operation == "delete" else space["client"].get
    headers = {**space["people"][who][1], **kwargs.pop("headers", {})}
    return method(link, headers=headers, **kwargs)


def inventory(space):
    response = request(space, "manage")
    assert response.status_code == 200 and "no-store" in response.headers["cache-control"]
    return {f["name"]: f for f in response.json()["files"]}


def bind(space, reference=None, prompt=""):
    db = space["db"]
    with closing(db.get_connection()) as c, c:
        c.execute(f"UPDATE {db.table_prefix}assistants SET api_callback=?,system_prompt=? WHERE id=?",
                  (json.dumps({"file_path": reference, "rag_processor": "single_file_rag"}),
                   prompt, space["assistants"]["draft"]))


def test_file_management_includes_images_but_document_picker_keeps_its_contract(space):
    result = inventory(space)
    assert set(result) == {"reading à 100%.md", "obsolete.json", "drawing 1.png", "camera.JPG"}
    assert result["drawing 1.png"]["kind"] == result["camera.JPG"]["kind"] == "image"
    assert result["drawing 1.png"]["path"].endswith("/img/drawing 1.png")
    assert not any(row["in_use"] for row in result.values())
    picker = request(space, "list").json()
    assert {row["name"] for row in picker} == {"reading à 100%.md", "obsolete.json"}
    assert all(set(row) == {"path", "name"} for row in picker)
    assert space["client"].get("/creator/files/manage").status_code in (401, 403)


@pytest.mark.parametrize("name", ["reading à 100%.md", "drawing 1.png", "camera.JPG"])
def test_content_and_deletion_are_owner_scoped(space, name):
    item = inventory(space)[name]
    for other in ("orgadmin", "stranger", "system"):
        for operation in ("content", "delete"):
            assert request(space, operation, item["path"], other).status_code == 404
    response = request(space, "content", item["path"])
    assert "attachment" in response.headers["content-disposition"]
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.content == (uploaded_files.ROOT / item["path"]).read_bytes()
    preview = request(space, "content", item["path"], params={"preview": True})
    assert preview.headers["content-type"].startswith("image/" if item["kind"] == "image" else "text/plain")
    assert preview.content == response.content
    assert request(space, "delete", item["path"], headers={"If-Match": '"'+item["version"]+'"'}).status_code == 200
    assert request(space, "content", item["path"]).status_code == 404


@pytest.mark.parametrize("file", ["linked.md", "folder.txt", "img/link.png", "img/excluded.txt", ".internal.txt", "page.html"])
def test_non_managed_entries_are_not_exposed(space, file):
    for operation in ("content", "delete"):
        assert request(space, operation, str(space["user"]["id"])+"/"+file).status_code == 404


def test_previews_are_bounded_and_stale_confirmations_do_not_delete_replacements(space):
    original = inventory(space)["obsolete.json"]
    replacement = "a" * (creator_files.PREVIEW_BYTES+11)
    res = space["client"].post("/creator/files/upload", files={"file": ("obsolete.json", replacement)},
                               headers=space["headers"])
    assert res.status_code == 200
    ref = original["path"]
    assert request(space, "content", ref, params={"version": original["version"]}).status_code == 412
    assert request(space, "delete", ref, headers={"If-Match": original["version"]}).status_code == 412
    preview = request(space, "content", ref, params={"preview": True})
    assert len(preview.content) == creator_files.PREVIEW_BYTES
    assert preview.headers["x-preview-truncated"] == "true"
    assert request(space, "content", ref).text == replacement
    assert request(space, "delete", "obsolete.json").status_code == 200


def test_usage_is_rechecked_after_listing_and_cannot_be_bypassed_by_old_clients(space):
    name = "reading à 100%.md"
    info = inventory(space)[name]
    assert not info["in_use"]
    bind(space, info["path"])
    assert inventory(space)[name]["in_use"]
    assert request(space, "delete", name).status_code == 409
    assert request(space, "delete", info["path"]).status_code == 409
    assert (space["folder"] / name).is_file()
    bind(space)
    assert request(space, "delete", name).status_code == 200
    db = space["db"]
    with closing(db.get_connection()) as c, c:
        with pytest.raises(HTTPException) as unavailable:
            creator_files.check_binding(c, db.table_prefix, {"file_path": info["path"], "rag_processor": "single_file_rag"},
                                        space["user"]["email"])
        assert unavailable.value.status_code == 400
        assert c.in_transaction


def test_image_linked_from_a_prompt_is_retained(space):
    row = inventory(space)["drawing 1.png"]
    bind(space, prompt="![Example](https://local.invalid/static/public/"+quote(row["path"])+")")
    assert inventory(space)["drawing 1.png"]["in_use"]
    assert request(space, "delete", row["path"]).status_code == 409


def test_a_longer_filename_is_not_a_reference_to_its_prefix(space):
    row = inventory(space)["drawing 1.png"]
    bind(space, prompt="![Example](/static/public/"+quote(row["path"])+".old)")
    assert not inventory(space)["drawing 1.png"]["in_use"]
    bind(space, prompt="![Example](/static/public/"+quote(row["path"])+"?width=90)")
    assert inventory(space)["drawing 1.png"]["in_use"]


def test_replacement_is_never_exposed_partially_and_does_not_destroy_old_file(space):
    class Interrupted:
        def read(self, n):
            assert (space["folder"] / "obsolete.json").read_text() == "{}"
            assert len(inventory(space)) == 4
            raise OSError("interrupted copy")

    with pytest.raises(OSError):
        creator_files.save_document(uploaded_files.ROOT, space["user"]["id"], "obsolete.json", Interrupted())
    assert (space["folder"] / "obsolete.json").read_text() == "{}"
    assert not list(space["folder"].glob("*.upload"))


@pytest.mark.parametrize("filename", [".hidden.md", "control\n.txt"])
def test_upload_cannot_create_unmanageable_files(space, filename):
    with pytest.raises(HTTPException) as bad_name:
        creator_files.save_document(uploaded_files.ROOT, space["user"]["id"], filename, None)
    assert bad_name.value.status_code == 400
