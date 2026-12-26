"""Operations that must see one locked snapshot of an organization transfer."""
import json
import time


class MigrationConflict(ValueError):
    """The selected transfer cannot finish without losing or overwriting data."""


class OrganizationInUse(ValueError):
    """Deleting this organization would take people or their work with it."""


_MIGRATED = {"creator_users", "organization_roles", "assistants", "prompt_templates", "kb_registry", "usage_logs"}


def _quote(identifier):
    return '"' + identifier.replace('"', '""') + '"'


_CHAT_OWNERS = {"prompt_filter_states": ("lamb_chats", "user_id"),
                "conversation_prompts": ("conversations", "key_id")}


def _has_chat(prefix, state):
    chat, identity = _CHAT_OWNERS[state]
    return f"""EXISTS (SELECT 1 FROM {prefix}{chat} c
                        WHERE c.id=s.chat_id AND c.assistant_id=s.assistant_id
                          AND CAST(c.{identity} AS TEXT)=s.owner)"""


def _managed_session(prefix):
    return f"""origin='creator_session' AND organization_id=?
        AND owner_user_id IN (SELECT id FROM {prefix}Creator_users WHERE organization_id=?)"""


def _active_keys(cursor, prefix, source):
    """Count each live key once, even if several of its assistants are moving.

    A source key, its owner and its assistants need not all have the same
    organization. Temporary loss of a role or API access is not revocation.
    """
    rows = cursor.execute(f"""SELECT k.origin, COUNT(*) FROM {prefix}access_keys k
        WHERE k.origin IN ('teacher','org_admin','system_admin') AND k.status='active'
          AND (k.expires_at IS NULL OR k.expires_at=0 OR k.expires_at>=?)
          AND (k.organization_id=?
            OR k.owner_user_id IN (SELECT id FROM {prefix}Creator_users WHERE organization_id=?)
            OR EXISTS (SELECT 1 FROM {prefix}access_key_assistants ak
                JOIN {prefix}assistants a ON a.id=ak.assistant_id
                WHERE ak.key_id=k.id AND a.organization_id=?))
        GROUP BY k.origin""", (int(time.time()), source, source, source))
    return {f"{origin}_keys": count for origin, count in rows}


def retained_resources(cursor, prefix, source, *, preview=False):
    """Report source associations, including app extensions and rows without a foreign key.

    New modules may reference an organization before the migration feature knows
    how to move them. Never use a cascading organization delete as a fallback.
    """
    retained = {}
    tables = cursor.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall()
    for (name,) in tables:
        short = name[len(prefix):]
        if preview and short.lower() in _MIGRATED and name.startswith(prefix):
            continue
        if name == prefix + "publication_limits":
            continue  # These limits no longer apply. They go with their organization.
        table = _quote(name)
        keys = {row[3] for row in cursor.execute(f"PRAGMA foreign_key_list({table})")
                if row[2].lower() == (prefix + "organizations").lower()}
        if name.startswith(prefix):
            keys.update(row[1] for row in cursor.execute(f"PRAGMA table_info({table})")
                        if row[1].lower() in {"organization_id", "org_id"})
        if keys:
            condition = " OR ".join(f"{_quote(key)}=?" for key in sorted(keys))
            count, = cursor.execute(f"SELECT COUNT(*) FROM {table} WHERE {condition}",
                                    (source,) * len(keys)).fetchone()
            if count and preview and name == prefix + "access_keys":
                follows, = cursor.execute(f"SELECT COUNT(*) FROM {table} WHERE {_managed_session(prefix)}",
                                          (source, source)).fetchone()
                count -= follows
            if count and preview and name.startswith(prefix) and short in _CHAT_OWNERS:
                follows, = cursor.execute(f"""SELECT count(*) FROM {table} AS s
                    JOIN {prefix}assistants a ON s.assistant_id=a.id
                    WHERE s.organization_id=? AND a.organization_id=? AND {_has_chat(prefix, short)}""",
                    (source, source)).fetchone()
                count -= follows
            if count:
                retained[short if name.startswith(prefix) else name] = count
        if name == prefix + "lti13_registrations":
            count = 0
            for (raw,) in cursor.execute(f"SELECT organization_ids FROM {table}"):
                ids = json.loads(raw)
                if not isinstance(ids, list):
                    raise MigrationConflict("Review the LMS registration settings before migrating.")
                if str(source) in map(str, ids):
                    count += 1
            if count:
                retained[short] = count
    return retained


def _same_kb_server(cursor, prefix, source, target):
    from lamb.completions.org_config_resolver import OrganizationConfigResolver
    from lamb.kb_destination import is_deployment_kb

    def connection(oid):
        slug, raw = cursor.execute(f"SELECT slug, config FROM {prefix}organizations WHERE id=?", (oid,)).fetchone()
        return OrganizationConfigResolver.knowledge_base_config_for({"slug": slug, "config": json.loads(raw)})

    old, new = connection(source), connection(target)
    a, b = ((cfg.get("server_url") or "").strip().rstrip("/") for cfg in (old, new))
    if old.get("api_token") and not new.get("api_token"):
        return False
    return a == b or (is_deployment_kb(a) and is_deployment_kb(b))


