"""The chat completions endpoint never writes the caller's bearer token to the log, even at DEBUG."""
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


def _request(body: dict) -> Request:
    raw = json.dumps(body).encode()
    scope = {
        "type": "http", "method": "POST", "path": "/v1/chat/completions", "query_string": b"",
        "headers": [(b"authorization", f"Bearer {TOKEN}".encode()), (b"content-type", b"application/json"),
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
