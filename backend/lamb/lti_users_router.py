from fastapi import APIRouter, HTTPException, Request
from lamb.database_manager import LambDatabaseManager
from lamb.logging_config import get_logger
import os
import hmac
from lamb.lti_oauth import signing_key as oauth_signing_key
import hashlib
import base64
import urllib.parse
from starlette.concurrency import run_in_threadpool

# Create logger instance using centralized logging with LTI component
logger = get_logger(__name__, component="LTI")

router = APIRouter()
db_manager = LambDatabaseManager()
def generate_signature(params, http_method, base_url, consumer_secret, token_secret=""):

    # logging.info(f"params: {params}")
    # logging.info(f"http_method: {http_method}")
    # logging.info(f"consumer_secret: {consumer_secret}")
    # logging.info(f"token_secret: {token_secret}")
    # logging.info(f"Base URL for signature: {base_url}")

    # Remove oauth_signature if present
    params_copy = params.copy()
    if "oauth_signature" in params_copy:
        del params_copy["oauth_signature"]

    # Sort parameters
    sorted_params = sorted(params_copy.items())

    # Encode parameters
    encoded_params = urllib.parse.urlencode(
        sorted_params, quote_via=urllib.parse.quote)

    # Create base string
    base_string = "&".join([
        http_method.upper(),
        urllib.parse.quote(base_url, safe=''),
        urllib.parse.quote(encoded_params, safe='')
    ])

    # Create signing key (consumer_secret&token_secret)
    signing_key = oauth_signing_key(consumer_secret, token_secret)

    # logging.info(f"Base string: {base_string}")
    # logging.info(f"Signing key: {consumer_secret}&")


    # Calculate signature
    hashed = hmac.new(signing_key.encode(), base_string.encode(), hashlib.sha1)
    computed_signature = base64.b64encode(hashed.digest()).decode()

    return computed_signature, base_string, encoded_params

def _published_organization(consumer_key):
    """The organization of the assistant a legacy launch names, or None when it cannot be told."""
    try:
        published = db_manager.get_published_assistant_by_oauth_consumer(consumer_key)
        assistant = db_manager.get_assistant_by_id(published['assistant_id']) if published else None
        organization_id = getattr(assistant, 'organization_id', None)
        if organization_id is None and isinstance(assistant, dict):
            organization_id = assistant.get('organization_id')
        return db_manager.get_organization_by_id(organization_id) if organization_id else None
    except Exception:
        return None


async def open_published_assistant(username, oauth_consumer_name, *, subject, installation, resource, session_instance=None, embedded=False, locale=""):
    """Reuse the native student app for a verified single-publication launch."""
    from lamb.modules.chat.student import published_launch
    return await run_in_threadpool(published_launch, username, oauth_consumer_name,
                                   subject, installation, resource, session_instance=session_instance, embedded=embedded, locale=locale)


@router.post("/lti")
async def process_lti_connection(request: Request):
    """
    Process an LTI connection request.

    This endpoint accepts LTI parameters via POST and validates the OAuth signature
    before processing the LTI launch request.

    The email is generated as username-oauth_consumer_name@lamb-project.org
    So we avoid using the email from the LTI request, adding a layer of privacy
    """
    try:
        form_data = await request.form()
        post_data = dict(form_data)

        lti_secret = os.getenv("LTI_SECRET")
        if not lti_secret:
            logger.error("LTI_SECRET environment variable not set")
            raise HTTPException(
                status_code=500, detail="LTI secret not configured"
            )

        # The signature is the only proof a launch carries: a public or trivial secret proves nothing.
        from lamb import lti_security
        # The consumer key of this launch names the published assistant; a secret equal to it is no secret.
        presented_key = post_data.get("oauth_consumer_key")
        refusal = lti_security.launch_refusal(lti_secret, presented_key)
        if refusal:
            logger.error(f"Per-assistant LTI launch refused: {refusal}. Set a strong LTI_SECRET in LAMB and in the LMS.")
            raise HTTPException(
                status_code=503,
                detail="LTI is disabled on this server until its administrator sets a strong secret in LAMB and in the LMS")
        tolerated = lti_security.weak_but_allowed(lti_secret, presented_key)
        if tolerated:
            logger.warning(f"Per-assistant LTI launch accepted although {tolerated}: {lti_security.ALLOW_WEAK_ENV} is set")

        # Get protocol from X-Forwarded-Proto header, or use actual request scheme
        proto = request.headers.get("X-Forwarded-Proto", request.url.scheme)
        host = request.headers.get("Host", request.url.hostname)
        
        ## Use the full path from the request without prepending anything
        ## since the path already contains the complete route
        base_url = f"{proto}://{host}{request.url.path}"

        # Debug logging to match consumer format
        logger.debug(f"DEBUG: Constructed launch_url: {base_url}")

        computed_signature, base_string, encoded_params = generate_signature(
            post_data,
            "POST",
            base_url,
            lti_secret
        )

        # The computed value is the valid signature for this request, so neither it nor the
        # string it was made from reaches the log.
        logger.debug(f"DEBUG OAuth - Method: POST, URL: {base_url}")

        # Compare computed signature with provided signature, in constant time
        if not lti_security.signatures_match(computed_signature, post_data.get("oauth_signature")):
            logger.error("Invalid OAuth signature on a per-assistant LTI launch")
            raise HTTPException(
                status_code=401, detail="Invalid OAuth signature")

        # A valid signature on an old or repeated launch is a copy of somebody's launch.
        stale = lti_security.stale_launch(post_data)
        if stale:
            logger.warning(f"Per-assistant LTI launch refused: {stale}")
            raise HTTPException(status_code=401, detail=lti_security.STALE_LAUNCH_DETAIL)

        # Optional admission (lti_access): nothing is refused unless an administrator enabled
        # the whitelist or locked the assistant's organization. A launch whose assistant or
        # organization cannot be resolved here continues as it always did.
        from lamb import lti_access
        try:
            instance = lti_access.instance_id(post_data)
            lti_access.require_global(db_manager, instance)
        except ValueError as exc:
            raise HTTPException(403, str(exc)) from exc
        organization = _published_organization(post_data.get("oauth_consumer_key", ""))
        try:
            if organization:
                lti_access.require_organization(db_manager, organization, instance)
        except ValueError as exc:
            from lamb import lms_review
            lms_review.refused(db_manager, instance, org=organization["id"])
            raise HTTPException(403, str(exc)) from exc

        username = post_data.get("ext_user_username", "") or post_data.get("user_id", "")
        from lamb.modules.chat.student import in_frame
        return await open_published_assistant(username, post_data.get("oauth_consumer_key", ""),
            subject=post_data.get("user_id"), installation=instance, resource=post_data.get("resource_link_id"),
            embedded=in_frame(request), locale=post_data.get("launch_presentation_locale", ""))

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error in process_lti_connection: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))

# Add more endpoints as needed, such as update and delete
