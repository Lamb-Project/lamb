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
import tempfile
import time
import uuid

# Siblings are imported by file name from this directory, never through a package
# called `scripts`: another installed `scripts` package would shadow that name.
HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
from legacy_chat_grants import (
    grant_import,
    import_passwords,
    publication_member,
)
from lamb.native_chat import (graph_messages, historical_file_id, normalize_file_parts, pack,
                              selected_line, selected_messages, validate_prefix)
from lamb.participants import participant_for_alias

# The store of 13 December 2026: what was said, under the activity's key and with no person
# (lamb.access_keys, lamb.conversations); the activity's own index of whose conversation is
# whose; the participant lines merged away at the upgrade (lamb.participants).
NATIVE_TABLES = (
    "access_keys",
    "conversations",
    "conversation_assistants",
    "conversation_prompts",
    "attachment_blobs",
    "conversation_attachments",
    "activity_conversations",
    "participant_aliases",
    "chat_imports",
)
# A teacher's own conversations go to that teacher's Creator chats.
CREATOR_TABLES = ("Creator_users", "lamb_chats", "prompt_filter_states")
RECEIPTS = {"activity": "chat_imports", "creator": "creator_chat_imports"}
# No foreign key to lamb_chats: a teacher may delete an imported chat, and the receipt that
# stays behind keeps a rerun from bringing it back.
CREATOR_RECEIPTS = """CREATE TABLE IF NOT EXISTS {p}creator_chat_imports (
    source_id TEXT NOT NULL, source_chat_id TEXT NOT NULL, digest TEXT NOT NULL,
    native_id TEXT NOT NULL UNIQUE, PRIMARY KEY(source_id, source_chat_id))"""


class Unmapped(ValueError):
    """A counted source exception that leaves both data and permissions intact."""


class SourceRefused(ValueError):
    """The destination holds receipts under other installation IDs; args[0] lists them."""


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


def known_sources(target, p):
    """Every installation ID the destination holds import receipts for."""
    ids = set()
    for table in (
        "chat_imports",
        "creator_chat_imports",
        "chat_grant_imports",
        "chat_password_imports",
    ):
        if table_exists(target, p + table):
            ids.update(
                row[0]
                for row in target.execute(f"SELECT DISTINCT source_id FROM {p}{table}")
            )
    return sorted(ids)


def check_schema(target, p, teacher_chats):
    """The destination must hold the store of 13 December 2026, its receipts naming it."""
    ready = all(table_exists(target, p + table) for table in NATIVE_TABLES) and {
        row["table"]
        for row in target.execute(f"PRAGMA foreign_key_list({p}chat_imports)")
    } == {p + "conversations"}
    if not ready:
        raise ValueError("Apply the LAMB native chat schema before running the import")
    if teacher_chats and not all(table_exists(target, p + t) for t in CREATOR_TABLES):
        raise ValueError(
            "Apply the LAMB Creator chat schema before importing teachers' conversations"
        )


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
    """The participant line a conversation belongs to, and how it was found.

    First the line that carries the conversation's Open WebUI account. A line merged away at
    the upgrade is gone, so its account is then looked up among the aliases and the
    conversation goes to the line it was merged into (lamb.participants). Never a first
    match: more than one candidate is held for review.
    """
    member_sql = f"""SELECT u.id, u.activity_id, a.organization_id FROM {p}lti_activity_users u
        JOIN {p}lti_activities a ON a.id=u.activity_id"""
    rows = db.execute(member_sql + " WHERE u.owi_user_id=?", (source_user,)).fetchall()
    merged = {
        row[0]
        for row in db.execute(
            f"SELECT participant_id FROM {p}participant_aliases WHERE owi_user_id=?",
            (source_user,),
        )
    }
    if len(rows) > 1 or (rows and merged - {rows[0]["id"]}):
        raise Unmapped("ambiguous_participant")
    placement = "account"
    if not rows:
        survivor = participant_for_alias(db, p, source_user)
        if survivor is None:
            raise Unmapped("ambiguous_participant" if merged else "unmapped_participant")
        rows = db.execute(member_sql + " WHERE u.id=?", (survivor,)).fetchall()
        if not rows:
            raise Unmapped("unmapped_participant")
        placement = "alias"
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
    return member, placement


