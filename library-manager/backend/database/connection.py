"""Database connection management.

Provides a single engine and session factory for the Library Manager's
SQLite database. Alembic runs on the first call to ``init_db``.
"""

import logging
from collections.abc import Generator
from typing import TextIO

from config import DB_PATH
from sqlalchemy import create_engine, event
from sqlalchemy.engine import URL, Engine
from sqlalchemy.orm import Session, sessionmaker

from database.schema import upgrade_schema

logger = logging.getLogger(__name__)

_engine: Engine | None = None
_SessionLocal: sessionmaker[Session] | None = None


def _enable_sqlite_wal(dbapi_conn, _connection_record) -> None:  # noqa: ANN001
    """Enable WAL mode and foreign keys for every new SQLite connection."""
    cursor = dbapi_conn.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


_lock_file = None


def lock_directory() -> TextIO:
    """Hold the same data-directory lock for the server and the Alembic CLI."""
    import fcntl

    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    handle = (DB_PATH.parent / ".lock").open("a")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        handle.close()
        raise RuntimeError(
            f"Another Library Manager instance is using {DB_PATH.parent}. "
            "Only one instance may run per data directory."
        ) from exc
    return handle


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
    global _engine, _SessionLocal, _lock_file
    if _SessionLocal is not None:
        return
    lock = lock_directory()
    try:
        engine = database_engine()
        try:
            upgrade_schema(engine)
            sessions = sessionmaker(bind=engine, expire_on_commit=False)
        except BaseException:
            engine.dispose()
            raise
    except BaseException:
        lock.close()
        raise
    _lock_file = lock
    _engine = engine
    _SessionLocal = sessions
    logger.info("Database initialized at %s", DB_PATH)


def get_session() -> Generator[Session, None, None]:
    """Yield a SQLAlchemy session and ensure it is closed afterward.

    Intended for use as a FastAPI ``Depends`` dependency::

        @router.get("/example")
        def example(db: Session = Depends(get_session)):
            ...

    Yields:
        A SQLAlchemy ``Session`` bound to the Library Manager database.

    Raises:
        RuntimeError: If ``init_db`` has not been called yet.
    """
    if _SessionLocal is None:
        raise RuntimeError("Database not initialized. Call init_db() first.")
    session = _SessionLocal()
    try:
        yield session
    finally:
        session.close()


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