def restrictions(cursor, prefix, source, target):
    """Distinguish source history from dependencies that a partial move would split."""

    retained = retained_resources(cursor, prefix, source, preview=True)
    split = {"lti_activities", "token_dealer_activities", "creator_teams", "rubrics", "libraries",
             "library_items", "collections", "notepads"}
    blockers = {table: count for table, count in retained.items() if table.lower() in split}
    blockers.update(_active_keys(cursor, prefix, source))
    # LMS identities are selected by (organization, LMS user), and the destination
    # may not have the same LMS registration. A blind update breaks this binding.
    accounts, = cursor.execute(f"""SELECT COUNT(*) FROM {prefix}Creator_users
        WHERE organization_id=? AND auth_provider='lti_creator'""", (source,)).fetchone()
    if accounts:
        blockers["lti_creator_accounts"] = accounts
    # A Knowledge Base inside LAMB stays with the Libraries it was built from.
    kbs, = cursor.execute(f"SELECT COUNT(*) FROM {prefix}kb_registry WHERE organization_id=? AND engine='lamb'",
                          (source,)).fetchone()
    if kbs:
        blockers["knowledge_bases"] = kbs
    # A KB registry row contains a remote collection ID, not the documents.
    kbs, = cursor.execute(f"SELECT COUNT(*) FROM {prefix}kb_registry WHERE organization_id=? AND engine='kb_server'",
                          (source,)).fetchone()
    if kbs and not _same_kb_server(cursor, prefix, source, target):
        blockers["kb_server_mismatch"] = kbs
    result = {"retained_resources": retained, "blocking_resources": blockers, "can_migrate": not blockers}
    if blockers:
        result["error"] = "Source contains resources that cannot move with their owners. Review the migration preview."
    return result


def _move_prompts(cursor, prefix, source, target, assistant_ids):
    """Match the chat, assistant and owner used by conversation_state.resolve.

    The stored prompt is part of the chat. Moving it never changes the
    conversation's owner or the assistants an access key may open.
    """
    for state in _CHAT_OWNERS:
        for start in range(0, len(assistant_ids), 500):
            batch = assistant_ids[start:start + 500]
            marks = ",".join("?" for _ in batch)
            cursor.execute(f"""UPDATE {prefix}{state} AS s SET organization_id=?
                WHERE s.organization_id=? AND s.assistant_id IN ({marks})
                  AND {_has_chat(prefix, state)}""", (target, source, *batch))


def move_named(cursor, prefix, source, target, slug, strategy, now, *, templates=False, owner_email=None):
    """Resolve conflicts on the same (organization, owner, name) tuple as the database."""
    table, owner_key, kind = (("prompt_templates", "owner_email", "template") if templates
                              else ("assistants", "owner", "assistant"))
    table = prefix + table
    condition = "organization_id=?"
    params = [source]
    if owner_email is not None:
        condition += f" AND {owner_key}=?"
        params.append(owner_email)
    items = cursor.execute(f"SELECT id, name, {owner_key} FROM {table} WHERE {condition} ORDER BY id",
                           params).fetchall()
    moved = renamed = skipped = 0
    moved_ids = []
    for key, name, owner in items:
        clash = cursor.execute(f"SELECT 1 FROM {table} WHERE organization_id=? AND {owner_key}=? AND name=?",
                               (target, owner, name)).fetchone()
        if clash:
            if strategy == "skip":
                skipped += 1
                continue
            if strategy == "fail":
                raise MigrationConflict(f"Name conflict for {kind} {key}. No resources moved.")
            base = f"{slug}_{name}"
            name = base
            suffix = 2
            # Reserve names not yet moved as well, so they never need an artificial rename.
            while cursor.execute(f"SELECT 1 FROM {table} WHERE organization_id IN (?,?) AND {owner_key}=? AND name=?",
                                 (source, target, owner, name)).fetchone():
                name = f"{base}_{suffix}"
                suffix += 1
            if not templates:
                cursor.execute(f"UPDATE {prefix}assistant_publish SET assistant_name=? WHERE assistant_id=?", (name, key))
            renamed += 1
        cursor.execute(f"UPDATE {table} SET organization_id=?, name=?, updated_at=? WHERE id=?",
                       (target, name, now, key))
        moved += 1
        if not templates:
            moved_ids.append(key)
    if moved_ids:
        _move_prompts(cursor, prefix, source, target, moved_ids)
    return moved, renamed, skipped


