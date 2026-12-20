"""Role checks that consume a continuation should not produce a new identical page."""
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from lamb.moodle.runs import RunStore
from tests.test_moodle_resume import LargeFixture, execute
from tests.test_moodle_tasks import store


@pytest.mark.parametrize("limit", [3, 4, 5])
def test_slow_course_checks_keep_the_same_handle_and_never_waive_revalidation(tmp_path, limit):
    raw = LargeFixture((1, 40))
    first = execute(tmp_path, raw, max_calls=15)
    ident = first["result_id"]
    vault = store(tmp_path)
    initial = vault.read(ident)
    runs = RunStore(vault)
    assert {p["course_id"] for p in initial["posts"]} == {1, 2}
    for _ in range(2):
        before = len(raw.calls)
        with pytest.raises(ValueError, match="--course"):
            execute(tmp_path, raw, ident, max_calls=limit)
        assert len(raw.calls) == before + limit
        assert sum(name == "core_user_get_course_user_profiles" for name, _ in raw.calls[before:]) == 2
        item = runs.listing()["runs"][0]
        assert item["result_id"] == ident and "--course" in item["notice"]
        assert item["steps_used"] == 2 and not item["finished"]
        run = runs.read(first["run"]["id"])
        assert run["state"]["calls"] == len(raw.calls) and ident not in run["next_results"]
        assert vault.read(ident) == initial

    # A permission change between attempts must still block the whole result.
    raw.student.add(1)
    with pytest.raises(PermissionError, match="whole result is withheld"):
        execute(tmp_path, raw, ident)
    raw.student.clear()

    final = execute(tmp_path, raw, ident)
    assert final["coverage"]["complete"] and final["run"]["step"] == 2
    assert {p["id"] for p in vault.read(final["result_id"])["posts"]} == raw.expected
    assert final["budget"]["total_requests_used"] == len(raw.calls)
    assert vault.read(ident) == initial
    assert "notice" not in runs.listing()["runs"][0]
    assert execute(tmp_path, raw, ident)["result_id"] == final["result_id"]


def test_slow_repeated_role_checks_still_respect_the_overall_request_limit(tmp_path):
    raw = LargeFixture((1, 40))
    first = execute(tmp_path, raw, max_calls=15)
    ident = first["result_id"]
    with patch("lamb.moodle.runs.MAX_RUN_CALLS", 22):
        for _ in range(2):
            with pytest.raises(ValueError, match="--course"):
                execute(tmp_path, raw, ident, max_calls=3)
        with pytest.raises(PermissionError, match="Result withheld"):
            execute(tmp_path, raw, ident)
    assert len(raw.calls) == 22
    final = execute(tmp_path, raw, ident)
    assert final["budget"]["stopped_reason"] == "run_request_limit"
    assert not final["coverage"]["complete"] and not final["continue_command"]


def test_verification_that_uses_the_remaining_time_resumes_only_after_progress(tmp_path):
    raw = LargeFixture((1, 40))
    first = execute(tmp_path, raw, max_calls=15)
    handle = first["result_id"]
    clock = SimpleNamespace(now=0.0)
    original = raw.call

    def slow(name, **kwargs):
        if name == "core_user_get_course_user_profiles":
            clock.now += 46
        return original(name, **kwargs)

    before = len(raw.calls)
    with patch.object(raw, "call", slow), patch("lamb.moodle.forum_activity.time",
                                               SimpleNamespace(monotonic=lambda: clock.now)):
        with pytest.raises(ValueError, match="--course") as problem:
            execute(tmp_path, raw, handle)
    assert len(raw.calls) == before + 3
    assert "posts" not in str(problem.value)
    result = execute(tmp_path, raw, handle, max_calls=6)
    assert result["coverage"]["posts_found"] > first["coverage"]["posts_found"]
    assert result["result_id"] != handle and result["continue_command"]
    assert "notice" not in RunStore(store(tmp_path)).listing()["runs"][0]
