"""Outside sites and uploads in the student chat.

Access design of 13 December 2026:
- Pictures, video and embeds from other sites follow a list kept at two levels: the site sets a
  list and each organization adds to it (decision 20). The site's list starts with YouTube,
  Wikipedia and Wikimedia (34). The page's content policy is computed by the server from the
  list of the activity's organization; until now it was one fixed line in the built page.
- Students can upload a file or an image, switched on per organization (19, 26); the limit is
  2 MB by default and the system administrator and the organization administrator can change
  it (33).

A listed site counts with its subdomains: "wikimedia.org" lets upload.wikimedia.org in.
"""
import json
import re
from contextlib import closing

DEFAULT_SITES = ("youtube.com", "youtu.be", "youtube-nocookie.com", "wikipedia.org", "wikimedia.org")
DEFAULT_UPLOAD_LIMIT = 2 * 1024 * 1024
MAX_UPLOAD_LIMIT = 50 * 1024 * 1024
MAX_SITES = 100
_DOMAIN = re.compile(r"^(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")


def normalize(value) -> str:
    """A bare domain from what an administrator typed: no scheme, path, port or wildcard."""
    text = str(value or "").strip().lower()
    text = re.sub(r"^[a-z][a-z0-9+.-]*://", "", text)
    text = text.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0].split("@")[-1].split(":", 1)[0]
    text = text.lstrip("*").lstrip(".").rstrip(".")
    if not _DOMAIN.match(text):
        raise ValueError(f"Not a site name: {str(value)[:80]!r}")
    return text


def normalize_list(values) -> list:
    if not isinstance(values, (list, tuple)):
        raise ValueError("A list of site names is required")
    names = sorted({normalize(v) for v in values if str(v or "").strip()})
    if len(names) > MAX_SITES:
        raise ValueError(f"At most {MAX_SITES} sites")
    return names


def _settings(raw):
    try:
        value = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _config(db, organization_id):
    with closing(db.get_connection()) as c:
        row = c.execute(f"SELECT config FROM {db.table_prefix}organizations WHERE id=?", (organization_id,)).fetchone()
    return _settings(row[0]) if row else {}


def _system_config(db):
    with closing(db.get_connection()) as c:
        row = c.execute(f"SELECT config FROM {db.table_prefix}organizations WHERE slug='lamb'").fetchone()
    return _settings(row[0]) if row else {}


def _sites(config, key, fallback=()):
    stored = config.get(key)
    return sorted(stored) if isinstance(stored, list) else sorted(fallback)


def site_sites(db) -> list:
    return _sites(_system_config(db), "media_sites", DEFAULT_SITES)


def organization_sites(db, organization_id) -> list:
    return _sites(_config(db, organization_id), "media_sites_extra")


def _allowed_sites(config, system):
    return sorted(set(_sites(system, "media_sites", DEFAULT_SITES)) | set(_sites(config, "media_sites_extra")))


def allowed_sites(db, organization_id) -> list:
    return _allowed_sites(_config(db, organization_id), _system_config(db))


def _site_upload_limit(system):
    value = system.get("site_upload_limit_bytes", system.get("upload_limit_bytes"))
    return value if type(value) is int and 0 < value <= MAX_UPLOAD_LIMIT else DEFAULT_UPLOAD_LIMIT


def _limit(value):
    return value if type(value) is int and 0 < value <= MAX_UPLOAD_LIMIT else DEFAULT_UPLOAD_LIMIT


def media_settings(organization):
    """Split the former shared key on the system organization's first settings write.

    Its old value was the default used across the site. Until a local override is
    explicitly saved, the system organization continues to inherit that same default.
    Returning a copy also makes a settings GET free of persistence side effects.
    """
    config = dict(organization.get("config") or {})
    if organization.get("slug") == "lamb" and "site_upload_limit_bytes" not in config:
        config["site_upload_limit_bytes"] = _limit(config.pop("upload_limit_bytes", None))
    return config


def site_upload_limit(db) -> int:
    return _site_upload_limit(_system_config(db))


def _upload_policy(config, system):
    from lamb.attachment_rules import ceiling_for_settings
    own = config.get("upload_limit_bytes")
    limit = own if type(own) is int and 0 < own <= MAX_UPLOAD_LIMIT else _site_upload_limit(system)
    features = config.get("features")
    enabled = isinstance(features, dict) and bool(features.get("student_uploads", False))
    return {"enabled": enabled, "limit_bytes": min(limit, ceiling_for_settings(system))}


def upload_policy(db, organization_id) -> dict:
    return _upload_policy(_config(db, organization_id), _system_config(db))


def activity_policy(connection, prefix, activity):
    """Read both levels together on the caller's connection. Never cache across requests."""
    row = connection.execute(
        f"""SELECT org.config, (SELECT config FROM {prefix}organizations WHERE slug='lamb')
            FROM {prefix}lti_activities a
            JOIN {prefix}organizations org ON org.id=a.organization_id WHERE a.id=?""",
        (activity,),
    ).fetchone()
    if not row:
        return {"enabled": False, "limit_bytes": 0}, []
    config, system = _settings(row[0]), _settings(row[1])
    return _upload_policy(config, system), _allowed_sites(config, system)


def page_csp(sites=()) -> str:
    """The content policy of the student chat's pages, with the listed sites for media."""
    hosts = " ".join(f"https://{s} https://*.{s}" for s in sites)
    youtube = any(s in ("youtube.com", "youtu.be", "youtube-nocookie.com") for s in sites)
    parts = [
        "default-src 'self'",
        "script-src 'self' 'unsafe-inline' 'unsafe-eval'",
        "style-src 'self' 'unsafe-inline'",
        ("img-src 'self' data: blob: " + hosts).strip(),
        ("media-src 'self' blob: " + hosts).strip(),
        "frame-src " + ("https://www.youtube-nocookie.com" if youtube else "'none'"),
        "connect-src 'self' http://localhost:* https://*",
        "object-src 'none'",
        "base-uri 'self'",
        "form-action 'self'",
    ]
    return "; ".join(parts)
