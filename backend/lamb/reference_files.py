"""Reference documents that single_file_rag assistants already have, outside the static web root.

Nothing adds new ones. LAMB 1.2 removes this (#665)."""
import base64
from hashlib import sha256
import json
from pathlib import Path

from fastapi import HTTPException

import config
from lamb import attachment_text

ROOT = Path(config.LAMB_DB_PATH) / "creator_sources"
PICTURES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
            ".gif": "image/gif", ".webp": "image/webp"}
TYPES = {".pdf", ".docx", *PICTURES}
MAX_CHARS = 100_000


def private(reference):
    return isinstance(reference, str) and reference.split("/")[1:2] == ["sources"]


def _safe_name(name):
    return (name and not name.startswith(".") and Path(name).name == name and "\\" not in name
            and all(ch.isprintable() for ch in name) and len(name.encode("utf-8")) <= 240
            and Path(name).suffix.lower() in TYPES)


def _directory(owner):
    if type(owner) not in (int, str) or not str(owner).isascii() or not str(owner).isdigit():
        raise ValueError("Invalid owner")
    directory = ROOT / str(owner)
    if ROOT.is_symlink() or directory.is_symlink():
        raise ValueError("Invalid source directory")
    return directory


def original(reference, owner):
    items = reference.split("/")
    if len(items) != 3 or items[0] != str(owner) or items[1] != "sources" or not _safe_name(items[2]):
        raise ValueError("Invalid source")
    folder = _directory(owner) / items[2]
    path = folder / items[2]
    if folder.is_symlink() or path.is_symlink() or not path.is_file():
        raise ValueError("Missing source")
    return path


def sources(owner):
    try:
        directory = _directory(owner)
    except ValueError:
        return
    if not directory.is_dir():
        return
    for folder in directory.iterdir():
        if _safe_name(folder.name):
            yield f"{owner}/sources/{folder.name}"


def read(path):
    """A missing or inconsistent extraction cannot ground an answer."""
    cache = path.parent / ".source"
    try:
        if cache.is_symlink() or cache.stat().st_size > 6 * MAX_CHARS + 256:
            raise ValueError
        record = json.loads(cache.read_text(encoding="utf-8"))
        if path.stat().st_size > attachment_text.MAX_INPUT:
            raise ValueError
        data = path.read_bytes()
        if not data or not isinstance(record, dict) or record.get("digest") != sha256(data).hexdigest():
            raise ValueError
        mime = PICTURES.get(path.suffix.lower())
        if mime:
            return "", {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{base64.b64encode(data).decode()}"}}
        text = record.get("text")
        if not isinstance(text, str) or not text.strip() or len(text) > MAX_CHARS:
            raise ValueError
        return text, None
    except (OSError, ValueError, RecursionError) as exc:
        raise HTTPException(422, "The reference document is unavailable. Ask its owner to check it.") from exc


def remove(path):
    """Remove just the two known files. Never recursively delete an arbitrary directory."""
    cache = path.parent / ".source"
    if cache.is_symlink() or any(child not in (path, cache) for child in path.parent.iterdir()):
        raise HTTPException(409, "Source directory changed. Please contact the administrator.")
    path.unlink()
    cache.unlink(missing_ok=True)
    path.parent.rmdir()


def check_vision(reference, metadata):
    if private(reference) and Path(reference).suffix.lower() in PICTURES:
        capabilities = metadata.get("capabilities")
        if not isinstance(capabilities, dict) or capabilities.get("vision") is not True:
            raise HTTPException(422, "Enable vision on a compatible model to use an image source")


def context(reference, owner, metadata):
    from lamb.uploaded_files import document_for_owner

    check_vision(reference, metadata)
    try:
        path = document_for_owner(reference, owner)
    except (ValueError, OSError) as exc:
        raise HTTPException(422, "The assistant's source is unavailable") from exc
    text, image = read(path)
    result = {"context": text or "The reference image is attached to this question.",
              "sources": [{"source": reference, "title": path.name, "content": text, "score": 1.0}]}
    if image:
        result["reference_picture"] = image
    return result


def with_picture(messages, picture):
    """Add the reference after prompt processing. Never modify caller history or drop their pictures."""
    output = list(messages)
    for index in range(len(output) - 1, -1, -1):
        message = output[index]
        if message.get("role") != "user":
            continue
        content = message.get("content")
        parts = list(content) if isinstance(content, list) else [{"type": "text", "text": content or ""}]
        output[index] = {**message, "content": [*parts, picture]}
        return output
    raise HTTPException(422, "An image source requires a user question")
