"""The Creator router's single HTTP bearer dependency and logger."""

from fastapi.security import HTTPBearer
from lamb.logging_config import get_logger

security = HTTPBearer()
logger = get_logger("creator_interface.main", component="API")


def current():
    """Resolve Creator's configured managers and settings after router assembly."""
    from .. import main

    return main
