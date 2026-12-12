"""LAMB's activity chat storage. Creator conversations have their own scope."""

import json
import re
import time
from uuid import uuid4


def validate_prefix(prefix):
    if not re.fullmatch(r"(?:[A-Za-z_][A-Za-z0-9_]*)?", prefix):
        raise ValueError("Invalid LAMB table prefix")
    return prefix


def migrate(cursor, prefix):
    p = validate_prefix(prefix)
    cursor.execute(f"""CREATE TABLE IF NOT EXISTS {p}chat_password_imports (
        source_id TEXT NOT NULL, source_user TEXT NOT NULL, account_id INTEGER NOT NULL UNIQUE,
        PRIMARY KEY(source_id, source_user))""")
    cursor.execute(f"""CREATE TABLE IF NOT EXISTS {p}chat_grant_imports (
        source_id TEXT NOT NULL, assistant_id INTEGER NOT NULL, source_user TEXT NOT NULL,
        account_id INTEGER NOT NULL, PRIMARY KEY(source_id, assistant_id, source_user))""")
    cursor.execute(f"""CREATE TABLE IF NOT EXISTS {p}assistant_chat_grants (
        assistant_id INTEGER NOT NULL REFERENCES {p}assistants(id) ON DELETE CASCADE,
        account_id INTEGER NOT NULL REFERENCES {p}Creator_users(id) ON DELETE CASCADE,
        PRIMARY KEY (assistant_id, account_id))""")
    cursor.execute(f"""CREATE TABLE IF NOT EXISTS {p}direct_chat_activities (
        account_id INTEGER PRIMARY KEY REFERENCES {p}Creator_users(id) ON DELETE CASCADE,
        activity_id INTEGER NOT NULL UNIQUE REFERENCES {p}lti_activities(id) ON DELETE CASCADE)""")
    cursor.execute(f"""CREATE TABLE IF NOT EXISTS {p}student_chats (
        id TEXT PRIMARY KEY NOT NULL,
        activity_user_id INTEGER NOT NULL REFERENCES {p}lti_activity_users(id),
        assistant_id INTEGER NOT NULL REFERENCES {p}assistants(id),
        title TEXT NOT NULL, chat TEXT NOT NULL,
        archived INTEGER NOT NULL DEFAULT 0 CHECK (archived IN (0,1)),
        created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL,
        pending_key TEXT, pending_since INTEGER, revision INTEGER NOT NULL DEFAULT 0
    )""")
    cursor.execute(f"""CREATE TABLE IF NOT EXISTS {p}student_chat_assistants (
        chat_id TEXT NOT NULL REFERENCES {p}student_chats(id) ON DELETE CASCADE,
        assistant_id INTEGER NOT NULL REFERENCES {p}assistants(id), PRIMARY KEY(chat_id,assistant_id))""")
    cursor.execute(f"""CREATE TABLE IF NOT EXISTS {p}student_prompt_filter_states (
        chat_id TEXT NOT NULL REFERENCES {p}student_chats(id) ON DELETE CASCADE,
        assistant_id INTEGER NOT NULL, owner TEXT NOT NULL, organization_id INTEGER NOT NULL,
        system_prompt TEXT NOT NULL, definition TEXT NOT NULL, PRIMARY KEY(chat_id, assistant_id))""")
    cursor.execute(f"""CREATE TABLE IF NOT EXISTS {p}chat_publications (
        scope TEXT PRIMARY KEY, activity_id INTEGER UNIQUE NOT NULL, assistant_id INTEGER NOT NULL,
        publication_key TEXT NOT NULL)""")
    cursor.execute(f"""CREATE TABLE IF NOT EXISTS {p}student_turns (
        activity_user_id INTEGER NOT NULL, started_at INTEGER NOT NULL)""")
    cursor.execute(f"""CREATE INDEX IF NOT EXISTS {p}student_chats_history
        ON {p}student_chats(activity_user_id, archived, updated_at DESC)""")
    cursor.execute(f"""CREATE TABLE IF NOT EXISTS {p}chat_imports (
        source_id TEXT NOT NULL, source_chat_id TEXT NOT NULL,
        digest TEXT NOT NULL, native_id TEXT NOT NULL UNIQUE
            REFERENCES {p}student_chats(id),
        PRIMARY KEY(source_id, source_chat_id)
    )""")

    cursor.execute(f"""CREATE TABLE IF NOT EXISTS {p}student_attachment_blobs (
        digest TEXT PRIMARY KEY, content BLOB NOT NULL)""")
    cursor.execute(f"""CREATE TABLE IF NOT EXISTS {p}student_chat_attachments (
        id TEXT PRIMARY KEY, chat_id TEXT NOT NULL REFERENCES {p}student_chats(id),
        message_id TEXT NOT NULL, filename TEXT NOT NULL, mime TEXT NOT NULL,
        digest TEXT NOT NULL REFERENCES {p}student_attachment_blobs(digest))""")
    cursor.execute(f"""CREATE INDEX IF NOT EXISTS {p}chat_attachment_history
        ON {p}student_chat_attachments(chat_id,message_id)""")


