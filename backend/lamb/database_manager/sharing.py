"""Assistant sharing between creators.

Part of LambDatabaseManager (lamb.database_manager); see the package docstring.
"""
import sqlite3
import time
from typing import List, Dict, Any
from lamb.logging_config import get_logger

# The logger of lamb.database_manager: records keep the name they had before the split.
logger = get_logger("lamb.database_manager", component="DB")


class SharingMixin:
    def share_assistant(self, assistant_id: int, shared_with_user_id: int, shared_by_user_id: int) -> bool:
        """
        Share an assistant with another user in the same organization

        Args:
            assistant_id: ID of the assistant to share
            shared_with_user_id: ID of the user to share with
            shared_by_user_id: ID of the user sharing the assistant

        Returns:
            True if shared successfully, False otherwise
        """
        connection = self.get_connection()
        if not connection:
            return False

        try:
            with connection:
                cursor = connection.cursor()
                current_time = int(time.time())

                # Check if already shared
                cursor.execute(f"""
                    SELECT id FROM {self.table_prefix}assistant_shares 
                    WHERE assistant_id = ? AND shared_with_user_id = ?
                """, (assistant_id, shared_with_user_id))

                if cursor.fetchone():
                    logger.info(
                        f"Assistant {assistant_id} already shared with user {shared_with_user_id}")
                    return True

                # Add sharing record
                cursor.execute(f"""
                    INSERT INTO {self.table_prefix}assistant_shares 
                    (assistant_id, shared_with_user_id, shared_by_user_id, shared_at)
                    VALUES (?, ?, ?, ?)
                """, (assistant_id, shared_with_user_id, shared_by_user_id, current_time))

                success = cursor.rowcount > 0
                if success:
                    logger.info(
                        f"Shared assistant {assistant_id} with user {shared_with_user_id}")

                return success

        except sqlite3.Error as e:
            logger.error(f"Database error sharing assistant: {e}")
            return False
        finally:
            connection.close()

    def unshare_assistant(self, assistant_id: int, shared_with_user_id: int) -> bool:
        """
        Remove assistant sharing with a user

        Args:
            assistant_id: ID of the assistant to unshare
            shared_with_user_id: ID of the user to remove sharing from

        Returns:
            True if unshared successfully, False otherwise
        """
        connection = self.get_connection()
        if not connection:
            return False

        try:
            with connection:
                cursor = connection.cursor()

                cursor.execute(f"""
                    DELETE FROM {self.table_prefix}assistant_shares 
                    WHERE assistant_id = ? AND shared_with_user_id = ?
                """, (assistant_id, shared_with_user_id))

                success = cursor.rowcount > 0
                if success:
                    logger.info(
                        f"Unshared assistant {assistant_id} from user {shared_with_user_id}")

                return success

        except sqlite3.Error as e:
            logger.error(f"Database error unsharing assistant: {e}")
            return False
        finally:
            connection.close()

    def get_assistant_shares(self, assistant_id: int) -> List[Dict[str, Any]]:
        """
        Get list of users an assistant is shared with

        Args:
            assistant_id: ID of the assistant

        Returns:
            List of share records with user information
        """
        connection = self.get_connection()
        if not connection:
            return []

        try:
            with connection:
                cursor = connection.cursor()

                cursor.execute(f"""
                    SELECT 
                        s.id,
                        s.assistant_id,
                        s.shared_with_user_id,
                        s.shared_by_user_id,
                        s.shared_at,
                        u.user_email as shared_with_email,
                        u.user_name as shared_with_name,
                        u.user_type as shared_with_type,
                        u2.user_email as shared_by_email,
                        u2.user_name as shared_by_name
                    FROM {self.table_prefix}assistant_shares s
                    JOIN {self.table_prefix}Creator_users u ON s.shared_with_user_id = u.id
                    JOIN {self.table_prefix}Creator_users u2 ON s.shared_by_user_id = u2.id
                    WHERE s.assistant_id = ?
                    ORDER BY s.shared_at DESC
                """, (assistant_id,))

                shares = []
                for row in cursor.fetchall():
                    shares.append({
                        'id': row[0],
                        'assistant_id': row[1],
                        'shared_with_user_id': row[2],
                        'shared_by_user_id': row[3],
                        'shared_at': row[4],
                        'shared_with_email': row[5],
                        'shared_with_name': row[6],
                        'shared_with_type': row[7],
                        'shared_by_email': row[8],
                        'shared_by_name': row[9]
                    })

                return shares

        except sqlite3.Error as e:
            logger.error(f"Database error getting assistant shares: {e}")
            return []
        finally:
            connection.close()

    def get_assistants_shared_with_user(self, user_id: int) -> List[Dict[str, Any]]:
        """
        Get list of assistants shared with a specific user

        Args:
            user_id: ID of the user

        Returns:
            List of assistants shared with the user
        """
        connection = self.get_connection()
        if not connection:
            return []

        try:
            with connection:
                cursor = connection.cursor()

                cursor.execute(f"""
                    SELECT 
                        a.id,
                        a.organization_id,
                        a.name,
                        a.description,
                        a.owner,
                        a.api_callback as metadata,
                        a.system_prompt,
                        a.prompt_template,
                        a.RAG_Top_k,
                        a.RAG_collections,
                        a.created_at,
                        a.updated_at,
                        s.shared_at,
                        s.shared_by_user_id,
                        u.user_email as shared_by_email,
                        u.user_name as shared_by_name
                    FROM {self.table_prefix}assistant_shares s
                    JOIN {self.table_prefix}assistants a ON s.assistant_id = a.id
                    JOIN {self.table_prefix}Creator_users u ON s.shared_by_user_id = u.id
                    WHERE s.shared_with_user_id = ?
                    ORDER BY s.shared_at DESC
                """, (user_id,))

                assistants = []
                for row in cursor.fetchall():
                    assistants.append({
                        'id': row[0],
                        'organization_id': row[1],
                        'name': row[2],
                        'description': row[3],
                        'owner': row[4],
                        'metadata': row[5],
                        'system_prompt': row[6],
                        'prompt_template': row[7],
                        'RAG_Top_k': row[8],
                        'RAG_collections': row[9],
                        'created_at': row[10],
                        'updated_at': row[11],
                        'shared_at': row[12],
                        'shared_by_user_id': row[13],
                        'shared_by_email': row[14],
                        'shared_by_name': row[15],
                        'is_shared': True  # Flag to indicate this is a shared assistant
                    })

                return assistants

        except sqlite3.Error as e:
            logger.error(f"Database error getting shared assistants: {e}")
            return []
        finally:
            connection.close()

    def is_assistant_shared_with_user(self, assistant_id: int, user_id: int) -> bool:
        """
        Check if an assistant is shared with a specific user

        Args:
            assistant_id: ID of the assistant
            user_id: ID of the user

        Returns:
            True if shared, False otherwise
        """
        connection = self.get_connection()
        if not connection:
            return False

        try:
            with connection:
                cursor = connection.cursor()

                cursor.execute(f"""
                    SELECT id FROM {self.table_prefix}assistant_shares 
                    WHERE assistant_id = ? AND shared_with_user_id = ?
                """, (assistant_id, user_id))

                return cursor.fetchone() is not None

        except sqlite3.Error as e:
            logger.error(f"Database error checking assistant share: {e}")
            return False
        finally:
            connection.close()
