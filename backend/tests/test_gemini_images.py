"""Gemini images with real organization resolution and an offline Google SDK transport."""
import asyncio
import base64
from contextlib import closing
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

from fastapi import HTTPException
from google import genai
from google.genai import types
import httpx
from PIL import Image
import pytest

from lamb import access_keys, uploaded_files
from lamb.completions import image_parts, main as runner
from lamb.completions.connectors import banana_img
from lamb.completions.image_models import image_model, image_models
from lamb.completions.org_config_resolver import OrganizationConfigResolver
from tests import test_student_uploads as files
from tests.test_student_uploads import place as uploads

PIXEL = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
PNG = base64.b64decode(PIXEL)
MODEL = "organization-image"
INERT = "synthetic-organization-key"
PROVIDER = {"api_key": INERT, "enabled": True, "models": [MODEL], "default_model": MODEL}
TEXT = {"enabled": True, "models": ["text"], "default_model": "text"}


@pytest.fixture
def space(uploads, tmp_path, monkeypatch):
    db, assistant, org = uploads["db"], uploads["sees"], uploads["org"]
    original = db.get_organization_by_id(org)["config"]
    config = {**original, "setups": {"default": {"providers": {"google": dict(PROVIDER), "openai": TEXT}}},
              "global_default_model": {"provider": "openai", "model": "text"}}
    p = db.table_prefix
    monkeypatch.setattr(uploaded_files, "ROOT", tmp_path)
    monkeypatch.setattr(banana_img.config, "LAMB_WEB_HOST", "https://lamb.example.invalid/")
    monkeypatch.setenv("PLUGIN_BANANA_IMG", "ENABLE")
    with closing(db.get_connection()) as c, c:
        old, owner = c.execute(f"SELECT api_callback, owner FROM {p}assistants WHERE id=?", (assistant,)).fetchone()
        metadata = {**json.loads(old), "connector": "banana_img", "llm": MODEL}
        c.execute(f"UPDATE {p}assistants SET api_callback=? WHERE id=?", (json.dumps(metadata), assistant))
    try:
        assert db.update_organization_config(org, config)
        creator = db.get_creator_user_by_email(owner)
        yield SimpleNamespace(db=db, org=org, owner=owner, uid=creator["id"], root=tmp_path, config=config,
                              place=uploads, assistant=assistant)
    finally:
        with closing(db.get_connection()) as c, c:
            c.execute(f"UPDATE {p}assistants SET api_callback=? WHERE id=?", (old, assistant))
        assert db.update_organization_config(org, original)


@pytest.fixture
def offline(monkeypatch):
    """Use the installed SDK serializer and response classes. No network or provider account."""
    calls = []
    real_client = genai.Client

    def serve(request):
        calls.append((request.url.path, request.headers.get("x-goog-api-key"), json.loads(request.content)))
        return httpx.Response(200, json={
            "candidates": [{"content": {"role": "model", "parts": [
                {"inlineData": {"mimeType": "image/png", "data": PIXEL}}
            ]}}],
            "usageMetadata": {"promptTokenCount": 17, "candidatesTokenCount": 5, "totalTokenCount": 22}
        })

    def client(**kw):
        assert kw["vertexai"] is False
        return real_client(**kw, http_options=types.HttpOptions(
            httpx_client=httpx.Client(transport=httpx.MockTransport(serve))))

    monkeypatch.setattr(genai, "Client", client)
    return calls


def test_catalog_does_not_send_an_image_request_to_a_text_provider(space):
    resolver = OrganizationConfigResolver(space.owner)
    assert resolver.resolve_model_for_completion(MODEL, "banana_img", {"banana_img", "openai"}) == {
        "provider": "banana_img", "model": MODEL}
    assert resolver.resolve_model_for_completion("retired-image", "banana_img")["model"] == MODEL
    with pytest.raises(ValueError, match="not enabled"):
        resolver.resolve_model_for_completion(MODEL, "banana_img", {"openai"})
    assert banana_img.model_supports_image_input(MODEL, space.owner)
    assert banana_img.get_available_llms(space.owner) == [MODEL]
    space.config["setups"]["default"]["providers"]["google"]["enabled"] = False
    assert space.db.update_organization_config(space.org, space.config)
    assert not banana_img.get_available_llms(space.owner)
    with pytest.raises(ValueError, match="not configured"):
        OrganizationConfigResolver(space.owner).resolve_model_for_completion(MODEL, "banana_img")


