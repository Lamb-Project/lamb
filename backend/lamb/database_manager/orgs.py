"""Organizations, organization roles, membership and signup keys.

Part of LambDatabaseManager (lamb.database_manager); see the package docstring.
"""
import sqlite3
import json
import time
from typing import Optional, List, Dict, Any
from ..owi_bridge.owi_users import OwiUserManager
from lamb.logging_config import get_logger

# The logger of lamb.database_manager: records keep the name they had before the split.
logger = get_logger("lamb.database_manager", component="DB")


class OrgsMixin:
    def create_organization(self, slug: str, name: str, is_system: bool = False,
                            config: Dict[str, Any] = None, status: str = "active") -> Optional[int]:
        """Create a new organization"""
        connection = self.get_connection()
        if not connection:
            return None

        try:
            with connection:
                cursor = connection.cursor()
                now = int(time.time())

                # Set default config if none provided
                if config is None:
                    # Inherit from system organization baseline (includes assistant_defaults)
                    config = self.get_system_org_config_as_baseline()
                else:
                    # If provided config lacks assistant_defaults, seed from system baseline or defaults file
                    if not isinstance(config.get('assistant_defaults'), dict):
                        # Prefer system baseline when available
                        system_cfg = self.get_system_org_config_as_baseline()
                        if isinstance(system_cfg.get('assistant_defaults'), dict):
                            config['assistant_defaults'] = system_cfg['assistant_defaults'].copy(
                            )
                        else:
                            # Fallback to loading from file
                            config['assistant_defaults'] = self._load_assistant_defaults_from_file(
                            )

                    # Ensure both global models exist if not provided
                    if 'setups' in config and 'default' in config['setups']:
                        system_cfg = self.get_system_org_config_as_baseline()
                        if 'setups' in system_cfg and 'default' in system_cfg['setups']:
                            # Inherit global_default_model
                            if 'global_default_model' not in config['setups']['default']:
                                config['setups']['default']['global_default_model'] = system_cfg['setups']['default'].get(
                                    'global_default_model', {
                                        "provider": "", "model": ""}
                                )
                            # Inherit small_fast_model
                            if 'small_fast_model' not in config['setups']['default']:
                                config['setups']['default']['small_fast_model'] = system_cfg['setups']['default'].get(
                                    'small_fast_model', {
                                        "provider": "", "model": ""}
                                )

                cursor.execute(f"""
                    INSERT INTO {self.table_prefix}organizations 
                    (slug, name, is_system, status, config, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                """, (slug, name, is_system, status, json.dumps(config), now, now))

                org_id = cursor.lastrowid
                logger.info(f"Organization '{name}' created with id: {org_id}")
                return org_id

        except sqlite3.Error as e:
            logger.error(f"Error creating organization: {e}")
            return None
        finally:
            connection.close()

    def create_organization_with_admin(self, slug: str, name: str, admin_user_id: int = None,
                                       signup_enabled: bool = False, signup_key: str = None,
                                       use_system_baseline: bool = True,
                                       config: Dict[str, Any] = None) -> Optional[int]:
        """
        Create a new organization with optional admin user assignment and signup configuration

        Args:
            slug: URL-friendly organization identifier
            name: Organization display name
            admin_user_id: ID of user from system org to become org admin (optional — if None, org is created without an admin)
            signup_enabled: Whether signup is enabled for this organization
            signup_key: Unique signup key for organization-specific signup
            use_system_baseline: Whether to copy system org config as baseline
            config: Custom config (overrides system baseline if provided)

        Returns:
            Organization ID if successful, None otherwise
        """
        connection = self.get_connection()
        if not connection:
            return None

        try:
            # Validate signup key if provided
            if signup_key:
                is_valid, error_msg = self.validate_signup_key_format(
                    signup_key)
                if not is_valid:
                    logger.error(f"Invalid signup key format: {error_msg}")
                    return None

                if not self.validate_signup_key_uniqueness(signup_key):
                    logger.error(f"Signup key '{signup_key}' already exists")
                    return None

            # Validate admin user if provided
            admin_user = None
            if admin_user_id is not None:
                admin_user = self.get_creator_user_by_id(admin_user_id)
                if not admin_user:
                    logger.error(f"Admin user {admin_user_id} not found")
                    return None

                system_org = self.get_organization_by_slug("lamb")
                if not system_org or admin_user['organization_id'] != system_org['id']:
                    logger.error(
                        f"Admin user {admin_user_id} is not in system organization")
                    return None

                # Check if user is currently an admin in the system organization
                current_role = self.get_user_organization_role(
                    admin_user_id, system_org['id'])
                if current_role == "admin":
                    logger.error(
                        f"User {admin_user_id} is a system admin and cannot be assigned to a new organization")
                    return None

            with connection:
                cursor = connection.cursor()
                now = int(time.time())

                # Prepare organization configuration
                if config is None:
                    if use_system_baseline:
                        config = self.get_system_org_config_as_baseline()
                    else:
                        config = self._get_default_org_config()

                # Configure signup settings
                if 'features' not in config:
                    config['features'] = {}
                config['features']['signup_enabled'] = signup_enabled
                if signup_enabled and signup_key:
                    config['features']['signup_key'] = signup_key.strip()
                elif 'signup_key' in config['features']:
                    del config['features']['signup_key']

                # Add creation metadata
                if 'metadata' not in config:
                    config['metadata'] = {}
                config['metadata']['created_by_system_admin'] = True
                if admin_user is not None:
                    config['metadata']['admin_user_id'] = admin_user_id
                    config['metadata']['admin_user_email'] = admin_user['user_email']

                # Create organization
                cursor.execute(f"""
                    INSERT INTO {self.table_prefix}organizations 
                    (slug, name, is_system, status, config, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                """, (slug, name, False, "active", json.dumps(config), now, now))

                org_id = cursor.lastrowid
                logger.info(f"Organization '{name}' created with id: {org_id}")

                # If admin user provided, move them to the new org and assign admin role
                if admin_user_id is not None:
                    # Move admin user to new organization
                    cursor.execute(f"""
                        UPDATE {self.table_prefix}Creator_users
                        SET organization_id = ?, updated_at = ?
                        WHERE id = ?
                    """, (org_id, now, admin_user_id))

                    if cursor.rowcount == 0:
                        logger.error(
                            f"Failed to move admin user to new organization")
                        return None

                    # Assign admin role to user in new organization
                    cursor.execute(f"""
                        INSERT OR REPLACE INTO {self.table_prefix}organization_roles
                        (organization_id, user_id, role, created_at, updated_at)
                        VALUES (?, ?, ?, ?, ?)
                    """, (org_id, admin_user_id, "admin", now, now))

                    logger.info(
                        f"Assigned role 'admin' to user {admin_user_id} in organization {org_id}")
                    logger.info(
                        f"User {admin_user['user_email']} assigned as admin of organization '{name}'")
                else:
                    logger.info(
                        f"Organization '{name}' created without an admin. An admin can be assigned later.")

                return org_id

        except sqlite3.Error as e:
            logger.error(f"Error creating organization with admin: {e}")
            return None
        finally:
            connection.close()

    def get_organization_by_id(self, org_id: int) -> Optional[Dict[str, Any]]:
        """Get organization by ID"""
        connection = self.get_connection()
        if not connection:
            return None

        try:
            with connection:
                cursor = connection.cursor()
                cursor.execute(f"""
                    SELECT id, slug, name, is_system, status, config, created_at, updated_at
                    FROM {self.table_prefix}organizations
                    WHERE id = ?
                """, (org_id,))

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
                    'created_at': result[6],
                    'updated_at': result[7]
                }

        except sqlite3.Error as e:
            logger.error(f"Error getting organization by ID: {e}")
            return None
        finally:
            connection.close()

    def get_organization_by_slug(self, slug: str) -> Optional[Dict[str, Any]]:
        """Get organization by slug"""
        connection = self.get_connection()
        if not connection:
            return None

        try:
            with connection:
                cursor = connection.cursor()
                cursor.execute(f"""
                    SELECT id, slug, name, is_system, status, config, created_at, updated_at
                    FROM {self.table_prefix}organizations
                    WHERE slug = ?
                """, (slug,))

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
                    'created_at': result[6],
                    'updated_at': result[7]
                }

        except sqlite3.Error as e:
            logger.error(f"Error getting organization by slug: {e}")
            return None
        finally:
            connection.close()

    def update_organization(self, org_id: int, name: str = None, status: str = None,
                            config: Dict[str, Any] = None) -> bool:
        """Update organization details"""
        connection = self.get_connection()
        if not connection:
            return False

        try:
            with connection:
                cursor = connection.cursor()
                now = int(time.time())

                # Build update query dynamically
                updates = []
                params = []

                if name is not None:
                    updates.append("name = ?")
                    params.append(name)

                if status is not None:
                    updates.append("status = ?")
                    params.append(status)

                if config is not None:
                    updates.append("config = ?")
                    params.append(json.dumps(config))

                updates.append("updated_at = ?")
                params.append(now)

                params.append(org_id)

                query = f"""
                    UPDATE {self.table_prefix}organizations
                    SET {', '.join(updates)}
                    WHERE id = ?
                """

                cursor.execute(query, params)
                return cursor.rowcount > 0

        except sqlite3.Error as e:
            logger.error(f"Error updating organization: {e}")
            return False
        finally:
            connection.close()

    def update_organization_config(self, org_id: int, config: Dict[str, Any]) -> bool:
        """Update organization configuration"""
        return self.update_organization(org_id, config=config)

    def delete_organization(self, org_id: int) -> bool:
        """Delete an organization (cannot delete system organization)"""
        connection = self.get_connection()
        if not connection:
            return False

        try:
            with connection:
                cursor = connection.cursor()

                # Check if it's a system organization
                cursor.execute(f"""
                    SELECT is_system FROM {self.table_prefix}organizations WHERE id = ?
                """, (org_id,))

                result = cursor.fetchone()
                if result and result[0]:
                    logger.error("Cannot delete system organization")
                    return False

                # Explicitly delete related records in dependency order before
                # deleting the organization.  Several child tables reference
                # LAMB_organizations without ON DELETE CASCADE, so the DELETE
                # below would raise a FOREIGN KEY constraint error without
                # these explicit cleanups.

                # 1. usage_logs references organizations, assistants and users –
                #    must be deleted first so later steps can remove assistants/users.
                cursor.execute(f"""
                    DELETE FROM {self.table_prefix}usage_logs
                    WHERE organization_id = ?
                """, (org_id,))

                # 2. lti_activities (child tables lti_activity_assistants and
                #    lti_activity_users carry ON DELETE CASCADE so they follow).
                cursor.execute(f"""
                    DELETE FROM {self.table_prefix}lti_activities
                    WHERE organization_id = ?
                """, (org_id,))

                # 3. assistants (assistant_publish, assistant_shares and
                #    lamb_chats all carry ON DELETE CASCADE and follow).
                cursor.execute(f"""
                    DELETE FROM {self.table_prefix}assistants
                    WHERE organization_id = ?
                """, (org_id,))

                # 4. Creator_users — move them to the system org rather than
                #    deleting them, so users survive organization deletion.
                cursor.execute(f"""
                    SELECT id FROM {self.table_prefix}organizations
                    WHERE is_system = 1 LIMIT 1
                """)
                sys_row = cursor.fetchone()
                system_org_id = sys_row[0] if sys_row else None
                cursor.execute(f"""
                    UPDATE {self.table_prefix}Creator_users
                    SET organization_id = ?, updated_at = ?
                    WHERE organization_id = ?
                """, (system_org_id, int(time.time()), org_id))

                # 5. collections
                cursor.execute(f"""
                    DELETE FROM {self.table_prefix}collections
                    WHERE organization_id = ?
                """, (org_id,))

                # 6. Delete organization itself (remaining FK children such as
                #    organization_roles, rubrics, prompt_templates, kb_registry,
                #    bulk_import_logs and lti_creator_keys carry ON DELETE CASCADE).
                cursor.execute(f"""
                    DELETE FROM {self.table_prefix}organizations WHERE id = ?
                """, (org_id,))

                return cursor.rowcount > 0

        except sqlite3.Error as e:
            logger.error(f"Error deleting organization: {e}")
            return False
        finally:
            connection.close()

    def list_organizations(self, status: str = None) -> List[Dict[str, Any]]:
        """List all organizations, optionally filtered by status"""
        connection = self.get_connection()
        if not connection:
            return []

        try:
            with connection:
                cursor = connection.cursor()

                if status:
                    query = f"""
                        SELECT id, slug, name, is_system, status, config, created_at, updated_at
                        FROM {self.table_prefix}organizations
                        WHERE status = ?
                        ORDER BY created_at DESC
                    """
                    cursor.execute(query, (status,))
                else:
                    query = f"""
                        SELECT id, slug, name, is_system, status, config, created_at, updated_at
                        FROM {self.table_prefix}organizations
                        ORDER BY created_at DESC
                    """
                    cursor.execute(query)

                organizations = []
                for row in cursor.fetchall():
                    organizations.append({
                        'id': row[0],
                        'slug': row[1],
                        'name': row[2],
                        'is_system': bool(row[3]),
                        'status': row[4],
                        'config': json.loads(row[5]) if row[5] else {},
                        'created_at': row[6],
                        'updated_at': row[7]
                    })

                return organizations

        except sqlite3.Error as e:
            logger.error(f"Error listing organizations: {e}")
            return []
        finally:
            connection.close()

    def assign_organization_role(self, organization_id: int, user_id: int, role: str) -> bool:
        """Assign a role to a user in an organization"""
        connection = self.get_connection()
        if not connection:
            return False

        try:
            with connection:
                cursor = connection.cursor()
                now = int(time.time())

                # Insert or update role
                cursor.execute(f"""
                    INSERT OR REPLACE INTO {self.table_prefix}organization_roles
                    (organization_id, user_id, role, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                """, (organization_id, user_id, role, now, now))

                logger.info(
                    f"Assigned role '{role}' to user {user_id} in organization {organization_id}")
                return True

        except sqlite3.Error as e:
            logger.error(f"Error assigning organization role: {e}")
            return False
        finally:
            connection.close()

    def count_organization_resources(self, organization_id: int) -> Dict[str, int]:
        """Number of users, assistants and knowledge bases of an organization."""
        connection = self.get_connection()
        if not connection:
            raise RuntimeError("Database connection failed")
        try:
            cursor = connection.cursor()
            counts = {}
            for key, table in (('users_count', f"{self.table_prefix}Creator_users"),
                               ('assistants_count', self._get_table_name('assistants')),
                               ('collections_count', f"{self.table_prefix}kb_registry")):
                cursor.execute(f"SELECT COUNT(*) FROM {table} WHERE organization_id = ?", (organization_id,))
                counts[key] = cursor.fetchone()[0]
            return counts
        finally:
            connection.close()

    def get_organization_users(self, organization_id: int) -> List[Dict[str, Any]]:
        """Get all users in an organization with their roles"""
        connection = self.get_connection()
        if not connection:
            return []

        try:
            with connection:
                cursor = connection.cursor()
                # Use LEFT JOIN to include users who might not have explicit roles yet
                # For users without explicit roles, default to 'member'
                cursor.execute(f"""
                    SELECT u.id, u.user_email, u.user_name, 
                           COALESCE(r.role, 'member') as role, 
                           COALESCE(r.created_at, u.created_at) as joined_at,
                           u.user_type, u.auth_provider, u.lti_user_id, u.user_config
                    FROM {self.table_prefix}Creator_users u
                    LEFT JOIN {self.table_prefix}organization_roles r ON u.id = r.user_id AND r.organization_id = ?
                    WHERE u.organization_id = ?
                    ORDER BY joined_at
                """, (organization_id, organization_id))

                users = []
                for row in cursor.fetchall():
                    users.append({
                        'id': row[0],
                        'email': row[1],
                        'name': row[2],
                        'role': row[3],
                        'joined_at': row[4],
                        'user_type': row[5],
                        'auth_provider': row[6] or 'password',
                        'lti_user_id': row[7],
                        'user_config': row[8]
                    })

                return users

        except sqlite3.Error as e:
            logger.error(f"Error getting organization users: {e}")
            return []
        finally:
            connection.close()

    def get_user_organizations(self, user_id: int) -> List[Dict[str, Any]]:
        """Get all organizations a user belongs to"""
        connection = self.get_connection()
        if not connection:
            return []

        try:
            with connection:
                cursor = connection.cursor()
                cursor.execute(f"""
                    SELECT o.id, o.slug, o.name, o.is_system, o.status,
                           ur.role, o.created_at, o.updated_at
                    FROM {self.table_prefix}organizations o
                    JOIN {self.table_prefix}organization_roles ur ON o.id = ur.organization_id
                    WHERE ur.user_id = ?
                    ORDER BY o.is_system DESC, o.name
                """, (user_id,))

                results = cursor.fetchall()
                organizations = []
                for row in results:
                    organizations.append({
                        'id': row[0],
                        'slug': row[1],
                        'name': row[2],
                        'is_system': row[3],
                        'status': row[4],
                        'role': row[5],  # User's role in this organization
                        'created_at': row[6],
                        'updated_at': row[7]
                    })

                return organizations

        except sqlite3.Error as e:
            logger.error(f"Error getting user organizations: {e}")
            return []
        finally:
            connection.close()

    def get_user_organization(self, user_id: int) -> Optional[Dict[str, Any]]:
        """The user's primary organization as a full dict (incl. parsed config), or None.

        Resolves the first organization the user belongs to (system org sorts first)
        and returns the complete record via get_organization_by_id so callers get
        `config`. Added for #325 (rubric visibility/access paths called this).
        """
        orgs = self.get_user_organizations(user_id)
        if not orgs:
            return None
        return self.get_organization_by_id(orgs[0]['id'])

    def get_user_organization_by_email(self, email: str) -> Optional[Dict[str, Any]]:
        """The user's primary organization looked up by email, or None (#325)."""
        user = self.get_creator_user_by_email(email)
        if not user or not user.get('id'):
            return None
        return self.get_user_organization(user['id'])

    def get_user_organization_role(self, user_id: int, organization_id: int) -> Optional[str]:
        """
        Get the user's role in a specific organization

        Args:
            user_id: LAMB creator user ID
            organization_id: Organization ID

        Returns:
            Role string ('owner', 'admin', 'member') or None if not found
        """
        connection = self.get_connection()
        if not connection:
            return None

        try:
            with connection:
                cursor = connection.cursor()
                cursor.execute(f"""
                    SELECT role
                    FROM {self.table_prefix}organization_roles
                    WHERE user_id = ? AND organization_id = ?
                """, (user_id, organization_id))

                result = cursor.fetchone()
                return result[0] if result else None

        except sqlite3.Error as e:
            logger.error(f"Error getting user organization role: {e}")
            return None
        finally:
            connection.close()

    def update_user_organization(self, user_id: int, organization_id: int) -> bool:
        """Update user's organization assignment"""
        connection = self.get_connection()
        if not connection:
            return False

        try:
            with connection:
                cursor = connection.cursor()
                now = int(time.time())

                cursor.execute(f"""
                    UPDATE {self.table_prefix}Creator_users
                    SET organization_id = ?, updated_at = ?
                    WHERE id = ?
                """, (organization_id, now, user_id))

                return cursor.rowcount > 0

        except sqlite3.Error as e:
            logger.error(f"Error updating user organization: {e}")
            return False
        finally:
            connection.close()

    def validate_signup_key_uniqueness(self, signup_key: str, exclude_org_id: Optional[int] = None) -> bool:
        """Validate that signup key is unique across all organizations"""
        if not signup_key or len(signup_key.strip()) == 0:
            return False

        connection = self.get_connection()
        if not connection:
            return False

        try:
            with connection:
                cursor = connection.cursor()

                # Search for existing signup key in all organization configs
                if exclude_org_id:
                    cursor.execute(f"""
                        SELECT id, config FROM {self.table_prefix}organizations
                        WHERE id != ?
                    """, (exclude_org_id,))
                else:
                    cursor.execute(f"""
                        SELECT id, config FROM {self.table_prefix}organizations
                    """)

                for row in cursor.fetchall():
                    org_id, config_json = row
                    try:
                        config = json.loads(config_json)
                        existing_key = config.get(
                            'features', {}).get('signup_key')
                        if existing_key and existing_key.strip() == signup_key.strip():
                            logger.warning(
                                f"Signup key '{signup_key}' already exists in organization {org_id}")
                            return False
                    except json.JSONDecodeError:
                        continue

                return True

        except sqlite3.Error as e:
            logger.error(f"Error validating signup key uniqueness: {e}")
            return False
        finally:
            connection.close()

    def validate_signup_key_format(self, signup_key: str) -> tuple[bool, str]:
        """Validate signup key format and return (is_valid, error_message)"""
        if not signup_key:
            return False, "Signup key is required"

        signup_key = signup_key.strip()

        # Minimum length requirement
        if len(signup_key) < 8:
            return False, "Signup key must be at least 8 characters long"

        # Maximum length requirement
        if len(signup_key) > 64:
            return False, "Signup key must be no more than 64 characters long"

        # Character validation - allow alphanumeric, hyphens, and underscores
        import re
        if not re.match(r'^[a-zA-Z0-9_-]+$', signup_key):
            return False, "Signup key can only contain letters, numbers, hyphens, and underscores"

        # Must not start or end with hyphen or underscore
        if signup_key.startswith(('-', '_')) or signup_key.endswith(('-', '_')):
            return False, "Signup key cannot start or end with hyphen or underscore"

        return True, ""

    def get_organization_by_signup_key(self, signup_key: str) -> Optional[Dict[str, Any]]:
        """Find organization by signup key and return organization data if signup is enabled"""
        if not signup_key or len(signup_key.strip()) == 0:
            return None

        connection = self.get_connection()
        if not connection:
            return None

        try:
            with connection:
                cursor = connection.cursor()

                # Search for organization with matching signup key
                cursor.execute(f"""
                    SELECT id, slug, name, is_system, status, config, created_at, updated_at 
                    FROM {self.table_prefix}organizations
                    WHERE status = 'active'
                """)

                for row in cursor.fetchall():
                    org_id, slug, name, is_system, status, config_json, created_at, updated_at = row
                    try:
                        config = json.loads(config_json)
                        features = config.get('features', {})
                        existing_key = features.get('signup_key')
                        signup_enabled = features.get('signup_enabled', False)

                        # Check if this organization has the matching signup key and signup is enabled
                        if (existing_key and existing_key.strip() == signup_key.strip() and signup_enabled):
                            logger.info(
                                f"Found organization '{slug}' (ID: {org_id}) for signup key")
                            return {
                                'id': org_id,
                                'slug': slug,
                                'name': name,
                                'is_system': bool(is_system),
                                'status': status,
                                'config': config,
                                'created_at': created_at,
                                'updated_at': updated_at
                            }
                    except json.JSONDecodeError:
                        logger.warning(
                            f"Invalid JSON config for organization {org_id}")
                        continue

                logger.info(
                    f"No organization found for signup key '{signup_key}'")
                return None

        except sqlite3.Error as e:
            logger.error(f"Error finding organization by signup key: {e}")
            return None
        finally:
            connection.close()

    def is_system_admin(self, user_email: str) -> bool:
        """
        Check if a user is a system admin by verifying:
        1. They have admin role in OWI
        2. They have admin role in the system organization ("lamb")

        This handles the dual admin requirement in our evolving system.
        """
        try:
            # Check OWI admin status
            owi_manager = OwiUserManager()
            owi_user = owi_manager.get_user_by_email(user_email)
            if not owi_user or owi_user.get('role') != 'admin':
                return False

            # Check LAMB system organization admin status
            creator_user = self.get_creator_user_by_email(user_email)
            if not creator_user:
                return False

            # Get system organization
            system_org = self.get_organization_by_slug("lamb")
            if not system_org:
                logger.warning("System organization 'lamb' not found")
                return False

            # Check user's role in system organization
            user_role = self.get_user_organization_role(
                creator_user['id'], system_org['id'])
            return user_role == 'admin'

        except Exception as e:
            logger.error(
                f"Error checking system admin status for {user_email}: {e}")
            return False

    def is_organization_admin(self, user_email: str, organization_id: int) -> bool:
        """
        Check if a user is an admin or owner of a specific organization
        """
        try:
            creator_user = self.get_creator_user_by_email(user_email)
            if not creator_user:
                return False

            user_role = self.get_user_organization_role(
                creator_user['id'], organization_id)
            return user_role in ['admin', 'owner']

        except Exception as e:
            logger.error(f"Error checking organization admin status: {e}")
            return False

    def get_users_in_organization(self, organization_id: int, include_lti: bool = False) -> List[Dict[str, Any]]:
        """
        Get all users in an organization (for sharing UI)

        Args:
            organization_id: ID of the organization
            include_lti: Whether to include LTI users (default False)

        Returns:
            List of users in the organization
        """
        connection = self.get_connection()
        if not connection:
            return []

        try:
            with connection:
                cursor = connection.cursor()

                # Get regular creator and end users
                cursor.execute(f"""
                    SELECT 
                        u.id,
                        u.user_email,
                        u.user_name,
                        u.user_type,
                        r.role as org_role
                    FROM {self.table_prefix}Creator_users u
                    LEFT JOIN {self.table_prefix}organization_roles r 
                        ON u.id = r.user_id AND r.organization_id = u.organization_id
                    WHERE u.organization_id = ?
                    ORDER BY u.user_name
                """, (organization_id,))

                users = []
                for row in cursor.fetchall():
                    users.append({
                        'id': row[0],
                        'email': row[1],
                        'name': row[2],
                        'user_type': row[3],
                        'org_role': row[4] or 'member'
                    })

                return users

        except sqlite3.Error as e:
            logger.error(f"Database error getting organization users: {e}")
            return []
        finally:
            connection.close()
