"""Resolve references in the instructor's system prompt, never in the supplied page text."""
import re
import sqlite3

from fastapi import HTTPException

from lamb import notepads

ALIAS = r"[a-zA-Z0-9_-]{1,64}"
MARKER = re.compile(r"\{\{PAGE:(" + ALIAS + r"):([^{}\r\n]{1,120}|\{\{RANDOM:[^{}\r\n]{1,64}\}\})\}\}")
MAX_BOOKS = 20


def validate(text, item, random_enabled, random_pattern):
    options = item["options"]
    bindings = options.get("notepads")
    if (set(options) != {"notepads"} or not isinstance(bindings, dict)
            or not 1 <= len(bindings) <= MAX_BOOKS
            or any(not isinstance(key, str) or not re.fullmatch(ALIAS, key)
                   or not isinstance(uid, str) or not re.fullmatch(r"[a-f0-9]{32}", uid)
                   for key, uid in bindings.items())):
        raise ValueError("Bind each Notepad alias to a Notepad ID in options.notepads.")
    matches = list(MARKER.finditer(text))
    if (len(text) > notepads.MAX_CHARS or len(matches) > 100 or "{{PAGE" in MARKER.sub("", text)
            or set(m[1] for m in matches) != set(bindings)):
        raise ValueError("Use 1 to 100 {{PAGE:alias:number}} or {{PAGE:alias:title}} markers with matching aliases.")
    for m in matches:
        selector = notepads.label(m[2])
        if selector.startswith("{{RANDOM"):
            if not random_enabled or not random_pattern.fullmatch(selector):
                raise ValueError("Place Random integers before Notepad page for a random draw.")
        elif not selector or (selector.isdecimal() and not int(selector)):
            raise ValueError("Choose a page by title or a number starting at 1.")


def _index(book, selector):
    if selector.isdecimal():
        position = int(selector)
        if 1 <= position <= len(book["pages"]):
            return position - 1
    else:
        for index, page in enumerate(book["pages"]):
            if page["title"].casefold() == selector.casefold():
                return index
    raise HTTPException(400, "A selected Notepad page is unavailable. Check its number or title.")


def _load(cursor, prefix, org, owner, bindings, include_shared):
    # The assistant owns the references. The person chatting must never choose
    # a document or acquire permission to browse a Creator's other documents.
    c = cursor.connection.cursor()
    c.row_factory = sqlite3.Row
    user = c.execute(f"""SELECT id FROM {prefix}Creator_users
        WHERE organization_id=? AND user_email=? AND user_type='creator'""", (org, owner)).fetchone()
    if not user:
        raise HTTPException(404, "Notepad unavailable.")
    return {alias: notepads.get(c, prefix, org, user[0], uid, include_shared=include_shared)
            for alias, uid in bindings.items()}


def load(text, options, random_pattern, org, owner, cursor=None, prefix="", *, include_shared=True):
    if cursor is None:
        from lamb.database_manager import LambDatabaseManager
        with notepads.session(LambDatabaseManager()) as (c, p):
            return load(text, options, random_pattern, org, owner, c, p, include_shared=include_shared)
    books = _load(cursor, prefix, org, owner, options["notepads"], include_shared)
    # Fail before drawing if *any* possible number is missing or a combination
    # could break the prompt limit. Do not retry until a convenient draw appears.
    remainder = MARKER.sub("", text)
    chars = len(remainder)
    if random_pattern:
        chars += sum(max(len(str(int(b))) for b in marker.groups()) - len(marker[0])
                     for marker in random_pattern.finditer(remainder))
    for match in MARKER.finditer(text):
        book = books[match[1]]
        selector = notepads.label(match[2])
        random = random_pattern and random_pattern.fullmatch(selector)
        if random:
            low, high = sorted(map(int, random.groups()))
            if low < 1 or high > len(book["pages"]):
                raise HTTPException(400, "The random range must fit the available Notepad pages.")
            chars += max(len(page["text"]) for page in book["pages"][low - 1:high])
        else:
            chars += len(book["pages"][_index(book, selector)]["text"])
    if chars > notepads.MAX_CHARS:
        raise HTTPException(400, "Expanded system prompts are limited to 100000 characters.")
    return books


def expand(text, books, assigned):
    def replace(match):
        alias, selector = match.groups()
        book = books[alias]
        index = _index(book, notepads.label(selector))
        page = book["pages"][index]
        if assigned is not None:
            assigned.append({"alias": alias, "number": index + 1, "title": page["title"],
                             "revision": book["revision"]})
        return page["text"]
    return MARKER.sub(replace, text)
