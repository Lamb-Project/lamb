"""Show the course location of every file without changing durable document identities."""
import copy
from unittest.mock import patch

import pytest
import respx

from lamb.aac.liteshell.shell import prepare_command
from lamb.moodle import document_sources as docs
from lamb.moodle.import_review import render_review
from lamb.moodle.imports import store_for_runtime
from tests.moodle_library import LIBRARY
from tests.test_moodle_folders import folder, listed
from tests.test_moodle_store import stores


def test_locations_share_a_single_bounded_moodle_request():
    sections = [
        {"id": 11, "name": "Week 2", "modules": [
            {"id": 30, "name": "Readings", "modname": "subsection", "customdata": '{"sectionid":12}'}]},
        {"id": 12, "name": "Readings", "modules": [
            {"id": 31, "name": "Lesson", "modname": "resource"}]}]
    loc = {}
    with patch.object(docs.CourseService, "call", return_value=sections) as request:
        found = docs.modules(None, 42, locations=loc)
    request.assert_called_once_with("core_course_get_contents", courseid=42)
    assert [row["id"] for row in found] == [30, 31]
    assert loc[31] == {"parent": "Week 2", "section": "Readings", "module": "Lesson"}
    assert loc[30] == {"parent": "", "section": "Week 2", "module": "Readings"}


def review_folder(runtime):
    listed(runtime)
    command = f"moodle import course 10 --module 22 --library {LIBRARY}"
    key, _, params, _ = prepare_command(command)
    return params, runtime.prepare_import(key.removeprefix("moodle."), params)


@pytest.mark.parametrize("language,page,book", [
    ("en", "Moodle page", "Moodle book"), ("ca", "Pàgina de Moodle", "Llibre de Moodle"),
    ("es", "Página de Moodle", "Libro de Moodle"), ("eu", "Moodleko orria", "Moodleko liburua")
])
@respx.mock
def test_each_item_gets_its_location_type_and_exact_path(folder, language, page, book):
    runtime, _, _ = folder
    _, review = review_folder(runtime)
    assert review["locations"] == {"22": {"parent": "", "section": "Section", "module": "Readings"}}
    text = render_review(review, language)
    for row in review["files"]:
        line = next(line for line in text.splitlines() if row["path"] in line and str(row["bytes"]) in line)
        assert "Section / Readings" in line and "#22" in line
        assert row["path"].split(".")[-1].upper() in line
    review["locations"]["22"] = dict(parent="Week\n2", section="Readings", module="The forest")
    for item, kind in zip(review["files"], ["page", "book"]):
        item["source"]["kind"] = kind
        item["path"] = "The forest"
        item["filename"] = "The forest.md"
    text = render_review(review, language)
    assert "Week 2 / Readings / The forest" in text
    assert "The forest.md" in text and page in text and book in text
    assert "https://" not in text


@pytest.mark.parametrize("mode", ["original", "moved"])
@respx.mock
def test_recheck_locations_on_approval(folder, mode):
    runtime, _, _ = folder
    params, review = review_folder(runtime)
    store = store_for_runtime(runtime)
    key = review["review_id"]
    ticket = store.get("reviews", key)
    if mode == "moved":
        ticket["review"]["locations"]["22"]["section"] = "Another week"
    store.put("reviews", key, ticket)
    approved = copy.deepcopy(ticket["review"])
    if mode == "moved":
        with pytest.raises(PermissionError, match="changed after review"):
            runtime.execute("import.course", params, confirmed=True, review=approved)
    else:
        prepared = runtime.execute("import.course", params, confirmed=True, review=approved)
        assert len(prepared.children) == 3
        assert all("locations" not in item["review"] for item in prepared.children)


@respx.mock
def test_basic_plan_shows_the_review_without_internal_operation_names(folder):
    from lamb.aac.approvals import render_details
    rt, _, _ = folder
    listed(rt)
    command = 'moodle import course 10 --module 22 --new-library "Guías" --description "Material docente"'
    _, _, params, _ = prepare_command(command)
    review = rt.prepare_import('import.course', params)
    step = {'title': 'Importar', 'command': command, 'review': review}
    action = {'plan': {'title': 'Guías', 'steps': [step], 'tool_estimate': 1, 'assistant_calls': 0}}
    basic = render_details(action, 'es', False)
    assert 'Biblioteca Guías' in basic and 'Material docente' in basic and 'Readings' in basic
    assert 'moodle.import.course' not in basic and '--module' not in basic
    assert command in render_details(action, 'es', True)
