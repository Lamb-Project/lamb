"""
LTI Creator Router

Handles LTI-based creator user authentication and provisioning.
This allows educators to log into the Creator Interface via LTI from their LMS.

Key differences from student LTI (lti_users_router.py):
- Creates/authenticates 'creator' users (not end_users)
- Uses org-specific consumer keys (not assistant-specific)
- Redirects to Creator UI (not OWI chat)
- Users can create assistants, not just chat with them
"""

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse, JSONResponse
from lamb.database_manager import LambDatabaseManager
from lamb.logging_config import get_logger
from lamb.lti_activity_manager import LtiActivityManager
import hmac
from lamb.lti_oauth import signing_key as oauth_signing_key
import hashlib
import base64
import urllib.parse
import os
import re

logger = get_logger(__name__, component="LTI_CREATOR")

router = APIRouter()
db_manager = LambDatabaseManager()


def generate_oauth_signature(params: dict, http_method: str, base_url: str, 
                              consumer_secret: str, token_secret: str = "") -> str:
    """
    Generate OAuth 1.0 signature for LTI validation.
    
    Args:
        params: All POST parameters including oauth_* fields
        http_method: HTTP method (POST)
        base_url: Full URL of the endpoint
        consumer_secret: The OAuth consumer secret
        token_secret: Token secret (empty for LTI)
        
    Returns:
        Base64-encoded HMAC-SHA1 signature
    """
    # Remove oauth_signature if present
    params_copy = params.copy()
    if "oauth_signature" in params_copy:
        del params_copy["oauth_signature"]

    # Sort parameters alphabetically
    sorted_params = sorted(params_copy.items())

    # Encode parameters
    encoded_params = urllib.parse.urlencode(sorted_params, quote_via=urllib.parse.quote)

    # Create signature base string
    base_string = "&".join([
        http_method.upper(),
        urllib.parse.quote(base_url, safe=''),
        urllib.parse.quote(encoded_params, safe='')
    ])

    # Create signing key (consumer_secret&token_secret)
    signing_key = oauth_signing_key(consumer_secret, token_secret)

    # Calculate HMAC-SHA1 signature
    hashed = hmac.new(signing_key.encode(), base_string.encode(), hashlib.sha1)
    computed_signature = base64.b64encode(hashed.digest()).decode()

    return computed_signature


def sanitize_lti_user_id(lti_user_id: str, max_length: int = 120) -> str:
    """
    Sanitize LTI user_id for safe email local-part usage.

    Keeps alphanumerics plus '.', '_', '-' and replaces others with '_'.
    """
    sanitized = re.sub(r"[^A-Za-z0-9._-]", "_", lti_user_id.strip())
    if not sanitized:
        return "lti_user"
    return sanitized[:max_length]


def creator_redirect(request: Request, org: dict, lti_user_id: str, user_name: str, lms_email: str, lms_instance: str):
    """Open an existing personal Creator. A placement by itself cannot create a personal account."""
    from lamb import lms_identity
    from lamb.lti13.store import installation_of
    name = installation_of(lms_instance, db_manager)
    creator_user = next((account for account in lms_identity.accounts(db_manager, name, lti_user_id)
                         if account["organization_id"] == org["id"]), None)
    if not creator_user:
        raise HTTPException(403, "Use your organization's code or enter a colleague's activity as an instructor")
    user_email = creator_user["user_email"]
    if not creator_user.get('enabled', True):
        logger.warning(f"Disabled LTI creator user attempted login: {user_email}")
        raise HTTPException(status_code=403, detail="Account has been disabled")
    from lamb import auth as lamb_auth
    import time as _time
    auth_token = lamb_auth.create_token({
        "sub": str(creator_user['id']),
        "email": user_email,
        "role": creator_user.get('role', 'user'),
        # An LTI creator of this tool may switch among their own organizations in Creator (#562)
        "lti_identity": {"lms_user_id": lti_user_id,
                         "lms_email": (lms_email or "").strip().lower(),
                         "lms_instance": lms_instance,
                         "launched_at": int(_time.time())},
    })
    if not auth_token:
        raise HTTPException(status_code=500, detail="Failed to generate authentication token")
    proto = request.headers.get("X-Forwarded-Proto", request.url.scheme)
    host = request.headers.get("Host", request.url.hostname)
    prefix = request.headers.get('X-Forwarded-Prefix', '')
    public_base_url = os.getenv("LAMB_PUBLIC_BASE_URL") or f"{proto}://{host}{prefix}"
    logger.info(f"LTI creator login successful for {user_email}")
    return RedirectResponse(url=f"{public_base_url}/assistants?token={auth_token}", status_code=303)


