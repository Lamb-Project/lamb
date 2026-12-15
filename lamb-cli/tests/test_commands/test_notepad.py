"""Notepad authoring on both supported Typer command surfaces."""
import json

import pytest
from typer.testing import CliRunner

from lamb_cli.main import app
from lamb_cli.prompt_filters import apply_prompt_filter_options

runner = CliRunner()
UID = "4" * 32
BOOK = {"id": UID, "name": "Fluids", "owner_name": "Ada", "is_shared": False, "is_owner": True,
        "revision": 4, "page_count": 1, "pages": [{"title":"Water","text":"Measure the water."}]}


def run(*args):
    result = runner.invoke(app, ["notepad", *args, "-o", "json"])
    assert result.exit_code == 0, (result.exception, result.output)
    return json.loads(result.output)


def test_create_ordered_pages_and_show_titles_only(httpx_mock, mock_token):
    httpx_mock.add_response(json=BOOK)
    result = run("create", "Fluids", "--pages", json.dumps(BOOK["pages"]))
    assert result["titles"] == ["Water"] and "pages" not in result and result["id"] == UID
    request = httpx_mock.get_request()
    assert request.method == "POST" and request.url.path == "/creator/notepads"
    assert json.loads(request.content) == {"name": "Fluids", "pages": BOOK["pages"]}


def test_list_and_read_a_page_by_number(httpx_mock, mock_token):
    httpx_mock.add_response(json={"items": [BOOK], "total": 21})
    httpx_mock.add_response(json=BOOK)
    assert run("list", "--search", "A & B","--page","2")["total"] == 21
    assert run("get",UID,"--page","1")["page"]["text"] == "Measure the water."
    assert dict(httpx_mock.get_requests()[0].url.params) == {"search":"A & B","page":"2","per_page":"20"}


def test_append_retains_order_and_compares_revision(httpx_mock, mock_token):
    extra = {"title":"Steam", "text":"Measure the volume."}
    pages = [*BOOK["pages"],extra]
    httpx_mock.add_response(json=BOOK)
    httpx_mock.add_response(json={**BOOK, "revision":5, "page_count":2, "pages":pages})
    result = run("add-page",UID,"--title",extra["title"],"--text",extra["text"],"--revision","4")
    assert result["revision"] == 5 and result["titles"] == ["Water","Steam"]
    update = httpx_mock.get_requests()[1]
    assert update.method == "PUT" and update.url.path == "/creator/notepads/" + UID
    assert json.loads(update.content) == {"name":"Fluids","revision":4,"pages":pages}


@pytest.mark.parametrize("changes", [{"revision":6},{"is_owner":False}])
def test_cannot_append_to_stale_or_read_only_book(httpx_mock, mock_token, changes):
    httpx_mock.add_response(json={**BOOK,**changes})
    result = runner.invoke(app, ["notepad","add-page",UID,"--title","T","--text","X","--revision","4"])
    assert result.exit_code == 2 and len(httpx_mock.get_requests()) == 1


def test_bind_and_preview_without_losing_prompt_or_editing_metadata(httpx_mock, mock_token):
    prompt = "{{PAGE:fluids:{{RANDOM:1-1}}}}"
    httpx_mock.add_response(json={"assistant_id":8})
    result = runner.invoke(app, ["assistant","create","Quiz","--notepad","fluids="+UID,
        "--connector","bypass","--llm","debug-bypass","--random-filter","--system-prompt",prompt])
    assert result.exit_code == 0, result.output
    creation = json.loads(httpx_mock.get_requests()[0].content)
    metadata = json.loads(creation["metadata"])
    original = metadata["prompt_filters"]["items"]
    assert [f["type"] for f in original] == ["random","page"]
    assert original[-1]["options"]["notepads"] == {"fluids":UID}
    assert creation["system_prompt"] == prompt
    metadata["other_option"] = 17
    httpx_mock.add_response(json={**creation,"metadata":json.dumps(metadata)})
    httpx_mock.add_response(json={"message":"Updated"})
    result = runner.invoke(app, ["assistant","update","8","--notepad","fluids="+UID])
    assert result.exit_code == 0, result.output
    updated = json.loads(json.loads(httpx_mock.get_requests()[2].content)["metadata"])
    assert updated["other_option"] == 17 and updated["prompt_filters"]["items"] == original
    httpx_mock.add_response(json=creation)
    httpx_mock.add_response(json={"system_prompt":"Measure the water.","assigned_pages":[{"title":"Water","number":1}]})
    result = runner.invoke(app, ["assistant","preview-filters","8"])
    assert result.exit_code == 0 and "Water" in result.output


def test_existing_page_filter_stays_last_and_cannot_be_rebound_by_accident():
    data = apply_prompt_filter_options({},notepad="notes="+UID)
    assert apply_prompt_filter_options(data,random_filter=True)["prompt_filters"]["items"][0]["type"] == "random"
    for binding in ["x", "a="+UID+",a="+UID, "notes="+"a"*32]:
        with pytest.raises(ValueError):
            apply_prompt_filter_options(data,notepad=binding)
    with pytest.raises(ValueError):
        apply_prompt_filter_options(data,notepad="x="+UID, definition="null")
