"""Effective file limits for native student chat and temporary Creator attachments."""
import json
from contextlib import closing

from lamb import conversations, media_policy

LIMIT = "attachment_limit_bytes"


def valid_limit(value):
    return type(value) is int and 0 < value <= media_policy.MAX_UPLOAD_LIMIT


class InvalidAttachmentLimit(ValueError):
    pass


def validate_limit(metadata):
    if LIMIT in metadata and not valid_limit(metadata[LIMIT]):
        raise InvalidAttachmentLimit(f"{LIMIT} must be a positive whole number of bytes, at most {media_policy.MAX_UPLOAD_LIMIT}")


def site_ceiling(db):
    return ceiling_for_settings(media_policy._system_config(db))


def ceiling_for_settings(system):
    value = system.get("max_upload_bytes")
    return value if valid_limit(value) else media_policy.MAX_UPLOAD_LIMIT


def assistant_settings(c, prefix, ids, limit):
    """Apply the tighter cap for each assistant and return vision support in display order."""
    if not ids:
        return {}, []
    marks = ",".join("?" for _ in ids)
    limits, vision = {}, set()
    for aid, raw in c.execute(f"SELECT id, api_callback FROM {prefix}assistants WHERE id IN ({marks})", tuple(ids)):
        try:
            settings = json.loads(raw or "{}")
        except (ValueError, TypeError):
            settings = {}
        cap = settings.get(LIMIT) if isinstance(settings, dict) else None
        limits[aid] = limit if cap is None else min(limit, cap) if valid_limit(cap) else 0
        if conversations.vision_enabled(settings):
            vision.add(aid)
    return limits, [aid for aid in ids if aid in vision]


def creator_policy(db, assistant_id):
    """The host organization pays for shared assistants. It controls what can be attached."""
    with closing(db.get_connection()) as c:
        p = db.table_prefix
        row = c.execute(f"SELECT organization_id FROM {p}assistants WHERE id=?", (assistant_id,)).fetchone()
        if not row:
            return None
        org = row[0]
        config = media_policy._config(db, org)
        maximum = min(media_policy.upload_policy(db, org)["limit_bytes"],
                      conversations.MAX_BYTES_PER_CONVERSATION)
        limits, pictures = assistant_settings(c, p, [assistant_id], maximum)
        limit = limits.get(assistant_id, 0)
        return {
            "enabled": (config.get("features") or {}).get("creator_uploads") is True and limit > 0,
            "limit_bytes": limit,
            "max_bytes": conversations.MAX_BYTES_PER_CONVERSATION,
            "max_files": conversations.MAX_ATTACHMENTS_PER_MESSAGE,
            "text_limit": conversations.MAX_ATTACHED_TEXT,
            "pictures": bool(pictures),
        }
