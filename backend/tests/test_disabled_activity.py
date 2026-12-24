"""Disabling a learning activity takes effect on the next local request."""
import json

import pytest
from fastapi import HTTPException

from lamb import activity_access, lti_router
from lamb.modules.file_evaluation import launch
from tests.test_activity_access import env, grant
from tests.test_lti_one_installation import SCHOOL, lms
from tests.test_lti_onboarding import INSTANCE


def session(activity):
    return lti_router._create_dashboard_jwt(activity,
        {"email": "Activity owner@example.test", "display_name": "Teacher"}, "teacher-1", lms_instance=INSTANCE)


def disable(db, activity_id):
    with db.get_connection() as c:
        c.execute("UPDATE T_lti_activities SET status='archived' WHERE id=?", (activity_id,))


def test_open_dashboard_stops_at_local_disablement(env):
    activity = activity_access.activity_by_id(env.db, 1)
    grant(env, 1, 1)
    token = session(activity)
    params = {"token": token, "resource_link_id": "resource-1"}
    assert env.client.get("/lti/dashboard/info", params=params).status_code == 200
    disable(env.db, 1)
    for endpoint in ("info", "stats", "students", "chats", "chats/1", "chats/export"):
        response = env.client.get("/lti/dashboard/" + endpoint, params=params)
        assert response.status_code == 403, endpoint
    assert env.client.post("/lti/reconfigure", data=params).status_code == 403
    assert env.client.post("/activities/1/open").status_code == 404


def test_grading_views_and_an_unopened_launch_stop_together(env):
    from urllib.parse import parse_qs, urlparse
    activity = activity_access.activity_by_id(env.db, 2)
    grant(env, 2, 1)
    token = session(activity)
    page = urlparse(launch.page_url(env.db, "", 2, token, instructor=True))
    data = {"ticket": parse_qs(page.fragment)["launch"][0], "view": parse_qs(page.query)["view"][0]}
    headers = {"Authorization": "Bearer " + token}
    assert env.client.get("/fe/activities/2/view", headers=headers).status_code == 200
    disable(env.db, 2)
    assert env.client.get("/fe/activities/2/view", headers=headers).status_code == 403
    assert env.client.post("/fe/activities/2/session", data=data).status_code == 403
    assert env.client.post("/fe/activities/2/grades/sync", headers=headers).status_code == 403


def test_a_reused_resource_link_does_not_restore_an_old_dashboard(env):
    activity = activity_access.activity_by_id(env.db, 1)
    token = session(activity)
    with env.db.get_connection() as c:
        c.execute("UPDATE T_lti_activities SET id=81 WHERE id=1")
    assert env.client.get("/lti/dashboard/info",
        params={"token": token, "resource_link_id": "resource-1"}).status_code == 403


@pytest.mark.parametrize("version", ["1.1", "1.3"])
@pytest.mark.parametrize("teacher", [False, True])
def test_archived_activity_refuses_launch_before_writing_course_or_grade_information(lms, version, teacher):
    aid = lms.activity("57", json.dumps(["1.1", SCHOOL]))
    disable(lms.db, aid)
    before = lms.db.get_lti_activity_by_resource_link("57")
    via = lms.on11 if version == "1.1" else lms.on13
    res = via("57", teacher=teacher)
    assert lms.db.get_lti_activity_by_resource_link("57") == before
    assert not lms.db.count("activity_instructors")
    assert res.status_code == 403 and "location" not in res.headers


def test_disabling_between_lookup_and_recording_leaves_the_course_unchanged(env):
    early = activity_access.activity_by_id(env.db, 1)
    disable(env.db, 1)
    before = activity_access.activity_by_id(env.db, 1)
    with pytest.raises(HTTPException) as exc:
        activity_access.record_launch(env.db, early, {"lti_lms_user_id": "teacher-1",
            "lti_lms_instance": INSTANCE, "lti_context_title": "A different course"})
    assert exc.value.status_code == 403
    assert activity_access.activity_by_id(env.db, 1) == before
    assert not env.db.count("activity_instructors")
