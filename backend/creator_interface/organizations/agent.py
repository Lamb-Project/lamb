"""LEGATUS, Moodle and LLM Access settings and usage."""

from fastapi import APIRouter, HTTPException, Depends, Request
from typing import Dict, Any, Optional
import json, time
from .common import current, security


router = APIRouter()


@router.get('/org-admin/settings/aac', dependencies=[Depends(security)])
async def get_agent_settings(request: Request, org: Optional[str] = None):
    school = current()
    from lamb.aac.preferences import agent_settings, LANGUAGES
    admin = await school._agent_settings_admin(request, org)
    config = admin['organization'].get('config', {})
    setup = config.get('setups', {}).get('default', {})
    providers = setup.get('providers', {})
    choices = {name: list(dict.fromkeys((p.get('models') or []) + ([p['default_model']] if p.get('default_model') else [])))
               for name, p in providers.items() if name in ('openai', 'ollama') and p.get('enabled') is not False}
    from lamb.aac.pack_loader import settings_packs, selected_line, development_mode
    warnings = []
    try:
        stored_settings = agent_settings(config)
    except ValueError as exc:
        stored_settings = {}
        warnings.append(str(exc))
    packs = settings_packs(stored_settings)
    warnings += packs['warnings']
    # Settings saved before the lines existed are shown as the line they now follow.
    shown = {key: value for key, value in stored_settings.items() if key not in ('pack_channel', 'pack_version')}
    shown.update(pack_line=selected_line(stored_settings), pack_dev_mode=development_mode(stored_settings))
    retired = stored_settings.get('pack_version') or None
    from lamb.aac.authorization import allowed_commands
    from lamb.aac.contract import command_reference
    from lamb.aac.context_budget import endpoint_id, configured
    endpoints = {key: endpoint_id(key, providers[key].get('base_url')) for key in choices}
    if shown.get("context_budget") is not None:
        try:
            configured(shown, setup)
        except ValueError as exc:
            warnings.append(str(exc))
    return {'settings': shown, 'warnings': warnings, 'models': choices, 'context_endpoints': endpoints,
            'inherited_model': setup.get('global_default_model', {}), 'languages': LANGUAGES,
            'pack_lines': packs['pack_lines'], 'pack_resolution': packs['pack_resolution'],
            # An exact version chosen earlier is no longer honoured; the form says so until the settings are saved.
            'pack_notice': {'retired_version': retired, 'line': shown['pack_line']} if retired else None,
            # Tools are LAMB's, not the pack's: the same for every line.
            'tools_reference': command_reference(allowed_commands(['creator', 'lti', 'org_admin', 'admin']))}


@router.put('/org-admin/settings/aac', dependencies=[Depends(security)])
async def update_agent_settings(request: Request, settings: Dict[str, Any], org: Optional[str] = None):
    school = current()
    from copy import deepcopy
    from lamb.aac.preferences import validate_settings
    admin = await school._agent_settings_admin(request, org)
    config = deepcopy(admin['organization'].get('config', {}))
    setup = config.setdefault('setups', {}).setdefault('default', {})
    try:
        # Clients predating this option omit it. They cannot silently clear
        # an active limit or apply it to a newly selected endpoint.
        previous = setup.get('aac')
        if ('context_budget' not in settings and isinstance(previous, dict)
                and previous.get('context_budget') is not None):
            settings = {**settings, 'context_budget': previous['context_budget']}
        validated = validate_settings(settings, setup.get('providers', {}))
        if 'context_budget' in validated:
            from lamb.aac.context_budget import configured
            configured(validated, setup)
        from lamb.aac.pack_loader import load_pack
        load_pack(validated)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    setup['aac'] = validated
    if not school.db_manager.update_organization_config(admin['organization_id'], config):
        raise HTTPException(500, 'Failed to save agent settings')
    from lamb.aac.pack_loader import settings_packs
    return {'settings': validated, **settings_packs(validated)}


@router.get('/org-admin/settings/moodle', dependencies=[Depends(security)])
async def get_moodle_settings(request: Request, org: Optional[str] = None):
    school = current()
    from lamb.moodle.policy import MoodlePolicy, MoodleConfigurationError
    from lamb.moodle.router import settings_view, PRIVACY_NOTICE
    admin = await school._agent_settings_admin(request, org)
    try:
        settings = settings_view(MoodlePolicy.from_config(admin['organization'].get('config', {})))
    except MoodleConfigurationError as exc:
        raise HTTPException(503, str(exc)) from None
    return {'settings': settings, 'privacy_notice': PRIVACY_NOTICE}


