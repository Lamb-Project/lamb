"""Read setup information and configure an activity."""

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, HTMLResponse
from lamb import lti_access
from lamb.modules import get_all_modules, get_module
from lamb.modules.setup import module_options, positive_id, selected_assistants
import json
from lamb.lti13 import is_scoped
from lamb import lms_identity, lti_onboarding, activity_access
from lamb.teams import workshop as team_workshop

router = APIRouter()


@router.get("/setup/info")
async def lti_setup_info(request: Request, token: str = ""):
    """
    Return JSON data for the SvelteKit frontend to render the setup page.
    Accepts a setup JWT (first time) or dashboard JWT (reconfigure).
    """
    from lamb.lti_router import (
        SESSION_EXPIRED_HTML,
        _creator_users_for,
        _teacher_email,
        _validate_lti_jwt,
        db_manager,
        manager,
    )
    data = _validate_lti_jwt(token, "setup")
    if not data:
        data = _validate_lti_jwt(token, "dashboard")
    if not data:
        return HTMLResponse(SESSION_EXPIRED_HTML, status_code=403)

    resource_link_id = data.get("lti_resource_link_id")

    existing = db_manager.get_lti_activity_by_resource_link(resource_link_id)
    creator_users = ([activity_access.selection_account(db_manager, existing, data)]
                     if existing else _creator_users_for(data))

    co_owned = {} if existing else team_workshop.co_owned(db_manager, data)
    if not creator_users and not co_owned:
        return JSONResponse({"detail": "Could not identify your Creator account."}, status_code=403)

    orgs_with_assistants = manager.get_published_assistants_for_instructor(creator_users)
    # Every organization where the instructor is a creator is offered, also one with nothing
    # published yet: the page names it, says what is missing and leads to LAMB Creator (#562).
    for cu in creator_users:
        orgs_with_assistants.setdefault(cu['organization_id'], [])
    # The kinds of activity this teacher can create, organization by organization: the list
    # follows the organization's settings and the creator user in it.
    # A kind that cannot be created is not offered at all.
    org_teams = team_workshop.choices(db_manager, data, creator_users)
    org_teams.update(co_owned)
    # An activity of a Team always uses the assistants of the Team, from its first setup on.
    team_assistants = {team["id"]: activity_access.team_assistants(db_manager, team["id"])
                       for teams in org_teams.values() for team in teams}
    # Where the instructor has no personal account, only the Teams they co-own.
    for org_id, teams in co_owned.items():
        orgs_with_assistants[org_id] = list({a["id"]: a for team in teams for a in team_assistants[team["id"]]}.values())
    who = lms_identity.known(db_manager, data.get("lti_lms_instance"), data.get("lti_lms_user_id"))
    org_modules = {
        org_id: [m.name for m in get_all_modules()
                 if org_id not in co_owned or team_workshop.offered_to_co_owner(m)
                 if m.name != "teams" or org_id in org_teams
                 if m.unavailable_reason(org_id, assistants, _teacher_email(data, creator_users, org_id), who) is None]
        for org_id, assistants in orgs_with_assistants.items()
    }
    if existing:
        org_modules = {existing['organization_id']: [existing.get('activity_type') or 'chat']}
    offered = {name for names in org_modules.values() for name in names}
    offered_modules = [m for m in get_all_modules() if m.name in offered]

    org_names, org_slugs = {}, {}
    for org_id in orgs_with_assistants:
        org = db_manager.get_organization_by_id(org_id)
        if org:
            org_names[org_id] = org.get('name', f'Organization {org_id}')
            org_slugs[org_id] = org.get('slug', '')
    # Two organizations with the same name cannot be told apart in the chooser: add the slug.
    name_counts = {n: list(org_names.values()).count(n) for n in org_names.values()}
    for org_id, name in list(org_names.items()):
        if org_slugs.get(org_id) and name_counts[name] > 1:
            org_names[org_id] = f"{name} ({org_slugs[org_id]})"

    needs_org_selection = len(orgs_with_assistants) > 1

    def _field_to_json(f):
        row = {"name": f.name, "label": f.label, "type": f.field_type, "required": f.required}
        if f.field_type in ("select", "radio") and getattr(f, "options", None):
            row["options"] = [{"value": o["value"], "label": o["label"]} for o in f.options]
        return row

    from lamb.system_time import zone_name
    return JSONResponse({
        "timezone": zone_name(db_manager),
        "existing_activity": ({**activity_access.context(db_manager, existing),
            'organization_id': existing['organization_id'], 'activity_type': existing.get('activity_type') or 'chat',
            'assistant_ids': [a['id'] for a in db_manager.get_activity_assistants(existing['id'])],
            'setup_config': json.loads(existing.get('setup_config') or '{}'),
            'identify_chat_originator': bool(existing.get('identify_chat_originator')),
            'chat_visibility_enabled': bool(existing.get('chat_visibility_enabled'))} if existing else None),
        "resource_link_id": resource_link_id,
        "context_title": data.get("lti_context_title", ""),
        "needs_org_selection": needs_org_selection,
        "creator_access": lti_onboarding.creator_access(db_manager, manager, data),
        "can_add_organization": data.get("lti_type") == "setup" and lti_onboarding.within_session(data),
        "org_names": org_names,
        "orgs_with_assistants": orgs_with_assistants,
        "org_modules": org_modules,
        "org_teams": org_teams,
        "team_assistants": team_assistants,
        "team_only": sorted(co_owned),
        "modules": [{"name": m.name, "display_name": getattr(m, 'display_name', m.name),
                     "description": getattr(m, 'description', ''),
                     "requires_assistants": getattr(m, 'requires_assistants', True)} for m in offered_modules],
        "modules_fields": {
            m.name: [_field_to_json(f) for f in m.get_setup_fields()]
            for m in offered_modules
        }
    })


