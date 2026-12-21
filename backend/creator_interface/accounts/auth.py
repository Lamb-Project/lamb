"""Sign in, choose a linked organization and register for Creator."""

from fastapi import APIRouter, Request, Form, HTTPException, Depends
from starlette.concurrency import run_in_threadpool
from fastapi.responses import Response
from creator_interface.request_data import positive_id, read_object
from lamb.auth_context import AuthContext, get_auth_context
from .schemas import LoginSuccessResponse, LoginErrorResponse, SignupSuccessResponse, SignupErrorResponse
from .common import current, logger


router = APIRouter()
registration = APIRouter()


@router.post(
    "/login",
    tags=["Authentication"],
    summary="User Login",
    description="""Sign in to LAMB with an email address and password. Creator accounts receive a token. Eligible end users also receive a link to student chat.

Example:
```bash
curl -X POST 'http://localhost:8000/creator/login' \\
-H 'Content-Type: application/x-www-form-urlencoded' \\
--data-urlencode 'email=user@example.com' \\
--data-urlencode 'password=yourpassword'
```

Example Success Response:
```json
{
  "success": true,
  "data": {
    "token": "eyJhbGciOi...",
    "name": "Test User",
    "email": "user@example.com",
    "launch_url": null,
    "user_id": "some-uuid",
    "role": "user",
    "user_type": "creator",
    "organization_role": "admin"
  }
}
```

Example Error Response:
```json
{
  "success": false,
  "error": "Invalid email or password"
}
```
    """,
    responses={
        200: {"model": LoginSuccessResponse, "description": "Login successful"},
        400: {"model": LoginErrorResponse, "description": "Login failed"},
    },
)
async def login(response: Response, email: str = Form(...), password: str = Form(...)):
    """Handle login form submission"""
    user_creator = current().UserCreatorManager()
    result = await user_creator.verify_user(email, password)

    if result["success"]:
        if result["data"].get("user_type") == "end_user":
            from lamb.modules.chat.student import direct_login
            result["data"]["launch_url"] = direct_login(response, result["data"])
        return {
            "success": True,
            "data": {
                "token": result["data"]["token"],
                "name": result["data"]["name"],
                "email": result["data"]["email"],
                "launch_url": result["data"].get("launch_url"),
                "user_id": result["data"]["user_id"],
                "role": result["data"]["role"],
                # Include user_type
                "user_type": result["data"].get("user_type", "creator"),
                # Include organization role
                "organization_role": result["data"].get("organization_role")
            }
        }
    else:
        if result.get("retry_after"):
            response.status_code = 429
            response.headers["Retry-After"] = str(result["retry_after"])
        return {
            "success": False,
            "error": result["error"]
        }


@router.get(
    "/me",
    name="get_current_user",
    tags=["Authentication"],
    summary="Get Current User Profile",
    description="Returns the authenticated user's profile information based on the Bearer token.",
    responses={
        200: {"description": "User profile returned successfully"},
        401: {"description": "Invalid or missing token"},
    },
)
async def get_current_profile(auth: AuthContext = Depends(get_auth_context)):
    """Return the current user's profile based on their auth token."""
    creator = current()
    email = auth.user.get("email", "")
    name = auth.user.get("name", "")

    return {
        "success": True,
        "data": {
            "name": name,
            "email": email,
            "user_id": auth.user.get("id"),
            "role": auth.user.get("role", "user"),
            "user_type": auth.user.get("user_type", "creator"),
            "organization_role": auth.organization_role,
            # Shown at the top right of LAMB Creator; the switcher appears with more than one (#562)
            "organization": {"id": auth.organization.get("id"), "name": auth.organization.get("name")},
            "lti_organizations": await run_in_threadpool(_lti_organizations, auth),
            **await run_in_threadpool(creator.publication_profile, creator.db_manager, auth.user["id"]),
        }
    }


def _lti_organizations(auth: AuthContext):
    """Organizations an LTI creator may switch to from this session: their other LTI creator
    accounts for the same LMS user, within four hours of the launch. Empty for everyone else."""
    from lamb import lti_onboarding
    from lamb.lti_activity_manager import LtiActivityManager
    claims = lti_onboarding.session_identity(auth.token_payload)
    if not claims:
        return []
    accounts = lti_onboarding.creator_access(current().db_manager, LtiActivityManager(), claims)
    return [{**account, "current": account["creator_user_id"] == auth.user.get("id")} for account in accounts]


