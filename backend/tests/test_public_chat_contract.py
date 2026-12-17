"""Contract of both public chat aliases, before assistant selection and at dispatch."""
import json
from unittest.mock import AsyncMock, Mock

from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
import pytest

import main
from tests.access_key_fixture import open_key

ROUTES = ("/v1/chat/completions", "/chat/completions")
MODEL = "lamb_assistant.7"
MESSAGE = {"role": "user", "content": "Hello."}
BODY = {"model": MODEL, "messages": [MESSAGE]}


@pytest.fixture
def endpoint(monkeypatch):
    async def reply(**kwargs):
        return JSONResponse({"ok": True}, headers=kwargs["headers"])

    select = Mock(return_value=7)
    run = AsyncMock(side_effect=reply)
    monkeypatch.setattr(main, "_resolve_facade_identity", lambda request: open_key())
    monkeypatch.setattr(main, "helper_get_assistant_id", select)
    monkeypatch.setattr(main, "run_lamb_assistant", run)
    return TestClient(main.app, raise_server_exceptions=False), select, run


def rejected(endpoint, response, field):
    assert response.status_code == 400, response.text[:100]
    error = response.json()["error"]
    assert error["type"] == "invalid_request_error"
    assert error["param"] == field and field in error["message"]
    assert "secret-submission" not in response.text
    endpoint[1].assert_not_called()
    endpoint[2].assert_not_awaited()


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("field", [
    "tools", "tool_choice", "temperature", "top_p", "max_tokens", "stop", "response_format",
    "seed", "metadata", "lamb_task", "debug_bypass", "user", "future_field",
])
def test_unknown_fields_fail_before_lookup(endpoint, route, field):
    payload = {**BODY, "stream": True, field: "secret-submission"}
    rejected(endpoint, endpoint[0].post(route, json=payload), field)


@pytest.mark.parametrize("extra,field", [
    ({"tool_calls": [], "content": None}, "tool_calls"),
    ({"role": "tool", "tool_call_id": "id"}, "tool_call_id"),
    ({"function_call": {}}, "function_call"),
    ({"name": "secret-submission"}, "name"),
    ({"role": "tool"}, "role"),
    ({"role": "system"}, "role"),
    ({"content": [{"type": "input_audio"}]}, "content[0].type"),
    ({"content": [{"type": "text", "text": "OK", "extra": 1}]}, "content[0].extra"),
    ({"content": [{"type": "image_url", "image_url": {"url": "https://example.test/a.jpg", "x": 1}}]},
     "content[0].image_url.x"),
    ({"content": [{"type": "image_url", "image_url": {}}]}, "content[0].image_url.url"),
    ({"content": [{"type": "text", "text": None}]}, "content[0].text"),
    ({"content": [{"type": "image_url", "image_url": {"url": " "}}]}, "content[0].image_url.url"),
    ({"content": [{"type": "image_url", "image_url": {"url": "https://example.test/a.jpg", "detail": "medium"}}]},
     "content[0].image_url.detail"),
    ({"content": [{}]}, "content[0].type"),
    ({"content": [None]}, "content[0]"),
    ({"content": None}, "content"),
])
def test_message_fields_are_named_with_their_path(endpoint, extra, field):
    body = {**BODY, "messages": [MESSAGE, {**MESSAGE, **extra}]}
    rejected(endpoint, endpoint[0].post(ROUTES[0], json=body), "messages[1]." + field)


