"""
IMPORTANT: Field Mapping Documentation

The Assistant model uses a virtual field mapping for historical reasons:
- 'metadata' (application level) -> 'api_callback' (database column)
- This mapping avoids database schema changes while providing semantic clarity
- The following fields exist in DB but are DEPRECATED and always empty:
  - pre_retrieval_endpoint
  - post_retrieval_endpoint  
  - RAG_endpoint

When working with this code:
1. Use assistant.metadata in application code
2. Use 'api_callback' in SQL queries (it stores the metadata)
3. Always set deprecated fields to empty strings

Package layout (issue #611): LambDatabaseManager combines one mixin per domain, in the
modules of this package. Everything this module exposed before the split stays importable
from lamb.database_manager: LambDatabaseManager, LibraryStoreError, logger and the names it
imported. A method reads the names its own module imports: to patch one in a test, patch it
there (for example lamb.database_manager.system_org.OwiUserManager); patching it here reaches
only LambDatabaseManager.__init__.
"""

import sqlite3
import os
from ..lamb_classes import Assistant, LTIUser
import json
import time
from typing import Optional, List, Dict, Any, Tuple
from dotenv import load_dotenv
from ..owi_bridge.owi_users import OwiUserManager
import jwt
import config
import threading
from lamb.logging_config import get_logger


# Set up logger for database operations
logger = get_logger(__name__, component="DB")

# What this module exposed before it became a package (#611); all of it stays importable here.
__all__ = [
    'sqlite3',
    'os',
    'Assistant',
    'LTIUser',
    'json',
    'time',
    'Optional',
    'List',
    'Dict',
    'Any',
    'Tuple',
    'load_dotenv',
    'OwiUserManager',
    'jwt',
    'config',
    'threading',
    'get_logger',
    'logger',
    'LibraryStoreError',
    'LambDatabaseManager',
]

from .infra import InfraMixin
from .schema import SchemaMixin
from .system_org import SystemOrgMixin
from .orgs import OrgsMixin
from .legacy_migrations import LegacyMigrationsMixin
from .users import UsersMixin
from .lti import LtiMixin
from .usage import UsageMixin
from .assistants import AssistantsMixin
from .knowledges import KnowledgesMixin
from .config_kv import ConfigKvMixin
from .templates import TemplatesMixin
from .libraries import LibrariesMixin
from .sharing import SharingMixin
from .chats import ChatsMixin
from .lti_activities import LtiActivitiesMixin
from .api_keys import ApiKeysMixin
from .user_profile import UserProfileMixin
from .libraries import LibraryStoreError


class LambDatabaseManager(
        InfraMixin,
        SchemaMixin,
        SystemOrgMixin,
        OrgsMixin,
        LegacyMigrationsMixin,
        UsersMixin,
        LtiMixin,
        UsageMixin,
        AssistantsMixin,
        KnowledgesMixin,
        ConfigKvMixin,
        TemplatesMixin,
        LibrariesMixin,
        SharingMixin,
        ChatsMixin,
        LtiActivitiesMixin,
        ApiKeysMixin,
        UserProfileMixin):
    # Class-level flag: initialize_system_organization (which calls sync_system_org_with_env)
    # must only run once per process lifetime. Many parts of the codebase instantiate
    # LambDatabaseManager() per-request; running sync on every instantiation would
    # overwrite user-saved provider config (e.g. custom base_url/api_key) with .env defaults.
    _system_org_initialized = False
    _ready_databases = set()
    _initialization_lock = threading.RLock()

    def __init__(self):
        try:
            # Load environment variables
            load_dotenv()

            # Get database configuration from environment variables
            self.table_prefix = config.LAMB_DB_PREFIX

            self.db_path = os.path.join(config.LAMB_DB_PATH, 'lamb_v4.db')
            if not os.path.exists(self.db_path):
                # Create the database file and directory if they don't exist
                os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
                self.create_database_and_tables()
                logger.info(f"Created database at: {self.db_path}")

            # Persistent schema setup runs once per database per worker, not on
            # every session lookup. Replacing a database requires stopped workers.
            key = (os.getpid(), os.path.realpath(self.db_path), self.table_prefix)
            with self._initialization_lock:
                if key not in self._ready_databases:
                    self._configure_database_optimizations()
                    from ..migrations import MigrationRunner
                    MigrationRunner(self).apply_all()
                    self._ready_databases.add(key)

            # Initialize system organization AFTER migrations so that
            # Creator_users columns (enabled, password_hash, role) exist.
            # Guard with a class-level flag so this only runs once per process —
            # explicitly enabled startup overrides must
            # not run on every per-request LambDatabaseManager() instantiation.
            with self._initialization_lock:
                if not LambDatabaseManager._system_org_initialized:
                    self.initialize_system_organization()
                    LambDatabaseManager._system_org_initialized = True

        except Exception as e:
            logger.error(f"Error during initialization: {e}")
            raise

    # The static methods stay here, not in a mixin: mock.patch.object(LambDatabaseManager, name,
    # autospec=True) only treats a method as static when the class itself defines it.
    @staticmethod
    def _provider_startup_defaults():
        return {"google": {"models": [m.strip() for m in config.GEMINI_MODELS.split(",") if m.strip()],
                           "default_model": config.GEMINI_DEFAULT_MODEL}}

    @staticmethod
    def assistant_has_rubric_for_eval(api_callback: Optional[str]) -> bool:
        """Check if an assistant's metadata indicates it is ready for rubric-based evaluation.

        Requires both ``rubric_id`` (non-empty) **and** ``rag_processor == "rubric_rag"``
        so the completions pipeline will actually inject the rubric as context.
        """
        if not api_callback:
            return False
        try:
            meta = json.loads(api_callback)
        except (json.JSONDecodeError, TypeError):
            return False
        rubric_id = meta.get("rubric_id")
        if not rubric_id or not str(rubric_id).strip():
            return False
        return meta.get("rag_processor") == "rubric_rag"
