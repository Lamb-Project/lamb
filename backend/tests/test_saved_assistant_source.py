"""Changing a saved assistant's source, and telling its owner how a course opens it."""
import json
from contextlib import closing

import pytest

from lamb.lti_activity_manager import LtiActivityManager
from tests.older_files import store
from tests.test_admin_keys import place
from tests.test_scenario_completion_pipeline import MESSAGES, case


def view(c):
    response = c.client.get(f"/creator/assistant/get_assistant/{c.aid}", headers=c.headers)
    assert response.status_code == 200, response.text[:200]
    return response.json()


def publish(c, status=True):
    response = c.client.put(f"/creator/assistant/publish/{c.aid}", headers=c.headers, json={"publish_status": status})
    assert response.status_code == 200, response.text[:200]
    return response.json()


def update(c, before, template, **metadata):
    return c.client.put(f"/creator/assistant/update_assistant/{c.aid}", headers=c.headers, json={
        **{key: before[key] for key in ("name", "description", "system_prompt", "RAG_Top_k", "RAG_collections")},
        "prompt_template": template, "metadata": json.dumps({**json.loads(before["metadata"]), **metadata})})


def test_material_of_an_earlier_lamb_keeps_answering_and_is_never_saved_again(case):
    c = case
    before = publish(c)
    activity = LtiActivityManager().configure_activity(
        f"course-{c.aid}", c.teacher["organization_id"], [c.aid], c.teacher["email"], activity_name="Course")
    path = store(c.teacher["id"], f"notes-{c.aid}.md", b"A loop repeats a set of instructions.")
    template = "Reference {context} Submission {user_input}"
    for old in (dict(rag_processor="single_file_rag", file_path=path), dict(rag_processor="simple_rag")):
        refused = update(c, before, template, **old)
        assert refused.status_code == 409 and "earlier LAMB" in refused.text
        created = c.client.post("/creator/assistant/create_assistant", headers=c.headers, json={
            "name": "another", "prompt_template": template, "metadata": json.dumps(old)})
        assert created.status_code == 400 and "earlier LAMB" in created.text
    assert json.loads(view(c)["metadata"])["rag_processor"] == "no_rag"

    with closing(c.db.get_connection()) as db, db:
        db.execute(f"UPDATE {c.db.table_prefix}assistants SET prompt_template=?, api_callback=? WHERE id=?", (template, json.dumps(
            {**json.loads(before["metadata"]), "rag_processor": "single_file_rag", "file_path": path}), c.aid))
    after = view(c)
    assert update(c, after, template).status_code == 409
    publish(c, False)
    after = publish(c)
    for key in ("id", "name", "owner", "published", "oauth_consumer_name", "group_id"):
        assert after[key] == before[key], key
    with closing(c.db.get_connection()) as db:
        assert db.execute(f"SELECT assistant_id FROM {c.db.table_prefix}lti_activity_assistants WHERE activity_id=?",
                          (activity["id"],)).fetchall() == [(c.aid,)]
    after = view(c)

    answer = c.client.post(f"/creator/assistant/{c.aid}/chat/completions", headers=c.headers,
                           json={"messages": MESSAGES, "stream": False})
    assert answer.is_success, answer.text[:200]
    assert "A loop repeats a set of instructions." in json.dumps(c.sent[-1]["messages"])

    removed = update(c, after, "Submission {user_input}", rag_processor="no_rag", file_path="")
    assert removed.is_success, removed.text[:200]
    c.client.post(f"/creator/assistant/{c.aid}/chat/completions", headers=c.headers,
                  json={"messages": MESSAGES, "stream": False})
    assert "A loop repeats" not in json.dumps(c.sent[-1]["messages"])


@pytest.mark.parametrize("kind", ["opened now", "opened before native chat"])
def test_older_connection_details_only_for_a_link_made_for_this_assistant(case, kind):
    from lamb.modules.chat import student
    c = case
    assert publish(c)["older_lti_link"] is False
    LtiActivityManager().configure_activity(
        f"ordinary-{c.aid}", c.teacher["organization_id"], [c.aid], c.teacher["email"], activity_name="Course")
    assert view(c)["older_lti_link"] is False
    if kind == "opened now":
        student.published_launch("Reader", view(c)["oauth_consumer_name"], "Learner", "School", f"link-{c.aid}")
    else:
        p = c.db.table_prefix
        with closing(c.db.get_connection()) as db, db:
            db.execute(f"""INSERT INTO {p}lti_users
                (assistant_id, assistant_name, user_email, user_display_name, lti_context_id) VALUES (?,?,?,?,?)""",
                (str(c.aid), "tutor", f"reader-{c.aid}@lti.invalid", "Reader", "course"))
    assert view(c)["older_lti_link"] is True
    assert publish(c, False)["older_lti_link"] is True
    assert publish(c)["older_lti_link"] is True


def test_saving_the_name_the_editor_shows_keeps_older_links_after_republishing(case):
    c = case
    before = publish(c)
    shown = before["name"].split("_", 1)[1]
    assert before["name"] == f"{c.teacher['id']}_{shown}"
    assert update(c, {**before, "name": shown}, "Draft {user_input}").is_success
    assert view(c)["name"] == before["name"]
    publish(c, False)
    assert publish(c)["oauth_consumer_name"] == before["oauth_consumer_name"]
    assert update(c, {**before, "name": "renamed_tutor"}, "Draft {user_input}").is_success
    assert view(c)["name"] == "renamed_tutor"