@pytest.mark.parametrize("payload,field", [
    ([], "body"), ({"model": 7}, "model"), ({**BODY, "stream": "false"}, "stream"),
    ({**BODY, "return_prompt_context": 1}, "return_prompt_context"),
    ({**BODY, "conversation_id": ""}, "conversation_id"),
    ({**BODY, "conversation_id": "a" * 129}, "conversation_id"),
    ({**BODY, "conversation_id": "lesson", "return_prompt_context": True}, "conversation_id"),
    ({**BODY, "conversation_id": "lesson", "prompt_context": {}}, "conversation_id"),
    ({**BODY, "stream_options": {"include_usage": True}}, "stream_options"),
    ({**BODY, "stream": True, "stream_options": {"future": False}}, "stream_options.future"),
    ({**BODY, "stream": True, "stream_options": {"include_usage": "no"}}, "stream_options.include_usage"),
    ({**BODY, "prompt": "secret-submission"}, "prompt"),
    ({"model": MODEL, "params": {"prompt": "OK", "temperature": 0.1}}, "params.temperature"),
    ({"model": MODEL, "params": {"prompt": []}}, "params.prompt"),
    ({"model": MODEL, "prompt": 4}, "prompt"),
    ({"model": MODEL, "messages": []}, "messages"),
    ({"model": MODEL, "messages": ["private"]}, "messages[0]"),
    ({"model": MODEL, "messages": [{"role": "user"}]}, "messages[0].content"),
    ({"model": MODEL, "messages": [{"role": "system", "content": "Just context"}]}, "messages"),
    ({**BODY, "prompt_context": {"secret": 1}}, "prompt_context.secret"),
])
def test_invalid_shapes_and_ambiguous_prompt_sources(endpoint, payload, field):
    rejected(endpoint, endpoint[0].post(ROUTES[0], json=payload), field)


def test_authentication_still_comes_first(monkeypatch, endpoint):
    monkeypatch.setattr(main, "_resolve_facade_identity", lambda request: None)
    response = endpoint[0].post(ROUTES[0], json={**BODY, "tools": []})
    assert response.status_code == 401
    endpoint[1].assert_not_called()


@pytest.mark.parametrize("body", [b'{"messages":', b'\xff', b'{"model":"bad","model":"worse"}'])
def test_bad_json_stays_a_client_error(endpoint, body):
    response = endpoint[0].post(ROUTES[0], content=body, headers={"Content-Type": "application/json"})
    assert response.status_code == 400 and response.json()["error"]["type"] == "invalid_request_error"
    endpoint[1].assert_not_called()


@pytest.mark.parametrize("route", ROUTES)
def test_supported_payload_and_real_response_headers(endpoint, route):
    client, _, run = endpoint
    ids = set()
    for payload in [
        BODY, {"model": MODEL, "prompt": "Hello."}, {"model": MODEL, "params": {"prompt": ["Hello."]}},
        {**BODY, "stream": True, "stream_options": {"include_usage": True}},
    ]:
        response = client.post(route, json=payload)
        assert response.status_code == 200
        assert run.await_args.kwargs["request"] == {**BODY, "stream": payload.get("stream", False),
            **({"stream_options": payload["stream_options"]} if "stream_options" in payload else {})}
        ids.add(response.headers["X-Request-Id"])
        assert response.headers["Access-Control-Expose-Headers"].casefold() == "x-request-id"
        assert not any(key.startswith(("x-ratelimit-", "openai-")) for key in response.headers)
    assert len(ids) == 4


def test_native_multimodal_message_preserves_parts(endpoint):
    parts = [{"type": "text", "text": "A"}, {"type": "image_url",
              "image_url": {"url": "https://example.test/image.png", "detail": "low"}}]
    response = endpoint[0].post(ROUTES[0], json={**BODY, "messages": [{"role": "user", "content": parts}]})
    assert response.status_code == 200
    assert endpoint[2].await_args.kwargs["request"]["messages"][0]["content"] == parts


