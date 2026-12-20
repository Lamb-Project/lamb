"""An existing installation can retain school files across release changes."""
from fastapi import FastAPI
from fastapi.testclient import TestClient

from lamb.document_static import DocumentAwareStaticFiles


def test_retired_frontend_is_no_longer_published(tmp_path):
    old = tmp_path / "frontend" / "app"
    old.mkdir(parents=True)
    (old / "script.js").write_text("obsolete")
    app = FastAPI()
    app.mount("/static", DocumentAwareStaticFiles(directory=tmp_path))
    assert TestClient(app).get("/static/frontend/app/script.js").status_code == 404
    assert (old / "script.js").read_text() == "obsolete"


def test_release_assets_fill_gaps_without_replacing_school_files(tmp_path):
    school = tmp_path / "school"
    assets = tmp_path / "shipped"
    for folder in (school, assets):
        (folder / "img").mkdir(parents=True)
    (assets / "img/logo.svg").write_text("default")
    (school / "img/logo.svg").write_text("local")
    (assets / "img/added.svg").write_text("new")
    app = FastAPI()
    app.mount("/static", DocumentAwareStaticFiles(directory=school, packaged=assets))
    client = TestClient(app)
    assert client.get("/static/img/logo.svg").text == "local"
    assert client.get("/static/img/added.svg").text == "new"
    assert client.get("/static/img/missing.svg").status_code == 404
    assert not (school / "img/added.svg").exists()