@router.post("/lti/switch-organization", tags=["Authentication"], summary="Switch to another organization of the same LTI creator")
async def switch_lti_organization(request: Request, auth: AuthContext = Depends(get_auth_context)):
    """An LTI creator with accounts in several organizations moves to another one without going
    back to the LMS. Only among their own LTI creator accounts, within four hours of the launch."""
    from lamb import lti_onboarding
    from lamb.lti_activity_manager import LtiActivityManager
    body = await read_object(request)
    target = positive_id(body.get("creator_user_id"), "creator_user_id")
    claims = lti_onboarding.session_identity(auth.token_payload)
    session = await run_in_threadpool(lti_onboarding.creator_session, current().db_manager, LtiActivityManager(), claims, target) if claims else None
    if not session:
        raise HTTPException(status_code=403, detail="Open LAMB from your LMS again to change organization.")
    return {"url": f"/assistants?token={session}"}


@registration.post(
    "/signup",
    tags=["Authentication"],
    summary="User Signup",
    description="""Create a Creator account using an active sign-up key for the selected organization.

Example Request:
```bash
curl -X POST 'http://localhost:8000/creator/signup' \\
-H 'Content-Type: application/x-www-form-urlencoded' \\
--data-urlencode 'email=newuser@example.com' \\
--data-urlencode 'name=New User' \\
--data-urlencode 'password=newpassword123' \\
--data-urlencode 'secret_key=thesecretkey'
```

Example Success Response:
```json
{
  "success": true,
  "message": "Account created successfully"
}
```

Example Error Response (Wrong Key):
```json
{
  "success": false,
  "error": "Invalid secret key"
}
```
    """,
    responses={
        200: {"model": SignupSuccessResponse, "description": "Signup successful"},
        400: {"model": SignupErrorResponse, "description": "Signup failed (e.g., disabled, wrong key, user exists)"},
    },
)
async def signup(
    request: Request,
    email: str = Form(...),
    name: str = Form(...),
    password: str = Form(...),
    secret_key: str = Form(...)
):
    """Handle signup form submission with organization-specific support"""
    creator = current()
    try:
        # A key printed in LAMB's own example files opens nothing, whatever an organization or
        # the environment still holds. Same answer as for any other wrong key.
        from lamb.lti_security import PUBLIC_EXAMPLE_SECRETS
        if (secret_key or "").strip().lower() in PUBLIC_EXAMPLE_SECRETS:
            logger.warning("Sign-up refused: the key is an example value published with LAMB")
            return {
                "success": False,
                "error": "Invalid signup key or signup is disabled. Please contact your organization administrator."
            }

        # Step 1: Try to find organization with the provided signup key
        target_org = creator.db_manager.get_organization_by_signup_key(secret_key)

        if target_org:
            # Organization-specific signup found
            logger.info(
                f"Creating user in organization '{target_org['slug']}' using signup key")

            user_creator = creator.UserCreatorManager()
            result = await user_creator.create_user(
                email=email,
                name=name,
                password=password,
                organization_id=target_org['id']
            )

            if result["success"]:
                # Assign member role to user in the organization
                if creator.db_manager.assign_organization_role(target_org['id'], result.get('user_id'), "member"):
                    logger.info(
                        f"Assigned member role to user {email} in organization {target_org['slug']}")
                else:
                    logger.warning(
                        f"Failed to assign role to user {email} in organization {target_org['slug']}")

                return {
                    "success": True,
                    "message": f"Account created successfully in {target_org['name']}"
                }
            else:
                return {
                    "success": False,
                    "error": result["error"]
                }

        # The system organization participates in the same saved-settings lookup.
        # An environment fallback would bypass an administrator's saved disable.
        return {
            "success": False,
            "error": "Invalid signup key or signup is disabled. Please contact your organization administrator."
        }

    except Exception as e:
        logger.error(f"Signup error: {str(e)}")
        return {
            "success": False,
            "error": "An unexpected error occurred. Please try again."
        }
