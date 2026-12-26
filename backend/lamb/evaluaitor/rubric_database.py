"""
Rubric Database Manager for LAMB Evaluaitor feature
Handles all database operations for rubrics including CRUD, visibility, and showcase management.
"""

import sqlite3
import json
import copy
import logging
import uuid
from contextlib import closing
from typing import Optional
from datetime import datetime

from ..database_manager import LambDatabaseManager
from ..creation_request import digest


class RubricChanged(ValueError):
    """The stored rubric changed while this editor was open."""


def _versioned(row):
    row["rubric_data"] = json.loads(row["rubric_data"])
    row["revision"] = digest(row["rubric_data"])
    return row


def _editable(document):
    # The server stamps a different time even for a retry of the same edit.
    data = dict(document)
    if isinstance(data.get("metadata"), dict):
        data["metadata"] = {k: v for k, v in data["metadata"].items() if k != "modifiedAt"}
    return data


class RubricDatabaseManager:
    """Database manager for rubric operations"""

    def __init__(self):
        """Initialize with reference to main database manager"""
        self.db_manager = LambDatabaseManager()

    def _saved_before(self, cursor, creation, owner_email, organization_id):
        """The rubric that an earlier try of this request saved, or None for a new request."""
        previous = creation.begin(cursor, self.db_manager.table_prefix)
        if not previous:
            return None
        cursor.execute(f"""SELECT * FROM {self.db_manager.table_prefix}rubrics
            WHERE rubric_id=? AND organization_id=? AND owner_email=?""", (previous, organization_id, owner_email))
        row = cursor.fetchone()
        if row is None:
            from fastapi import HTTPException
            raise HTTPException(410, "The saved rubric was deleted")
        saved = dict(zip((col[0] for col in cursor.description), row))
        saved['rubric_data'] = json.loads(saved['rubric_data'])
        for field in ('is_public', 'is_showcase'):
            saved[field] = bool(saved[field])
        return saved

    def repeated_copy(self, creation, owner_email):
        """The copy saved by an earlier try. Its source may be gone by now."""
        organization = self.db_manager.get_user_organization_by_email(owner_email)
        if not organization:
            return None
        with closing(self.db_manager.get_connection()) as connection, connection:
            return self._saved_before(connection.cursor(), creation, owner_email, organization['id'])

    def create_rubric(self, rubric_data: dict, owner_email: str, organization_id: int, is_public: bool = False, *, creation=None) -> dict:
        """
        Create a new rubric

        Args:
            rubric_data: Complete rubric JSON structure
            owner_email: Owner's email address
            organization_id: Organization ID
            is_public: Whether rubric should be public (default False)

        Returns:
            Created rubric record as dict
        """
        connection = self.db_manager.get_connection()
        if not connection:
            raise Exception("Database connection failed")

        try:
            with connection:
                cursor = connection.cursor()

                if creation:
                    saved = self._saved_before(cursor, creation, owner_email, organization_id)
                    if saved:
                        return saved

                # Generate unique rubric_id
                rubric_id = str(uuid.uuid4())

                # Prepare data
                title = rubric_data.get('title', 'Untitled Rubric')
                description = rubric_data.get('description', '')
                rubric_data_json = json.dumps(rubric_data)
                created_at = int(datetime.now().timestamp())
                updated_at = created_at

                # Insert rubric
                cursor.execute(f"""
                    INSERT INTO {self.db_manager.table_prefix}rubrics (
                        rubric_id, organization_id, owner_email, title, description,
                        rubric_data, is_public, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    rubric_id, organization_id, owner_email, title, description,
                    rubric_data_json, is_public, created_at, updated_at
                ))

                rubric_record = {
                    'id': cursor.lastrowid,
                    'rubric_id': rubric_id,
                    'organization_id': organization_id,
                    'owner_email': owner_email,
                    'title': title,
                    'description': description,
                    'rubric_data': rubric_data,
                    'is_public': is_public,
                    'is_showcase': False,
                    'parent_rubric_id': None,
                    'created_at': created_at,
                    'updated_at': updated_at
                }

                if creation:
                    creation.record(cursor, self.db_manager.table_prefix, rubric_id)
                return rubric_record

        except sqlite3.Error as e:
            logging.error(f"Error creating rubric: {e}")
            raise Exception(f"Failed to create rubric: {e}")
        finally:
            if connection:
                connection.close()

    def get_rubric_by_id(self, rubric_id: str, requesting_user_email: str) -> Optional[dict]:
        """
        Get a rubric by ID with access control

        Args:
            rubric_id: Rubric unique identifier
            requesting_user_email: Email of user making the request

        Returns:
            Rubric record or None if not found or not accessible
        """
        connection = self.db_manager.get_connection()
        if not connection:
            return None

        try:
            with connection:
                cursor = connection.cursor()

                # Get rubric with ownership check
                cursor.execute(f"""
                    SELECT r.*, o.slug as organization_slug
                    FROM {self.db_manager.table_prefix}rubrics r
                    JOIN {self.db_manager.table_prefix}organizations o ON r.organization_id = o.id
                    WHERE r.rubric_id = ?
                """, (rubric_id,))

                row = cursor.fetchone()
                if not row:
                    return None

                # Convert row to dict
                columns = [desc[0] for desc in cursor.description]
                rubric_dict = dict(zip(columns, row))

                # Access control: user can access if they own it or it's public in their organization
                if rubric_dict['owner_email'] == requesting_user_email:
                    # User owns this rubric
                    pass
                elif rubric_dict['is_public']:
                    # Check if user is in the same organization
                    user_org = self.db_manager.get_user_organization_by_email(requesting_user_email)
                    if user_org and user_org['id'] == rubric_dict['organization_id']:
                        # User is in same organization and rubric is public
                        pass
                    else:
                        return None
                else:
                    # Not accessible
                    return None

                return _versioned(rubric_dict)

        except sqlite3.Error as e:
            logging.error(f"Error getting rubric {rubric_id}: {e}")
            return None
        finally:
            if connection:
                connection.close()

    def picker_page(self, owner_email: str, organization_id: int, *, limit, offset, search=None,
                    selected_id=None, sort_by="updated_at", sort_order="desc", include_organization=True):
        """Match get_rubric_by_id. An assistant can use an owned rubric or a public
        one in the same organization. Gallery membership alone grants no extra access.
        """
        from contextlib import closing
        from lamb.list_query import order_clause, page_filter, search_slot, search_terms, window

        window(limit, offset, maximum=200)
        if not owner_email or not organization_id:
            raise ValueError("Missing rubric picker scope")
        table = self.db_manager.table_prefix
        projection = ("SELECT r.rubric_id, r.title, r.description, r.is_public, r.is_showcase,"
                      " r.owner_email=? AS is_mine")
        source = f" FROM {table}rubrics r JOIN {table}organizations o ON o.id=r.organization_id "
        where = " WHERE (r.owner_email=? OR (r.organization_id=? AND r.is_public=1))"
        scope = source + where
        scope_args = (owner_email, organization_id if include_organization else None)
        order = order_clause({"name": "r.title COLLATE NOCASE", "created_at": "r.created_at",
                              "updated_at": "r.updated_at"}, sort_by, sort_order, "r.id")

        def summary(row):
            return dict(row, **{key: bool(row[key]) for key in ("is_public", "is_showcase", "is_mine")})

        with search_slot(search), closing(self.db_manager.get_connection()) as c, c:
            c.row_factory = sqlite3.Row
            conditions, args = [], list(scope_args)
            filtering = search_terms(c, ("r.title", "r.description"), search, conditions)
            clause = where + "".join(" AND " + term for term in conditions)
            c.execute("BEGIN")
            total, page, values = page_filter(c, source, clause, args, "r.id", order, limit, offset, filtering)
            rows = c.execute(projection + source + page, (owner_email, *values)).fetchall()
            selected = None
            if selected_id:
                # The saved choice can be outside the current page or search.
                # Apply the same read permissions, independently of the filter.
                selected = c.execute(projection + scope + " AND r.rubric_id=?",
                                     (owner_email, *scope_args, selected_id)).fetchone()
        return [summary(row) for row in rows], total, summary(selected) if selected else None

    def rubric_page(self, *, owner_email=None, organization_id=None, include_system_org=True, include_organization=True,
                    limit=10, offset=0, filters=None, sort_by=None, sort_order="desc"):
        """Read a filtered page and its total in the same owner or public scope."""
        from contextlib import closing
        from lamb.list_query import order_clause, page_filter, search_slot, search_terms, window

        # The assistant picker allows 200 items. Ordinary pages allow 100.
        window(limit, offset, maximum=200)
        if bool(owner_email) == bool(organization_id):
            raise ValueError("Choose exactly one rubric scope")
        p = self.db_manager.table_prefix
        filters = filters or {}
        if owner_email:
            conditions, args = ["r.owner_email=?"], [owner_email]
        else:
            conditions, args = ["r.is_public=1"], [organization_id if include_organization else None]
            if include_system_org:
                conditions.append("(r.organization_id=? OR (o.slug='lamb' AND o.is_system=1))")
            else:
                conditions.append("r.organization_id=?")
        if filters.get("is_public") is not None:
            conditions.append("COALESCE(r.is_public, 0)=?")
            args.append(filters["is_public"])

        # Keep featured templates first for existing public listings. An explicit
        # sort applies to the whole filtered result, including featured templates.
        order = order_clause({"name": "r.title COLLATE NOCASE", "created_at": "r.created_at",
                              "updated_at": "r.updated_at"}, sort_by or "updated_at", sort_order, "r.id")
        if organization_id and not sort_by:
            order = "r.is_showcase DESC, " + order
        terms = (filters.get(k) for k in ("search", "subject", "grade_level"))
        with search_slot(*terms), closing(self.db_manager.get_connection()) as c, c:
            c.row_factory = sqlite3.Row
            filtering = search_terms(c, ("r.title", "r.description"), filters.get("search"), conditions)
            for key, path in (("subject", "subject"), ("grade_level", "gradeLevel")):
                column = f"json_extract(r.rubric_data, '$.metadata.{path}')"
                filtering |= search_terms(c, (column,), filters.get(key), conditions)
            source = f" FROM {p}rubrics r JOIN {p}organizations o ON o.id=r.organization_id "
            where = "WHERE " + " AND ".join(conditions)
            c.execute("BEGIN")
            total, page, values = page_filter(c, source, where, args, "r.id", order, limit, offset, filtering)
            rows = c.execute("SELECT r.*, o.slug AS organization_slug" + source + page, values).fetchall()
        return [dict(row, rubric_data=json.loads(row["rubric_data"])) for row in rows], total

    def get_rubrics_by_owner(self, owner_email: str, limit: int = 10, offset: int = 0, filters: dict = None) -> list[dict]:
        return self.rubric_page(owner_email=owner_email, limit=limit, offset=offset, filters=filters)[0]

    def get_public_rubrics(self, organization_id: int, limit: int = 10, offset: int = 0,
                           filters: dict = None, include_system_org: bool = True) -> list[dict]:
        return self.rubric_page(organization_id=organization_id, include_system_org=include_system_org,
                                limit=limit, offset=offset, filters=filters)[0]

    def get_showcase_rubrics(self, organization_id: int) -> list[dict]:
        """
        Get showcase rubrics for an organization

        Args:
            organization_id: Organization ID

        Returns:
            List of showcase rubric records
        """
        connection = self.db_manager.get_connection()
        if not connection:
            return []

        try:
            with connection:
                cursor = connection.cursor()

                cursor.execute(f"""
                    SELECT r.*, o.slug as organization_slug
                    FROM {self.db_manager.table_prefix}rubrics r
                    JOIN {self.db_manager.table_prefix}organizations o ON r.organization_id = o.id
                    WHERE r.organization_id = ? AND r.is_showcase = 1
                    ORDER BY r.updated_at DESC
                """, (organization_id,))

                rubrics = []
                for row in cursor.fetchall():
                    columns = [desc[0] for desc in cursor.description]
                    rubric_dict = dict(zip(columns, row))
                    rubric_dict['rubric_data'] = json.loads(rubric_dict['rubric_data'])
                    rubrics.append(rubric_dict)

                return rubrics

        except sqlite3.Error as e:
            logging.error(f"Error getting showcase rubrics for org {organization_id}: {e}")
            return []
        finally:
            if connection:
                connection.close()

    def update_rubric(self, rubric_id: str, rubric_data: dict, owner_email: str, *, expected_revision=None) -> dict:
        """
        Update an existing rubric

        Args:
            rubric_id: Rubric unique identifier
            rubric_data: Updated rubric JSON structure
            owner_email: Owner's email (for verification)

        Returns:
            Updated rubric record
        """
        connection = self.db_manager.get_connection()
        if not connection:
            raise Exception("Database connection failed")

        try:
            with connection:
                connection.execute("BEGIN IMMEDIATE")
                table = self.db_manager.table_prefix + "rubrics"

                def read_owned():
                    cur = connection.execute(f"""SELECT r.*, o.slug AS organization_slug
                        FROM {table} r JOIN {self.db_manager.table_prefix}organizations o ON o.id=r.organization_id
                        WHERE r.rubric_id=? AND r.owner_email=?""", (rubric_id, owner_email))
                    row = cur.fetchone()
                    if not row:
                        raise ValueError("Rubric not found or access denied")
                    return _versioned(dict(zip((col[0] for col in cur.description), row)))

                current = read_owned()
                if _editable(current["rubric_data"]) == _editable(rubric_data):
                    return current
                if expected_revision is not None and current["revision"] != expected_revision:
                    raise RubricChanged("Another edit was saved. Your changes have not been applied.")
                connection.execute(f"""UPDATE {table}
                    SET title=?, description=?, rubric_data=?, updated_at=? WHERE rubric_id=? AND owner_email=?""",
                    (rubric_data.get("title", "Untitled Rubric"), rubric_data.get("description", ""),
                     json.dumps(rubric_data), int(datetime.now().timestamp()), rubric_id, owner_email))
                # Capture this exact result under the lock. The context commits before return.
                return read_owned()

        except sqlite3.Error as e:
            logging.error(f"Error updating rubric {rubric_id}: {e}")
            raise Exception(f"Failed to update rubric: {e}")
        finally:
            if connection:
                connection.close()

    def toggle_rubric_visibility(self, rubric_id: str, is_public: bool, owner_email: str) -> bool:
        """
        Toggle rubric visibility (public/private)

        Args:
            rubric_id: Rubric unique identifier
            is_public: New visibility state
            owner_email: Owner's email (for verification)

        Returns:
            Success status
        """
        connection = self.db_manager.get_connection()
        if not connection:
            return False

        try:
            with connection:
                cursor = connection.cursor()

                updated_at = int(datetime.now().timestamp())

                cursor.execute(f"""
                    UPDATE {self.db_manager.table_prefix}rubrics
                    SET is_public = ?, updated_at = ?
                    WHERE rubric_id = ? AND owner_email = ?
                """, (is_public, updated_at, rubric_id, owner_email))

                # If making private, also remove showcase status
                if not is_public:
                    cursor.execute(f"""
                        UPDATE {self.db_manager.table_prefix}rubrics
                        SET is_showcase = 0
                        WHERE rubric_id = ? AND owner_email = ?
                    """, (rubric_id, owner_email))

                return cursor.rowcount > 0

        except sqlite3.Error as e:
            logging.error(f"Error toggling visibility for rubric {rubric_id}: {e}")
            return False
        finally:
            if connection:
                connection.close()

    def set_showcase_status(self, rubric_id: str, is_showcase: bool, admin_email: str) -> bool:
        """
        Set showcase status (admin only)

        Args:
            rubric_id: Rubric unique identifier
            is_showcase: New showcase state
            admin_email: Admin email (for verification)

        Returns:
            Success status
        """
        connection = self.db_manager.get_connection()
        if not connection:
            return False

        try:
            with connection:
                cursor = connection.cursor()

                # Verify admin status (simplified - should check proper admin role)
                # For now, just check if user exists in system org with admin role
                system_org = self.db_manager.get_organization_by_slug("lamb")
                if not system_org:
                    return False

                # get_user_organization_role(user_id, organization_id) — resolve the
                # admin's user_id from their email; args were previously swapped (#325).
                admin_user = self.db_manager.get_creator_user_by_email(admin_email)
                admin_check = (
                    self.db_manager.get_user_organization_role(admin_user['id'], system_org['id'])
                    if admin_user and admin_user.get('id') else None
                )
                if admin_check != 'admin':
                    return False

                updated_at = int(datetime.now().timestamp())

                cursor.execute(f"""
                    UPDATE {self.db_manager.table_prefix}rubrics
                    SET is_showcase = ?, updated_at = ?
                    WHERE rubric_id = ?
                """, (is_showcase, updated_at, rubric_id))

                # If setting as showcase, also make public
                if is_showcase:
                    cursor.execute(f"""
                        UPDATE {self.db_manager.table_prefix}rubrics
                        SET is_public = 1
                        WHERE rubric_id = ?
                    """, (rubric_id,))

                return cursor.rowcount > 0

        except sqlite3.Error as e:
            logging.error(f"Error setting showcase status for rubric {rubric_id}: {e}")
            return False
        finally:
            if connection:
                connection.close()

    def delete_rubric(self, rubric_id: str, owner_email: str) -> bool:
        """
        Delete a rubric

        Args:
            rubric_id: Rubric unique identifier
            owner_email: Owner's email (for verification)

        Returns:
            Success status
        """
        connection = self.db_manager.get_connection()
        if not connection:
            return False

        try:
            with connection:
                cursor = connection.cursor()

                cursor.execute(f"""
                    DELETE FROM {self.db_manager.table_prefix}rubrics
                    WHERE rubric_id = ? AND owner_email = ?
                """, (rubric_id, owner_email))

                return cursor.rowcount > 0

        except sqlite3.Error as e:
            logging.error(f"Error deleting rubric {rubric_id}: {e}")
            return False
        finally:
            if connection:
                connection.close()

    def count_rubrics(self, owner_email: str, filters: dict = None) -> int:
        return self.rubric_page(owner_email=owner_email, limit=1, filters=filters)[1]

    def duplicate_rubric(self, rubric_id: str, new_owner_email: str, *, creation=None) -> dict:
        """
        Duplicate a rubric as a template

        Args:
            rubric_id: Source rubric ID
            new_owner_email: New owner's email

        Returns:
            New rubric record
        """
        # Get source rubric (without ownership check for templates)
        source_rubric = self._get_rubric_by_id_unchecked(rubric_id)
        if not source_rubric:
            raise Exception("Source rubric not found")

        # Get new owner's organization
        new_owner_org = self.db_manager.get_user_organization_by_email(new_owner_email)
        if not new_owner_org:
            raise Exception("New owner not found in any organization")

        # Create duplicate
        new_rubric_data = copy.deepcopy(source_rubric['rubric_data'])
        new_rubric_data['title'] = f"{new_rubric_data['title']} (Copy)"
        new_rubric_data['rubricId'] = str(uuid.uuid4())  # Generate new ID

        return self.create_rubric(
            rubric_data=new_rubric_data,
            owner_email=new_owner_email,
            organization_id=new_owner_org['id'],
            is_public=False, **({'creation': creation} if creation else {})
        )

    def _get_rubric_by_id_unchecked(self, rubric_id: str) -> Optional[dict]:
        """
        Get rubric without access control (internal use only)

        Args:
            rubric_id: Rubric unique identifier

        Returns:
            Rubric record or None
        """
        connection = self.db_manager.get_connection()
        if not connection:
            return None

        try:
            with connection:
                cursor = connection.cursor()

                cursor.execute(f"""
                    SELECT r.*, o.slug as organization_slug
                    FROM {self.db_manager.table_prefix}rubrics r
                    JOIN {self.db_manager.table_prefix}organizations o ON r.organization_id = o.id
                    WHERE r.rubric_id = ?
                """, (rubric_id,))

                row = cursor.fetchone()
                if not row:
                    return None

                columns = [desc[0] for desc in cursor.description]
                rubric_dict = dict(zip(columns, row))
                rubric_dict['rubric_data'] = json.loads(rubric_dict['rubric_data'])

                return rubric_dict

        except sqlite3.Error as e:
            logging.error(f"Error getting rubric {rubric_id}: {e}")
            return None
        finally:
            if connection:
                connection.close()
