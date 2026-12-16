import os
import logging
from fastapi import FastAPI
from fastapi.security import HTTPBearer
from pydantic import BaseModel, EmailStr
from typing import List
from .database_manager import LambDatabaseManager
from .lti_users_router import router as lti_users_router
from .lti_creator_router import router as lti_creator_router
# REMOVED: owi_router - OWI endpoints removed for security (Dec 27, 2025)
# OWI managers are still used internally as service classes
from fastapi.templating import Jinja2Templates
from .completions.main import router as completions_router
from .lti_router import router as lti_router  # Unified LTI activity endpoint

logging.basicConfig(level=logging.WARNING)

import config as _config

app = FastAPI(
    title="LAMB API",
    description="LAMB API for managing users and assistants",
    version="1.0.0",
    # The schema lists every route of the installation; in production it is not served.
    docs_url=None if _config.LAMB_ENVIRONMENT == "production" else "/docs",
    redoc_url=None if _config.LAMB_ENVIRONMENT == "production" else "/redoc",
    openapi_url=None if _config.LAMB_ENVIRONMENT == "production" else "/openapi.json",
)

# Static files are served only by the guarded Creator application mount.

db_manager = LambDatabaseManager()


# Initialize templates
templates = Jinja2Templates(directory=[
    "lamb/templates",  # Main templates directory
    "lamb/lti/templates"  # LTI templates directory
])

# Make sure the templates can find each other by setting the correct paths
templates.env.loader.searchpath = [
    os.path.abspath("lamb/templates"),
    os.path.abspath("lamb/lti/templates")
]

# Removed in December 2026: /v1, /v1/lti_users and /v1/simple_lti rendered pages with the system
# bearer token in them. Their templates were deleted long ago, so they only answered errors,
# but nothing should hand that token to a template.

# Removed unused template endpoints:
# - /v1/auth (permissions.html) - unused legacy model permissions system
# - /v1/OWI (owi_test.html) - use /lamb/v1/OWI/ instead
# - /v1/assistant (assistants.html) - logic moved to AssistantService
# - /v1/creator_user (creator_users.html) - logic moved to CreatorUserService
# - /v1/organization (various) - logic moved to OrganizationService

security = HTTPBearer()


class ModelFilter(BaseModel):
    include: List[str]
    exclude: List[str]

class UserPermissions(BaseModel):
    user_email: EmailStr
    filter: ModelFilter

# REMOVED: Legacy /v1/auth router (unused model permissions system)
# REMOVED: assistant_router (logic moved to AssistantService)
# REMOVED: creator_user_router (logic moved to CreatorUserService)
# REMOVED: organization_router (logic moved to OrganizationService)
# REMOVED: config_router (unused configuration management)
# REMOVED: owi_router (security risk - Dec 27, 2025)
app.include_router(lti_users_router, prefix="/v1/lti_users")  # only the signed per-assistant launch is left
app.include_router(lti_creator_router, prefix="/v1/lti_creator")  # LTI creator login
app.include_router(lti_router, prefix="/v1/lti")  # Unified LTI activity endpoint
app.include_router(completions_router, prefix="/v1/completions")

# Removed in December 2026: the MCP routes (/v1/mcp). They authenticated with one shared secret
# (the LTI secret or, without one, the sign-up key) and took the user from a header the caller
# wrote, so whoever held the secret acted as any user. No interface used them any more.

# REMOVED: /v1/OWI/users/direct-role-update endpoint (security risk - Dec 27, 2025)
# Role management now handled through creator_interface with proper authentication

# Activity module API routers (file_evaluation, etc.) — must live on this app because
# the root server mounts this app at /lamb; routes registered only on the parent would
# never match (the mount handles all /lamb/* first).
from lamb.modules import discover_modules as _discover_activity_modules, get_all_modules as _get_activity_modules

_discover_activity_modules()
for _mod in _get_activity_modules():
    for _router in _mod.get_routers():
        app.include_router(_router, prefix=f"/v1/modules/{_mod.name}")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=2222)
