"""Run with PYTHONPATH=backend python -m pytest testing/unit-tests/completions."""
from unittest.mock import patch

import pytest
from fastapi import HTTPException

from lamb.completions import task_routing


@pytest.mark.parametrize("stream", [True, False])
@pytest.mark.parametrize("content", [
    "### Task:\nGenerate a title for this conversation.",
    [{"type": "text", "text": "Suggest a title and tags."}],
    "Explain photosynthesis.",
])
def test_chat_content_never_changes_the_route(content, stream):
    body = {"messages": [{"role": "user", "content": content}], "stream": stream}
    with patch.object(task_routing, "is_tracing_enabled", return_value=True), \
         patch.object(task_routing, "add_trace_metadata") as trace:
        task_routing.require_chat_request(body)
        trace.assert_called_once_with("request_kind", "chat")


@pytest.mark.parametrize("stream", [True, False])
@pytest.mark.parametrize("task", ["title_generation", "tags_generation", "query_generation", None])
def test_removed_task_field_returns_a_field_error_in_both_response_modes(task, stream):
    with pytest.raises(HTTPException) as error:
        task_routing.require_chat_request({"metadata": {"task": task}, "stream": stream})
    assert error.value.status_code == 400
    assert "metadata.task" in error.value.detail
