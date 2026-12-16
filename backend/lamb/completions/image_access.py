"""An organization can grant or withdraw image generation for each Creator."""
import json
from time import time
from contextlib import closing

from fastapi import HTTPException

from lamb.completions.image_models import IMAGE_CONNECTOR, image_models

USER_FIELD = "image_generation_access"


def google(config):
    return config.get("setups", {}).get("default", {}).get("providers", {}).get("google") or {}


def default_access(provider):
    # A configured installation keeps its existing behavior until the admin chooses a default.
    # A new key configured in Creator starts with individual grants.
    if "allow_by_default" in provider:
        return provider["allow_by_default"] is True
    return bool(provider.get("enabled", True) and (provider.get("api_key") or "").strip())


def override(user_config, org_id):
    setting = user_config.get(USER_FIELD)
    if isinstance(setting, dict) and setting.get("organization_id") == org_id:
        value = setting.get("enabled")
        if type(value) is bool:
            return value
    return None


def allowed(user, provider):
    if (not user or not user.get("enabled", True) or user.get("user_type") == "end_user"
            or not image_models(provider) or not (provider.get("api_key") or "").strip()):
        return False
    specific = override(user.get("user_config") or {}, user["organization_id"])
    return specific if specific is not None else default_access(provider)


def set_access(db, org_id, uid, enabled, system):
    """Update only the protected grant. Other user preferences and credentials are independent."""
    with closing(db.get_connection()) as c, c:
        c.execute("BEGIN IMMEDIATE")
        row = c.execute(f"""SELECT user_config,user_type,role FROM {db.table_prefix}Creator_users
                             WHERE id=? AND organization_id=?""", (uid, org_id)).fetchone()
        if not row or row[1] == "end_user":
            raise HTTPException(404, "Creator not found")
        if row[2] == "admin" and not system:
            raise HTTPException(403, "Only a system administrator can change this account")
        settings = json.loads(row[0] or "{}")
        if enabled is None:
            settings.pop(USER_FIELD, None)
        else:
            settings[USER_FIELD] = {"organization_id": org_id, "enabled": enabled}
        c.execute(f"""UPDATE {db.table_prefix}Creator_users SET user_config=?,updated_at=?
                    WHERE id=? AND organization_id=?""", (json.dumps(settings), int(time()), uid, org_id))


def _lookup(c, p, owner, org_id):
    row = c.execute(f"""SELECT cu.organization_id,cu.user_type,cu.enabled,cu.user_config,o.config
        FROM {p}Creator_users cu JOIN {p}organizations o ON o.id=cu.organization_id
        WHERE cu.user_email=? AND (cu.organization_id=? OR ? IS NULL)""", (owner, org_id, org_id)).fetchone()
    if not row:
        return False
    user = {"organization_id": row[0], "user_type": row[1], "enabled": bool(row[2]),
            "user_config": json.loads(row[3] or "{}")}
    return allowed(user, google(json.loads(row[4] or "{}")))


def creator_allowed(db, owner, org_id=None):
    if not owner:
        return False
    with closing(db.get_connection()) as c:
        return _lookup(c, db.table_prefix, owner, org_id)


def require_owner(db, owner, org_id=None):
    if not creator_allowed(db, owner, org_id):
        raise HTTPException(403, "Image generation is unavailable for this Creator")


def validate_assignment(db, metadata, owner, org_id=None):
    if isinstance(metadata, str):
        try:
            metadata = json.loads(metadata)
        except ValueError:
            return  # The assistant metadata validator owns unrelated legacy data.
    if isinstance(metadata, dict) and metadata.get("connector") == IMAGE_CONNECTOR:
        require_owner(db, owner, org_id)


def blocked_assistants(c, p, ids):
    """Keep the original bindings for history and reactivation. Check each image owner once."""
    blocked, owners = set(), {}
    ids = list(ids)
    for start in range(0, len(ids), 500):
        group = ids[start:start + 500]
        marks = ",".join("?" for _ in group)
        rows = c.execute(f"""SELECT id, owner, organization_id FROM {p}assistants
            WHERE id IN ({marks}) AND CASE WHEN json_valid(api_callback)
                THEN json_extract(api_callback, '$.connector') END = ?""", (*group, IMAGE_CONNECTOR))
        for aid, owner, org_id in rows:
            key = (owner, org_id)
            if key not in owners:
                owners[key] = _lookup(c, p, *key)
            if not owners[key]:
                blocked.add(aid)
    return blocked
