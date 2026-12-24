"""Organization settings and usage overview of token-dealer, for the org-admin screen.

The system administrator sets infrastructure and time zone. The organization
sets limits, gateway model names, class margins and notices.
"""
import os
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .settings import SettingsError, from_org_config

POLICY_FIELDS = ('enabled', 'teacher_interval_tokens', 'default_model', 'teacher_allowance_tokens', 'teacher_allowances', 'models',
                 'slot_minutes', 'margin_minutes', 'timezone', 'notice_retention', 'notice_contact')
INFRA_FIELDS = ('proxy_url', 'public_url', 'proxy_admin_key')


def settings_view(config, is_system_admin, env=os.environ):
    """What the org-admin screen shows. Infrastructure is visible to the system admin only; the
    admin key is never returned, only whether one is set."""
    raw = (config or {}).get('token_dealer') or {}
    s = from_org_config(config, env)
    view = {
        'enabled': s.enabled,
        'teacher_interval_tokens': s.teacher_interval_tokens,
        'default_model': s.default_model,
        'teacher_allowance_tokens': s.teacher_allowance_tokens,
        'teacher_allowances': dict(s.teacher_allowances),
        'models': list(s.models),
        'slot_minutes': s.slot_minutes,
        'margin_minutes': s.margin_minutes,
        'timezone': s.timezone,
        'notice_retention': s.notice_retention,
        'notice_contact': s.notice_contact,
        'public_url': s.public_url,
        # Both roles see whether the students' address is this organization's own or the default.
        'public_url_from_environment': not raw.get('public_url') and bool(env.get('TOKEN_DEALER_PUBLIC_URL')),
        'proxy_configured': bool(s.proxy_url and s.proxy_admin_key),
        'can_edit_infrastructure': bool(is_system_admin),
    }
    if is_system_admin:
        view['proxy_url'] = s.proxy_url
        view['proxy_admin_key_set'] = bool(s.proxy_admin_key)
        view['infrastructure_from_environment'] = {
            'proxy_url': not raw.get('proxy_url') and bool(env.get('TOKEN_DEALER_PROXY_URL')),
            'public_url': not raw.get('public_url') and bool(env.get('TOKEN_DEALER_PUBLIC_URL')),
            'proxy_admin_key': not raw.get('proxy_admin_key') and bool(env.get('TOKEN_DEALER_PROXY_ADMIN_KEY')),
        }
    return view


def _tokens(name, v, allow_none=True):
    if v is None or v == '':
        if allow_none:
            return None
        raise SettingsError(f'{name} is required')
    try:
        if isinstance(v, (bool, float)):
            raise ValueError
        n = int(v)
    except (TypeError, ValueError):
        raise SettingsError(f'{name} must be a whole number of tokens') from None
    if n < 0:
        raise SettingsError(f'{name} cannot be negative')
    return n


def apply_update(config, body, is_system_admin, env=os.environ):
    """Return a new organization config with body applied to config['token_dealer'].
    Raises PermissionError for infrastructure fields from an org admin, SettingsError otherwise."""
    if not isinstance(body, dict):
        raise SettingsError('settings must be an object')
    unknown = set(body) - set(POLICY_FIELDS) - set(INFRA_FIELDS)
    if unknown:
        raise SettingsError(f'unknown fields: {", ".join(sorted(unknown))}')
    infra = [k for k in INFRA_FIELDS if k in body]
    if infra and not is_system_admin:
        raise PermissionError('only the system administrator sets the proxy connection')
    current = dict((config or {}).get('token_dealer') or {})
    new = dict(current)
    if 'enabled' in body:
        new['enabled'] = bool(body['enabled'])
    new.pop('policy', None)
    if 'teacher_interval_tokens' in body:
        new['teacher_interval_tokens'] = _tokens('the teacher interval limit', body['teacher_interval_tokens'], False)
    if 'teacher_allowance_tokens' in body:
        new['teacher_allowance_tokens'] = _tokens('the default teacher allowance', body['teacher_allowance_tokens'])
    if 'teacher_allowances' in body:
        raw = body['teacher_allowances'] or {}
        if not isinstance(raw, dict):
            raise SettingsError('teacher exceptions must map an email to a number of tokens')
        allowances = {}
        for email, v in raw.items():
            email = str(email).strip().lower()
            if '@' not in email:
                raise SettingsError(f'"{email}" is not an email address')
            allowances[email] = _tokens(f'the allowance of {email}', v, allow_none=False)
        new['teacher_allowances'] = allowances
    for field, maximum in (('notice_retention', 600), ('notice_contact', 200)):
        if field in body:
            text = body[field]
            if not isinstance(text, str) or len(text) > maximum or '\0' in text:
                raise SettingsError(f'{field} must be plain text up to {maximum} characters')
            new[field] = text.strip()
    if 'models' in body:
        models = body['models'] or []
        if not isinstance(models, list) or not all(isinstance(m, str) and m.strip() for m in models):
            raise SettingsError('models must be a list of model names')
        new['models'] = list(dict.fromkeys(m.strip() for m in models))
    if 'default_model' in body:
        selected = body['default_model']
        if selected and selected not in new.get('models', []):
            raise SettingsError('Choose an enabled gateway model as the default')
        new['default_model'] = selected or ''
    elif 'models' in body and new.get('default_model') not in new['models']:
        new.pop('default_model', None)
    if 'slot_minutes' in body:
        new['slot_minutes'] = _tokens('the slot length', body['slot_minutes'], allow_none=False)
    if 'margin_minutes' in body:
        new['margin_minutes'] = body['margin_minutes']
    if 'timezone' in body:
        if not is_system_admin:
            raise PermissionError('Only the system administrator sets the time zone')
        try:
            ZoneInfo(str(body['timezone']))
        except (ZoneInfoNotFoundError, ValueError):
            raise SettingsError(f'unknown time zone "{body["timezone"]}"') from None
    new.pop('timezone', None)
    for k in INFRA_FIELDS:
        if k in body:
            v = (body[k] or '').strip()
            if k == 'proxy_admin_key' and not v:
                continue          # empty = keep the stored key
            if v:
                new[k] = v
            else:
                new.pop(k, None)  # fall back to the deployment's environment
    out = dict(config or {})
    if 'timezone' in body:
        out['system_timezone'] = body['timezone']
    out['token_dealer'] = new
    s = from_org_config(out, env)   # same validation the runtime applies
    if s.enabled:
        if not (s.proxy_url and s.proxy_admin_key):
            raise SettingsError('LLM access cannot be enabled before the system administrator connects a proxy')
        if not s.models:
            raise SettingsError('choose at least one model before enabling LLM access')
    return out


def preserve_slot_length(conn, prefix, organization_id, previous, updated):
    """Pin older schedules in the organization settings transaction before a default changes."""
    before = from_org_config(previous).slot_minutes
    if before == from_org_config(updated).slot_minutes:
        return
    conn.execute(
        f"UPDATE {prefix}token_dealer_activities SET "
        "schedule_json = json_set(COALESCE(schedule_json, '{}'), '$.slot_minutes', ?) "
        "WHERE organization_id=? AND json_extract(schedule_json, '$.slot_minutes') IS NULL",
        (before, organization_id),
    )


def usage_overview(service, ledger, organization_id, settings):
    """Compatibility view of active teacher allocations."""
    from .reporting import usage_report
    return usage_report(service, ledger, organization_id, settings)['teachers']