def teacher_finder(source, target, p):
    """How to recognise a teacher's own Open WebUI account: its address is a Creator account's.

    The addresses are compared without regard to upper and lower case or surrounding spaces,
    because the two stores did not always spell an address alike (Marc, 14 December 2026). An
    address that two Creator teachers share in that comparison names neither of them: the
    conversation is held as teacher_chat_ambiguous_address.

    None when either store lacks what that takes. End users have Creator accounts too, but
    they are learners, never teachers.
    """
    if not table_exists(source, "user") or not table_exists(target, p + "Creator_users"):
        return None
    columns = {row[1] for row in target.execute(f"PRAGMA table_info({p}Creator_users)")}
    if not {"id", "user_email", "organization_id"} <= columns:
        return None
    kind = " AND user_type='creator'" if "user_type" in columns else ""
    by_address = {}
    for account in target.execute(
        f"SELECT id, organization_id, user_email FROM {p}Creator_users WHERE user_email IS NOT NULL{kind}"
    ):
        if isinstance(account["user_email"], str) and account["user_email"].strip():
            by_address.setdefault(account["user_email"].strip().lower(), []).append(account)

    def find(source_user):
        found = source.execute(
            "SELECT email FROM user WHERE id=?", (source_user,)
        ).fetchall()
        if len(found) != 1 or not isinstance(found[0][0], str) or not found[0][0].strip():
            return None
        accounts = by_address.get(found[0][0].strip().lower(), [])
        if len(accounts) > 1:
            raise Unmapped("teacher_chat_ambiguous_address")
        return accounts[0] if accounts else None

    return find


def teacher_member(target, p, teacher, assistant_id):
    """A teacher's chat goes to their Creator chats only with an assistant of their organization."""
    found = target.execute(
        f"SELECT organization_id FROM {p}assistants WHERE id=?", (assistant_id,)
    ).fetchone()
    if not found or teacher["organization_id"] is None:
        raise Unmapped("teacher_chat_other_organization")
    if found[0] != teacher["organization_id"]:
        raise Unmapped("teacher_chat_other_organization")
    return {"id": teacher["id"], "organization_id": teacher["organization_id"]}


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


def source_digest(row, states, placement, assistant, attachments):
    # This is the original receipt format. Include every source reference, even if
    # storage collapses a mirrored image or omits a discarded branch.
    fields = [dict(row), states, placement, assistant]
    if attachments:
        fields.append(attachments)
    return hashlib.sha256(pack(fields).encode()).hexdigest()


def matches_alias_receipt(db, p, row, member, states, aid, metadata, receipt):
    """Authenticate the original participant number after a documented participant merge."""
    store, previous, native_id = receipt
    if store != "activity":
        return False
    aliases = db.execute(f"""SELECT x.alias_id FROM {p}participant_aliases x
        JOIN {p}activity_conversations a ON a.activity_user_id=x.participant_id
        WHERE x.owi_user_id=? AND x.participant_id=? AND x.activity_id=? AND a.conversation_id=?""",
        (row["user_id"], member["id"], member["activity_id"], native_id)).fetchall()
    return len(aliases) == 1 and previous == source_digest(row, states, aliases[0][0], aid, metadata)


def receipts_of(target, p, source_id, source_chat_id):
    """Earlier receipts for this source conversation in either store: (store, digest, native ID)."""
    found = []
    for store, table in RECEIPTS.items():
        if table_exists(target, p + table):
            row = target.execute(
                f"SELECT digest,native_id FROM {p}{table} WHERE source_id=? AND source_chat_id=?",
                (source_id, source_chat_id),
            ).fetchone()
            if row:
                found.append((store, row["digest"], row["native_id"]))
    return found


