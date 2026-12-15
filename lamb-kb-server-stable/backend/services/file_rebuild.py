"""Re-chunk a retained, local upload without deleting the working index."""
from datetime import datetime
import json
from pathlib import Path
import re
import shutil
import tempfile
from uuid import uuid4

from fastapi import HTTPException
from pydantic import ValidationError

from database.connection import get_chroma_client, get_embedding_function
from database.models import FileRegistry, FileReplacement, FileStatus
from plugins.base import PluginRegistry
from schemas.files import RebuildFile
from services.file_edits import TAG, batches, chunks, collection_for, lock_file, parameters, registry_key
from services.ingestion import IngestionService
from services.replacement import protected, recover


LOCAL_PLUGINS = {"simple_ingest", "markitdown_ingest", "markitdown_plus_ingest"}


def original(file, owner, name):
    """Only reopen server-generated names within the owner's actual collection."""
    if owner != file.owner or not all(v and Path(v).name == v and v != ".." for v in (owner, name)):
        return None
    path = Path(file.file_path)
    if not re.fullmatch(r"[a-fA-F0-9]{32}", path.stem):
        return None
    try:
        dest = IngestionService.STATIC_DIR.resolve() / owner / name / path.name
        if path.is_symlink() or path.resolve(strict=True) != dest or not path.is_file():
            return None
        if file.file_size and file.file_size != path.stat().st_size:
            return None
        return path
    except (OSError, RuntimeError, ValueError):
        return None


def settings(file, owner, name):
    """Omit the action for missing sources, remote sources and managed modes."""
    plugin = file.plugin_name
    if (file.status != FileStatus.COMPLETED or not file.document_count or plugin not in LOCAL_PLUGINS
            or PluginRegistry.get_ingest_plugin_mode(plugin) != "ADVANCED"
            or not PluginRegistry.get_ingest_plugin(plugin) or not file.updated_at):
        return None
    try:
        params = parameters(file)
        if (params.get("image_descriptions", "none") != "none"
                or params.get("chunking_mode", "standard") != "standard"
                or original(file, owner, name) is None):
            return None
        return RebuildFile(expected_revision=file.updated_at.isoformat(),
                           chunk_size=int(params.get("chunk_size") or 1000),
                           chunk_overlap=int(params.get("chunk_overlap", 200)),
                           splitter_type=params.get("splitter_type") or "RecursiveCharacterTextSplitter").model_dump()
    except (HTTPException, ValidationError, TypeError, ValueError):
        return None


def _snapshot(db, row, expected):
    kb = collection_for(db, row)
    current = settings(row, kb.owner, kb.name)
    if not current or current["expected_revision"] != expected:
        raise HTTPException(409, "Source unavailable or changed. Reload this file and try again.")
    path = Path(row.file_path)
    stat = path.stat()
    return kb, (registry_key(row), kb.name, kb.owner, kb.embeddings_model, row.plugin_name,
                row.file_url, path, stat.st_mtime_ns, stat.st_size)


def _convert(path, url, plugin, params):
    # Work in private scratch space. Converters can create HTML and Markdown
    # next to their input. The original, URL and existing sidecars stay intact.
    options = {k: v for k, v in params.items() if k in (
        "citation", "description", "moodle_provenance", "chunk_size", "chunk_overlap", "splitter_type")}
    if plugin.name == "markitdown_plus_ingest":
        options.update(collection_owner=path.parent.parent.name, collection_name=path.parent.name)
    with tempfile.TemporaryDirectory() as work:
        source = Path(work) / path.name
        shutil.copyfile(path, source)
        docs = plugin.ingest(str(source), file_url=url, **options)
        for doc in docs:
            for field, value in doc["metadata"].items():
                if isinstance(value, str) and value.startswith(str(source.parent) + "/"):
                    doc["metadata"][field] = str(path.parent / Path(value).name)
        return docs


