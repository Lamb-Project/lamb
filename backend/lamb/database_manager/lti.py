"""LTI users, LTI 1.1 publication lookups, LTI creator keys and LTI creator users.

Part of LambDatabaseManager (lamb.database_manager); see the package docstring.
"""
import sqlite3
from ..lamb_classes import LTIUser
import json
import time
from typing import Optional, Dict, Any
from ..owi_bridge.owi_users import OwiUserManager
from lamb.logging_config import get_logger

# The logger of lamb.database_manager: records keep the name they had before the split.
logger = get_logger("lamb.database_manager", component="DB")


class LtiMixin:
    def create_lti_user(self, lti_user: LTIUser):
        connection = self.get_connection()
        if connection:
            try:
                with connection:
                    cursor = connection.cursor()
                    cursor.execute(f"""
                        INSERT INTO {self.table_prefix}lti_users 
                        (assistant_id, assistant_name, group_id, group_name, assistant_owner,
                         user_email, user_name, user_display_name, lti_context_id, lti_app_id)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """, (lti_user.assistant_id, lti_user.assistant_name, lti_user.group_id,
                          lti_user.group_name, lti_user.assistant_owner, lti_user.user_email,
                          lti_user.user_name, lti_user.user_display_name,
                          lti_user.lti_context_id, lti_user.lti_app_id))
                    logger.info(
                        f"LTI user {lti_user.user_email} created with id: {cursor.lastrowid}")
                    return cursor.lastrowid
            except sqlite3.Error as e:
                logger.error(f"Error creating LTI user: {e}")
                return None
            finally:
                connection.close()
   #             logger.debug("Database connection closed")
        return None

    def get_lti_user_by_email(self, user_email):
        connection = self.get_connection()
        if connection:
            try:
                with connection:
                    cursor = connection.cursor()
                    cursor.execute(
                        f"SELECT * FROM {self.table_prefix}lti_users WHERE user_email = ?", (user_email,))
                    user_data = cursor.fetchone()

                    if user_data:
                        # Get column names
                        cursor.execute(
                            f"PRAGMA table_info({self.table_prefix}lti_users)")
                        columns = [column[1] for column in cursor.fetchall()]

                        # Create a dictionary mapping column names to values
                        user_dict = dict(zip(columns, user_data))
                        return {
                            'id': user_dict['id'],
                            'assistant_id': user_dict['assistant_id'],
                            'assistant_name': user_dict['assistant_name'],
                            'group_id': user_dict['group_id'],
                            'group_name': user_dict['group_name'],
                            'assistant_owner': user_dict['assistant_owner'],
                            'user_email': user_dict['user_email'],
                            'user_name': user_dict['user_name'],
                            'user_display_name': user_dict['user_display_name'],
                            'lti_context_id': user_dict['lti_context_id'],
                            'lti_app_id': user_dict['lti_app_id']
                        }
                    return None
            except sqlite3.Error as e:
                logger.error(f"Error getting LTI user: {e}")
                return None
            finally:
                connection.close()
        return None

    def get_lti_users_by_assistant_id(self, assistant_id: str) -> list[LTIUser]:
        connection = self.get_connection()
        if connection:
            try:
                with connection:
                    cursor = connection.cursor()
                    cursor.execute(
                        f"SELECT * FROM {self.table_prefix}lti_users WHERE assistant_id = ?", (assistant_id,))
                    rows = cursor.fetchall()

                    # Get column names
                    cursor.execute(
                        f"PRAGMA table_info({self.table_prefix}lti_users)")
                    columns = [column[1] for column in cursor.fetchall()]

                    users = []
                    for row in rows:
                        # Create a dictionary mapping column names to values
                        user_dict = dict(zip(columns, row))
                        users.append({
                            'id': user_dict['id'],
                            'assistant_id': user_dict['assistant_id'],
                            'user_email': user_dict['user_email'],
                            'owner': user_dict['owner'],
                            'user_display_name': user_dict['user_display_name'],
                            'lti_context_id': user_dict['lti_context_id'],
                            'lti_app_id': user_dict['lti_app_id']
                        })
                    return users
            except sqlite3.Error as e:
                logger.error(
                    f"Database error when fetching LTI users by assistant_id: {e}")
                raise e
            finally:
                connection.close()
        return []

    def get_published_assistant_by_oauth_consumer(self, oauth_consumer_name: str) -> Optional[Dict]:
        """Get published assistant by oauth_consumer_name"""
        connection = self.get_connection()
        if connection:
            try:
                with connection:
                    cursor = connection.cursor()
                    cursor.execute(
                        f"SELECT * FROM {self.table_prefix}assistant_publish WHERE oauth_consumer_name = ?",
                        (oauth_consumer_name,)
                    )
                    result = cursor.fetchone()

                    if result:
                        # Get column names - Use cursor.description after fetchone
                        columns = [column[0] for column in cursor.description]

                        # Create a dictionary mapping column names to values
                        return dict(zip(columns, result))
                    return None

            except sqlite3.Error as e:
                logger.error(f"Error getting published assistant: {e}")
                return None
            finally:
                connection.close()
        return None

    def get_organization_by_lti_consumer_key(self, oauth_consumer_key: str) -> Optional[Dict[str, Any]]:
        """
        Get organization by LTI creator consumer key.
        
        Args:
            oauth_consumer_key: The OAuth consumer key to look up
            
        Returns:
            Organization dict with LTI key info if found, None otherwise
        """
        connection = self.get_connection()
        if not connection:
            logger.error("Could not establish database connection")
            return None

        try:
            with connection:
                cursor = connection.cursor()
                cursor.execute(f"""
                    SELECT o.id, o.slug, o.name, o.is_system, o.status, o.config,
                           k.oauth_consumer_key, k.oauth_consumer_secret, k.enabled as lti_enabled
                    FROM {self.table_prefix}lti_creator_keys k
                    JOIN {self.table_prefix}organizations o ON k.organization_id = o.id
                    WHERE k.oauth_consumer_key = ? AND k.enabled = 1
                """, (oauth_consumer_key,))

                result = cursor.fetchone()
                if not result:
                    return None

                return {
                    'id': result[0],
                    'slug': result[1],
                    'name': result[2],
                    'is_system': bool(result[3]),
                    'status': result[4],
                    'config': json.loads(result[5]) if result[5] else {},
                    'lti_creator': {
                        'oauth_consumer_key': result[6],
                        'oauth_consumer_secret': result[7],
                        'enabled': bool(result[8])
                    }
                }

        except sqlite3.Error as e:
            logger.error(f"Database error in get_organization_by_lti_consumer_key: {e}")
            return None
        finally:
            if connection:
                connection.close()

    def get_lti_creator_key(self, organization_id: int) -> Optional[Dict[str, Any]]:
        """
        Get LTI creator key config for an organization.
        
        Args:
            organization_id: The organization ID
            
        Returns:
            LTI key config dict if found, None otherwise
        """
        connection = self.get_connection()
        if not connection:
            logger.error("Could not establish database connection")
            return None

        try:
            with connection:
                cursor = connection.cursor()
                cursor.execute(f"""
                    SELECT id, organization_id, oauth_consumer_key, oauth_consumer_secret, 
                           enabled, created_at, updated_at
                    FROM {self.table_prefix}lti_creator_keys
                    WHERE organization_id = ?
                """, (organization_id,))

                result = cursor.fetchone()
                if not result:
                    return None

                return {
                    'id': result[0],
                    'organization_id': result[1],
                    'oauth_consumer_key': result[2],
                    'oauth_consumer_secret': result[3],
                    'enabled': bool(result[4]),
                    'created_at': result[5],
                    'updated_at': result[6]
                }

        except sqlite3.Error as e:
            logger.error(f"Database error in get_lti_creator_key: {e}")
            return None
        finally:
            if connection:
                connection.close()

    def create_lti_creator_key(self, organization_id: int, oauth_consumer_key: str, 
                                oauth_consumer_secret: str, enabled: bool = True) -> Optional[int]:
        """
        Create LTI creator key for an organization.
        
        Args:
            organization_id: The organization ID
            oauth_consumer_key: The OAuth consumer key (must be unique)
            oauth_consumer_secret: The OAuth consumer secret
            enabled: Whether the key is enabled (default True)
            
        Returns:
            Key ID if created, None if failed (e.g., duplicate key)
        """
        connection = self.get_connection()
        if not connection:
            logger.error("Could not establish database connection")
            return None

        try:
            now = int(time.time())
            with connection:
                cursor = connection.cursor()
                cursor.execute(f"""
                    INSERT INTO {self.table_prefix}lti_creator_keys 
                    (organization_id, oauth_consumer_key, oauth_consumer_secret, enabled, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                """, (organization_id, oauth_consumer_key, oauth_consumer_secret, enabled, now, now))
                
                key_id = cursor.lastrowid
                logger.info(f"Created LTI creator key for org {organization_id}: {oauth_consumer_key}")
                return key_id

        except sqlite3.IntegrityError as e:
            logger.warning(f"LTI creator key already exists or constraint violated: {e}")
            return None
        except sqlite3.Error as e:
            logger.error(f"Database error in create_lti_creator_key: {e}")
            return None
        finally:
            if connection:
                connection.close()

    def update_lti_creator_key(self, organization_id: int, oauth_consumer_key: str = None,
                                oauth_consumer_secret: str = None, enabled: bool = None) -> bool:
        """
        Update LTI creator key for an organization.
        
        Args:
            organization_id: The organization ID
            oauth_consumer_key: New OAuth consumer key (optional)
            oauth_consumer_secret: New OAuth consumer secret (optional)
            enabled: Whether the key is enabled (optional)
            
        Returns:
            True if updated, False otherwise
        """
        connection = self.get_connection()
        if not connection:
            logger.error("Could not establish database connection")
            return False

        try:
            now = int(time.time())
            updates = []
            params = []
            
            if oauth_consumer_key is not None:
                updates.append("oauth_consumer_key = ?")
                params.append(oauth_consumer_key)
            if oauth_consumer_secret is not None:
                updates.append("oauth_consumer_secret = ?")
                params.append(oauth_consumer_secret)
            if enabled is not None:
                updates.append("enabled = ?")
                params.append(enabled)
            
            if not updates:
                return True  # Nothing to update
            
            updates.append("updated_at = ?")
            params.append(now)
            params.append(organization_id)
            
            with connection:
                cursor = connection.cursor()
                cursor.execute(f"""
                    UPDATE {self.table_prefix}lti_creator_keys 
                    SET {', '.join(updates)}
                    WHERE organization_id = ?
                """, params)
                
                if cursor.rowcount > 0:
                    logger.info(f"Updated LTI creator key for org {organization_id}")
                    return True
                return False

        except sqlite3.IntegrityError as e:
            logger.warning(f"LTI creator key update failed (constraint violation): {e}")
            return False
        except sqlite3.Error as e:
            logger.error(f"Database error in update_lti_creator_key: {e}")
            return False
        finally:
            if connection:
                connection.close()

    def delete_lti_creator_key(self, organization_id: int) -> bool:
        """
        Delete LTI creator key for an organization.
        
        Args:
            organization_id: The organization ID
            
        Returns:
            True if deleted, False otherwise
        """
        connection = self.get_connection()
        if not connection:
            logger.error("Could not establish database connection")
            return False

        try:
            with connection:
                cursor = connection.cursor()
                cursor.execute(f"""
                    DELETE FROM {self.table_prefix}lti_creator_keys 
                    WHERE organization_id = ?
                """, (organization_id,))
                
                if cursor.rowcount > 0:
                    logger.info(f"Deleted LTI creator key for org {organization_id}")
                    return True
                return False

        except sqlite3.Error as e:
            logger.error(f"Database error in delete_lti_creator_key: {e}")
            return False
        finally:
            if connection:
                connection.close()

    def get_creator_user_by_lti(self, organization_id: int, lti_user_id: str) -> Optional[Dict[str, Any]]:
        """
        Get creator user by organization ID and LTI user ID.
        
        Args:
            organization_id: The organization ID
            lti_user_id: The LTI user ID from LMS
            
        Returns:
            User dict if found, None otherwise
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
                    WHERE organization_id = ? AND lti_user_id = ?
                """, (organization_id, lti_user_id))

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
                    'enabled': bool(result[6]),
                    'lti_user_id': result[7],
                    'auth_provider': result[8],
                    'password_hash': result[9] if len(result) > 9 else None,
                    'role': result[10] if len(result) > 10 else 'user'
                }

        except sqlite3.Error as e:
            logger.error(f"Database error in get_creator_user_by_lti: {e}")
            return None
        finally:
            if connection:
                connection.close()

    def create_lti_creator_user(self, organization_id: int, lti_user_id: str,
                                 user_email: str, user_name: str, allow_system: bool = False) -> Optional[int]:
        """
        Create a new LTI creator user.
        
        LTI creator users:
        - Have auth_provider = 'lti_creator'
        - Have user_type = 'creator' (can use creator interface)
        - Cannot have their password changed
        - Are identified by (organization_id, lti_user_id)
        
        Args:
            organization_id: The organization ID
            allow_system: accept the system organization. Only a creator code does (a small
                installation may have no other organization); the LTI Creator tool never does.
            lti_user_id: The LTI user ID from LMS
            user_email: Generated email for the user
            user_name: Display name from LMS
            
        Returns:
            User ID if created, None if failed
        """
        # Check org is not system
        org = self.get_organization_by_id(organization_id)
        if not org:
            logger.error(f"Organization {organization_id} not found")
            return None
        if org.get('is_system') and not allow_system:
            logger.error("Cannot create LTI creator user in system organization")
            return None

        connection = self.get_connection()
        if not connection:
            logger.error("Could not establish database connection")
            return None

        try:
            # First check if user already exists
            existing = self.get_creator_user_by_lti(organization_id, lti_user_id)
            if existing:
                logger.warning(f"LTI creator user already exists for org {organization_id}, lti_user_id {lti_user_id}")
                return existing['id']

            # Also check by email
            existing_by_email = self.get_creator_user_by_email(user_email)
            if existing_by_email:
                logger.warning(f"User with email {user_email} already exists")
                return None

            # Create OWI user (with random password since LTI users don't use password)
            import secrets
            random_password = secrets.token_urlsafe(32)
            
            owi_manager = OwiUserManager()
            owi_user = owi_manager.get_user_by_email(user_email)
            
            if not owi_user:
                logger.debug(f"Creating OWI user for LTI creator: {user_email}")
                owi_user = owi_manager.create_user(
                    name=user_name,
                    email=user_email,
                    password=random_password,
                    role="user"
                )
                if not owi_user:
                    logger.error(f"Failed to create OWI user for LTI creator: {user_email}")
                    return None

            # Create the creator user (password_hash NULL for LTI users, role defaults to 'user')
            now = int(time.time())
            user_id = None
            with connection:
                cursor = connection.cursor()
                cursor.execute(f"""
                    INSERT INTO {self.table_prefix}Creator_users
                    (organization_id, user_email, user_name, user_type, user_config,
                     lti_user_id, auth_provider, enabled, password_hash, role, created_at, updated_at)
                    VALUES (?, ?, ?, 'creator', '{{}}', ?, 'lti_creator', 1, NULL, 'user', ?, ?)
                """, (organization_id, user_email, user_name, lti_user_id, now, now))

                user_id = cursor.lastrowid
                logger.info(f"Created LTI creator user {user_email} (ID: {user_id}) for org {organization_id}")

        except sqlite3.IntegrityError as e:
            logger.warning(f"LTI creator user creation failed (constraint violation): {e}")
            return None
        except sqlite3.Error as e:
            logger.error(f"Database error in create_lti_creator_user: {e}")
            return None
        finally:
            if connection:
                connection.close()
        
        # Assign member role AFTER connection is closed to avoid "database is locked" error
        # (assign_organization_role creates its own connection)
        if user_id:
            self.assign_organization_role(organization_id, user_id, 'member')
            return user_id
        
        return None
