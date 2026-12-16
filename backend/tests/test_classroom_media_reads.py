"""An activity reads media settings from its own connection, including inside the upload guard."""
from contextlib import closing
import json

import pytest

from lamb import media_policy
from lamb.database_manager import LambDatabaseManager
from lamb.modules.chat import student
from tests.test_student_uploads import enter, place, LIMIT


def test_history_reads_settings_once_and_groups_tutor_capabilities(place, monkeypatch):
    url = enter(place, "policy-learner") + "/history"
    connections, settings, tutors = [], [], []

    def query(sql):
        text = sql.lower()
        if "organizations" in text and "config" in text:
            settings.append(1)
        if "assistants" in text and "api_callback" in text.strip().split(" from ")[0]:
            tutors.append(1)

    original = LambDatabaseManager.get_connection

    def counted(self, **kwargs):
        c = original(self, **kwargs)
        c.set_trace_callback(query)
        connections.append(1)
        return c

    with monkeypatch.context() as checks:
        checks.setattr(LambDatabaseManager, "get_connection", counted)
        reply = place["client"].get(url)
    assert reply.status_code == 200
    uploads = reply.json()["uploads"]
    assert uploads["pictures"] == [place["sees"]]
    assert uploads["assistant_limits"] == {str(place[name]): LIMIT for name in ("sees", "blind")}
    # Allow one connection for checking the session and one for the activity.
    assert len(connections) <= 2
    assert len(settings) == len(tutors) == 1


def test_upload_guard_sees_its_own_transaction_and_never_commits_it(place):
    db, p, aid = place["db"], place["db"].table_prefix, place["activity"]["id"]
    owned = {"assistant_id": place["sees"], "archived": False}
    with closing(db.get_connection()) as c:
        c.execute("BEGIN IMMEDIATE")
        changed = {"features": {"student_uploads": True}, "upload_limit_bytes": 17}
        c.execute(f"UPDATE {p}organizations SET config=? WHERE id=?", (json.dumps(changed), place["org"]))
        assert student._check_file_policy(c, p, aid, owned)["limit_bytes"] == 17
        c.execute(f"UPDATE {p}organizations SET config='{{}}' WHERE id=?", (place["org"],))
        with pytest.raises(student.HTTPException) as off:
            student._check_file_policy(c, p, aid, owned)
        assert off.value.status_code == 403
        assert c.in_transaction
        c.rollback()
        assert student._check_file_policy(c, p, aid, owned)["limit_bytes"] == LIMIT


def test_activity_uses_current_host_sites_limits_and_stricter_tutor_cap(place):
    db, p, aid = place["db"], place["db"].table_prefix, place["activity"]["id"]
    assigned = [{"id": place[name]} for name in ("sees", "blind")]
    with closing(db.get_connection()) as c:
        c.execute("BEGIN IMMEDIATE")
        host = {"features": {"student_uploads": True}, "media_sites_extra": ["host.example", "site.example"]}
        system = {"media_sites": ["site.example"], "upload_limit_bytes": 800, "max_upload_bytes": 600}
        c.execute(f"UPDATE {p}organizations SET config=? WHERE slug='lamb'", (json.dumps(system),))
        c.execute(f"UPDATE {p}organizations SET config=? WHERE id=?", (json.dumps(host), place["org"]))
        c.execute(f"UPDATE {p}assistants SET api_callback=? WHERE id=?", (json.dumps({
            "attachment_limit_bytes": 350, "capabilities": {"vision": True}}), place["sees"]))
        c.execute(f"UPDATE {p}assistants SET api_callback=? WHERE id=?", (json.dumps({
            "attachment_limit_bytes": -1, "capabilities": "invalid"}), place["blind"]))
        uploads, sites = student._media(c, p, aid, assigned)
        assert uploads["enabled"] and uploads["limit_bytes"] == 600
        assert uploads["assistant_limits"] == {place["sees"]: 350, place["blind"]: 0}
        assert uploads["pictures"] == [place["sees"]]
        assert sites == ["host.example", "site.example"]
        system["upload_limit_bytes"] = 150
        system["media_sites"] = []
        c.execute(f"UPDATE {p}organizations SET config=? WHERE slug='lamb'", (json.dumps(system),))
        uploads, sites = student._media(c, p, aid, assigned)
        assert uploads["assistant_limits"][place["sees"]] == 150
        assert sites == sorted(host["media_sites_extra"])
        system["site_upload_limit_bytes"] = 220
        c.execute(f"UPDATE {p}organizations SET config=? WHERE slug='lamb'", (json.dumps(system),))
        uploads, _ = student._media(c, p, aid, assigned)
        assert uploads["assistant_limits"][place["sees"]] == 220
        c.rollback()


def test_no_activity_no_media_and_no_database_settings_in_reply(place):
    db, p = place["db"], place["db"].table_prefix
    with closing(db.get_connection()) as c:
        assert media_policy.activity_policy(c, p, -1) == ({"enabled": False, "limit_bytes": 0}, [])
        policy, sites = media_policy.activity_policy(c, p, place["activity"]["id"])
    assert policy == media_policy.upload_policy(db, place["org"])
    assert set(policy) == {"enabled", "limit_bytes"}
    assert sites == media_policy.allowed_sites(db, place["org"])


@pytest.mark.parametrize("broken", ["not-json", "null", "[]", "false"])
def test_malformed_school_settings_do_not_authorize_uploads(place, broken):
    db, p, aid = place["db"], place["db"].table_prefix, place["activity"]["id"]
    with closing(db.get_connection()) as c:
        c.execute(f"UPDATE {p}organizations SET config=? WHERE id=?", (broken, place["org"]))
        policy, sites = media_policy.activity_policy(c, p, aid)
        assert policy["enabled"] is False
        assert sites == media_policy.site_sites(db)
        c.rollback()