@router.post("/launch")
async def lti_creator_launch(request: Request):
    """
    LTI launch endpoint for Creator Interface access.
    
    Flow:
    1. Validate OAuth signature using org-specific consumer secret
    2. Resolve organization from consumer key
    3. Find the authorized personal Creator for this origin
    4. Generate JWT token
    5. Redirect to Creator UI with token
    
    Required LTI parameters:
    - oauth_consumer_key: Organization's LTI consumer key
    - user_id: Stable user identifier from LMS
    - lis_person_name_full (optional): User's display name
    - ext_user_username (optional): Username fallback
    """
    try:
        form_data = await request.form()
        post_data = dict(form_data)
        
        # Extract OAuth consumer key
        oauth_consumer_key = post_data.get("oauth_consumer_key")
        if not oauth_consumer_key:
            logger.error("Missing oauth_consumer_key in LTI launch")
            raise HTTPException(status_code=400, detail="Missing oauth_consumer_key")
        
        logger.info("LTI creator launch attempt")
        
        # Look up organization by consumer key
        org = db_manager.get_organization_by_lti_consumer_key(oauth_consumer_key)
        if not org:
            logger.error(f"No organization found for consumer key: {oauth_consumer_key}")
            from lamb import lti_problem
            return lti_problem.page(request, post_data, "creator_key", 401)
        
        # Reject system org
        if org.get('is_system'):
            logger.error("LTI creator launch attempted for system organization")
            raise HTTPException(status_code=403, detail="LTI creator access not allowed for system organization")
        
        # Get consumer secret for OAuth validation
        consumer_secret = org.get('lti_creator', {}).get('oauth_consumer_secret')
        if not consumer_secret:
            logger.error(f"No consumer secret configured for org {org['slug']}")
            raise HTTPException(status_code=500, detail="LTI not properly configured")

        # The signature is the only proof a launch carries: a public or trivial secret proves nothing.
        from lamb import lti_security
        refusal = lti_security.launch_refusal(consumer_secret, oauth_consumer_key)
        if refusal:
            logger.error(f"LTI creator launch refused for org {org['slug']}: {refusal}. "
                         "Set a strong secret in the organization's LTI settings and in the LMS.")
            from lamb import lti_problem
            return lti_problem.page(request, post_data, "creator_weak_secret", 503)
        tolerated = lti_security.weak_but_allowed(consumer_secret, oauth_consumer_key)
        if tolerated:
            logger.warning(f"LTI creator launch for org {org['slug']} accepted although {tolerated}: "
                           f"{lti_security.ALLOW_WEAK_ENV} is set")
        
        # Construct base URL for signature validation
        proto = request.headers.get("X-Forwarded-Proto", request.url.scheme)
        host = request.headers.get("Host", request.url.hostname)
        prefix = request.headers.get('X-Forwarded-Prefix', '')
        base_url = f"{proto}://{host}{prefix}{request.url.path}"
        
        logger.debug(f"LTI creator launch URL: {base_url}")
        
        # Validate OAuth signature
        computed_signature = generate_oauth_signature(
            post_data, "POST", base_url, consumer_secret
        )
        received_signature = post_data.get("oauth_signature")
        
        # The computed value is the valid signature for this request, so it never reaches the log.
        if not lti_security.signatures_match(computed_signature, received_signature):
            logger.error(f"OAuth signature mismatch on an LTI creator launch for org {org['slug']}")
            from lamb import lti_problem
            return lti_problem.page(request, post_data, "creator_secret", 401)

        # A valid signature on an old or repeated launch is a copy of somebody's launch.
        stale = lti_security.stale_launch(post_data)
        if stale:
            logger.warning(f"LTI creator launch refused for org {org['slug']}: {stale}")
            from lamb import lti_problem
            return lti_problem.page(request, post_data, "stale_launch", 401)

        logger.debug("OAuth signature validated successfully")
        from lamb import lti_access
        try:
            lms_instance = lti_access.instance_id(post_data)
            lti_access.require_global(db_manager, lms_instance)
        except ValueError as exc:
            raise HTTPException(403, str(exc)) from exc
        try:
            lti_access.require_organization(db_manager, org, lms_instance)
        except ValueError as exc:
            from lamb import lms_review
            lms_review.refused(db_manager, lms_instance, org=org["id"])
            raise HTTPException(403, str(exc)) from exc
        
        # LMS placement can change. Check the current course role on every launch,
        # including a return by a teacher who already has a Creator account.
        if not LtiActivityManager.is_instructor(post_data.get("roles", "")):
            from lamb import lti_problem
            return lti_problem.page(request, post_data, "not_instructor", 403)

        # Extract user identity from LTI
        lti_user_id = post_data.get("user_id")
        if not lti_user_id:
            logger.error("Missing user_id in LTI launch")
            raise HTTPException(status_code=400, detail="Missing user_id")
        
        # Get user display name (with fallbacks)
        user_name = (
            post_data.get("lis_person_name_full") or 
            post_data.get("ext_user_username") or 
            post_data.get("user_id") or 
            "LTI User"
        )
        
        return creator_redirect(request, org, lti_user_id, user_name,
                                post_data.get("lis_person_contact_email_primary") or "", lms_instance)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error in LTI creator launch: {str(e)}")
        raise HTTPException(status_code=500, detail=f"LTI launch failed: {str(e)}")


@router.get("/info")
async def lti_creator_info():
    """
    Return information about the LTI creator launch endpoint.
    Useful for LMS administrators configuring the LTI tool.
    """
    return JSONResponse({
        "name": "LAMB Creator Interface",
        "description": "LTI launch for LAMB Creator Interface - allows educators to create AI learning assistants",
        "launch_url": "/lamb/v1/lti_creator/launch",
        "required_parameters": [
            "oauth_consumer_key",
            "user_id"
        ],
        "optional_parameters": [
            "lis_person_name_full",
            "ext_user_username"
        ],
        "notes": [
            "Consumer key and secret are configured per-organization in LAMB admin settings",
            "Users are identified by user_id within the organization's LMS",
            "This link opens an existing Creator account; it does not create one. A system admin can make its owner an organization administrator"
        ]
    })
