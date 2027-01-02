"""LAMB's activity chat storage. Creator conversations have their own scope."""

from collections import Counter
from datetime import datetime
import json
import re
import time
from uuid import uuid4

from lamb import figure_links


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


def selected_line(chat):
    """Prune the graph to its selected parent chain, including the obsolete flat copy."""
    nodes = chat["history"]["messages"]
    chain = [message["id"] for message in selected_messages(chat)]
    line = {key: dict(nodes[key], childrenIds=chain[i + 1:i + 2]) for i, key in enumerate(chain)}
    kept = {key: value for key, value in chat.items() if key != "messages"}
    kept["history"] = dict(chat["history"], messages=line)
    return kept, [key for key in nodes if key not in line]


def historical_file_id(chat):
    """A chat-level file has no message. The empty ID is reserved for a new upload."""
    key = "urn:lamb:historical-file"
    while key in chat["history"]["messages"]:
        key += ":unbound"
    return key


def normalize_file_parts(line, references):
    """Keep the original file occurrences once each and remove mirrored inline parts.

    The legacy extractor visits a message's files before the copies in its content.
    Pair each mirrored part with at most one matching file on that same message.
    Return only duplicate reference IDs. The input IDs and raw order still identify
    exactly the same files on reimport (including after a staged upgrade).
    """
    by_message = {}
    for ref, message_id, digest in references:
        by_message.setdefault(message_id, []).append((ref, digest))
    mirrors = set()
    for key, attachments in by_message.items():
        node = line["history"]["messages"].get(key)
        if not node or not isinstance(node.get("content"), list):
            continue
        chunks = node["content"]
        pictures = [p for p in chunks if isinstance(p, dict) and isinstance(p.get("image_url"), dict)
                    and isinstance(p["image_url"].get("url"), str)]
        listed = len(node.get("files") or [])
        if not pictures or len(attachments) != listed + len(pictures):
            continue
        remaining = Counter(digest for _, digest in attachments[:listed])
        for ref, digest in attachments[listed:]:
            if remaining[digest]:
                remaining[digest] -= 1
                mirrors.add(ref)
        # The attachment store supplies the image according to the assistant's vision
        # capability. Never change live multimodal input from outside applications.
        node["content"] = message_text(chunks)
    return mirrors


def message_text(content):
    """Readable transcript text. Inline binary data never belongs in a transcript."""
    if isinstance(content, str):
        return figure_links.words(content)
    if isinstance(content, list):
        return "\n".join(part["text"] for part in content
                         if isinstance(part, dict) and isinstance(part.get("text"), str))
    return ""


def message_time(raw):
    """Normalize seconds, milliseconds and ISO dates from older chat formats."""
    if raw is None or raw == "" or isinstance(raw, bool):
        return None
    try:
        try:
            number = float(raw)
        except ValueError:
            date = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
            number = date.timestamp()
        if number >= 100_000_000_000:
            number /= 1000
        datetime.fromtimestamp(number)  # Reject values outside the supported date range.
        return int(number)
    except (ValueError, TypeError, OverflowError, OSError):
        return None


def transcript_items(chat):
    """Walk the selected parent links in dialogue order, even when keys were sorted on disk.

    A legacy Creator history without a currentId may be a flat dictionary with no links
    or node ids. Use its unique complete chain when possible, then stable chronological
    order for dated messages, and finally insertion order if there are gaps in the dates.
    A broken explicit selection must never silently expose every branch.
    """
    history = chat.get("history") or {}
    nodes = history.get("messages") or {}
    if not isinstance(nodes, dict) or any(not isinstance(node, dict) for node in nodes.values()):
        raise ValueError("invalid_messages")
    current = history.get("currentId")
    explicit = current is not None
    if not explicit:
        parents = {node["parentId"] for node in nodes.values() if isinstance(node.get("parentId"), str)}
        ends = nodes.keys() - parents
        if len(ends) == 1:
            current = next(iter(ends))
    chain, seen = [], set()
    while current is not None:
        if not isinstance(current, str) or current in seen or current not in nodes:
            if explicit:
                raise ValueError("invalid_ancestry")
            break
        seen.add(current)
        chain.append((current, nodes[current]))
        current = nodes[current].get("parentId")
    if explicit or len(chain) == len(nodes):
        return list(reversed(chain))
    times = {key: message_time(node.get("timestamp")) for key, node in nodes.items()}
    if all(t is not None for t in times.values()):
        return sorted(nodes.items(), key=lambda item: times[item[0]])
    return list(nodes.items())