# =============================================================================
# Configure Activity (form submit from setup page)
# =============================================================================

@router.post("/configure")
async def lti_configure_activity(request: Request):
    """
    Verify setup, save the activity and apply the module's configuration.
    Return the instructor's destination to the shared setup screen.
    """
    from lamb.lti_router import (
        _create_dashboard_jwt,
        _creator_users_for,
        _get_activity_module,
        _teacher_email,
        _validate_lti_jwt,
        db_manager,
        logger,
        manager,
    )
    try:
        try:
            payload = await request.json()
        except (ValueError, UnicodeError) as error:
            raise HTTPException(400, "Invalid activity configuration") from error
        if not isinstance(payload, dict) or not isinstance(payload.get("token", ""), str):
            raise HTTPException(400, "Invalid activity configuration")
        token = payload.get("token", "")
        data = _validate_lti_jwt(token, "setup") or _validate_lti_jwt(token, "dashboard")
        if not data:
            return JSONResponse({"detail": "Session expired"}, status_code=403)

        organization_id = positive_id(payload.get("organization_id"), "organization")
        if is_scoped(data.get("lti_lms_instance")):
            try:
                lti_access.require_organization(db_manager, db_manager.get_organization_by_id(organization_id),
                                                data["lti_lms_instance"])
            except ValueError as exc:
                raise HTTPException(403, str(exc)) from exc
        assistant_ids = selected_assistants(payload)
        activity_type = payload.get("activity_type", "chat")
        # A chat activity's teachers always read its conversations;
        # confidentiality, identify_chat_originator off by default, hides only the author.
        chat_visibility_enabled = True if activity_type == "chat" else bool(payload.get("chat_visibility_enabled"))

        requested_module = get_module(activity_type)
        if not requested_module or not requested_module.enabled_for_org(organization_id):
            return JSONResponse({"detail": f"Activity type '{activity_type}' is not available"}, status_code=400)
        if not assistant_ids and getattr(requested_module, 'requires_assistants', True):
            return JSONResponse({"detail": "Please select at least one assistant"}, status_code=400)

        extras = module_options(requested_module, payload)
        if "chat_visibility_enabled" in payload and type(payload["chat_visibility_enabled"]) is not bool:
            raise HTTPException(400, "Invalid chat visibility")

        # File-evaluation specific validation
        if activity_type == "file_evaluation":
            fe_title = (payload.get("title") or "").strip()
            if not fe_title:
                return JSONResponse({"detail": "Activity title is required"}, status_code=400)
            from lamb.modules.file_evaluation.submission_policy import validate_deadline
            fe_deadline = payload.get("deadline")
            if fe_deadline in (None, ""):
                return JSONResponse({"detail": "Deadline is required"}, status_code=400)
            try:
                extras["deadline"] = validate_deadline(fe_deadline)
            except ValueError as exc:
                return JSONResponse({"detail": str(exc)}, status_code=400)
            fe_sub_type = payload.get("submission_type", "individual")
            if fe_sub_type == "group":
                try:
                    fe_group_size = int(payload.get("max_group_size", 0))
                except (TypeError, ValueError):
                    fe_group_size = 0
                if not (2 <= fe_group_size <= 20):
                    return JSONResponse(
                        {"detail": "Max group size must be between 2 and 20"},
                        status_code=400,
                    )

        # The instructor's account in that organization, identified again from the launch the
        # token stands for (never trust form data for identity).
        resource_link_id = data.get("lti_resource_link_id")
        existing_activity = db_manager.get_lti_activity_by_resource_link(resource_link_id)
        if existing_activity:
            creator_user = activity_access.selection_account(db_manager, existing_activity, data)
            if existing_activity['organization_id'] != organization_id or existing_activity.get('activity_type', 'chat') != activity_type:
                raise HTTPException(400, 'The activity organization and type cannot be changed')
            if bool(existing_activity.get('chat_visibility_enabled')) != chat_visibility_enabled:
                raise HTTPException(400, 'Chat visibility is fixed when the activity is created')
        else:
            if data.get("lti_type") != "setup":
                raise HTTPException(403, 'Reopen this activity from your course')
            creator_user = next((cu for cu in _creator_users_for(data) if cu["organization_id"] == organization_id), None)

        if not creator_user and not existing_activity:
            creator_user = team_workshop.co_owner_account(db_manager, data, organization_id, payload.get("team_id"))
            if creator_user and not team_workshop.offered_to_co_owner(requested_module):
                creator_user = None
        if not creator_user:
            return JSONResponse({"detail": "You don't have access to this organization"}, status_code=403)

        selected_team = payload.get("team_id")
        if existing_activity and selected_team is not None:
            raise HTTPException(400, "The activity's Team cannot be changed")
        # The person who sets it up and the account that supplies the assistants can differ.
        account = creator_user
        if selected_team is not None and activity_type != "teams":
            team_workshop.setup(db_manager, data, creator_user, selected_team)
            account = db_manager.get_creator_user_by_id(selected_team)

        allowed = db_manager.get_published_assistants_for_org_user(
            organization_id, account["id"], account["user_email"]
        )
        allowed_ids = {a["id"] for a in allowed}
        invalid = [aid for aid in assistant_ids if aid not in allowed_ids]
        if invalid:
            return JSONResponse(
                {"detail": f"Assistants not available in this organization: {invalid}"},
                status_code=400,
            )

        # File-evaluation: every selected assistant must have a rubric configured
        if activity_type == "file_evaluation":
            for aid in assistant_ids:
                assistant = db_manager.get_assistant_by_id(aid)
                if not assistant:
                    return JSONResponse(
                        {"detail": f"Assistant {aid} not found"},
                        status_code=400,
                    )
                if not db_manager.assistant_has_rubric_for_eval(assistant.api_callback):
                    return JSONResponse(
                        {"detail": f"Assistant '{assistant.name}' does not have a rubric configured for evaluation"},
                        status_code=400,
                    )

        context_id = data.get("lti_context_id", "")
        context_title = data.get("lti_context_title", "")

        # Use instructor-provided title when available (file_evaluation),
        # falling back to LMS course title or resource_link_id.
        instructor_title = (extras.get("title") or "").strip()
        resolved_activity_name = instructor_title or context_title or resource_link_id

        # The page offers only the kinds this teacher can create in this organization; the
        # server holds the same line for a new activity, whatever the page sent.
        if not existing_activity and requested_module.unavailable_reason(
                organization_id, allowed, _teacher_email(data, [creator_user], organization_id),
                lms_identity.known(db_manager, data.get("lti_lms_instance"), data.get("lti_lms_user_id"))):
            return JSONResponse(
                {"detail": f"Activity type '{activity_type}' is not available to you in this organization"},
                status_code=400)

        if activity_type == "teams":
            if existing_activity:
                raise HTTPException(400, "A Team workshop is fixed to its original activity")
            if assistant_ids or chat_visibility_enabled:
                raise HTTPException(400, "Team workshops have no assigned chats or transcripts")
            extras = team_workshop.setup(db_manager, data, creator_user, selected_team)

        if activity_type == 'file_evaluation':
            evaluator_id = payload.get('evaluator_id') or assistant_ids[0]
            activity_access.validate_assistants(db_manager, {'organization_id': organization_id}, account,
                                               [evaluator_id], evaluator=True)

        if existing_activity:
            # Reconfigure existing activity
            logger.info(f"Activity {resource_link_id} already exists, reconfiguring")
            added_ids, removed_ids = manager.reconfigure_activity(existing_activity, assistant_ids)
            activity = existing_activity
            module = _get_activity_module(activity)
            module.on_activity_reconfigured(activity, added_ids, removed_ids)
        else:
            # The module receives the new activity ID in its setup hook below.
            activity = manager.configure_activity(
                resource_link_id=resource_link_id,
                organization_id=organization_id,
                assistant_ids=assistant_ids,
                configured_by_email=creator_user["user_email"],
                configured_by_name=creator_user.get("user_name"),
                context_id=context_id,
                context_title=context_title,
                activity_name=resolved_activity_name,
                chat_visibility_enabled=chat_visibility_enabled,
                activity_type=activity_type,
            )

            if not activity:
                logger.error(f"Failed to configure activity {resource_link_id}")
                return JSONResponse({"detail": "Failed to configure activity"}, status_code=500)

            module = _get_activity_module(activity)

        setup_data = {
            "resource_link_id": resource_link_id,
            "assistant_ids": assistant_ids,
            "configured_by_email": creator_user["user_email"],
            "lms_email": data.get("lti_lms_email", ""),   # lamb-0.8: the teacher's real email, for allowances
            "activity_name": resolved_activity_name,
            "chat_visibility_enabled": chat_visibility_enabled,
            **extras,
        }
        try:
            if not existing_activity:
                activity_access.record_launch(db_manager, activity, data, setup=True,
                                              team=selected_team)
            # Reconfiguring a chat must retain its group and enrolled students.
            if not existing_activity or activity_type != 'chat':
                module.on_activity_configured(activity['id'], setup_data)
        except Exception:
            if not existing_activity:
                # lamb-0.8: do not leave a half-configured link behind; the instructor can retry
                db_manager.delete_lti_activity(activity['id'])
            raise

        # Reload any module-specific configuration written by the hook.
        activity = db_manager.get_lti_activity_by_resource_link(resource_link_id)

        logger.info(f"Activity {resource_link_id} configured: {len(assistant_ids)} assistants, type={activity_type}")

        if activity_type == "teams":
            from lamb.modules.teams.pages import manage_url
            return JSONResponse({"status": "success", "redirect_url": manage_url(data, activity)},
                                headers={"Cache-Control": "no-store"})

        # Issue the activity dashboard token for the verified instructor.
        lms_user_id = data.get("lti_lms_user_id", "")
        lms_email = data.get("lti_lms_email", "")
        username = lms_user_id or "instructor"
        instructor_email = manager.generate_student_email(username, activity['resource_link_id'])
        instructor_user = {
            "email": instructor_email,
            "display_name": creator_user.get("user_name", "Instructor"),
        }

        dashboard_token = _create_dashboard_jwt(
            activity, instructor_user, lms_user_id, lms_email, username=username,
            lms_instance=data.get("lti_lms_instance", ""), launched_at=lti_onboarding.launched_at(data) or 0)

        public_base = manager.get_public_base_url(request)
        at = activity.get("activity_type") or "chat"
        module_redirect = module.configured_redirect(public_base, activity, lms_user_id, lms_email,
            lms_instance=data.get('lti_lms_instance', ''))
        if module_redirect:
            return JSONResponse({"status": "success", "redirect_url": module_redirect},
                                headers={"Cache-Control": "no-store"})
        if at == "file_evaluation":
            fe_lang = str(payload.get("language", "en")).lower()
            if fe_lang not in ("en", "es", "ca", "eu"):
                fe_lang = "en"
            from lamb.modules.file_evaluation.launch import page_url
            redirect_url = page_url(db_manager, public_base, activity["id"], dashboard_token,
                                    instructor=True, language=fe_lang)
        else:
            redirect_url = f"{public_base}/m/chat/dashboard?resource_link_id={resource_link_id}&token={dashboard_token}"
        return JSONResponse({
            "status": "success",
            "redirect_url": redirect_url,
        }, headers={"Cache-Control": "no-store"})

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error configuring activity: {str(e)}", exc_info=True)
        return JSONResponse({"detail": str(e)}, status_code=500)