def graph_messages(chat):
    """Validate all branches, including branches outside the selected history."""
    history = chat.get("history")
    if not isinstance(history, dict) or not isinstance(history.get("messages"), dict):
        raise ValueError("missing_message_graph")
    messages = history["messages"]
    current = history.get("currentId")
    if current is None and not messages:
        return messages
    if not isinstance(current, str) or current not in messages:
        raise ValueError("missing_current_message")
    visited = set()
    for key, message in messages.items():
        if not isinstance(message, dict) or message.get("id") != key:
            raise ValueError("invalid_message_id")
        if message.get("role") not in {
            "assistant",
            "user",
            "system",
            "tool",
            "developer",
            "function",
        }:
            raise ValueError("invalid_message_role")
        children = message.get("childrenIds", [])
        if not isinstance(children, list):
            raise ValueError("invalid_children")
        for child in children:
            if (
                not isinstance(child, str)
                or not isinstance(messages.get(child), dict)
                or messages[child].get("parentId") != key
            ):
                raise ValueError("invalid_children")
        parent_id = message.get("parentId")
        if parent_id is not None:
            parent = messages.get(parent_id) if isinstance(parent_id, str) else None
            if not isinstance(parent, dict):
                raise ValueError("invalid_ancestry")
            siblings = parent.get("childrenIds")
            if siblings is not None and (
                not isinstance(siblings, list) or key not in siblings
            ):
                raise ValueError("invalid_children")
        path = set()
        node = key
        while node is not None and node not in visited:
            if node in path or not isinstance(messages.get(node), dict):
                raise ValueError("invalid_ancestry")
            path.add(node)
            node = messages[node].get("parentId")
            if node is not None and not isinstance(node, str):
                raise ValueError("invalid_ancestry")
        visited.update(path)
    return messages


def selected_messages(chat):
    messages = graph_messages(chat)
    chain = []
    node = chat["history"].get("currentId")
    while node is not None:
        message = messages[node]
        chain.append(message)
        node = message.get("parentId")
    return list(reversed(chain))


def pack(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False, sort_keys=True)


def publication_activity(db, p, row, key, installation, resource, *, create):
    """Resolve the same publication, installation and course link on import and launch."""
    scope = pack([installation or "", resource, row["id"], key])
    existing = db.execute(
        f"SELECT activity_id FROM {p}chat_publications WHERE scope=?", (scope,)
    ).fetchone()
    if existing:
        return existing[0]
    if not create:
        return None
    now = int(time.time())
    aid = db.execute(
        f"""INSERT INTO {p}lti_activities
        (resource_link_id,organization_id,activity_name,owi_group_id,owi_group_name,owner_email,
         configured_by_email,activity_type,created_at,updated_at)
        VALUES (?,?,?,'','',?,?,'chat',?,?)""",
        (
            "pub-" + str(uuid4()),
            row["organization_id"],
            row["name"],
            row["owner"],
            row["owner"],
            now,
            now,
        ),
    ).lastrowid
    db.execute(
        f"INSERT INTO {p}chat_publications VALUES (?,?,?,?)",
        (scope, aid, row["id"], key),
    )
    db.execute(
        f"INSERT INTO {p}lti_activity_assistants(activity_id,assistant_id,added_at) VALUES (?,?,?)",
        (aid, row["id"], now),
    )
    return aid
