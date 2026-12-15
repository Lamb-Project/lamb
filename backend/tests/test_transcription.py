"""Two real multipart request shapes over a private HTTPX test transport."""
from contextlib import contextmanager
from email.parser import BytesParser
from email.policy import default
from io import BytesIO
import json
from unittest.mock import patch
import wave

import httpx
import pytest

from lamb import transcription as speech
from tests.test_admin_keys import place


ROUTE = "/creator/transcription"


def recording(frames=640):
    output = BytesIO()
    with wave.open(output, "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(16000)
        file.writeframes(b"\x00\x04" * frames)
    return output.getvalue()


@pytest.fixture
def services(place, tmp_path, monkeypatch):
    home = place["orgs"]["home"]
    rows = [
        {"id": "local", "label": "Campus", "organizations": [home], "max_mb": 1,
         "api": "whisper.cpp", "endpoint": "http://speech:8080/inference"},
        {"id": "cloud", "label": "Contract", "organizations": [home], "max_mb": 2, "model": "chosen-model",
         "api": "openai", "endpoint": "https://speech.invalid/v1/audio/transcriptions", "api_key": "test-provider-key"}]
    path = tmp_path / "services.json"
    path.write_text(json.dumps(rows))
    monkeypatch.setenv("LAMB_TRANSCRIPTION_FILE", str(path))
    return rows, path


def listing(place, who="member"):
    return place["client"].get(ROUTE + "/providers", headers=place["people"][who][1])


def submit(place, provider, *, who="member", content=None, kind="wav", language=None, **options):
    headers = {**place["people"][who][1], "X-Transcription-Revision": provider["revision"]}
    params = {"kind": kind, **({"language": language} if language else {})}
    return place["client"].post(ROUTE + "/" + provider["id"], params=params, headers=headers,
                                content=recording() if content is None else content, **options)


@contextmanager
def transport(handler):
    constructor = httpx.AsyncClient
    def make_client(**kwargs):
        assert kwargs["follow_redirects"] is False
        return constructor(transport=httpx.MockTransport(handler), **kwargs)
    with patch.object(speech.httpx, "AsyncClient", side_effect=make_client):
        yield


def test_services_are_explicit_scoped_and_change_invalidates_confirmation(place, services, monkeypatch):
    rows, path = services
    assert place["client"].get(ROUTE + "/providers").status_code in (401, 403)
    r = listing(place)
    assert r.status_code == 200 and "no-store" in r.headers["cache-control"]
    providers = r.json()["providers"]
    assert "test-provider-key" not in r.text and "/inference" not in r.text
    assert [row["id"] for row in providers] == ["local", "cloud"]
    assert providers[0]["destination"] == "http://speech:8080/"
    assert listing(place, "stranger").json()["providers"] == []
    with patch.object(speech, "transcribe") as send:
        assert submit(place, providers[0], who="stranger").status_code == 404
        rows[0]["endpoint"] = "https://elsewhere.invalid/service"
        path.write_text(json.dumps(rows))
        assert submit(place, providers[0]).status_code == 409
        monkeypatch.delenv("LAMB_TRANSCRIPTION_FILE")
        assert listing(place).json()["providers"] == []
        assert submit(place, providers[1]).status_code == 404
        send.assert_not_called()


@pytest.mark.parametrize("index,language", [(0, None), (0, "eu"), (1, "ca"), (1, None)])
def test_forward_only_the_recording_and_required_fields(place, services, index, language):
    before = services[1].read_bytes()
    provider = listing(place).json()["providers"][index]
    data = recording()
    def handle(request):
        assert request.method == "POST"
        assert str(request.url) == services[0][index]["endpoint"]
        assert request.headers.get("authorization") == ("Bearer test-provider-key" if index else None)
        assert "cookie" not in request.headers and "x-transcription-revision" not in request.headers
        header = "Content-Type: " + request.headers["content-type"] + "\r\n\r\n"
        parts = BytesParser(policy=default).parsebytes(header.encode() + request.content)
        fields = {}
        for part in parts.iter_parts():
            name = part.get_param("name", header="content-disposition")
            if name == "file":
                assert part.get_filename() == "recording.wav" and part.get_content_type() == "audio/wav"
            fields[name] = part.get_payload(decode=True)
        expected = {"response_format": b"json", "file": data}
        if index:
            expected["model"] = b"chosen-model"
        if language or not index:
            expected["language"] = (language or "auto").encode()
        assert fields == expected
        return httpx.Response(200, json={"text": "Bona tarda\nSegona línia", "private": "do not return"})
    with transport(handle):
        answer = submit(place, provider, content=data, language=language)
        assert answer.status_code == 200, answer.text
        assert answer.json() == {"text": "Bona tarda\nSegona línia"}
        assert "no-store" in answer.headers["cache-control"]
    assert services[1].read_bytes() == before


def test_no_provider_request_before_auth_format_and_byte_checks(place, services):
    provider = listing(place).json()["providers"][0]
    with patch.object(speech, "transcribe") as send:
        assert submit(place, provider, content=b"").status_code == 400
        assert submit(place, provider, kind="mp3").status_code == 415
        assert submit(place, provider, content=b"not wav input").status_code == 415
        assert submit(place, provider, language="ca-ES").status_code == 422
        assert submit(place, provider, content=recording(510000)).status_code == 413
        assert submit(place, provider, content=iter((b"x" * 999998, b"more"))).status_code == 413
        send.assert_not_called()


@pytest.mark.parametrize("status,expected", [(302,502), (401,502), (429,429), (413,413), (500,502), (200,502)])
def test_upstream_errors_are_private_and_never_redirect_or_retry(place, services, status, expected):
    provider = listing(place).json()["providers"][1]
    calls = []
    def handle(request):
        calls.append(request)
        return httpx.Response(status, content=b"private diagnostics", headers={"location": "https://other.invalid"})
    with transport(handle):
        reply = submit(place, provider)
    assert reply.status_code == expected
    assert "private" not in reply.text and "test-provider-key" not in reply.text
    assert len(calls) == 1


def test_invalid_config_and_empty_or_oversized_results(place, services):
    rows, path = services
    provider = listing(place).json()["providers"][0]
    with transport(lambda request: httpx.Response(200, json={"text": " "})):
        assert submit(place, provider).status_code == 422
    with transport(lambda request: httpx.Response(200, content=b"0" * (speech.MAX_RESPONSE + 1))):
        assert submit(place, provider).status_code == 502
    path.write_text(json.dumps(rows + rows))
    error = listing(place)
    assert error.status_code == 503 and "test-provider-key" not in error.text
    for bad in [{"endpoint": "file://local"}, {"endpoint": "https://x.invalid/?key=private"},
                {"endpoint": "http://untrusted.invalid/api"}, {"organizations": []}]:
        path.write_text(json.dumps([{**rows[1], **bad}]))
        assert listing(place).status_code == 503


def test_only_personal_active_creators_may_send(services, place):
    from types import SimpleNamespace
    from creator_interface.transcription_router import _providers
    org = place["orgs"]["home"]
    account = SimpleNamespace(organization={"id": org}, user={"organization_id": org, "user_type": "creator"})
    assert set(_providers(account)) == {"local", "cloud"}
    account.user["auth_provider"] = "team"
    assert not _providers(account)
    account.user.update(user_type="end_user", auth_provider="lti")
    assert not _providers(account)
    account.user.update(user_type="creator", auth_provider="lti")
    account.organization["status"] = "suspended"
    assert not _providers(account)
