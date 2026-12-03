"""Unified LTI activities: global configuration, activities, their assistants and users, identity links.

Part of LambDatabaseManager (lamb.database_manager); see the package docstring.
"""
import sqlite3
import json
import time
from typing import Optional, List, Dict, Any
from lamb.logging_config import get_logger

# The logger of lamb.database_manager: records keep the name they had before the split.
logger = get_logger("lamb.database_manager", component="DB")


class LtiActivitiesMixin:
    def get_lti_global_config(self) -> Optional[Dict[str, Any]]:
        """Get the global LTI config from DB (singleton row)."""
        connection = self.get_connection()
        if not connection:
            return None
        try:
            with connection:
                cursor = connection.cursor()
                cursor.execute(f"SELECT * FROM {self.table_prefix}lti_global_config WHERE id = 1")
                row = cursor.fetchone()
                if row:
                    columns = [col[0] for col in cursor.description]
                    return dict(zip(columns, row))
                return None
        except sqlite3.Error as e:
            logger.error(f"Error getting LTI global config: {e}")
            return None
        finally:
            connection.close()

    def set_lti_global_config(self, oauth_consumer_key: str, oauth_consumer_secret: str, updated_by: str = None) -> bool:
        """Set or update the global LTI config (INSERT OR REPLACE singleton)."""
        connection = self.get_connection()
        if not connection:
            return False
        try:
            with connection:
                cursor = connection.cursor()
                cursor.execute(f"""
                    INSERT OR REPLACE INTO {self.table_prefix}lti_global_config
                    (id, oauth_consumer_key, oauth_consumer_secret, updated_at, updated_by)
                    VALUES (1, ?, ?, ?, ?)
                """, (oauth_consumer_key, oauth_consumer_secret, int(time.time()), updated_by))
                return True
        except sqlite3.Error as e:
            logger.error(f"Error setting LTI global config: {e}")
            return False
        finally:
            connection.close()

    def get_lti_activity_by_resource_link(self, resource_link_id: str) -> Optional[Dict[str, Any]]:
        """Get an LTI activity by its resource_link_id."""
        connection = self.get_connection()
        if not connection:
            return None
        try:
            with connection:
                cursor = connection.cursor()
                cursor.execute(f"""
                    SELECT * FROM {self.table_prefix}lti_activities
                    WHERE resource_link_id = ?
                """, (resource_link_id,))
                row = cursor.fetchone()
                if row:
                    columns = [col[0] for col in cursor.description]
                    return dict(zip(columns, row))
                return None
        except sqlite3.Error as e:
            logger.error(f"Error getting LTI activity: {e}")
            return None
        finally:
            connection.close()

    def create_lti_activity(self, resource_link_id: str, organization_id: int,
                            owi_group_id: str, owi_group_name: str,
                            configured_by_email: str, configured_by_name: str = None,
                            context_id: str = None, context_title: str = None,
                            activity_name: str = None,
                            chat_visibility_enabled: bool = False,
                            activity_type: str = 'chat') -> Optional[int]:
        """Create a new LTI activity. Returns the activity id."""
        connection = self.get_connection()
        if not connection:
            return None
        try:
            with connection:
                cursor = connection.cursor()
                now = int(time.time())
                cursor.execute(f"""
                    INSERT INTO {self.table_prefix}lti_activities
                    (resource_link_id, organization_id, context_id, context_title, activity_name,
                     owi_group_id, owi_group_name, owner_email, owner_name,
                     configured_by_email, configured_by_name,
                     chat_visibility_enabled, activity_type, status, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)
                """, (resource_link_id, organization_id, context_id, context_title,
                      activity_name, owi_group_id, owi_group_name,
                      configured_by_email, configured_by_name,
                      configured_by_email, configured_by_name,
                      1 if chat_visibility_enabled else 0, activity_type, now, now))
                return cursor.lastrowid
        except sqlite3.Error as e:
            logger.error(f"Error creating LTI activity: {e}")
            return None
        finally:
            connection.close()

    def delete_lti_activity(self, activity_id: int) -> bool:
        """Remove an LTI activity record and, through ON DELETE CASCADE, its assistant and user links
        (lamb-0.8: used when a module's setup fails, so the link can be configured again)."""
        connection = self.get_connection()
        if not connection:
            return False
        try:
            with connection:
                connection.execute("PRAGMA foreign_keys = ON")
                cur = connection.execute(f"DELETE FROM {self.table_prefix}lti_activities WHERE id = ?", (activity_id,))
                return cur.rowcount > 0
        except sqlite3.Error as e:
            logger.error(f"Error deleting LTI activity {activity_id}: {e}")
            return False
        finally:
            connection.close()

    def get_lti_activities_by_org(self, organization_id: int) -> List[Dict[str, Any]]:
        """Get all LTI activities for an organization (for org-admin)."""
        connection = self.get_connection()
        if not connection:
            return []
        try:
            with connection:
                cursor = connection.cursor()
                cursor.execute(f"""
                    SELECT * FROM {self.table_prefix}lti_activities
                    WHERE organization_id = ?
                    ORDER BY created_at DESC
                """, (organization_id,))
                columns = [col[0] for col in cursor.description]
                return [dict(zip(columns, row)) for row in cursor.fetchall()]
        except sqlite3.Error as e:
            logger.error(f"Error getting LTI activities by org: {e}")
            return []
        finally:
            connection.close()

    def update_lti_activity(self, activity_id: int, **kwargs) -> bool:
        """Update an LTI activity. Pass fields to update as keyword arguments."""
        allowed_fields = {'activity_name', 'status', 'context_title', 'chat_visibility_enabled', 'owner_email', 'owner_name', 'owi_group_id', 'owi_group_name', 'lis_outcome_service_url'}
        updates = {k: v for k, v in kwargs.items() if k in allowed_fields}
        if not updates:
            return False
        connection = self.get_connection()
        if not connection:
            return False
        try:
            with connection:
                cursor = connection.cursor()
                updates['updated_at'] = int(time.time())
                set_clause = ", ".join(f"{k} = ?" for k in updates)
                values = list(updates.values()) + [activity_id]
                cursor.execute(f"""
                    UPDATE {self.table_prefix}lti_activities
                    SET {set_clause}
                    WHERE id = ?
                """, values)
                return cursor.rowcount > 0
        except sqlite3.Error as e:
            logger.error(f"Error updating LTI activity: {e}")
            return False
        finally:
            connection.close()

    def add_assistants_to_activity(self, activity_id: int, assistant_ids: List[int]) -> bool:
        """Add assistants to an LTI activity (junction table)."""
        connection = self.get_connection()
        if not connection:
            return False
        try:
            with connection:
                cursor = connection.cursor()
                now = int(time.time())
                for aid in assistant_ids:
                    cursor.execute(f"""
                        INSERT OR IGNORE INTO {self.table_prefix}lti_activity_assistants
                        (activity_id, assistant_id, added_at)
                        VALUES (?, ?, ?)
                    """, (activity_id, aid, now))
                return True
        except sqlite3.Error as e:
            logger.error(f"Error adding assistants to activity: {e}")
            return False
        finally:
            connection.close()

    def remove_assistants_from_activity(self, activity_id: int, assistant_ids: List[int]) -> bool:
        """Remove assistants from an LTI activity."""
        connection = self.get_connection()
        if not connection:
            return False
        try:
            with connection:
                cursor = connection.cursor()
                placeholders = ",".join("?" for _ in assistant_ids)
                cursor.execute(f"""
                    DELETE FROM {self.table_prefix}lti_activity_assistants
                    WHERE activity_id = ? AND assistant_id IN ({placeholders})
                """, [activity_id] + list(assistant_ids))
                return True
        except sqlite3.Error as e:
            logger.error(f"Error removing assistants from activity: {e}")
            return False
        finally:
            connection.close()

    def get_activity_assistants(self, activity_id: int) -> List[Dict[str, Any]]:
        """Get all assistants linked to an LTI activity, with assistant details."""
        connection = self.get_connection()
        if not connection:
            return []
        try:
            with connection:
                cursor = connection.cursor()
                cursor.execute(f"""
                    SELECT a.id, a.name, a.owner, a.description,
                           aa.added_at,
                           ap.oauth_consumer_name,
                           u.user_name AS owner_name
                    FROM {self.table_prefix}lti_activity_assistants aa
                    JOIN {self.table_prefix}assistants a ON aa.assistant_id = a.id
                    LEFT JOIN {self.table_prefix}assistant_publish ap ON a.id = ap.assistant_id
                    LEFT JOIN {self.table_prefix}Creator_users u ON u.user_email = a.owner
                    WHERE aa.activity_id = ?
                    ORDER BY a.name
                """, (activity_id,))
                columns = [col[0] for col in cursor.description]
                return [dict(zip(columns, row)) for row in cursor.fetchall()]
        except sqlite3.Error as e:
            logger.error(f"Error getting activity assistants: {e}")
            return []
        finally:
            connection.close()

    def create_lti_activity_user(self, activity_id: int, user_email: str,
                                  user_name: str = '', user_display_name: str = '',
                                  lms_user_id: str = None,
                                  owi_user_id: str = None,
                                  is_instructor: bool = False) -> Optional[int]:
        """Create or get an LTI activity user record. Updates access tracking on each call. Returns the user record id."""
        connection = self.get_connection()
        if not connection:
            return None
        try:
            with connection:
                cursor = connection.cursor()
                now = int(time.time())
                # Check if exists
                cursor.execute(f"""
                    SELECT id FROM {self.table_prefix}lti_activity_users
                    WHERE user_email = ? AND activity_id = ?
                """, (user_email, activity_id))
                existing = cursor.fetchone()
                if existing:
                    # Update access tracking
                    cursor.execute(f"""
                        UPDATE {self.table_prefix}lti_activity_users
                        SET last_access_at = ?, access_count = access_count + 1
                        WHERE id = ?
                    """, (now, existing[0]))
                    # Update owi_user_id if provided and not set
                    if owi_user_id:
                        cursor.execute(f"""
                            UPDATE {self.table_prefix}lti_activity_users
                            SET owi_user_id = ?
                            WHERE id = ? AND (owi_user_id IS NULL OR owi_user_id = '')
                        """, (owi_user_id, existing[0]))
                    # Promote to instructor if needed (never demote)
                    if is_instructor:
                        cursor.execute(f"""
                            UPDATE {self.table_prefix}lti_activity_users
                            SET is_instructor = 1
                            WHERE id = ? AND is_instructor = 0
                        """, (existing[0],))
                    return existing[0]
                # Create
                cursor.execute(f"""
                    INSERT INTO {self.table_prefix}lti_activity_users
                    (activity_id, user_email, user_name, user_display_name,
                     lms_user_id, owi_user_id, is_instructor, last_access_at, access_count, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                """, (activity_id, user_email, user_name, user_display_name,
                      lms_user_id, owi_user_id, 1 if is_instructor else 0, now, now))
                return cursor.lastrowid
        except sqlite3.Error as e:
            logger.error(f"Error creating LTI activity user: {e}")
            return None
        finally:
            connection.close()

    def record_student_consent(self, activity_id: int, user_email: str) -> bool:
        """Record that a student has accepted the chat visibility consent."""
        connection = self.get_connection()
        if not connection:
            return False
        try:
            with connection:
                cursor = connection.cursor()
                cursor.execute(f"""
                    UPDATE {self.table_prefix}lti_activity_users
                    SET consent_given_at = ?
                    WHERE activity_id = ? AND user_email = ?
                """, (int(time.time()), activity_id, user_email))
                return cursor.rowcount > 0
        except sqlite3.Error as e:
            logger.error(f"Error recording student consent: {e}")
            return False
        finally:
            connection.close()

    def get_activity_user(self, activity_id: int, user_email: str) -> Optional[Dict[str, Any]]:
        """Get a specific LTI activity user record."""
        connection = self.get_connection()
        if not connection:
            return None
        try:
            with connection:
                cursor = connection.cursor()
                cursor.execute(f"""
                    SELECT * FROM {self.table_prefix}lti_activity_users
                    WHERE activity_id = ? AND user_email = ?
                """, (activity_id, user_email))
                row = cursor.fetchone()
                if row:
                    columns = [col[0] for col in cursor.description]
                    return dict(zip(columns, row))
                return None
        except sqlite3.Error as e:
            logger.error(f"Error getting activity user: {e}")
            return None
        finally:
            connection.close()

    def get_activity_students(self, activity_id: int, page: int = 1,
                               per_page: int = 20) -> Dict[str, Any]:
        """Get paginated list of students for an activity (for dashboard)."""
        connection = self.get_connection()
        if not connection:
            return {"students": [], "total": 0}
        try:
            with connection:
                cursor = connection.cursor()
                # Count total
                cursor.execute(f"""
                    SELECT COUNT(*) FROM {self.table_prefix}lti_activity_users
                    WHERE activity_id = ?
                """, (activity_id,))
                total = cursor.fetchone()[0]
                # Get page
                offset = (page - 1) * per_page
                cursor.execute(f"""
                    SELECT * FROM {self.table_prefix}lti_activity_users
                    WHERE activity_id = ?
                    ORDER BY created_at ASC
                    LIMIT ? OFFSET ?
                """, (activity_id, per_page, offset))
                columns = [col[0] for col in cursor.description]
                students = [dict(zip(columns, row)) for row in cursor.fetchall()]
                return {"students": students, "total": total}
        except sqlite3.Error as e:
            logger.error(f"Error getting activity students: {e}")
            return {"students": [], "total": 0}
        finally:
            connection.close()

    def get_all_activity_user_owi_ids(self, activity_id: int) -> List[str]:
        """Get all OWI user IDs for an activity (for chat queries)."""
        connection = self.get_connection()
        if not connection:
            return []
        try:
            with connection:
                cursor = connection.cursor()
                cursor.execute(f"""
                    SELECT owi_user_id FROM {self.table_prefix}lti_activity_users
                    WHERE activity_id = ? AND owi_user_id IS NOT NULL AND owi_user_id != ''
                """, (activity_id,))
                return [row[0] for row in cursor.fetchall()]
        except sqlite3.Error as e:
            logger.error(f"Error getting activity user OWI IDs: {e}")
            return []
        finally:
            connection.close()

    def create_lti_identity_link(self, lms_user_id: str, creator_user_id: int,
                                  lms_email: str = None) -> Optional[int]:
        """Create a link between an LMS identity and a LAMB Creator user."""
        connection = self.get_connection()
        if not connection:
            return None
        try:
            with connection:
                cursor = connection.cursor()
                # Check if this exact link already exists
                cursor.execute(f"""
                    SELECT id FROM {self.table_prefix}lti_identity_links
                    WHERE lms_user_id = ? AND creator_user_id = ?
                """, (lms_user_id, creator_user_id))
                existing = cursor.fetchone()
                if existing:
                    return existing[0]
                cursor.execute(f"""
                    INSERT INTO {self.table_prefix}lti_identity_links
                    (lms_user_id, lms_email, creator_user_id, linked_at)
                    VALUES (?, ?, ?, ?)
                """, (lms_user_id, lms_email, creator_user_id, int(time.time())))
                return cursor.lastrowid
        except sqlite3.Error as e:
            logger.error(f"Error creating LTI identity link: {e}")
            return None
        finally:
            connection.close()

    def get_lti_creator_users_by_lms_user(self, lms_user_id: str) -> List[Dict[str, Any]]:
        """
        The enabled LTI creator accounts tied to an LTI 1.1 user id: those created for it
        (Creator_users.lti_user_id) and those linked to it (lti_identity_links).

        Only accounts with auth_provider 'lti_creator'. The email a launch carries identifies
        nobody, and an account that signs in with a password takes no part in LTI endpoints,
        whatever link was once made to it (Marc, 15 November 2026). Callers go through
        LtiActivityManager.identify_instructor, which also applies the LMS instance.
        """
        if not lms_user_id:
            return []
        connection = self.get_connection()
        if not connection:
            return []
        try:
            with connection:
                cursor = connection.cursor()
                cursor.execute(f"""
                    SELECT id, organization_id, user_email, user_name, user_type,
                           enabled, lti_user_id, auth_provider
                    FROM {self.table_prefix}Creator_users
                    WHERE enabled = 1 AND auth_provider = 'lti_creator'
                      AND (lti_user_id = ? OR id IN (
                            SELECT creator_user_id FROM {self.table_prefix}lti_identity_links WHERE lms_user_id = ?))
                    ORDER BY id
                """, (lms_user_id, lms_user_id))
                columns = [col[0] for col in cursor.description]
                return [dict(zip(columns, row)) for row in cursor.fetchall()]
        except sqlite3.Error as e:
            logger.error(f"Error finding LTI creator users by LMS user: {e}")
            return []
        finally:
            connection.close()

    def get_published_assistants_for_org_user(self, organization_id: int,
                                               creator_user_id: int,
                                               creator_user_email: str) -> List[Dict[str, Any]]:
        """
        Get all published assistants accessible by a Creator user within an org.
        Includes: owned assistants + assistants shared with them. Only published ones.
        """
        connection = self.get_connection()
        if not connection:
            return []
        try:
            with connection:
                cursor = connection.cursor()
                # Published assistants owned by this user in this org
                cursor.execute(f"""
                    SELECT a.id, a.name, a.description, a.owner,
                           ap.oauth_consumer_name, ap.group_id, ap.group_name,
                           'owned' as access_type,
                           a.api_callback,
                           u.user_name AS owner_name
                    FROM {self.table_prefix}assistants a
                    JOIN {self.table_prefix}assistant_publish ap ON a.id = ap.assistant_id
                    LEFT JOIN {self.table_prefix}Creator_users u ON u.user_email = a.owner
                    WHERE a.owner = ? AND a.organization_id = ?
                          AND ap.oauth_consumer_name IS NOT NULL
                          AND ap.oauth_consumer_name != 'null'
                    ORDER BY a.name
                """, (creator_user_email, organization_id))
                columns = [col[0] for col in cursor.description]
                owned = [dict(zip(columns, row)) for row in cursor.fetchall()]

                # Published assistants shared with this user in this org
                cursor.execute(f"""
                    SELECT a.id, a.name, a.description, a.owner,
                           ap.oauth_consumer_name, ap.group_id, ap.group_name,
                           'shared' as access_type,
                           a.api_callback,
                           u.user_name AS owner_name
                    FROM {self.table_prefix}assistant_shares s
                    JOIN {self.table_prefix}assistants a ON s.assistant_id = a.id
                    JOIN {self.table_prefix}assistant_publish ap ON a.id = ap.assistant_id
                    LEFT JOIN {self.table_prefix}Creator_users u ON u.user_email = a.owner
                    WHERE s.shared_with_user_id = ? AND a.organization_id = ?
                          AND ap.oauth_consumer_name IS NOT NULL
                          AND ap.oauth_consumer_name != 'null'
                    ORDER BY a.name
                """, (creator_user_id, organization_id))
                columns = [col[0] for col in cursor.description]
                shared = [dict(zip(columns, row)) for row in cursor.fetchall()]

                # Deduplicate and add rubric_eval_ready flag (strip raw api_callback)
                seen = set()
                result = []
                for a in owned + shared:
                    if a['id'] not in seen:
                        a['rubric_eval_ready'] = self.assistant_has_rubric_for_eval(
                            a.pop('api_callback', None)
                        )
                        result.append(a)
                        seen.add(a['id'])
                return result
        except sqlite3.Error as e:
            logger.error(f"Error getting published assistants for org user: {e}")
            return []
        finally:
            connection.close()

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
