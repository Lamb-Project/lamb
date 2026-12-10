"""Per-creator API keys for the OpenAI-compatible facade.

Part of LambDatabaseManager (lamb.database_manager); see the package docstring.
"""
import sqlite3
import time
from typing import Optional, List, Dict, Any
from lamb.logging_config import get_logger

# The logger of lamb.database_manager: records keep the name they had before the split.
logger = get_logger("lamb.database_manager", component="DB")


class ApiKeysMixin:
    def create_api_key(self, key_hash: str, key_prefix: str,
                       creator_user_id: int, organization_id: int,
                       label: Optional[str] = None,
                       expires_at: Optional[int] = None) -> Optional[int]:
        """Store a new API key (hash only). Returns the new row id, or None."""
        connection = self.get_connection()
        if not connection:
            return None
        try:
            with connection:
                cursor = connection.cursor()
                now = int(time.time())
                cursor.execute(f"""
                    INSERT INTO {self.table_prefix}api_keys
                        (key_hash, key_prefix, creator_user_id, organization_id,
                         label, status, created_at, expires_at)
                    VALUES (?, ?, ?, ?, ?, 'active', ?, ?)
                """, (key_hash, key_prefix, creator_user_id, organization_id,
                      label, now, expires_at))
                return cursor.lastrowid
        except sqlite3.Error as e:
            logger.error(f"Error creating api key: {e}")
            return None
        finally:
            connection.close()

    def get_api_key_by_hash(self, key_hash: str) -> Optional[Dict[str, Any]]:
        """Look up an API key by its hash. Returns the full row (incl. status
        and expiry) or None; callers must check status/expiry themselves."""
        connection = self.get_connection()
        if not connection:
            return None
        try:
            with connection:
                cursor = connection.cursor()
                cursor.execute(f"""
                    SELECT id, key_hash, key_prefix, creator_user_id, organization_id,
                           label, status, created_at, last_used_at, expires_at
                    FROM {self.table_prefix}api_keys
                    WHERE key_hash = ?
                """, (key_hash,))
                row = cursor.fetchone()
                if not row:
                    return None
                cols = [c[0] for c in cursor.description]
                return dict(zip(cols, row))
        except sqlite3.Error as e:
            logger.error(f"Error looking up api key: {e}")
            return None
        finally:
            connection.close()

    def list_api_keys_for_user(self, creator_user_id: int) -> List[Dict[str, Any]]:
        """List a user's API keys — metadata only, never the hash."""
        connection = self.get_connection()
        if not connection:
            return []
        try:
            with connection:
                cursor = connection.cursor()
                cursor.execute(f"""
                    SELECT id, key_prefix, label, status, created_at, last_used_at, expires_at
                    FROM {self.table_prefix}api_keys
                    WHERE creator_user_id = ?
                    ORDER BY created_at DESC
                """, (creator_user_id,))
                cols = [c[0] for c in cursor.description]
                return [dict(zip(cols, row)) for row in cursor.fetchall()]
        except sqlite3.Error as e:
            logger.error(f"Error listing api keys: {e}")
            return []
        finally:
            connection.close()

    def revoke_api_key(self, key_id: int, creator_user_id: int) -> bool:
        """Revoke a key, scoped to its owner (so a user can't revoke another's)."""
        connection = self.get_connection()
        if not connection:
            return False
        try:
            with connection:
                cursor = connection.cursor()
                cursor.execute(f"""
                    UPDATE {self.table_prefix}api_keys
                    SET status = 'revoked'
                    WHERE id = ? AND creator_user_id = ?
                """, (key_id, creator_user_id))
                return cursor.rowcount > 0
        except sqlite3.Error as e:
            logger.error(f"Error revoking api key: {e}")
            return False
        finally:
            connection.close()

    def touch_api_key(self, key_id: int) -> None:
        """Record last-used time. Best-effort; failures are non-fatal."""
        connection = self.get_connection()
        if not connection:
            return
        try:
            with connection:
                cursor = connection.cursor()
                cursor.execute(f"""
                    UPDATE {self.table_prefix}api_keys SET last_used_at = ? WHERE id = ?
                """, (int(time.time()), key_id))
        except sqlite3.Error as e:
            logger.error(f"Error touching api key: {e}")
        finally:
            connection.close()
