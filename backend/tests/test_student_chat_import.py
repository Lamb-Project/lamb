"""Offline import acceptance against actual SQLite files and the operator command."""

import base64
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import types
import unittest

from lamb import access_keys, native_chat, participants
from lamb.native_chat import selected_messages

try:
    from lamb import conversations
except ModuleNotFoundError as missing:
    # lamb.conversations names FastAPI's HTTPException; its schema migration never uses it.
    # A host Python without FastAPI still builds the schema, with a stand-in for that name only.
    if missing.name != "fastapi":
        raise
    sys.modules["fastapi"] = types.ModuleType("fastapi")
    sys.modules["fastapi"].HTTPException = type("HTTPException", (Exception,), {})
    try:
        from lamb import conversations
    finally:
        del sys.modules["fastapi"]


CLI = Path(__file__).resolve().parents[1] / "scripts" / "migrate_student_chats.py"
SNAPSHOT = CLI.with_name("snapshot_student_chat.py")


def migrate(cursor, prefix):
    """The schema of 13 December 2026: keys, the first form, the one store, merged participants."""
    access_keys.migrate(cursor, prefix)
    native_chat.migrate(cursor, prefix)
    conversations.migrate(cursor, prefix)
    participants.migrate(cursor, prefix)


def run(tool, *args, **options):
    return subprocess.run(
        [sys.executable, str(tool), *map(str, args)],
        capture_output=True,
        text=True,
        **options,
    )


def image(data):
    return "data:image/png;base64," + base64.b64encode(data).decode()


class ChatImportTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.old = Path(temp.name) / "webui.db"
        self.new = Path(temp.name) / "lamb.db"
        with sqlite3.connect(self.old) as c:
            c.executescript("""
                CREATE TABLE chat(id TEXT PRIMARY KEY, user_id, title, chat, archived, created_at, updated_at);
                CREATE TABLE lamb_prompt_filter_states(chat_id,assistant_id,owner,organization_id,system_prompt,definition);
            """)
        with sqlite3.connect(self.new) as c:
            c.executescript("""
                CREATE TABLE X_lti_activity_users(id INTEGER PRIMARY KEY,activity_id,owi_user_id,
                    user_display_name TEXT NOT NULL DEFAULT '');
                CREATE TABLE X_lti_activities(id INTEGER PRIMARY KEY,organization_id,activity_name TEXT,
                    identify_chat_originator INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE X_lti_activity_assistants(activity_id,assistant_id);
                CREATE TABLE X_assistants(id INTEGER PRIMARY KEY,organization_id,owner TEXT);
                CREATE TABLE X_prompt_filter_states(chat_id,assistant_id,owner,organization_id,system_prompt,definition);
                INSERT INTO X_lti_activity_users (id,activity_id,owi_user_id) VALUES (11,1,'origin');
                INSERT INTO X_lti_activities (id,organization_id,activity_name) VALUES (1,9,'Seminar');
                INSERT INTO X_assistants VALUES (7,9,'teacher@example.invalid');
                INSERT INTO X_lti_activity_assistants VALUES (1,7);
            """)
            migrate(c.cursor(), "X_")
        self.graph = {
            "models": ["lamb_assistant.7"],
            "history": {
                "currentId": "c",
                "messages": {
                    "a": {
                        "id": "a",
                        "parentId": None,
                        "childrenIds": ["b", "c"],
                        "role": "user",
                        "content": "question",
                    },
                    "b": {
                        "id": "b",
                        "parentId": "a",
                        "childrenIds": [],
                        "role": "assistant",
                        "content": "original",
                    },
                    "c": {
                        "id": "c",
                        "parentId": "a",
                        "childrenIds": [],
                        "role": "assistant",
                        "content": "selected",
                    },
                },
            },
        }
        self.add_chat("one")
        with sqlite3.connect(self.old) as c:
            c.execute(
                "INSERT INTO lamb_prompt_filter_states VALUES ('one',7,'origin',9,'retained draw','{}')"
            )

    def add_chat(self, key, graph=None, user="origin"):
        with sqlite3.connect(self.old) as c:
            c.execute(
                "INSERT INTO chat VALUES (?,?,?,?,?,?,?)",
                (
                    key,
                    user,
                    "title",
                    json.dumps(self.graph if graph is None else graph),
                    1,
                    100,
                    101,
                ),
            )

    def command(self, *args, status=0):
        proc = subprocess.run(
            [
                sys.executable,
                str(CLI),
                "--source-id",
                "campus",
                "--prefix",
                "X_",
                "--webui-db",
                str(self.old),
                "--lamb-db",
                str(self.new),
                *args,
            ],
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, status, proc.stderr)
        return json.loads(proc.stdout)

    def test_preview_apply_resume_and_content(self):
        old_hash = hashlib.sha256(self.old.read_bytes()).digest()
        dest_hash = hashlib.sha256(self.new.read_bytes()).digest()
        self.assertEqual(self.command()["would_import"], 1)
        self.assertEqual(hashlib.sha256(self.new.read_bytes()).digest(), dest_hash)
        applied = self.command("--apply")
        self.assertEqual(
            (applied["message_nodes"], applied["dropped_branch_messages"]), (2, 1)
        )
        self.assertEqual(self.command("--apply")["already_imported"], 1)
        self.assertEqual(hashlib.sha256(self.old.read_bytes()).digest(), old_hash)
        with sqlite3.connect(self.new) as c:
            cid, key, aid, raw, created, updated, revision = c.execute(
                "SELECT id,key_id,assistant_id,chat,created_at,updated_at,revision FROM X_conversations"
            ).fetchone()
            self.assertEqual((aid, created, updated, revision), (7, 100, 101, 0))
            self.assertEqual(
                c.execute(
                    "SELECT conversation_id,activity_user_id,title,archived,created_at FROM X_activity_conversations"
                ).fetchall(),
                [(cid, 11, "title", 1, 100)],
            )
            # The activity's key, as the upgrade and the running activity make it.
            self.assertEqual(
                c.execute(
                    "SELECT origin,activity_id,organization_id,label,key_hash FROM X_access_keys WHERE id=?",
                    (key,),
                ).fetchone(),
                ("activity", 1, 9, "Seminar", None),
            )
            line = json.loads(json.dumps(self.graph))
            del line["history"]["messages"]["b"]
            line["history"]["messages"]["a"]["childrenIds"] = ["c"]
            self.assertEqual(json.loads(raw), line)
            self.assertEqual(
                [x["content"] for x in selected_messages(json.loads(raw))],
                ["question", "selected"],
            )
            self.assertEqual(
                c.execute("SELECT * FROM X_conversation_prompts").fetchone(),
                (cid, 7, str(key), 9, "retained draw", "{}"),
            )
            self.assertEqual(
                c.execute(
                    "SELECT id,title,assistant_id,user_id,activity_id FROM X_activity_chat_reports"
                ).fetchall(),
                [(cid, "title", 7, 11, 1)],
            )

    def test_changed_source_preserves_native_edits(self):
        self.command("--apply")
        with sqlite3.connect(self.old) as c:
            c.execute("UPDATE chat SET title='changed upstream'")
        with sqlite3.connect(self.new) as c:
            c.execute("UPDATE X_activity_conversations SET title='native edit'")
        self.assertEqual(self.command("--apply", status=2)["review_source_changed"], 1)
        with sqlite3.connect(self.new) as c:
            self.assertEqual(
                c.execute("SELECT title FROM X_activity_conversations").fetchone()[0],
                "native edit",
            )

    def test_bad_rows_do_not_get_access(self):
        self.add_chat("orphan", user="missing")
        self.add_chat("external", dict(self.graph, models=["unrelated"]))
        self.add_chat(
            "two", dict(self.graph, models=["lamb_assistant.7", "lamb_assistant.8"])
        )
        self.graph["history"]["messages"]["a"]["parentId"] = "c"
        self.add_chat("cycle")
        result = self.command("--apply", status=2)
        for key in [
            "unmapped_participant",
            "unknown_model",
            "multiple_assistants",
            "invalid_graph",
        ]:
            self.assertEqual(result["review_" + key], 1)
        self.assertEqual(result["imported"], 1)

    def test_cross_org_binding_and_conflicting_prompt_are_withheld(self):
        with sqlite3.connect(self.new) as c:
            c.execute("UPDATE X_assistants SET organization_id=10")
        self.assertEqual(
            self.command(status=2)["review_assistant_binding_needs_review"], 1
        )
        with sqlite3.connect(self.new) as c:
            c.execute("UPDATE X_assistants SET organization_id=9")
        with sqlite3.connect(self.old) as c:
            c.execute("UPDATE lamb_prompt_filter_states SET owner='other'")
        self.assertEqual(
            self.command("--apply", status=2)[
                "review_prompt_state_binding_needs_review"
            ],
            1,
        )

    def test_multiple_candidates_are_never_resolved_by_first_match(self):
        with sqlite3.connect(self.new) as c:
            c.execute(
                "INSERT INTO X_lti_activity_users (id,activity_id,owi_user_id) VALUES (12,1,'origin')"
            )
        self.assertEqual(
            self.command("--apply", status=2)["review_ambiguous_participant"], 1
        )

    def test_interrupted_transaction_can_be_retried(self):
        self.add_chat("two")
        with sqlite3.connect(self.new) as c:
            c.execute("""CREATE TRIGGER stop_import BEFORE INSERT ON X_chat_imports
                WHEN NEW.source_chat_id='two' BEGIN SELECT RAISE(ABORT,'interrupted'); END""")
        proc = subprocess.run(
            [
                sys.executable,
                str(CLI),
                "--webui-db",
                str(self.old),
                "--lamb-db",
                str(self.new),
                "--source-id",
                "campus",
                "--prefix",
                "X_",
                "--apply",
            ],
            capture_output=True,
        )
        self.assertNotEqual(proc.returncode, 0)
        with sqlite3.connect(self.new) as c:
            for table in [
                "conversations",
                "activity_conversations",
                "conversation_prompts",
                "access_keys",
                "chat_imports",
            ]:
                self.assertEqual(
                    c.execute("SELECT COUNT(*) FROM X_" + table).fetchone()[0], 0
                )
            c.execute("DROP TRIGGER stop_import")
        self.assertEqual(self.command("--apply")["imported"], 2)

    def test_wal_snapshot_includes_uncheckpointed_chat(self):
        db = sqlite3.connect(self.old)
        self.addCleanup(db.close)
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA wal_autocheckpoint=0")
        db.execute(
            "INSERT INTO chat SELECT 'two',user_id,title,chat,archived,created_at,updated_at FROM chat"
        )
        db.commit()
        self.assertTrue(Path(str(self.old) + "-wal").exists())
        self.assertEqual(self.command()["would_import"], 2)

    def test_attachment_snapshot_reconciles_contents_and_retries(self):
        uploads = self.old.parent / "uploads"
        uploads.mkdir()
        (uploads / "id-lesson.txt").write_bytes(b"lesson contents")
        with sqlite3.connect(self.old) as c:
            c.execute("CREATE TABLE file(id PRIMARY KEY,user_id,filename,path,meta)")
            c.execute(
                "INSERT INTO file VALUES ('f1','origin','lesson.txt','/data/uploads/id-lesson.txt','{}')"
            )
            self.graph["history"]["messages"]["a"]["files"] = [
                {"id": "f1", "type": "file"}
            ]
            c.execute("UPDATE chat SET chat=?", (json.dumps(self.graph),))
        self.assertEqual(
            self.command(status=2)["review_attachment_snapshot_required"], 1
        )
        self.assertEqual(
            self.command("--uploads", str(uploads))["attachment_references"], 1
        )
        self.assertEqual(
            self.command("--apply", "--uploads", str(uploads))["imported"], 1
        )
        with sqlite3.connect(self.new) as c:
            self.assertEqual(
                c.execute(
                    "SELECT message_id,filename,content FROM X_conversation_attachments JOIN X_attachment_blobs USING(digest)"
                ).fetchone(),
                ("a", "lesson.txt", b"lesson contents"),
            )
        self.assertEqual(
            self.command("--apply", "--uploads", str(uploads))["already_imported"], 1
        )
        (uploads / "id-lesson.txt").write_bytes(b"changed")
        self.assertEqual(
            self.command("--apply", "--uploads", str(uploads), status=2)[
                "review_source_changed"
            ],
            1,
        )

    def test_embedded_images_survive_without_a_volume(self):
        self.graph["files"] = [
            {"type": "image", "url": "data:image/png;base64,aW1hZ2U="}
        ]
        self.add_chat("with-image")
        result = self.command("--apply")
        self.assertEqual(result["attachment_references"], 1)
        with sqlite3.connect(self.new) as c:
            self.assertEqual(
                c.execute("SELECT content FROM X_attachment_blobs").fetchone()[0],
                b"image",
            )

    def test_external_missing_and_foreign_owned_files_are_held_for_review(self):
        with sqlite3.connect(self.old) as c:
            c.execute("CREATE TABLE file(id PRIMARY KEY,user_id,filename,path,meta)")
            c.executemany(
                "INSERT INTO file VALUES (?,?,?,?,?)",
                [
                    ("outside", "origin", "picture", "s3://storage/picture", "{}"),
                    ("missing", "origin", "lesson", "/uploads/lesson", "{}"),
                    ("other", "another-user", "private", "/uploads/private", "{}"),
                ],
            )
        for file in ("outside", "missing", "other"):
            self.add_chat(file, dict(self.graph, files=[{"id": file}]))
        result = self.command("--apply", "--uploads", str(self.old.parent), status=2)
        for key in [
            "external_attachment_storage",
            "missing_attachment",
            "attachment_owner_needs_review",
        ]:
            self.assertEqual(result["review_" + key], 1)
        self.assertEqual(result["imported"], 1)

    def test_private_reconciliation_report_maps_each_source_chat(self):
        self.add_chat("ambiguous", user="unknown")
        report = self.old.parent / "reconciliation.jsonl"
        self.command("--apply", "--report", str(report), status=2)
        records = [json.loads(line) for line in report.read_text().splitlines()]
        self.assertEqual(len(records), 3)
        self.assertEqual(
            records[0],
            {
                "source_chat_id": "ambiguous",
                "status": "review",
                "reason": "unmapped_participant",
            },
        )
        row = records[1]
        self.assertEqual(
            (
                row["activity_id"],
                row["assistant_ids"],
                row["placement"],
                row["source_messages"],
                row["destination_messages"],
                row["dropped_branch_messages"],
            ),
            (1, [7], "account", 2, 2, 1),
        )
        self.assertEqual(row["source_attachments"], row["destination_attachments"])
        self.assertTrue(records[-1]["completed"] and records[-1]["applied"])
        self.assertEqual(report.stat().st_mode & 0o777, 0o600)
        self.assertNotIn("question", report.read_text())

    def test_malformed_attachment_and_inconsistent_branch_are_isolated(self):
        self.add_chat("bad-files", dict(self.graph, files=17))
        graph = json.loads(json.dumps(self.graph))
        graph["history"]["messages"]["a"]["childrenIds"] = ["c"]
        self.add_chat("bad-branch", graph)
        result = self.command("--apply", status=2)
        self.assertEqual(
            (
                result["imported"],
                result["review_invalid_attachment_reference"],
                result["review_invalid_graph"],
            ),
            (1, 1, 1),
        )

    def test_password_rehearsal_respects_original_signin_and_revocation(self):
        digest = "$2b$12$" + "a" * 53
        ids = [
            "eligible",
            "lti",
            "disabled",
            "existing",
            "pending",
            "different",
            "inactive",
        ]
        with sqlite3.connect(self.old) as c:
            c.execute("CREATE TABLE user(id,email,role)")
            c.execute("CREATE TABLE auth(id,email,password,active)")
            for name in ids:
                email = name + "@example.invalid"
                c.execute(
                    "INSERT INTO user VALUES (?,?,?)",
                    (name, email, "pending" if name == "pending" else "user"),
                )
                c.execute(
                    "INSERT INTO auth VALUES (?,?,?,?)",
                    (name, email, digest, int(name != "inactive")),
                )
        with sqlite3.connect(self.new) as c:
            c.execute(
                "CREATE TABLE X_Creator_users(id INTEGER PRIMARY KEY,user_email,auth_provider,enabled,password_hash,lti_user_id)"
            )
            for idx, name in enumerate(ids, 1):
                c.execute(
                    "INSERT INTO X_Creator_users VALUES (?,?,?,?,?,?)",
                    (
                        idx,
                        ("another" if name == "different" else name)
                        + "@example.invalid",
                        "lti_creator" if name == "lti" else "password",
                        int(name != "disabled"),
                        "newer" if name == "existing" else None,
                        "subject" if name == "lti" else None,
                    ),
                )
        mapping = self.old.parent / "reviewed-passwords.json"
        mapping.write_text(json.dumps({name: idx for idx, name in enumerate(ids, 1)}))
        self.assertNotIn("passwords_imported", self.command("--apply"))
        preview = self.command("--password-map", str(mapping), status=2)
        self.assertEqual(preview["passwords_would_import"], 1)
        result = self.command("--password-map", str(mapping), "--apply", status=2)
        self.assertEqual(result["passwords_imported"], 1)
        self.assertEqual(result["passwords_already_native"], 1)
        self.assertEqual(result["review_password_ineligible"], 2)
        self.assertEqual(result["review_password_source"], 3)
        with sqlite3.connect(self.new) as c:
            self.assertEqual(
                c.execute(
                    "SELECT id,password_hash FROM X_Creator_users WHERE password_hash IS NOT NULL ORDER BY id"
                ).fetchall(),
                [(1, digest), (4, "newer")],
            )
            c.execute("UPDATE X_Creator_users SET password_hash=NULL WHERE id=1")
        self.assertEqual(
            self.command("--password-map", str(mapping), "--apply", status=2)[
                "passwords_already_imported"
            ],
            1,
        )
        with sqlite3.connect(self.new) as c:
            self.assertIsNone(
                c.execute(
                    "SELECT password_hash FROM X_Creator_users WHERE id=1"
                ).fetchone()[0]
            )

    def test_explicit_direct_grants_require_verified_model_group_and_reviewed_account(
        self,
    ):
        with sqlite3.connect(self.old) as c:
            c.executescript("""
                CREATE TABLE "group"(id,name,user_ids);
                CREATE TABLE user(id,email);
                CREATE TABLE model(id,access_control);
                INSERT INTO "group" VALUES ('old-group','Algebra','["old-account"]');
                INSERT INTO user VALUES ('old-account','learner@example.invalid');
                INSERT INTO model VALUES ('lamb_assistant.7','{"read":{"group_ids":["old-group"]}}');
            """)
        with sqlite3.connect(self.new) as c:
            c.executescript("""
                CREATE TABLE X_assistant_publish(assistant_id,group_id,group_name);
                INSERT INTO X_assistant_publish VALUES (7,'Algebra','Algebra');
                CREATE TABLE X_Creator_users(id INTEGER PRIMARY KEY,organization_id,user_email);
                INSERT INTO X_Creator_users VALUES (70,9,'learner@example.invalid');
            """)
        self.assertEqual(self.command(status=2)["review_direct_account_binding"], 1)
        mapping = self.old.parent / "accounts.json"
        mapping.write_text(json.dumps({"old-account": 70}))
        self.assertEqual(
            self.command("--account-map", str(mapping))["grants_would_import"], 1
        )
        self.assertEqual(
            self.command("--account-map", str(mapping), "--apply")["grants_imported"], 1
        )
        with sqlite3.connect(self.new) as c:
            self.assertEqual(
                c.execute("SELECT * FROM X_assistant_chat_grants").fetchall(), [(7, 70)]
            )
            c.execute("DELETE FROM X_assistant_chat_grants")
        self.assertEqual(
            self.command("--account-map", str(mapping), "--apply")[
                "grants_already_imported"
            ],
            1,
        )
        with sqlite3.connect(self.new) as c:
            self.assertEqual(
                c.execute("SELECT COUNT(*) FROM X_assistant_chat_grants").fetchone()[0],
                0,
            )
        with sqlite3.connect(self.old) as c:
            c.execute(
                "UPDATE model SET access_control=?",
                (json.dumps({"read": {"group_ids": ["other"]}}),),
            )
        result = self.command("--account-map", str(mapping), "--apply", status=2)
        self.assertEqual(result["review_unmatched_publication_group"], 1)
        self.assertNotIn("grants_imported", result)

    def test_a_missing_owner_holds_even_a_single_assistant_until_repaired(self):
        for owner in (None, "", "   "):
            with self.subTest(owner=owner):
                with sqlite3.connect(self.new) as db:
                    db.execute("UPDATE X_assistants SET owner=? WHERE id=7", (owner,))
                for flags in ([], ["--apply"]):
                    result = self.command(*flags, status=2)
                    self.assertEqual(result["review_unknown_assistant_owner"], 1)
                with sqlite3.connect(self.new) as db:
                    for table in ("conversations", "chat_imports", "activity_conversations",
                                  "conversation_prompts", "attachment_blobs"):
                        self.assertEqual(db.execute(f"SELECT count(*) FROM X_{table}").fetchone()[0], 0)
        with sqlite3.connect(self.new) as db:
            db.execute("UPDATE X_assistants SET owner='teacher@example.invalid' WHERE id=7")
        self.assertEqual(self.command("--apply")["imported"], 1)
        self.assertEqual(self.command("--apply")["already_imported"], 1)

    def two_assistants_in_activity(self):
        with sqlite3.connect(self.new) as c:
            c.execute("UPDATE X_assistants SET owner='teacher-a'")
            c.execute("INSERT INTO X_assistants VALUES (8,9,'teacher-b')")
            c.execute("INSERT INTO X_lti_activity_assistants VALUES (1,8)")
        self.graph["models"].append("lamb_assistant.8")
        history = self.graph["history"]
        messages = history["messages"]
        messages["c"].update(model="lamb_assistant.7", childrenIds=["d"])
        messages["d"] = dict(id="d", parentId="c", childrenIds=["e"], role="user", content="follow-up")
        messages["e"] = dict(id="e", parentId="d", childrenIds=[], role="assistant",
                             model="lamb_assistant.8", content="second answer")
        history["currentId"] = "e"
        with sqlite3.connect(self.old) as c:
            c.execute("UPDATE chat SET chat=?", (json.dumps(self.graph),))
            c.execute(
                "INSERT INTO lamb_prompt_filter_states VALUES ('one',8,'origin',9,'second instructions','{}')"
            )

    def test_activity_keeps_one_history_when_assistants_have_different_owners(self):
        self.two_assistants_in_activity()
        source = self.old.read_bytes()
        destination = self.new.read_bytes()
        self.assertEqual(self.command()["would_import"], 1)
        self.assertEqual(self.new.read_bytes(), destination)
        self.assertEqual(self.command("--apply")["imported"], 1)
        self.assertEqual(self.command("--apply")["already_imported"], 1)
        self.assertEqual(self.old.read_bytes(), source)
        with sqlite3.connect(self.new) as c:
            [(cid, key, aid, raw)] = c.execute(
                "SELECT id,key_id,assistant_id,chat FROM X_conversations"
            ).fetchall()
            self.assertEqual(aid, 8)
            self.assertEqual(
                [m["content"] for m in selected_messages(json.loads(raw))],
                ["question", "selected", "follow-up", "second answer"],
            )
            self.assertEqual(
                c.execute("SELECT id,origin,activity_id,organization_id FROM X_access_keys").fetchall(),
                [(key, "activity", 1, 9)],
            )
            self.assertEqual(
                c.execute("SELECT conversation_id,activity_user_id FROM X_activity_conversations").fetchall(),
                [(cid, 11)],
            )
            # Both assistant reports reference the one activity conversation.
            self.assertEqual(
                c.execute(
                    "SELECT id,user_id,activity_id,assistant_id FROM X_activity_chat_reports ORDER BY assistant_id"
                ).fetchall(),
                [(cid, 11, 1, 7), (cid, 11, 1, 8)],
            )
            self.assertEqual(
                c.execute("SELECT id,owner FROM X_assistants ORDER BY id").fetchall(),
                [(7, "teacher-a"), (8, "teacher-b")],
            )
            self.assertEqual(
                c.execute(
                    "SELECT assistant_id,owner,system_prompt FROM X_conversation_prompts ORDER BY assistant_id"
                ).fetchall(),
                [(7, str(key), "retained draw"), (8, str(key), "second instructions")],
            )
            self.assertEqual(
                c.execute(
                    "SELECT conversation_id,assistant_id FROM X_conversation_assistants ORDER BY assistant_id"
                ).fetchall(),
                [(cid, 7), (cid, 8)],
            )

    def test_each_earlier_assistant_must_belong_to_the_same_activity_and_organization(self):
        self.two_assistants_in_activity()
        with sqlite3.connect(self.new) as c:
            c.execute("INSERT INTO X_lti_activities (id,organization_id) VALUES (2,9)")
            c.execute("UPDATE X_lti_activity_assistants SET activity_id=2 WHERE assistant_id=7")
        for flags in ([], ["--apply"]):
            self.assertEqual(self.command(*flags, status=2)["review_assistant_binding_needs_review"], 1)
        with sqlite3.connect(self.new) as c:
            c.execute("UPDATE X_lti_activity_assistants SET activity_id=1 WHERE assistant_id=7")
            c.execute("UPDATE X_assistants SET organization_id=10 WHERE id=7")
        self.assertEqual(self.command("--apply", status=2)["review_assistant_binding_needs_review"], 1)
        with sqlite3.connect(self.new) as c:
            c.execute("UPDATE X_assistants SET organization_id=9,owner='' WHERE id=7")
        self.assertEqual(self.command("--apply", status=2)["review_unknown_assistant_owner"], 1)
        with sqlite3.connect(self.new) as c:
            c.execute("UPDATE X_assistants SET owner='teacher-b' WHERE id=7")
            for table in ("conversations", "conversation_assistants", "activity_conversations",
                          "conversation_prompts", "chat_imports"):
                self.assertEqual(c.execute(f"SELECT count(*) FROM X_{table}").fetchone()[0], 0)
        self.assertEqual(self.command("--apply")["imported"], 1)

    def test_different_owners_do_not_relax_the_participant_or_prompt_checks(self):
        self.two_assistants_in_activity()
        with sqlite3.connect(self.new) as c:
            c.execute("INSERT INTO X_lti_activity_users (id,activity_id,owi_user_id) VALUES (12,1,'origin')")
        self.assertEqual(self.command("--apply", status=2)["review_ambiguous_participant"], 1)
        with sqlite3.connect(self.new) as c:
            c.execute("UPDATE X_lti_activity_users SET owi_user_id='other' WHERE id=12")
        with sqlite3.connect(self.old) as c:
            c.execute("UPDATE lamb_prompt_filter_states SET owner='other' WHERE assistant_id=7")
        self.assertEqual(self.command("--apply", status=2)["review_prompt_state_binding_needs_review"], 1)
        with sqlite3.connect(self.new) as c:
            self.assertEqual(c.execute("SELECT count(*) FROM X_conversations").fetchone()[0], 0)

    def test_paired_snapshot_restore_and_tamper_detection(self):
        tool = CLI.with_name("snapshot_student_chat.py")
        root = self.old.parent
        source = root / "stores"
        (source / "lamb").mkdir(parents=True)
        (source / "owi" / "uploads").mkdir(parents=True)
        with (
            sqlite3.connect(self.new) as src,
            sqlite3.connect(source / "lamb/lamb_v4.db") as dst,
        ):
            src.backup(dst)
        with (
            sqlite3.connect(self.old) as src,
            sqlite3.connect(source / "owi/webui.db") as dst,
        ):
            src.backup(dst)
        (source / "owi/uploads/attachment").write_bytes(b"Lesson")
        backup = root / "backup"
        restore = root / "restore"
        subprocess.run(
            [
                sys.executable,
                str(tool),
                "backup",
                "--lamb",
                str(source / "lamb"),
                "--webui",
                str(source / "owi"),
                str(backup),
            ],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            [sys.executable, str(tool), "restore", str(backup), str(restore)],
            check=True,
            capture_output=True,
        )
        with (
            sqlite3.connect(restore / "webui/webui.db") as old,
            sqlite3.connect(restore / "lamb/lamb_v4.db") as new,
        ):
            self.assertEqual(old.execute("SELECT COUNT(*) FROM chat").fetchone()[0], 1)
            self.assertEqual(
                new.execute("SELECT COUNT(*) FROM X_lti_activity_users").fetchone()[0],
                1,
            )
        self.assertEqual((restore / "webui/uploads/attachment").read_bytes(), b"Lesson")
        (backup / "webui/uploads/attachment").write_bytes(b"Modified")
        result = subprocess.run(
            [
                sys.executable,
                str(tool),
                "restore",
                str(backup),
                str(root / "bad-restore"),
            ],
            capture_output=True,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((root / "bad-restore").exists())

    def count(self, table):
        with sqlite3.connect(self.new) as c:
            return c.execute("SELECT COUNT(*) FROM X_" + table).fetchone()[0]

    def migrate_tool(self, *args, **options):
        return run(
            CLI,
            "--prefix",
            "X_",
            "--webui-db",
            self.old,
            "--lamb-db",
            self.new,
            *args,
            **options,
        )

    def test_changed_source_id_is_refused_unless_declared_additional(self):
        self.command("--apply")
        for mode in ([], ["--apply"]):
            proc = self.migrate_tool("--source-id", "campus-typo", *mode)
            self.assertEqual(proc.returncode, 3, proc.stderr)
            self.assertEqual(
                json.loads(proc.stdout),
                {
                    "refused": "source_id",
                    "source_id": "campus-typo",
                    "known_source_ids": ["campus"],
                },
            )
            self.assertIn("'campus'", proc.stderr)
            self.assertIn("--additional-source", proc.stderr)
        self.assertEqual(
            (self.count("conversations"), self.count("chat_imports")), (1, 1)
        )
        preview = self.migrate_tool("--source-id", "second", "--additional-source")
        self.assertEqual(preview.returncode, 0, preview.stderr)
        self.assertEqual(json.loads(preview.stdout)["would_import"], 1)
        self.assertIn("'campus'", preview.stderr)
        self.assertEqual(self.count("conversations"), 1)
        merged = self.command(
            "--source-id", "second", "--additional-source", "--apply"
        )
        self.assertEqual(merged["imported"], 1)
        self.assertEqual(self.count("conversations"), 2)
        # Both installations are now known and neither needs the flag again.
        self.assertEqual(self.command("--apply")["already_imported"], 1)
        self.assertEqual(
            self.command("--source-id", "second", "--apply")["already_imported"], 1
        )
        refused = self.command("--source-id", "third", status=3)
        self.assertEqual(refused["known_source_ids"], ["campus", "second"])

    def test_grant_and_password_receipts_also_identify_the_source(self):
        with sqlite3.connect(self.new) as c:
            c.execute("INSERT INTO X_chat_password_imports VALUES ('earlier','u',1)")
            c.execute("INSERT INTO X_chat_grant_imports VALUES ('granted',7,'u',1)")
        refused = self.command("--apply", status=3)
        self.assertEqual(refused["known_source_ids"], ["earlier", "granted"])
        self.assertEqual(self.count("conversations"), 0)

    def test_installed_scripts_package_does_not_shadow_the_tools(self):
        decoy = self.old.parent / "site" / "scripts"
        decoy.mkdir(parents=True)
        (decoy / "__init__.py").write_text("")
        proc = self.migrate_tool(
            "--source-id", "campus", env={**os.environ, "PYTHONPATH": str(decoy.parent)}
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["would_import"], 1)

    def stop_import_at(self, key):
        with sqlite3.connect(self.new) as c:
            c.execute(f"""CREATE TRIGGER stop_import BEFORE INSERT ON X_chat_imports
                WHEN NEW.source_chat_id='{key}' BEGIN SELECT RAISE(ABORT,'interrupted'); END""")

    def test_failed_apply_leaves_no_ledger_claiming_imports(self):
        self.add_chat("two")
        self.add_chat("zzz-unmapped", user="unknown")
        self.stop_import_at("two")
        report = self.old.parent / "ledger.jsonl"
        failed = self.old.parent / "ledger.jsonl.failed"
        proc = self.migrate_tool(
            "--source-id", "campus", "--apply", "--report", report
        )
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertIn("interrupted", proc.stderr)
        self.assertEqual(
            (self.count("conversations"), self.count("chat_imports")), (0, 0)
        )
        self.assertFalse(report.exists())
        self.assertEqual(
            sorted(p.name for p in self.old.parent.glob("ledger*")),
            ["ledger.jsonl.failed"],
        )
        self.assertEqual(failed.stat().st_mode & 0o777, 0o600)
        records = [json.loads(line) for line in failed.read_text().splitlines()]
        self.assertEqual(
            [(r.get("source_chat_id"), r.get("status")) for r in records],
            [("one", "rolled_back"), ("two", "failed"), (None, None)],
        )
        self.assertNotIn("destination_messages", records[0])
        self.assertEqual(
            records[-1],
            {"completed": False, "applied": False, "error": "IntegrityError"},
        )
        self.assertNotIn('"imported"', failed.read_text())
        self.assertNotIn("question", failed.read_text())
        # The same path can be reused: nothing was published under it.
        with sqlite3.connect(self.new) as c:
            c.execute("DROP TRIGGER stop_import")
        result = self.command("--apply", "--report", str(report), status=2)
        self.assertEqual(result["imported"], 2)
        records = [json.loads(line) for line in report.read_text().splitlines()]
        self.assertEqual(
            [r.get("status") for r in records], ["imported", "imported", "review", None]
        )
        self.assertTrue(records[-1]["completed"] and records[-1]["applied"])
        self.assertEqual(report.stat().st_mode & 0o777, 0o600)
        self.assertEqual(list(self.old.parent.glob("*.partial")), [])

    def test_failed_preview_publishes_no_ledger_either(self):
        with sqlite3.connect(self.old) as c:
            c.execute("ALTER TABLE lamb_prompt_filter_states RENAME COLUMN owner TO o")
        report = self.old.parent / "ledger.jsonl"
        proc = self.migrate_tool("--source-id", "campus", "--report", report)
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertFalse(report.exists())
        records = [
            json.loads(line)
            for line in Path(str(report) + ".failed").read_text().splitlines()
        ]
        self.assertEqual(records[0]["status"], "failed")
        self.assertEqual(
            records[-1],
            {"completed": False, "applied": False, "error": "OperationalError"},
        )

    def test_existing_report_path_is_refused_before_any_work(self):
        report = self.old.parent / "ledger.jsonl"
        report.write_text("earlier ledger\n")
        proc = self.migrate_tool(
            "--source-id", "campus", "--apply", "--report", report
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout, "")
        self.assertIn("already exists", proc.stderr)
        self.assertEqual(report.read_text(), "earlier ledger\n")
        self.assertEqual(
            (self.count("conversations"), self.count("chat_imports")), (0, 0)
        )
        self.assertEqual(
            sorted(p.name for p in self.old.parent.glob("ledger*")), ["ledger.jsonl"]
        )

    def test_ledger_destination_counts_are_read_from_the_stored_rows(self):
        self.graph["files"] = [
            {"type": "image", "url": "data:image/png;base64,aW1hZ2U="}
        ]
        with sqlite3.connect(self.old) as c:
            c.execute("UPDATE chat SET chat=?", (json.dumps(self.graph),))
        # The destination stores something other than what the importer handed it.
        with sqlite3.connect(self.new) as c:
            c.executescript("""
                CREATE TRIGGER lose_messages AFTER INSERT ON X_conversations BEGIN
                    UPDATE X_conversations SET chat='{"history":{"messages":{"a":{}}}}'
                    WHERE id=NEW.id; END;
                CREATE TRIGGER lose_attachment AFTER INSERT ON X_conversation_attachments
                    BEGIN DELETE FROM X_conversation_attachments WHERE id=NEW.id; END;
            """)
        report = self.old.parent / "ledger.jsonl"
        self.command("--apply", "--report", str(report))
        row = json.loads(report.read_text().splitlines()[0])
        self.assertEqual(
            (
                row["status"],
                row["source_messages"],
                row["destination_messages"],
                row["source_attachments"],
                row["destination_attachments"],
            ),
            ("imported", 2, 1, 1, 0),
        )
        second = self.old.parent / "second.jsonl"
        self.command("--apply", "--report", str(second))
        row = json.loads(second.read_text().splitlines()[0])
        self.assertEqual(
            (
                row["status"],
                row["destination_messages"],
                row["destination_attachments"],
            ),
            ("already_imported", 1, 0),
        )

    def paired_snapshot(self, lamb_mode="WAL"):
        """Stores as a deployment keeps them, and a snapshot taken by the tool."""
        root = self.old.parent
        source = root / "stores"
        (source / "lamb").mkdir(parents=True)
        (source / "owi" / "uploads").mkdir(parents=True)
        for origin, copy in (
            (self.new, source / "lamb/lamb_v4.db"),
            (self.old, source / "owi/webui.db"),
        ):
            src, dst = sqlite3.connect(origin), sqlite3.connect(copy)
            src.backup(dst)
            src.close()
            dst.close()
        db = sqlite3.connect(source / "lamb/lamb_v4.db")
        self.assertEqual(
            db.execute(f"PRAGMA journal_mode={lamb_mode}").fetchone()[0],
            lamb_mode.lower(),
        )
        db.execute("CREATE TABLE written_in_this_mode(x)")
        db.commit()
        db.close()
        (source / "owi/uploads/attachment").write_bytes(b"Lesson")
        backup = root / "backup"
        proc = run(
            SNAPSHOT, "backup", "--lamb", source / "lamb", "--webui", source / "owi", backup
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout), {"lamb": 1, "webui": 2})
        return backup

    def files(self, folder):
        return sorted(
            str(p.relative_to(folder)) for p in folder.rglob("*") if p.is_file()
        )

    def test_wal_snapshot_survives_read_only_opens_and_detects_a_write(self):
        backup = self.paired_snapshot()
        copy = backup / "lamb/lamb_v4.db"
        self.assertEqual(copy.read_bytes()[18:20], b"\x01\x01")  # rollback journal
        before = hashlib.sha256(copy.read_bytes()).digest()
        db = sqlite3.connect(copy.as_uri() + "?mode=ro", uri=True)
        self.assertEqual(
            db.execute("SELECT COUNT(*) FROM X_lti_activity_users").fetchone()[0], 1
        )
        db.close()
        # The operator's preview opens both snapshot databases read-only.
        proc = run(
            CLI,
            "--source-id",
            "campus",
            "--prefix",
            "X_",
            "--webui-db",
            backup / "webui/webui.db",
            "--lamb-db",
            copy,
        )
        self.assertEqual(json.loads(proc.stdout)["would_import"], 1, proc.stderr)
        self.assertEqual(self.files(backup / "lamb"), ["lamb_v4.db"])
        self.assertEqual(hashlib.sha256(copy.read_bytes()).digest(), before)
        proc = run(SNAPSHOT, "verify", backup)
        self.assertEqual((proc.returncode, proc.stderr), (0, ""))
        restore = self.old.parent / "restore"
        proc = run(SNAPSHOT, "restore", backup, restore)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        with sqlite3.connect(restore / "lamb/lamb_v4.db") as new:
            self.assertEqual(
                new.execute("SELECT COUNT(*) FROM X_lti_activity_users").fetchone()[0],
                1,
            )
        with sqlite3.connect(copy) as db:
            db.execute(
                "INSERT INTO X_lti_activity_users (id,activity_id,owi_user_id) VALUES (99,1,'late')"
            )
        proc = run(SNAPSHOT, "verify", backup)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("checksum mismatch in lamb", proc.stderr)
        proc = run(SNAPSHOT, "restore", backup, self.old.parent / "bad-restore")
        self.assertNotEqual(proc.returncode, 0)
        self.assertFalse((self.old.parent / "bad-restore").exists())

    def test_side_files_of_an_earlier_wal_snapshot_are_noted_never_restored(self):
        backup = self.paired_snapshot()
        copy = backup / "lamb/lamb_v4.db"
        # A snapshot as the earlier tool left it: the copy still in WAL mode.
        db = sqlite3.connect(copy)
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("CREATE TABLE written_in_wal_mode(x)")
        db.commit()
        db.close()
        manifest = json.loads((backup / "manifest.json").read_text())
        manifest["stores"]["lamb"]["lamb_v4.db"] = hashlib.sha256(
            copy.read_bytes()
        ).hexdigest()
        (backup / "manifest.json").write_text(json.dumps(manifest))
        reader = sqlite3.connect(copy.as_uri() + "?mode=ro", uri=True)
        reader.execute("SELECT COUNT(*) FROM X_lti_activity_users").fetchone()
        reader.close()
        self.assertEqual(
            self.files(backup / "lamb"),
            ["lamb_v4.db", "lamb_v4.db-shm", "lamb_v4.db-wal"],
        )
        proc = run(SNAPSHOT, "verify", backup)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout), {"lamb": 1, "webui": 2})
        self.assertIn("note: lamb holds SQLite side files", proc.stderr)
        restore = self.old.parent / "restore"
        proc = run(SNAPSHOT, "restore", backup, restore)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("note: lamb holds SQLite side files", proc.stderr)
        self.assertEqual(self.files(restore / "lamb"), ["lamb_v4.db"])
        self.assertEqual(
            self.files(restore / "webui"), ["uploads/attachment", "webui.db"]
        )
        writer = sqlite3.connect(copy)
        self.addCleanup(writer.close)
        writer.execute("PRAGMA wal_autocheckpoint=0")
        writer.execute(
            "INSERT INTO X_lti_activity_users (id,activity_id,owi_user_id) VALUES (99,1,'late')"
        )
        writer.commit()
        for args in (["verify", backup], ["restore", backup, restore.parent / "bad"]):
            proc = run(SNAPSHOT, *args)
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("was written to after the snapshot", proc.stderr)
        self.assertFalse((restore.parent / "bad").exists())

    def test_verify_accepts_only_the_manifest(self):
        backup = self.paired_snapshot(lamb_mode="DELETE")
        proc = run(SNAPSHOT, "verify", backup)
        self.assertEqual((proc.returncode, proc.stderr), (0, ""))
        self.assertEqual(json.loads(proc.stdout), {"lamb": 1, "webui": 2})

        def refused(reason):
            proc = run(SNAPSHOT, "verify", backup)
            self.assertNotEqual(proc.returncode, 0, reason)
            self.assertEqual(proc.stdout, "", reason)
            return proc.stderr

        attachment = backup / "webui/uploads/attachment"
        attachment.write_bytes(b"Modified")
        self.assertIn("checksum mismatch in webui", refused("changed file"))
        attachment.unlink()
        self.assertIn("checksum mismatch in webui", refused("missing file"))
        attachment.write_bytes(b"Lesson")
        self.assertEqual(run(SNAPSHOT, "verify", backup).returncode, 0)
        for stray in ("webui/added.txt", "webui/uploads/other.db-wal"):
            (backup / stray).write_bytes(b"")
            self.assertIn("Unexpected file", refused(stray))
            (backup / stray).unlink()
        # A side file is tolerated only beside a manifest file that is a database.
        (backup / "webui/uploads/attachment-wal").write_bytes(b"")
        self.assertIn("Unexpected file", refused("side file of a non-database"))
        (backup / "webui/uploads/attachment-wal").unlink()
        (backup / "lamb/lamb_v4.db-journal").write_bytes(b"pending")
        self.assertIn("written to after the snapshot", refused("journal"))
        (backup / "lamb/lamb_v4.db-journal").unlink()
        (backup / "webui/link").symlink_to(attachment)
        self.assertIn("symlink", refused("symlink"))
        (backup / "webui/link").unlink()
        (backup / "manifest.json").write_text(json.dumps({"version": 2, "stores": {}}))
        self.assertIn("Unexpected snapshot layout", refused("manifest version"))

    # ----------------------------------------------- the store of 13 December 2026

    def test_a_destination_without_the_one_store_is_refused(self):
        first_form = self.old.parent / "first-form.db"
        with sqlite3.connect(first_form) as c:
            c.executescript("""
                CREATE TABLE X_lti_activity_users(id INTEGER PRIMARY KEY,activity_id,owi_user_id);
                CREATE TABLE X_lti_activities(id INTEGER PRIMARY KEY,organization_id);
                CREATE TABLE X_lti_activity_assistants(activity_id,assistant_id);
                CREATE TABLE X_assistants(id INTEGER PRIMARY KEY,organization_id);
            """)
            native_chat.migrate(c.cursor(), "X_")  # 0.9's first form, before today's migrations
        before = hashlib.sha256(first_form.read_bytes()).digest()
        proc = run(CLI, "--source-id", "campus", "--prefix", "X_", "--webui-db", self.old,
                   "--lamb-db", first_form, "--apply")
        self.assertEqual((proc.returncode, proc.stdout), (1, ""))
        self.assertIn("Apply the LAMB native chat schema before running the import", proc.stderr)
        self.assertEqual(hashlib.sha256(first_form.read_bytes()).digest(), before)
        proc = self.migrate_tool("--source-id", "campus", "--teacher-chats-to-creator")
        self.assertEqual((proc.returncode, proc.stdout), (1, ""))
        self.assertIn("Apply the LAMB Creator chat schema", proc.stderr)

    def test_only_the_line_the_student_ended_on_is_kept(self):
        def node(key, parent, children, role, content, **extra):
            return {"id": key, "parentId": parent, "childrenIds": children, "role": role,
                    "content": content, "timestamp": 100, **extra}

        # The student edited the second question, attached the image again and went on.
        graph = {
            "models": ["lamb_assistant.7"],
            "history": {"currentId": "a2b", "messages": {
                "q1": node("q1", None, ["a1"], "user", "first question"),
                "a1": node("a1", "q1", ["q2", "q2b"], "assistant", "first answer"),
                "q2": node("q2", "a1", ["a2"], "user", "abandoned question",
                           files=[{"type": "image", "url": image(b"left behind")},
                                  {"type": "image", "url": image(b"kept")}]),
                "a2": node("a2", "q2", [], "assistant", "abandoned answer"),
                "q2b": node("q2b", "a1", ["a2b"], "user", "edited question",
                            files=[{"type": "image", "url": image(b"kept")}]),
                "a2b": node("a2b", "q2b", [], "assistant", "kept answer"),
            }},
            # Open WebUI's flat copy of a line it showed earlier: LAMB reads the graph.
            "messages": [{"id": "q2", "role": "user", "content": "abandoned question"}],
        }
        with sqlite3.connect(self.old) as c:
            c.execute("UPDATE chat SET chat=? WHERE id='one'", (json.dumps(graph),))
        report = self.old.parent / "ledger.jsonl"
        totals = self.command("--apply", "--report", str(report))
        self.assertEqual(
            [totals[k] for k in ("imported", "message_nodes", "dropped_branch_messages",
                                 "attachment_references", "dropped_branch_attachments")],
            [1, 4, 2, 1, 1],
        )
        row = json.loads(report.read_text().splitlines()[0])
        self.assertEqual(
            [row[k] for k in ("source_messages", "destination_messages", "dropped_branch_messages",
                              "source_attachments", "destination_attachments",
                              "dropped_branch_attachments")],
            [4, 4, 2, 1, 1, 1],
        )
        with sqlite3.connect(self.new) as c:
            raw = c.execute("SELECT chat FROM X_conversations").fetchone()[0]
            stored = json.loads(raw)
            self.assertEqual(stored["history"]["currentId"], "a2b")
            self.assertEqual(
                {key: (m["parentId"], m["childrenIds"]) for key, m in stored["history"]["messages"].items()},
                {"q1": (None, ["a1"]), "a1": ("q1", ["q2b"]), "q2b": ("a1", ["a2b"]), "a2b": ("q2b", [])},
            )
            self.assertEqual(
                [m["content"] for m in selected_messages(stored)],
                ["first question", "first answer", "edited question", "kept answer"],
            )
            self.assertEqual(stored["history"]["messages"]["q2b"]["files"],
                             graph["history"]["messages"]["q2b"]["files"])
            self.assertNotIn("messages", stored)
            self.assertNotIn("abandoned", raw)
            self.assertEqual(
                c.execute("SELECT message_id,content FROM X_conversation_attachments "
                          "JOIN X_attachment_blobs USING(digest)").fetchall(),
                [("q2b", b"kept")],
            )
            self.assertEqual(c.execute("SELECT COUNT(*) FROM X_attachment_blobs").fetchone()[0], 1)

    def test_two_lines_of_one_learner_end_as_one_participant_with_both_conversations(self):
        """Juanan's case: a change of the activity's privacy setting in the LMS gave one person two
        participant lines, each with its own Open WebUI account and one conversation."""
        root = self.old.parent
        self.old, self.new = root / "juanan-webui.db", root / "juanan-lamb.db"
        with sqlite3.connect(self.new) as c:
            c.executescript("""
                CREATE TABLE X_lti_activities(id INTEGER PRIMARY KEY, organization_id INTEGER, activity_name TEXT,
                    identify_chat_originator INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE X_lti_activity_users(id INTEGER PRIMARY KEY, activity_id INTEGER, user_email TEXT,
                    user_name TEXT, user_display_name TEXT, lms_user_id TEXT, owi_user_id TEXT,
                    consent_given_at INTEGER, last_access_at INTEGER, access_count INTEGER NOT NULL DEFAULT 0,
                    is_instructor INTEGER NOT NULL DEFAULT 0, created_at INTEGER);
                CREATE TABLE X_lti_activity_assistants(activity_id, assistant_id);
                CREATE TABLE X_assistants(id INTEGER PRIMARY KEY, organization_id, owner TEXT);
                INSERT INTO X_lti_activities VALUES (1, 9, 'Seminar', 1);
                INSERT INTO X_assistants VALUES (7, 9, 'teacher@example.invalid');
                INSERT INTO X_lti_activity_assistants VALUES (1, 7);
                -- Before the change the LMS sent its user id for the name; after it, the username.
                INSERT INTO X_lti_activity_users VALUES
                    (21, 1, 'lms-9001_link@lamb-lti.local', 'lms-9001', 'lms-9001', 'lms-9001', 'owi-by-id',
                     50, 100, 2, 0, 10),
                    (22, 1, 'marta.vila_link@lamb-lti.local', 'marta.vila', 'Marta Vila', 'lms-9001', 'owi-by-name',
                     NULL, 200, 3, 0, 20);
            """)
            migrate(c.cursor(), "X_")  # the upgrade merges the two lines
            self.assertEqual(c.execute("SELECT id FROM X_lti_activity_users").fetchall(), [(22,)])
            self.assertEqual(
                c.execute("SELECT alias_id,participant_id,owi_user_id FROM X_participant_aliases").fetchall(),
                [(21, 22, "owi-by-id")],
            )
        with sqlite3.connect(self.old) as c:
            c.execute("CREATE TABLE chat(id TEXT PRIMARY KEY, user_id, title, chat, archived, created_at, updated_at)")
        self.add_chat("before-the-change", user="owi-by-id")
        self.add_chat("after-the-change", user="owi-by-name")
        report = root / "juanan.jsonl"
        result = self.command("--apply", "--report", str(report))
        self.assertEqual((result["imported"], result["placed_through_alias"]), (2, 1))
        self.assertFalse(any(key.startswith("review_") for key in result))
        placed = {r["source_chat_id"]: r["placement"]
                  for r in map(json.loads, report.read_text().splitlines()) if "source_chat_id" in r}
        self.assertEqual(placed, {"before-the-change": "alias", "after-the-change": "account"})
        with sqlite3.connect(self.new) as c:
            self.assertEqual(
                c.execute("SELECT activity_user_id, COUNT(*) FROM X_activity_conversations GROUP BY 1").fetchall(),
                [(22, 2)],
            )
            self.assertEqual(
                c.execute("SELECT DISTINCT k.activity_id FROM X_conversations c "
                          "JOIN X_access_keys k ON k.id=c.key_id").fetchall(),
                [(1,)],
            )
            # The teacher's dashboard and LEGATUS read both under the one participant.
            self.assertEqual(
                c.execute("SELECT user_id, display_name FROM X_activity_chat_reports").fetchall(),
                [(22, "Marta Vila"), (22, "Marta Vila")],
            )
        self.assertEqual(self.command("--apply")["already_imported"], 2)

    def test_merged_lines_are_never_a_guess(self):
        with sqlite3.connect(self.new) as c:
            c.executemany(
                "INSERT INTO X_participant_aliases VALUES (?,?,1,?,0)",
                [
                    (40, 11, "merged-once"),  # a line merged into participant 11
                    (41, 11, "merged-twice"),  # one account on two merged lines
                    (42, 11, "merged-twice"),
                    (43, 12, "origin"),  # an account on a live line and among merged ones
                ],
            )
        self.add_chat("merged-once", user="merged-once")
        self.add_chat("merged-twice", user="merged-twice")
        result = self.command("--apply", status=2)
        self.assertEqual(
            (result["imported"], result["placed_through_alias"], result["review_ambiguous_participant"]),
            (1, 1, 2),
        )
        with sqlite3.connect(self.new) as c:
            self.assertEqual(c.execute("SELECT activity_user_id FROM X_activity_conversations").fetchall(), [(11,)])

    def teacher_fixture(self):
        """A teacher who tried their own assistant in Open WebUI, a teacher of another
        organization, a direct learner with a Creator account, and a stranger."""
        with sqlite3.connect(self.new) as c:
            c.executescript("""
                CREATE TABLE X_Creator_users(id INTEGER PRIMARY KEY, organization_id INTEGER, user_email TEXT,
                    user_type TEXT NOT NULL DEFAULT 'creator');
                INSERT INTO X_Creator_users VALUES (70, 9, 'teacher@example.invalid', 'creator'),
                    (71, 10, 'elsewhere@example.invalid', 'creator'), (72, 9, 'learner@example.invalid', 'end_user');
                CREATE TABLE X_lamb_chats (
                    id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, assistant_id INTEGER NOT NULL,
                    title TEXT NOT NULL DEFAULT 'New Chat', created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL,
                    chat JSON NOT NULL DEFAULT '{"history": {"messages": {}}}', archived INTEGER DEFAULT 0,
                    FOREIGN KEY (user_id) REFERENCES X_Creator_users(id) ON DELETE CASCADE,
                    FOREIGN KEY (assistant_id) REFERENCES X_assistants(id) ON DELETE CASCADE);
            """)
        with sqlite3.connect(self.old) as c:
            c.execute("CREATE TABLE user(id, email)")
            c.executemany("INSERT INTO user VALUES (?,?)", [
                ("teacher-owi", "teacher@example.invalid"), ("elsewhere-owi", "elsewhere@example.invalid"),
                ("learner-owi", "learner@example.invalid"), ("stranger-owi", "stranger@example.invalid")])
            c.execute("INSERT INTO lamb_prompt_filter_states VALUES ('trial',7,'teacher-owi',9,'teacher draft','{}')")
        for key, user in (("trial", "teacher-owi"), ("abroad", "elsewhere-owi"),
                          ("direct", "learner-owi"), ("stranger", "stranger-owi")):
            self.add_chat(key, user=user)

    def test_teacher_chats_go_to_creator_only_when_asked(self):
        self.teacher_fixture()
        held = self.command("--apply", status=2)
        self.assertEqual(
            (held["imported"], held["review_teacher_chat"], held["review_unmapped_participant"]), (1, 2, 2)
        )
        self.assertFalse({"teacher_chats_imported", "teacher_chats_would_import"} & set(held))
        self.assertEqual(self.count("lamb_chats"), 0)
        preview = self.command("--teacher-chats-to-creator", status=2)
        self.assertEqual((preview["already_imported"], preview["teacher_chats_would_import"]), (1, 1))
        with sqlite3.connect(self.new) as c:
            self.assertIsNone(c.execute("SELECT 1 FROM sqlite_master WHERE name='X_creator_chat_imports'").fetchone())
        report = self.old.parent / "teachers.jsonl"
        moved = self.command("--apply", "--teacher-chats-to-creator", "--report", str(report), status=2)
        self.assertEqual(
            [moved.get(k) for k in ("already_imported", "teacher_chats_imported", "review_teacher_chat",
                                    "review_teacher_chat_other_organization", "review_unmapped_participant")],
            [1, 1, None, 1, 2],
        )
        with sqlite3.connect(self.new) as c:
            cid, user, aid, title, raw, archived, created, updated = c.execute(
                "SELECT id,user_id,assistant_id,title,chat,archived,created_at,updated_at FROM X_lamb_chats"
            ).fetchone()
            self.assertEqual((user, aid, title, archived, created, updated), (70, 7, "title", 1, 100, 101))
            self.assertEqual(sorted(json.loads(raw)["history"]["messages"]), ["a", "c"])
            self.assertEqual([m["content"] for m in selected_messages(json.loads(raw))], ["question", "selected"])
            self.assertEqual(
                c.execute("SELECT * FROM X_prompt_filter_states").fetchall(),
                [(cid, 7, "70", 9, "teacher draft", "{}")],
            )
            self.assertEqual(c.execute("SELECT source_chat_id,native_id FROM X_creator_chat_imports").fetchall(),
                             [("trial", cid)])
            # Nothing of the teacher's reaches an activity.
            self.assertEqual(c.execute("SELECT COUNT(*) FROM X_conversations WHERE id=?", (cid,)).fetchone()[0], 0)
        entry = next(r for r in map(json.loads, report.read_text().splitlines()) if r.get("source_chat_id") == "trial")
        self.assertEqual(
            [entry[k] for k in ("status", "placement", "creator_user_id", "source_messages",
                                "destination_messages", "dropped_branch_messages", "destination_attachments")],
            ["imported", "creator", 70, 2, 2, 1, 0],
        )
        self.assertNotIn("activity_id", entry)
        self.assertNotIn("question", report.read_text())

    def test_a_teachers_address_is_matched_without_regard_to_case(self):
        """Marc, 14 December 2026: the two stores did not always spell an address alike. An
        address that two Creator teachers share apart from case names neither."""
        self.teacher_fixture()
        with sqlite3.connect(self.new) as c:
            c.executemany("INSERT INTO X_Creator_users VALUES (?,?,?,?)", [
                (73, 9, 'twin@example.invalid', 'creator'), (74, 9, 'Twin@Example.invalid', 'creator'),
                (75, 9, 'Solo@Example.invalid', 'end_user'), (76, 9, 'solo@example.invalid', 'creator')])
        with sqlite3.connect(self.old) as c:
            c.execute("UPDATE user SET email=' TEACHER@Example.Invalid ' WHERE id='teacher-owi'")
            c.executemany("INSERT INTO user VALUES (?,?)", [("twin-owi", "TWIN@example.invalid"),
                                                             ("solo-owi", "SOLO@example.invalid")])
        self.add_chat("twin", user="twin-owi")
        self.add_chat("solo", user="solo-owi")
        report = self.old.parent / "case.jsonl"
        moved = self.command("--apply", "--teacher-chats-to-creator", "--report", str(report), status=2)
        self.assertEqual(
            [moved.get(k) for k in ("teacher_chats_imported", "review_teacher_chat_ambiguous_address",
                                    "review_teacher_chat_other_organization")],
            [2, 1, 1],
        )
        with sqlite3.connect(self.new) as c:
            self.assertEqual(sorted(r[0] for r in c.execute("SELECT user_id FROM X_lamb_chats")), [70, 76])
        held = {r["source_chat_id"]: r.get("reason") for r in map(json.loads, report.read_text().splitlines())
                if r.get("source_chat_id")}
        self.assertEqual(held["twin"], "teacher_chat_ambiguous_address")
        # Without the flag the recognised teachers' conversations are held as theirs, the shared address as shared.
        again = self.command(status=2)
        self.assertEqual((again["teacher_chats_already_imported"], again["review_teacher_chat_ambiguous_address"]), (2, 1))

    def test_rerun_imports_nothing_twice_in_either_store(self):
        self.teacher_fixture()
        self.add_chat("with-image", dict(self.graph, files=[{"type": "image", "url": image(b"image")}]))
        tables = ("conversations", "activity_conversations", "conversation_prompts", "conversation_attachments",
                  "attachment_blobs", "access_keys", "chat_imports", "lamb_chats", "prompt_filter_states",
                  "creator_chat_imports")
        first = self.command("--apply", "--teacher-chats-to-creator", status=2)
        self.assertEqual((first["imported"], first["teacher_chats_imported"]), (2, 1))
        stored = {table: self.count(table) for table in tables}
        self.assertEqual(stored, dict(zip(tables, (2, 2, 1, 1, 1, 1, 2, 1, 1, 1))))
        # Without the flag the teacher's imported chat is still reported as imported, not held.
        for flags in (["--teacher-chats-to-creator"], []):
            again = self.command("--apply", *flags, status=2)
            self.assertEqual((again["already_imported"], again["teacher_chats_already_imported"]), (2, 1))
            self.assertFalse({"imported", "teacher_chats_imported"} & set(again))
            self.assertEqual({table: self.count(table) for table in tables}, stored)
        # A teacher may delete the imported chat; the receipt neither stops that nor brings it back.
        with sqlite3.connect(self.new) as c:
            c.execute("PRAGMA foreign_keys=ON")
            c.execute("DELETE FROM X_lamb_chats")
        again = self.command("--apply", "--teacher-chats-to-creator", status=2)
        self.assertEqual(again["teacher_chats_already_imported"], 1)
        self.assertEqual(self.count("lamb_chats"), 0)

    def test_receipt_before_a_participant_merge_requires_the_exact_alias_and_original_source(self):
        self.assertEqual(self.command("--apply")["imported"], 1)
        with sqlite3.connect(self.new) as c:
            c.execute("UPDATE X_lti_activity_users SET id=22,owi_user_id='new-account' WHERE id=11")
            c.execute("UPDATE X_activity_conversations SET activity_user_id=22")
            c.execute("INSERT INTO X_participant_aliases VALUES (11,22,1,'origin',1)")
            c.execute("UPDATE X_activity_conversations SET title='Kept my edits'")
        self.assertEqual(self.command("--apply")["already_imported"], 1)
        with sqlite3.connect(self.new) as c:
            self.assertEqual(c.execute("SELECT title FROM X_activity_conversations").fetchall(), [("Kept my edits",)])
            c.execute("UPDATE X_participant_aliases SET activity_id=2")
        self.assertEqual(self.command("--apply", status=2)["review_source_changed"], 1)
        with sqlite3.connect(self.new) as c:
            c.execute("UPDATE X_participant_aliases SET activity_id=1")
        with sqlite3.connect(self.old) as c:
            c.execute("UPDATE chat SET title='Actual source edit'")
        self.assertEqual(self.command("--apply", status=2)["review_source_changed"], 1)

    def test_picture_mirrors_are_paired_per_occurrence_and_tutor_capability(self):
        picture = image(b"one")
        self.graph["history"]["messages"]["a"].update(
            files=[{"type": "image", "url": picture}],
            content=[{"type": "text", "text": "Question"}, {"type": "image_url", "image_url": {"url": picture}}],
        )
        self.graph["files"] = [{"type": "image", "url": image(b"archive")}]
        self.add_chat("with-mirror")
        self.assertEqual(self.command("--apply")["attachment_references"], 2)
        self.assertEqual(self.command("--apply")["already_imported"], 2)
        with sqlite3.connect(self.new) as c:
            cid, raw = c.execute("SELECT id,chat FROM X_conversations JOIN X_chat_imports ON native_id=id "
                                 "WHERE source_chat_id='with-mirror'").fetchone()
            text = json.loads(raw)["history"]["messages"]["a"]["content"]
            self.assertEqual(text, "Question")
            self.assertEqual(conversations.pending_attachments(c, "X_", cid), 0)
            self.assertEqual(len(conversations.attachments(c, "X_", cid)), 2)
            files = conversations._files_by_message(c, "X_", cid)["a"]
            self.assertEqual(len(files), 1)
            for vision in (False, True):
                payload = json.dumps(conversations.model_messages(text, files, pictures=vision))
                self.assertEqual(payload.count('"type": "image_url"'), int(vision))
                if not vision:
                    self.assertIn("Attached picture", payload)
            outside = self.graph["history"]["messages"]["a"]["content"]
            self.assertEqual(conversations.model_messages(outside, [])[0]["content"], outside)

    def test_repair_existing_receipts_preserves_new_turns_drafts_and_shared_bytes(self):
        import uuid
        from lamb.modules.chat.student import _upload_id
        self.command("--apply")
        with sqlite3.connect(self.new) as c:
            cid = c.execute("SELECT id FROM X_conversations").fetchone()[0]
            line = self.graph["history"]
            line["messages"]["c"]["childrenIds"] = ["later"]
            line["messages"]["later"] = {"id": "later", "role": "user", "parentId": "c", "content": "continued"}
            line["currentId"] = "later"
            line["messages"]["a"]["content"] = [
                {"type": "text", "text": "Question"}, {"type": "image_url", "image_url": {"url": image(b"shared")}}]
            c.execute("UPDATE X_conversations SET chat=?,revision=5", (json.dumps(self.graph),))
            for i, (mid, content) in enumerate([("", b"archive"), ("a", b"shared"), ("b", b"shared"), ("b", b"discard")]):
                file_id = str(uuid.uuid5(uuid.UUID(cid), str(i)))
                digest = hashlib.sha256(content).hexdigest()
                c.execute("INSERT OR IGNORE INTO X_attachment_blobs VALUES (?,?)", (digest, content))
                c.execute("INSERT INTO X_conversation_attachments VALUES (?,?,?,?,?,?)",
                          (file_id, cid, mid, "picture.png", "image/png", digest))
            draft = conversations.add_attachment(c, "X_", cid, "draft.txt", "text/plain", b"pending")
            # Receipts make retries deterministic, just like archived file IDs.
            # Both kinds of new draft must remain removable after a repair.
            retry = conversations.add_attachment(c, "X_", cid, "retry.txt", "text/plain", b"pending",
                                                 file_id=_upload_id(uuid.UUID(cid), uuid.uuid4(), 5))
            totals = conversations.align_imports(c.cursor(), "X_")
            self.assertEqual(totals, dict(conversations=1, omitted_messages=1, omitted_files=2,
                                          duplicate_files=0, files_kept_with_chat=1, blobs_released=1))
            changes = c.total_changes
            self.assertIsNone(conversations.align_imports(c.cursor(), "X_"))
            self.assertEqual(c.total_changes, changes)
            raw, revision = c.execute("SELECT chat,revision FROM X_conversations").fetchone()
            self.assertEqual(revision, 5)
            self.assertNotIn("original", raw)
            self.assertEqual([m["content"] for m in conversations.messages({"chat": raw})],
                             ["Question", "selected", "continued"])
            self.assertCountEqual(c.execute("SELECT id FROM X_conversation_attachments WHERE message_id=''").fetchall(),
                                  [(draft,), (retry,)])
            self.assertEqual({r[0] for r in c.execute("SELECT content FROM X_attachment_blobs")},
                             {b"archive", b"shared", b"pending"})
            self.assertEqual(len(conversations.attachments(c, "X_", cid)), 4)
        self.assertEqual(self.command("--apply")["already_imported"], 1)
