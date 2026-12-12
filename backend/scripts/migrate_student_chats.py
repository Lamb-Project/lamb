"""Offline native activity chat import. Run against matched, backed-up snapshots."""

import argparse
import base64
import binascii
import mimetypes
import os
from collections import Counter
from contextlib import closing
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import sys
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.legacy_chat_grants import (
    grant_import,
    import_passwords,
    publication_member,
)
from lamb.native_chat import graph_messages, pack, selected_messages, validate_prefix


class Unmapped(ValueError):
    """A counted source exception that leaves both data and permissions intact."""


def sqlite_file(path, mode):
    db = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=" + mode, uri=True)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA trusted_schema=OFF")
    db.execute("PRAGMA foreign_keys=ON")
    return db


def table_exists(db, name):
    return db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone()


def read_chat(row):
    try:
        chat = json.loads(row["chat"])
        if not isinstance(chat, dict):
            raise ValueError("invalid_chat")
        messages = graph_messages(chat)
    except (ValueError, TypeError) as exc:
        raise Unmapped("invalid_graph") from exc
    models = chat.get("models")
    if not isinstance(models, list):
        raise Unmapped("unknown_model")
    refs = list(models) + [m["model"] for m in messages.values() if m.get("model")]
    if not refs or any(
        not isinstance(ref, str)
        or not re.fullmatch(r"lamb_assistant\.[0-9]{1,16}", ref)
        for ref in refs
    ):
        raise Unmapped("unknown_model")
    ids = {int(ref.split(".")[1]) for ref in refs}
    if len(ids) == 1:
        active = next(iter(ids))
    else:
        active_model = next(
            (
                msg["model"]
                for msg in reversed(selected_messages(chat))
                if msg["role"] == "assistant" and msg.get("model")
            ),
            None,
        )
        if not active_model:
            raise Unmapped("multiple_assistants")
        active = int(active_model.split(".")[1])
    return chat, active, messages, ids


def participant(db, p, source_user, assistant_id):
    rows = db.execute(
        f"""SELECT u.id, u.activity_id, a.organization_id FROM {p}lti_activity_users u
        JOIN {p}lti_activities a ON a.id=u.activity_id WHERE u.owi_user_id=?""",
        (source_user,),
    ).fetchall()
    if len(rows) != 1:
        raise Unmapped("ambiguous_participant" if rows else "unmapped_participant")
    member = rows[0]
    allowed = db.execute(
        f"""SELECT 1 FROM {p}lti_activity_users u
        JOIN {p}lti_activity_assistants x ON x.activity_id=u.activity_id
        JOIN {p}assistants s ON s.id=x.assistant_id
        WHERE u.id=? AND s.id=? AND s.organization_id=?""",
        (member["id"], assistant_id, member["organization_id"]),
    ).fetchone()
    if not allowed:
        raise Unmapped("assistant_binding_needs_review")
    return member


MAX_ATTACHMENT_BYTES = 64 * 1024 * 1024


