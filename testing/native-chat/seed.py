"""Populate a disposable browser-test database before starting the application."""

from pathlib import Path
import json
import os

if Path(os.environ["LAMB_DB_PATH"]) != Path("/tmp/native-chat-acceptance"):
    raise RuntimeError("The fixture requires its own disposable SQLite directory")
if (Path(os.environ["LAMB_DB_PATH"]) / "lamb_v4.db").exists():
    raise RuntimeError("This fixture must start with an empty database")

from lamb.database_manager import LambDatabaseManager
from lamb.lamb_classes import Assistant
from lamb.lti_activity_manager import LtiActivityManager
from lamb.modules.chat import module
import config

db = LambDatabaseManager()
system = db.get_creator_user_by_email(config.LAMB_ADMIN_EMAIL)
for account in ["teacher", "colleague"]:
    db.create_creator_user(
        account + "@example.invalid",
        account.title(),
        os.environ["NATIVE_FIXTURE_PASSWORD"],
        organization_id=system["organization_id"],
    )
owner = db.get_creator_user_by_email("teacher@example.invalid")
# The browser suite attaches a file in the student chat.
organization = db.get_organization_by_id(owner["organization_id"])
settings = organization.get("config") or {}
settings.setdefault("features", {})["student_uploads"] = True
db.update_organization_config(owner["organization_id"], settings)
db.set_lti_global_config("native-chat-fixture", os.environ["NATIVE_FIXTURE_SECRET"])
ids = []
for name in ("Algebra tutor", "Geometry tutor"):
    assistant = Assistant(
        name=name,
        organization_id=owner["organization_id"],
        owner=owner["email"],
        api_callback=json.dumps(
            {
                "prompt_processor": "simple_augment",
                "rag_processor": "no_rag",
                "connector": "bypass",
                "llm": "full-conversation-bypass"
                if name == "Algebra tutor"
                else "simple-bypass",
            }
        ),
        description="",
        system_prompt="Teach maths.",
        prompt_template="{user_input}",
        pre_retrieval_endpoint="",
        post_retrieval_endpoint="",
        RAG_endpoint="",
        RAG_Top_k=0,
        RAG_collections="",
    )
    ids.append(db.add_assistant(assistant))
assert all(ids)
for resource, identify in (("named-seminar", True), ("anonymous-seminar", False)):
    activity = LtiActivityManager().configure_activity(
        resource,
        owner["organization_id"],
        ids,
        owner["email"],
        activity_name=resource,
        chat_visibility_enabled=True,
    )
    module.on_activity_configured(
        activity["id"], {"identify_chat_originator": identify}
    )
# A deterministic refusal before any answer, without a model service.
unavailable = db.add_assistant(Assistant(
    name="Unavailable tutor", organization_id=owner["organization_id"], owner=owner["email"],
    api_callback=json.dumps({"prompt_processor": "absent_fixture_processor", "rag_processor": "no_rag",
                             "connector": "bypass", "llm": "simple-bypass"}),
    description="", system_prompt="Teach maths.", prompt_template="{user_input}", pre_retrieval_endpoint="",
    post_retrieval_endpoint="", RAG_endpoint="", RAG_Top_k=0, RAG_collections="",
))
assert unavailable
LtiActivityManager().configure_activity("file-seminar", owner["organization_id"], [ids[0], unavailable],
                                        owner["email"], activity_name="File seminar", chat_visibility_enabled=True)
print("Three synthetic seminars ready", flush=True)

# Two instructors of the LMS review the same submission. Only one of them configured the activity.
from lamb import activity_access
from lamb.modules.file_evaluation import FileEvalModule

for resource in ("grades-cancel", "grades-second-save", "grades-feedback"):
    assessed = LtiActivityManager().configure_activity(
        resource, owner["organization_id"], [ids[0]], owner["email"],
        activity_name=resource, activity_type="file_evaluation")
    activity_access.record_launch(db, assessed, {
        "lti_lms_instance": "local-fixture",
        "lti_lms_user_id": "Configuring Teacher", "lti_display_name": "Configuring Teacher"}, setup=True)
    FileEvalModule().on_activity_configured(assessed["id"], {"title": resource, "assistant_ids": [ids[0]]})

