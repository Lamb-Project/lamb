"""Offline import acceptance against actual SQLite files and the operator command."""

import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from lamb.native_chat import migrate, selected_messages


CLI = Path(__file__).resolve().parents[1] / "scripts" / "migrate_student_chats.py"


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
                CREATE TABLE X_lti_activity_users(id INTEGER PRIMARY KEY,activity_id,owi_user_id);
                CREATE TABLE X_lti_activities(id INTEGER PRIMARY KEY,organization_id);
                CREATE TABLE X_lti_activity_assistants(activity_id,assistant_id);
                CREATE TABLE X_assistants(id INTEGER PRIMARY KEY,organization_id);
                CREATE TABLE X_prompt_filter_states(chat_id,assistant_id,owner,organization_id,system_prompt,definition);
                INSERT INTO X_lti_activity_users VALUES (11,1,'origin');
                INSERT INTO X_lti_activities VALUES (1,9);
                INSERT INTO X_assistants VALUES (7,9);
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
        self.assertEqual(self.command("--apply")["message_nodes"], 3)
        self.assertEqual(self.command("--apply")["already_imported"], 1)
        self.assertEqual(hashlib.sha256(self.old.read_bytes()).digest(), old_hash)
        with sqlite3.connect(self.new) as c:
            cid, uid, aid, title, raw, archived, created, updated, revision = c.execute(
                "SELECT id,activity_user_id,assistant_id,title,chat,archived,created_at,updated_at,revision FROM X_student_chats"
            ).fetchone()
            self.assertEqual(
                (uid, aid, title, archived, created, updated, revision),
                (11, 7, "title", 1, 100, 101, 0),
            )
            self.assertEqual(json.loads(raw), self.graph)
            self.assertEqual(
                [x["content"] for x in selected_messages(json.loads(raw))],
                ["question", "selected"],
            )
            self.assertEqual(
                c.execute("SELECT * FROM X_student_prompt_filter_states").fetchone(),
                (cid, 7, "11", 9, "retained draw", "{}"),
            )

    def test_changed_source_preserves_native_edits(self):
        self.command("--apply")
        with sqlite3.connect(self.old) as c:
            c.execute("UPDATE chat SET title='changed upstream'")
        with sqlite3.connect(self.new) as c:
            c.execute("UPDATE X_student_chats SET title='native edit'")
        self.assertEqual(self.command("--apply", status=2)["review_source_changed"], 1)
        with sqlite3.connect(self.new) as c:
            self.assertEqual(
                c.execute("SELECT title FROM X_student_chats").fetchone()[0],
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
            c.execute("INSERT INTO X_lti_activity_users VALUES (12,1,'origin')")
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
                "student_chats",
                "student_prompt_filter_states",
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
                    "SELECT filename,content FROM X_student_chat_attachments JOIN X_student_attachment_blobs USING(digest)"
                ).fetchone(),
                ("lesson.txt", b"lesson contents"),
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
                c.execute("SELECT content FROM X_student_attachment_blobs").fetchone()[
                    0
                ],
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
                row["source_messages"],
                row["destination_messages"],
            ),
            (1, [7], 3, 3),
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
                ALTER TABLE X_assistants ADD COLUMN owner TEXT;
                UPDATE X_assistants SET owner='teacher@example.invalid';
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

    def test_multi_assistant_history_retains_each_prompt_only_under_a_common_owner(
        self,
    ):
        with sqlite3.connect(self.new) as c:
            c.execute("ALTER TABLE X_assistants ADD COLUMN owner")
            c.execute("UPDATE X_assistants SET owner='teacher-a'")
            c.execute("INSERT INTO X_assistants VALUES (8,9,'teacher-b')")
            c.execute("INSERT INTO X_lti_activity_assistants VALUES (1,8)")
        self.graph["models"].append("lamb_assistant.8")
        self.graph["history"]["messages"]["c"]["model"] = "lamb_assistant.8"
        with sqlite3.connect(self.old) as c:
            c.execute("UPDATE chat SET chat=?", (json.dumps(self.graph),))
            c.execute(
                "INSERT INTO lamb_prompt_filter_states VALUES ('one',8,'origin',9,'second instructions','{}')"
            )
        self.assertEqual(
            self.command("--apply", status=2)["review_multiple_assistant_owners"], 1
        )
        with sqlite3.connect(self.new) as c:
            self.assertEqual(
                c.execute("SELECT COUNT(*) FROM X_student_chats").fetchone()[0], 0
            )
            c.execute("UPDATE X_assistants SET owner='teacher-a' WHERE id=8")
        self.assertEqual(self.command("--apply")["imported"], 1)
        with sqlite3.connect(self.new) as c:
            self.assertEqual(
                c.execute("SELECT assistant_id FROM X_student_chats").fetchone()[0], 8
            )
            self.assertEqual(
                c.execute(
                    "SELECT assistant_id,system_prompt FROM X_student_prompt_filter_states ORDER BY assistant_id"
                ).fetchall(),
                [(7, "retained draw"), (8, "second instructions")],
            )
            self.assertEqual(
                c.execute(
                    "SELECT assistant_id FROM X_student_chat_assistants ORDER BY assistant_id"
                ).fetchall(),
                [(7,), (8,)],
            )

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
