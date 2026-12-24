"""One wall clock for class hours and local assessment deadlines."""
from zoneinfo import ZoneInfo

DEFAULT_ZONE = "Europe/Madrid"


def zone_name(db=None):
    if db is None:
        from lamb.database_manager import LambDatabaseManager
        db = LambDatabaseManager()
    system = db.get_organization_by_slug("lamb") or {}
    return (system.get("config") or {}).get("system_timezone") or DEFAULT_ZONE


def local_zone():
    return ZoneInfo(zone_name())
