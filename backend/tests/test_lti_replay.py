"""An LTI launch is usable once and for a few minutes.

A signed launch is a form: whoever saw one can post it again. The time of signing and the
number used once travel inside the signature, so a copy cannot change them. These tests sign
real launches and send them through the three launch routes.
"""
import time
import uuid

import pytest

from lamb import lti_security
from tests.test_lti_security import (CREATOR_URL, KEY, LEGACY_URL, STRONG, UNIFIED_URL,  # noqa: F401
                                     creator_client, legacy, signed, unified)

NOW = 1_797_000_000


@pytest.fixture(autouse=True)
def empty_memory(monkeypatch):
    monkeypatch.delenv(lti_security.MAX_AGE_ENV, raising=False)
    # Both the entries and the pruning clock belong to this test's simulated time.
    monkeypatch.setattr(lti_security, "_seen", {})
    monkeypatch.setattr(lti_security, "_pruned_at", 0.0)


def launch(age=0, nonce=None, key=KEY):
    return {"oauth_consumer_key": key, "oauth_timestamp": str(NOW - age), "oauth_nonce": nonce or uuid.uuid4().hex}


# --------------------------------------------------------------------------- the rule itself

def test_a_launch_just_signed_is_accepted_once():
    one = launch()
    assert lti_security.stale_launch(one, now=NOW) is None
    assert lti_security.stale_launch(one, now=NOW + 5) == "it was already used"


@pytest.mark.parametrize("age,accepted", [(0, True), (599, True), (600, True), (601, False), (3600, False),
                                           (86400 * 80, False)])
def test_a_launch_older_than_ten_minutes_is_refused(age, accepted):
    answer = lti_security.stale_launch(launch(age=age), now=NOW)
    assert (answer is None) is accepted
    if not accepted:
        assert f"signed {age} seconds ago" in answer


def test_a_clock_that_runs_ahead_is_tolerated_for_five_minutes_and_named_beyond():
    assert lti_security.stale_launch(launch(age=-300), now=NOW) is None
    answer = lti_security.stale_launch(launch(age=-301), now=NOW)
    assert "in the future" in answer and "clocks" in answer


@pytest.mark.parametrize("fields", [
    {"oauth_nonce": "n"},
    {"oauth_timestamp": "", "oauth_nonce": "n"},
    {"oauth_timestamp": "yesterday", "oauth_nonce": "n"},
    {"oauth_timestamp": "17970000oo", "oauth_nonce": "n"},
])
def test_a_launch_without_a_usable_time_is_refused(fields):
    assert "oauth_timestamp" in lti_security.stale_launch({"oauth_consumer_key": KEY, **fields}, now=NOW)


def test_a_launch_without_a_number_is_refused():
    assert "oauth_nonce" in lti_security.stale_launch({"oauth_consumer_key": KEY, "oauth_timestamp": str(NOW)}, now=NOW)


def test_the_same_number_from_another_consumer_or_another_second_is_another_launch():
    assert lti_security.stale_launch(launch(nonce="shared"), now=NOW) is None
    assert lti_security.stale_launch(launch(nonce="shared", key="another-consumer"), now=NOW) is None
    assert lti_security.stale_launch(launch(nonce="shared", age=1), now=NOW) is None
    assert lti_security.stale_launch(launch(nonce="shared"), now=NOW) == "it was already used"


def test_the_window_is_set_by_the_deployment_and_zero_turns_the_check_off(monkeypatch):
    monkeypatch.setenv(lti_security.MAX_AGE_ENV, "60")
    assert lti_security.stale_launch(launch(age=61), now=NOW)
    assert lti_security.stale_launch(launch(age=60), now=NOW) is None
    monkeypatch.setenv(lti_security.MAX_AGE_ENV, "0")
    old = launch(age=86400)
    assert lti_security.stale_launch(old, now=NOW) is None
    assert lti_security.stale_launch(old, now=NOW) is None
    monkeypatch.setenv(lti_security.MAX_AGE_ENV, "ten minutes")
    assert lti_security.max_launch_age() == lti_security.DEFAULT_MAX_AGE
    monkeypatch.setenv(lti_security.MAX_AGE_ENV, "-5")
    assert lti_security.max_launch_age() == 0


