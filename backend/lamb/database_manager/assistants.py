"""Assistants and their publication.

Part of LambDatabaseManager (lamb.database_manager); see the package docstring.
"""
import sqlite3
from ..lamb_classes import Assistant
import time
from typing import Optional, List, Dict, Any, Tuple
from lamb.logging_config import get_logger

# The logger of lamb.database_manager: records keep the name they had before the split.
logger = get_logger("lamb.database_manager", component="DB")


class AssistantsMixin:
    def add_assistant(self, assistant: Assistant):
        """
        Add a new assistant to the database.

        IMPORTANT: The database column 'api_callback' stores what is semantically 'metadata'.
        This mapping is handled by the Assistant model's property. DO NOT change the SQL column name.
        Deprecated fields (pre/post_retrieval_endpoint, RAG_endpoint) are stored as empty strings.
        """
        connection = self.get_connection()
        if connection:
            try:
                with connection:
                    cursor = connection.cursor()
                    # Ensure deprecated fields are always empty strings
                    cursor.execute(f"""
                        INSERT INTO {self.table_prefix}assistants 
                        (organization_id, name, description, owner, api_callback, system_prompt, prompt_template, 
                        RAG_endpoint, RAG_Top_k, RAG_collections, pre_retrieval_endpoint, post_retrieval_endpoint,
                        created_at, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """, (assistant.organization_id, assistant.name, assistant.description, assistant.owner,
                          assistant.api_callback,  # This stores the metadata content
                          assistant.system_prompt, assistant.prompt_template,
                          "",  # RAG_endpoint - DEPRECATED, always empty
                          assistant.RAG_Top_k, assistant.RAG_collections,
                          "",  # pre_retrieval_endpoint - DEPRECATED, always empty
                          "",  # post_retrieval_endpoint - DEPRECATED, always empty
                          # created_at (using time.time() since datetime was removed)
                          int(time.time()),
                          int(time.time())))  # updated_at
                    logger.info(
                        f"Assistant {assistant.name} created with id: {cursor.lastrowid}")
                    return cursor.lastrowid
            except sqlite3.Error as e:
                logger.error(f"Error creating assistant: {e}")
                return None
            finally:
                connection.close()