def activity_key(target, p, activity_id):
    """The activity's key, created as the upgrade creates it (lamb.conversations), in this transaction."""
    named = any(
        row[1] == "activity_name"
        for row in target.execute(f"PRAGMA table_info({p}lti_activities)")
    )
    label = "substr(COALESCE(a.activity_name, ''), 1, 100)" if named else "''"
    target.execute(
        f"""INSERT OR IGNORE INTO {p}access_keys (origin, label, organization_id, activity_id, created_at)
        SELECT 'activity', {label}, a.organization_id, a.id, ? FROM {p}lti_activities a WHERE a.id=?""",
        (int(time.time()), activity_id),
    )
    key = target.execute(
        f"SELECT id FROM {p}access_keys WHERE activity_id=? AND origin='activity'",
        (activity_id,),
    ).fetchone()
    if key is None:
        raise Unmapped("activity_key_unavailable")
    return key[0]


def store_conversation(target, p, row, cid, member, aid, assistant_ids, line, kept, states):
    """What was said, under the activity's key; whose it is, in the activity's own index."""
    key_id = activity_key(target, p, member["activity_id"])
    target.execute(
        f"""INSERT INTO {p}conversations (id,key_id,assistant_id,chat,created_at,updated_at,revision)
        VALUES (?,?,?,?,?,?,0)""",
        (cid, key_id, aid, pack(line), row["created_at"], row["updated_at"]),
    )
    target.execute(
        f"""INSERT INTO {p}activity_conversations (conversation_id,activity_user_id,title,archived,created_at)
        VALUES (?,?,?,?,?)""",
        (cid, member["id"], row["title"] or "", row["archived"], row["created_at"]),
    )
    if len(assistant_ids) > 1:
        target.executemany(
            f"INSERT INTO {p}conversation_assistants (conversation_id,assistant_id) VALUES (?,?)",
            ((cid, item) for item in sorted(assistant_ids)),
        )
    for position, (message_id, name, mime, checksum, data) in kept:
        target.execute(
            f"INSERT OR IGNORE INTO {p}attachment_blobs (digest,content) VALUES (?,?)",
            (checksum, data),
        )
        target.execute(
            f"""INSERT INTO {p}conversation_attachments (id,conversation_id,message_id,filename,mime,digest)
            VALUES (?,?,?,?,?,?)""",
            (str(uuid.uuid5(uuid.UUID(cid), str(position))), cid,
             message_id or historical_file_id(line), name, mime, checksum),
        )
    for s in states:
        target.execute(
            f"""INSERT INTO {p}conversation_prompts
            (chat_id, assistant_id, owner, organization_id, system_prompt, definition)
            VALUES (?,?,?,?,?,?)""",
            (
                cid,
                s["assistant_id"],
                str(key_id),
                member["organization_id"],
                s["system_prompt"],
                s["definition"],
            ),
        )


