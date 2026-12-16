"""Switch complete sets of Chroma documents, with a durable SQLite commit point.

The embedded stores share a host. Readers take a shared lock only around a
vector read. Preparing a replacement (including embedding) requires no lock.
Recovery runs before anyone reads a half-applied switch, including on restart.
"""
from contextlib import contextmanager
import threading

from fastapi import HTTPException

from database.connection import DATA_DIR, get_chroma_client
from database.models import Collection, FileReplacement
from services.file_edits import batches

try:
    import fcntl
except ImportError:  # Windows single-process developer server
    fcntl = None
    _local = threading.Lock()


_building = set()
_mutex = threading.Lock()


@contextmanager
def building(file_id):
    """Reject duplicate clicks before a second embedding bill."""
    with _mutex:
        if file_id in _building:
            raise HTTPException(409, "This file is being rebuilt")
        _building.add(file_id)
    try:
        if fcntl is None:
            yield
            return
        with (DATA_DIR / f".rebuild-{int(file_id)}.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise HTTPException(409, "This file is being rebuilt") from None
            yield
    finally:
        with _mutex:
            _building.discard(file_id)


@contextmanager
def _lock(collection_id, write):
    if fcntl is None:
        with _local:
            yield
        return
    with (DATA_DIR / f".collection-{int(collection_id)}.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX if write else fcntl.LOCK_SH)
        yield


def _pending(db, collection_id):
    return db.query(FileReplacement).filter_by(collection_id=collection_id).populate_existing().first()


def recover(db, collection_id):
    """Retry-safe, under the exclusive lock. A failed cleanup leaves its journal intact."""
    journal = _pending(db, collection_id)
    if journal is None:
        return
    try:
        collection = db.query(Collection).filter_by(id=collection_id).one()
        vectors = get_chroma_client().get_collection(name=collection.name)
        for ids in batches(journal.old_ids if journal.published else journal.new_ids):
            vectors.delete(ids=ids)
            if vectors.get(ids=ids, include=[])["ids"]:
                raise RuntimeError("Retired vectors remain")
        db.delete(journal)
        db.commit()
    except Exception:
        db.rollback()
        raise HTTPException(503, "Document index recovery is pending. Please retry.") from None


@contextmanager
def protected(db, collection_id, *, write=False):
    """Called before acquiring any SQL write lock. Other collections stay independent."""
    if not write:
        with _lock(collection_id, False):
            if _pending(db, collection_id) is None:
                yield
                return
    with _lock(collection_id, True):
        recover(db, collection_id)
        yield