# Simulate the records and saved volume supplied by a previous release.
# The same resource_link_id and LMS subject must recover this enrollment.
import sqlite3
import subprocess
import sys
import tempfile

activity = LtiActivityManager().configure_activity(
    "previous-term",
    owner["organization_id"],
    ids,
    owner["email"],
    activity_name="Previous term",
    chat_visibility_enabled=True,
)
participant = db.create_lti_activity_user(
    activity["id"],
    "old-enrollment@example.invalid",
    user_name="Returning Student",
    user_display_name="Returning Student",
    lms_user_id="Returning Student",
    owi_user_id="historic-account",
)
assert participant
model = "lamb_assistant." + str(ids[0])
graph = {
    "models": [model],
    "history": {
        "currentId": "chosen",
        "messages": {
            "first": {
                "id": "first",
                "parentId": None,
                "childrenIds": ["old", "chosen"],
                "role": "user",
                "content": "Last term question",
                "files": [{"id": "course-file", "type": "file"}],
            },
            "old": {
                "id": "old",
                "parentId": "first",
                "childrenIds": [],
                "role": "assistant",
                "content": "Other branch",
            },
            "chosen": {
                "id": "chosen",
                "parentId": "first",
                "childrenIds": [],
                "role": "assistant",
                "content": "Retained branch",
            },
        },
    },
}
publication_key = "legacy-publication"
assert db.publish_assistant(
    ids[0],
    "Algebra tutor",
    owner["email"],
    "old-grant-group",
    "Algebra",
    publication_key,
)
with db.get_connection() as conn:
    p = db.table_prefix
    old_learner = conn.execute(
        f"""INSERT INTO {p}lti_users
        (assistant_id,assistant_name,assistant_owner,user_email,user_name,user_display_name,lti_context_id,lti_app_id)
        VALUES (?,?,?,?,?,?,?,?)""",
        (
            str(ids[0]),
            "Algebra tutor",
            owner["email"],
            "old-publication@example.invalid",
            "Published Learner",
            "Published Learner",
            publication_key,
            publication_key,
        ),
    ).lastrowid
direct_user = db.create_creator_user(
    "direct@example.invalid",
    "Direct learner",
    os.environ["NATIVE_FIXTURE_PASSWORD"],
    organization_id=owner["organization_id"],
)
with db.get_connection() as conn:
    # Simulate a password account and a grant from before the upgrade.
    conn.execute(f"UPDATE {db.table_prefix}Creator_users SET user_type='end_user' WHERE id=?", (direct_user,))
    conn.execute(
        f"INSERT INTO {db.table_prefix}assistant_chat_grants VALUES (?,?)",
        (ids[0], direct_user),
    )
