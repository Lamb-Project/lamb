"""Creator users: accounts, roles, enabling and disabling, deletion, bulk operations and model permissions.

Part of LambDatabaseManager (lamb.database_manager); see the package docstring.
"""
import sqlite3
import os
import json
import time
from typing import Optional, List, Dict, Any, Tuple
from ..owi_bridge.owi_users import OwiUserManager
import jwt
from lamb.logging_config import get_logger

# The logger of lamb.database_manager: records keep the name they had before the split.
logger = get_logger("lamb.database_manager", component="DB")


class UsersMixin:
    def update_user_config(self, user_id: int, user_config: dict) -> bool:
        """
        Update user's configuration (stored as JSON).

        Args:
            user_id: User ID to update
            user_config: Dictionary of user configuration

        Returns:
            bool: True if update successful, False otherwise
        """
        import json as json_lib

        connection = self.get_connection()
        if not connection:
            return False

        try:
            connection.execute("BEGIN IMMEDIATE")
            with connection:
                cursor = connection.cursor()
                now = int(time.time())

                # Connector credentials are updated only by ConnectionStore. An older
                # sharing-settings snapshot must never resurrect a disconnected token.
                row = cursor.execute(
                    f"SELECT user_config FROM {self.table_prefix}Creator_users WHERE id=?",
                    (user_id,),
                ).fetchone()
                if row is None:
                    return False
                current = json_lib.loads(row[0]) if row[0] else {}
                updated = dict(user_config)
                for key in ('moodle_connection', 'moodle_connection_generation', 'aac_approval_preferences'):
                    updated.pop(key, None)
                    if key in current:
                        updated[key] = current[key]
                config_json = json_lib.dumps(updated)

                cursor.execute(f"""
                    UPDATE {self.table_prefix}Creator_users
                    SET user_config = ?, updated_at = ?
                    WHERE id = ?
                """, (config_json, now, user_id))

                return cursor.rowcount > 0

        except sqlite3.Error as e:
            logger.error(f"Error updating user config: {e}")
            return False
        finally:
            connection.close()

    def get_creator_user_by_id(self, user_id: str) -> Optional[Dict[str, Any]]:
        """
        Get creator user details by ID

        Args:
            user_id (str): User ID to look up

        Returns:
            Optional[Dict]: User details if found, None otherwise
            Returns dict with: id, email, name, user_config
        """
        connection = self.get_connection()
        if not connection:
            logger.error("Could not establish database connection")
            return None

        try:
            with connection:
                cursor = connection.cursor()
                cursor.execute(f"""
                    SELECT id, organization_id, user_email, user_name, user_config 
                    FROM {self.table_prefix}Creator_users 
                    WHERE id = ?
                """, (user_id,))

                result = cursor.fetchone()
                if not result:
                    return None

                return {
                    'id': result[0],
                    'organization_id': result[1],
                    'user_email': result[2],
                    'user_name': result[3],
                    'user_config': json.loads(result[4]) if result[4] else {}
                }

        except sqlite3.Error as e:
            logger.error(f"Database error in get_creator_user_by_id: {e}")
            return None
        except Exception as e:
            logger.error(
                f"Unexpected error in get_creator_user_by_id: {e}")
            return None
        finally:
            connection.close()

    def get_creator_user_by_email(self, user_email: str) -> Optional[Dict[str, Any]]:
        """
        Get creator user details by email

        Args:
            user_email (str): Email to look up

        Returns:
            Optional[Dict]: User details if found, None otherwise
            Returns dict with: id, email, name, user_config, lti_user_id, auth_provider
        """
        connection = self.get_connection()
        if not connection:
            logger.error("Could not establish database connection")
            return None

        try:
            with connection:
                cursor = connection.cursor()
                cursor.execute(f"""
                    SELECT id, organization_id, user_email, user_name, user_type, user_config,
                           enabled, lti_user_id, auth_provider, password_hash, role
                    FROM {self.table_prefix}Creator_users
                    WHERE user_email = ?
                """, (user_email,))

                result = cursor.fetchone()
                if not result:
                    return None

                return {
                    'id': result[0],
                    'organization_id': result[1],
                    'email': result[2],
                    'name': result[3],
                    'user_type': result[4],
                    'user_config': json.loads(result[5]) if result[5] else {},
                    'enabled': bool(result[6]) if len(result) > 6 else True,
                    'lti_user_id': result[7] if len(result) > 7 else None,
                    'auth_provider': result[8] if len(result) > 8 else 'password',
                    'password_hash': result[9] if len(result) > 9 else None,
                    'role': result[10] if len(result) > 10 else 'user'
                }

        except sqlite3.Error as e:
            logger.error(f"Database error in get_creator_user_by_email: {e}")
            return None
        except Exception as e:
            logger.error(
                f"Unexpected error in get_creator_user_by_email: {e}")
            return None
        finally:
            connection.close()
 #           logger.debug("Database connection closed")

    def update_creator_user_password_hash(self, user_email: str, password_hash: str) -> bool:
        """Update the password_hash column for a creator user."""
        connection = self.get_connection()
        if not connection:
            return False
        try:
            with connection:
                cursor = connection.cursor()
                cursor.execute(f"""
                    UPDATE {self.table_prefix}Creator_users
                    SET password_hash = ?, updated_at = ?
                    WHERE user_email = ?
                """, (password_hash, int(time.time()), user_email))
                return cursor.rowcount > 0
        except sqlite3.Error as e:
            logger.error(f"Error updating password_hash for {user_email}: {e}")
            return False
        finally:
            connection.close()

    def update_creator_user_name(self, user_id: int, user_name: str) -> bool:
        """Set the display name of a creator user. True when a row changed."""
        connection = self.get_connection()
        if not connection:
            return False
        try:
            with connection:
                cursor = connection.cursor()
                cursor.execute(f"""
                    UPDATE {self.table_prefix}Creator_users
                    SET user_name = ?, updated_at = ?
                    WHERE id = ?
                """, (user_name, int(time.time()), user_id))
                return cursor.rowcount > 0
        except sqlite3.Error as e:
            logger.error(f"Error updating name for creator user {user_id}: {e}")
            return False
        finally:
            connection.close()

    def update_creator_user_role(self, user_email: str, role: str) -> bool:
        """Update the role column for a creator user."""
        connection = self.get_connection()
        if not connection:
            return False
        try:
            with connection:
                cursor = connection.cursor()
                cursor.execute(f"""
                    UPDATE {self.table_prefix}Creator_users
                    SET role = ?, updated_at = ?
                    WHERE user_email = ?
                """, (role, int(time.time()), user_email))
                return cursor.rowcount > 0
        except sqlite3.Error as e:
            logger.error(f"Error updating role for {user_email}: {e}")
            return False
        finally:
            connection.close()

    def create_creator_user(self, user_email: str, user_name: str, password: str, organization_id: int = None, user_type: str = 'creator'):
        """
        Create a new creator user after verifying/creating OWI user

        Args:
            user_email (str): User's email
            user_name (str): User's name
            password (str): User's password
            organization_id (int): Organization ID (if None, uses system org)
            user_type (str): Type of user - 'creator' (default) or 'end_user'

        Returns:
            Optional[int]: ID of created user or None if creation fails
        """
        logger.debug(f"Creating creator user: {user_email}")

        try:
            # First check if creator user already exists
            connection = self.get_connection()
            if not connection:
                logger.error("Could not establish database connection")
                return None

            with connection:
                cursor = connection.cursor()
                cursor.execute(f"""
                    SELECT id FROM {self.table_prefix}Creator_users
                    WHERE user_email = ?
                """, (user_email,))

                if cursor.fetchone():
                    logger.warning(
                        f"Creator user {user_email} already exists")
                    return None

            # Hash password locally (LAMB is source of truth)
            from lamb.auth import hash_password
            local_hash = hash_password(password)

            # Create OWI mirror user (best-effort, non-fatal during dual-write)
            try:
                owi_manager = OwiUserManager()
                owi_user = owi_manager.get_user_by_email(user_email)

                if not owi_user:
                    logger.debug(f"Creating OWI mirror user for {user_email}")
                    owi_user = owi_manager.create_user(
                        name=user_name,
                        email=user_email,
                        password=password,
                        role="user"
                    )
                    if not owi_user:
                        logger.warning(f"Failed to create OWI mirror user for {user_email} (non-fatal)")
            except Exception as owi_err:
                logger.warning(f"OWI mirror user creation failed for {user_email} (non-fatal): {owi_err}")

            # If no organization_id provided, use system organization
            if organization_id is None:
                system_org = self.get_organization_by_slug("lamb")
                if system_org:
                    organization_id = system_org['id']
                else:
                    logger.error("System organization not found")
                    return None

            # Now create the creator user with password_hash and role
            now = int(time.time())
            with connection:
                cursor = connection.cursor()
                cursor.execute(f"""
                    INSERT INTO {self.table_prefix}Creator_users
                    (organization_id, user_email, user_name, user_type, user_config,
                     password_hash, role, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (organization_id, user_email, user_name, user_type, "{}",
                      local_hash, "user", now, now))

                new_user_id = cursor.lastrowid
                logger.info(
                    f"Creator user {user_email} created successfully with id: {new_user_id}")
                return new_user_id

        except Exception as e:
            logger.error(f"Error creating creator user: {e}")
            return None
        finally:
            if connection:
                connection.close()
                logger.debug("Database connection closed")

    def delete_creator_user(self, user_id: int) -> bool:
        """
        Delete a creator user from the LAMB database

        Args:
            user_id (int): The user ID to delete

        Returns:
            bool: True if user was deleted successfully, False otherwise
        """
        connection = self.get_connection()
        if not connection:
            logger.error("Failed to get database connection")
            return False

        try:
            with connection:
                cursor = connection.cursor()
                cursor.execute(
                    f"DELETE FROM {self.table_prefix}Creator_users WHERE id = ?",
                    (user_id,)
                )

                if cursor.rowcount > 0:
                    logger.info(
                        f"Creator user with id {user_id} deleted successfully from LAMB database")
                    return True
                else:
                    logger.warning(f"No creator user found with id {user_id}")
                    return False

        except Exception as e:
            logger.error(f"Error deleting creator user: {e}")
            return False
        finally:
            if connection:
                connection.close()

    def disable_user(self, user_id: int) -> bool:
        """
        Disable a user account

        Args:
            user_id: User ID to disable

        Returns:
            bool: True if successful, False if user not found or already disabled
        """
        connection = self.get_connection()
        if not connection:
            logger.error("Failed to get database connection")
            return False

        try:
            with connection:
                cursor = connection.cursor()

                # Check current status
                cursor.execute(
                    f"SELECT enabled FROM {self.table_prefix}Creator_users WHERE id = ?",
                    (user_id,)
                )
                row = cursor.fetchone()

                if not row:
                    logger.warning(f"User {user_id} not found")
                    return False

                if row[0] == 0:  # Already disabled
                    logger.info(f"User {user_id} already disabled")
                    return False

                # Disable user
                cursor.execute(
                    f"""UPDATE {self.table_prefix}Creator_users 
                        SET enabled = 0, updated_at = ? 
                        WHERE id = ?""",
                    (int(time.time()), user_id)
                )
                logger.info(f"Successfully disabled user {user_id}")
                return True

        except Exception as e:
            logger.error(f"Error disabling user {user_id}: {e}")
            return False
        finally:
            if connection:
                connection.close()

    def enable_user(self, user_id: int) -> bool:
        """
        Enable a user account

        Args:
            user_id: User ID to enable

        Returns:
            bool: True if successful, False if user not found or already enabled
        """
        connection = self.get_connection()
        if not connection:
            logger.error("Failed to get database connection")
            return False

        try:
            with connection:
                cursor = connection.cursor()

                # Check current status
                cursor.execute(
                    f"SELECT enabled FROM {self.table_prefix}Creator_users WHERE id = ?",
                    (user_id,)
                )
                row = cursor.fetchone()

                if not row:
                    logger.warning(f"User {user_id} not found")
                    return False

                if row[0] == 1:  # Already enabled
                    logger.info(f"User {user_id} already enabled")
                    return False

                # Enable user
                cursor.execute(
                    f"""UPDATE {self.table_prefix}Creator_users 
                        SET enabled = 1, updated_at = ? 
                        WHERE id = ?""",
                    (int(time.time()), user_id)
                )
                logger.info(f"Successfully enabled user {user_id}")
                return True

        except Exception as e:
            logger.error(f"Error enabling user {user_id}: {e}")
            return False
        finally:
            if connection:
                connection.close()

    def is_user_enabled(self, user_id: int) -> bool:
        """
        Check if user account is enabled

        Args:
            user_id: User ID to check

        Returns:
            bool: True if enabled, False if disabled or not found
        """
        connection = self.get_connection()
        if not connection:
            logger.error("Failed to get database connection")
            return False

        try:
            cursor = connection.cursor()
            cursor.execute(
                f"SELECT enabled FROM {self.table_prefix}Creator_users WHERE id = ?",
                (user_id,)
            )
            row = cursor.fetchone()
            return row and row[0] == 1

        except Exception as e:
            logger.error(f"Error checking user enabled status: {e}")
            return False
        finally:
            if connection:
                connection.close()

    def check_user_dependencies(self, user_id: int) -> Dict[str, Any]:
        """
        Check if a user has any dependencies (assistants or knowledge bases)

        Args:
            user_id: User ID to check

        Returns:
            Dict with:
                - has_dependencies (bool): True if user has any dependencies
                - assistant_count (int): Number of assistants owned by user
                - kb_count (int): Number of knowledge bases owned by user
                - assistants (List[Dict]): List of assistant names and IDs
                - kbs (List[Dict]): List of KB names and IDs
        """
        connection = self.get_connection()
        if not connection:
            logger.error("Failed to get database connection")
            return {
                'has_dependencies': False,
                'assistant_count': 0,
                'kb_count': 0,
                'assistants': [],
                'kbs': []
            }

        try:
            cursor = connection.cursor()

            # Get user email for owner lookup
            cursor.execute(
                f"SELECT user_email FROM {self.table_prefix}Creator_users WHERE id = ?",
                (user_id,)
            )
            user_row = cursor.fetchone()
            if not user_row:
                logger.warning(f"User {user_id} not found")
                return {
                    'has_dependencies': False,
                    'assistant_count': 0,
                    'kb_count': 0,
                    'assistants': [],
                    'kbs': []
                }

            user_email = user_row[0]

            # Check assistants owned by user (using owner = user_email)
            cursor.execute(
                f"SELECT id, name FROM {self.table_prefix}assistants WHERE owner = ?",
                (user_email,)
            )
            assistants = [{'id': row[0], 'name': row[1]}
                          for row in cursor.fetchall()]
            assistant_count = len(assistants)

            # Check knowledge bases owned by user
            cursor.execute(
                f"SELECT kb_id, kb_name FROM {self.table_prefix}kb_registry WHERE owner_user_id = ?",
                (user_id,)
            )
            kbs = [{'id': row[0], 'name': row[1]} for row in cursor.fetchall()]
            kb_count = len(kbs)

            has_dependencies = assistant_count > 0 or kb_count > 0

            logger.info(
                f"User {user_id} has {assistant_count} assistants and {kb_count} KBs")

            return {
                'has_dependencies': has_dependencies,
                'assistant_count': assistant_count,
                'kb_count': kb_count,
                'assistants': assistants,
                'kbs': kbs
            }

        except Exception as e:
            logger.error(f"Error checking user dependencies: {e}")
            return {
                'has_dependencies': False,
                'assistant_count': 0,
                'kb_count': 0,
                'assistants': [],
                'kbs': []
            }
        finally:
            if connection:
                connection.close()

    def delete_user_safe(self, user_id: int) -> Tuple[bool, Optional[str]]:
        """
        Safely delete a user after checking they are disabled and have no dependencies

        Args:
            user_id: User ID to delete

        Returns:
            Tuple of (success: bool, error_message: Optional[str])
        """
        connection = self.get_connection()
        if not connection:
            logger.error("Failed to get database connection")
            return False, "Database connection failed"

        try:
            with connection:
                cursor = connection.cursor()

                # Check if user exists and is disabled
                cursor.execute(
                    f"SELECT enabled, user_email, user_name FROM {self.table_prefix}Creator_users WHERE id = ?",
                    (user_id,)
                )
                user_row = cursor.fetchone()

                if not user_row:
                    logger.warning(f"User {user_id} not found")
                    return False, "User not found"

                is_enabled = user_row[0]
                user_email = user_row[1]
                user_name = user_row[2]

                # Safety check: user must be disabled
                if is_enabled:
                    logger.warning(
                        f"Attempted to delete enabled user {user_id} ({user_email})")
                    return False, "User must be disabled before deletion"

                # Check for dependencies
                dependencies = self.check_user_dependencies(user_id)

                if dependencies['has_dependencies']:
                    error_parts = []
                    if dependencies['assistant_count'] > 0:
                        error_parts.append(
                            f"{dependencies['assistant_count']} assistant(s)")
                    if dependencies['kb_count'] > 0:
                        error_parts.append(
                            f"{dependencies['kb_count']} knowledge base(s)")

                    error_msg = f"User has dependencies: {', '.join(error_parts)}. Please delete or reassign these resources first."
                    logger.warning(
                        f"Cannot delete user {user_id} ({user_email}): {error_msg}")
                    return False, error_msg

                # Safe to delete - user is disabled and has no dependencies
                cursor.execute(
                    f"DELETE FROM {self.table_prefix}Creator_users WHERE id = ?",
                    (user_id,)
                )

                if cursor.rowcount > 0:
                    logger.info(
                        f"Successfully deleted disabled user {user_id} ({user_email}, {user_name})")
                    return True, None
                else:
                    logger.warning(f"No user deleted with id {user_id}")
                    return False, "User not found"

        except Exception as e:
            logger.error(f"Error deleting user {user_id}: {e}")
            return False, f"Database error: {str(e)}"
        finally:
            if connection:
                connection.close()

    def disable_users_bulk(self, user_ids: List[int]) -> Dict[str, Any]:
        """
        Disable multiple user accounts in a single transaction

        Args:
            user_ids: List of user IDs to disable

        Returns:
            Dict with success/failed lists and counts
        """
        connection = self.get_connection()
        if not connection:
            logger.error("Failed to get database connection")
            return {"success": [], "failed": user_ids, "already_disabled": []}

        results = {"success": [], "failed": [], "already_disabled": []}

        try:
            with connection:
                cursor = connection.cursor()
                current_time = int(time.time())

                for user_id in user_ids:
                    try:
                        # Check if user exists and current status
                        cursor.execute(
                            f"SELECT enabled FROM {self.table_prefix}Creator_users WHERE id = ?",
                            (user_id,)
                        )
                        row = cursor.fetchone()

                        if not row:
                            results["failed"].append(user_id)
                            continue

                        if row[0] == 0:  # Already disabled
                            results["already_disabled"].append(user_id)
                            continue

                        # Disable user
                        cursor.execute(
                            f"""UPDATE {self.table_prefix}Creator_users 
                                SET enabled = 0, updated_at = ? 
                                WHERE id = ?""",
                            (current_time, user_id)
                        )
                        results["success"].append(user_id)
                    except Exception as e:
                        logger.error(f"Error disabling user {user_id}: {e}")
                        results["failed"].append(user_id)

                logger.info(
                    f"Bulk disable: {len(results['success'])} successful, {len(results['failed'])} failed")

        except Exception as e:
            logger.error(f"Error in bulk disable: {e}")
            # Mark all as failed
            results["failed"].extend([uid for uid in user_ids if uid not in results["success"]
                                     and uid not in results["already_disabled"] and uid not in results["failed"]])
        finally:
            if connection:
                connection.close()

        return results

    def enable_users_bulk(self, user_ids: List[int]) -> Dict[str, Any]:
        """
        Enable multiple user accounts in a single transaction

        Args:
            user_ids: List of user IDs to enable

        Returns:
            Dict with success/failed lists and counts
        """
        connection = self.get_connection()
        if not connection:
            logger.error("Failed to get database connection")
            return {"success": [], "failed": user_ids, "already_enabled": []}

        results = {"success": [], "failed": [], "already_enabled": []}

        try:
            with connection:
                cursor = connection.cursor()
                current_time = int(time.time())

                for user_id in user_ids:
                    try:
                        # Check if user exists and current status
                        cursor.execute(
                            f"SELECT enabled FROM {self.table_prefix}Creator_users WHERE id = ?",
                            (user_id,)
                        )
                        row = cursor.fetchone()

                        if not row:
                            results["failed"].append(user_id)
                            continue

                        if row[0] == 1:  # Already enabled
                            results["already_enabled"].append(user_id)
                            continue

                        # Enable user
                        cursor.execute(
                            f"""UPDATE {self.table_prefix}Creator_users 
                                SET enabled = 1, updated_at = ? 
                                WHERE id = ?""",
                            (current_time, user_id)
                        )
                        results["success"].append(user_id)
                    except Exception as e:
                        logger.error(f"Error enabling user {user_id}: {e}")
                        results["failed"].append(user_id)

                logger.info(
                    f"Bulk enable: {len(results['success'])} successful, {len(results['failed'])} failed")

        except Exception as e:
            logger.error(f"Error in bulk enable: {e}")
            # Mark all as failed
            results["failed"].extend([uid for uid in user_ids if uid not in results["success"]
                                     and uid not in results["already_enabled"] and uid not in results["failed"]])
        finally:
            if connection:
                connection.close()

        return results

    def log_bulk_import(
        self,
        organization_id: int,
        admin_user_id: int,
        admin_email: str,
        operation_type: str,
        total_count: int,
        success_count: int,
        failure_count: int,
        details: Dict[str, Any]
    ) -> Optional[int]:
        """
        Log a bulk import operation to the database

        Args:
            organization_id: Organization ID
            admin_user_id: ID of the admin performing the operation
            admin_email: Email of the admin
            operation_type: Type of operation (user_creation, user_activation, user_deactivation)
            total_count: Total number of items processed
            success_count: Number of successful operations
            failure_count: Number of failed operations
            details: Additional details as JSON dict

        Returns:
            Log ID if successful, None if failed
        """
        connection = self.get_connection()
        if not connection:
            logger.error("Failed to get database connection")
            return None

        try:
            with connection:
                cursor = connection.cursor()
                current_time = int(time.time())

                cursor.execute(
                    f"""INSERT INTO {self.table_prefix}bulk_import_logs 
                        (organization_id, admin_user_id, admin_email, operation_type, 
                         total_count, success_count, failure_count, details, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        organization_id,
                        admin_user_id,
                        admin_email,
                        operation_type,
                        total_count,
                        success_count,
                        failure_count,
                        json.dumps(details),
                        current_time
                    )
                )

                log_id = cursor.lastrowid
                logger.info(
                    f"Logged bulk operation {operation_type} "
                    f"by {admin_email} (ID: {log_id})"
                )
                return log_id

        except sqlite3.Error as e:
            logger.error(f"Error logging bulk operation: {e}")
            return None
        finally:
            if connection:
                connection.close()

    def get_bulk_import_logs(
        self,
        organization_id: Optional[int] = None,
        admin_user_id: Optional[int] = None,
        limit: int = 50,
        offset: int = 0
    ) -> List[Dict[str, Any]]:
        """
        Retrieve bulk import logs

        Args:
            organization_id: Filter by organization (optional)
            admin_user_id: Filter by admin user (optional)
            limit: Maximum number of logs to return
            offset: Offset for pagination

        Returns:
            List of log dicts
        """
        connection = self.get_connection()
        if not connection:
            logger.error("Failed to get database connection")
            return []

        try:
            with connection:
                cursor = connection.cursor()

                # Build query with optional filters
                query = f"""
                    SELECT 
                        l.id,
                        l.organization_id,
                        l.admin_user_id,
                        l.admin_email,
                        l.operation_type,
                        l.total_count,
                        l.success_count,
                        l.failure_count,
                        l.details,
                        l.created_at,
                        o.name as organization_name,
                        u.user_name as admin_name
                    FROM {self.table_prefix}bulk_import_logs l
                    LEFT JOIN {self.table_prefix}organizations o ON l.organization_id = o.id
                    LEFT JOIN {self.table_prefix}Creator_users u ON l.admin_user_id = u.id
                    WHERE 1=1
                """
                params = []

                if organization_id is not None:
                    query += " AND l.organization_id = ?"
                    params.append(organization_id)

                if admin_user_id is not None:
                    query += " AND l.admin_user_id = ?"
                    params.append(admin_user_id)

                query += " ORDER BY l.created_at DESC LIMIT ? OFFSET ?"
                params.extend([limit, offset])

                cursor.execute(query, params)
                rows = cursor.fetchall()

                logs = []
                for row in rows:
                    logs.append({
                        'id': row[0],
                        'organization_id': row[1],
                        'admin_user_id': row[2],
                        'admin_email': row[3],
                        'operation_type': row[4],
                        'total_count': row[5],
                        'success_count': row[6],
                        'failure_count': row[7],
                        'details': json.loads(row[8]) if row[8] else {},
                        'created_at': row[9],
                        'organization_name': row[10],
                        'admin_name': row[11]
                    })

                return logs

        except sqlite3.Error as e:
            logger.error(f"Error retrieving bulk import logs: {e}")
            return []
        finally:
            if connection:
                connection.close()

    def update_model_permissions(self, user_data):
        #        logger.debug("Entering update_model_permissions method")
        #        logger.debug(f"Received user_data: {user_data}")
        try:
            connection = self.get_connection()
            logger.debug("Database connection established")

            with connection:
                cursor = connection.cursor()
                user_email = user_data['user_email']
                include_models = user_data['filter']['include']
                exclude_models = user_data['filter']['exclude']
