"""Use the startup transaction or an explicitly selected development database."""

import os

from alembic import context
from lamb.library.database.models import Base
from lamb.library.database.schema import migration_connection
from sqlalchemy.engine import Connection


def run(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=Base.metadata,
        render_as_batch=True,
        transactional_ddl=True,
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def main() -> None:
    connection = context.config.attributes.get("connection")
    if connection is not None:
        run(connection)
        return
    if context.is_offline_mode() or not os.environ.get("LAMB_LIBRARY_PATH"):
        raise RuntimeError("Set LAMB_LIBRARY_PATH to a separate development directory and run online.")

    from lamb.library.database.connection import database_engine, lock_directory

    with lock_directory():
        engine = database_engine()
        try:
            with migration_connection(engine) as conn:
                run(conn)
        finally:
            engine.dispose()


main()
