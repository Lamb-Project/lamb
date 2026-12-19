"""Numbered, ordered documents for conversation-start prompts (#581)."""
from contextlib import contextmanager, closing
import json
import os
import sqlite3
import time
import unicodedata
import uuid

from fastapi import HTTPException


MAX_CHARS = 100_000
MAX_DOCUMENT_CHARS = 1_000_000


def create_schema(c, p=""):
    # A revision covers the entire order and all titles. An edit cannot commit half a reorder.
    c.execute(f"""CREATE TABLE IF NOT EXISTS {p}notepads(
        id TEXT PRIMARY KEY NOT NULL,
        owner_id INTEGER NOT NULL REFERENCES {p}Creator_users(id) ON DELETE CASCADE,
        organization_id INTEGER NOT NULL REFERENCES {p}organizations(id) ON DELETE CASCADE,
        name TEXT NOT NULL, pages TEXT NOT NULL, page_count INTEGER NOT NULL CHECK(page_count>=0),
        revision INTEGER NOT NULL CHECK(revision>0), updated_at INTEGER NOT NULL,
        is_shared INTEGER NOT NULL DEFAULT 0 CHECK(is_shared IN (0,1))
    )""")
    c.execute(f"CREATE INDEX IF NOT EXISTS {p}notepads_mine ON {p}notepads(owner_id, organization_id)")
    c.execute(f"CREATE INDEX IF NOT EXISTS {p}notepads_org ON {p}notepads(organization_id, is_shared)")


def _limit(key, default, maximum):
    try:
        value = int(os.getenv(key, str(default)))
        if 1 <= value <= maximum:
            return value
    except ValueError:
        pass
    raise HTTPException(503, f"Set {key} to an integer from 1 to {maximum}.")


def limits():
    return {"max_pages": _limit("LAMB_NOTEPAD_MAX_PAGES", 100, 1000),
            "max_page_tokens": _limit("LAMB_NOTEPAD_MAX_PAGE_TOKENS", 2000, MAX_CHARS),
            "max_page_chars": MAX_CHARS, "max_total_chars": MAX_DOCUMENT_CHARS}


def label(text):
    return unicodedata.normalize("NFC", text.strip())


def check_size(text, limit):
    # The UTF-8 byte count is an upper bound for this byte-pair encoding.
    # Skip tokenization when the answer is certain. The image caches the vocabulary.
    if len(text.encode("utf-8")) <= limit:
        return
    try:
        import tiktoken
        count = len(tiktoken.get_encoding("gpt2").encode_ordinary(text))
    except Exception as exc:
        raise HTTPException(503, "Notepad token counter unavailable.") from exc
    if count > limit:
        raise HTTPException(422, f"A Notepad page exceeds the limit of {limit} tokens.")


def validate(name, pages):
    bounds = limits()
    name = label(name)
    if not name or not name.isprintable():
        raise HTTPException(422, "Enter a Notepad name.")
    if len(pages) > bounds["max_pages"]:
        raise HTTPException(422, f'This Notepad may contain at most {bounds["max_pages"]} pages.')
    if sum(len(page.text) for page in pages) > bounds["max_total_chars"]:
        raise HTTPException(422, "The Notepad exceeds the total character limit.")
    seen, records = set(), []
    for page in pages:
        title = label(page.title)
        key = title.casefold()
        if (not title or not title.isprintable() or title.isdecimal() or key in seen
                or any(c in title for c in "{}")):
            raise HTTPException(422, "Use distinct titles without braces. A number alone selects a position.")
        if not page.text.strip() or "\0" in page.text:
            raise HTTPException(422, "Enter text for every page.")
        check_size(page.text, bounds["max_page_tokens"])
        seen.add(key)
        records.append({"title": title, "text": page.text})
    return name, json.dumps(records, ensure_ascii=False)


@contextmanager
def session(db, *, write=False):
    conn = db.get_connection()
    if conn is None:
        raise HTTPException(503, "Notepad storage unavailable.")
    try:
        with closing(conn), conn:
            conn.row_factory = sqlite3.Row
            conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield conn.cursor(), db.table_prefix
    except sqlite3.Error as exc:
        raise HTTPException(503, "Notepad storage unavailable.") from exc


# Sharing follows the organization visible to the active Creator or Team.
# A move to another organization cannot carry shared access across the boundary.
def _source(p):
    return f"""FROM {p}notepads n JOIN {p}Creator_users u
           ON u.id=n.owner_id AND u.organization_id=n.organization_id
           WHERE n.organization_id=? AND (n.owner_id=? OR (? AND n.is_shared=1))"""


def _view(row, owner):
    data = dict(row)
    data["is_owner"] = data.pop("owner_id") == owner
    data["is_shared"] = bool(data["is_shared"])
    if "pages" in data:
        data["pages"] = json.loads(data["pages"])
    return data


def listing(db, org, owner, search, page, per_page, *, include_shared=True):
    where = _source(db.table_prefix)
    args = [org, owner, include_shared]
    if search:
        where += " AND instr(lower(n.name), lower(?))>0"
        args.append(search.strip())
    with session(db) as (c, _):
        total = c.execute("SELECT COUNT(*) " + where, args).fetchone()[0]
        rows = c.execute(f"""SELECT n.id,n.name,n.owner_id,u.user_name AS owner_name,
                n.page_count,n.revision,n.is_shared,n.updated_at {where}
                ORDER BY (n.owner_id=?) DESC, n.name COLLATE NOCASE, n.id LIMIT ? OFFSET ?""",
                         [*args, owner, per_page, (page - 1) * per_page])
        return {"items": [_view(row, owner) for row in rows], "page": page, "per_page": per_page,
                "total": total, "limits": limits()}


def get(c, p, org, owner, uid, *, include_shared=True):
    row = c.execute(f"SELECT n.*,u.user_name AS owner_name {_source(p)} AND n.id=?",
                    (org, owner, include_shared, uid)).fetchone()
    if not row:
        raise HTTPException(404, "Notepad unavailable.")
    return _view(row, owner)


def create(db, org, owner, doc):
    name, encoded = validate(doc.name, doc.pages)
    uid = uuid.uuid4().hex
    with session(db, write=True) as (c, p):
        c.execute(f"""INSERT INTO {p}notepads
            (id, owner_id, organization_id, name, pages, page_count, revision, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, 1, ?)""", (uid, owner, org, name, encoded, len(doc.pages), int(time.time())))
        return get(c, p, org, owner, uid)


def change(db, org, owner, uid, revision, *, doc=None, shared=None, delete=False):
    if sum((doc is not None, shared is not None, delete)) != 1:
        raise ValueError("Choose exactly one Notepad operation.")
    if doc is not None:
        name, encoded = validate(doc.name, doc.pages)
    with session(db, write=True) as (c, p):
        current = get(c, p, org, owner, uid)
        if not current["is_owner"]:
            raise HTTPException(403, "This shared Notepad is read only.")
        if current["revision"] != revision:
            raise HTTPException(409, "This Notepad changed. Reopen it before making another change.")
        if doc is not None:
            c.execute(f"""UPDATE {p}notepads SET name=?, pages=?, page_count=?,
                revision=revision+1, updated_at=? WHERE id=?""",
                      (name, encoded, len(doc.pages), int(time.time()), uid))
        elif shared is not None:
            c.execute(f"UPDATE {p}notepads SET is_shared=?, revision=revision+1, updated_at=? WHERE id=?",
                      (int(shared), int(time.time()), uid))
        elif delete:
            c.execute(f"DELETE FROM {p}notepads WHERE id=?", (uid,))
            return None
        return get(c, p, org, owner, uid)