def store_creator_chat(target, p, row, cid, member, aid, line, states):
    """A teacher's own conversation among their Creator chats, its starting prompt under that teacher."""
    target.execute(
        f"""INSERT INTO {p}lamb_chats (id,user_id,assistant_id,title,created_at,updated_at,chat,archived)
        VALUES (?,?,?,?,?,?,?,?)""",
        (
            cid,
            member["id"],
            aid,
            row["title"] or "",
            row["created_at"],
            row["updated_at"],
            pack(line),
            row["archived"],
        ),
    )
    for s in states:
        target.execute(
            f"""INSERT INTO {p}prompt_filter_states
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


def stored_counts(target, p, placement, native_id):
    """Counted by SQLite over the stored rows, independently of the parser that produced
    the source counts."""
    messages = (
        "CASE WHEN json_valid(c.chat) THEN (SELECT COUNT(*) "
        "FROM json_each(c.chat,'$.history.messages')) END"
    )
    if placement == "creator":
        stored = target.execute(
            f"SELECT {messages}, 0 FROM {p}lamb_chats c WHERE c.id=?", (native_id,)
        ).fetchone()
    else:
        stored = target.execute(
            f"""SELECT {messages}, (SELECT COUNT(*) FROM {p}conversation_attachments x
                WHERE x.conversation_id=c.id)
            FROM {p}conversations c WHERE c.id=?""",
            (native_id,),
        ).fetchone()
    return tuple(stored) if stored else (None, 0)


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
    additional_source=False,
    teacher_chats=False,
):
    p = validate_prefix(prefix)
    if not source_id.strip():
        raise ValueError("Supply a stable installation identifier")
    check_schema(target, p, teacher_chats)
    has_states = table_exists(source, "lamb_prompt_filter_states")
    counts = Counter()
    source.execute("BEGIN")
    target.execute("BEGIN IMMEDIATE" if apply else "BEGIN")
    try:
        # A retyped ID would import every conversation again under new native IDs.
        known = known_sources(target, p)
        if known and source_id not in known:
            if not additional_source:
                raise SourceRefused(known)
            print(
                f"note: importing {source_id!r} as an additional source; "
                f"the destination already holds {', '.join(map(repr, known))}",
                file=sys.stderr,
            )
        import_passwords(source, target, p, source_id, passwords or {}, apply, counts)
        grant_import(source, target, p, source_id, accounts or {}, apply, counts)
        find_teacher = teacher_finder(source, target, p)
        if teacher_chats and find_teacher is None:
            print(
                "note: no conversation can be recognised as a teacher's: the Open WebUI "
                "database has no user table, or LAMB's Creator accounts lack an address "
                "or an organization",
                file=sys.stderr,
            )
        if apply and teacher_chats:
            target.execute(CREATOR_RECEIPTS.format(p=p))
        for row in source.execute("SELECT * FROM chat ORDER BY id"):
            counts["source_chats"] += 1
            entry = {"source_chat_id": row["id"]} if report is not None else None
            if apply:
                target.execute("SAVEPOINT source_chat")
            try:
                chat, aid, messages, assistant_ids = read_chat(row)
                line, left_out = selected_line(chat)
                binding = (publications or {}).get(row["id"])
                teacher = None
                if binding is None:
                    try:
                        member, placement = participant(target, p, row["user_id"], aid)
                    except Unmapped as exc:
                        if str(exc) == "unmapped_participant" and find_teacher:
                            teacher = find_teacher(row["user_id"])
                        if teacher is None:
                            raise
                        # Held without the flag, unless an earlier run with it already took
                        # this conversation to the teacher's Creator chats.
                        if not teacher_chats and not any(
                            store == "creator"
                            for store, _, _ in receipts_of(target, p, source_id, row["id"])
                        ):
                            raise Unmapped("teacher_chat") from None
                        member = teacher_member(target, p, teacher, aid)
                        placement = "creator"
                else:
                    try:
                        member = publication_member(
                            source, target, p, row, aid, binding, apply
                        )
                    except ValueError as exc:
                        raise Unmapped(str(exc)) from exc
                    placement = "publication"
                if len(assistant_ids) > 1:
                    if binding is not None:
                        raise Unmapped("multi_assistant_publication")
                    if teacher is not None:
                        raise Unmapped("teacher_chat_multiple_assistants")
                if teacher is None:
                    # An activity history needs a known owner even when it used
                    # just one assistant. The active binding was checked above.
                    owners = set()
                    for historical_id in assistant_ids:
                        if historical_id != aid:
                            participant(target, p, row["user_id"], historical_id)
                        owner = target.execute(
                            f"SELECT owner FROM {p}assistants WHERE id=?",
                            (historical_id,),
                        ).fetchone()[0]
                        if not isinstance(owner, str) or not owner.strip():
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
                # Every reference is resolved and checked as before; only those on the
                # line are stored, and a file only left-out messages carried is counted.
                attachments = extract_attachments(source, row, chat, messages, uploads)
                attachment_metadata = [item[:4] for item in attachments]
                on_line = set(line["history"]["messages"]) | {""}
                kept = [
                    (position, item)
                    for position, item in enumerate(attachments)
                    if item[0] in on_line
                ]
                mirrors = normalize_file_parts(line, ((i, item[0], item[3]) for i, item in kept))
                kept = [(i, item) for i, item in kept if i not in mirrors]
                kept_files = {item[3] for _, item in kept}
                dropped_attachments = sum(
                    1
                    for item in attachments
                    if item[0] not in on_line and item[3] not in kept_files
                )
                if teacher is not None and kept:
                    # Creator chats have no store for attachments.
                    raise Unmapped("teacher_chat_attachments")
                placed = (
                    binding
                    if binding is not None
                    else {"creator_user_id": member["id"]}
                    if teacher is not None
                    else member["id"]
                )
                digest = source_digest(row, states, placed, aid, attachment_metadata)
                line_messages = len(line["history"]["messages"])
                if entry is not None:
                    entry.update(
                        assistant_ids=sorted(assistant_ids),
                        placement=placement,
                        source_messages=line_messages,
                        dropped_branch_messages=len(left_out),
                        source_attachments=len(kept),
                        dropped_branch_attachments=dropped_attachments,
                    )
                    if teacher is not None:
                        entry["creator_user_id"] = member["id"]
                    else:
                        entry["activity_id"] = member["activity_id"]
                store = "creator" if teacher is not None else "activity"
                tally = "teacher_chats_" if teacher is not None else ""
                receipts = receipts_of(target, p, source_id, row["id"])
                if receipts:
                    # Never a second copy, in this store or the other one.
                    if len(receipts) != 1 or receipts[0][0] != store:
                        raise Unmapped("source_changed")
                    if receipts[0][1] != digest and not (
                        placement == "alias" and matches_alias_receipt(
                            target, p, row, member, states, aid, attachment_metadata, receipts[0]
                        )
                    ):
                        raise Unmapped("source_changed")
                    if entry is not None:
                        entry.update(status="already_imported", native_id=receipts[0][2])
                    counts[tally + "already_imported"] += 1
                    continue
                cid = str(
                    uuid.uuid5(
                        uuid.NAMESPACE_URL,
                        pack(
                            [
                                "lamb/creator-chat"
                                if teacher is not None
                                else "lamb/student-chat",
                                source_id,
                                row["id"],
                            ]
                        ),
                    )
                )
                if (
                    not isinstance(row["created_at"], int)
                    or not isinstance(row["updated_at"], int)
                    or row["archived"] not in (0, 1)
                ):
                    raise Unmapped("invalid_metadata")
                if apply:
                    if teacher is None:
                        store_conversation(
                            target, p, row, cid, member, aid, assistant_ids, line, kept, states
                        )
                    else:
                        store_creator_chat(target, p, row, cid, member, aid, line, states)
                    target.execute(
                        f"""INSERT INTO {p}{RECEIPTS[store]} (source_id,source_chat_id,digest,native_id)
                        VALUES (?,?,?,?)""",
                        (source_id, row["id"], digest, cid),
                    )
                if entry is not None:
                    entry.update(
                        status="imported" if apply else "would_import", native_id=cid
                    )
                counts[tally + ("imported" if apply else "would_import")] += 1
                counts["message_nodes"] += line_messages
                counts["dropped_branch_messages"] += len(left_out)
                counts["attachment_references"] += len(kept)
                counts["dropped_branch_attachments"] += dropped_attachments
                if placement == "alias":
                    counts["placed_through_alias"] += 1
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
                        (
                            entry["destination_messages"],
                            entry["destination_attachments"],
                        ) = stored_counts(target, p, entry["placement"], entry["native_id"])
                    report.write(json.dumps(entry, sort_keys=True) + "\n")
        if apply:
            target.commit()
    finally:
        target.rollback()
        source.rollback()
    return dict(counts)


def open_ledger(final):
    """A private working file beside the final path. It is not the ledger yet."""
    fd, name = tempfile.mkstemp(
        dir=final.parent, prefix=final.name + ".", suffix=".partial"
    )
    return Path(name), os.fdopen(fd, "w")


def publish_ledger(partial, final):
    """Called after the commit. Never replaces a file that appeared meanwhile."""
    try:
        os.link(partial, final)
    except FileExistsError:
        raise
    except OSError:  # a file system without hard links
        if final.exists() or final.is_symlink():
            raise FileExistsError(str(final)) from None
        os.replace(partial, final)
    else:
        os.unlink(partial)


def fail_ledger(partial, final, target, prefix, error):
    """Keep a failed run's lines as FINAL.failed, each claimed import checked against the destination."""

    def held(native_id):
        try:
            p = validate_prefix(prefix)
            return any(
                bool(
                    table_exists(target, p + table)
                    and target.execute(
                        f"SELECT 1 FROM {p}{table} WHERE native_id=?", (native_id,)
                    ).fetchone()
                )
                for table in RECEIPTS.values()
            )
        except (sqlite3.Error, ValueError):
            return None

    fd, name = tempfile.mkstemp(
        dir=final.parent, prefix=final.name + ".", suffix=".partial"
    )
    kept = 0
    with os.fdopen(fd, "w") as out, open(partial) as lines:
        for line in lines:
            try:
                entry = json.loads(line)
            except ValueError:  # cut short by the failure
                continue
            if entry.get("status") == "imported":
                found = held(entry["native_id"])
                if found:  # only if the failure came after the commit
                    kept += 1
                else:
                    entry["status"] = "rolled_back" if found is False else "unverified"
                    entry.pop("destination_messages", None)
                    entry.pop("destination_attachments", None)
            elif "status" not in entry:
                entry["status"] = "failed"
            out.write(json.dumps(entry, sort_keys=True) + "\n")
        out.write(
            json.dumps(
                {"completed": False, "applied": bool(kept), "error": error},
                sort_keys=True,
            )
            + "\n"
        )
    os.replace(name, str(final) + ".failed")
    os.unlink(partial)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--webui-db", type=Path, required=True)
    parser.add_argument("--lamb-db", type=Path, required=True)
    parser.add_argument(
        "--source-id", required=True, help="Reuse the same installation ID on every run"
    )
    parser.add_argument(
        "--additional-source",
        action="store_true",
        help="Merge a second installation: accept a source ID the destination has no receipts for",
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
        "--teacher-chats-to-creator",
        action="store_true",
        help="Import a conversation whose WebUI account has the address of a Creator teacher "
        "and no participant line into that teacher's Creator chats, when its assistant belongs "
        "to the teacher's organization. Without it such conversations are held as teacher_chat",
    )
    parser.add_argument(
        "--report",
        type=Path,
        help="New private JSONL file with per-conversation IDs, counts and review reasons. "
        "It appears only after a completed run; a failed run leaves NEW_FILE.failed",
    )
    args = parser.parse_args()
    if args.report and (args.report.exists() or args.report.is_symlink()):
        parser.error(
            f"--report must name a new file and {args.report} already exists; nothing was done"
        )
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
        partial, report = open_ledger(args.report) if args.report else (None, None)
        try:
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
                args.additional_source,
                args.teacher_chats_to_creator,
            )
        except SourceRefused as exc:
            if report is not None:
                report.close()
                partial.unlink()
            known = exc.args[0]
            print(
                json.dumps(
                    {
                        "refused": "source_id",
                        "source_id": args.source_id,
                        "known_source_ids": known,
                    },
                    sort_keys=True,
                )
            )
            print(
                f"Refused: this destination already holds imports under source ID "
                f"{', '.join(map(repr, known))}, not {args.source_id!r}. Nothing was written. "
                "Rerun with the recorded ID: a different one imports every conversation "
                "a second time. Only to merge a second installation, add --additional-source.",
                file=sys.stderr,
            )
            return 3
        except BaseException as exc:
            # No ledger for a run that did not finish; what it claimed is rechecked.
            if report is not None:
                report.close()
                fail_ledger(
                    partial, args.report, target, args.prefix, type(exc).__name__
                )
            raise
    status = 2 if any(key.startswith("review_") for key in counts) else 0
    if report is not None:
        report.write(
            json.dumps(
                {"completed": True, "applied": args.apply, "totals": counts},
                sort_keys=True,
            )
            + "\n"
        )
        report.flush()
        os.fsync(report.fileno())
        report.close()
        try:
            publish_ledger(partial, args.report)
        except OSError as exc:
            print(
                f"The run completed{' and was committed' if args.apply else ''}, but its "
                f"ledger could not be placed at {args.report} ({exc.strerror or exc}). "
                f"The complete ledger is {partial}.",
                file=sys.stderr,
            )
            status = 1
    print(json.dumps(counts, sort_keys=True))
    return status


if __name__ == "__main__":
    sys.exit(main())
