"""Preview and apply an individual Creator organization correction (#424)."""
from contextlib import closing
from hashlib import sha256
import json
import sqlite3
import time

from fastapi import HTTPException

from lamb.organization_migration import _same_kb_server, move_named
from lamb.publication_quotas import transfer_policy


class _Inventory:
    """Read one SQLite snapshot. Only counts and the proposed role leave the service."""

    def __init__(self, cursor, prefix, uid, target_slug):
        self.cursor = cursor
        self.prefix = prefix
        self.tables = {r[0] for r in cursor.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.ids = {"uid": uid, "slug": target_slug, "now": int(time.time())}
        self.blockers = {}
        self.user = self.one("""SELECT id,user_email,user_name,organization_id,user_type,
            auth_provider,role,lti_user_id,user_config FROM {p}Creator_users WHERE id=:uid""")
        if not self.user:
            raise HTTPException(404, "User not found.")
        if self.user["role"] == "admin":
            raise HTTPException(409, "System administrators cannot move between organizations.")
        self.ids.update(email=self.user["user_email"], src=self.user["organization_id"])
        self.source = self.one("SELECT id,name,slug FROM {p}organizations WHERE id=:src")
        self.target = self.one("SELECT id,name,slug,status FROM {p}organizations WHERE slug=:slug")
        if not self.source or not self.target:
            raise HTTPException(404, "Organization not found.")
        if self.source["id"] == self.target["id"]:
            raise HTTPException(409, "Choose a different organization.")
        if self.target["status"] != "active":
            raise HTTPException(409, "The destination must be active.")
        self.ids["dst"] = self.target["id"]

    def execute(self, query):
        return self.cursor.execute(query.format(p=self.prefix), self.ids)

    def one(self, query):
        return self.execute(query).fetchone()

    def count(self, table, condition):
        # The table names and fragments below are fixed in the application.
        return self.one(f"SELECT count(*) FROM {{p}}{table} WHERE {condition}")[0]

    def block(self, kind, count):
        if count:
            self.blockers[kind] = self.blockers.get(kind, 0) + count

    def identity(self, preserve):
        u = self.user
        if u["user_type"] != "creator" or u["auth_provider"] != "password" or u["lti_user_id"]:
            self.block("linked_account", 1)
        try:
            config = json.loads(u["user_config"] or "{}")
        except ValueError:
            config = None
        if not isinstance(config, dict):
            self.block("preferences", 1)
            config = {}
        self.block("moodle", int(bool(config.get("moodle_connection"))))
        self.block("grants", int(bool(config.get("image_generation_access"))))
        for table in ("lti_identity_links", "lti13_identity_links", "lti_creator_code_redemptions",
                      "activity_instructors"):
            self.block("lms", self.count(table, "creator_user_id=:uid"))
        self.block("keys", self.count("access_keys", """owner_user_id=:uid AND origin<>'creator_session'
             AND status='active' AND (expires_at IS NULL OR expires_at>:now)"""))
        self.block("takeover", self.count("account_takeovers",
                    "target_user_id=:uid AND ended_at IS NULL AND expires_at>:now"))
        self.block("grants", self.count("model_permissions", "user_email=:email"))
        self.block("grants", self.count("assistant_chat_grants", "account_id=:uid"))
        self.block("grants", self.count("direct_chat_activities", "account_id=:uid"))
        self.block("other_roles", self.count("organization_roles", "user_id=:uid AND organization_id<>:src"))
        for table, kind, condition in (
            ("team_members", "teams", "creator_user_id=:uid AND removed_at IS NULL"),
            ("notepads", "notepads", "owner_id=:uid"),
            ("publication_limits", "grants", "creator_id=:uid"),
        ):
            if self.prefix + table in self.tables:
                self.block(kind, self.count(table, condition))
        membership = self.one("SELECT role FROM {p}organization_roles WHERE user_id=:uid AND organization_id=:src")
        role = membership["role"] if membership else "member"
        last = role in ("admin", "owner") and not self.one("""
            SELECT 1 FROM {p}organization_roles r JOIN {p}Creator_users u ON u.id=r.user_id
            WHERE r.organization_id=:src AND r.user_id<>:uid AND u.enabled=1 AND r.role IN ('owner','admin')""")
        return {"source_role": role, "destination_role": role if preserve else "member", "last_admin": last}

    def resources(self):
        counts = {
            "assistants": self.count("assistants", "owner=:email AND organization_id=:src"),
            "prompt_templates": self.count("prompt_templates", "owner_email=:email AND organization_id=:src"),
            "kb_registry": self.count("kb_registry", "owner_user_id=:uid AND organization_id=:src"),
            "collections": self.count("collections", "owner=:email OR owner=CAST(:uid AS TEXT)"),
            "libraries": self.count("libraries", "owner_user_id=:uid"),
            "library_items": self.count("library_items", "uploader_user_id=:uid"),
            "lti_activities": self.count("lti_activities", "owner_email=:email OR configured_by_email=:email"),
            "chats": self.count("lamb_chats", "user_id=:uid"),
            "usage_logs": self.count("usage_logs", _USAGE),
        }
        for kind in ("collections", "libraries", "library_items", "lti_activities"):
            self.block(kind, counts[kind])
        self.block("lms", self.count("token_dealer_activities", "owner_email=:email"))
        self.block("lms", self.count("lti_activity_assistants", f"assistant_id IN ({_OWNED})"))
        self.block("rubrics", self.count("rubrics", "owner_email=:email"))
        self.block("agent_sessions", self.count("aac_sessions", "user_email=:email"))
        # Creation reserves a publication row even for drafts.
        self.block("published", self.count("assistant_publish", f"""assistant_id IN ({_OWNED})
                   AND oauth_consumer_name IS NOT NULL AND oauth_consumer_name<>'null'"""))
        self.block("published", self.count("chat_publications", f"assistant_id IN ({_OWNED})"))
        self.block("shares", self.count("assistant_shares",
                   f"shared_by_user_id=:uid OR shared_with_user_id=:uid OR assistant_id IN ({_OWNED})"))
        self.block("shares", self.count("prompt_templates", "owner_email=:email AND is_shared=1"))
        # A reference to a page could silently start using another school's
        # shared Notepad with the same name after a transfer.
        self.ids["page_reference"] = "%{{PAGE:%"
        for table, field in (("prompt_templates", "owner_email"), ("assistants", "owner")):
            self.block("notepads", self.count(table, f"""{field}=:email AND organization_id=:src
                       AND (system_prompt LIKE :page_reference OR prompt_template LIKE :page_reference)"""))
        self.block("shares", self.count("kb_registry", "owner_user_id=:uid AND is_shared=1"))
        self.block("other_chats", self.count("lamb_chats",
            f"(user_id=:uid AND assistant_id NOT IN ({_OWNED})) OR (user_id<>:uid AND assistant_id IN ({_OWNED}))"))
        self.block("other_chats", self.count("conversations", f"assistant_id IN ({_OWNED})"))
        self.block("other_usage", self.count("usage_logs", f"""organization_id=:src AND
            ((user_id=:uid AND assistant_id IS NOT NULL AND assistant_id NOT IN ({_OWNED}))
            OR (assistant_id IN ({_OWNED}) AND user_id IS NOT NULL AND user_id<>:uid))"""))
        self.block("keys", self.one("""SELECT count(*) FROM {p}access_key_assistants a
            JOIN {p}access_keys k ON k.id=a.key_id WHERE k.status='active'
            AND (k.expires_at IS NULL OR k.expires_at>:now) AND a.assistant_id IN (""" + _OWNED + ")")[0])
        if counts["kb_registry"] and not _same_kb_server(
                self.cursor, self.prefix, self.ids["src"], self.ids["dst"]):
            self.block("kb_server", counts["kb_registry"])
        return counts

    def private_work(self):
        kbs = {str(r[0]) for r in self.execute("""SELECT kb_id FROM {p}kb_registry
                                                WHERE owner_user_id=:uid AND organization_id=:src""")}
        for row in self.execute("""SELECT owner, api_callback, RAG_collections, organization_id
            FROM {p}assistants WHERE organization_id=:src AND (owner=:email OR COALESCE(RAG_collections,'')<>'')"""):
            collections = {v.strip() for v in (row["RAG_collections"] or "").split(",") if v.strip()}
            if row["owner"] != self.ids["email"]:
                self.block("shared_sources", int(bool(collections & kbs)))
                continue
            try:
                config = json.loads(row["api_callback"] or "{}")
            except ValueError:
                config = None
            if (not isinstance(config, dict) or config.get("rag_processor", "no_rag") not in
                    {"no_rag", "simple_rag", "hierarchical_rag"} or collections - kbs):
                self.block("shared_sources", 1)

    def names(self):
        result = {}
        for table, owner in (("assistants", "owner"), ("prompt_templates", "owner_email")):
            result[table] = self.one(f"""SELECT count(*) FROM {{p}}{table} x JOIN {{p}}{table} y
                ON y.name=x.name AND x.{owner}=y.{owner}
                WHERE x.organization_id=:src AND y.organization_id=:dst AND x.{owner}=:email""")[0]
        return result


_OWNED = "SELECT id FROM {p}assistants WHERE organization_id=:src AND owner=:email"
_USAGE = f"organization_id=:src AND (user_id=:uid OR assistant_id IN ({_OWNED}))"

def _plan(inv, options):
    roles = inv.identity(options["preserve_admin_role"])
    counts = inv.resources()
    inv.private_work()
    conflicts = inv.names()
    if options["conflict_strategy"] != "rename":
        # A skipped asset would be stranded with an owner in a different school.
        inv.block("conflicts", sum(conflicts.values()))
    for kind in ("assistants", "prompt_templates", "kb_registry"):
        if not options["migrate_resources"][kind]:
            inv.block("excluded", counts[kind])
    result = {
        "user_id": inv.ids["uid"],
        "email": inv.ids["email"],
        "source": dict(inv.source),
        "destination": dict(inv.target),
        "counts": counts, "conflicts": conflicts,
        "publication_policy": transfer_policy(inv.cursor, inv.prefix, inv.ids["src"], inv.ids["dst"], inv.ids["uid"]),
        "blockers": inv.blockers, "can_move": not inv.blockers,
        **roles,
    }
    # Bind confirmation to the account, target, roles, choices and actual asset
    # identities. Replacing an item with another of the same name is a change.
    stamp = sha256(json.dumps([result, options], sort_keys=True).encode())
    for table, fields, where in (
        ("assistants", "id,name,updated_at", "owner=:email AND organization_id IN (:src,:dst)"),
        ("prompt_templates", "id,name,updated_at", "owner_email=:email AND organization_id IN (:src,:dst)"),
        ("kb_registry", "id,kb_id,updated_at", "owner_user_id=:uid AND organization_id=:src"),
        ("lamb_chats", "id,updated_at", "user_id=:uid"),
        ("usage_logs", "id", _USAGE),
    ):
        for row in inv.execute(f"SELECT {fields} FROM {{p}}{table} WHERE {where} ORDER BY id"):
            stamp.update(json.dumps([table, *row]).encode())
    result["preview_id"] = stamp.hexdigest()
    return result


def _apply(inv, plan, options):
    p, ids = inv.prefix, inv.ids
    if options["migrate_resources"]["usage_logs"]:
        inv.execute("UPDATE {p}usage_logs SET organization_id=:dst WHERE " + _USAGE)
    inv.execute("""UPDATE {p}access_keys SET organization_id=:dst
                 WHERE owner_user_id=:uid AND origin='creator_session'""")
    for templates in (False, True):
        move_named(inv.cursor, p, ids["src"], ids["dst"], inv.source["slug"],
                   options["conflict_strategy"], ids["now"], templates=templates, owner_email=ids["email"])
    inv.execute("""UPDATE {p}kb_registry SET organization_id=:dst, updated_at=:now
                 WHERE organization_id=:src AND owner_user_id=:uid""")
    inv.execute("DELETE FROM {p}organization_roles WHERE user_id=:uid AND organization_id=:src")
    ids["role"] = plan["destination_role"]
    inv.execute("""INSERT INTO {p}organization_roles (organization_id,user_id,role,created_at,updated_at)
                 VALUES (:dst,:uid,:role,:now,:now)""")
    changed = inv.execute("""UPDATE {p}Creator_users SET organization_id=:dst, updated_at=:now
                 WHERE id=:uid AND organization_id=:src""")
    if changed.rowcount != 1:
        raise HTTPException(409, "Account changed. Preview the move again.")


def move_creator(db, actor, user_id, options, preview_id=None):
    """Use one transaction for the final eligibility check and every write."""
    with closing(db.get_connection()) as conn, conn:
        conn.row_factory = sqlite3.Row
        c = conn.cursor()
        c.execute("BEGIN" if preview_id is None else "BEGIN IMMEDIATE")
        admin = c.execute(f"""SELECT 1 FROM {db.table_prefix}Creator_users
                            WHERE id=? AND enabled=1 AND role='admin'""", (actor,)).fetchone()
        if not admin:
            raise HTTPException(403, "System administrator access required.")
        inv = _Inventory(c, db.table_prefix, user_id, options["target_organization_slug"])
        plan = _plan(inv, options)
        if preview_id is None:
            return plan
        if plan["preview_id"] != preview_id or not plan["can_move"]:
            raise HTTPException(409, "The account or its resources changed or cannot move. Preview again.")
        _apply(inv, plan, options)
        return {"success": True, **plan}
