"""Identify the chunks of one registry entry and edit their citation without embedding text."""
import hashlib
import json
from pathlib import Path
import re
from urllib.parse import unquote, urlsplit

from fastapi import HTTPException

from database.connection import get_chroma_client
from database.models import Collection, FileRegistry, FileStatus


TAG = "lamb_registry_key"
PAGE = 256


def registry_key(file):
    # A row id can be reused after deletion. Include the server-assigned storage name.
    identity = [file.collection_id, file.id, Path(file.file_path).name]
    return hashlib.sha256(json.dumps(identity).encode()).hexdigest()


def lock_file(db, collection_id, file_id):
    """Serialize editors and deletion across workers, including on SQLite."""
    query = db.query(FileRegistry).filter(FileRegistry.collection_id == collection_id, FileRegistry.id == file_id)
    changed = query.update({FileRegistry.updated_at: FileRegistry.updated_at}, synchronize_session=False)
    if not changed:
        raise HTTPException(404, "File not found in this collection")
    return query.populate_existing().one()


def collection_for(db, file):
    collection = db.query(Collection).filter(Collection.id == file.collection_id).first()
    if not collection or collection.owner != file.owner:
        raise HTTPException(404, "File not found in this collection")
    return collection


def parameters(file):
    data = file.plugin_params
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except ValueError:
            raise HTTPException(409, "Stored file settings cannot be read") from None
    if not isinstance(data, dict):
        raise HTTPException(409, "Stored file settings cannot be read")
    return dict(data)


def _legacy_source(file, metadata):
    """Pre-tag uploads have a server-generated name. Never search free text or citations."""
    if not isinstance(metadata, dict) or TAG in metadata:
        return False
    if file.plugin_name == "url_ingest":
        urls = parameters(file).get("urls") or [file.file_url]
        return bool(metadata.get("source_url")) and metadata["source_url"] in urls
    original = Path(file.file_path)
    if not original.name:
        return False
    names = {original.name}
    if original.suffix.lower() == ".pdf":
        names.update((original.with_suffix(".html").name, original.with_suffix(".md").name))
    random_name = bool(re.fullmatch(r"[a-fA-F0-9]{32}", original.stem))
    for field in ("source", "path", "filename", "file_url", "original_file_url"):
        value = metadata.get(field)
        if not isinstance(value, str) or not value:
            continue
        if value == file.file_path:
            return True
        if random_name:
            try:
                if Path(unquote(urlsplit(value).path)).name in names:
                    return True
            except ValueError:
                continue
        elif field in ("file_url", "original_file_url") and value == file.file_url:
            return True
    return False


def chunks(collection, file, *, require_complete=True):
    """Use a bounded metadata projection. Only legacy records need a collection scan."""
    key = registry_key(file)
    result = {}
    for tagged in (True, False):
        offset = 0
        while True:
            page = collection.get(include=["metadatas"], limit=PAGE, offset=offset,
                                  **({"where": {TAG: key}} if tagged else {}))
            ids = page["ids"]
            for row_id, metadata in zip(ids, page["metadatas"]):
                matches = (metadata or {}).get(TAG) == key if tagged else _legacy_source(file, metadata)
                if matches:
                    result[row_id] = metadata
            if len(ids) < PAGE:
                break
            offset += len(ids)
        if result:
            break
    if require_complete and (not result or len(result) != file.document_count):
        raise HTTPException(409, "Cannot identify every chunk of this file. No changes were made.")
    return result


def batches(rows):
    for start in range(0, len(rows), PAGE):
        yield rows[start:start + PAGE]


def edit_citation(db, collection_id, file_id, citation, expected=None):
    from services.replacement import protected
    with protected(db, collection_id, write=True):
        return _edit_citation(db, collection_id, file_id, citation, expected)


def _edit_citation(db, collection_id, file_id, citation, expected):
    """Update only citation. Chroma retains documents, vectors and other metadata."""
    prior = {}
    try:
        file = lock_file(db, collection_id, file_id)
        collection = collection_for(db, file)
        if file.status != FileStatus.COMPLETED:
            raise HTTPException(409, "Only completed uploads can be edited")
        params = parameters(file)
        if expected is not None and (params.get("citation") or "") != expected:
            raise HTTPException(409, "The citation has changed. Reload this file and try again.")
        vectors = get_chroma_client().get_collection(name=collection.name)
        rows = chunks(vectors, file)
        citation = citation.strip()
        for ids in batches(list(rows)):
            prior.update({i: {"citation": rows[i].get("citation")} for i in ids})
            vectors.update(ids=ids, metadatas=[{"citation": citation or None} for _ in ids])
            check = vectors.get(ids=ids, include=["metadatas"])
            if (set(check["ids"]) != set(ids) or len(check["metadatas"]) != len(ids)
                    or any((m or {}).get("citation") != (citation or None) for m in check["metadatas"])):
                raise RuntimeError("Citation update incomplete")
        if citation:
            params["citation"] = citation
        else:
            params.pop("citation", None)
        file.plugin_params = params
        db.commit()
        return {"collection_id": collection_id, "file_id": file_id, "citation": citation, "chunks": len(rows)}
    except Exception as error:
        # Keep the SQL lock while compensating changes in Chroma. Never send text or embeddings.
        try:
            for ids in batches(list(prior)):
                vectors.update(ids=ids, metadatas=[prior[i] for i in ids])
        except Exception:
            raise HTTPException(503, "Citation rollback failed. Check this file before retrying.") from None
        finally:
            db.rollback()
        if isinstance(error, HTTPException):
            raise
        raise HTTPException(503, "The citation could not be updated") from None