@router.put('/org-admin/settings/moodle', dependencies=[Depends(security)])
async def update_moodle_settings(request: Request, org: Optional[str] = None):
    school = current()
    import json
    import time
    from pydantic import ValidationError
    from lamb.moodle.policy import MoodlePolicy, MoodleConfigurationError
    from lamb.moodle.router import SettingsBody, settings_view, PRIVACY_NOTICE
    admin = await school._agent_settings_admin(request, org)
    try:
        proposed = SettingsBody.model_validate(await request.json())
        settings = settings_view(MoodlePolicy.from_config({'moodle': proposed.model_dump()}))
    except (ValueError, ValidationError, MoodleConfigurationError):
        raise HTTPException(400, 'Invalid Moodle settings') from None
    connection = school.db_manager.get_connection()
    if connection is None:
        raise HTTPException(503, 'Organization settings storage is unavailable')
    try:
        with connection:
            connection.execute('BEGIN IMMEDIATE')
            row = connection.execute(f'SELECT config FROM {school.db_manager.table_prefix}organizations WHERE id=? AND status=?',
                                     (admin['organization_id'], 'active')).fetchone()
            if row is None:
                raise HTTPException(404, 'Organization not found')
            config = json.loads(row[0]) if row[0] else {}
            config['moodle'] = settings
            connection.execute(f'UPDATE {school.db_manager.table_prefix}organizations SET config=?, updated_at=? WHERE id=?',
                               (json.dumps(config), int(time.time()), admin['organization_id']))
    finally:
        connection.close()
    return {'settings': settings, 'privacy_notice': PRIVACY_NOTICE}


def _token_dealer_proxy_models(config):
    from lamb.token_dealer.proxy_client import ProxyClient, ProxyError
    from lamb.token_dealer.settings import from_org_config, SettingsError
    try:
        s = from_org_config(config)
    except SettingsError:
        return None, 'invalid settings'
    if not (s.proxy_url and s.proxy_admin_key):
        return None, 'not connected'
    client = ProxyClient(s.proxy_url, s.proxy_admin_key, timeout=5.0)
    try:
        return client.list_models(), 'reachable'
    except ProxyError:
        return None, 'unreachable'
    finally:
        client.close()


def _token_dealer_response(organization, role):
    from lamb.token_dealer.admin import settings_view
    from lamb.token_dealer.settings import SettingsError
    config = organization.get('config') or {}
    try:
        from lamb.system_time import zone_name
        view = settings_view(config, role == 'system_admin')
        view['timezone'] = zone_name(current().db_manager)
        view['can_edit_timezone'] = role == 'system_admin' and bool(organization.get('is_system'))
    except SettingsError as exc:
        raise HTTPException(500, f'Stored LLM access settings are invalid: {exc}') from None
    models, status = _token_dealer_proxy_models(config)
    return {'settings': view, 'proxy_status': status, 'proxy_models': models,
            'organization': {'slug': organization.get('slug'), 'name': organization.get('name')}}


@router.get('/org-admin/settings/token-dealer', dependencies=[Depends(security)])
async def get_token_dealer_settings(request: Request, org: Optional[str] = None):
    school = current()
    admin = await school._agent_settings_admin(request, org)
    return _token_dealer_response(admin['organization'], admin.get('role'))


@router.put('/org-admin/settings/token-dealer', dependencies=[Depends(security)])
async def update_token_dealer_settings(request: Request, org: Optional[str] = None):
    school = current()
    from lamb.token_dealer.admin import apply_update, preserve_slot_length
    from lamb.token_dealer.settings import SettingsError
    admin = await school._agent_settings_admin(request, org)
    try:
        body = await request.json()
    except ValueError:
        raise HTTPException(400, 'Invalid JSON') from None
    connection = school.db_manager.get_connection()
    if connection is None:
        raise HTTPException(503, 'Organization settings storage is unavailable')
    try:
        with connection:
            connection.execute('BEGIN IMMEDIATE')
            row = connection.execute(f'SELECT config FROM {school.db_manager.table_prefix}organizations WHERE id=? AND status=?',
                                     (admin['organization_id'], 'active')).fetchone()
            if row is None:
                raise HTTPException(404, 'Organization not found')
            config = json.loads(row[0]) if row[0] else {}
            try:
                previous = config
                if isinstance(body, dict) and 'timezone' in body and not admin['organization'].get('is_system'):
                    raise PermissionError('Set the time zone in the system organization')
                config = apply_update(config, body, admin.get('role') == 'system_admin')
                preserve_slot_length(connection, school.db_manager.table_prefix, admin['organization_id'], previous, config)
            except PermissionError as exc:
                raise HTTPException(403, str(exc)) from None
            except SettingsError as exc:
                raise HTTPException(400, str(exc)) from None
            connection.execute(f'UPDATE {school.db_manager.table_prefix}organizations SET config=?, updated_at=? WHERE id=?',
                               (json.dumps(config), int(time.time()), admin['organization_id']))
    finally:
        connection.close()
    organization = school.db_manager.get_organization_by_id(admin['organization_id'])
    return _token_dealer_response(organization, admin.get('role'))


@router.get('/org-admin/token-dealer/usage', dependencies=[Depends(security)])
async def get_token_dealer_usage(request: Request, org: Optional[str] = None):
    school = current()
    from lamb.token_dealer import wiring
    from fastapi.concurrency import run_in_threadpool
    from lamb.token_dealer.reporting import usage_report
    from lamb.token_dealer.settings import from_org_config, SettingsError
    admin = await school._agent_settings_admin(request, org)
    try:
        settings = from_org_config(admin['organization'].get('config') or {})
    except SettingsError as exc:
        raise HTTPException(500, f'Stored LLM access settings are invalid: {exc}') from None
    return await run_in_threadpool(
        lambda: usage_report(wiring.service(), wiring.ledger(), admin['organization_id'], settings))
