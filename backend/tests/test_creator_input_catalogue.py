"""Exercise the audit against the current Creator router, without calling any endpoint."""
import json
import re

from fastapi import FastAPI
from fastapi.routing import APIRoute
import pytest

from creator_interface.main import router
from scripts.creator_input_contracts import CATALOG, field, render


@pytest.fixture(scope="module")
def routes():
    app = FastAPI()
    app.include_router(router, prefix="/creator")
    return [r for r in app.routes if isinstance(r, APIRoute)]


def review():
    return json.loads(CATALOG.read_text(encoding="utf-8"))


def test_covers_all_registered_creator_operations_once(routes):
    report = render(routes, review())
    expected = {f"{method} {r.path_format.removeprefix('/creator/')}" for r in routes for method in r.methods}
    rows = re.findall(r"^\| `((?:GET|DELETE|PUT|POST|PATCH) [^`]+)` \|", report, re.M)
    assert set(rows) == expected
    assert len(rows) == len(expected)
    assert "JSON assistant defaults" in report
    assert "set_execution" in report
    assert "No body" in report
    assert "get_organization_assistant_defaults" in report


def test_new_dynamic_writes_need_a_review(routes):
    catalog = review()
    del catalog["manual"]["PUT admin/lti-global-config"]
    with pytest.raises(ValueError, match="Review the input contract"):
        render(routes, catalog)


def test_new_modules_need_a_review(routes):
    catalog = review()
    del catalog["areas"]["creator_interface.assistant_router"]
    with pytest.raises(ValueError, match="Add an input review"):
        render(routes, catalog)


def test_nested_types_bounds_and_sensitive_defaults():
    args = field({"type": "array", "items": {"type": "integer", "minimum": 1}, "minItems": 1}, "ids")
    assert args == "ids? [integer >= 1] items >= 1"
    assert field({"type": "boolean", "default": False}, "enabled") == "enabled? boolean = false"
    assert "example_value" not in field({"type": "string", "default": "example_value"}, "api_key")
    assert "example_value" not in field({"type": "string", "example": "example_value"}, "name")


def test_inline_render_does_not_depend_on_checkout_links(routes):
    report = render(routes, review(), links=False)
    assert "../backend/" not in report and "../frontend/" not in report
    assert "create_assistant_directly" in report