#                logger.debug(f"Processing user_email: {user_email}")

                # First, remove all existing permissions for this user
                cursor.execute(
                    f"DELETE FROM {self.table_prefix}model_permissions WHERE user_email = ?", (user_email,))
#                logger.debug(
#                    f"Deleted existing permissions for user: {user_email}")

                # Insert 'include' permissions
                for model in include_models:
                    cursor.execute(f"""
                        INSERT INTO {self.table_prefix}model_permissions (user_email, model_name, access_type)
                        VALUES (?, ?, ?)
                    """, (user_email, model, 'include'))
                    logger.debug(
                        f"Inserted 'include' permission for model: {model}")

                # Insert 'exclude' permissions
                for model in exclude_models:
                    cursor.execute(f"""
                        INSERT INTO {self.table_prefix}model_permissions (user_email, model_name, access_type)
                        VALUES (?, ?, ?)
                    """, (user_email, model, 'exclude'))
#                    logger.debug(
#                        f"Inserted 'exclude' permission for model: {model}")

            logger.debug(f"Changes committed to database")

        except sqlite3.Error as e:
            logger.error(f"Error occurred: {e}")

        finally:
            if connection:
                connection.close()
#                logger.debug("SQLite connection closed")

    def get_model_permissions(self, user_email):
        try:
            connection = self.get_connection()

            with connection:
                cursor = connection.cursor()
                cursor.execute(f"""
                    SELECT model_name, access_type
                    FROM {self.table_prefix}model_permissions
                    WHERE user_email = ?
                """, (user_email,))

                permissions = cursor.fetchall()

                return [
                    {"model_name": model_name, "access_type": access_type}
                    for model_name, access_type in permissions
                ]

        except sqlite3.Error as e:
            logger.error(f"Error: {e}")
            return None

        finally:
            if connection:
                connection.close()

    def filter_models(self, email: str, models: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """
        Filter models based on user permissions.

        Args:
            email: User's email address
            models: List of model dictionaries to filter

        Returns:
            List of filtered model dictionaries
        """
        try:
            user_filters = self.get_model_permissions(email)
            if user_filters is None:
                logger.warning(
                    f"No permissions found for user {email}, returning unfiltered models")
                return models
            logger.debug(f"Applying filter for user: {user_filters}")

            include_models = [f['model_name']
                              for f in user_filters if f['access_type'] == 'include']
            exclude_models = [f['model_name']
                              for f in user_filters if f['access_type'] == 'exclude']

            filtered_models = []
            for model in models:
                model_id = model['id'] if isinstance(model, dict) else model
                if model_id in include_models:
                    filtered_models.append(model)
                elif any(model_id.startswith(exclude) for exclude in exclude_models):
                    pass
                elif "*" in exclude_models:
                    pass
                else:
                    filtered_models.append(model)

#            logger.debug(f"Filtered models: {filtered_models}")
            return filtered_models
        except Exception as e:
            logger.error(f"Error in filter_models: {str(e)}")
            raise

    def get_creator_users(self) -> List[Dict]:
        """
        Get all creator users with their organization information

        Returns:
            List[Dict]: List of creator users with their details and organization info
        """
        connection = self.get_connection()
        if not connection:
            logger.error("Could not establish database connection")
            return None

        try:
            with connection:
                cursor = connection.cursor()
                cursor.execute(f"""
                    SELECT u.id, u.user_email, u.user_name, u.user_config, u.organization_id,
                           o.name as org_name, o.slug as org_slug, o.is_system,
                           COALESCE(r.role, 'member') as org_role, u.user_type, u.enabled,
                           u.lti_user_id, u.auth_provider, u.role
                    FROM {self.table_prefix}Creator_users u
                    LEFT JOIN {self.table_prefix}organizations o ON u.organization_id = o.id
                    LEFT JOIN {self.table_prefix}organization_roles r ON u.id = r.user_id AND r.organization_id = u.organization_id
                    ORDER BY u.id
                """)

                rows = cursor.fetchall()
                users = []
                for row in rows:
                    user_config = json.loads(row[3]) if row[3] else {}
                    users.append({
                        'id': row[0],
                        'email': row[1],
                        'name': row[2],
                        'user_config': user_config,
                        'organization_id': row[4],
                        'organization': {
                            'name': row[5],
                            'slug': row[6],
                            'is_system': bool(row[7]) if row[7] is not None else False
                        },
                        'organization_role': row[8],
                        'user_type': row[9] if len(row) > 9 else 'creator',
                        'enabled': bool(row[10]) if len(row) > 10 else True,
                        'lti_user_id': row[11] if len(row) > 11 else None,
                        'auth_provider': row[12] if len(row) > 12 else 'password',
                        'role': row[13] if len(row) > 13 else 'user'
                    })
                return users

        except sqlite3.Error as e:
            logger.error(f"Database error in get_creator_users: {e}")
            return None
        except Exception as e:
            logger.error(f"Unexpected error in get_creator_users: {e}")
            return None
        finally:
            connection.close()
            logger.debug("Database connection closed")

    def get_creator_user_by_token(self, token: str) -> Optional[Dict[str, Any]]:
        """
        Get creator user details by JWT token

        Args:
            token (str): JWT token to verify

        Returns:
            Optional[Dict]: User details if token is valid, None otherwise
        """
        try:
            # Decode JWT token
            payload = jwt.decode(token, os.getenv(
                'JWT_SECRET_KEY', 'your-secret-key'), algorithms=['HS256'])
            user_email = payload.get('email')

            if not user_email:
                return None

            # Get user details from database
            return self.get_creator_user_by_email(user_email)

        except jwt.InvalidTokenError:
            logger.error("Invalid JWT token")
            return None
        except Exception as e:
            logger.error(f"Error verifying token: {e}")
            return None
