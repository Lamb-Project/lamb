"""
Database migration system for LAMB.

Uses a schema_version table to track applied migrations, ensuring each
migration runs exactly once across all workers and processes. Migrations
are idempotent by design (using IF NOT EXISTS / PRAGMA table_info guards).

The MigrationRunner is called from:
  1. LambDatabaseManager.__init__ (with a class-level guard, once per process)
  2. main.py lifespan startup (belt-and-suspenders, idempotent)

To add a new migration:
  1. Add a new method _migration_{N} below
  2. Increment LATEST_VERSION
"""

import time
from lamb.logging_config import get_logger

logger = get_logger(__name__, component="MIGRATIONS")

# Increment this when adding a new migration method below.
# Migration numbers are shared with the lamb-1.0-alpha line (#465). 1-25 are common, 26 is
# api_keys (this line; alpha keeps 26 free for it), 27-31 are taken on alpha; lamb-0.8 carries
# alpha's LTI migrations 28 and 31 verbatim (same number, same docstring), 33 is token-dealer, and 32 is
# account_takeovers (this line, #523). 34 adds unified LTI 1.3 registrations and transaction state;
# 35 persists prompt-filter scenarios (#553); 36 adds creator codes for LTI instructor onboarding (#562).
# Reserve 39 for the administration draft (#633). Native chat uses 41 so
# databases that already contain version 39 can upgrade without a collision.
# 40 counts failed sign-ins; 42 adds access keys and the call log, 43 the one store of
# conversations with the student chat's index, 44 merges the doubled participant lines, 45 lets
# the teachers of every chat activity read it.
# 46 records exports by activity instructors who have no Creator account.
# 47 aligns existing native chat imports with the selected branch and attachment policy.
# 48 keeps one-use student chat launches across workers while the browser tests its cookie.
# Anything the administration draft adds after 39 needs a number past 0.9's.
# Existing _migration_N docstrings supply names stored in schema_version.
# Preserve their first lines, including punctuation, when editing documentation.
# tests/test_migration_runner.py checks the recorded names and the numbering.
LATEST_VERSION = 65

# Numbers another line has applied to real databases; this line must never define them.
RESERVED_ON_OTHER_LINES = {
    27: 'Create knowledge_stores and kb_content_links tables. (1.0-alpha)',
    29: 'Cache-aware pricing columns (1.0-alpha)',
    30: 'Cache write and immutable cost columns (1.0-alpha)',
    39: 'Persist administrative proposals and one-use human reviews. (admin draft #633)',
}

# Versions that collided across branches before names were recorded, with the table this
# line's migration creates. Checked on databases whose record has no name (#465).
COLLIDED_VERSIONS = {26: 'api_keys'}


