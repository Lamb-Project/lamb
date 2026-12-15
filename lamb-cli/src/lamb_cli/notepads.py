"""Notepad command inputs and compact receipts for inline pages."""
import json
import re


ROOT = "/creator/notepads"


def number(value, name, maximum=2_147_483_647):
    if not re.fullmatch(r"[1-9][0-9]{0,9}", str(value)) or int(value) > maximum:
        raise ValueError(f"{name} must be a whole number from 1 to {maximum}.")
    return int(value)


def path(uid):
    if not re.fullmatch(r"[a-f0-9]{32}", uid):
        raise ValueError("Provide a Notepad ID from lamb notepad list.")
    return ROOT + "/" + uid


def pages(raw):
    if raw is None:
        return []
    try:
        entries = json.loads(raw)
    except (ValueError, TypeError) as exc:
        raise ValueError("--pages takes a JSON array of title and text pairs.") from exc
    if not isinstance(entries, list) or len(entries) > 1000 or any(
            not isinstance(row, dict) or set(row) != {"title", "text"}
            or any(not isinstance(value, str) or not value.strip() for value in row.values()) for row in entries):
        raise ValueError("Provide a JSON array of pages with a title and text for each one.")
    return entries


def receipt(book, page=None):
    info = {k: book[k] for k in ("id", "name", "page_count", "revision", "is_shared", "is_owner", "owner_name")}
    if page is not None:
        index = number(page, "page") - 1
        if index >= len(book["pages"]):
            raise ValueError("That page is outside this Notepad.")
        info["page"] = {"number": index + 1, **book["pages"][index]}
    else:
        info["titles"] = [p["title"] for p in book["pages"]]
    return info


def append(book, revision, title, text):
    if not book.get("is_owner"):
        raise ValueError("A shared Notepad is read only.")
    if number(revision, "revision") != book["revision"]:
        raise ValueError("This Notepad has changed. Check its current revision and pages first.")
    if not title.strip() or not text.strip():
        raise ValueError("Give the new page both a title and text.")
    return {"name": book["name"], "revision": book["revision"],
            "pages": [*book["pages"], {"title": title, "text": text}]}
