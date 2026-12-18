"""
Chat Analytics Service Layer
Provides analytics and insights into chat conversations for learning assistants.

Both activity conversations and Creator chats live in the LAMB database.

Features:
- List chats for a specific assistant (unified view)
- Get chat details with messages
- Calculate usage statistics
- Activity timeline

Privacy:
- Organization configuration determines if user data is anonymized (default: yes)
- Unified activity conversations also require activity teaching access and enabled transcript visibility

Created: December 27, 2025
Updated: December 29, 2025 - Added LAMB internal chat support
"""

from typing import Optional, Dict, Any, List
from datetime import datetime
import json
from contextlib import closing
from lamb.database_manager import LambDatabaseManager
from lamb.logging_config import get_logger
from lamb.native_chat import file_counts, transcript

logger = get_logger(__name__, component="SERVICE")


class ChatAnalyticsService:
    """Analytics for activity conversations and Creator chats."""
    
    def __init__(self):
        self.lamb_db = LambDatabaseManager()

    def for_auth(self, auth):
        """A request-local view: assistant ownership does not grant activity access.

        Activity conversations are read by the activity's owner and by the Creator accounts that
        entered it from the LMS as instructors in the last 180 days, whoever owns the assistant
        (lamb.teacher_access). Teachers always read; confidentiality hides only the author."""
        from copy import copy
        from lamb.teacher_access import cutoff
        scoped = copy(self)
        scoped.reviewer = (auth.organization["id"], auth.user.get("user_email") or auth.user.get("email"), auth.user["id"],
                           cutoff())
        scoped.auth = auth
        return scoped

    def _activity_filter(self):
        if not getattr(self, "reviewer", None):
            return "0", []
        p = self.lamb_db.table_prefix
        return (f"""EXISTS (SELECT 1 FROM {p}lti_activities a WHERE a.id=c.activity_id
            AND a.organization_id=? AND a.status='active'
            AND (a.owner_email=? OR EXISTS (SELECT 1 FROM {p}activity_instructors i
                WHERE i.activity_id=a.id AND i.creator_user_id=? AND i.verified_at>?)))""", list(self.reviewer))

    def _creator_chats_hidden(self, assistant_id):
        """A teacher who reads only as an activity's instructor does not read the assistant's Creator chats."""
        auth = getattr(self, "auth", None)
        if auth is None:
            return False
        from lamb.teacher_access import level
        return level(auth, int(assistant_id)) == "activity"

    def can_read_references(self, assistant_id, references):
        """Check evidence in batches without retrieving or parsing the transcripts."""
        if not isinstance(references, list):
            return False
        groups = {'activity': set(), 'lamb_internal': set()}
        identified = set()
        for ref in references:
            if not isinstance(ref, dict):
                return False
            source, chat_id = ref.get('source'), ref.get('chat_id')
            if source not in ('activity', 'lamb_internal') or not isinstance(chat_id, str) or not chat_id:
                return False
            groups[source].add(chat_id)
            if source == 'activity' and ref.get('identified'):
                identified.add(chat_id)
        if not references:
            return True
        if not getattr(self, 'reviewer', None):
            return False
        if groups['lamb_internal'] and self._creator_chats_hidden(assistant_id):
            return False
        p = self.lamb_db.table_prefix
        condition, args = self._activity_filter()
        with closing(self.lamb_db.get_connection()) as db:
            db.execute('BEGIN')
            for source, keys in groups.items():
                ids = list(keys)
                for start in range(0, len(ids), 400):
                    batch = ids[start:start + 400]
                    match = ','.join('?' for _ in batch)
                    params = [assistant_id, *batch]
                    if source == 'activity':
                        sql = f"""SELECT c.id, c.display_name FROM {p}activity_chat_reports c
                                  WHERE c.assistant_id=? AND c.id IN ({match}) AND {condition}"""
                        params.extend(args)
                    else:
                        sql = f"SELECT id, NULL FROM {p}lamb_chats WHERE assistant_id=? AND id IN ({match})"
                    visible = {key for key, name in db.execute(sql, params)
                               if source != 'activity' or key not in identified or name}
                    if visible != set(batch):
                        return False
        return True

    def analysis_inventory(self, assistant_id, start_date=None, end_date=None, limit=20):
        """Bounded two-source sample with uncapped counts and explicit source failures."""
        from contextlib import closing
        candidates, source_status, totals = [], {}, {}
        for source, db, table, predicate, identifier in (
            ('activity', self.lamb_db, f'{self.lamb_db.table_prefix}activity_chat_reports', 'c.assistant_id=?', assistant_id),
            ('lamb_internal', self.lamb_db, f'{self.lamb_db.table_prefix}lamb_chats', 'c.assistant_id=?', assistant_id)):
            if source == 'lamb_internal' and self._creator_chats_hidden(assistant_id):
                continue
            params = [identifier]
            if source == 'activity':
                boundary, boundary_params = self._activity_filter()
                predicate += ' AND ' + boundary
                params.extend(boundary_params)
            for name, bound, operator in [('created_at', start_date, '>='), ('created_at', end_date, '<=')]:
                if bound:
                    predicate += f' AND c.{name}{operator}?'
                    params.append(bound.timestamp())
            try:
                with closing(db.get_connection()) as connection:
                    connection.execute('BEGIN')
                    total = connection.execute(f'SELECT COUNT(*) FROM {table} c WHERE {predicate}', params).fetchone()[0]
                    rows = connection.execute(f'SELECT c.id, c.created_at FROM {table} c WHERE {predicate} ORDER BY c.created_at DESC, c.id DESC LIMIT ?', [*params, limit]).fetchall()
                totals[source] = total
                source_status[source] = 'available'
                candidates.extend({'id': row[0], 'created_at': datetime.utcfromtimestamp(row[1]).isoformat()+'Z', 'source': source} for row in rows)
            except Exception:
                source_status[source] = 'unavailable'
        if not totals:
            return {'error': 'All activity sources are unavailable'}
        candidates.sort(key=lambda c: (c['created_at'], c['id']), reverse=True)
        return {'chats': candidates[:limit], 'total': sum(totals.values()), 'total_by_source': totals,
                'source_status': source_status, 'sources_complete': all(v == 'available' for v in source_status.values())}
    
    # Backward compatibility alias
    @property
    def db(self):
        return self.lamb_db
    
    def chat_query(self, assistant_id, start_date=None, end_date=None, user_id=None,
                   search_content=None, anonymize_users=True):
        """One filtered projection for the Creator list and CSV, before pagination.

        The activity view already withholds names for confidential activities. Do not
        supply a student identifier for filtering or let an internal Creator ID select
        a student with a coincidentally equal numeric ID.
        """
        p = self.lamb_db.table_prefix
        boundary, reviewers = self._activity_filter()
        display = "NULL" if anonymize_users else "c.display_name"
        sql = f"""SELECT c.id, c.title, c.created_at, c.updated_at, c.chat,
                         NULL AS user_id, {display} AS user_name, NULL AS user_email, 'activity' AS source
                  FROM {p}activity_chat_reports c WHERE c.assistant_id=? AND {boundary}"""
        params = [assistant_id, *reviewers]
        if not self._creator_chats_hidden(assistant_id):
            uid = "CAST(c.user_id AS TEXT)"
            name, email = "COALESCE(NULLIF(u.user_name,''), 'Creator')", "u.user_email"
            if anonymize_users:
                uid = name = "'Creator_' || c.user_id"
                email = "NULL"
            sql += f""" UNION ALL
                SELECT c.id, c.title, c.created_at, c.updated_at, c.chat, {uid}, {name}, {email}, 'lamb_internal'
                FROM {p}lamb_chats c LEFT JOIN {p}Creator_users u ON u.id=c.user_id
                WHERE c.assistant_id=?"""
            params.append(assistant_id)
        where = []
        for field, value in (("created_at >= ?", start_date), ("created_at <= ?", end_date)):
            if value:
                where.append(field)
                params.append(value.timestamp())
        if user_id:
            where.append("user_id = ?")
            params.append(str(user_id))
        if search_content:
            where.append("chat LIKE ?")
            params.append(f"%{search_content}%")
        predicate = " WHERE " + " AND ".join(where) if where else ""
        return f"SELECT * FROM ({sql}){predicate}", params

    def get_chats_for_assistant(
        self, assistant_id: int, start_date: Optional[datetime] = None, end_date: Optional[datetime] = None,
        user_id: Optional[str] = None, search_content: Optional[str] = None, page: int = 1, per_page: int = 20,
        anonymize_users: bool = True
    ) -> Dict[str, Any]:
        """Paginate only after combining the two authorized sources."""
        try:
            sql, params = self.chat_query(assistant_id, start_date, end_date, user_id, search_content, anonymize_users)
            total = self._execute_query(f"SELECT COUNT(*) FROM ({sql})", tuple(params), fetch_one=True)[0]
            rows = self._execute_query(
                sql + " ORDER BY created_at DESC, id DESC, source LIMIT ? OFFSET ?",
                (*params, per_page, (page - 1) * per_page))
            chats = []
            for cid, title, created, updated, raw, uid, name, email, source in rows:
                try:
                    count = len(json.loads(raw or '{}').get("history", {}).get("messages", {}))
                except (ValueError, TypeError, AttributeError):
                    count = 0
                chats.append({
                    "id": cid, "title": title or "Untitled Chat", "message_count": count,
                    "created_at": datetime.fromtimestamp(created).isoformat() if isinstance(created, (int, float)) else str(created),
                    "updated_at": datetime.fromtimestamp(updated).isoformat() if isinstance(updated, (int, float)) else str(updated),
                    "source": source, "user_id": uid, "user_name": name, "user_email": email,
                })
            return {"chats": chats, "total": total, "page": page, "per_page": per_page,
                    "total_pages": (total + per_page - 1) // per_page}
        except Exception as e:
            logger.error(f"Error getting chats for assistant {assistant_id}: {e}")
            return {"chats": [], "total": 0, "page": page, "per_page": per_page, "total_pages": 0, "error": str(e)}

    def get_chat_detail(
        self,
        chat_id: str,
        assistant_id: int,
        anonymize_users: bool = True
    ) -> Optional[Dict[str, Any]]:
        """
        Get detailed chat conversation with all messages.

        Args:
            chat_id: Chat ID (can be OWI or LAMB internal)
            assistant_id: LAMB assistant ID (for verification)
            anonymize_users: If True, replace user identifiers with anonymous ID

        Returns:
            Dict with chat details and messages, or None if not found
        """
        try:
            # First try OWI database (external chats)
            activity_result = self._get_activity_chat_detail(chat_id, assistant_id, anonymize_users)
            if activity_result:
                return activity_result

            # If not found in OWI, try LAMB internal database
            lamb_result = self._get_lamb_chat_detail(chat_id, assistant_id, anonymize_users)
            if lamb_result:
                return lamb_result

            # Chat not found in either database
            logger.warning(f"Chat {chat_id} not found in the activity or Creator records")
            return None

        except Exception as e:
            logger.error(f"Error getting chat detail {chat_id}: {e}")
            return None

    def _get_activity_chat_detail(
        self,
        chat_id: str,
        assistant_id: int,
        anonymize_users: bool = True
    ) -> Optional[Dict[str, Any]]:
        """Get an authorized native activity transcript."""
        try:
            model_pattern = assistant_id

            boundary, boundary_params = self._activity_filter()
            query = f"""
                SELECT
                    c.id,
                    c.user_id,
                    c.title,
                    c.created_at,
                    c.updated_at,
                    c.chat,
                    c.display_name as user_name,
                    NULL as user_email
                FROM {self.lamb_db.table_prefix}activity_chat_reports c
                WHERE c.id = ? AND c.assistant_id = ? AND {boundary}
            """

            result = self._execute_query(query, (chat_id, model_pattern, *boundary_params), fetch_one=True)

            if not result:
                return None

            chat_id, user_id, title, created_at, updated_at, chat_json, user_name, user_email = result

            # Parse chat JSON
            messages = []
            try:
                chat_data = json.loads(chat_json) if chat_json else {}
                counts = file_counts(self._execute_query, self.lamb_db.table_prefix, chat_id)
                messages = transcript(chat_data, counts=counts, iso=True)
            except (ValueError, TypeError) as e:
                logger.warning(f"Error parsing activity chat JSON for {chat_id}: {e}")

            # Handle timestamps
            if isinstance(created_at, (int, float)):
                created_at_str = datetime.fromtimestamp(created_at).isoformat()
            else:
                created_at_str = str(created_at)

            if isinstance(updated_at, (int, float)):
                updated_at_str = datetime.fromtimestamp(updated_at).isoformat()
            else:
                updated_at_str = str(updated_at)

            # Build user info - for OWI chats (end users/LTI users), always anonymize
            user_info = {
                "id": None,
                "name": user_name,
                "email": None
            }

            return {
                "id": chat_id,
                "title": title or "Untitled Chat",
                "user": user_info,
                **({"originator":user_name} if user_name else {}),
                "created_at": created_at_str,
                "updated_at": updated_at_str,
                "messages": messages
            }

        except Exception as e:
            logger.error(f"Error getting activity chat detail {chat_id}: {e}")
            return None

    def _get_lamb_chat_detail(
        self,
        chat_id: str,
        assistant_id: int,
        anonymize_users: bool = True
    ) -> Optional[Dict[str, Any]]:
        """Get chat detail from LAMB internal database"""
        if self._creator_chats_hidden(assistant_id):
            return None
        try:
            # Get chat from LAMB database
            chat = self.lamb_db.get_lamb_chat(chat_id)
            if not chat:
                return None

            # Verify it belongs to the requested assistant
            if chat.get("assistant_id") != assistant_id:
                logger.warning(f"Chat {chat_id} does not belong to assistant {assistant_id}")
                return None

            # Get user info
            user_id = chat.get("user_id")
            creator_user = self.lamb_db.get_creator_user_by_id(user_id) if user_id else None

            # Parse messages from chat JSON
            messages = []
            try:
                chat_data = chat.get("chat", {})
                messages = transcript(chat_data, iso=True)
            except (ValueError, TypeError) as e:
                logger.warning(f"Error parsing Creator chat JSON for {chat_id}: {e}")

            # Handle timestamps
            created_at = chat.get("created_at")
            updated_at = chat.get("updated_at")

            if isinstance(created_at, (int, float)):
                created_at_str = datetime.fromtimestamp(created_at).isoformat()
            else:
                created_at_str = str(created_at)

            if isinstance(updated_at, (int, float)):
                updated_at_str = datetime.fromtimestamp(updated_at).isoformat()
            else:
                updated_at_str = str(updated_at)

            # Build user info - for LAMB internal chats (creator users), show real info by default
            # Only anonymize if explicitly configured to do so
            if anonymize_users:
                user_info = {
                    "id": f"Creator_{user_id}",
                    "name": f"Creator_{user_id}",
                    "email": None
                }
            else:
                user_info = {
                    "id": str(user_id),
                    "name": creator_user.get("user_name", "Creator") if creator_user else "Creator",
                    "email": creator_user.get("user_email") if creator_user else None
                }

            return {
                "id": chat_id,
                "title": chat.get("title", "Untitled Chat"),
                "user": user_info,
                "created_at": created_at_str,
                "updated_at": updated_at_str,
                "messages": messages
            }

        except Exception as e:
            logger.error(f"Error getting LAMB chat detail {chat_id}: {e}")
            return None
    
    def get_assistant_stats(
        self,
        assistant_id: int,
        start_date: Optional[datetime] = None,
        end_date: Optional[datetime] = None
    ) -> Dict[str, Any]:
        """
        Get usage statistics for an assistant.
        
        Args:
            assistant_id: LAMB assistant ID
            start_date: Stats from this date
            end_date: Stats until this date
            
        Returns:
            Dict with statistics
        """
        try:
            model_pattern = assistant_id
            
            # Build WHERE clause
            where_clauses = ["c.assistant_id = ?"]
            params = [model_pattern]
            
            if start_date:
                where_clauses.append("c.created_at >= ?")
                params.append(start_date.timestamp())
            
            if end_date:
                where_clauses.append("c.created_at <= ?")
                params.append(end_date.timestamp())
            
            boundary, boundary_params = self._activity_filter()
            where_clauses.append(boundary)
            params.extend(boundary_params)
            where_sql = " AND ".join(where_clauses)
            
            # Get basic stats
            stats_query = f"""
                SELECT 
                    COUNT(*) as chat_count,
                    COUNT(DISTINCT c.user_id) as unique_users
                FROM {self.lamb_db.table_prefix}activity_chat_reports c
                WHERE {where_sql}
            """
            
            stats_result = self._execute_query(stats_query, tuple(params), fetch_one=True)
            
            chat_count = stats_result[0] if stats_result else 0
            unique_users = stats_result[1] if stats_result else 0
            
            # Get all chats to count messages (SQLite JSON functions are limited)
            chats_query = f"""
                SELECT c.chat
                FROM {self.lamb_db.table_prefix}activity_chat_reports c
                WHERE {where_sql}
            """
            
            chats_result = self._execute_query(chats_query, tuple(params))
            
            total_messages = 0
            for row in (chats_result or []):
                try:
                    chat_data = json.loads(row[0]) if row[0] else {}
                    messages = chat_data.get("history", {}).get("messages", {})
                    total_messages += len(messages)
                except (json.JSONDecodeError, TypeError):
                    pass
            
            # Count Creator chats under the same authorization and date boundaries.
            sql, chat_params = self.chat_query(assistant_id, start_date, end_date)
            lamb_chat_count, lamb_unique_users, lamb_messages = self._execute_query(
                f"""SELECT COUNT(*), COUNT(DISTINCT user_id), COALESCE(SUM(
                    (SELECT COUNT(*) FROM json_each(CASE WHEN json_valid(chat) THEN chat END, '$.history.messages'))
                    ), 0) FROM ({sql}) WHERE source='lamb_internal'""",
                tuple(chat_params), fetch_one=True)

            # Combine stats
            total_chat_count = chat_count + lamb_chat_count
            # Note: unique_users might overlap, but we count separately for simplicity
            total_unique_users = unique_users + lamb_unique_users  
            total_all_messages = total_messages + lamb_messages
            
            avg_messages = total_all_messages / total_chat_count if total_chat_count > 0 else 0
            
            # Build period info
            period = {
                "start": start_date.isoformat() if start_date else None,
                "end": end_date.isoformat() if end_date else None
            }
            
            return {
                "assistant_id": assistant_id,
                "period": period,
                "stats": {
                    "total_chats": total_chat_count,
                    "unique_users": total_unique_users,
                    "total_messages": total_all_messages,
                    "avg_messages_per_chat": round(avg_messages, 1),
                    # Breakdown by source
                    "owi_chats": chat_count,
                    "lamb_internal_chats": lamb_chat_count
                }
            }
            
        except Exception as e:
            logger.error(f"Error getting stats for assistant {assistant_id}: {e}")
            return {
                "assistant_id": assistant_id,
                "period": {"start": None, "end": None},
                "stats": {
                    "total_chats": 0,
                    "unique_users": 0,
                    "total_messages": 0,
                    "avg_messages_per_chat": 0
                },
                "error": str(e)
            }
    
    def get_assistant_timeline(
        self,
        assistant_id: int,
        period: str = "day",
        start_date: Optional[datetime] = None,
        end_date: Optional[datetime] = None
    ) -> Dict[str, Any]:
        """
        Get chat activity timeline for an assistant.
        
        Args:
            assistant_id: LAMB assistant ID
            period: Aggregation period - "day", "week", or "month"
            start_date: Timeline from this date
            end_date: Timeline until this date
            
        Returns:
            Dict with timeline data points
        """
        try:
            model_pattern = assistant_id
            
            # Build WHERE clause
            where_clauses = ["c.assistant_id = ?"]
            params = [model_pattern]
            
            if start_date:
                where_clauses.append("c.created_at >= ?")
                params.append(start_date.timestamp())
            
            if end_date:
                where_clauses.append("c.created_at <= ?")
                params.append(end_date.timestamp())
            
            boundary, boundary_params = self._activity_filter()
            where_clauses.append(boundary)
            params.extend(boundary_params)
            where_sql = " AND ".join(where_clauses)
            
            # Determine date format based on period
            if period == "month":
                date_format = "%Y-%m"
            elif period == "week":
                date_format = "%Y-%W"  # Year and week number
            else:  # day
                date_format = "%Y-%m-%d"
            
            # Get chats with their dates
            query = f"""
                SELECT 
                    c.created_at,
                    c.chat
                FROM {self.lamb_db.table_prefix}activity_chat_reports c
                WHERE {where_sql}
                ORDER BY c.created_at ASC
            """
            
            results = self._execute_query(query, tuple(params))
            
            # Aggregate by period
            timeline_data = {}
            
            for row in (results or []):
                created_at, chat_json = row
                
                # Convert timestamp to date string
                if isinstance(created_at, (int, float)):
                    dt = datetime.fromtimestamp(created_at)
                else:
                    try:
                        dt = datetime.fromisoformat(str(created_at).replace('Z', '+00:00'))
                    except ValueError:
                        continue
                
                date_key = dt.strftime(date_format)
                
                # Count messages
                message_count = 0
                try:
                    chat_data = json.loads(chat_json) if chat_json else {}
                    messages = chat_data.get("history", {}).get("messages", {})
                    message_count = len(messages)
                except (json.JSONDecodeError, TypeError):
                    pass
                
                if date_key not in timeline_data:
                    timeline_data[date_key] = {"chat_count": 0, "message_count": 0}
                
                timeline_data[date_key]["chat_count"] += 1
                timeline_data[date_key]["message_count"] += message_count
            
            # Convert to list
            data = [
                {
                    "date": date_key,
                    "chat_count": values["chat_count"],
                    "message_count": values["message_count"]
                }
                for date_key, values in sorted(timeline_data.items())
            ]
            
            return {
                "assistant_id": assistant_id,
                "period": period,
                "data": data
            }
            
        except Exception as e:
            logger.error(f"Error getting timeline for assistant {assistant_id}: {e}")
            return {
                "assistant_id": assistant_id,
                "period": period,
                "data": [],
                "error": str(e)
            }
    
    def get_unique_models(self) -> List[str]:
        """
        Get list of unique models (assistants) that have been used in chats.
        Inspired by openwebui-db-inspect functionality.
        
        Returns:
            List of model identifiers
        """
        try:
            boundary, params = self._activity_filter()
            query = f"""SELECT DISTINCT 'lamb_assistant.' || c.assistant_id
                FROM {self.lamb_db.table_prefix}activity_chat_reports c WHERE {boundary}"""
            results = self._execute_query(query, params)

            return [row[0] for row in (results or [])]
            
        except Exception as e:
            logger.error(f"Error getting unique models: {e}")
            return []
    
    def _execute_query(
        self, 
        query: str, 
        params: tuple = (), 
        fetch_one: bool = False
    ) -> Optional[Any]:
        """Execute a read against LAMB."""
        with closing(self.lamb_db.get_connection()) as db:
            rows = db.execute(query, params)
            return rows.fetchone() if fetch_one else rows.fetchall()
