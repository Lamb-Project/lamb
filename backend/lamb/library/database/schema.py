"""Run one transactional schema upgrade while the service owns the data directory."""

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import sqlalchemy as sa
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory

from lamb.library.database.models import Base

logger = logging.getLogger(__name__)


def migration_config() -> Config:
    cfg = Config()
    scripts = Path(__file__).resolve().with_name("migrations")
    cfg.set_main_option("script_location", str(scripts).replace("%", "%%"))
    return cfg


@contextmanager
def migration_connection(engine: sa.Engine) -> Iterator[sa.Connection]:
    """Keep DDL, legacy index repair and the revision marker in one transaction."""
    with engine.connect() as conn:
        # SQLite batch migration may drop and recreate a parent. Do not cascade
        # that temporary drop into its children. Check every reference before commit.
        conn.exec_driver_sql("PRAGMA foreign_keys=OFF")
        try:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            yield conn
            if conn.exec_driver_sql("PRAGMA foreign_key_check").first():
                raise RuntimeError("Library Manager foreign key check failed. Upgrade rolled back.")
            conn.commit()
        finally:
            conn.rollback()
            conn.exec_driver_sql("PRAGMA foreign_keys=ON")


def _check_layout(conn: sa.Connection, expected: sa.MetaData, *, legacy: bool = False) -> None:
    """Require the active schema. Preserve deployment-specific extra objects."""
    inspector = sa.inspect(conn)
    for table in expected.sorted_tables:
        if not inspector.has_table(table.name):
            raise RuntimeError(f"Incomplete Library Manager database. Missing {table.name}.")
        actual = inspector.get_pk_constraint(table.name)["constrained_columns"]
        if actual != list(table.primary_key.columns.keys()):
            raise RuntimeError(f"Unexpected Library Manager primary key on {table.name}.")

    changes = compare_metadata(MigrationContext.configure(conn), expected)
    missing = []
    for change in changes:
        # Alembic represents column type/nullability differences as nested lists.
        if isinstance(change, tuple):
            operation = change[0]
            if legacy and operation == "add_index" and not change[1].unique:
                missing.append(change[1])
                continue
            if operation == "remove_column":
                column = change[-1]
                if not column.nullable and column.server_default is None:
                    raise RuntimeError("Unexpected mandatory Library Manager column.")
            if operation.startswith("remove_"):
                # An extra table, column, index or folder FK can stay in place.
                continue
        raise RuntimeError("Unexpected Library Manager schema. Check the backup and layout.")
    for index in missing:
        if conn.exec_driver_sql(
            "SELECT 1 FROM sqlite_master WHERE name=? COLLATE NOCASE", (index.name,)
        ).first():
            raise RuntimeError(f"Unexpected Library Manager index definition for {index.name}.")
        conn.execute(sa.schema.CreateIndex(index))


def upgrade_schema(engine: sa.Engine) -> None:
    cfg = migration_config()
    scripts = ScriptDirectory.from_config(cfg)
    head = scripts.get_current_head()
    with migration_connection(engine) as conn:
        cfg.attributes["connection"] = conn
        versions = MigrationContext.configure(conn).get_current_heads()
        if versions:
            known = {script.revision for script in scripts.walk_revisions()}
            if len(versions) != 1 or versions[0] not in known:
                raise RuntimeError(
                    "Unknown Library Manager revision. Use the matching application version."
                )
        elif set(sa.inspect(conn).get_table_names()) - {"alembic_version"}:
            base = scripts.get_revision(scripts.get_base())
            _check_layout(conn, base.module.baseline_metadata(), legacy=True)
            command.stamp(cfg, base.revision)
            logger.info("Adopting pre-Alembic Library Manager database at %s", base.revision)
        command.upgrade(cfg, "head")
        _check_layout(conn, Base.metadata)
        if MigrationContext.configure(conn).get_current_heads() != (head,):
            raise RuntimeError("Library Manager upgrade did not reach head.")
    logger.info("Library Manager database at revision %s", head)
