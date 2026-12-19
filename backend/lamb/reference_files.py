"""Owner-only reference documents for single-file RAG, outside the static web root."""
import base64
from contextlib import closing
from hashlib import sha256
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import warnings

from fastapi import HTTPException
from PIL import Image

import config
from lamb import attachment_text, media_policy
from lamb.database_manager import LambDatabaseManager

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


def _picture(data, mime):
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data), formats=["PNG", "JPEG", "GIF", "WEBP"]) as image:
                if image.get_format_mimetype() != mime or image.width * image.height > 25_000_000:
                    raise ValueError
                image.verify()
    except Exception as exc:
        raise HTTPException(415, "Choose a valid PNG, JPEG, GIF or WebP of up to 25 megapixels") from exc


def _limit(db, owner):
    account = db.get_creator_user_by_id(owner)
    if not account:
        raise HTTPException(404, "Creator not found")
    return min(media_policy.upload_policy(db, account["organization_id"])["limit_bytes"], attachment_text.MAX_INPUT)


def save(owner, name, stream):
    """Prepare a complete directory then publish it under the same lock used by delete and bind."""
    if not _safe_name(name):
        raise HTTPException(400, "Invalid source name")
    db = LambDatabaseManager()
    limit = _limit(db, owner)
    data = stream.read(limit + 1)
    if not data or len(data) > limit:
        raise HTTPException(413, f"Choose a nonempty file up to {limit} bytes")
    suffix = Path(name).suffix.lower()
    text = ""
    if suffix in PICTURES:
        _picture(data, PICTURES[suffix])
    else:
        if not data.startswith(b"%PDF-" if suffix == ".pdf" else b"PK\x03\x04"):
            raise HTTPException(415, "File contents do not match the document type")
        try:
            text = attachment_text.extract(suffix[1:], data, MAX_CHARS + 1)
        except attachment_text.ReaderUnavailable:
            raise HTTPException(503, "The document reader is busy. Please try again.") from None
        if not text.strip():
            raise HTTPException(422, "No readable text. Choose a PDF with selectable text or a DOCX.")
        if len(text) > MAX_CHARS:
            raise HTTPException(413, f"Choose a shorter excerpt of at most {MAX_CHARS} characters")
    try:
        directory = _directory(owner)
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        target = directory / name
        with TemporaryDirectory(dir=directory, prefix=".preparing-") as tmp:
            stage = Path(tmp) / "ready"
            stage.mkdir(mode=0o700)
            (stage / name).write_bytes(data)
            # Original and extracted text always become visible together.
            record = {"digest": sha256(data).hexdigest(), "text": text}
            (stage / ".source").write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
            with closing(db.get_connection()) as c, c:
                c.execute("BEGIN IMMEDIATE")
                _directory(owner)
                if target.is_symlink() or target.exists():
                    raise HTTPException(409, "A source with this name exists. Use a new filename.")
                if len(data) > _limit(db, owner):
                    raise HTTPException(413, "The file limit has changed. Choose a smaller file.")
                stage.rename(target)
    except ValueError as exc:
        raise HTTPException(400, "Invalid source directory") from exc
    return {"name": name, "path": f"{owner}/sources/{name}"}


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