@pytest.mark.parametrize("parts", [
    {"data": (None, json.dumps(BODY))}, {"messages": ("body.json", json.dumps(BODY), "application/json")},
    {"model": (None, MODEL), "stream": (None, "false"), "messages": (None, json.dumps([MESSAGE]))},
])
def test_multipart_applies_all_uploaded_images_without_losing_text(endpoint, parts):
    files = list(parts.items()) + [("files", ("1.png", b"one", "image/png")), ("files", ("2.jpg", b"two", "image/jpeg"))]
    result = endpoint[0].post(ROUTES[0], files=files)
    assert result.status_code == 200, result.text
    payload = endpoint[2].await_args.kwargs["request"]
    assert payload["stream"] is False
    assert payload["messages"][-1]["content"] == [
        {"type": "text", "text": "Hello."},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,b25l"}},
        {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,dHdv"}},
    ]


@pytest.mark.parametrize("parts,field", [
    ([("model", ("model.txt", MODEL, "text/plain"))], "model"),
    ([("stream", ("stream.txt", "true", "text/plain"))], "stream"),
    ([("data", (None, json.dumps({**BODY, "tools": []})))], "tools"),
    ([("data", (None, json.dumps(BODY))), ("temperature", (None, "0.5"))], "temperature"),
    ([("data", (None, json.dumps(BODY))), ("stream", (None, "false"))], "stream"),
    ([("data", (None, json.dumps(BODY)))] * 2, "data"),
    ([("model", (None, MODEL)), ("messages", (None, json.dumps([MESSAGE]))), ("tools", (None, "[]"))], "tools"),
    ([("data", (None, json.dumps(BODY))), ("files", ("x.pdf", b"secret-submission", "application/pdf"))], "files"),
])
def test_multipart_does_not_hide_unsupported_fields(endpoint, parts, field):
    rejected(endpoint, endpoint[0].post(ROUTES[1], files=parts), field)


@pytest.mark.parametrize("field", ["data", "messages"])
@pytest.mark.parametrize("file_name", [None, "request.json"])
def test_multipart_json_size_limit(endpoint, monkeypatch, field, file_name):
    from lamb.completions import facade_request

    raw = json.dumps(BODY)
    monkeypatch.setattr(facade_request, "MAX_UPLOAD_LIMIT", len(raw) - 1)
    parts = {field: (file_name, raw, "application/json")}
    rejected(endpoint, endpoint[0].post(ROUTES[0], files=parts), field)


def test_multipart_json_at_the_size_limit_is_accepted(endpoint, monkeypatch):
    from lamb.completions import facade_request

    raw = json.dumps(BODY)
    monkeypatch.setattr(facade_request, "MAX_UPLOAD_LIMIT", len(raw))
    result = endpoint[0].post(ROUTES[0], files={"data": ("request.json", raw, "application/json")})
    assert result.status_code == 200
    assert endpoint[2].await_args.kwargs["request"]["messages"] == BODY["messages"]


def test_image_limit_is_applied_to_the_whole_upload(endpoint, monkeypatch):
    from lamb.completions import facade_request

    monkeypatch.setattr(facade_request, "MAX_UPLOAD_LIMIT", 128)
    parts = [("data", (None, json.dumps(BODY)))] + [
        ("image", ("graph.png", b"a" * 75, "image/png")) for _ in range(2)]
    rejected(endpoint, endpoint[0].post(ROUTES[0], files=parts), "image")


def test_images_never_disappear_into_an_assistant_turn(endpoint):
    body = {**BODY, "messages": [{"role": "assistant", "content": "Answer"}]}
    parts = [("data", (None, json.dumps(body))), ("file", ("graph.png", b"picture", "image/png"))]
    rejected(endpoint, endpoint[0].post(ROUTES[0], files=parts), "file")


def test_public_schema_names_the_supported_fields_on_both_routes():
    schema = main.app.openapi()
    for route in ROUTES:
        operation = schema["paths"][route]["post"]
        content = operation["requestBody"]["content"]
        assert "multipart/form-data" in content
        body = content["application/json"]["schema"]
        assert set(body["properties"]) == {"model", "messages", "stream", "stream_options",
            "conversation_id", "return_prompt_context", "prompt_context", "prompt", "params"}
        assert body["additionalProperties"] is False
        assert "400" in operation["responses"]
