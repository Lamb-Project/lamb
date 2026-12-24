"""Objects shared by the organization handlers."""

from fastapi.security import HTTPBearer

from lamb.logging_config import get_logger


security = HTTPBearer()
logger = get_logger("creator_interface.organization_router", component="API")


def current():
    """Look up shared services on the public router after its subrouters are assembled."""
    from .. import organization_router

    return organization_router
