"""Creator-managed files. The authenticated account selects the storage directory."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
from tempfile import NamedTemporaryFile
from urllib.parse import unquote

from fastapi import HTTPException

from lamb import uploaded_files, reference_files
from lamb.database_manager import LambDatabaseManager

DOCUMENTS = {".txt", ".json", ".md"}
IMAGES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
          ".webp": "image/webp", ".gif": "image/gif"}
PREVIEW_BYTES = 128 * 1024


def save_document(root, owner, filename, stream):
    """Stage a replacement before acquiring the short lock shared with delete and bind."""
    if (not filename or Path(filename).name != filename or "\\" in filename or filename.startswith(".")
            or any(ord(char) < 32 for char in filename)):
        raise HTTPException(400, "Upload name must be a filename without path components")
    if Path(filename).suffix.lower() in reference_files.TYPES:
        return reference_files.save(owner, filename, stream)
    if Path(filename).suffix.lower() not in DOCUMENTS:
        supported = sorted(DOCUMENTS | reference_files.TYPES)
        raise HTTPException(400, f"Invalid file type. Allowed types: {', '.join(supported)}")
    directory = root / str(owner)
    path = directory / filename
    if directory.is_symlink() or path.is_symlink():
        raise HTTPException(400, "Invalid upload path")
    directory.mkdir(parents=True, exist_ok=True)
    pending = NamedTemporaryFile(dir=directory, prefix=".", suffix=".upload", delete=False)
    staged = Path(pending.name)
    try:
        with pending:
            shutil.copyfileobj(stream, pending)
        db = LambDatabaseManager()
        with closing(db.get_connection()) as c, c:
            c.execute("BEGIN IMMEDIATE")
            if directory.is_symlink() or path.is_symlink():
                raise HTTPException(400, "Invalid upload path")
            staged.replace(path)
    finally:
        staged.unlink(missing_ok=True)
    return {"path": path.relative_to(root).as_posix(), "name": filename}


def _generated(reference, owner):
    # The image connector writes to the authenticated Creator's img directory.
    parts = reference.split("/")
    if len(parts) != 3 or parts[:2] != [str(owner), "img"] or "\\" in reference:
        raise ValueError("Invalid image reference")
    path = uploaded_files.ROOT / reference
    if (path.suffix.lower() not in IMAGES or path.is_symlink() or path.parent.is_symlink()
            or path.parent.parent.is_symlink() or not path.is_file()
            or path.resolve().parent != (uploaded_files.ROOT / str(owner) / "img").resolve()):
        raise ValueError("Image not found")
    return path


def owned_file(reference, owner):
    """Accept an owner-prefixed reference, plus bare legacy document filenames."""
    if "/" not in reference:
        reference = f"{owner}/{reference}"
    try:
        if reference.startswith(f"{owner}/img/"):
            path = _generated(reference, owner)
        else:
            path = uploaded_files.owned_document(reference, owner)
        supported = reference_files.TYPES if reference_files.private(reference) else DOCUMENTS | IMAGES.keys()
        if (path.name.startswith(".") or path.suffix.lower() not in supported
                or any(ord(char) < 32 for char in path.name)):
            raise ValueError("Unsupported file")
        return path
    except (ValueError, OSError, RuntimeError):
        raise HTTPException(404, "File not found") from None


def version(info):
    stamp = (info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
    return sha256(str(stamp).encode()).hexdigest()


def _usage(c, prefix, owner, references):
    """Match bindings and explicit static links. Never expose other assistants' metadata."""
    if not references:
        return set()
    marker = f"/static/public/{owner}/"
    # Check every assistant, including drafts, disabled assistants, and copies
    # that refer to the same image. Never return the other owner's identity.
    rows = c.execute(f"""
        SELECT api_callback, description, system_prompt, prompt_template
        FROM {prefix}assistants
        WHERE instr(api_callback, 'file_path') > 0 OR instr(api_callback, ?) > 0
           OR instr(description, ?) > 0 OR instr(system_prompt, ?) > 0 OR instr(prompt_template, ?) > 0
    """, (marker,) * 4)
    used = set()
    for metadata, description, system, prompt in rows:
        try:
            values = json.loads(metadata or "{}")
        except (ValueError, TypeError):
            values = {}
        ref = values.get("file_path") if isinstance(values, dict) else None
        if isinstance(ref, str) and ref:
            key = Path(ref).as_posix()
            if key in references:
                used.add(key)
        decoded = json.dumps(values, ensure_ascii=False) if values else metadata
        for text in (decoded, description, system, prompt):
            if not text or marker not in text:
                continue
            plain = unquote(text)
            for key in references - used:
                url = "/static/public/" + key
                if url not in plain and url not in text:
                    continue
                # A reference to lesson.txt.old must not pin lesson.txt.
                match = re.compile(re.escape(url) + r"""(?=$|\s|[?#<>'"\)\]\}]|[.,;:!](?:$|\s))""")
                if match.search(plain) or match.search(text):
                    used.add(key)
    return used


