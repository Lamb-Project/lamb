"""Database connection management.

Provides a single engine and session factory for the Library's
SQLite database. Alembic runs on the first call to ``init_db``.
"""

import logging
from typing import TextIO

from lamb.library.settings import DB_PATH
from sqlalchemy import create_engine, event
from sqlalchemy.engine import URL, Engine
from sqlalchemy.orm import Session, sessionmaker

from lamb.library.database.schema import upgrade_schema

logger = logging.getLogger(__name__)

_engine: Engine | None = None
_SessionLocal: sessionmaker[Session] | None = None


def _enable_sqlite_wal(dbapi_conn, _connection_record) -> None:  # noqa: ANN001
    """Enable WAL mode and foreign keys for every new SQLite connection."""
    cursor = dbapi_conn.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


def _locked(name: str, *, wait: bool) -> TextIO:
    import fcntl

    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    handle = (DB_PATH.parent / name).open("a")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
    except BaseException:
        handle.close()
        raise
    return handle


def lock_directory() -> TextIO:
    """Hold the import queue. One process converts files, whatever the number of LAMB workers."""
    try:
        return _locked(".lock", wait=False)
    except OSError as exc:
        raise RuntimeError(f"Another process is running the Library imports of {DB_PATH.parent}.") from exc


def database_engine() -> Engine:
    engine = create_engine(
        URL.create("sqlite", database=str(DB_PATH)),
        pool_pre_ping=True,
        connect_args={"check_same_thread": False},
    )
    event.listen(engine, "connect", _enable_sqlite_wal)
    return engine


def init_db() -> None:
    """Expose the session factory only after Alembic finishes successfully."""
    global _engine, _SessionLocal
    if _SessionLocal is not None:
        return
    # Several LAMB workers start together. The first one upgrades and the others wait.
    with _locked(".schema.lock", wait=True):
        engine = database_engine()
        try:
            upgrade_schema(engine)
            sessions = sessionmaker(bind=engine, expire_on_commit=False)
        except BaseException:
            engine.dispose()
            raise
    _engine = engine
    _SessionLocal = sessions
    logger.info("Library database ready at %s", DB_PATH)


def get_session_direct() -> Session:
    """Return a plain Session for use outside FastAPI dependency injection.

    The caller is responsible for closing the session.

    Returns:
        A new SQLAlchemy ``Session``.

    Raises:
        RuntimeError: If ``init_db`` has not been called yet.
    """
    if _SessionLocal is None:
        raise RuntimeError("Database not initialized. Call init_db() first.")
    return _SessionLocal()
