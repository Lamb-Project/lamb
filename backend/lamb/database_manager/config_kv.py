"""The key-value configuration table.

Part of LambDatabaseManager (lamb.database_manager); see the package docstring.
"""
import sqlite3
import json
from typing import Any
from lamb.logging_config import get_logger

# The logger of lamb.database_manager: records keep the name they had before the split.
logger = get_logger("lamb.database_manager", component="DB")


class ConfigKvMixin:
    def get_config(self) -> dict:
        """Get the full config"""
        connection = self.get_connection()
        if not connection:
            return {}

        try:
            with connection:
                cursor = connection.cursor()
                cursor.execute(
                    f"SELECT config FROM {self.table_prefix}config WHERE id = 1")
                result = cursor.fetchone()
                return json.loads(result[0]) if result else {}
        except sqlite3.Error as e:
            logger.error(f"Error getting config: {e}")
            return {}
        finally:
            connection.close()

    def update_config(self, config: dict) -> bool:
        """Update the entire config"""
        connection = self.get_connection()
        if not connection:
            return False

        try:
            with connection:
                cursor = connection.cursor()
                cursor.execute(
                    f"UPDATE {self.table_prefix}config SET config = ? WHERE id = 1",
                    (json.dumps(config),)
                )
                return True
        except sqlite3.Error as e:
            logger.error(f"Error updating config: {e}")
            return False
        finally:
            connection.close()

    def get_config_key(self, key: str) -> Any:
        """Get a specific config key"""
        config = self.get_config()
        return config.get(key)

    def set_config_key(self, key: str, value: Any) -> bool:
        """Set a specific config key"""
        config = self.get_config()
        config[key] = value
        return self.update_config(config)

    def delete_config_key(self, key: str) -> bool:
        """Delete a specific config key"""
        config = self.get_config()
        if key in config:
            del config[key]
            return self.update_config(config)
        return False