class MigrationRunner:
    """Runs database migrations with version tracking via schema_version table."""

    def __init__(self, db_manager):
        """
        Args:
            db_manager: LambDatabaseManager instance (provides get_connection()
                        and table_prefix).
        """
        self.db = db_manager

    # ── Public API ──────────────────────────────────────────────────────

    def apply_all(self):
        """Apply all pending migrations in order. Idempotent — safe to call
        any number of times from any number of processes/workers."""
        connection = self.db.get_connection()
        if not connection:
            raise RuntimeError("Could not establish database connection for migrations")

        try:
            with connection:
                # sqlite3 can autocommit DDL before the first DML statement. Serialize
                # startup before reading versions and roll back schema, rows and receipts together.
                if not connection.in_transaction:
                    connection.execute("BEGIN IMMEDIATE")
                cursor = connection.cursor()

                from lamb import upgrade_guard
                applied = self._get_applied_versions(cursor) if self._table_exists(cursor, "schema_version") else set()
                pending = [v for v in self._defined_versions()
                           if v not in applied and v <= LATEST_VERSION]

                # Even a complete set of version numbers can need a table
                # repair when an old release recorded a different migration.
                repairs = sorted(set(COLLIDED_VERSIONS).intersection(applied))
                if repairs and self._column_exists(cursor, 'schema_version', 'name'):
                    unnamed = {row[0] for row in cursor.execute(
                        f"SELECT version FROM {self.db.table_prefix}schema_version WHERE name IS NULL")}
                    repairs = [v for v in repairs if v in unnamed]
                snapshot = upgrade_guard.before_upgrade(cursor, self.db.table_prefix, pending, applied, repairs)
                self._ensure_schema_version_table(cursor)
                self._verify_applied_identities(cursor)
                self._repair_unnamed_collisions(cursor)
                if not pending and not repairs:
                    self._warn_unreconciled_accounts(cursor)
                    logger.debug(
                        f"Schema up to date (v{self._get_current_version(cursor)}), "
                        f"no migrations needed")
                    return

                logger.info(
                    f"Running migrations: pending={pending}, latest=v{LATEST_VERSION}")

                adjustments = {}
                for version in pending:
                    method = getattr(self, f'_migration_{version}')
                    logger.info(f"Applying migration {version}...")
                    result = method(cursor)
                    if version in (43, 47) and result:
                        adjustments[str(version)] = result
                    self._record_version(cursor, version)
                    logger.info(f"Migration {version} complete")

                self._warn_unreconciled_accounts(cursor)
                upgrade_guard.record_changes(snapshot, adjustments)
                connection.commit()
                upgrade_guard.committed(snapshot)
                for version, totals in adjustments.items():
                    logger.warning("Migration %s, selected conversation histories. %s", version, totals)
                logger.info(
                    f"All migrations applied. Schema now at v{LATEST_VERSION}.")

        except Exception as e:
            logger.error(f"Migration error: {e}")
            raise
        finally:
            connection.close()

    # ── Schema version tracking ─────────────────────────────────────────

    def _warn_unreconciled_accounts(self, cursor):
        """Migration 19 could be recorded even when the old service was unavailable."""
        table = self.db.table_prefix + "Creator_users"
        columns = {r[1] for r in cursor.execute(f"PRAGMA table_info({table})")}
        if not {"password_hash", "auth_provider", "user_type", "enabled"} <= columns:
            return
        count, = cursor.execute(f"""SELECT COUNT(*) FROM {table}
            WHERE enabled=1 AND user_type='creator' AND COALESCE(auth_provider, 'password')='password'
              AND (password_hash IS NULL OR trim(password_hash)='')""").fetchone()
        if count:
            logger.warning(
                "%d enabled Creator password accounts have no local password. Before cutover, "
                "verify the affected accounts with the institution and reset access through user administration.",
                count)

    def _ensure_schema_version_table(self, cursor):
        """Create the schema_version tracking table if it doesn't exist."""
        cursor.execute(f"""
            CREATE TABLE IF NOT EXISTS {self.db.table_prefix}schema_version (
                version INTEGER PRIMARY KEY,
                applied_at INTEGER NOT NULL
            )
        """)
        # Record *which* migration claimed each number, not just that something
        # did. Without this a number can be silently reused by a different
        # migration from another branch (#465). Added in place so existing
        # databases gain it without their own migration.
        if not self._column_exists(cursor, 'schema_version', 'name'):
            cursor.execute(
                f"ALTER TABLE {self.db.table_prefix}schema_version "
                f"ADD COLUMN name TEXT")

    def _verify_applied_identities(self, cursor):
        """Refuse to run if a number already applied now names a different
        migration.

        The applied-set logic means a version already recorded is simply not
        re-run. That is right when it is the same migration, and catastrophic
        when it is not: two branches each numbered a migration 26, one merged,
        and the other became unreachable — its tables never created, no error,
        the schema reporting itself current (#465).

        Databases predating identity tracking have no recorded name; those rows
        are skipped rather than guessed at.
        """
        cursor.execute(
            f"SELECT version, name FROM {self.db.table_prefix}schema_version "
            f"WHERE name IS NOT NULL")
        conflicts = []
        for version, recorded in cursor.fetchall():
            if not hasattr(self, f"_migration_{version}"):
                continue
            current = self._migration_identity(version)
            if recorded != current:
                conflicts.append((version, recorded, current))

        if conflicts:
            lines = [
                "Migration identity conflict — refusing to run.",
                "",
                "A migration number recorded on this database now names different",
                "work in the code. Applying nothing is safe; applying the wrong",
                "thing is not. This is what happens when two branches assign the",
                "same number and only one survives the merge.",
                "",
            ]
            for version, recorded, current in conflicts:
                lines += [
                    f"  version {version}:",
                    f"    this database ran: {recorded}",
                    f"    the code now has:  {current}",
                ]
            lines += [
                "",
                "Fix: give the new migration an unused number, so both can run.",
                "Do not renumber the one this database already applied.",
            ]
            raise RuntimeError("\n".join(lines))

    def _repair_unnamed_collisions(self, cursor):
        """A collided number recorded before names existed may belong to another branch's
        migration (#465: the shared dev database recorded 26 for knowledge_stores or api_keys,
        whichever ran first). If this line's table is missing, the number was not ours: run
        our migration now (it is idempotent). Either way, record our name so the identity
        check protects this database from here on."""
        for version, table in COLLIDED_VERSIONS.items():
            cursor.execute(
                f"SELECT 1 FROM {self.db.table_prefix}schema_version "
                f"WHERE version = ? AND name IS NULL", (version,))
            if not cursor.fetchone():
                continue
            if not self._table_exists(cursor, table):
                logger.warning(
                    f"Migration {version} is recorded but {self.db.table_prefix}{table} is missing: "
                    f"the number was applied by another branch's migration. Applying ours now.")
                getattr(self, f"_migration_{version}")(cursor)
            cursor.execute(
                f"UPDATE {self.db.table_prefix}schema_version SET name = ? WHERE version = ?",
                (self._migration_identity(version), version))

    def _migration_identity(self, version: int) -> str:
        """A stable, human-meaningful name for a migration: the first line of
        its docstring. Two different migrations sharing a number will not share
        this, which is what makes the collision detectable."""
        method = getattr(self, f"_migration_{version}", None)
        doc = (method.__doc__ or "").strip() if method else ""
        return " ".join(doc.splitlines()[0].split())[:120] if doc else f"migration {version}"

    def _defined_versions(self) -> list:
        """Every migration this code defines, ascending.

        Discovered from the methods themselves rather than assumed to be a
        contiguous range: branches developed in parallel leave gaps, and a gap
        must not stop later migrations from running.
        """
        import re as _re
        return sorted(
            int(_re.fullmatch(r"_migration_(\d+)", name).group(1))
            for name in dir(self)
            if _re.fullmatch(r"_migration_\d+", name)
        )

    def _get_applied_versions(self, cursor) -> set:
        """The set of migrations already applied to this database.

        The set — not the maximum. A high-water mark cannot express "26 never
        ran but 27 did", which is exactly what happens when two branches each
        add a migration and merge in either order. Tracking the set lets a
        migration that arrives late still run.
        """
        cursor.execute(
            f"SELECT version FROM {self.db.table_prefix}schema_version")
        return {row[0] for row in cursor.fetchall()}

    def _get_current_version(self, cursor) -> int:
        """Return the highest applied migration version, or 0 if none."""
        cursor.execute(
            f"SELECT COALESCE(MAX(version), 0) "
            f"FROM {self.db.table_prefix}schema_version")
        row = cursor.fetchone()
        return row[0] if row else 0

    def _record_version(self, cursor, version: int):
        """Record that a migration version has been applied."""
        cursor.execute(
            f"INSERT OR IGNORE INTO {self.db.table_prefix}schema_version "
            f"(version, applied_at, name) VALUES (?, ?, ?)",
            (version, int(time.time()), self._migration_identity(version))
        )

    # ── Helper ──────────────────────────────────────────────────────────

    def _column_exists(self, cursor, table: str, column: str) -> bool:
        """Check if a column exists in a table."""
        cursor.execute(f"PRAGMA table_info({self.db.table_prefix}{table})")
        return column in {row[1] for row in cursor.fetchall()}

    def _table_exists(self, cursor, table: str) -> bool:
        """Check if a table exists."""
        cursor.execute(
            f"SELECT name FROM sqlite_master "
            f"WHERE type='table' AND name='{self.db.table_prefix}{table}'")
        return cursor.fetchone() is not None

    # ══════════════════════════════════════════════════════════════════════
    #  Migration methods  (numbered sequentially, applied in order)
    # ══════════════════════════════════════════════════════════════════════

    def _migration_1(self, cursor):
        """Add user_type column to Creator_users."""
        if self._column_exists(cursor, 'Creator_users', 'user_type'):
            return
        logger.info("Adding user_type column to Creator_users table")
        cursor.execute(f"""
            ALTER TABLE {self.db.table_prefix}Creator_users
            ADD COLUMN user_type TEXT NOT NULL DEFAULT 'creator'
            CHECK(user_type IN ('creator', 'end_user'))
        """)
        cursor.execute(
            f"CREATE INDEX IF NOT EXISTS "
            f"idx_{self.db.table_prefix}creator_users_type "
            f"ON {self.db.table_prefix}Creator_users(user_type)")

    def _migration_2(self, cursor):
        """Create rubrics table."""
        if self._table_exists(cursor, 'rubrics'):
            return
        logger.info("Creating rubrics table")
        cursor.execute(f"""
            CREATE TABLE {self.db.table_prefix}rubrics (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                rubric_id TEXT UNIQUE NOT NULL,
                organization_id INTEGER NOT NULL,
                owner_email TEXT NOT NULL,
                title TEXT NOT NULL,
                description TEXT,
                rubric_data JSON NOT NULL,
                is_public BOOLEAN DEFAULT FALSE,
                is_showcase BOOLEAN DEFAULT FALSE,
                parent_rubric_id TEXT,
                created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL,
                FOREIGN KEY (organization_id)
                    REFERENCES {self.db.table_prefix}organizations(id)
                    ON DELETE CASCADE,
                FOREIGN KEY (parent_rubric_id)
                    REFERENCES {self.db.table_prefix}rubrics(rubric_id)
                    ON DELETE SET NULL
            )
        """)
        cursor.execute(
            f"CREATE INDEX IF NOT EXISTS idx_{self.db.table_prefix}rubrics_owner "
            f"ON {self.db.table_prefix}rubrics(owner_email)")
        cursor.execute(
            f"CREATE INDEX IF NOT EXISTS idx_{self.db.table_prefix}rubrics_org "
            f"ON {self.db.table_prefix}rubrics(organization_id)")
        cursor.execute(
            f"CREATE INDEX IF NOT EXISTS idx_{self.db.table_prefix}rubrics_rubric_id "
            f"ON {self.db.table_prefix}rubrics(rubric_id)")
        cursor.execute(
            f"CREATE INDEX IF NOT EXISTS idx_{self.db.table_prefix}rubrics_public "
            f"ON {self.db.table_prefix}rubrics(is_public)")
        cursor.execute(
            f"CREATE INDEX IF NOT EXISTS idx_{self.db.table_prefix}rubrics_showcase "
            f"ON {self.db.table_prefix}rubrics(is_showcase)")

    def _migration_3(self, cursor):
        """Create prompt_templates table."""
        if self._table_exists(cursor, 'prompt_templates'):
            return
        logger.info("Creating prompt_templates table")
        cursor.execute(f"""
            CREATE TABLE {self.db.table_prefix}prompt_templates (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                organization_id INTEGER NOT NULL,
                owner_email TEXT NOT NULL,
                name TEXT NOT NULL,
                description TEXT,
                system_prompt TEXT,
                prompt_template TEXT,
                is_shared BOOLEAN DEFAULT FALSE,
                metadata JSON,
                created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL,
                FOREIGN KEY (organization_id)
                    REFERENCES {self.db.table_prefix}organizations(id)
                    ON DELETE CASCADE,
                FOREIGN KEY (owner_email)
                    REFERENCES {self.db.table_prefix}Creator_users(user_email)
                    ON DELETE CASCADE,
                UNIQUE(organization_id, owner_email, name)
            )
        """)
        cursor.execute(
            f"CREATE INDEX IF NOT EXISTS "
            f"idx_{self.db.table_prefix}prompt_templates_org_shared "
            f"ON {self.db.table_prefix}prompt_templates(organization_id, is_shared)")
        cursor.execute(
            f"CREATE INDEX IF NOT EXISTS "
            f"idx_{self.db.table_prefix}prompt_templates_owner "
            f"ON {self.db.table_prefix}prompt_templates(owner_email)")
        cursor.execute(
            f"CREATE INDEX IF NOT EXISTS "
            f"idx_{self.db.table_prefix}prompt_templates_name "
            f"ON {self.db.table_prefix}prompt_templates(name)")

    def _migration_4(self, cursor):
        """Add enabled column to Creator_users."""
        if self._column_exists(cursor, 'Creator_users', 'enabled'):
            return
        logger.info("Adding enabled column to Creator_users table")
        cursor.execute(f"""
            ALTER TABLE {self.db.table_prefix}Creator_users
            ADD COLUMN enabled BOOLEAN NOT NULL DEFAULT 1
        """)
        cursor.execute(
            f"CREATE INDEX IF NOT EXISTS "
            f"idx_{self.db.table_prefix}creator_users_enabled "
            f"ON {self.db.table_prefix}Creator_users(enabled)")

    def _migration_5(self, cursor):
        """Create kb_registry table."""
        if self._table_exists(cursor, 'kb_registry'):
            return
        logger.info("Creating kb_registry table")
        cursor.execute(f"""
            CREATE TABLE {self.db.table_prefix}kb_registry (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                kb_id TEXT NOT NULL UNIQUE,
                kb_name TEXT NOT NULL,
                owner_user_id INTEGER NOT NULL,
                organization_id INTEGER NOT NULL,
                is_shared BOOLEAN DEFAULT FALSE,
                metadata JSON,
                created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL,
                FOREIGN KEY (owner_user_id)
                    REFERENCES {self.db.table_prefix}Creator_users(id)
                    ON DELETE CASCADE,
                FOREIGN KEY (organization_id)
                    REFERENCES {self.db.table_prefix}organizations(id)
                    ON DELETE CASCADE
            )
        """)
        cursor.execute(
            f"CREATE INDEX IF NOT EXISTS "
            f"idx_{self.db.table_prefix}kb_registry_owner "
            f"ON {self.db.table_prefix}kb_registry(owner_user_id)")
        cursor.execute(
            f"CREATE INDEX IF NOT EXISTS "
            f"idx_{self.db.table_prefix}kb_registry_org_shared "
            f"ON {self.db.table_prefix}kb_registry(organization_id, is_shared)")
        cursor.execute(
            f"CREATE INDEX IF NOT EXISTS "
            f"idx_{self.db.table_prefix}kb_registry_kb_id "
            f"ON {self.db.table_prefix}kb_registry(kb_id)")

    def _migration_6(self, cursor):
        """Create bulk_import_logs table."""
        if self._table_exists(cursor, 'bulk_import_logs'):
            return
        logger.info("Creating bulk_import_logs table")
        cursor.execute(f"""
            CREATE TABLE {self.db.table_prefix}bulk_import_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                organization_id INTEGER NOT NULL,
                admin_user_id INTEGER,
                admin_email TEXT NOT NULL,
                operation_type TEXT NOT NULL
                    CHECK(operation_type IN
                        ('user_creation','user_activation','user_deactivation')),
                total_count INTEGER NOT NULL,
                success_count INTEGER NOT NULL,
                failure_count INTEGER NOT NULL,
                details JSON,
                created_at INTEGER NOT NULL,
                FOREIGN KEY (organization_id)
                    REFERENCES {self.db.table_prefix}organizations(id)
                    ON DELETE CASCADE,
                FOREIGN KEY (admin_user_id)
                    REFERENCES {self.db.table_prefix}Creator_users(id)
                    ON DELETE SET NULL
            )
        """)
        cursor.execute(
            f"CREATE INDEX IF NOT EXISTS "
            f"idx_{self.db.table_prefix}bulk_import_logs_org "
            f"ON {self.db.table_prefix}bulk_import_logs(organization_id)")
        cursor.execute(
            f"CREATE INDEX IF NOT EXISTS "
            f"idx_{self.db.table_prefix}bulk_import_logs_admin "
            f"ON {self.db.table_prefix}bulk_import_logs(admin_user_id)")
        cursor.execute(
            f"CREATE INDEX IF NOT EXISTS "
            f"idx_{self.db.table_prefix}bulk_import_logs_created "
            f"ON {self.db.table_prefix}bulk_import_logs(created_at)")
        cursor.execute(
            f"CREATE INDEX IF NOT EXISTS "
            f"idx_{self.db.table_prefix}bulk_import_logs_type "
            f"ON {self.db.table_prefix}bulk_import_logs(operation_type)")

    def _migration_7(self, cursor):
        """Create assistant_shares table."""
        if self._table_exists(cursor, 'assistant_shares'):
            return
        logger.info("Creating assistant_shares table")
        cursor.execute(f"""
            CREATE TABLE IF NOT EXISTS {self.db.table_prefix}assistant_shares (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                assistant_id INTEGER NOT NULL,
                shared_with_user_id INTEGER NOT NULL,
                shared_by_user_id INTEGER NOT NULL,
                shared_at INTEGER NOT NULL,
                FOREIGN KEY (assistant_id)
                    REFERENCES {self.db.table_prefix}assistants(id)
                    ON DELETE CASCADE,
                FOREIGN KEY (shared_with_user_id)
                    REFERENCES {self.db.table_prefix}Creator_users(id)
                    ON DELETE CASCADE,
                FOREIGN KEY (shared_by_user_id)
                    REFERENCES {self.db.table_prefix}Creator_users(id)
                    ON DELETE CASCADE,
                UNIQUE(assistant_id, shared_with_user_id)
            )
        """)
        cursor.execute(
            f"CREATE INDEX IF NOT EXISTS "
            f"idx_{self.db.table_prefix}assistant_shares_assistant "
            f"ON {self.db.table_prefix}assistant_shares(assistant_id)")
        cursor.execute(
            f"CREATE INDEX IF NOT EXISTS "
            f"idx_{self.db.table_prefix}assistant_shares_shared_with "
            f"ON {self.db.table_prefix}assistant_shares(shared_with_user_id)")

    def _migration_8(self, cursor):
        """Create lamb_chats table for internal chat persistence."""
        if self._table_exists(cursor, 'lamb_chats'):
            return
        logger.info("Creating lamb_chats table for internal chat persistence")
        cursor.execute(f"""
            CREATE TABLE {self.db.table_prefix}lamb_chats (
                id TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                assistant_id INTEGER NOT NULL,
                title TEXT NOT NULL DEFAULT 'New Chat',
                created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL,
                chat JSON NOT NULL DEFAULT '{{"history": {{"messages": {{}}}}}}',
                archived INTEGER DEFAULT 0,
                FOREIGN KEY (user_id)
                    REFERENCES {self.db.table_prefix}Creator_users(id)
                    ON DELETE CASCADE,
                FOREIGN KEY (assistant_id)
                    REFERENCES {self.db.table_prefix}assistants(id)
                    ON DELETE CASCADE
            )
        """)
        cursor.execute(
            f"CREATE INDEX IF NOT EXISTS "
            f"idx_{self.db.table_prefix}lamb_chats_user "
            f"ON {self.db.table_prefix}lamb_chats(user_id)")
        cursor.execute(
            f"CREATE INDEX IF NOT EXISTS "
            f"idx_{self.db.table_prefix}lamb_chats_assistant "
            f"ON {self.db.table_prefix}lamb_chats(assistant_id)")
        cursor.execute(
            f"CREATE INDEX IF NOT EXISTS "
            f"idx_{self.db.table_prefix}lamb_chats_user_assistant "
            f"ON {self.db.table_prefix}lamb_chats(user_id, assistant_id)")
        cursor.execute(
            f"CREATE INDEX IF NOT EXISTS "
            f"idx_{self.db.table_prefix}lamb_chats_updated "
            f"ON {self.db.table_prefix}lamb_chats(updated_at)")
        cursor.execute(
            f"CREATE INDEX IF NOT EXISTS "
            f"idx_{self.db.table_prefix}lamb_chats_archived "
            f"ON {self.db.table_prefix}lamb_chats(archived)")

    def _migration_9(self, cursor):
        """Add LTI creator user fields (lti_user_id, auth_provider) to Creator_users."""
        tp = self.db.table_prefix
        if not self._column_exists(cursor, 'Creator_users', 'lti_user_id'):
            logger.info("Adding lti_user_id column to Creator_users table")
            cursor.execute(
                f"ALTER TABLE {tp}Creator_users ADD COLUMN lti_user_id TEXT")

        if not self._column_exists(cursor, 'Creator_users', 'auth_provider'):
            logger.info("Adding auth_provider column to Creator_users table")
            cursor.execute(
                f"ALTER TABLE {tp}Creator_users "
                f"ADD COLUMN auth_provider TEXT NOT NULL DEFAULT 'password'")

        cursor.execute(f"""
            CREATE UNIQUE INDEX IF NOT EXISTS
            idx_{tp}creator_users_org_lti
            ON {tp}Creator_users(organization_id, lti_user_id)
            WHERE lti_user_id IS NOT NULL
        """)
        cursor.execute(f"""
            CREATE INDEX IF NOT EXISTS
            idx_{tp}creator_users_lti_user_id
            ON {tp}Creator_users(lti_user_id)
            WHERE lti_user_id IS NOT NULL
        """)

    def _migration_10(self, cursor):
        """Create lti_creator_keys table for org LTI consumer keys."""
        if self._table_exists(cursor, 'lti_creator_keys'):
            return
        logger.info("Creating lti_creator_keys table")
        cursor.execute(f"""
            CREATE TABLE {self.db.table_prefix}lti_creator_keys (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                organization_id INTEGER NOT NULL UNIQUE,
                oauth_consumer_key TEXT NOT NULL UNIQUE,
                oauth_consumer_secret TEXT NOT NULL,
                enabled BOOLEAN DEFAULT TRUE,
                created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL,
                FOREIGN KEY (organization_id)
                    REFERENCES {self.db.table_prefix}organizations(id)
                    ON DELETE CASCADE
            )
        """)
        cursor.execute(
            f"CREATE UNIQUE INDEX IF NOT EXISTS "
            f"idx_{self.db.table_prefix}lti_creator_keys_consumer_key "
            f"ON {self.db.table_prefix}lti_creator_keys(oauth_consumer_key)")
        cursor.execute(
            f"CREATE INDEX IF NOT EXISTS "
            f"idx_{self.db.table_prefix}lti_creator_keys_org "
            f"ON {self.db.table_prefix}lti_creator_keys(organization_id)")

    def _migration_11(self, cursor):
        """Create lti_global_config table (singleton for global LTI key/secret)."""
        if self._table_exists(cursor, 'lti_global_config'):
            return
        logger.info("Creating lti_global_config table")
        cursor.execute(f"""
            CREATE TABLE {self.db.table_prefix}lti_global_config (
                id INTEGER PRIMARY KEY DEFAULT 1 CHECK (id = 1),
                oauth_consumer_key TEXT NOT NULL,
                oauth_consumer_secret TEXT NOT NULL,
                updated_at INTEGER NOT NULL,
                updated_by TEXT
            )
        """)

    def _migration_12(self, cursor):
        """Create lti_activities table."""
        if self._table_exists(cursor, 'lti_activities'):
            return
        logger.info("Creating lti_activities table")
        cursor.execute(f"""
            CREATE TABLE {self.db.table_prefix}lti_activities (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                resource_link_id TEXT NOT NULL UNIQUE,
                organization_id INTEGER NOT NULL,
                context_id TEXT,
                context_title TEXT,
                activity_name TEXT,
                owi_group_id TEXT NOT NULL,
                owi_group_name TEXT NOT NULL,
                owner_email TEXT NOT NULL,
                owner_name TEXT,
                configured_by_email TEXT NOT NULL,
                configured_by_name TEXT,
                chat_visibility_enabled INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'active',
                created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL,
                FOREIGN KEY (organization_id)
                    REFERENCES {self.db.table_prefix}organizations(id)
            )
        """)
        cursor.execute(
            f"CREATE UNIQUE INDEX IF NOT EXISTS "
            f"idx_{self.db.table_prefix}lti_activities_resource_link "
            f"ON {self.db.table_prefix}lti_activities(resource_link_id)")
        cursor.execute(
            f"CREATE INDEX IF NOT EXISTS "
            f"idx_{self.db.table_prefix}lti_activities_org "
            f"ON {self.db.table_prefix}lti_activities(organization_id)")

    def _migration_13(self, cursor):
        """Add owner_email, owner_name, chat_visibility_enabled to lti_activities
        (for databases where the table was created before these columns existed)."""
        tp = self.db.table_prefix
        if not self._table_exists(cursor, 'lti_activities'):
            return
        existing_cols = set()
        cursor.execute(f"PRAGMA table_info({tp}lti_activities)")
        existing_cols = {row[1] for row in cursor.fetchall()}

        if 'owner_email' in existing_cols:
            return  # Already migrated
        logger.info(
            "Migrating lti_activities: adding owner_email, owner_name, "
            "chat_visibility_enabled")
        cursor.execute(
            f"ALTER TABLE {tp}lti_activities "
            f"ADD COLUMN owner_email TEXT NOT NULL DEFAULT ''")
        cursor.execute(
            f"ALTER TABLE {tp}lti_activities "
            f"ADD COLUMN owner_name TEXT")
        cursor.execute(
            f"ALTER TABLE {tp}lti_activities "
            f"ADD COLUMN chat_visibility_enabled INTEGER NOT NULL DEFAULT 0")
        # Backfill owner_email from configured_by_email
        cursor.execute(
            f"UPDATE {tp}lti_activities "
            f"SET owner_email = configured_by_email, owner_name = configured_by_name "
            f"WHERE owner_email = ''")

    def _migration_14(self, cursor):
        """Create lti_activity_assistants junction table."""
        if self._table_exists(cursor, 'lti_activity_assistants'):
            return
        logger.info("Creating lti_activity_assistants table")
        cursor.execute(f"""
            CREATE TABLE {self.db.table_prefix}lti_activity_assistants (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                activity_id INTEGER NOT NULL,
                assistant_id INTEGER NOT NULL,
                added_at INTEGER NOT NULL,
                FOREIGN KEY (activity_id)
                    REFERENCES {self.db.table_prefix}lti_activities(id)
                    ON DELETE CASCADE,
                FOREIGN KEY (assistant_id)
                    REFERENCES {self.db.table_prefix}assistants(id)
                    ON DELETE CASCADE,
                UNIQUE(activity_id, assistant_id)
            )
        """)
        cursor.execute(
            f"CREATE INDEX IF NOT EXISTS "
            f"idx_{self.db.table_prefix}lti_activity_assistants_activity "
            f"ON {self.db.table_prefix}lti_activity_assistants(activity_id)")

    def _migration_15(self, cursor):
        """Create lti_activity_users table."""
        if self._table_exists(cursor, 'lti_activity_users'):
            return
        logger.info("Creating lti_activity_users table")
        cursor.execute(f"""
            CREATE TABLE {self.db.table_prefix}lti_activity_users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                activity_id INTEGER NOT NULL,
                user_email TEXT NOT NULL,
                user_name TEXT NOT NULL DEFAULT '',
                user_display_name TEXT NOT NULL DEFAULT '',
                lms_user_id TEXT,
                owi_user_id TEXT,
                consent_given_at INTEGER,
                last_access_at INTEGER,
                access_count INTEGER NOT NULL DEFAULT 0,
                created_at INTEGER NOT NULL,
                FOREIGN KEY (activity_id)
                    REFERENCES {self.db.table_prefix}lti_activities(id)
                    ON DELETE CASCADE,
                UNIQUE(user_email, activity_id)
            )
        """)

    def _migration_16(self, cursor):
        """Add dashboard columns (owi_user_id, consent_given_at, last_access_at,
        access_count) to lti_activity_users for pre-existing tables."""
        tp = self.db.table_prefix
        if not self._table_exists(cursor, 'lti_activity_users'):
            return
        if self._column_exists(cursor, 'lti_activity_users', 'owi_user_id'):
            return
        logger.info(
            "Migrating lti_activity_users: adding owi_user_id, "
            "consent_given_at, last_access_at, access_count")
        cursor.execute(
            f"ALTER TABLE {tp}lti_activity_users ADD COLUMN owi_user_id TEXT")
        cursor.execute(
            f"ALTER TABLE {tp}lti_activity_users "
            f"ADD COLUMN consent_given_at INTEGER")
        cursor.execute(
            f"ALTER TABLE {tp}lti_activity_users "
            f"ADD COLUMN last_access_at INTEGER")
        cursor.execute(
            f"ALTER TABLE {tp}lti_activity_users "
            f"ADD COLUMN access_count INTEGER NOT NULL DEFAULT 0")

    def _migration_17(self, cursor):
        """Create lti_identity_links table."""
        if self._table_exists(cursor, 'lti_identity_links'):
            return
        logger.info("Creating lti_identity_links table")
        cursor.execute(f"""
            CREATE TABLE {self.db.table_prefix}lti_identity_links (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                lms_user_id TEXT NOT NULL,
                lms_email TEXT,
                creator_user_id INTEGER NOT NULL,
                linked_at INTEGER NOT NULL,
                FOREIGN KEY (creator_user_id)
                    REFERENCES {self.db.table_prefix}Creator_users(id)
                    ON DELETE CASCADE
            )
        """)
        cursor.execute(
            f"CREATE INDEX IF NOT EXISTS "
            f"idx_{self.db.table_prefix}lti_identity_lms_user "
            f"ON {self.db.table_prefix}lti_identity_links(lms_user_id)")
        cursor.execute(
            f"CREATE INDEX IF NOT EXISTS "
            f"idx_{self.db.table_prefix}lti_identity_lms_email "
            f"ON {self.db.table_prefix}lti_identity_links(lms_email)")

    def _migration_18(self, cursor):
        """Add password_hash and role columns to Creator_users."""
        tp = self.db.table_prefix
        if not self._column_exists(cursor, 'Creator_users', 'password_hash'):
            logger.info("Adding password_hash column to Creator_users")
            cursor.execute(
                f"ALTER TABLE {tp}Creator_users ADD COLUMN password_hash TEXT")

        if not self._column_exists(cursor, 'Creator_users', 'role'):
            logger.info("Adding role column to Creator_users")
            cursor.execute(
                f"ALTER TABLE {tp}Creator_users "
                f"ADD COLUMN role TEXT NOT NULL DEFAULT 'user'")

    def _migration_19(self, cursor):
        """Copy password hashes and roles from OWI database to Creator_users.

        Historical migration identity retained. Legacy credential reconciliation is offline.
        """

    def _migration_20(self, cursor):
        """Add model_name + provider columns to usage_logs, create model_pricing
        table with seed data, and add assistant index on usage_logs."""
        tp = self.db.table_prefix

        if not self._column_exists(cursor, 'usage_logs', 'model_name'):
            logger.info("Adding model_name column to usage_logs")
            cursor.execute(
                f"ALTER TABLE {tp}usage_logs ADD COLUMN model_name TEXT")

        if not self._column_exists(cursor, 'usage_logs', 'provider'):
            logger.info("Adding provider column to usage_logs")
            cursor.execute(
                f"ALTER TABLE {tp}usage_logs ADD COLUMN provider TEXT")

        cursor.execute(f"""
            CREATE INDEX IF NOT EXISTS idx_{tp}usage_logs_assistant
            ON {tp}usage_logs(assistant_id)
        """)

        if self._table_exists(cursor, 'model_pricing'):
            return

        logger.info("Creating model_pricing table")
        cursor.execute(f"""
            CREATE TABLE {tp}model_pricing (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                provider      TEXT NOT NULL,
                model_name    TEXT NOT NULL,
                input_per_1m  REAL NOT NULL DEFAULT 0,
                output_per_1m REAL NOT NULL DEFAULT 0,
                notes         TEXT,
                updated_at    INTEGER NOT NULL,
                UNIQUE(provider, model_name)
            )
        """)
        now = int(time.time())
        seed_rows = [
            ("openai", "gpt-4.1",                      2.00,  8.00),
            ("openai", "gpt-4.1-mini",                 0.40,  1.60),
            ("openai", "gpt-4.1-nano",                 0.10,  0.40),
            ("openai", "gpt-4o",                       2.50, 10.00),
            ("openai", "gpt-4o-mini",                  0.15,  0.60),
            ("openai", "gpt-4-turbo",                 10.00, 30.00),
            ("openai", "gpt-4",                       30.00, 60.00),
            ("openai", "o3-mini",                      1.10,  4.40),
            ("anthropic", "claude-3-5-sonnet-20241022", 3.00, 15.00),
            ("anthropic", "claude-3-5-haiku-20241022",  0.80,  4.00),
        ]
        cursor.executemany(
            f"INSERT OR IGNORE INTO {tp}model_pricing "
            f"(provider, model_name, input_per_1m, output_per_1m, updated_at) "
            f"VALUES (?, ?, ?, ?, ?)",
            [(p, m, i, o, now) for p, m, i, o in seed_rows]
        )

    def _migration_21(self, cursor):
        """Create assistant_usage_totals and assistant_quota_alerts tables,
        and backfill usage totals from existing usage_logs.

        NOTE: The backfill is an expensive aggregation query. The schema_version
        table ensures it only runs once.
        """
        tp = self.db.table_prefix

        logger.info("Creating assistant_usage_totals table if not exists")
        cursor.execute(f"""
            CREATE TABLE IF NOT EXISTS {tp}assistant_usage_totals (
                assistant_id INTEGER PRIMARY KEY,
                prompt_tokens_total INTEGER DEFAULT 0,
                completion_tokens_total INTEGER DEFAULT 0,
                total_tokens_total INTEGER DEFAULT 0,
                cost_usd_total REAL DEFAULT 0.0,
                updated_at INTEGER NOT NULL,
                FOREIGN KEY (assistant_id)
                    REFERENCES {tp}assistants(id) ON DELETE CASCADE
            )
        """)

        logger.info("Creating assistant_quota_alerts table if not exists")
        cursor.execute(f"""
            CREATE TABLE IF NOT EXISTS {tp}assistant_quota_alerts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                assistant_id INTEGER UNIQUE NOT NULL,
                quota_limit_usd REAL,
                thresholds_config JSON,
                current_alert_level INTEGER DEFAULT 0,
                is_blocked BOOLEAN DEFAULT 0,
                updated_at INTEGER NOT NULL,
                FOREIGN KEY (assistant_id)
                    REFERENCES {tp}assistants(id) ON DELETE CASCADE
            )
        """)

        logger.info(
            "Backfilling assistant_usage_totals from usage_logs")
        cursor.execute(f"""
            INSERT INTO {tp}assistant_usage_totals (
                assistant_id,
                prompt_tokens_total,
                completion_tokens_total,
                total_tokens_total,
                cost_usd_total,
                updated_at
            )
            SELECT
                a.id AS assistant_id,
                COALESCE(SUM(
                    json_extract(ul.usage_data, '$.prompt_tokens')), 0
                ) AS prompt_tokens_total,
                COALESCE(SUM(
                    json_extract(ul.usage_data, '$.completion_tokens')), 0
                ) AS completion_tokens_total,
                COALESCE(SUM(
                    json_extract(ul.usage_data, '$.total_tokens')), 0
                ) AS total_tokens_total,
                COALESCE(SUM(
                    COALESCE(
                        json_extract(ul.usage_data, '$.prompt_tokens'), 0
                    ) * COALESCE(mp.input_per_1m, 0) / 1000000.0
                    +
                    COALESCE(
                        json_extract(ul.usage_data, '$.completion_tokens'), 0
                    ) * COALESCE(mp.output_per_1m, 0) / 1000000.0
                ), 0.0) AS cost_usd_total,
                strftime('%s', 'now') AS updated_at
            FROM {tp}assistants a
            JOIN {tp}usage_logs ul ON ul.assistant_id = a.id
            LEFT JOIN {tp}model_pricing mp
                ON ul.model_name = mp.model_name
                AND ul.provider = mp.provider
            GROUP BY a.id
            ON CONFLICT(assistant_id) DO UPDATE SET
                prompt_tokens_total = excluded.prompt_tokens_total,
                completion_tokens_total = excluded.completion_tokens_total,
                total_tokens_total = excluded.total_tokens_total,
                cost_usd_total = excluded.cost_usd_total,
                updated_at = excluded.updated_at
        """)

    def _migration_22(self, cursor):
        """Create aac_sessions table."""
        if self._table_exists(cursor, 'aac_sessions'):
            return
        logger.info("Creating aac_sessions table")
        cursor.execute(f"""
            CREATE TABLE {self.db.table_prefix}aac_sessions (
                id TEXT PRIMARY KEY,
                assistant_id INTEGER,
                user_email TEXT NOT NULL,
                organization_id INTEGER NOT NULL,
                status TEXT DEFAULT 'active',
                conversation TEXT DEFAULT '[]',
                created_at TIMESTAMP,
                updated_at TIMESTAMP
            )
        """)
        cursor.execute(
            f"CREATE INDEX IF NOT EXISTS "
            f"idx_{self.db.table_prefix}aac_sessions_user "
            f"ON {self.db.table_prefix}aac_sessions(user_email)")

    def _migration_23(self, cursor):
        """Add title column to aac_sessions."""
        tp = self.db.table_prefix
        if not self._table_exists(cursor, 'aac_sessions'):
            return
        if self._column_exists(cursor, 'aac_sessions', 'title'):
            return
        logger.info("Adding title column to aac_sessions")
        cursor.execute(
            f"ALTER TABLE {tp}aac_sessions "
            f"ADD COLUMN title TEXT DEFAULT ''")

    def _migration_24(self, cursor):
        """Create assistant test scenario, run, and evaluation tables."""
        tp = self.db.table_prefix
        if self._table_exists(cursor, 'assistant_test_scenarios'):
            return
        logger.info(
            "Creating test scenarios, runs, and evaluations tables")

        cursor.execute(f"""
            CREATE TABLE {tp}assistant_test_scenarios (
                id TEXT PRIMARY KEY,
                assistant_id INTEGER NOT NULL,
                title TEXT NOT NULL,
                description TEXT DEFAULT '',
                scenario_type TEXT DEFAULT 'single_turn',
                messages TEXT NOT NULL,
                expected_behavior TEXT DEFAULT '',
                tags TEXT DEFAULT '[]',
                created_by TEXT NOT NULL,
                created_at TIMESTAMP,
                updated_at TIMESTAMP
            )
        """)
        cursor.execute(
            f"CREATE INDEX IF NOT EXISTS "
            f"idx_{tp}test_scenarios_assistant "
            f"ON {tp}assistant_test_scenarios(assistant_id)")

        cursor.execute(f"""
            CREATE TABLE {tp}assistant_test_runs (
                id TEXT PRIMARY KEY,
                assistant_id INTEGER NOT NULL,
                scenario_id TEXT,
                input_messages TEXT NOT NULL,
                output TEXT NOT NULL,
                token_usage TEXT,
                assistant_snapshot TEXT,
                model_used TEXT,
                elapsed_ms REAL,
                created_at TIMESTAMP
            )
        """)
        cursor.execute(
            f"CREATE INDEX IF NOT EXISTS "
            f"idx_{tp}test_runs_assistant "
            f"ON {tp}assistant_test_runs(assistant_id)")

        cursor.execute(f"""
            CREATE TABLE {tp}assistant_test_evaluations (
                id TEXT PRIMARY KEY,
                test_run_id TEXT NOT NULL,
                evaluator TEXT NOT NULL,
                verdict TEXT,
                notes TEXT DEFAULT '',
                dimensions TEXT,
                confirmed_by_user BOOLEAN,
                created_at TIMESTAMP
            )
        """)
        cursor.execute(
            f"CREATE INDEX IF NOT EXISTS "
            f"idx_{tp}test_evals_run "
            f"ON {tp}assistant_test_evaluations(test_run_id)")

    def _migration_25(self, cursor):
        """Create library tables (libraries, library_items) and audit_log."""
        tp = self.db.table_prefix

        logger.info("Creating library tables if not exist")

        cursor.execute(f"""
            CREATE TABLE IF NOT EXISTS {tp}libraries (
                id TEXT PRIMARY KEY,
                organization_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                description TEXT,
                owner_user_id INTEGER NOT NULL,
                is_shared INTEGER DEFAULT 0,
                import_config TEXT,
                status TEXT DEFAULT 'active',
                created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL,
                FOREIGN KEY (organization_id)
                    REFERENCES {tp}organizations(id) ON DELETE CASCADE,
                FOREIGN KEY (owner_user_id)
                    REFERENCES {tp}Creator_users(id),
                UNIQUE(organization_id, name)
            )
        """)
        cursor.execute(
            f"CREATE INDEX IF NOT EXISTS "
            f"idx_{tp}libraries_owner "
            f"ON {tp}libraries(owner_user_id)")
        cursor.execute(
            f"CREATE INDEX IF NOT EXISTS "
            f"idx_{tp}libraries_org_shared "
            f"ON {tp}libraries(organization_id, is_shared)")

        cursor.execute(f"""
            CREATE TABLE IF NOT EXISTS {tp}library_items (
                id TEXT PRIMARY KEY,
                library_id TEXT NOT NULL,
                organization_id INTEGER NOT NULL,
                title TEXT NOT NULL,
                source_type TEXT NOT NULL,
                original_filename TEXT,
                content_type TEXT,
                file_size INTEGER,
                source_url TEXT,
                import_plugin TEXT NOT NULL,
                import_params TEXT,
                status TEXT NOT NULL DEFAULT 'pending',
                uploader_user_id INTEGER NOT NULL,
                metadata TEXT,
                created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL,
                FOREIGN KEY (library_id)
                    REFERENCES {tp}libraries(id) ON DELETE CASCADE,
                FOREIGN KEY (organization_id)
                    REFERENCES {tp}organizations(id) ON DELETE CASCADE,
                FOREIGN KEY (uploader_user_id)
                    REFERENCES {tp}Creator_users(id)
            )
        """)
        cursor.execute(
            f"CREATE INDEX IF NOT EXISTS "
            f"idx_{tp}library_items_library "
            f"ON {tp}library_items(library_id)")
        cursor.execute(
            f"CREATE INDEX IF NOT EXISTS "
            f"idx_{tp}library_items_org "
            f"ON {tp}library_items(organization_id)")
        cursor.execute(
            f"CREATE INDEX IF NOT EXISTS "
            f"idx_{tp}library_items_status "
            f"ON {tp}library_items(status)")

        cursor.execute(f"""
            CREATE TABLE IF NOT EXISTS {tp}audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                organization_id INTEGER NOT NULL,
                actor_user_id INTEGER NOT NULL,
                action TEXT NOT NULL,
                target_type TEXT NOT NULL,
                target_id TEXT NOT NULL,
                details TEXT,
                created_at INTEGER NOT NULL,
                FOREIGN KEY (organization_id)
                    REFERENCES {tp}organizations(id),
                FOREIGN KEY (actor_user_id)
                    REFERENCES {tp}Creator_users(id)
            )
        """)
        cursor.execute(
            f"CREATE INDEX IF NOT EXISTS "
            f"idx_{tp}audit_log_org_date "
            f"ON {tp}audit_log(organization_id, created_at)")

    def _migration_26(self, cursor):
        """Create api_keys table (per-creator keys for the OpenAI-compatible
        facade). Stores only the SHA-256 hash of each key."""
        if self._table_exists(cursor, 'api_keys'):
            return
        tp = self.db.table_prefix
        logger.info("Creating api_keys table")
        cursor.execute(f"""
            CREATE TABLE {tp}api_keys (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                key_hash TEXT NOT NULL UNIQUE,
                key_prefix TEXT NOT NULL,
                creator_user_id INTEGER NOT NULL,
                organization_id INTEGER NOT NULL,
                label TEXT,
                status TEXT NOT NULL DEFAULT 'active'
                    CHECK(status IN ('active', 'revoked')),
                created_at INTEGER NOT NULL,
                last_used_at INTEGER,
                expires_at INTEGER,
                FOREIGN KEY (creator_user_id)
                    REFERENCES {tp}Creator_users(id) ON DELETE CASCADE,
                FOREIGN KEY (organization_id)
                    REFERENCES {tp}organizations(id) ON DELETE CASCADE
            )
        """)
        cursor.execute(
            f"CREATE UNIQUE INDEX IF NOT EXISTS idx_{tp}api_keys_hash "
            f"ON {tp}api_keys(key_hash)")
        cursor.execute(
            f"CREATE INDEX IF NOT EXISTS idx_{tp}api_keys_user "
            f"ON {tp}api_keys(creator_user_id)")

    def _migration_28(self, cursor):
        """Add activity_type, setup_config, lis_outcome_service_url to lti_activities
        for databases created before the file-eval module."""
        tp = self.db.table_prefix
        if not self._table_exists(cursor, 'lti_activities'):
            return
        if not self._column_exists(cursor, 'lti_activities', 'activity_type'):
            logger.info("Migrating lti_activities: adding activity_type")
            cursor.execute(
                f"ALTER TABLE {tp}lti_activities "
                f"ADD COLUMN activity_type TEXT NOT NULL DEFAULT 'chat'")
        if not self._column_exists(cursor, 'lti_activities', 'setup_config'):
            logger.info("Migrating lti_activities: adding setup_config")
            cursor.execute(
                f"ALTER TABLE {tp}lti_activities "
                f"ADD COLUMN setup_config TEXT DEFAULT '{{}}'")
        if not self._column_exists(cursor, 'lti_activities', 'lis_outcome_service_url'):
            logger.info("Migrating lti_activities: adding lis_outcome_service_url")
            cursor.execute(
                f"ALTER TABLE {tp}lti_activities "
                f"ADD COLUMN lis_outcome_service_url TEXT")

    def _migration_31(self, cursor):
        """Add the role flag required by LTI activity-user registration (#468)."""
        # lamb-0.8: guard for a database without the table (as alpha's 28 does); same docstring.
        if not self._table_exists(cursor, 'lti_activity_users'):
            return
        if self._column_exists(cursor, 'lti_activity_users', 'is_instructor'):
            return
        cursor.execute(f"""
            ALTER TABLE {self.db.table_prefix}lti_activity_users
            ADD COLUMN is_instructor INTEGER NOT NULL DEFAULT 0
        """)

    def _migration_32(self, cursor):
        """Create account_takeovers table (administrators acting as a creator, #523)."""
        if self._table_exists(cursor, 'account_takeovers'):
            return
        tp = self.db.table_prefix
        cursor.execute(f"""
            CREATE TABLE {tp}account_takeovers (
                id TEXT PRIMARY KEY,
                organization_id INTEGER NOT NULL,
                actor_user_id INTEGER NOT NULL,
                target_user_id INTEGER NOT NULL,
                started_at INTEGER NOT NULL,
                expires_at INTEGER NOT NULL,
                ended_at INTEGER,
                end_reason TEXT,
                acknowledged_at INTEGER,
                FOREIGN KEY (actor_user_id) REFERENCES {tp}Creator_users(id) ON DELETE CASCADE,
                FOREIGN KEY (target_user_id) REFERENCES {tp}Creator_users(id) ON DELETE CASCADE
            )
        """)
        cursor.execute(
            f"CREATE INDEX IF NOT EXISTS idx_{tp}account_takeovers_target "
            f"ON {tp}account_takeovers(target_user_id, acknowledged_at)")

    def _migration_33(self, cursor):
        """Create token-dealer tables: LLM-access activities, student keys, proxy sync state (#536, #541)."""
        tp = self.db.table_prefix
        if not self._table_exists(cursor, 'token_dealer_activities'):
            # One LTI resource link of type "LLM access". Its own table, so lti_activities is untouched
            # (the 1.0-alpha line types activities in migration 28; the two meet when forward-ported).
            cursor.execute(f"""
                CREATE TABLE {tp}token_dealer_activities (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    resource_link_id TEXT NOT NULL UNIQUE,
                    organization_id INTEGER NOT NULL,
                    context_id TEXT,
                    context_title TEXT,
                    activity_name TEXT,
                    owner_email TEXT NOT NULL,
                    owner_name TEXT,
                    models_json TEXT NOT NULL DEFAULT '[]',
                    pool_tokens INTEGER,
                    slot_tokens INTEGER,
                    total_tokens INTEGER,
                    schedule_json TEXT NOT NULL DEFAULT '{{}}',
                    override TEXT NOT NULL DEFAULT 'auto' CHECK(override IN ('auto', 'open', 'closed')),
                    status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active', 'archived')),
                    proxy_team_id TEXT UNIQUE,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL,
                    FOREIGN KEY (organization_id) REFERENCES {tp}organizations(id) ON DELETE CASCADE
                )
            """)
            cursor.execute(f"CREATE INDEX IF NOT EXISTS idx_{tp}token_dealer_activities_owner "
                           f"ON {tp}token_dealer_activities(organization_id, owner_email)")
        if not self._table_exists(cursor, 'token_dealer_keys'):
            # One key per (LTI user, activity). The secret is never stored; proxy_token is the proxy's
            # hash of it, which spend logs carry, so usage is attributed through this table.
            cursor.execute(f"""
                CREATE TABLE {tp}token_dealer_keys (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    activity_id INTEGER NOT NULL,
                    organization_id INTEGER NOT NULL,
                    lms_user_id TEXT NOT NULL,
                    user_ref TEXT NOT NULL,
                    user_email TEXT,
                    user_name TEXT,
                    key_prefix TEXT NOT NULL,
                    proxy_token TEXT NOT NULL UNIQUE,
                    status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active', 'blocked', 'revoked')),
                    status_reason TEXT,
                    created_at INTEGER NOT NULL,
                    expires_at INTEGER,
                    revoked_at INTEGER,
                    notice_version TEXT,
                    notice_accepted_at INTEGER,
                    FOREIGN KEY (activity_id) REFERENCES {tp}token_dealer_activities(id) ON DELETE CASCADE
                )
            """)
            cursor.execute(f"CREATE UNIQUE INDEX IF NOT EXISTS idx_{tp}token_dealer_keys_current "
                           f"ON {tp}token_dealer_keys(activity_id, lms_user_id) WHERE status != 'revoked'")
        if not self._table_exists(cursor, 'token_dealer_sync_state'):
            # What the proxy was last told about each object ("key:<id>"), and the last failure.
            cursor.execute(f"""
                CREATE TABLE {tp}token_dealer_sync_state (
                    object TEXT PRIMARY KEY,
                    desired TEXT,
                    applied TEXT,
                    applied_at INTEGER,
                    last_error TEXT,
                    last_error_at INTEGER
                )
            """)

    def _migration_34(self, cursor):
        """Add unified LTI 1.3 registrations, launch transactions and scoped identities (#551)."""
        from lamb.lti13.store import migrate
        migrate(cursor, self.db.table_prefix)

    def _migration_35(self, cursor):
        """Persist conversation-start system prompt filters (#553)."""
        from lamb.completions.conversation_state import migrate
        migrate(cursor, self.db.table_prefix)

    def _migration_36(self, cursor):
        """Creator codes for LTI instructor onboarding (#562)."""
        from lamb.lti_onboarding import migrate
        migrate(cursor, self.db.table_prefix)

    def _migration_37(self, cursor):
        """Persist activity LMS context and verified Creator instructor access (#565)."""
        from lamb.activity_access import migrate
        migrate(cursor, self.db.table_prefix)

    def _migration_38(self, cursor):
        """One installation for LTI 1.1 and LTI 1.3: registration installations and learner grade services (#579)."""
        from lamb.lti13.store import migrate_installations
        migrate_installations(cursor, self.db.table_prefix)


    def _migration_40(self, cursor):
        """Failed password sign-ins, counted per account address (review of 13 December 2026)."""
        from lamb.login_limit import migrate
        migrate(cursor, self.db.table_prefix)

    def _migration_41(self, cursor):
        """Native activity chats and restartable offline import receipts (#640)."""
        from lamb.native_chat import migrate
        migrate(cursor, self.db.table_prefix)
        self._add_identify_chat_originator(cursor)
        p = self.db.table_prefix
        cursor.execute(f"""CREATE VIEW IF NOT EXISTS {p}activity_chat_reports AS
            SELECT c.id,c.title,c.chat,c.created_at,c.updated_at,refs.assistant_id,
                   u.id AS user_id,u.activity_id,
                   CASE WHEN a.identify_chat_originator=1 THEN u.user_display_name END AS display_name
            FROM {p}student_chats c JOIN (SELECT id AS chat_id,assistant_id FROM {p}student_chats
                UNION SELECT chat_id,assistant_id FROM {p}student_chat_assistants) refs ON refs.chat_id=c.id
            JOIN {p}lti_activity_users u ON u.id=c.activity_user_id JOIN {p}lti_activities a ON a.id=u.activity_id""")

    def _add_identify_chat_originator(self, cursor):
        """Whether an activity shows its teachers who wrote each conversation.

        Before 0.9 an activity whose teachers could read
        its transcripts (chat_visibility_enabled) showed each student's name as the LMS sent it,
        and its students were told so: it keeps showing names. Every other existing activity
        showed its teachers nothing; migration 45 lets them read it, without names. A new
        activity is confidential unless the teacher chooses otherwise. Runs once, when the
        column is added, so a teacher's later choice is never overwritten."""
        if self._column_exists(cursor, 'lti_activities', 'identify_chat_originator'):
            return
        p = self.db.table_prefix
        cursor.execute(f"ALTER TABLE {p}lti_activities "
                       "ADD COLUMN identify_chat_originator INTEGER NOT NULL DEFAULT 0")
        if not self._column_exists(cursor, 'lti_activities', 'chat_visibility_enabled'):
            return   # no activity of this store ever showed its teachers names: nothing to carry over
        chat_only = (" AND COALESCE(activity_type, 'chat') = 'chat'"
                     if self._column_exists(cursor, 'lti_activities', 'activity_type') else "")
        cursor.execute(f"UPDATE {p}lti_activities SET identify_chat_originator=1 "
                       "WHERE chat_visibility_enabled=1" + chat_only)

    def _migration_42(self, cursor):
        """Access keys that name their assistants, and one record per call (access design, 2026-12-13)."""
        from lamb.access_keys import migrate
        migrate(cursor, self.db.table_prefix)

    def _migration_43(self, cursor):
        """One store for what was said: conversations under key and id, with no person; the activity keeps its index (access design, 2026-12-13)."""
        from lamb.conversations import migrate
        return migrate(cursor, self.db.table_prefix)

    def _migration_44(self, cursor):
        """One participant per LMS user and activity: doubled lines merge, earlier lines kept as aliases (access design, 2026-12-13)."""
        from lamb.participants import migrate
        migrate(cursor, self.db.table_prefix)

    def _migration_45(self, cursor):
        """Teachers always read their chat activity's conversations, existing activities included (access design, 2026-12-13)."""
        # Students who never accepted the notice are shown it at their next entry.
        if self._table_exists(cursor, 'lti_activities') and self._column_exists(cursor, 'lti_activities', 'chat_visibility_enabled'):
            type_known = self._column_exists(cursor, 'lti_activities', 'activity_type')
            cursor.execute(f"UPDATE {self.db.table_prefix}lti_activities SET chat_visibility_enabled=1 "
                           + ("WHERE COALESCE(activity_type, 'chat') = 'chat'" if type_known else ""))

    def _migration_46(self, cursor):
        """Attribute an audit entry to its actual Creator or activity-scoped LTI instructor."""
        p = self.db.table_prefix
        if not self._table_exists(cursor, 'audit_log') or self._column_exists(cursor, 'audit_log', 'actor_lti_user_id'):
            return
        # A dashboard instructor need not have a Creator account. Keep the Creator
        # foreign key for every other action, and preserve the original event IDs.
        definition = f"""CREATE TABLE {p}audit_log_v46 (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            organization_id INTEGER NOT NULL REFERENCES {p}organizations(id),
            actor_user_id INTEGER REFERENCES {p}Creator_users(id),
            action TEXT NOT NULL, target_type TEXT NOT NULL, target_id TEXT NOT NULL,
            details TEXT, created_at INTEGER NOT NULL, actor_lti_user_id TEXT,
            CHECK ((actor_user_id IS NOT NULL AND actor_lti_user_id IS NULL) OR
                   (actor_user_id IS NULL AND actor_lti_user_id IS NOT NULL AND length(actor_lti_user_id)>0
                    AND target_type='activity'))
        )"""
        staged = cursor.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
                                (f"{p}audit_log_v46",)).fetchone()
        if not staged:
            cursor.execute(definition)
        elif (" ".join(staged[0].split()) != " ".join(definition.split())
              or cursor.execute(f"SELECT 1 FROM {p}audit_log_v46 LIMIT 1").fetchone()
              or cursor.execute("SELECT 1 FROM sqlite_master WHERE tbl_name=? AND type IN ('trigger','index')",
                                (f"{p}audit_log_v46",)).fetchone()):
            # A pre-transaction build could leave precisely the empty staging table.
            # An unfamiliar or populated table must be reconciled by the operator.
            raise RuntimeError("Review the existing audit_log_v46 staging table before upgrading. No rows moved.")
        fields = 'id, organization_id, actor_user_id, action, target_type, target_id, details, created_at'
        cursor.execute(f"INSERT INTO {p}audit_log_v46 ({fields}) SELECT {fields} FROM {p}audit_log")
        cursor.execute(f"DROP TABLE {p}audit_log")
        cursor.execute(f"ALTER TABLE {p}audit_log_v46 RENAME TO {p}audit_log")
        cursor.execute(f"CREATE INDEX idx_{p}audit_log_org_date ON {p}audit_log(organization_id, created_at)")

    def _migration_47(self, cursor):
        """Keep the live selected dialogue and distinguish old chat files from pending uploads."""
        from lamb.conversations import align_imports
        return align_imports(cursor, self.db.table_prefix)

    def _migration_48(self, cursor):
        """Short-lived embedded chat launches. Only store the digest of each one-time code."""
        p = self.db.table_prefix
        cursor.execute(f"""CREATE TABLE IF NOT EXISTS {p}chat_launches (
            digest TEXT PRIMARY KEY,
            activity_id INTEGER NOT NULL REFERENCES {p}lti_activities(id) ON DELETE CASCADE,
            participant INTEGER NOT NULL REFERENCES {p}lti_activity_users(id) ON DELETE CASCADE,
            instructor INTEGER NOT NULL,
            lms_instance TEXT NOT NULL,
            dashboard TEXT,
            expires_at INTEGER NOT NULL)""")
        cursor.execute(f"CREATE INDEX IF NOT EXISTS idx_{p}chat_launches_expiry ON {p}chat_launches(expires_at)")

    def _migration_49(self, cursor):
        """Publication limits by organization and Creator."""
        from lamb.publication_quotas import create_tables
        create_tables(cursor, self.db.table_prefix)

    def _migration_50(self, cursor):
        """Keep existing assistants enabled, including unpublished drafts."""
        if self._table_exists(cursor, 'assistants') and not self._column_exists(cursor, 'assistants', 'enabled'):
            cursor.execute(f"ALTER TABLE {self.db.table_prefix}assistants "
                           "ADD COLUMN enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0, 1))")

    def _migration_51(self, cursor):
        """Serve the Creator's sorted assistant pages from owner-scoped indexes."""
        p = self.db.table_prefix
        if not self._table_exists(cursor, "assistants"):
            return
        for key in ("name", "created_at", "updated_at"):
            if self._column_exists(cursor, "assistants", key) and self._column_exists(cursor, "assistants", "owner"):
                column = "name COLLATE NOCASE" if key == "name" else key
                cursor.execute(f"CREATE INDEX IF NOT EXISTS idx_{p}assistants_owner_{key} "
                               f"ON {p}assistants(owner, {column}, id)")

    def _migration_52(self, cursor):
        """Cover directory browsing by name, address, creation date and status."""
        p = self.db.table_prefix
        if not self._table_exists(cursor, "Creator_users"):
            return
        for key in ("user_name", "user_email", "created_at", "enabled"):
            if self._column_exists(cursor, "Creator_users", key):
                column = key + (" COLLATE NOCASE" if key.startswith("user_") else "")
                cursor.execute(f"CREATE INDEX IF NOT EXISTS idx_{p}creator_users_page_{key} "
                               f"ON {p}Creator_users({column}, id)")

    def _migration_53(self, cursor):
        """Add organization Teams with named actors, invitation scopes and change history."""
        if self._table_exists(cursor, "Creator_users"):
            from lamb.teams.schema import create
            create(cursor, self.db.table_prefix)

    def _migration_54(self, cursor):
        """Aggregate organization service failures without user or request data."""
        if self._table_exists(cursor, "organizations"):
            from lamb.service_log import create_schema
            create_schema(cursor, self.db.table_prefix)

    def _migration_55(self, cursor):
        """Store ordered Notepad pages in the Creator's organization (#581)."""
        if self._table_exists(cursor, "Creator_users") and self._table_exists(cursor, "organizations"):
            from lamb.notepads import create_schema
            create_schema(cursor, self.db.table_prefix)

    def _migration_56(self, cursor):
        """Track rolling per-user and organization Library import limits (#343)."""
        from lamb.library_import_limit import migrate
        migrate(cursor, self.db.table_prefix)

    def _migration_57(self, cursor):
        """Share one-use launch tickets across activity pages."""
        from lamb.launch_ticket import migrate
        migrate(cursor, self.db.table_prefix)

    def _migration_58(self, cursor):
        """Give each organization, instructor, activity and Team member an LMS origin.

        The first LTI entry into an organization sets its LMS."""
        from lamb.lms_schema import migrate
        migrate(cursor, self.db.table_prefix)

    def _migration_59(self, cursor):
        """Remove retired image provider credentials and Creator grants (#737)."""
        import json
        for table, field in (("organizations", "config"), ("Creator_users", "user_config")):
            if not self._column_exists(cursor, table, field):
                continue
            name = self.db.table_prefix + table
            rows = cursor.execute(f"SELECT id, {field} FROM {name} WHERE {field} IS NOT NULL")
            for uid, raw in rows.fetchall():
                if not raw:
                    continue
                try:
                    config = json.loads(raw)
                except (ValueError, TypeError):
                    # An invalid record cannot safely be rewritten or silently certified clean.
                    if "google" in str(raw) or "image_generation_access" in str(raw):
                        raise ValueError(f"Repair invalid {table} configuration for row {uid}") from None
                    continue
                if not isinstance(config, dict):
                    continue
                if table == "Creator_users":
                    if "image_generation_access" not in config:
                        continue
                    del config["image_generation_access"]
                else:
                    setups = config.get("setups")
                    if not isinstance(setups, dict):
                        continue
                    changed = False
                    for setup in setups.values():
                        providers = setup.get("providers") if isinstance(setup, dict) else None
                        if isinstance(providers, dict) and "google" in providers:
                            del providers["google"]
                            changed = True
                    if not changed:
                        continue
                cursor.execute(f"UPDATE {name} SET {field}=? WHERE id=?",
                               (json.dumps(config, ensure_ascii=False), uid))

    def _migration_60(self, cursor):
        """Remember creation numbers and short-lived rubric drafts."""
        p = self.db.table_prefix
        cursor.execute(f"""CREATE TABLE IF NOT EXISTS {p}creation_requests (
            owner TEXT NOT NULL, operation TEXT NOT NULL, request_id TEXT NOT NULL,
            fingerprint TEXT NOT NULL, resource_id TEXT, expires_at INTEGER NOT NULL,
            PRIMARY KEY (owner, operation, request_id))""")
        cursor.execute(f"CREATE INDEX IF NOT EXISTS {p}creation_expiry ON {p}creation_requests(expires_at)")
        cursor.execute(f"""CREATE TABLE IF NOT EXISTS {p}rubric_drafts (
            id TEXT PRIMARY KEY, owner TEXT NOT NULL, rubric TEXT, explanation TEXT,
            expires_at INTEGER NOT NULL)""")

    def _migration_61(self, cursor):
        """Remove retired image generation assistants (#737)."""
        from lamb.access_keys import DELETED_OWNER

        if not self._column_exists(cursor, "assistants", "api_callback"):
            return
        p = self.db.table_prefix
        retired = cursor.execute(f"""SELECT id FROM {p}assistants
            WHERE CASE WHEN json_valid(api_callback) THEN json_extract(api_callback, '$.connector') END
                  = 'banana_img'""").fetchall()
        for (aid,) in retired:
            # Withdraw access, including for assistants whose history must survive.
            # Keep chat_publications so old publication sessions still check the withdrawn link.
            for table in ("assistant_publish", "assistant_shares", "lti_activity_assistants",
                          "access_key_assistants", "assistant_chat_grants"):
                if self._table_exists(cursor, table):
                    cursor.execute(f"DELETE FROM {p}{table} WHERE assistant_id=?", (aid,))

            # A hard delete would cascade to Creator chats or break the conversation and usage FKs.
            history = ("lamb_chats", "conversations", "conversation_assistants",
                       "student_chats", "student_chat_assistants", "usage_logs", "assistant_usage_totals", "call_log")
            if any(self._column_exists(cursor, table, "assistant_id") and
                   cursor.execute(f"SELECT 1 FROM {p}{table} WHERE assistant_id=? LIMIT 1", (aid,)).fetchone()
                   for table in history):
                cursor.execute(f"""UPDATE {p}assistants SET enabled=0, owner=?,
                    name=CASE WHEN owner=? THEN name ELSE name || '_deleted_image_' || id END
                    WHERE id=?""", (DELETED_OWNER, DELETED_OWNER, aid))
            else:
                cursor.execute(f"DELETE FROM {p}assistants WHERE id=?", (aid,))

    def _migration_62(self, cursor):
        """Supply missing student interval and total safety limits (#765)."""
        if not self._column_exists(cursor, 'token_dealer_activities', 'slot_tokens'):
            return
        p = self.db.table_prefix
        # The worker must also apply the missing limits to keys already at the gateway.
        cursor.execute(f"""INSERT INTO {p}token_dealer_sync_state (object, desired)
            SELECT 'policy:' || k.id, 'limits-62' FROM {p}token_dealer_keys k
            JOIN {p}token_dealer_activities a ON a.id=k.activity_id
            WHERE k.status IN ('active','blocked') AND (a.slot_tokens IS NULL OR a.total_tokens IS NULL)
            ON CONFLICT(object) DO UPDATE SET desired=excluded.desired""")
        cursor.execute(f"""UPDATE {p}token_dealer_activities SET
            slot_tokens=COALESCE(slot_tokens,100000), total_tokens=COALESCE(total_tokens,5000000)
            WHERE slot_tokens IS NULL OR total_tokens IS NULL""")

    def _migration_63(self, cursor):
        """Remember a change of instructor role on one LMS activity."""
        from lamb.lms_schema import instructor_status
        instructor_status(cursor, self.db.table_prefix)

    def _migration_64(self, cursor):
        """Tell the Knowledge Bases inside LAMB from those on the old KB Server (#661)."""
        if self._table_exists(cursor, 'kb_registry') and not self._column_exists(cursor, 'kb_registry', 'engine'):
            cursor.execute(f"ALTER TABLE {self.db.table_prefix}kb_registry "
                           "ADD COLUMN engine TEXT NOT NULL DEFAULT 'kb_server'")

    def _migration_65(self, cursor):
        """Remember which new Knowledge Base replaces an old source (#665)."""
        from lamb.legacy_moves import migrate
        migrate(cursor, self.db.table_prefix)