def _indexed(owner, documents_only=False):
    for reference in reference_files.sources(owner):
        try:
            path = owned_file(reference, owner)
            info = path.stat()
        except (HTTPException, FileNotFoundError):
            continue
        yield {"name": path.name, "path": reference, "size": info.st_size,
               "modified": int(info.st_mtime), "version": version(info),
               "kind": "image" if path.suffix.lower() in IMAGES else "document"}
    directory = uploaded_files.ROOT / str(owner)
    if directory.is_symlink() or not directory.is_dir():
        return
    folders = (directory,) if documents_only else (directory, directory / "img")
    for folder in folders:
        if folder.is_symlink() or not folder.is_dir():
            continue
        for candidate in folder.iterdir():
            if documents_only and candidate.suffix.lower() not in DOCUMENTS:
                continue
            reference = candidate.relative_to(uploaded_files.ROOT).as_posix()
            try:
                path = owned_file(reference, owner)
                info = path.stat()
            except (HTTPException, FileNotFoundError):
                continue
            yield {"name": path.name, "path": reference, "size": info.st_size,
                   "modified": int(info.st_mtime), "version": version(info),
                   "kind": "image" if path.suffix.lower() in IMAGES else "document"}


def documents(owner):
    """The picker includes private references and excludes generated public images."""
    return [{"name": item["name"], "path": item["path"]}
            for item in _indexed(owner, documents_only=True)]


def inventory(owner):
    files = sorted(_indexed(owner), key=lambda row: (-row["modified"], row["path"].casefold()))
    if files:
        db = LambDatabaseManager()
        with closing(db.get_connection()) as c:
            used = _usage(c, db.table_prefix, owner, {item["path"] for item in files})
        for item in files:
            item["in_use"] = item["path"] in used
    return files


def delete_unused(reference, owner, expected=None):
    """Recheck usage under the same SQLite write lock used to bind a document."""
    path = owned_file(reference, owner)
    ref = reference if reference_files.private(reference) else path.relative_to(uploaded_files.ROOT).as_posix()
    db = LambDatabaseManager()
    with closing(db.get_connection()) as c, c:
        c.execute("BEGIN IMMEDIATE")
        if _usage(c, db.table_prefix, owner, {ref}):
            raise HTTPException(409, "An assistant uses this file")
        path = owned_file(ref, owner)
        if expected is not None and version(path.stat()) != expected:
            raise HTTPException(412, "File changed. Reload the file list.")
        try:
            if reference_files.private(ref):
                reference_files.remove(path)
            else:
                path.unlink()
        except FileNotFoundError:
            raise HTTPException(404, "File not found") from None


def check_binding(connection, prefix, metadata, owner_email):
    """Close the gap between the router's validation and the assistant write."""
    try:
        values = json.loads(metadata) if isinstance(metadata, str) else metadata
    except ValueError:
        return  # Unrelated legacy metadata is handled by the normal validator.
    if not isinstance(values, dict) or values.get("rag_processor") != "single_file_rag":
        return
    if not connection.in_transaction:
        connection.execute("BEGIN IMMEDIATE")
    row = connection.execute(f"SELECT id FROM {prefix}Creator_users WHERE user_email=?", (owner_email,)).fetchone()
    if not row:
        raise HTTPException(400, "Assistant owner not found")
    try:
        reference_files.check_vision(values.get("file_path"), values)
        uploaded_files.owned_document(values.get("file_path"), row[0])
    except ValueError:
        raise HTTPException(400, "The selected source file is no longer available") from None