with tempfile.TemporaryDirectory() as folder:
    snapshot = Path(folder)
    (snapshot / "course-file-lesson.txt").write_bytes(b"Last term worksheet\n")
    legacy = snapshot / "webui.db"
    with sqlite3.connect(legacy) as conn:
        conn.executescript("""CREATE TABLE chat(id,user_id,title,chat,archived,created_at,updated_at);
            CREATE TABLE file(id,user_id,filename,path,meta);
            CREATE TABLE lamb_prompt_filter_states(chat_id,assistant_id,owner,organization_id,system_prompt,definition)""")
        conn.execute(
            "INSERT INTO chat VALUES (?,?,?,?,0,100,101)",
            ("legacy-thread", "historic-account", "Last term", json.dumps(graph)),
        )
        conn.execute(
            "INSERT INTO file VALUES ('course-file','historic-account','lesson.txt','/data/uploads/course-file-lesson.txt','{}')"
        )
        conn.execute(
            "INSERT INTO lamb_prompt_filter_states VALUES (?,?,?,?,?,?)",
            (
                "legacy-thread",
                ids[0],
                "historic-account",
                owner["organization_id"],
                "Retained teaching instructions",
                "{}",
            ),
        )
        conn.execute("CREATE TABLE user(id,email)")
        conn.execute(
            "INSERT INTO user VALUES ('old-publication-account','old-publication@example.invalid')"
        )
        conn.execute(
            "INSERT INTO chat VALUES (?,?,?,?,0,100,101)",
            (
                "legacy-publication-thread",
                "old-publication-account",
                "Published history",
                json.dumps(
                    {"models": [model], "history": {"currentId": None, "messages": {}}}
                ),
            ),
        )
    mapping = snapshot / "publication-map.json"
    mapping.write_text(
        json.dumps(
            {
                "legacy-publication-thread": {
                    "publication": publication_key,
                    "legacy_id": old_learner,
                    "webui_user": "old-publication-account",
                    "installation": "local-fixture",
                    "resource": "single-link",
                    "subject": "Published Learner",
                }
            }
        )
    )
    command = [
        sys.executable,
        "scripts/migrate_student_chats.py",
        "--source-id",
        "previous-deployment",
        "--webui-db",
        str(legacy),
        "--lamb-db",
        db.db_path,
        "--uploads",
        str(snapshot),
        "--publication-map",
        str(mapping),
    ]
    for extra, expected, left_out in [
        ([], "would_import", 1),
        (["--apply"], "imported", 1),
        (["--apply"], "already_imported", 0),
    ]:
        result = json.loads(subprocess.check_output([*command, *extra], text=True))
        assert result[expected] == 2, result
        # Only the line the student ended on is imported: the other answer is left out.
        assert result.get("dropped_branch_messages", 0) == left_out, result

# The returning student's conversation sits under the activity's key, with no person; the
# activity's index says whose it is, and the starting prompt belongs to the key.
with db.get_connection() as conn:
    p = db.table_prefix
    stored = conn.execute(
        f"""SELECT c.chat, c.key_id, k.activity_id, k.origin,
            (SELECT owner FROM {p}conversation_prompts WHERE chat_id=c.id)
        FROM {p}activity_conversations ac JOIN {p}conversations c ON c.id=ac.conversation_id
        JOIN {p}access_keys k ON k.id=c.key_id WHERE ac.activity_user_id=?""",
        (participant,),
    ).fetchall()
assert len(stored) == 1, stored
chat, key_id, key_activity, origin, prompt_owner = stored[0]
assert (key_activity, origin, prompt_owner) == (activity["id"], "activity", str(key_id)), stored
assert "Retained branch" in chat and "Other branch" not in chat, chat

load_activity = LtiActivityManager().configure_activity(
    "class-load",
    owner["organization_id"],
    ids,
    owner["email"],
    activity_name="Class load",
    chat_visibility_enabled=False,
)
assert load_activity

# An active classroom can replace one of the tutors used in a past conversation.
from lamb import access_keys, conversations
from lamb.modules.chat.student import enrollment

changed = LtiActivityManager().configure_activity(
    "changed-tutors", owner["organization_id"], ids, owner["email"],
    activity_name="Changed tutors", chat_visibility_enabled=True)
reader = enrollment(changed, "History reader", "History reader", "History reader", False)
key = access_keys.for_activity(db, changed["id"])
with db.get_connection() as conn:
    cid = conversations.new(conn, p, key, ids[1])
    history = {"currentId": "q", "messages": {"q": {"id": "q", "role": "user",
               "content": "My earlier work", "parentId": None, "childrenIds": []}}}
    conn.execute(f"UPDATE {p}conversations SET chat=?, revision=1 WHERE id=?", (json.dumps({"history": history}), cid))
    conn.execute(f"INSERT INTO {p}conversation_assistants VALUES (?,?)", (cid, ids[0]))
    conn.execute(f"INSERT INTO {p}activity_conversations VALUES (?,?,?,0,1)", (cid, reader, "Past conversation"))
LtiActivityManager().reconfigure_activity(changed, [ids[1]])
