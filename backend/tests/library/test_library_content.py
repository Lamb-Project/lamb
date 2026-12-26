"""Tests for content serving endpoints: pages, images, metadata, source_ref, original file."""

import io

import pytest
from httpx import AsyncClient
from polling import wait_for_ready

async def _upload_md(client, lib_id, content, title="Test Doc", filename="test.md"):
    resp = await client.post(
        f"/libraries/{lib_id}/import/file",
        files={"file": (filename, io.BytesIO(content.encode()), "text/markdown")},
        data={"plugin_name": "simple_import", "title": title},
    )
    item_id = resp.json()["item_id"]
    await wait_for_ready(client, lib_id, item_id)
    return item_id


@pytest.mark.asyncio
async def test_get_metadata_has_permalinks(client: AsyncClient, library: dict):
    """metadata.json should contain permalink URLs for all content pieces."""
    lib_id = library["id"]
    item_id = await _upload_md(client, lib_id, "# Test\n\nContent here.")

    resp = await client.get(
        f"/libraries/{lib_id}/items/{item_id}/metadata"
    )
    assert resp.status_code == 200
    meta = resp.json()
    assert "permalinks" in meta
    assert meta["permalinks"]["full_markdown"].endswith("/content/full.md")
    assert meta["item_id"] == item_id


@pytest.mark.asyncio
async def test_get_source_ref(client: AsyncClient, library: dict):
    """source_ref.json should describe the import source."""
    lib_id = library["id"]
    item_id = await _upload_md(client, lib_id, "# Source Ref Test")

    resp = await client.get(
        f"/libraries/{lib_id}/items/{item_id}/source_ref"
    )
    assert resp.status_code == 200
    src = resp.json()
    assert src["type"] == "file"
    assert "original_filename" in src


@pytest.mark.asyncio
async def test_get_original_file(client: AsyncClient, library: dict):
    """Original file should be servable via /original/{filename}."""
    lib_id = library["id"]
    content = "# Original File Test\n\nContent."
    item_id = await _upload_md(client, lib_id, content, filename="original-test.md")

    resp = await client.get(
        f"/libraries/{lib_id}/items/{item_id}/original/original-test.md",
    )
    assert resp.status_code == 200
    assert "Original File Test" in resp.text


@pytest.mark.asyncio
async def test_pages_empty_for_text(client: AsyncClient, library: dict):
    """A plain text file should have no pages."""
    lib_id = library["id"]
    item_id = await _upload_md(client, lib_id, "No pages here.")

    resp = await client.get(
        f"/libraries/{lib_id}/items/{item_id}/content/pages"
    )
    assert resp.status_code == 200
    assert resp.json()["count"] == 0


@pytest.mark.asyncio
async def test_images_empty_for_text(client: AsyncClient, library: dict):
    """A plain text file should have no images."""
    lib_id = library["id"]
    item_id = await _upload_md(client, lib_id, "No images here.")

    resp = await client.get(
        f"/libraries/{lib_id}/items/{item_id}/content/images"
    )
    assert resp.status_code == 200
    assert resp.json()["count"] == 0


@pytest.mark.asyncio
async def test_nonexistent_item_returns_404(client: AsyncClient, library: dict):
    """Requesting a non-existent item should return 404."""
    lib_id = library["id"]
    resp = await client.get(
        f"/libraries/{lib_id}/items/fake-item-id"
    )
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_nonexistent_page_returns_404(client: AsyncClient, library: dict):
    """Requesting a non-existent page should return 404."""
    lib_id = library["id"]
    item_id = await _upload_md(client, lib_id, "No pages.")

    resp = await client.get(
        f"/libraries/{lib_id}/items/{item_id}/content/pages/page_999",
    )
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_nonexistent_image_returns_404(client: AsyncClient, library: dict):
    """Requesting a non-existent image should return 404."""
    lib_id = library["id"]
    item_id = await _upload_md(client, lib_id, "No images.")

    resp = await client.get(
        f"/libraries/{lib_id}/items/{item_id}/content/images/fake.png",
    )
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_nonexistent_original_returns_404(client: AsyncClient, library: dict):
    """Requesting a non-existent original file should return 404."""
    lib_id = library["id"]
    item_id = await _upload_md(client, lib_id, "Content.")

    resp = await client.get(
        f"/libraries/{lib_id}/items/{item_id}/original/nonexistent.pdf",
    )
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_delete_item_removes_content(client: AsyncClient, library: dict):
    """Deleting an item should make its content inaccessible."""
    lib_id = library["id"]
    item_id = await _upload_md(client, lib_id, "# Will Be Deleted")

    resp = await client.delete(
        f"/libraries/{lib_id}/items/{item_id}"
    )
    assert resp.status_code == 200

    resp = await client.get(
        f"/libraries/{lib_id}/items/{item_id}"
    )
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_items_filter_by_status(client: AsyncClient, library: dict):
    """Listing items with status filter should work."""
    lib_id = library["id"]
    item = await _upload_md(client, lib_id, "# Ready Item")

    for status, expected in (("ready", [item]), ("failed", [])):
        resp = await client.get(f"/libraries/{lib_id}/items", params={"status": status})
        assert resp.status_code == 200
        assert [i["id"] for i in resp.json()["items"]] == expected


def test_images_follow_their_number_whatever_the_extension(tmp_path, monkeypatch):
    from lamb.library.services import content_service
    images = tmp_path / "content/images"
    images.mkdir(parents=True)
    for name in ("img_1000.png", "img_002.png", "img_001.jpeg", "img_010.jpg"):
        (images / name).touch()
    monkeypatch.setattr(content_service, "get_item_base_path", lambda *_: tmp_path)
    assert content_service.list_images("o", "l", "i") == ["img_001.jpeg", "img_002.png", "img_010.jpg", "img_1000.png"]
