"""The chat completions endpoint never writes the caller's bearer token (#c5612fda) or the conversation text (#599)
to the log, even at DEBUG."""
import asyncio
import io
import json
import logging
from contextlib import redirect_stdout
from unittest.mock import patch

from fastapi import HTTPException
from starlette.requests import Request

import main

TOKEN = "lamb-secret-token-0123456789abcdefXYZ"


def _request(body, content_type: bytes = b"application/json") -> Request:
    raw = body if isinstance(body, bytes) else json.dumps(body).encode()
    scope = {
        "type": "http", "method": "POST", "path": "/v1/chat/completions", "query_string": b"",
        "headers": [(b"authorization", f"Bearer {TOKEN}".encode()), (b"content-type", content_type),
                    (b"user-agent", b"pytest")],
        "server": ("testserver", 80), "scheme": "http", "client": ("testclient", 1),
    }
    sent = {"done": False}

    async def receive():
        if sent["done"]:
            return {"type": "http.disconnect"}
        sent["done"] = True
        return {"type": "http.request", "body": raw, "more_body": False}

    return Request(scope, receive)


def test_bearer_token_never_reaches_the_log_at_debug():
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setLevel(logging.DEBUG)
    loggers = [logging.getLogger(), main.logger, main.multimodal_logger]
    levels = [lg.level for lg in loggers]
    for lg in loggers:
        lg.addHandler(handler)
        lg.setLevel(logging.DEBUG)
    printed = io.StringIO()
    try:
        # Stop right after the request has been logged: the assistant lookup fails.
        with patch.object(main, "_resolve_facade_identity", return_value={"kind": "system"}), \
             patch.object(main, "helper_get_assistant_id", side_effect=HTTPException(status_code=404, detail="stop")), \
             redirect_stdout(printed):
            try:
                asyncio.run(main.generate_openai_chat_completion(
                    _request({"model": "lamb_assistant.1", "messages": [{"role": "user", "content": "hi"}]})))
            except HTTPException:
                pass
    finally:
        for lg, level in zip(loggers, levels):
            lg.removeHandler(handler)
            lg.setLevel(level)
    written = stream.getvalue() + printed.getvalue()
    assert "NEW CHAT COMPLETIONS REQUEST" in written, "the debug log of the request ran"
    assert TOKEN not in written
    assert TOKEN[:10] not in written


STUDENT_TEXT = "my-private-essay-about-grandmother-7731"


def _capture(run):
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setLevel(logging.DEBUG)
    loggers = [logging.getLogger(), main.logger, main.multimodal_logger]
    levels = [lg.level for lg in loggers]
    for lg in loggers:
        lg.addHandler(handler)
        lg.setLevel(logging.DEBUG)
    printed = io.StringIO()
    try:
        with redirect_stdout(printed):
            run()
    finally:
        for lg, level in zip(loggers, levels):
            lg.removeHandler(handler)
            lg.setLevel(level)
    return stream.getvalue() + printed.getvalue()


def _through_to_the_assistant(request):
    async def answer(**_kwargs):
        return {"choices": []}
    import lamb.completions.conversation_bridge as bridge
    with patch.object(main, "_resolve_facade_identity", return_value={"kind": "system"}), \
         patch.object(main, "helper_get_assistant_id", return_value="1"), \
         patch.object(bridge, "facade_conversation", return_value=None), \
         patch.object(bridge, "facade_prompt_context", side_effect=lambda t, a, c: (None, False, t["messages"])), \
         patch.object(main, "run_lamb_assistant", side_effect=answer) as called:
        asyncio.run(main.generate_openai_chat_completion(request))
    assert called.called, "the request reached the assistant"


def test_json_request_text_never_reaches_the_log_at_debug():
    body = {"model": "lamb_assistant.1", "messages": [{"role": "user", "content": STUDENT_TEXT}]}
    written = _capture(lambda: _through_to_the_assistant(_request(body)))
    assert "JSON REQUEST DETECTED" in written
    assert STUDENT_TEXT not in written


def test_multipart_request_text_never_reaches_the_log_at_debug():
    data = json.dumps({"model": "lamb_assistant.1", "messages": [{"role": "user", "content": STUDENT_TEXT}]})
    raw = ("--B\r\nContent-Disposition: form-data; name=\"data\"\r\n\r\n" + data + "\r\n--B--\r\n").encode()
    written = _capture(lambda: _through_to_the_assistant(_request(raw, b"multipart/form-data; boundary=B")))
    assert "MULTIPART REQUEST DETECTED" in written
    assert STUDENT_TEXT not in written
