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


def validate(key, args, kwargs):
    if key in {"notepad.get", "notepad.add-page"}:
        path(args[0])
    if key == "notepad.create":
        pages(kwargs.get("pages"))
    if key == "notepad.add-page":
        number(kwargs.get("revision"), "revision")
        if not all(str(kwargs.get(k, "")).strip() for k in ("title", "text")):
            raise ValueError("Give the new page --title, --text and --revision.")
    if "page" in kwargs:
        number(kwargs["page"], "page")
    if "per_page" in kwargs:
        number(kwargs["per_page"], "per-page", 100)


async def execute(ctx, key, args, kwargs):
    if key == "notepad.list":
        return await ctx.http.get(ROOT, params={"search": kwargs.get("search", ""),
            "page": int(kwargs.get("page", 1)), "per_page": int(kwargs.get("per_page", 20))})
    if key == "notepad.create":
        data = {"name": args[0], "pages": pages(kwargs.get("pages"))}
        return receipt(await ctx.http.post(ROOT, json=data))
    endpoint = path(args[0])
    book = await ctx.http.get(endpoint)
    if key == "notepad.get":
        return receipt(book, kwargs.get("page"))
    if key == "notepad.add-page":
        data = append(book, kwargs["revision"], kwargs["title"], kwargs["text"])
        return receipt(await ctx.http.put(endpoint, json=data))
    raise ValueError("Unknown Notepad operation.")