def _stage(stream, docs, key, citation, model, embed):
    """Finish all provider requests off-index. Spool vectors in small batches."""
    if not docs or len(docs) > 10000 or any(not doc["text"].strip() for doc in docs):
        raise ValueError("Invalid replacement")
    ids = []
    for offset in range(0, len(docs), 5):
        group = docs[offset:offset + 5]
        texts = [doc["text"] for doc in group]
        embeddings = embed(texts)
        if len(embeddings) != len(texts):
            raise ValueError("Incomplete embeddings")
        for doc, vector in zip(group, embeddings):
            uid = uuid4().hex
            meta = dict(doc["metadata"], document_id=uid, ingestion_timestamp=datetime.utcnow().isoformat(),
                        embedding_vendor=model.get("vendor") or "", embedding_model=model.get("model") or "")
            meta[TAG] = key
            if citation:
                meta["citation"] = citation
            data = [uid, doc["text"], meta, vector.tolist() if hasattr(vector, "tolist") else vector]
            stream.write(json.dumps(data, allow_nan=False) + "\n")
            ids.append(uid)
    stream.seek(0)
    return ids


def _switch(db, kb_id, row, vectors, stream, ids, params, start):
    # No provider calls beyond this point. Persist compensation before writing
    # any new vectors. A process exit on either side of commit is recoverable.
    old = list(chunks(vectors, row))
    journal = FileReplacement(collection_id=kb_id, old_ids=old, new_ids=ids)
    db.add(journal)
    db.commit()
    try:
        for group in batches(ids):
            entries = [json.loads(next(stream)) for _ in group]
            keys, documents, metas, values = zip(*entries)
            vectors.add(ids=list(keys), documents=list(documents), metadatas=list(metas), embeddings=list(values))
            if set(vectors.get(ids=group, include=[])["ids"]) != set(group):
                raise ValueError("Incomplete write")
        row.plugin_params = params
        row.progress_current = row.progress_total = row.document_count = len(ids)
        row.processing_started_at = start
        row.processing_completed_at = row.updated_at = datetime.utcnow()
        row.processing_stats = None
        row.progress_message = "Rebuilt from retained upload"
        journal.published = 1
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        recover(db, kb_id)


def rebuild(db, collection_id, file_id, body):
    start = datetime.utcnow()
    try:
        with protected(db, collection_id):
            file = db.query(FileRegistry).filter_by(collection_id=collection_id, id=file_id).first()
            if not file:
                raise HTTPException(404, "File not found in this collection")
            kb, signature = _snapshot(db, file, body.expected_revision)
            vectors = get_chroma_client().get_collection(name=kb.name)
            chunks(vectors, file)  # Reject ambiguous legacy documents before incurring cost.
            model = kb.to_dict()["embeddings_model"]
            plugin = IngestionService.get_plugin(file.plugin_name)
            path, url = Path(file.file_path), file.file_url
            params = parameters(file)
            params.update(body.model_dump(exclude={"expected_revision"}))
            db.rollback()  # Release the DB connection during conversion and embedding.
        with tempfile.TemporaryFile(mode="w+t", encoding="utf-8") as staged:
            docs = _convert(path, url, plugin, params)
            embed = get_embedding_function({"embeddings_model": model})
            ids = _stage(staged, docs, signature[0], params.get("citation"), model, embed)
            with protected(db, collection_id, write=True):
                row = lock_file(db, collection_id, file_id)
                _, latest = _snapshot(db, row, body.expected_revision)
                if latest != signature:
                    raise HTTPException(409, "The file changed while rebuilding. Please reload.")
                _switch(db, collection_id, row, vectors, staged, ids, params, start)
        return {"file_id": file_id, "document_count": len(ids)}
    except HTTPException as error:
        db.rollback()
        if error.status_code in (404, 409, 503):
            raise
        raise HTTPException(503, "Unable to rebuild this upload") from None
    except Exception:
        db.rollback()
        raise HTTPException(503, "Unable to rebuild this upload") from None