def add_creator_message(chat, key, role, content, timestamp, *, interrupted=False, reply_to=None, figures=None):
    """Keep the answer by its own question when another tab has already posted a new one."""
    history = chat.setdefault("history", {})
    messages = history.setdefault("messages", {})
    line = transcript_items(chat)
    parent = line[-1][0] if line else None
    following = None
    if key in messages:
        raise ValueError("duplicate_message")
    if reply_to is not None:
        questions = [i for i, (mid, item) in enumerate(line) if mid == reply_to and item.get("role") == "user"]
        if role != "assistant" or not questions:
            raise ValueError("missing_question")
        parent = reply_to
        index = questions[0] + 1
        if index < len(line):
            following, next_item = line[index]
            if next_item.get("role") != "user" or next_item.get("parentId") != parent:
                raise ValueError("already_answered")
            next_item["parentId"] = key
    if parent is not None:
        children = messages[parent].setdefault("childrenIds", [])
        if following in children:
            children.remove(following)
        children.append(key)
    messages[key] = {"id": key, "parentId": parent, "childrenIds": [following] if following else [],
                     "role": role, "content": content, "timestamp": timestamp}
    if interrupted:
        messages[key]["interrupted"] = True
    if figures:
        messages[key]["figures"] = figures
    if not following and "currentId" in history:
        history["currentId"] = key


def attachment_types(query, prefix, chat_id):
    """Project sent attachments to safe types without ever selecting names or file data."""
    table = validate_prefix(prefix) + "conversation_attachments"
    kinds = {"application/pdf": "PDF", "text/plain": "TXT", "text/markdown": "MD",
             "image/jpeg": "JPEG", "image/png": "PNG", "image/webp": "WebP", "image/gif": "GIF"}
    result = {}
    for key, mime in query(f"""SELECT message_id, mime FROM {table}
            WHERE conversation_id=? AND message_id!='' ORDER BY message_id, mime""", (chat_id,)):
        result.setdefault(key, []).append(kinds.get((mime or "").lower(), "FILE"))
    return result


def shown_figures(message):
    """The text with its links and the figures behind them, for a reader that opens them through ``figure``."""
    if not message.get("figures") or not isinstance(message.get("content"), str):
        return {}
    result = {"content": message["content"]}
    for code, entry in message["figures"].items():
        group = "documents" if "page" in entry else "figures"
        result.setdefault(group, []).append({"code": code, "source": entry["source"]})
    return result


def figure(chat, code, *, document=False):
    """Resolve a saved link of the requested kind in this conversation only."""
    return next((message["figures"][code] for _, message in transcript_items(chat)
                 if code in (message.get("figures") or {}) and
                 ("page" in message["figures"][code]) == document), None)


def transcript(chat, *, iso=False, links=False, attachments=None, figures=False):
    """One view of the selected dialogue for the dashboard, analytics and Creator."""
    result = []
    for key, node in transcript_items(chat):
        if node.get("role") not in {"user", "assistant"}:
            continue
        stamp = message_time(node.get("timestamp"))
        if iso and stamp is not None:
            stamp = datetime.fromtimestamp(stamp).isoformat()
        message = {"id": key, "role": node["role"], "timestamp": stamp,
                   "content": message_text(node.get("content")), **(shown_figures(node) if figures else {})}
        if node.get("interrupted"):
            message["interrupted"] = True
        if attachments and attachments.get(key):
            message["attachment_count"] = len(attachments[key])
            message["attachment_types"] = attachments[key]
        if links:
            message.update(parentId=result[-1]["id"] if result else None, childrenIds=[])
            if result:
                result[-1]["childrenIds"].append(key)
        result.append(message)
    return result


def pack(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False, sort_keys=True)


def older_link_used(db, p, assistant_id):
    """True when a course link made for this assistant alone has opened it, now or before native chat."""
    return bool(db.execute(
        f"""SELECT EXISTS(SELECT 1 FROM {p}chat_publications WHERE assistant_id=?)
            OR EXISTS(SELECT 1 FROM {p}lti_users WHERE assistant_id=?)""",
        (assistant_id, str(assistant_id)),
    ).fetchone()[0])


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
