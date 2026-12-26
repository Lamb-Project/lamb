"""An assistant's anonymized activity in Creator, exports and LEGATUS.

The LTI dashboard has a separate projection for a teacher reviewing their class.
Keep author metadata out of the Creator queries, including analytics inputs.
"""
from contextlib import closing
from datetime import datetime
import json
from typing import NamedTuple

from lamb import teacher_access
from lamb.database_manager import LambDatabaseManager
from lamb.logging_config import get_logger
from lamb.native_chat import attachment_types, transcript

logger = get_logger(__name__, component="SERVICE")


class Source(NamedTuple):
    table: str
    where: str
    params: tuple
    title: str = "c.title"
    actor: str = "c.user_id"  # Used only inside COUNT(DISTINCT ...).


def _dates(condition, params, start, end, field="c.created_at"):
    for operator, bound in ((">=", start), ("<=", end)):
        if bound is not None:
            condition += f" AND {field} {operator} ?"
            params += (bound.timestamp(),)
    return condition, params


def _iso(value):
    return datetime.fromtimestamp(value).isoformat() if isinstance(value, (int, float)) else str(value)


class ChatAnalyticsService:
    def __init__(self):
        self.lamb_db = LambDatabaseManager()

    def for_auth(self, auth):
        """One request only. Never change the reader on a shared service."""
        from copy import copy
        scoped = copy(self)
        scoped.reviewer = (auth.organization["id"], auth.user.get("user_email") or auth.user.get("email"),
                           auth.user["id"], teacher_access.cutoff())
        scoped.auth = auth
        return scoped

    def _activity_filter(self, whole_assistant=False):
        if not getattr(self, "reviewer", None):
            return "0", ()
        p = self.lamb_db.table_prefix
        condition = f"""EXISTS (SELECT 1 FROM {p}lti_activities a WHERE a.id=c.activity_id
            AND a.organization_id=? AND a.status='active'"""
        if whole_assistant:
            return condition + ")", (self.reviewer[0],)
        return condition + f" AND {teacher_access.teaching_filter(p)})", (*self.reviewer, self.reviewer[2])

    def _sources(self, assistant_id, *, aggregate=False):
        """One set of authorized predicates for every projection and saved reference."""
        p = self.lamb_db.table_prefix
        auth = getattr(self, "auth", None)
        level = teacher_access.level(auth, int(assistant_id)) if auth else None
        whole = level == "full" or (aggregate and level == "aggregate")
        boundary, params = self._activity_filter(whole)
        sources = {"activity": Source(f"{p}activity_chat_reports c",
                                      f"c.assistant_id=? AND {boundary}", (assistant_id, *params))}
        if whole or (not auth and getattr(self, "reviewer", None)):
            sources["lamb_internal"] = Source(f"{p}lamb_chats c", "c.assistant_id=?", (assistant_id,))
        if whole:
            # One row per stored conversation. The key is evidence of origin,
            # never a participant. Calling an assistant without history is a call only.
            sources["api"] = Source(
                f"{p}conversations c JOIN {p}access_keys k ON k.id=c.key_id",
                """c.assistant_id=? AND k.organization_id=? AND k.origin='teacher'
                   AND EXISTS (SELECT 1 FROM json_each(CASE WHEN json_valid(c.chat) THEN c.chat END,
                                                       '$.history.messages'))""",
                (assistant_id, self.reviewer[0]), "'API conversation'", "NULL")
        return sources

    def can_read_references(self, assistant_id, references):
        """Check exact sources in batches. Old named reports require fresh analysis."""
        if not isinstance(references, list) or not getattr(self, "reviewer", None):
            return False
        sources = self._sources(assistant_id)
        groups = {}
        for ref in references:
            if not isinstance(ref, dict) or ref.get("identified") or ref.get("originator"):
                return False
            source, chat_id = ref.get("source"), ref.get("chat_id")
            if not isinstance(source, str) or source not in sources or not isinstance(chat_id, str) or not chat_id:
                return False
            groups.setdefault(source, set()).add(chat_id)
        with closing(self.lamb_db.get_connection()) as db:
            db.execute("BEGIN")
            for source, keys in groups.items():
                spec = sources[source]
                ids = list(keys)
                for start in range(0, len(ids), 400):
                    batch = ids[start:start + 400]
                    match = ",".join("?" for _ in batch)
                    sql = f"SELECT c.id FROM {spec.table} WHERE {spec.where} AND c.id IN ({match})"
                    if {row[0] for row in db.execute(sql, (*spec.params, *batch))} != set(batch):
                        return False
        return True

    def analysis_inventory(self, assistant_id, start_date=None, end_date=None, limit=20):
        """Bounded sample with uncapped counts. Distinguish an unavailable source from an empty one."""
        candidates, source_status, totals = [], {}, {}
        for name, spec in self._sources(assistant_id).items():
            condition, params = _dates(spec.where, spec.params, start_date, end_date)
            query = f"FROM {spec.table} WHERE {condition}"
            try:
                with closing(self.lamb_db.get_connection()) as connection:
                    connection.execute("BEGIN")
                    total = connection.execute(f"SELECT COUNT(*) {query}", params).fetchone()[0]
                    rows = connection.execute(
                        f"SELECT c.id, c.created_at {query} ORDER BY c.created_at DESC, c.id DESC LIMIT ?",
                        (*params, limit)).fetchall()
                candidates.extend({"id": row[0], "created_at": datetime.utcfromtimestamp(row[1]).isoformat()+"Z",
                                   "source": name} for row in rows)
                totals[name] = total
                source_status[name] = "available"
            except Exception:
                source_status[name] = "unavailable"
        if not totals:
            return {"error": "All activity sources are unavailable"}
        candidates.sort(key=lambda c: (c["created_at"], c["id"]), reverse=True)
        return {"chats": candidates[:limit], "total": sum(totals.values()), "total_by_source": totals,
                "source_status": source_status, "sources_complete": all(v == "available" for v in source_status.values())}

    @property
    def db(self):
        return self.lamb_db

    def chat_query(self, assistant_id, start_date=None, end_date=None, user_id=None,
                   search_content=None, anonymize_users=True, *, source=None, aggregate=False):
        """Apply filters before pagination. Legacy parameters cannot enable identification."""
        pieces, params = [], []
        for name, spec in self._sources(assistant_id, aggregate=aggregate).items():
            if source and source != name:
                continue
            condition, args = _dates(spec.where, spec.params, start_date, end_date)
            if user_id:
                # A legacy user filter must never expand into the whole transcript set.
                condition += " AND 0"
            if search_content:
                # Search questions and answers, including discarded ones that the export keeps. Never
                # instructions, file names or contents kept with an imported message.
                condition += """ AND EXISTS (SELECT 1 FROM json_each(CASE WHEN json_valid(c.chat) THEN c.chat END,
                    '$.history.messages') m WHERE CASE WHEN m.type='object' AND json_extract(m.value,'$.role') IN ('user','assistant') THEN
                      CASE json_type(m.value,'$.content')
                        WHEN 'text' THEN json_extract(m.value,'$.content') LIKE ?
                        WHEN 'array' THEN EXISTS (SELECT 1 FROM json_each(m.value,'$.content') part
                          WHERE CASE WHEN part.type='object' THEN json_extract(part.value,'$.text') LIKE ? END)
                      END END)"""
                args += (f"%{search_content}%",) * 2
            actor = spec.actor if aggregate else "NULL"
            pieces.append(f"""SELECT c.id, {spec.title} AS title, c.created_at, c.updated_at, c.chat,
                               {actor} AS actor, '{name}' AS source FROM {spec.table} WHERE {condition}""")
            params.extend(args)
        if not pieces:
            return ("SELECT NULL AS id, NULL AS title, NULL AS created_at, NULL AS updated_at, "
                    "NULL AS chat, NULL AS actor, NULL AS source WHERE 0"), []
        return " UNION ALL ".join(pieces), params

    def get_chats_for_assistant(self, assistant_id, start_date=None, end_date=None, user_id=None,
                                search_content=None, page=1, per_page=20, anonymize_users=True, *, source=None):
        sql, params = self.chat_query(assistant_id, start_date, end_date, user_id, search_content, source=source)
        total = self._execute_query(f"SELECT COUNT(*) FROM ({sql})", tuple(params), fetch_one=True)[0]
        rows = self._execute_query(
            f"SELECT * FROM ({sql}) ORDER BY created_at DESC, id DESC, source LIMIT ? OFFSET ?",
            (*params, per_page, (page - 1) * per_page))
        chats = []
        for cid, title, created, updated, raw, _, origin in rows:
            try:
                count = len(json.loads(raw or '{}').get("history", {}).get("messages", {}))
            except (ValueError, TypeError, AttributeError):
                count = 0
            chats.append({"id": cid, "title": title or "Untitled Chat", "message_count": count,
                          "created_at": _iso(created), "updated_at": _iso(updated), "source": origin,
                          "user_id": None, "user_name": None, "user_email": None})
        return {"chats": chats, "total": total, "page": page, "per_page": per_page,
                "total_pages": (total + per_page - 1) // per_page}

    def get_chat_detail(self, chat_id, assistant_id, anonymize_users=True, *, source=None):
        """Never resolve a conversation id against a different origin."""
        matches = []
        for name, spec in self._sources(assistant_id).items():
            if source and name != source:
                continue
            row = self._execute_query(
                f"SELECT {spec.title}, c.created_at, c.updated_at, c.chat FROM {spec.table} "
                f"WHERE {spec.where} AND c.id=?", (*spec.params, chat_id), fetch_one=True)
            if row:
                matches.append((name, row))
        if len(matches) != 1:
            return None
        origin, (title, created, updated, raw) = matches[0]
        attachments = attachment_types(self._execute_query, self.lamb_db.table_prefix, chat_id) if origin == "activity" else None
        try:
            messages = transcript(json.loads(raw or "{}"), attachments=attachments, iso=True)
        except (ValueError, TypeError):
            logger.warning("Unable to parse stored conversation")
            return None
        return {"id": chat_id, "title": title or "Untitled Chat", "source": origin,
                "user": {"id": None, "name": None, "email": None}, "created_at": _iso(created),
                "updated_at": _iso(updated), "messages": messages}

    def _api_counts(self, assistant_id, start_date, end_date):
        """Calls are events. A saved chat with three turns is still one conversation."""
        p = self.lamb_db.table_prefix
        condition, args = _dates(
            """l.assistant_id=? AND k.origin='teacher' AND k.organization_id=? AND l.organization_id=?
               AND l.kind='chat' AND l.outcome!='refused'""",
            (assistant_id, self.reviewer[0], self.reviewer[0]), start_date, end_date, "l.started_at")
        return self._execute_query(
            f"""SELECT COUNT(*), COUNT(*) FILTER (WHERE l.conversation_id IS NULL)
                FROM {p}call_log l JOIN {p}access_keys k ON k.id=l.key_id WHERE {condition}""",
            args, fetch_one=True)

    def get_assistant_stats(self, assistant_id, start_date=None, end_date=None, *, source=None):
        sql, params = self.chat_query(assistant_id, start_date, end_date, source=source, aggregate=True)
        rows = self._execute_query(
            f"""SELECT source, COUNT(*), COUNT(DISTINCT actor),
                SUM((SELECT COUNT(*) FROM json_each(CASE WHEN json_valid(chat) THEN chat END,
                                                   '$.history.messages')))
                FROM ({sql}) GROUP BY source""", tuple(params))
        totals = {name: n for name, n, _, _ in rows}
        count = sum(totals.values())
        messages = sum(row[3] for row in rows)
        calls = unsaved = 0
        if source in (None, "api") and "api" in self._sources(assistant_id, aggregate=True):
            calls, unsaved = self._api_counts(assistant_id, start_date, end_date)
        return {
            "assistant_id": assistant_id,
            "period": {"start": start_date.isoformat() if start_date else None,
                       "end": end_date.isoformat() if end_date else None},
            "stats": {"total_chats": count, "unique_users": sum(row[2] for row in rows),
                      "total_messages": messages, "avg_messages_per_chat": round(messages / count, 1) if count else 0,
                      "owi_chats": totals.get("activity", 0), "lamb_internal_chats": totals.get("lamb_internal", 0),
                      "api_chats": totals.get("api", 0), "api_calls": calls, "api_calls_without_history": unsaved},
        }

    def get_assistant_timeline(self, assistant_id, period="day", start_date=None, end_date=None, *, source=None):
        sql, params = self.chat_query(assistant_id, start_date, end_date, source=source, aggregate=True)
        key = {"month": "%Y-%m", "week": "%Y-%W"}.get(period, "%Y-%m-%d")
        rows = self._execute_query(
            f"""SELECT created_at, (SELECT COUNT(*) FROM json_each(CASE WHEN json_valid(chat) THEN chat END,
                                                                 '$.history.messages')) FROM ({sql})""",
            tuple(params))
        timeline = {}
        for created, messages in rows:
            try:
                day = datetime.fromisoformat(_iso(created).replace("Z", "+00:00")).strftime(key)
            except (TypeError, ValueError, OverflowError, OSError):
                continue
            entry = timeline.setdefault(day, {"date": day, "chat_count": 0, "message_count": 0})
            entry["chat_count"] += 1
            entry["message_count"] += messages
        return {"assistant_id": assistant_id, "period": period, "data": [timeline[d] for d in sorted(timeline)]}

    def get_unique_models(self):
        boundary, params = self._activity_filter()
        query = f"""SELECT DISTINCT 'lamb_assistant.' || c.assistant_id
                    FROM {self.lamb_db.table_prefix}activity_chat_reports c WHERE {boundary}"""
        return [row[0] for row in self._execute_query(query, params)]

    def _execute_query(self, query, params=(), fetch_one=False):
        with closing(self.lamb_db.get_connection()) as db:
            rows = db.execute(query, params)
            return rows.fetchone() if fetch_one else rows.fetchall()
