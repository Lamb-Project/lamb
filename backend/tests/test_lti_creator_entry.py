"""Course teachers may enter an organization's Creator tool on either LTI version."""
import pytest

from lamb import lms_identity, lti_creator_router
from tests.test_lti13_entries import entries, token_of
from tests.test_lti_one_installation import SCHOOL, lms  # noqa: F401
from tests.test_lti_onboarding import ORG_A
from tests.test_lti_security import CREATOR_URL, KEY, STRONG, signed


@pytest.fixture
def campus(entries, monkeypatch):
    lms = entries.lms
    monkeypatch.delenv("LTI_ALLOWED_LMS", raising=False)
    org = dict(lms.db.get_organization_by_id(ORG_A),
               lti_creator={"oauth_consumer_key": KEY, "oauth_consumer_secret": STRONG, "enabled": True})
    lms.db.get_organization_by_lti_consumer_key = lambda k: org if k == KEY else None
    lms.client.app.include_router(lti_creator_router.router, prefix="/v1/lti_creator")

    def enter(role):
        form = signed(CREATOR_URL, STRONG, roles=role, user_id="42", ext_user_username="qa-educator",
                      tool_consumer_instance_guid=SCHOOL)
        # Only the legacy local launch uses the TestClient URL. The platform
        # subsequently signs its LTI 1.3 launch for the configured public URL.
        with monkeypatch.context() as legacy:
            legacy.delenv("LAMB_PUBLIC_BASE_URL", raising=False)
            return lms.client.post("/v1/lti_creator/launch", data=form, follow_redirects=False)

    return lms, enter


@pytest.mark.parametrize("role", ["Learner", "Learner,Observer", "", "urn:lti:role:ims/lis/Learner",
                                  "TeacherCandidate", "ExternalInstructorObserver",
                                  "urn:lti:role:ims/lis/Instructor/Observer"])
def test_course_members_keep_the_student_path_and_receive_no_creator_account(campus, role):
    lms, enter = campus
    response = enter(role)
    assert response.status_code == 403 and "for teachers only" in response.text
    assert "location" not in response.headers and lms.db.count("Creator_users") == 0


@pytest.mark.parametrize("role", ["Instructor", "Learner,urn:lti:role:ims/lis/Instructor",
                                  "ContentDeveloper", "Administrator", "TeachingAssistant",
                                  "Teacher", "urn:lti:role:ims/lis/Instructor/TeachingAssistant",
                                  "urn:lti:role:ims/lis/Instructor/Lecturer",
                                  "urn:lti:role:ims/lis/Instructor/PrimaryInstructor",
                                  "urn:lti:role:ims/lis/Instructor/GuestInstructor",
                                  "urn:lti:instrole:ims/lis/Instructor",
                                  "http://purl.imsglobal.org/vocab/lis/v2/membership#Instructor"])
def test_the_creator_tool_opens_an_existing_account_for_a_current_teacher_and_makes_none(campus, role):
    lms, enter = campus
    refused = enter(role)
    assert refused.status_code == 403 and "organization's code" in refused.text
    assert lms.db.count("Creator_users") == 0
    creator = teacher_account(lms)
    assert token_of(enter(role))["sub"] == creator
    assert enter("Learner").status_code == 403


def teacher_account(lms):
    """An account at this school, as a code or a colleague's activity leaves it."""
    uid = lms.db.create_lti_creator_user(ORG_A, "42", "ana@example.test", "Ana")
    with lms.db.get_connection() as c:
        lms_identity.creator(c, "T_", ORG_A, SCHOOL, "42", uid)
    return str(uid)


def test_the_creator_link_opens_the_same_account_on_lti13(campus):
    lms, _ = campus
    creator = teacher_account(lms)
    upgraded = lms.on13("creator-link", teacher=True, custom={"lamb_tool": "creator", "organization": "alpha"})
    assert upgraded.status_code == 303
    assert token_of(upgraded)["sub"] == creator and lms.db.count("Creator_users") == 1