def extract_attachments(source, row, chat, messages, uploads):
    """Resolve references within the offline snapshot. Never fetch a remote URL."""
    items = []
    for message_id, message in [("", chat), *messages.items()]:
        file_list = message.get("files")
        if file_list is not None and not isinstance(file_list, list):
            raise Unmapped("invalid_attachment_reference")
        refs = list(file_list or [])
        content = message.get("content")
        if isinstance(content, list):
            refs.extend(
                {"url": part["image_url"]["url"]}
                for part in content
                if isinstance(part, dict)
                and isinstance(part.get("image_url"), dict)
                and isinstance(part["image_url"].get("url"), str)
            )
        for ref in refs:
            if not isinstance(ref, dict):
                raise Unmapped("invalid_attachment_reference")
            url = ref.get("url") or ""
            if not isinstance(url, str):
                raise Unmapped("invalid_attachment_reference")
            if url.startswith("data:"):
                header, sep, encoded = url.partition(",")
                match = re.fullmatch(
                    r"data:(image/(?:png|jpeg|gif|webp));base64", header, re.I
                )
                if (
                    not match
                    or not sep
                    or len(encoded) > 4 * ((MAX_ATTACHMENT_BYTES + 2) // 3)
                ):
                    raise Unmapped("unsupported_embedded_attachment")
                try:
                    data = base64.b64decode(encoded, validate=True)
                except (ValueError, binascii.Error) as exc:
                    raise Unmapped("invalid_embedded_attachment") from exc
                mime = match[1].lower()
                name = "image" + (mimetypes.guess_extension(mime) or ".bin")
            else:
                nested = ref.get("file") or {}
                file_id = ref.get("id") or (
                    nested.get("id") if isinstance(nested, dict) else None
                )
                match = re.fullmatch(
                    r"/api/v1/files/([A-Za-z0-9_-]+)(?:/content)?/?", url
                )
                if not file_id and match:
                    file_id = match[1]
                if not isinstance(file_id, str) or not table_exists(source, "file"):
                    raise Unmapped("unresolved_attachment_reference")
                record = source.execute(
                    "SELECT user_id,filename,path,meta FROM file WHERE id=?", (file_id,)
                ).fetchone()
                if not record or record["user_id"] != row["user_id"]:
                    raise Unmapped("attachment_owner_needs_review")
                if not uploads or not record["path"]:
                    raise Unmapped("attachment_snapshot_required")
                stored = str(record["path"])
                if "://" in stored or ".." in Path(stored).parts:
                    raise Unmapped("external_attachment_storage")
                path = Path(uploads) / Path(stored).name
                if path.is_symlink() or not path.is_file():
                    raise Unmapped("missing_attachment")
                if path.stat().st_size > MAX_ATTACHMENT_BYTES:
                    raise Unmapped("large_attachment_needs_review")
                data = path.read_bytes()
                name = Path(record["filename"] or "attachment").name
                mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
            digest = hashlib.sha256(data).hexdigest()
            items.append((message_id, name, mime, digest, data))
    return items


def import_rows(
    source,
    target,
    prefix,
    source_id,
    apply,
    uploads=None,
    accounts=None,
    publications=None,
    passwords=None,
    report=None,
):
    p = validate_prefix(prefix)
    if not source_id.strip():
        raise ValueError("Supply a stable installation identifier")
    if not table_exists(target, p + "chat_imports"):
        raise ValueError("Apply the LAMB native chat schema before running the import")
    has_states = table_exists(source, "lamb_prompt_filter_states")
    counts = Counter()
    source.execute("BEGIN")
    target.execute("BEGIN IMMEDIATE" if apply else "BEGIN")
    try:
        import_passwords(source, target, p, source_id, passwords or {}, apply, counts)
        grant_import(source, target, p, source_id, accounts or {}, apply, counts)
        for row in source.execute("SELECT * FROM chat ORDER BY id"):
            counts["source_chats"] += 1
            entry = {"source_chat_id": row["id"]} if report is not None else None
            if apply:
                target.execute("SAVEPOINT source_chat")
            try:
                chat, aid, messages, assistant_ids = read_chat(row)
                binding = (publications or {}).get(row["id"])
                if binding is None:
                    member = participant(target, p, row["user_id"], aid)
                else:
                    try:
                        member = publication_member(
                            source, target, p, row, aid, binding, apply
                        )
                    except ValueError as exc:
                        raise Unmapped(str(exc)) from exc
                if len(assistant_ids) > 1:
                    if binding is not None:
                        raise Unmapped("multi_assistant_publication")
                    owners = set()
                    for historical_id in assistant_ids:
                        participant(target, p, row["user_id"], historical_id)
                        owner = target.execute(
                            f"SELECT owner FROM {p}assistants WHERE id=?",
                            (historical_id,),
                        ).fetchone()[0]
                        if not owner:
                            raise Unmapped("unknown_assistant_owner")
                        owners.add(owner)
                    if len(owners) > 1:
                        raise Unmapped("multiple_assistant_owners")
                states = []
                if has_states:
                    states = [
                        dict(x)
                        for x in source.execute(
                            "SELECT assistant_id, owner, organization_id, system_prompt, definition "
                            "FROM lamb_prompt_filter_states WHERE chat_id=? ORDER BY assistant_id",
                            (row["id"],),
                        )
                    ]
                if any(
                    s["owner"] != row["user_id"]
                    or s["organization_id"] != member["organization_id"]
                    or s["assistant_id"] not in assistant_ids
                    for s in states
                ):
                    raise Unmapped("prompt_state_binding_needs_review")
                attachments = extract_attachments(source, row, chat, messages, uploads)
                attachment_metadata = [item[:4] for item in attachments]
                digest = hashlib.sha256(
                    pack(
                        [
                            dict(row),
                            states,
                            binding if binding is not None else member["id"],
                            aid,
                        ]
                        + ([attachment_metadata] if attachments else [])
                    ).encode()
                ).hexdigest()
                if entry is not None:
                    entry.update(
                        activity_id=member["activity_id"],
                        assistant_ids=sorted(assistant_ids),
                        source_messages=len(messages),
                        source_attachments=len(attachments),
                    )
                receipt = target.execute(
                    f"SELECT digest,native_id FROM {p}chat_imports WHERE source_id=? AND source_chat_id=?",
                    (source_id, row["id"]),
                ).fetchone()
                if receipt:
                    if receipt[0] != digest:
                        raise Unmapped("source_changed")
                    if entry is not None:
                        entry.update(
                            status="already_imported", native_id=receipt["native_id"]
                        )
                    counts["already_imported"] += 1
                    continue
                cid = str(
                    uuid.uuid5(
                        uuid.NAMESPACE_URL,
                        pack(["lamb/student-chat", source_id, row["id"]]),
                    )
                )
                if (
                    not isinstance(row["created_at"], int)
                    or not isinstance(row["updated_at"], int)
                    or row["archived"] not in (0, 1)
                ):
                    raise Unmapped("invalid_metadata")
                if apply:
                    target.execute(
                        f"""INSERT INTO {p}student_chats
                        (id,activity_user_id,assistant_id,title,chat,archived,created_at,updated_at)
                        VALUES (?,?,?,?,?,?,?,?)""",
                        (
                            cid,
                            member["id"],
                            aid,
                            row["title"] or "",
                            row["chat"],
                            row["archived"],
                            row["created_at"],
                            row["updated_at"],
                        ),
                    )
                    if len(assistant_ids) > 1:
                        target.executemany(
                            f"INSERT INTO {p}student_chat_assistants VALUES (?,?)",
                            ((cid, item) for item in sorted(assistant_ids)),
                        )
                    for position, (message_id, name, mime, checksum, data) in enumerate(
                        attachments
                    ):
                        file_id = str(uuid.uuid5(uuid.UUID(cid), str(position)))
                        target.execute(
                            f"INSERT OR IGNORE INTO {p}student_attachment_blobs VALUES (?,?)",
                            (checksum, data),
                        )
                        target.execute(
                            f"INSERT INTO {p}student_chat_attachments VALUES (?,?,?,?,?,?)",
                            (file_id, cid, message_id, name, mime, checksum),
                        )
                    for s in states:
                        target.execute(
                            f"""INSERT INTO {p}student_prompt_filter_states
                            (chat_id, assistant_id, owner, organization_id, system_prompt, definition)
                            VALUES (?,?,?,?,?,?)""",
                            (
                                cid,
                                s["assistant_id"],
                                str(member["id"]),
                                member["organization_id"],
                                s["system_prompt"],
                                s["definition"],
                            ),
                        )
                    target.execute(
                        f"INSERT INTO {p}chat_imports VALUES (?,?,?,?)",
                        (source_id, row["id"], digest, cid),
                    )
                if entry is not None:
                    entry.update(
                        status="imported" if apply else "would_import", native_id=cid
                    )
                counts["imported" if apply else "would_import"] += 1
                counts["message_nodes"] += len(messages)
                counts["attachment_references"] += len(attachments)
            except Unmapped as exc:
                if apply:
                    target.execute("ROLLBACK TO source_chat")
                if entry is not None:
                    entry.update(status="review", reason=str(exc))
                counts["review_" + str(exc)] += 1
            finally:
                if apply:
                    target.execute("RELEASE source_chat")
                if entry is not None:
                    if entry.get("status") in ("imported", "already_imported"):
                        native = target.execute(
                            f"SELECT chat FROM {p}student_chats WHERE id=?",
                            (entry["native_id"],),
                        ).fetchone()
                        entry["destination_messages"] = (
                            len(graph_messages(json.loads(native[0])))
                            if native
                            else None
                        )
                        entry["destination_attachments"] = target.execute(
                            f"SELECT COUNT(*) FROM {p}student_chat_attachments WHERE chat_id=?",
                            (entry["native_id"],),
                        ).fetchone()[0]
                    report.write(json.dumps(entry, sort_keys=True) + "\n")
        if apply:
            target.commit()
    finally:
        target.rollback()
        source.rollback()
    return dict(counts)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--webui-db", type=Path, required=True)
    parser.add_argument("--lamb-db", type=Path, required=True)
    parser.add_argument(
        "--source-id", required=True, help="Reuse the same installation ID on every run"
    )
    parser.add_argument(
        "--uploads",
        type=Path,
        help="Local uploads directory from the matching stopped WebUI volume snapshot",
    )
    parser.add_argument("--prefix", default="LAMB_")
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Write to the destination (default is a read-only dry run)",
    )
    parser.add_argument(
        "--account-map",
        type=Path,
        help="Reviewed JSON object mapping historical WebUI user IDs to native account IDs",
    )
    parser.add_argument(
        "--password-map",
        type=Path,
        help="Separately reviewed WebUI to LAMB account IDs for restoring existing password logins",
    )
    parser.add_argument(
        "--publication-map",
        type=Path,
        help="Reviewed mapping from historical chat ID to original LMS installation, link and subject",
    )
    parser.add_argument(
        "--report",
        type=Path,
        help="New private JSONL file with per-conversation IDs, counts and review reasons",
    )
    args = parser.parse_args()
    publications = (
        json.loads(args.publication_map.read_text()) if args.publication_map else {}
    )
    if not isinstance(publications, dict):
        parser.error("Expected a mapping keyed by historical chat ID")
    accounts = json.loads(args.account_map.read_text()) if args.account_map else {}
    if (
        not isinstance(accounts, dict)
        or any(type(value) is not int or value < 1 for value in accounts.values())
        or len(accounts.values()) != len(set(accounts.values()))
    ):
        parser.error(
            "The reviewed account map must identify unique positive account IDs"
        )
    passwords = json.loads(args.password_map.read_text()) if args.password_map else {}
    if (
        not isinstance(passwords, dict)
        or any(type(value) is not int or value < 1 for value in passwords.values())
        or len(passwords) != len(set(passwords.values()))
    ):
        parser.error(
            "The reviewed password map must identify unique positive account IDs"
        )
    if args.webui_db.samefile(args.lamb_db):
        parser.error("Source and destination must be separate files")
    with (
        closing(sqlite_file(args.webui_db, "ro")) as source,
        closing(sqlite_file(args.lamb_db, "rw" if args.apply else "ro")) as target,
    ):
        from contextlib import nullcontext

        output = (
            open(
                args.report, "x", opener=lambda path, flags: os.open(path, flags, 0o600)
            )
            if args.report
            else nullcontext()
        )
        with output as report:
            counts = import_rows(
                source,
                target,
                args.prefix,
                args.source_id,
                args.apply,
                args.uploads,
                accounts,
                publications,
                passwords,
                report,
            )
            if report is not None:
                report.write(
                    json.dumps(
                        {"completed": True, "applied": args.apply, "totals": counts},
                        sort_keys=True,
                    )
                    + "\n"
                )
    print(json.dumps(counts, sort_keys=True))
    return 2 if any(key.startswith("review_") for key in counts) else 0


if __name__ == "__main__":
    sys.exit(main())
