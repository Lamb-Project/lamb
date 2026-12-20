"""A Team test has one activity record, even when the provider could not answer."""
import json

import pytest
from fastapi.responses import JSONResponse, StreamingResponse

from creator_interface import learning_assistant_proxy as proxy
from tests.test_admin_keys import place
from tests.test_teams import call
from tests.test_team_workspace import create, pair


@pytest.mark.parametrize("stream,status,raised", [
    (True, 200, False),
    (False, 200, False),
    (True, 502, False),
    (False, 503, False),
    (True, 500, True),
    (False, 500, True),
])
def test_one_history_entry_with_the_returned_http_status(place, monkeypatch, stream, status, raised):
    team, _, member = pair(place)
    aid = create(place, member)

    async def simulated_reply(**kwargs):
        if raised:
            raise RuntimeError("Simulated unavailable provider")
        if stream and status == 200:
            return StreamingResponse(iter([b"data: [DONE]\n\n"]), media_type="text/event-stream")
        return JSONResponse({"result": "sample provider output"}, status_code=status)

    monkeypatch.setattr(proxy, "run_lamb_assistant", simulated_reply)
    result = place["client"].post(
        f"/creator/assistant/{aid}/chat/completions",
        headers=member,
        json={"messages": [{"role": "user", "content": "temporary sample question"}], "stream": stream},
    )
    assert result.status_code == status
    events = [entry for entry in call(place, f"/{team}/history").json() if entry["event"] == "proxy_assistant_chat"]
    assert [entry["status"] for entry in events] == [status]
    assert events[0]["resource"] == str(aid)
    assert "sample" not in json.dumps(events)