#                logger.debug("Database connection closed")
        return None

    def get_assistant_by_id(self, assistant_id: int) -> Optional[Assistant]:
        connection = self.get_connection()
        if not connection:
            return None

        try:
            cursor = connection.cursor()
            table_name = self._get_table_name('assistants')
            cursor.execute(
                f"SELECT * FROM {table_name} WHERE id = ?", (assistant_id,))
            assistant_data = cursor.fetchone()
            if not assistant_data:
                return None

            # Get column names
            cursor.execute(f"PRAGMA table_info({self.table_prefix}assistants)")
            columns = [column[1] for column in cursor.fetchall()]

            # Create a dictionary mapping column names to values
            assistant_dict = dict(zip(columns, assistant_data))
            # Create Assistant object from dictionary
            assistant = Assistant(
                id=assistant_dict['id'],
                organization_id=assistant_dict.get('organization_id'),
                name=assistant_dict['name'],
                description=assistant_dict['description'],
                owner=assistant_dict['owner'],
                api_callback=assistant_dict['api_callback'],
                system_prompt=assistant_dict['system_prompt'],
                prompt_template=assistant_dict['prompt_template'],
                RAG_endpoint=assistant_dict['RAG_endpoint'],
                RAG_Top_k=assistant_dict['RAG_Top_k'],
                RAG_collections=assistant_dict['RAG_collections'],
                pre_retrieval_endpoint=assistant_dict['pre_retrieval_endpoint'],
                post_retrieval_endpoint=assistant_dict['post_retrieval_endpoint']
            )
            return assistant
        except sqlite3.Error as e:
            logger.error(f"Database error in get_assistant_by_id: {e}")
            return None
        finally:
            connection.close()

    def get_assistant_by_id_with_publication(self, assistant_id: int) -> Optional[Dict[str, Any]]:
        """
        Get assistant with publication data by ID with correct published flag

        Args:
            assistant_id: The assistant ID to get

        Returns:
            Optional[Dict[str, Any]]: Assistant dictionary with publication data if found, None otherwise
        """
        connection = self.get_connection()
        if not connection:
            return None

        assistants_table = self._get_table_name('assistants')
        published_table = self._get_table_name('assistant_publish')

        try:
            with connection:
                cursor = connection.cursor()

                # Get assistant with publication data using LEFT JOIN
                query = f"""
                    SELECT
                        a.id, a.name, a.description, a.owner, a.api_callback,
                        a.organization_id,
                        a.system_prompt, a.prompt_template, a.RAG_endpoint, a.RAG_Top_k,
                        a.RAG_collections, a.pre_retrieval_endpoint, a.post_retrieval_endpoint,
                        a.created_at, a.updated_at,
                        p.group_id, p.group_name, p.oauth_consumer_name, p.created_at as published_at,
                        CASE 
                            WHEN p.oauth_consumer_name IS NOT NULL AND p.oauth_consumer_name != 'null' THEN 1 
                            ELSE 0 
                        END as published
                    FROM {assistants_table} a
                    LEFT JOIN {published_table} p ON a.id = p.assistant_id
                    WHERE a.id = ?
                """
                cursor.execute(query, (assistant_id,))
                result = cursor.fetchone()

                if not result:
                    return None

                # Get column names from the cursor description after execution
                columns = [desc[0] for desc in cursor.description]

                assistant_dict = dict(zip(columns, result))
                # Convert boolean flag back to Python boolean
                assistant_dict['published'] = bool(
                    assistant_dict.get('published'))
                # Handle null strings
                if assistant_dict.get('oauth_consumer_name') == "null":
                    assistant_dict['oauth_consumer_name'] = None
                # Map api_callback to metadata field for new API responses
                assistant_dict['metadata'] = assistant_dict.get(
                    'api_callback', '')

                return assistant_dict

        except sqlite3.Error as e:
            logger.error(
                f"Error getting assistant {assistant_id} with publication: {e}")
            return None
        finally:
            connection.close()

    def get_assistant_by_name(self, assistant_name: str, owner: Optional[str] = None):
        connection = self.get_connection()
        if connection:
            try:
                with connection:
                    cursor = connection.cursor()
                    # Get column names
                    cursor.execute(
                        f"PRAGMA table_info({self.table_prefix}assistants)")
                    columns = [column[1] for column in cursor.fetchall()]
                    if owner:
                        # Get assistant data
                        cursor.execute(f"SELECT * FROM {self.table_prefix}assistants WHERE name = ? AND owner = ?",
                                       (assistant_name, owner))
                    else:
                        # Get assistant data
                        cursor.execute(f"SELECT * FROM {self.table_prefix}assistants WHERE name = ?",
                                       (assistant_name,))
                    assistant_data = cursor.fetchone()

                    if assistant_data:
                        try:
                            # Create a dictionary mapping column names to values
                            assistant_dict = dict(zip(columns, assistant_data))
                            # Create Assistant object from dictionary
                            assistant = Assistant(
                                id=assistant_dict['id'],
                                name=assistant_dict['name'],
                                description=assistant_dict['description'],
                                owner=assistant_dict['owner'],
                                api_callback=assistant_dict['api_callback'],
                                system_prompt=assistant_dict['system_prompt'],
                                prompt_template=assistant_dict['prompt_template'],
                                RAG_endpoint=assistant_dict['RAG_endpoint'],
                                RAG_Top_k=assistant_dict['RAG_Top_k'],
                                RAG_collections=assistant_dict['RAG_collections'],
                                pre_retrieval_endpoint=assistant_dict['pre_retrieval_endpoint'],
                                post_retrieval_endpoint=assistant_dict['post_retrieval_endpoint']
                            )
                            return assistant
                        except Exception as e:
                            logger.error(f"Error creating assistant: {e}")
                            return None
                    else:
                        return None
            except sqlite3.Error as e:
                logger.error(f"Error getting assistant: {e}")
                return None
            finally:
                connection.close()
        return None

    def get_list_of_assistants(self, owner: str) -> List[Dict[str, Any]]:
        """Get list of assistants for an owner."""
        connection = self.get_connection()
        if not connection:
            return []  # Return empty list instead of None

        try:
            with connection:
                cursor = connection.cursor()
                # Get column names
                cursor.execute(
                    f"PRAGMA table_info({self.table_prefix}assistants)")
                columns = [column[1] for column in cursor.fetchall()]

                cursor.execute(
                    f"SELECT * FROM {self.table_prefix}assistants WHERE owner = ?", (owner,))
                assistants_data = cursor.fetchall()
