"""Base schema of a new database. Numbered migrations live in lamb.migrations.

Part of LambDatabaseManager (lamb.database_manager); see the package docstring.
"""
import sqlite3
from lamb.logging_config import get_logger

# The logger of lamb.database_manager: records keep the name they had before the split.
logger = get_logger("lamb.database_manager", component="DB")


class SchemaMixin:
    def create_database_and_tables(self):
        logger.debug("Starting database and tables creation")
        try:
            connection = self.get_connection()
            if not connection:
                logger.error("Failed to establish database connection")
                return

            with connection:
                cursor = connection.cursor()

                # Create the organizations table
                logger.debug("Creating organizations table")
                cursor.execute(f"""
                    CREATE TABLE IF NOT EXISTS {self.table_prefix}organizations (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        slug TEXT UNIQUE NOT NULL,
                        name TEXT NOT NULL,
                        is_system BOOLEAN DEFAULT FALSE,
                        status TEXT DEFAULT 'active' CHECK(status IN ('active', 'suspended', 'trial')),
                        config JSON NOT NULL,
                        created_at INTEGER NOT NULL,
                        updated_at INTEGER NOT NULL
                    )
                """)
                cursor.execute(
                    f"CREATE UNIQUE INDEX IF NOT EXISTS idx_{self.table_prefix}organizations_slug ON {self.table_prefix}organizations(slug)")
                cursor.execute(
                    f"CREATE INDEX IF NOT EXISTS idx_{self.table_prefix}organizations_status ON {self.table_prefix}organizations(status)")
                cursor.execute(
                    f"CREATE INDEX IF NOT EXISTS idx_{self.table_prefix}organizations_is_system ON {self.table_prefix}organizations(is_system)")
                logger.info(
                    f"Table '{self.table_prefix}organizations' created successfully")

                # Create the organization_roles table
                logger.debug("Creating organization_roles table")
                cursor.execute(f"""
                    CREATE TABLE IF NOT EXISTS {self.table_prefix}organization_roles (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        organization_id INTEGER NOT NULL,
                        user_id INTEGER NOT NULL,
                        role TEXT NOT NULL CHECK(role IN ('owner', 'admin', 'member')),
                        created_at INTEGER NOT NULL,
                        updated_at INTEGER NOT NULL,
                        FOREIGN KEY (organization_id) REFERENCES {self.table_prefix}organizations(id) ON DELETE CASCADE,
                        FOREIGN KEY (user_id) REFERENCES {self.table_prefix}Creator_users(id) ON DELETE CASCADE,
                        UNIQUE(organization_id, user_id)
                    )
                """)
                cursor.execute(
                    f"CREATE INDEX IF NOT EXISTS idx_{self.table_prefix}org_roles_org ON {self.table_prefix}organization_roles(organization_id)")
                cursor.execute(
                    f"CREATE INDEX IF NOT EXISTS idx_{self.table_prefix}org_roles_user ON {self.table_prefix}organization_roles(user_id)")
                cursor.execute(
                    f"CREATE INDEX IF NOT EXISTS idx_{self.table_prefix}org_roles_role ON {self.table_prefix}organization_roles(role)")
                logger.info(
                    f"Table '{self.table_prefix}organization_roles' created successfully")

                # Create usage_logs table
                logger.debug("Creating usage_logs table")
                cursor.execute(f"""
                    CREATE TABLE IF NOT EXISTS {self.table_prefix}usage_logs (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        organization_id INTEGER NOT NULL,
                        user_id INTEGER,
                        assistant_id INTEGER,
                        usage_data JSON NOT NULL,
                        created_at INTEGER NOT NULL,
                        FOREIGN KEY (organization_id) REFERENCES {self.table_prefix}organizations(id),
                        FOREIGN KEY (user_id) REFERENCES {self.table_prefix}Creator_users(id),
                        FOREIGN KEY (assistant_id) REFERENCES {self.table_prefix}assistants(id)
                    )
                """)
                cursor.execute(
                    f"CREATE INDEX IF NOT EXISTS idx_{self.table_prefix}usage_logs_org_date ON {self.table_prefix}usage_logs(organization_id, created_at)")
                cursor.execute(
                    f"CREATE INDEX IF NOT EXISTS idx_{self.table_prefix}usage_logs_user_date ON {self.table_prefix}usage_logs(user_id, created_at)")
                logger.info(
                    f"Table '{self.table_prefix}usage_logs' created successfully")

                # Create the model_permissions table
                logger.debug("Creating model_permissions table")
                cursor.execute(f"""
                    CREATE TABLE IF NOT EXISTS {self.table_prefix}model_permissions (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        user_email TEXT NOT NULL,
                        model_name TEXT NOT NULL,
                        access_type TEXT NOT NULL CHECK(access_type IN ('include', 'exclude')),
                        UNIQUE(user_email, model_name)
                    )
                """)
                logger.info(
                    f"Table '{self.table_prefix}model_permissions' created successfully")

                # Create the assistants table
                logger.debug("Creating assistants table")
                cursor.execute(f"""
                    CREATE TABLE IF NOT EXISTS {self.table_prefix}assistants (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        organization_id INTEGER NOT NULL,
                        name TEXT NOT NULL,
                        description TEXT,
                        owner TEXT NOT NULL,
                        api_callback TEXT,
                        system_prompt TEXT,
                        prompt_template TEXT,
                        RAG_endpoint TEXT,
                        RAG_Top_k INTEGER,
                        RAG_collections TEXT,
                        pre_retrieval_endpoint TEXT,
                        post_retrieval_endpoint TEXT,
                        created_at INTEGER NOT NULL,
                        updated_at INTEGER NOT NULL,
                        FOREIGN KEY (organization_id) REFERENCES {self.table_prefix}organizations(id),
                        UNIQUE(organization_id, name, owner)
                    )
                """)
                cursor.execute(
                    f"CREATE INDEX IF NOT EXISTS idx_{self.table_prefix}assistants_org ON {self.table_prefix}assistants(organization_id)")
                logger.info(
                    f"Table '{self.table_prefix}assistants' created successfully")

                # Create the lti_users table
                logger.debug("Creating lti_users table")
                cursor.execute(f"""
                    CREATE TABLE IF NOT EXISTS {self.table_prefix}lti_users (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        assistant_id TEXT NOT NULL,
                        assistant_name TEXT NOT NULL,
                        group_id TEXT NOT NULL DEFAULT '',
                        group_name TEXT NOT NULL DEFAULT '',
                        assistant_owner TEXT NOT NULL DEFAULT '',
                        user_email TEXT NOT NULL,
                        user_name TEXT NOT NULL DEFAULT '',
                        user_display_name TEXT NOT NULL,
                        lti_context_id TEXT NOT NULL,
                        lti_app_id TEXT,
                        UNIQUE(user_email, assistant_id)
                    )
                """)
                logger.info(
                    f"Table '{self.table_prefix}lti_users' created successfully")

                # Create the assistant_publish table
                logger.debug("Creating assistant_publish table")
                cursor.execute(f"""
                    CREATE TABLE IF NOT EXISTS {self.table_prefix}assistant_publish (
                        assistant_id INTEGER PRIMARY KEY, -- Made assistant_id the primary key
                        assistant_name TEXT NOT NULL,
                        assistant_owner TEXT NOT NULL,
                        group_id TEXT NOT NULL, -- Keep group_id/name for informational purposes
                        group_name TEXT NOT NULL,
                        oauth_consumer_name TEXT UNIQUE, -- Added UNIQUE constraint
                        created_at INTEGER NOT NULL,
                        FOREIGN KEY (assistant_id) REFERENCES {self.table_prefix}assistants(id) ON DELETE CASCADE -- Optional: Add foreign key constraint
                    )
                """)
                logger.info(
                    f"Table '{self.table_prefix}assistant_publish' created successfully")

                # Create the assistant_shares table
                logger.debug("Creating assistant_shares table")
                cursor.execute(f"""
                    CREATE TABLE IF NOT EXISTS {self.table_prefix}assistant_shares (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        assistant_id INTEGER NOT NULL,
                        shared_with_user_id INTEGER NOT NULL,
                        shared_by_user_id INTEGER NOT NULL,
                        shared_at INTEGER NOT NULL,
                        FOREIGN KEY (assistant_id) REFERENCES {self.table_prefix}assistants(id) ON DELETE CASCADE,
                        FOREIGN KEY (shared_with_user_id) REFERENCES {self.table_prefix}Creator_users(id) ON DELETE CASCADE,
                        FOREIGN KEY (shared_by_user_id) REFERENCES {self.table_prefix}Creator_users(id) ON DELETE CASCADE,
                        UNIQUE(assistant_id, shared_with_user_id)
                    )
                """)
                logger.info(
                    f"Table '{self.table_prefix}assistant_shares' created successfully")

                # Create the assistant_usage_totals table
                logger.debug("Creating assistant_usage_totals table")
                cursor.execute(f"""
                    CREATE TABLE IF NOT EXISTS {self.table_prefix}assistant_usage_totals (
                        assistant_id INTEGER PRIMARY KEY,
                        prompt_tokens_total INTEGER DEFAULT 0,
                        completion_tokens_total INTEGER DEFAULT 0,
                        total_tokens_total INTEGER DEFAULT 0,
                        cost_usd_total REAL DEFAULT 0.0,
                        updated_at INTEGER NOT NULL,
                        FOREIGN KEY (assistant_id) REFERENCES {self.table_prefix}assistants(id) ON DELETE CASCADE
                    )
                """)
                logger.info(
                    f"Table '{self.table_prefix}assistant_usage_totals' created successfully")

                # Create the assistant_quota_alerts table
                logger.debug("Creating assistant_quota_alerts table")
                cursor.execute(f"""
                    CREATE TABLE IF NOT EXISTS {self.table_prefix}assistant_quota_alerts (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        assistant_id INTEGER UNIQUE NOT NULL,
                        quota_limit_usd REAL,
                        thresholds_config JSON,
                        current_alert_level INTEGER DEFAULT 0,
                        is_blocked BOOLEAN DEFAULT 0,
                        updated_at INTEGER NOT NULL,
                        FOREIGN KEY (assistant_id) REFERENCES {self.table_prefix}assistants(id) ON DELETE CASCADE
                    )
                """)
                logger.info(
                    f"Table '{self.table_prefix}assistant_quota_alerts' created successfully")

                cursor.execute(
                    f"CREATE INDEX IF NOT EXISTS idx_{self.table_prefix}assistant_shares_assistant ON {self.table_prefix}assistant_shares(assistant_id)")
                cursor.execute(
                    f"CREATE INDEX IF NOT EXISTS idx_{self.table_prefix}assistant_shares_shared_with ON {self.table_prefix}assistant_shares(shared_with_user_id)")

                # Create the Creator_users table
                logger.debug("Creating Creator_users table")
                cursor.execute(f"""
                    CREATE TABLE IF NOT EXISTS {self.table_prefix}Creator_users (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        organization_id INTEGER,
                        user_email TEXT NOT NULL,
                        user_name TEXT NOT NULL,
                        user_type TEXT NOT NULL DEFAULT 'creator' CHECK(user_type IN ('creator', 'end_user')),
                        user_config JSON,
                        created_at INTEGER NOT NULL,
                        updated_at INTEGER NOT NULL,
                        FOREIGN KEY (organization_id) REFERENCES {self.table_prefix}organizations(id),
                        UNIQUE(user_email)
                    )
                """)
                cursor.execute(
                    f"CREATE INDEX IF NOT EXISTS idx_{self.table_prefix}creator_users_org ON {self.table_prefix}Creator_users(organization_id)")
                cursor.execute(
                    f"CREATE INDEX IF NOT EXISTS idx_{self.table_prefix}creator_users_type ON {self.table_prefix}Creator_users(user_type)")
                logger.info(
                    f"Table '{self.table_prefix}Creator_users' created successfully")

                # Create the api_keys table (per-creator keys for the
                # OpenAI-compatible facade). The plaintext key is never
                # stored — only its SHA-256 hash. key_prefix is the first
                # few visible chars, for display/identification.
                logger.debug("Creating api_keys table")
                cursor.execute(f"""
                    CREATE TABLE IF NOT EXISTS {self.table_prefix}api_keys (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        key_hash TEXT NOT NULL UNIQUE,
                        key_prefix TEXT NOT NULL,
                        creator_user_id INTEGER NOT NULL,
                        organization_id INTEGER NOT NULL,
                        label TEXT,
                        status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active', 'revoked')),
                        created_at INTEGER NOT NULL,
                        last_used_at INTEGER,
                        expires_at INTEGER,
                        FOREIGN KEY (creator_user_id) REFERENCES {self.table_prefix}Creator_users(id) ON DELETE CASCADE,
                        FOREIGN KEY (organization_id) REFERENCES {self.table_prefix}organizations(id) ON DELETE CASCADE
                    )
                """)
                cursor.execute(
                    f"CREATE UNIQUE INDEX IF NOT EXISTS idx_{self.table_prefix}api_keys_hash ON {self.table_prefix}api_keys(key_hash)")
                cursor.execute(
                    f"CREATE INDEX IF NOT EXISTS idx_{self.table_prefix}api_keys_user ON {self.table_prefix}api_keys(creator_user_id)")
                logger.info(
                    f"Table '{self.table_prefix}api_keys' created successfully")

                # Create the collections table
                logger.debug("Creating collections table")
                cursor.execute(f"""
                    CREATE TABLE IF NOT EXISTS {self.table_prefix}collections (
                        id TEXT PRIMARY KEY,
                        organization_id INTEGER NOT NULL,
                        collection_name TEXT NOT NULL,
                        owner TEXT NOT NULL,
                        metadata JSON,
                        created_at INTEGER NOT NULL,
                        updated_at INTEGER NOT NULL,
                        FOREIGN KEY (organization_id) REFERENCES {self.table_prefix}organizations(id),
                        UNIQUE(organization_id, collection_name)
                    )
                """)
                cursor.execute(
                    f"CREATE INDEX IF NOT EXISTS idx_{self.table_prefix}collections_org ON {self.table_prefix}collections(organization_id)")
                logger.info(
                    f"Table '{self.table_prefix}collections' created successfully")

                # Create the config table
                logger.debug("Creating config table")
                cursor.execute(f"""
                    CREATE TABLE IF NOT EXISTS {self.table_prefix}config (
                        id INTEGER PRIMARY KEY CHECK (id = 1),
                        config JSON NOT NULL
                    )
                """)

                # Insert default config if it doesn't exist
                cursor.execute(f"""
                    INSERT OR IGNORE INTO {self.table_prefix}config (id, config)
                    VALUES (1, '{{}}')
                """)

                logger.info(
                    f"Table '{self.table_prefix}config' created successfully")

            # Note: initialize_system_organization() is now called from __init__
            # AFTER migrations (MigrationRunner.apply_all()) to ensure all columns exist.
        except sqlite3.Error as e:
            logger.error(f"Database error occurred: {e}")

        finally:
            if connection:
                connection.close()
                logger.debug("Database connection closed")
