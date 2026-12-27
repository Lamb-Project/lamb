"""Initial LMS entry and dispatch to the activity module."""

from fastapi import APIRouter, HTTPException, Request
from starlette.concurrency import run_in_threadpool
from fastapi.responses import RedirectResponse
from lamb import lti_access
import time
import secrets
from lamb.modules.base import LTIContext
from lamb.lti13 import is_scoped
from lamb import lti_onboarding, activity_access, lti_problem
from lamb.teams import workshop as team_workshop

router = APIRouter()


@router.post("/launch")
async def lti_launch(request: Request):
    """
    Main unified LTI launch endpoint.

    Decision tree:
    1. Validate LTI 1.1 OAuth or the bound LTI 1.3 OIDC transaction
    2. Is there a configured activity for this resource_link_id?
       YES + instructor -> module.on_instructor_launch() (dashboard)
       YES + student    -> module.on_student_launch() (direct launch)
       NO  + instructor -> identify as Creator user -> setup (LAMB JWT)
       NO  + student    -> "not configured yet" page
    """
    from lamb.lti_router import (
        Store,
        _create_setup_jwt,
        _get_activity_module,
        _onboarding_page,
        browser_response,
        db_manager,
        logger,
        manager,
        templates,
        validate_launch,
    )
    try:
        form_data = await request.form()
        post_data = dict(form_data)

        if any(len(form_data.getlist(key)) != 1 for key in form_data):
            raise HTTPException(400, "Duplicate launch parameter")
        is_lti13 = any(key in post_data for key in ("id_token", "state", "browser_proof"))
        if is_lti13:
            if any(key.startswith("oauth_") for key in post_data):
                raise HTTPException(400, "Mixed LTI launch protocols")
            try:
                if "browser_proof" not in post_data:
                    return browser_response(post_data.get("id_token"), post_data.get("state"))
                verified = await run_in_threadpool(validate_launch, post_data)
                ctx = LTIContext(**verified)
            except ValueError as exc:
                raise HTTPException(401, str(exc)) from exc
            # The organization's Creator link or one published assistant, named by custom parameters (#590).
            from lamb import lti13_entries
            entry = lti13_entries.entry_of(verified)
            if entry:
                return await lti13_entries.open_entry(request, verified, entry)
            resource_link_id, lms_user_id = ctx.resource_link_id, ctx.lms_user_id
            lms_email, username, display_name = ctx.lms_email, ctx.username, ctx.display_name
            roles, context_id, context_title = ctx.roles, ctx.context_id, ctx.context_title
            lis_result_sourcedid, lis_outcome_service_url = None, ""
            # A handle that names the installation and the registration the launch came through.
            lms_instance = ctx.lms_instance
        else:
            consumer_key = post_data.get("oauth_consumer_key")
            expected_key, expected_secret = manager.get_lti_credentials()
            if not expected_key:
                logger.error("No LTI credentials configured")
                return lti_problem.page(request, post_data, "not_configured", 500)
            # The signature is the only proof an LTI 1.1 launch carries. With a secret that is
            # public or trivial anyone can sign one, so nothing is accepted until it is replaced.
            from lamb import lti_security
            refusal = lti_security.launch_refusal(expected_secret, expected_key)
            if refusal:
                logger.error(f"Unified LTI launch refused: {refusal}. Set a strong secret in LAMB and in the LMS.")
                return lti_problem.page(request, post_data, "weak_secret", 503)
            tolerated = lti_security.weak_but_allowed(expected_secret, expected_key)
            if tolerated:
                logger.warning(f"Unified LTI launch accepted although {tolerated}: {lti_security.ALLOW_WEAK_ENV} is set")
            if not lti_security.keys_match(expected_key, consumer_key):
                # The key LAMB expects stays out of the log, as it stays out of the page.
                logger.error("Consumer key mismatch on a unified LTI launch")
                # A page that says what to do, not a line of JSON for a teacher (#586).
                return lti_problem.page(request, post_data, "wrong_key", 401)

            # Extract and log lis_outcome_service_url for grade passback
            lis_outcome_service_url = post_data.get("lis_outcome_service_url", "")
            if lis_outcome_service_url:
                logger.info(f"LTI Outcome Service URL received: {lis_outcome_service_url[:50]}...")

            base_url = manager.build_base_url(request)
            if not manager.validate_oauth_signature(post_data, "POST", base_url):
                return lti_problem.page(request, post_data, "wrong_secret", 401)
            # A valid signature on an old or repeated launch is a copy of somebody's launch.
            stale = lti_security.stale_launch(post_data)
            if stale:
                logger.warning(f"Unified LTI launch refused: {stale}")
                return lti_problem.page(request, post_data, "stale_launch", 401)

            resource_link_id = post_data.get("resource_link_id")
            if not resource_link_id:
                raise HTTPException(status_code=400, detail="Missing resource_link_id")

            roles = post_data.get("roles", "")
            lms_user_id = post_data.get("user_id", "")
            lms_email = post_data.get("lis_person_contact_email_primary", "")
            username = post_data.get("ext_user_username", "") or lms_user_id
            display_name = (post_data.get("lis_person_name_full")
                            or post_data.get("ext_user_username")
                            or lms_user_id or "LTI User")
            context_id = post_data.get("context_id", "")
            context_title = post_data.get("context_title", "")
            _raw_sourced = (post_data.get("lis_result_sourcedid") or "").strip()
            lis_result_sourcedid = _raw_sourced or None

            if any(is_scoped(v) for v in (resource_link_id, lms_user_id, context_id, username)):
                raise HTTPException(400, "Reserved LTI identifier")
            # Stored as the LMS sends it. Compared only where an administrator enabled a check.
            try:
                lms_instance = lti_access.instance_id(post_data)
                lti_access.require_global(db_manager, lms_instance)
            except ValueError as exc:
                raise HTTPException(403, str(exc)) from exc
            # One installation for LTI 1.1 and LTI 1.3 (#579): an activity first set up on
            # LTI 1.3 from this installation is the same activity here, and the learner's
            # grades return through Basic Outcomes again.
            store = Store()
            try:
                resource_link_id = store.legacy_activity_key(lms_instance, resource_link_id)
            except ValueError as exc:
                raise HTTPException(403, str(exc)) from exc
            ctx = LTIContext(
                resource_link_id=resource_link_id, lms_user_id=lms_user_id, lms_email=lms_email,
                username=username, display_name=display_name, roles=roles,
                is_instructor=manager.is_instructor(roles), context_id=context_id,
                context_title=context_title, lis_result_sourcedid=lis_result_sourcedid,
                lms_instance=lms_instance)

        # The installation is logged so that an administrator can read the exact value to list.
        logger.info(f"LTI launch: resource_link={resource_link_id}, user={username}, roles={roles}, "
                    f"lms_installation={lms_instance!r}")
        # A participant is the LMS user id in the activity; without one a
        # student could not find their history again. Say so, and to whom.
        if not lms_user_id:
            logger.warning(f"LTI launch without a user identifier refused: resource_link={resource_link_id}, "
                           f"lms_installation={lms_instance!r}")
            return lti_problem.page(request, post_data, "missing_user_id", 400)
        launched_at = int(time.time())   # the four hours of moving between the activity and Creator start now
        ctx.launched_at = launched_at

        activity = db_manager.get_lti_activity_by_resource_link(resource_link_id)

        if activity and activity.get("status") != "active":
            return lti_problem.page(request, post_data, "activity_unavailable", 403)

        workshop_launch = activity and activity.get("activity_type") == "teams"
        if workshop_launch:
            # A copied link cannot change the workshop's course or enroll its students.
            team_workshop.validate_launch(activity, lms_instance, context_id)

        if activity:
            try:
                # LTI 1.3: the organizations of the registration. LTI 1.1: the optional whitelist and lock.
                lti_access.require_organization(db_manager, db_manager.get_organization_by_id(activity['organization_id']), lms_instance)
            except ValueError as exc:
                raise HTTPException(403, str(exc)) from exc

        if activity:
            activity_access.record_launch(db_manager, activity, {
                "lti_lms_user_id": lms_user_id, "lti_lms_instance": lms_instance,
                "lti_context_id": context_id, "lti_context_title": context_title,
                "lti_display_name": display_name,
            }, instructor=ctx.is_instructor, outcome_url=None if workshop_launch else lis_outcome_service_url)

            public_base = manager.get_public_base_url(request)

            module = _get_activity_module(activity)
            # The chat page can be framed by an LMS on a different site.
            if (activity.get("activity_type") or "chat") == "chat":
                from lamb.modules.chat.student import in_frame
                ctx.embedded = in_frame(request)
                if not is_lti13:
                    ctx.launch_locale = lti_problem.supported_locale(post_data.get("launch_presentation_locale"))
                ctx.browser_locale = lti_problem.language(request, {})
            if ctx.is_instructor:
                return await run_in_threadpool(module.on_instructor_launch, ctx)
            return await run_in_threadpool(module.on_student_launch, ctx)

        # -- NOT CONFIGURED --
        name = lti_access.other_name(db_manager, lms_instance) if is_lti13 else ""
        if name:
            return lti_problem.page(request, post_data, "other_lms_name", 403, name)
        if not ctx.is_instructor:
            logger.info(f"Student arrived at unconfigured activity {resource_link_id}")
            nonce = secrets.token_urlsafe(18)
            return templates.TemplateResponse("lti_waiting.html", {
                "request": request,
                "context_title": context_title or "this course",
                "nonce": nonce,
            }, headers={
                "Cache-Control": "no-store",
                "Referrer-Policy": "no-referrer",
                "Content-Security-Policy": f"default-src 'none'; script-src 'nonce-{nonce}'; "
                                           f"style-src 'nonce-{nonce}'; base-uri 'none'; form-action 'none'",
            })

        # -- INSTRUCTOR at unconfigured activity -> Setup flow --
        logger.info(f"Instructor setup flow for {resource_link_id}")
        # Who the instructor is: the LMS user and the installation, never the email
        # (15 November 2026), and the same person on LTI 1.1 and LTI 1.3 (#579).
        from lamb import lms_identity
        lms_identity.enter(db_manager, lms_instance, lms_user_id)
        creator_users = manager.identify_instructor(lms_user_id=lms_user_id, lms_instance=lms_instance)

        # A co-owner of a Team can set up its activities without a personal account.
        if not creator_users and not team_workshop.co_owned(db_manager, {
                "lti_lms_user_id": lms_user_id, "lti_lms_instance": lms_instance, "lti_display_name": display_name,
                "lti_resource_link_id": resource_link_id, "lti_context_id": context_id,
                "lti_launched_at": launched_at}):
            # No LAMB account for this instructor (#467, #562): the launch itself returns the
            # creator-code page, with a ticket that carries what the LMS just asserted.
            logger.info(f"Instructor {lms_user_id} has no Creator account - showing the creator-code page")
            ticket = lti_onboarding.issue_ticket(
                lms_user_id=lms_user_id, lms_email=lms_email, display_name=display_name,
                resource_link_id=resource_link_id, context_id=context_id, context_title=context_title,
                protocol="1.3" if is_lti13 else "1.1", lms_instance=lms_instance,
                username=username, launched_at=launched_at)
            return await run_in_threadpool(_onboarding_page, request, ticket)

        setup_token = _create_setup_jwt(
            creator_users=[
                {"id": cu["id"], "organization_id": cu["organization_id"],
                 "user_email": cu["user_email"], "user_name": cu["user_name"]}
                for cu in creator_users
            ],
            lms_user_id=lms_user_id,
            lms_email=lms_email,
            resource_link_id=resource_link_id,
            context_id=context_id,
            context_title=context_title,
            lms_instance=lms_instance,
            username=username, display_name=display_name, launched_at=launched_at,
        )

        public_base = manager.get_public_base_url(request)
        redirect_url = f"{public_base}/m/chat/setup?token={setup_token}"

        return RedirectResponse(
            url=redirect_url,
            status_code=303
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error in LTI launch: {str(e)}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"LTI launch failed: {str(e)}")