#                logger.debug(f"Retrieved assistants data: {assistants_data}")

                # Convert the tuples to dictionaries with proper keys
                assistants_list = []
                for assistant_data in assistants_data:
                    assistant_dict = dict(zip(columns, assistant_data))
                    assistants_list.append({
                        'id': assistant_dict['id'],
                        'name': assistant_dict['name'],
                        'description': assistant_dict['description'],
                        'owner': assistant_dict['owner'],
                        'api_callback': assistant_dict['api_callback'],
                        'system_prompt': assistant_dict['system_prompt'],
                        'prompt_template': assistant_dict['prompt_template'],
                        'RAG_endpoint': assistant_dict['RAG_endpoint'],
                        'RAG_Top_k': assistant_dict['RAG_Top_k'],
                        'RAG_collections': assistant_dict['RAG_collections'],
                        'pre_retrieval_endpoint': assistant_dict['pre_retrieval_endpoint'],
                        'post_retrieval_endpoint': assistant_dict['post_retrieval_endpoint']
                    })
                return assistants_list
        except sqlite3.Error as e:
            logger.error(f"Error getting assistants: {e}")
            return []  # Return empty list on error
        finally:
            connection.close()

    def get_full_list_of_assistants(self):
        connection = self.get_connection()
        if connection:
            try:
                with connection:
                    cursor = connection.cursor()
                    # Get column names
                    cursor.execute(
                        f"PRAGMA table_info({self.table_prefix}assistants)")
                    columns = [column[1] for column in cursor.fetchall()]

                    cursor.execute(
                        f"SELECT * FROM {self.table_prefix}assistants")
                    assistants_data = cursor.fetchall()

                    # Convert the tuples to dictionaries with proper keys
                    assistants_list = []
                    for assistant_data in assistants_data:
                        assistant_dict = dict(zip(columns, assistant_data))
                        assistants_list.append({
                            'id': assistant_dict['id'],
                            'name': assistant_dict['name'],
                            'description': assistant_dict['description'],
                            'owner': assistant_dict['owner'],
                            'api_callback': assistant_dict['api_callback'],
                            'system_prompt': assistant_dict['system_prompt'],
                            'prompt_template': assistant_dict['prompt_template'],
                            'RAG_endpoint': assistant_dict['RAG_endpoint'],
                            'RAG_Top_k': assistant_dict['RAG_Top_k'],
                            'RAG_collections': assistant_dict['RAG_collections'],
                            'pre_retrieval_endpoint': assistant_dict['pre_retrieval_endpoint'],
                            'post_retrieval_endpoint': assistant_dict['post_retrieval_endpoint']
                        })
                    return assistants_list
            except sqlite3.Error as e:
                logger.error(f"Error getting assistants: {e}")
                return None
            finally:
                if connection:
                    connection.close()
                    logger.debug("Database connection closed")
        return None

    def get_all_assistants_with_publication(self) -> List[Dict[str, Any]]:
        """
        Get all assistants with publication data and correct published flag

        Returns:
            List[Dict[str, Any]]: List of assistant dictionaries with publication data
        """
        connection = self.get_connection()
        if not connection:
            return []

        assistants_list = []
        assistants_table = self._get_table_name('assistants')
        published_table = self._get_table_name('assistant_publish')

        try:
            with connection:
                cursor = connection.cursor()

                # Get assistants with publication data using LEFT JOIN
                query = f"""
                    SELECT
                        a.id, a.name, a.description, a.owner, a.api_callback,
                        a.system_prompt, a.prompt_template, a.RAG_endpoint, a.RAG_Top_k,
                        a.RAG_collections, a.pre_retrieval_endpoint, a.post_retrieval_endpoint,
                        p.group_id, p.group_name, p.oauth_consumer_name, p.created_at as published_at,
                        CASE 
                            WHEN p.oauth_consumer_name IS NOT NULL AND p.oauth_consumer_name != 'null' THEN 1 
                            ELSE 0 
                        END as published
                    FROM {assistants_table} a
                    LEFT JOIN {published_table} p ON a.id = p.assistant_id
                    ORDER BY a.id DESC
                """
                cursor.execute(query)
                rows = cursor.fetchall()

                # Get column names from the cursor description after execution
                columns = [desc[0] for desc in cursor.description]

                for row in rows:
                    assistant_dict = dict(zip(columns, row))
                    # Convert boolean flag back to Python boolean
                    assistant_dict['published'] = bool(
                        assistant_dict.get('published'))
                    # Handle null strings
                    if assistant_dict.get('oauth_consumer_name') == "null":
                        assistant_dict['oauth_consumer_name'] = None
                    assistants_list.append(assistant_dict)

                return assistants_list

        except sqlite3.Error as e:
            logger.error(f"Error getting all assistants with publication: {e}")
            return []
        finally:
            connection.close()

    def get_list_of_assitants_id_and_name(self):
        """Get list of assistants providing only id, name, owner, api_callback, and published status"""
        connection = self.get_connection()
        if not connection:
            return []
        assistants_list = []
        assistants_table = self._get_table_name('assistants')
        published_table = self._get_table_name('assistant_publish')
        try:
            with connection:
                cursor = connection.cursor()
                cursor.execute(f"""
                    SELECT 
                        a.id, a.name, a.owner, a.api_callback,
                        CASE 
                            WHEN p.oauth_consumer_name IS NOT NULL AND p.oauth_consumer_name != 'null' THEN 1 
                            ELSE 0 
                        END as published
                    FROM {assistants_table} a
                    LEFT JOIN {published_table} p ON a.id = p.assistant_id
                """)
                rows = cursor.fetchall()
                for row in rows:
                    assistants_list.append({
                        'id': row[0],
                        'name': row[1],
                        'owner': row[2],
                        'api_callback': row[3],
                        'published': bool(row[4])
                    })
                return assistants_list
        except sqlite3.Error as e:
            logger.error(f"Error getting list of assistants: {e}")
            return []
        finally:
            connection.close()

    def get_assistants_by_owner_paginated(self, owner: str, limit: int, offset: int) -> Tuple[List[Dict[str, Any]], int]:
        """Get a paginated list of assistants for an owner, including publication status."""
        connection = self.get_connection()
        if not connection:
            return [], 0

        assistants_list = []
        total_count = 0
        assistants_table = self._get_table_name('assistants')
        published_table = self._get_table_name('assistant_publish')

        try:
            with connection:
                cursor = connection.cursor()

                # Get total count for the owner
                count_query = f"SELECT COUNT(*) FROM {assistants_table} WHERE owner = ?"
                cursor.execute(count_query, (owner,))
                total_count = cursor.fetchone()[0]

                # Get paginated assistants with publication data using LEFT JOIN
                query = f"""
                    SELECT
                        a.id, a.name, a.description, a.owner, a.api_callback,
                        a.system_prompt, a.prompt_template, a.RAG_endpoint, a.RAG_Top_k,
                        a.RAG_collections, a.pre_retrieval_endpoint, a.post_retrieval_endpoint,
                        a.created_at, a.updated_at,
                        p.group_id, p.group_name, p.oauth_consumer_name, p.created_at as published_at,
                        CASE 
                            WHEN p.oauth_consumer_name IS NOT NULL AND p.oauth_consumer_name != 'null' THEN 1 
                            ELSE 0 
                        END as published
                    FROM {assistants_table} a
                    LEFT JOIN {published_table} p ON a.id = p.assistant_id
                    WHERE a.owner = ?
                    ORDER BY a.id DESC -- Or another suitable order
                    LIMIT ? OFFSET ?
                """
                cursor.execute(query, (owner, limit, offset))
                rows = cursor.fetchall()

                # Get column names from the cursor description after execution
                columns = [desc[0] for desc in cursor.description]

                # --- Add Logging --- #
                # logger.info(f"DB Query for owner '{owner}' (limit={limit}, offset={offset}) - Total Count: {total_count}")
                # logger.debug(f"DB Query Raw Rows ({len(rows)}): {rows}")
                # --- End Logging --- #

                for row in rows:
                    assistant_dict = dict(zip(columns, row))
                    # Convert boolean flag back to Python boolean
                    assistant_dict['published'] = bool(
                        assistant_dict.get('published'))
                    # Map api_callback to metadata field for new API responses
                    assistant_dict['metadata'] = assistant_dict.get(
                        'api_callback', '')
                    assistants_list.append(assistant_dict)

                return assistants_list, total_count

        except sqlite3.Error as e:
            logger.error(
                f"Error getting paginated assistants for owner {owner}: {e}")
            return [], 0  # Return empty list and 0 count on error
        finally:
            connection.close()

    def get_assistants_by_organization(self, organization_id: int) -> List[Dict[str, Any]]:
        """
        Get all assistants in an organization with publication status

        Args:
            organization_id: ID of the organization

        Returns:
            List of assistant dictionaries with publication info
        """
        connection = self.get_connection()
        if not connection:
            return []

        try:
            assistants_table = self._get_table_name('assistants')
            published_table = self._get_table_name('assistant_publish')

            with connection:
                cursor = connection.cursor()

                # Get all assistants in organization with publication data
                query = f"""
                    SELECT
                        a.id, a.name, a.description, a.owner, a.api_callback,
                        a.system_prompt, a.prompt_template, a.RAG_endpoint, a.RAG_Top_k,
                        a.RAG_collections, a.pre_retrieval_endpoint, a.post_retrieval_endpoint,
                        a.created_at, a.updated_at,
                        p.group_id, p.group_name, p.oauth_consumer_name, p.created_at as published_at,
                        CASE 
                            WHEN p.oauth_consumer_name IS NOT NULL AND p.oauth_consumer_name != 'null' THEN 1 
                            ELSE 0 
                        END as published
                    FROM {assistants_table} a
                    LEFT JOIN {published_table} p ON a.id = p.assistant_id
                    WHERE a.organization_id = ?
                    ORDER BY a.created_at DESC
                """
                cursor.execute(query, (organization_id,))
                rows = cursor.fetchall()

                columns = [desc[0] for desc in cursor.description]
                assistants_list = []

                for row in rows:
                    assistant_dict = dict(zip(columns, row))
                    assistant_dict['published'] = bool(
                        assistant_dict.get('published'))
                    assistant_dict['metadata'] = assistant_dict.get(
                        'api_callback', '')
                    assistants_list.append(assistant_dict)

                logger.info(
                    f"Retrieved {len(assistants_list)} assistants for organization {organization_id}")
                return assistants_list

        except sqlite3.Error as e:
            logger.error(
                f"Error getting assistants for organization {organization_id}: {e}")
            return []
        finally:
            connection.close()

    def delete_assistant(self, assistant_id, owner):
        connection = self.get_connection()
        if connection:
            try:
                # First, check if the assistant exists and belongs to the owner
                with connection:
                    cursor = connection.cursor()
                    cursor.execute(f"SELECT * FROM {self.table_prefix}assistants WHERE id = ? AND owner = ?",
                                   (assistant_id, owner))
                    existing_assistant = cursor.fetchone()

                    if not existing_assistant:
                        logger.warning(
                            f"Assistant {assistant_id} not found or doesn't belong to {owner}")
                        return False

                # If the assistant exists and belongs to the owner, proceed with deletion
                with connection:
                    cursor = connection.cursor()
                    # Deletion will cascade to assistant_publish due to FOREIGN KEY ON DELETE CASCADE
                    cursor.execute(f"DELETE FROM {self.table_prefix}assistants WHERE id = ? AND owner = ?",
                                   (assistant_id, owner))
                    logger.info(
                        f"Assistant {assistant_id} deleted successfully")
                    return True
            except sqlite3.Error as e:
                logger.error(f"Error deleting assistant: {e}")
                return False
            finally:
                if connection:
                    connection.close()
                    logger.debug("Database connection closed")
        return False

    def publish_assistant(self, assistant_id: int, assistant_name: str, assistant_owner: str,
                          group_id: str, group_name: str, oauth_consumer_name: Optional[str]) -> bool:  # Allow None for oauth_consumer_name
        """Publish an assistant. Uses INSERT OR REPLACE based on assistant_id primary key."""
        connection = self.get_connection()
        if connection:
            try:
                with connection:
                    cursor = connection.cursor()
                    # Using INSERT OR REPLACE because assistant_id is the primary key
                    cursor.execute(f"""
                        INSERT OR REPLACE INTO {self.table_prefix}assistant_publish
                        (assistant_id, assistant_name, assistant_owner, group_id,
                         group_name, oauth_consumer_name, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                    """, (assistant_id, assistant_name, assistant_owner, group_id,
                          group_name, oauth_consumer_name, int(time.time())))
                    logger.info(
                        f"Assistant {assistant_id} publication created/updated successfully")
                    return True
            except sqlite3.Error as e:
                # Specifically catch integrity errors for unique constraint violation
                if "UNIQUE constraint failed" in str(e) and "oauth_consumer_name" in str(e):
                    logger.error(
                        f"Error publishing assistant {assistant_id}: OAuth Consumer Name '{oauth_consumer_name}' is already in use.")
                    # Name already in use: logged, and False like any other failure
                    return False
                logger.error(f"Error publishing assistant {assistant_id}: {e}")
                return False
            finally:
                connection.close()
        return False

    def update_assistant_publication(self, assistant_id: int, group_id: str,
                                     group_name: str, oauth_consumer_name: Optional[str]) -> bool:
        """Update the publication record for an already-published assistant (#397).

        Updates group/oauth fields in place (name/owner are unchanged on update).
        Returns True if a publication row was updated.
        """
        connection = self.get_connection()
        if connection:
            try:
                with connection:
                    cursor = connection.cursor()
                    cursor.execute(f"""
                        UPDATE {self.table_prefix}assistant_publish
                        SET group_id = ?, group_name = ?, oauth_consumer_name = ?
                        WHERE assistant_id = ?
                    """, (group_id, group_name, oauth_consumer_name, assistant_id))
                    updated = cursor.rowcount
                    if updated > 0:
                        logger.info(f"Updated publication for assistant {assistant_id}")
                    else:
                        logger.warning(
                            f"update_assistant_publication: no publication row for assistant {assistant_id}")
                    return updated > 0
            except sqlite3.Error as e:
                if "UNIQUE constraint failed" in str(e) and "oauth_consumer_name" in str(e):
                    logger.error(
                        f"Error updating publication for {assistant_id}: oauth_consumer_name '{oauth_consumer_name}' already in use.")
                    return False
                logger.error(f"Error updating publication for assistant {assistant_id}: {e}")
                return False
            finally:
                connection.close()
        return False

    def get_published_assistants(self) -> list:
        """Get list of published assistants, optionally filtered by owner"""
        connection = self.get_connection()
        if connection:
            try:
                with connection:
                    cursor = connection.cursor()
                    query = f"SELECT * FROM {self.table_prefix}assistant_publish"
                    cursor.execute(query)
                    columns = [col[0] for col in cursor.description]
                    return [dict(zip(columns, row)) for row in cursor.fetchall()]
            except sqlite3.Error as e:
                logger.error(f"Error getting published assistants: {e}")
                return []
            finally:
                connection.close()
        return []

    def unpublish_assistant(self, assistant_id: int) -> bool:
        """Remove the publication record for an assistant"""
        connection = self.get_connection()
        if connection:
            try:
                with connection:
                    cursor = connection.cursor()
                    # Delete based only on assistant_id as it's the primary key
                    cursor.execute(
                        f"DELETE FROM {self.table_prefix}assistant_publish WHERE assistant_id = ?",
                        (assistant_id,)
                    )
                    deleted_count = cursor.rowcount
                    if deleted_count > 0:
                        logger.info(f"Unpublished assistant {assistant_id}")
                    else:
                        logger.warning(
                            f"Attempted to unpublish assistant {assistant_id}, but no publication record was found.")
                    # Return True if a record was deleted, False otherwise
                    return deleted_count > 0
            except sqlite3.Error as e:
                logger.error(
                    f"Error unpublishing assistant {assistant_id}: {e}")
                return False
            finally:
                connection.close()
        return False

    def update_assistant(self, assistant_id: int, assistant: Assistant) -> bool:
        """
        Update an existing assistant in the database.

        IMPORTANT: The database column 'api_callback' stores what is semantically 'metadata'.
        Deprecated fields are always set to empty strings regardless of input.
        """
        connection = self.get_connection()
        if connection:
            try:
                with connection:
                    cursor = connection.cursor()
                    cursor.execute(f"""
                        UPDATE {self.table_prefix}assistants 
                        SET name = ?, description = ?, owner = ?, api_callback = ?, 
                            system_prompt = ?, prompt_template = ?, RAG_endpoint = ?, 
                            RAG_Top_k = ?, RAG_collections = ?, pre_retrieval_endpoint = ?, 
                            post_retrieval_endpoint = ?
                        WHERE id = ?
                    """, (assistant.name, assistant.description, assistant.owner,
                          assistant.api_callback,  # This stores the metadata content
                          assistant.system_prompt, assistant.prompt_template,
                          "",  # RAG_endpoint - DEPRECATED, always empty
                          assistant.RAG_Top_k, assistant.RAG_collections,
                          "",  # pre_retrieval_endpoint - DEPRECATED, always empty
                          "",  # post_retrieval_endpoint - DEPRECATED, always empty
                          assistant_id))
                    return cursor.rowcount > 0
            except sqlite3.Error as e:
                logger.error(f"Error updating assistant: {e}")
                return False
            finally:
                connection.close()
                logger.debug("Database connection closed")
        return False

    def get_published_assistants_by_owner(self, owner: str) -> list:
        """Get list of published assistants filtered by owner"""
        connection = self.get_connection()
        if connection:
            try:
                with connection:
                    cursor = connection.cursor()
                    query = f"SELECT * FROM {self.table_prefix}assistant_publish WHERE assistant_owner = ?"
                    cursor.execute(query, (owner,))
                    columns = [col[0] for col in cursor.description]
                    return [dict(zip(columns, row)) for row in cursor.fetchall()]
            except sqlite3.Error as e:
                logger.error(
                    f"Error getting published assistants for owner {owner}: {e}")
                return []
            finally:
                connection.close()
        return []

    def get_publication_by_assistant_id(self, assistant_id: int) -> Optional[Dict[str, Any]]:
        """
        Get the publication record for a specific assistant ID

        Args:
            assistant_id: The assistant ID to get publication for

        Returns:
            Optional[Dict[str, Any]]: The publication record if found, None otherwise
        """
        connection = self.get_connection()
        if not connection:
            return None

        try:
            with connection:
                cursor = connection.cursor()
                cursor.execute(
                    f"SELECT * FROM {self.table_prefix}assistant_publish WHERE assistant_id = ?",
                    (assistant_id,)
                )
                result = cursor.fetchone()

                if not result:
                    return None

                # Get column names
                columns = [col[0] for col in cursor.description]

                # Create a dictionary mapping column names to values
                pub_record = dict(zip(columns, result))

                # Process oauth_consumer_name
                if pub_record.get('oauth_consumer_name') == "null":
                    pub_record['oauth_consumer_name'] = None

                return pub_record

        except sqlite3.Error as e:
            logger.error(
                f"Error getting publication for assistant {assistant_id}: {e}")
            return None
        finally:
            connection.close()

    def update_assistant_name(self, assistant_id: int, new_name: str) -> bool:
        """
        Update assistant name (for migration operations).

        Args:
            assistant_id: Assistant ID
            new_name: New assistant name

        Returns:
            True if updated, False otherwise
        """
        connection = self.get_connection()
        if not connection:
            return False

        try:
            with connection:
                cursor = connection.cursor()
                current_time = int(time.time())

                cursor.execute(f"""
                    UPDATE {self.table_prefix}assistants 
                    SET name = ?, updated_at = ?
                    WHERE id = ?
                """, (new_name, current_time, assistant_id))

                success = cursor.rowcount > 0
                if success:
                    logger.info(
                        f"Updated assistant {assistant_id} name to '{new_name}'")

                return success

        except sqlite3.Error as e:
            logger.error(f"Database error updating assistant name: {e}")
            return False
        finally:
            connection.close()

    def get_all_assistants(self) -> List[Dict[str, Any]]:
        """
        Get all assistants (for admin operations like OWI group sync)

        Returns:
            List of all assistants
        """
        connection = self.get_connection()
        if not connection:
            return []

        try:
            with connection:
                cursor = connection.cursor()

                cursor.execute(f"""
                    SELECT 
                        id,
                        organization_id,
                        name,
                        description,
                        owner,
                        api_callback as metadata,
                        system_prompt,
                        prompt_template,
                        RAG_Top_k,
                        RAG_collections,
                        created_at,
                        updated_at,
                        published,
                        published_at,
                        group_id,
                        group_name
                    FROM {self.table_prefix}assistants
                    ORDER BY created_at DESC
                """)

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
                        'published': row[12],
                        'published_at': row[13],
                        'group_id': row[14],
                        'group_name': row[15]
                    })

                return assistants

        except sqlite3.Error as e:
            logger.error(f"Database error getting all assistants: {e}")
            return []
        finally:
            connection.close()

    def get_published_assistant_by_id(self, assistant_id: int) -> Optional[Dict[str, Any]]:
        """Alias for get_publication_by_assistant_id for consistency"""
        return self.get_publication_by_assistant_id(assistant_id)