def test_the_memory_forgets_a_number_only_when_its_launch_could_no_longer_pass():
    one = launch()
    assert lti_security.stale_launch(one, now=NOW) is None
    forgotten_at = NOW + lti_security.DEFAULT_MAX_AGE + lti_security.MAX_CLOCK_AHEAD + 61
    assert lti_security.stale_launch(launch(age=-forgotten_at + NOW), now=forgotten_at) is None
    assert (KEY, NOW, one["oauth_nonce"]) not in lti_security._seen
    # By then the copy is refused for its age.
    assert "seconds ago" in lti_security.stale_launch(one, now=forgotten_at)


def test_a_full_memory_refuses_instead_of_forgetting(monkeypatch):
    monkeypatch.setattr(lti_security, "_SEEN_LIMIT", 3)
    for _ in range(3):
        assert lti_security.stale_launch(launch(), now=NOW) is None
    assert "too many" in lti_security.stale_launch(launch(), now=NOW)


# --------------------------------------------------------------------------- through the routes

STALE_PAGE = "was already used or is more than a few minutes old"


def refused_as_stale(answer):
    """The unified and the creator launch answer a person with a page (#586); the page for this refusal."""
    return answer.status_code == 401 and STALE_PAGE in answer.text and "location" not in answer.headers

def test_a_copied_launch_does_not_enter_a_second_time(unified):
    form = signed(UNIFIED_URL, STRONG, roles="Instructor")
    first = unified.post("/v1/lti/launch", data=form)
    assert first.status_code == 403 and "reached the admission check" in first.text
    again = unified.post("/v1/lti/launch", data=form)
    assert refused_as_stale(again), again.text
    assert "token" not in again.text


def test_a_launch_kept_for_an_hour_does_not_enter(unified, caplog):
    caplog.set_level("WARNING", logger="lamb.lti_router")
    form = signed(UNIFIED_URL, STRONG, roles="Instructor", oauth_timestamp=str(int(time.time()) - 3600))
    answer = unified.post("/v1/lti/launch", data=form)
    assert refused_as_stale(answer), answer.text
    assert any("seconds ago" in record.getMessage() for record in caplog.records)


def test_an_unsigned_request_cannot_fill_the_memory_or_learn_the_time_rule(unified):
    form = signed(UNIFIED_URL, "not-the-secret-of-this-server", oauth_timestamp=str(int(time.time()) - 3600))
    answer = unified.post("/v1/lti/launch", data=form)
    assert answer.status_code == 401
    assert "do not have the same secret" in answer.text and STALE_PAGE not in answer.text
    fresh = signed(UNIFIED_URL, "not-the-secret-of-this-server")
    unified.post("/v1/lti/launch", data=fresh)
    assert lti_security._seen == {}


def test_a_copied_creator_launch_does_not_enter_a_second_time(monkeypatch):
    client = creator_client(monkeypatch, STRONG)
    old = signed(CREATOR_URL, STRONG, oauth_timestamp=str(int(time.time()) - 3600))
    answer = client.post("/v1/lti_creator/launch", data=old)
    assert refused_as_stale(answer), answer.text


def test_a_copied_assistant_link_launch_does_not_enter(legacy, monkeypatch):
    monkeypatch.setenv("LTI_SECRET", STRONG)
    old = signed(LEGACY_URL, STRONG, oauth_timestamp=str(int(time.time()) - 3600))
    answer = legacy.post("/v1/lti_users/lti", data=old)
    assert answer.status_code == 401 and answer.json()["detail"] == lti_security.STALE_LAUNCH_DETAIL