@pytest.mark.parametrize("changes", [
    {"enabled": False}, {"models": []}, {"models": "a string"}, {"api_key": "  "}, {"default_model": "retired"}
])
def test_unavailable_catalog_cannot_choose_a_different_kind_of_model(changes):
    with pytest.raises(ValueError):
        image_model({**PROVIDER, **changes}, "retired")
    assert image_models({"models": ["a", "a", "", 4, " b "]}) == ["a", "b"]


@pytest.mark.parametrize("mime,suffix", [("image/png", ".png"), ("image/jpeg", ".jpg"), ("image/webp", ".webp")])
def test_text_to_image_uses_owner_and_saved_key(space, offline, mime, suffix):
    key = access_keys.for_activity(space.db, space.place["activity"]["id"])
    response = asyncio.run(runner.run_lamb_assistant(
        {"messages": [{"role": "user", "content": "Create a sampling diagram"}],
         "output_mime_type": mime, "aspect_ratio": "1:1", "stream": False}, space.assistant, key=key))
    assert response.status_code == 200
    data = json.loads(response.body)
    assert len(offline) == 1
    path, api_key, payload = offline[0]
    assert MODEL in path and api_key == INERT
    assert payload["contents"][0]["parts"][0]["text"] == "Create a sampling diagram"
    assert payload["generationConfig"]["imageConfig"]["aspectRatio"] == "1:1"
    assert data["usage"]["total_tokens"] == 22 and data["model"] == MODEL
    (saved,) = tuple((space.root / str(space.uid) / "img").iterdir())
    assert saved.suffix == suffix
    with Image.open(saved) as img:
        assert img.size == (1, 1)
        img.verify()
    message = data["choices"][0]["message"]["content"]
    assert message == f"![Generated Image](https://lamb.example.invalid/static/public/{space.uid}/img/{saved.name})"
    assert INERT not in message and not (space.root / "default").exists()


def test_student_picture_and_prompt_survive_the_full_stream(space, offline):
    api = files.enter(space.place, "image-editing")
    cid = files.new_chat(space.place, api)
    photo = files.attach(space.place, api, cid, "first.png", PNG).json()["id"]
    result, _ = files.send(space.place, api, cid, "Adapt this diagram", [photo])
    events = [json.loads(row) for row in result.text.splitlines()]
    assert events[-1] == {"done": True} and len(offline) == 1
    parts = offline[0][2]["contents"][0]["parts"]
    assert base64.urlsafe_b64decode(parts[0]["inlineData"]["data"]) == PNG
    assert parts[0]["inlineData"]["mimeType"] == "image/png"
    assert parts[1]["text"] == "Adapt this diagram"
    assert f"/static/public/{space.uid}/img/" in events[0]["delta"]
    with closing(space.db.get_connection()) as c:
        row = c.execute(f"""SELECT outcome,provider,model,total_tokens FROM {space.db.table_prefix}call_log
                            WHERE conversation_id=? ORDER BY id DESC LIMIT 1""", (cid,)).fetchone()
    assert tuple(row) == ("completed", "google", MODEL, 22)


@pytest.mark.parametrize("source", ["", "data:image/png;base64,eg==", "file:///example", "http://127.0.0.1/image.jpg"])
def test_failed_image_is_never_sent_as_a_text_only_edit(space, offline, source):
    content = [{"type": "text", "text": "revise"}, {"type": "image_url", "image_url": {"url": source}}]
    with pytest.raises(HTTPException) as refused:
        asyncio.run(banana_img.llm_connect([{"role": "user", "content": content}], llm=MODEL, assistant_owner=space.owner))
    assert refused.value.status_code == 422 and not offline


def test_public_image_loader_preserves_the_original_bytes(monkeypatch):
    read = AsyncMock(return_value=PNG)
    monkeypatch.setattr(image_parts, "_public_image", read)
    message = {"role": "user", "content": [{"type": "image_url", "image_url": {"url": "https://example.invalid/a"}}]}
    part, = asyncio.run(image_parts.image_parts([message]))
    assert part.inline_data.data == PNG and read.await_count == 1


def test_no_owner_or_failed_provider_cannot_create_a_false_reply(space, monkeypatch, caplog):
    def fail(*args):
        raise RuntimeError("Private prompt " + INERT)
    monkeypatch.setattr(banana_img, "_generate", fail)
    question = [{"role": "user", "content": "Private prompt"}]
    for owner, status in [(None, 403), (space.owner, 502)]:
        with pytest.raises(HTTPException) as problem:
            asyncio.run(banana_img.llm_connect(question, llm=MODEL, assistant_owner=owner))
        assert problem.value.status_code == status
        assert INERT not in str(problem.value) and "Private prompt" not in str(problem.value)
    assert INERT not in caplog.text and "Private prompt" not in caplog.text
    assert not list(space.root.rglob("*"))
