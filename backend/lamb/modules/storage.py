"""Run one installed module's idempotent startup DDL as a single transaction."""
from contextlib import closing

from lamb.logging_config import get_logger

logger = get_logger(__name__, component="LTI")


def install_module_schema(db, module):
    statements = [sql for sql in module.get_migrations() if sql and sql.strip()]
    if not statements:
        return

    conn = db.get_connection()
    if conn is None:
        raise RuntimeError(f"Cannot open the database for activity module {module.name}")
    try:
        # sqlite3's implicit transactions do not cover a sequence of CREATEs.
        # Take the write lock before the first one so concurrent workers see
        # either the old schema or the complete new schema.
        with closing(conn), conn:
            conn.execute("BEGIN IMMEDIATE")
            for sql in statements:
                conn.execute(sql)
    except Exception:
        logger.exception("Could not install schema for activity module %s", module.name)
        raise
    logger.info("Verified %d schema statements for activity module %s", len(statements), module.name)