def transfer(cursor, prefix, source, target, slug, strategy, preserve_admin_roles, delete_source, now):
    """Called inside a single transaction. Recheck mutable preconditions after acquiring the write lock."""
    cursor.execute("BEGIN IMMEDIATE")
    if source == target or strategy not in ("rename", "fail", "skip"):
        raise MigrationConflict("Invalid migration target or conflict strategy.")
    if not cursor.execute(f"SELECT 1 FROM {prefix}organizations WHERE id=? AND slug=? AND is_system=0",
                          (source, slug)).fetchone():
        raise MigrationConflict("Source organization unavailable.")
    if not cursor.execute(f"SELECT 1 FROM {prefix}organizations WHERE id=?", (target,)).fetchone():
        raise MigrationConflict("Target organization unavailable.")

    plan = restrictions(cursor, prefix, source, target)
    if not plan["can_migrate"]:
        raise MigrationConflict(plan["error"])
    if delete_source and plan["retained_resources"]:
        raise MigrationConflict("Some records must stay in the source organization. No resources moved.")

    sizes, conflicts, warnings = {}, {}, []
    # Only managed sessions follow a Creator. Their ids keep the chat history intact.
    cursor.execute(f"UPDATE {prefix}access_keys SET organization_id=? WHERE {_managed_session(prefix)}",
                   (target, source, source))
    cursor.execute(f"UPDATE {prefix}Creator_users SET organization_id=?, updated_at=? WHERE organization_id=?",
                   (target, now, source))
    sizes["users"] = cursor.rowcount
    # A migration must not change an existing target appointment.
    cursor.execute(f"""INSERT INTO {prefix}organization_roles (organization_id, user_id, role, created_at, updated_at)
        SELECT ?, user_id, CASE WHEN ? = 0 AND role IN ('admin','owner') THEN 'member' ELSE role END, ?, ?
        FROM {prefix}organization_roles WHERE organization_id=?
        ON CONFLICT(organization_id, user_id) DO NOTHING""", (target, preserve_admin_roles, now, now, source))
    sizes["roles"] = cursor.rowcount
    cursor.execute(f"DELETE FROM {prefix}organization_roles WHERE organization_id=?", (source,))
    if cursor.rowcount > sizes["roles"]:
        warnings.append(f'{cursor.rowcount - sizes["roles"]} existing target role(s) kept.')

    for key in ("assistants", "templates"):
        moved, renamed, skipped = move_named(cursor, prefix, source, target, slug, strategy, now,
                                              templates=key == "templates")
        sizes[key] = moved
        conflicts[key + "_renamed"] = renamed
        conflicts[key + "_skipped"] = skipped
        if renamed:
            warnings.append(f"{renamed} {key} renamed due to name conflicts.")
        if skipped:
            warnings.append(f"{skipped} {key} left in the source due to name conflicts.")

    cursor.execute(f"UPDATE {prefix}kb_registry SET organization_id=?, updated_at=? WHERE organization_id=?",
                   (target, now, source))
    sizes["kbs"] = cursor.rowcount
    cursor.execute(f"UPDATE {prefix}usage_logs SET organization_id=? WHERE organization_id=?", (target, source))
    sizes["usage_logs"] = cursor.rowcount
    retained = retained_resources(cursor, prefix, source)
    if delete_source:
        if retained:
            raise MigrationConflict("Source still has associated records. No resources moved. Review the migration preview.")
        cursor.execute(f"DELETE FROM {prefix}organizations WHERE id=? AND is_system=0", (source,))
        if cursor.rowcount != 1:
            raise MigrationConflict("Source organization could not be retired. No resources moved.")
    elif retained:
        warnings.append("Some records remain in the source organization. Review retained_resources.")
    return {"success": True, "resources_migrated": sizes, "conflicts_resolved": conflicts, "warnings": warnings,
            "source_deleted": delete_source, "retained_resources": retained, "errors": []}


# They hold nobody's work, and go with their organization.
_SETTINGS = ("service_incidents", "library_imports", "lti_creator_codes", "lti_creator_keys")
_NAMES = {"creator_users": "users", "assistants": "assistants", "lti_activities": "activities",
          "libraries": "libraries", "kb_registry": "knowledge bases", "rubrics": "rubrics",
          "prompt_templates": "prompt templates"}


def remove_empty(cursor, prefix, organization):
    """Delete an organization without people or work. Never move or delete them along the way."""
    cursor.execute("BEGIN IMMEDIATE")
    if not cursor.execute(f"SELECT 1 FROM {prefix}organizations WHERE id=? AND is_system=0",
                          (organization,)).fetchone():
        return False
    found = {table.lower(): count for table, count in retained_resources(cursor, prefix, organization).items()
             if table.lower() not in _SETTINGS}
    if found:
        shown = [f"{found[table]} {name}" for table, name in _NAMES.items() if table in found]
        raise OrganizationInUse("This organization still has " + (", ".join(shown) or "records of earlier use")
                                + ". Move them to another organization first. Nothing was deleted.")
    for table in _SETTINGS:
        if cursor.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (prefix + table,)).fetchone():
            cursor.execute(f"DELETE FROM {prefix}{table} WHERE organization_id=?", (organization,))
    return cursor.execute(f"DELETE FROM {prefix}organizations WHERE id=?", (organization,)).rowcount == 1
