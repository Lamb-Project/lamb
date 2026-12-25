"""Run the Library's operations behind a small HTTP surface, with real files and real jobs."""
import json
import os
import uuid

import pytest
import pytest_asyncio
from fastapi import Body, FastAPI, File, Form, UploadFile
from fastapi.responses import JSONResponse, StreamingResponse
from httpx import ASGITransport, AsyncClient

from lamb.library import operations, plugins, settings
from lamb.library.database.connection import init_db
from lamb.library.tasks.cleanup import start_cleanup, stop_cleanup
from lamb.library.tasks.worker import start_worker, stop_worker

app = FastAPI()


def pytest_configure(config):
    config.addinivalue_line("markers", "slow: timing-sensitive or long-running tests")


@app.post("/libraries", status_code=201)
def create(body: dict = Body(...)):
    return operations.create_library(body["id"], body["organization_id"], body["name"], body.get("import_config"))


app.get("/plugins")(operations.list_plugins)
app.get("/libraries/cleanup/{ticket}")(operations.cleanup_status)
app.get("/libraries/{library_id}")(operations.get_library)
app.get("/libraries/{library_id}/items")(operations.list_items)
app.get("/libraries/{library_id}/items/{item_id}")(operations.get_item)
app.get("/libraries/{library_id}/items/{item_id}/status")(operations.get_item_status)
app.get("/libraries/{library_id}/import-config")(operations.get_import_config)


@app.put("/libraries/{library_id}/import-config")
def configure(library_id: str, body: dict = Body(...)):
    return operations.update_import_config(library_id, body)


def _removed(receipt):
    return JSONResponse(receipt, status_code=200 if receipt["cleanup_status"] == "complete" else 202)


@app.delete("/libraries/{library_id}")
def delete_library(library_id: str):
    return _removed(operations.delete_library(library_id))


@app.delete("/libraries/{library_id}/items/{item_id}")
def delete_item(library_id: str, item_id: str):
    return _removed(operations.delete_item(library_id, item_id))


@app.post("/libraries/{library_id}/import/file", status_code=202)
def import_file(library_id: str, file: UploadFile = File(...), plugin_name: str = Form(...),
                title: str = Form(...), plugin_params: str = Form("{}")):
    return operations.import_file(library_id, file.file, file.filename, file.content_type, plugin_name, title,
                                  json.loads(plugin_params))


@app.post("/libraries/{library_id}/import/url", status_code=202)
def import_url(library_id: str, body: dict = Body(...)):
    return operations.import_url(library_id, body["url"], body.get("plugin_name", "url_import"), body["title"],
                                 body.get("plugin_params"))


@app.post("/libraries/{library_id}/import/youtube", status_code=202)
def import_youtube(library_id: str, body: dict = Body(...)):
    return operations.import_youtube(library_id, body["video_url"],
                                     body.get("plugin_name", "youtube_transcript_import"), body["title"],
                                     body.get("language", "en"), body.get("plugin_params"))


@app.get("/libraries/{library_id}/export")
def export(library_id: str):
    return StreamingResponse(operations.export_library(library_id), media_type="application/zip")


@app.post("/libraries/import", status_code=201)
def import_library(organization_id: str, file: UploadFile = File(...)):
    return operations.import_library(organization_id, file.file, file.filename)


app.get("/libraries/{library_id}/items/{item_id}/{subpath:path}", response_model=None)(operations.read)


@pytest.fixture(scope="session", autouse=True)
def _library_store():
    settings.ensure_directories()
    init_db()
    plugins.discover()

    from youtube_cache import install_youtube_cache

    install_youtube_cache()
    # Let the converter process resolve the test plugins too.
    with pytest.MonkeyPatch.context() as environment:
        environment.setenv("PYTHONPATH", os.path.dirname(os.path.abspath(__file__)), prepend=os.pathsep)
        yield


@pytest_asyncio.fixture
async def client():
    """An in-process client with the import and cleanup queues running."""
    await start_worker()
    await start_cleanup()
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as api:
            yield api
    finally:
        await stop_worker()
        await stop_cleanup()


@pytest_asyncio.fixture
async def library(client: AsyncClient) -> dict:
    library_id = f"lib-{uuid.uuid4().hex[:8]}"
    response = await client.post("/libraries", json={
        "id": library_id, "organization_id": "org-test", "name": f"Test Library {library_id[-8:]}"})
    assert response.status_code == 201
    return response.json()
