"""Only an actual, recent launch can open a framed chat in a first-party tab."""
from contextlib import closing
from http.cookies import SimpleCookie
import hashlib
import re
from types import SimpleNamespace

import pytest

from lamb import auth
from lamb.modules.chat import student
from tests.test_student_uploads import place


def _launch(place, subject="private-subject", *, teacher=False):
    activity = place["activity"]
    back = {"lti_activity_id": activity["id"], "lti_lms_user_id": subject,
            "lti_resource_link_id": activity["resource_link_id"], "secret": "excluded"} if teacher else None
    response = student.launch(activity, "Private username", "Private name", subject, teacher,
                              lms_instance="private-school", embedded=True, back=back, accepted=True)
    page = response.body.decode()
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    assert "private-school" not in page and subject not in page and "Private" not in page
    assert "action=" in page and "target=\"_blank\"" in page and "script-src 'nonce-" in response.headers["content-security-policy"]
    assert student.COOKIE not in response.headers["set-cookie"]
    assert response.headers["set-cookie"].startswith(student.PROBE + "=1;")
    return re.search(r'name="ticket" value="([^"]+)"', page).group(1)


def _cookies(response):
    return SimpleCookie(response.headers["set-cookie"].replace("; Partitioned", ""))


def _start(place, ticket, *, aid=None, headers=None):
    aid = aid or place["activity"]["id"]
    return place["client"].post(f"{student.PREFIX}/{aid}/start", data={"ticket": ticket},
                                follow_redirects=False, headers=headers)


def test_one_launch_one_participant_no_url_credentials(place):
    db, aid = place["db"], place["activity"]["id"]
    ticket = _launch(place)
    with closing(db.get_connection()) as conn:
        rows = conn.execute(f"SELECT digest FROM {db.table_prefix}launch_tickets WHERE activity_id=?", (aid,)).fetchall()
    assert rows == [(hashlib.sha256(ticket.encode()).hexdigest(),)]
    assert _start(place, ticket, aid=aid + 1).status_code == 403
    assert _start(place, ticket, headers={"sec-fetch-site": "cross-site"}).status_code == 403
    assert _start(place, ticket + "extra").status_code == 403
    opened = _start(place, ticket)
    assert opened.status_code == 303 and opened.headers["location"].endswith(f"/m/chat/student?activity={aid}")
    assert ticket not in opened.headers["location"] and "token" not in opened.headers["location"]
    cookie = _cookies(opened)[student.COOKIE]
    assert cookie["httponly"] and cookie["path"] == f"{student.PREFIX}/{aid}/" and not cookie["expires"]
    claims = auth.decode_token(cookie.value)
    assert claims["activity"] == aid and claims["lms_instance"] == "private-school"
    assert claims["type"] == "native_student_chat" and "back" not in claims
    assert _start(place, ticket).status_code == 403


def test_timed_out_launch_or_changed_role_never_issues_a_session(place):
    db, p = place["db"], place["db"].table_prefix
    ticket = _launch(place, "expired")
    with closing(db.get_connection()) as conn, conn:
        conn.execute(f"UPDATE {p}launch_tickets SET expires_at=0 WHERE activity_id=?", (place["activity"]["id"],))
    assert _start(place, ticket).status_code == 403
    ticket = _launch(place, "changed", teacher=True)
    student.enrollment(place["activity"], "changed", "Now student", "Student", False)
    assert _start(place, ticket).status_code == 403
    with closing(db.get_connection()) as conn:
        assert not conn.execute(f"SELECT 1 FROM {p}launch_tickets WHERE expires_at=0").fetchone()


def test_dashboard_return_data_stays_with_the_teacher(place):
    ticket = _launch(place, "teacher", teacher=True)
    claims = auth.decode_token(_cookies(_start(place, ticket))[student.COOKIE].value)
    assert claims["back"]["lti_lms_user_id"] == "teacher" and "secret" not in claims["back"]


@pytest.mark.parametrize("secure", [True, False])
def test_probe_and_pass_are_httponly_and_partitioned_only_on_tls(place, monkeypatch, secure):
    monkeypatch.setattr(student, "module_public_base", lambda: ("https" if secure else "http") + "://example.invalid")
    ticket = _launch(place, "transport-" + str(secure))
    ack = _start(place, ticket)
    assert ack.status_code == 303
    aid = place["activity"]["id"]
    for response in [ack, student.probe(aid, SimpleNamespace(cookies={student.PROBE: "1"}))]:
        cookie = response.headers["set-cookie"]
        assert ("Partitioned" in cookie) is secure
        assert ("Secure" in cookie) is secure
        assert ("SameSite=none" if secure else "SameSite=lax") in cookie
        assert "HttpOnly" in cookie
    assert student.probe(aid, SimpleNamespace(cookies={})).status_code == 409


@pytest.mark.parametrize("dest, html, frame", [("document",True,False), ("iframe",True,True),
                                                ("frame",True,True), (None,True,True), (None,False,False)])
def test_older_browser_navigations_get_the_safe_fallback(dest, html, frame):
    headers = {"sec-fetch-dest": dest, "accept": "text/html,*/*" if html else "*/*"}
    assert student.in_frame(SimpleNamespace(headers=headers)) is frame


def test_two_workers_cannot_redeem_the_same_launch(place):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    ticket, rendezvous = _launch(place, "single-use-participant"), Barrier(2, timeout=5)

    def open_chat():
        rendezvous.wait()
        return _start(place, ticket).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(f.result() for f in [pool.submit(open_chat), pool.submit(open_chat)]) == [303, 403]


def test_course_can_close_between_the_launch_and_the_new_tab(place):
    db, p, aid = place["db"], place["db"].table_prefix, place["activity"]["id"]
    ticket = _launch(place, "course-closed")
    with closing(db.get_connection()) as conn, conn:
        conn.execute(f"UPDATE {p}lti_activities SET status='inactive' WHERE id=?", (aid,))
    try:
        denied = _start(place, ticket)
        assert denied.status_code == 403 and "set-cookie" not in denied.headers
    finally:
        with closing(db.get_connection()) as conn, conn:
            conn.execute(f"UPDATE {p}lti_activities SET status='active' WHERE id=?", (aid,))
    assert _start(place, ticket).status_code == 403
