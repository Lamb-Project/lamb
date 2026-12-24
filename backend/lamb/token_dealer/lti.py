"""LTI pages of an "LLM access" activity: instructor management and the student key page.

lamb-0.8: mounted as the llm_access module's router at /lamb/v1/modules/llm_access. Setup happens
in the module-chat setup app like every activity type; entry is always the LTI launch, which hands
over a one-use ticket. Only the server chooses the identity and the activity.
"""
import os
import time
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Form, Request, HTTPException
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from lamb import auth as lamb_auth, launch_ticket
from lamb.logging_config import get_logger

from . import schedule as sched
from . import timing
from .interval import usage_totals
from . import wiring
from .proxy_client import ProxyError
from .service import AllocationError, KeyExists, is_revoking
from .examples import public_endpoint, setup_examples
from .settings import NOTICE_VERSION as NOTICE_VERSION, SettingsError
from .store import RESTORED, KeyChanged, needs_restoration

logger = get_logger(__name__, component="TOKEN_DEALER")
router = APIRouter()
templates = Jinja2Templates(directory=[os.path.abspath("lamb/templates")])

SCOPE = 'llm_access'
PREFIX = '/lamb/v1/modules/llm_access'
DAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday']


def _page(template, context, *, entry=False):
    import secrets
    nonce = secrets.token_urlsafe(24)
    return templates.TemplateResponse(template, {**context, 'nonce': nonce}, headers={
        'Cache-Control': 'private, no-store', 'Referrer-Policy': 'no-referrer',
        'X-Content-Type-Options': 'nosniff',
        'Content-Security-Policy': (
            f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; "
            "form-action 'self'; base-uri 'none'" + ("; connect-src 'self'" if entry else "")),
    })


def make_token(data, ttl=1800):
    return lamb_auth.create_token({**data, 'scope': SCOPE}, expires_delta=timedelta(seconds=ttl))


def read_token(token, kind):
    data = lamb_auth.decode_token(token) if token else None
    if not data or data.get('scope') != SCOPE or data.get('type') != kind:
        return None
    if 'activity_creator_id' in data:
        return None  # Pre-upgrade Creator shortcut
    return data


def _linked_activity(db, activity):
    if not activity or activity['status'] != 'active':
        raise HTTPException(404, 'Activity not found')
    unified = db.get_lti_activity_by_resource_link(activity['resource_link_id'])
    if (not unified or unified.get('status') != 'active' or unified.get('activity_type') != 'llm_access'
            or unified.get('organization_id') != activity['organization_id']):
        raise HTTPException(404, 'Activity not found')
    return unified


def management_context(data, activity):
    """The verified instructor launch grants control of this activity alone."""
    from lamb import activity_access
    db = wiring.store().db
    unified = _linked_activity(db, activity)
    if (data.get("type") != "manage" or data.get("activity_id") != activity["id"]
            or not activity_access.current_instructor(db, unified, data.get("lms_user_id"), data.get("lms_instance"))):
        raise HTTPException(403, "Open the activity as an instructor")
    return activity_access.context(db, unified)


def expired():
    return HTMLResponse('<h2>Session expired.</h2><p>Open the activity from your course again.</p>',
                        status_code=403, headers={'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer'})


def page_url(base, kind, token, *, message=None):
    claims = read_token(token, kind)
    if kind not in ("manage", "student") or not claims or claims.get("exp", 0) <= time.time() + 1:
        raise HTTPException(403, "Reopen the activity from your course.")
    claims.pop("settings_error", None)
    if message:
        claims["settings_error"] = message
    code = launch_ticket.issue(wiring.store().db, f"llm_access:{kind}", claims["activity_id"], claims)
    return f"{base}{PREFIX}/{kind}#launch={code}"


def _redirect(base, kind, token, *, message=None):
    return RedirectResponse(page_url(base, kind, token, message=message), status_code=303,
                            headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})


def launch_redirect(public_base, activity, roles_is_instructor, lms_user_id, email, name, lms_instance=''):
    """The LMS navigation never includes the signed session or the learner's identity."""
    claims = dict(activity_id=activity['id'], lms_user_id=lms_user_id, lms_email=email, lms_instance=lms_instance)
    if roles_is_instructor:
        return _redirect(public_base, 'manage', make_token(dict(claims, type='manage')))
    return _redirect(public_base, 'student', make_token(dict(claims, type='student', name=name)))


@router.post('/start')
def start(request: Request, kind: str = Form(''), ticket: str = Form('')):
    from lamb.lti13.store import session_active

    if kind not in ("manage", "student") or request.headers.get("sec-fetch-site") == "cross-site":
        return expired()
    store = wiring.store()
    data = launch_ticket.redeem(store.db, f"llm_access:{kind}", ticket)
    if not data or data.get('type') != kind or data.get('scope') != SCOPE or not session_active(data):
        return expired()
    _linked_activity(store.db, store.get_activity(data['activity_id']))
    remaining = data['exp'] - time.time()
    if remaining <= 1:
        return expired()
    try:
        token = make_token(data, ttl=remaining)
    except ValueError:
        # A registration can be disabled while the session is being issued.
        return expired()
    checked = read_token(token, kind)
    if (not checked or checked['exp'] > data['exp']
            or checked.get('lti13_registration_revision') != data.get('lti13_registration_revision')):
        return expired()
    return JSONResponse({'token': token}, headers={'Cache-Control': 'private, no-store',
                                                  'Referrer-Policy': 'no-referrer'})


def _entry(request, kind):
    if request.query_params:
        return expired()
    return _page('llm_access_entry.html', {'request': request, 'kind': kind}, entry=True)


def _state(a, now=None, slot_minutes=10):
    if a.get('invalid_controls'):
        return {'open': False, 'next_change': None, 'timezone': None}
    now = now or datetime.now(timezone.utc)
    is_open = sched.is_open(a['schedule'], a['override'], now)
    change = sched.next_change(a['schedule'], a['override'], now, a.get('slot_minutes') or slot_minutes)
    tz = a['schedule'].get('timezone') or 'UTC'
    from zoneinfo import ZoneInfo
    when = change.astimezone(ZoneInfo(tz)).strftime('%a %d %b %Y %Z %H:%M') if change else None
    return {'open': is_open, 'next_change': when, 'timezone': tz}


def _usage(store, activity_id, slot_minutes, *, keys=None):
    led = wiring.ledger()
    slot_start = int(time.time()) // (slot_minutes * 60) * (slot_minutes * 60)
    # Keep the student row continuous across changes of secret. Never combine activities.
    if keys is None:
        keys = store.list_keys(activity_id=activity_id, statuses=('active', 'blocked', 'revoked'))
    totals, recent = usage_totals(led, activity_id, keys, slot_start, slot_start + slot_minutes * 60)

    def by_student(usage):
        result = {}
        for key in keys:
            bucket = result.setdefault(key['lms_user_id'], {})
            for field, value in usage.get(key['id'], {}).items():
                bucket[field] = bucket.get(field, 0) + value
        return result

    return by_student(totals), by_student(recent)


# ── instructor: limits and timetable (from the management page) ──
def _int(form, name):
    v = (form.get(name) or '').strip()
    try:
        return int(v) if v else None
    except ValueError:
        raise ValueError('Enter whole numbers for the token limits.') from None


def _weekly_windows(form, activity):
    """Preserve later windows when an earlier, single-window editor posts."""
    previous = activity['schedule'].get('weekly') or []
    windows = []
    for index in range(max(1, len(previous)) + 1):
        suffix = '_' + str(index) if index else ''
        if form.get('remove' + suffix):
            continue
        if index and 'start' + suffix not in form and index < len(previous):
            windows.append(previous[index])
            continue
        days = form.getlist('days' + suffix)
        start, end = form.get('start' + suffix), form.get('end' + suffix)
        if index and index >= len(previous) and not days and not start and not end:
            continue
        if not days or any(day not in '0123456' or len(day) != 1 for day in days):
            raise sched.ScheduleError('Choose at least one weekday for every opening window.')
        if not start or not end:
            raise sched.ScheduleError('Enter the start and end time for every opening window.')
        windows.append({'days': [int(day) for day in days], 'start': start, 'end': end})
    return windows


@router.post('/configure')
async def configure(request: Request):
    form = await request.form()
    token = form.get('token', '')
    data = read_token(token, 'manage')
    if not data:
        return expired()
    svc = wiring.service()
    a = svc.store.get_activity(data['activity_id'])
    management_context(data, a)
    mode = form.get('mode', 'always')
    schedule = {'mode': mode,
                'from': form.get('from') or None, 'until': form.get('until') or None}
    try:
        if a.get('invalid_controls') and not form.get('mode'):
            raise sched.ScheduleError('Choose the hours before saving the activity.')
        if mode == 'weekly':
            schedule['weekly'] = _weekly_windows(form, a)
        await run_in_threadpool(svc.configure_activity, a['organization_id'], a['resource_link_id'], a['owner_email'], form.getlist('models'), schedule,
                               requested_interval=_int(form, 'use_interval'),
                               pool_tokens=_int(form, 'pool_tokens'), slot_tokens=_int(form, 'slot_tokens'),
                               total_tokens=_int(form, 'total_tokens'), owner_name=a['owner_name'],
                               context_id=a['context_id'], context_title=a['context_title'], activity_name=a['activity_name'])
    except (SettingsError, AllocationError, sched.ScheduleError, ValueError) as e:
        return await run_in_threadpool(_redirect, '', 'manage', token, message=str(e))
    except ProxyError as e:
        logger.error(f'proxy refused activity configuration: {e}')
        return HTMLResponse('<h2>The LLM gateway is not reachable</h2><p>Check the current limits and try again later.</p>', status_code=503)
    return await run_in_threadpool(_redirect, '', 'manage', token)


# ── instructor: manage ─────────────────────────────────────────────────
def _last_use_label(record):
    if not record:
        return 'No successful request logged'
    timestamp, approximate = record
    try:
        shown = datetime.fromtimestamp(timestamp, timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')
    except (OSError, OverflowError, ValueError):
        return 'Time unavailable'
    return ('Window starting ' if approximate else '') + shown


def _limit_flags(key, activity, slot, total):
    flags = []
    for label, amount, limit in (
        ('Slot', slot.get('tokens', 0), activity.get('slot_tokens')),
        ('Total', total.get('tokens', 0), activity.get('total_tokens')),
    ):
        if limit and amount * 10 >= limit * 9:
            flags.append(label + (' limit reached' if amount >= limit else ' at least 90% used'))
    return {**key, 'slot': slot, 'total': total, 'flags': flags}


@router.get('/manage')
def manage_entry(request: Request):
    return _entry(request, 'manage')


@router.post('/manage')
def manage_page(request: Request, token: str = Form('')):
    return _manage(request, token)


@router.post('/students')
async def student_details(request: Request):
    form = await request.form()
    return await run_in_threadpool(_manage, request, form.get('token', ''), True)


def _manage(request, token, details=False):
    data = read_token(token, 'manage')
    if not data:
        return expired()
    svc = wiring.service()
    a = svc.store.get_activity(data['activity_id'])
    context = management_context(data, a)
    s = wiring.settings_for(a['organization_id'])
    minutes = a.get('slot_minutes') or s.slot_minutes
    history = svc.store.list_keys(activity_id=a['id'], statuses=('active', 'blocked', 'revoked'))
    totals, this_slot = _usage(svc.store, a['id'], minutes, keys=history)
    # list_keys orders by increasing id. Keep one row per learner, including
    # a teacher's decision while the learner has no current key.
    latest = {k['lms_user_id']: k for k in history}
    keys = [k for k in latest.values()
            if k['status'] != 'revoked' or needs_restoration(k) or k['status_reason'] == RESTORED]
    pending = svc.store.pending_policies(a['id'])
    rows = [_limit_flags({**k, 'pending': k['id'] in pending}, a, this_slot.get(k['lms_user_id'], {}),
                         totals.get(k['lms_user_id'], {})) for k in keys]
    if details:
        last_used = wiring.ledger().last_use(a['organization_id'], a['id'])
        for row in rows:
            row['last_use'] = _last_use_label(last_used.get(row['id']))
            row['revoking'] = is_revoking(row)
            row['can_restore'] = needs_restoration(row)
    used = sum(v.get('tokens', 0) for v in totals.values())
    logged = sum(v.get('prompt_tokens', 0) + v.get('completion_tokens', 0) for v in totals.values())
    return _page('llm_access_manage.html', {
        'activity_context': context, 'details': details,
        'student_count': sum(r['status'] != 'revoked' for r in rows),
        'restore_count': sum(needs_restoration(r) for r in rows),
        'near_limit': sum(bool(r['flags']) and r['status'] != 'revoked' for r in rows),
        'pending_count': len(pending),
        'rows': sorted(rows, key=lambda r: not r['flags']) if details else [],
        'in_slot': sum(v.get('tokens', 0) for v in this_slot.values()),
        'recent_days': wiring.ledger().days(a['organization_id'], a['id'], limit=14),
        'pending_usage': max(0, used - logged),
        'request': request, 'token': token, 'a': a, 'state': _state(a, slot_minutes=minutes), 'system_zone': s.timezone,
        'warnings': svc.warnings(a['id']), 'endpoint': public_endpoint(s.public_url), 'days': list(enumerate(DAYS)),
        'used': used, 'models': s.models, 'slot_minutes': minutes, 'next_minutes': s.slot_minutes,
        'margin_minutes': s.margin_minutes,
        'usage_delay': timing.usage_delay_seconds(),
        'error': data.get('settings_error')})


@router.post('/usage.csv')
async def export_days(request: Request):
    form = await request.form()
    data = read_token(form.get('token', ''), 'manage')
    if not data:
        return expired()
    return await run_in_threadpool(_daily_csv, data)


def _daily_csv(data):
    import csv
    from io import StringIO
    from fastapi.responses import Response
    a = wiring.store().get_activity(data['activity_id'])
    management_context(data, a)
    body = StringIO()
    writer = csv.writer(body)
    writer.writerow(['date_utc', 'successful_requests', 'failed_requests', 'input_tokens', 'output_tokens', 'total_tokens'])
    for row in wiring.ledger().days(a['organization_id'], a['id']):
        writer.writerow([row['day'], row['ok'], row['failed'], row['input'], row['output'], row['input'] + row['output']])
    return Response(body.getvalue(), media_type='text/csv', headers={
        'Content-Disposition': 'attachment; filename="llm-access-days.csv"', 'Cache-Control': 'no-store',
        'Referrer-Policy': 'no-referrer', 'X-Content-Type-Options': 'nosniff'})


@router.post('/override')
async def override(request: Request):
    form = await request.form()
    data = read_token(form.get('token', ''), 'manage')
    if not data:
        return expired()
    management_context(data, wiring.store().get_activity(data['activity_id']))
    # Blocking proxy calls, one per key that changes: off the event loop.
    await run_in_threadpool(wiring.service().set_override, data['activity_id'], form.get('override', 'auto'))
    return await run_in_threadpool(_redirect, '', 'manage', form.get('token'))


@router.post('/student-action')
async def student_action(request: Request):
    form = await request.form()
    data = read_token(form.get('token', ''), 'manage')
    if not data:
        return expired()
    svc = wiring.service()
    management_context(data, svc.store.get_activity(data['activity_id']))
    try:
        key_id = int(form.get('key_id', 0))
        if not 0 < key_id < 2**63:
            raise ValueError
    except (TypeError, ValueError):
        raise HTTPException(400, 'Invalid student key') from None
    k = svc.store.get_key(key_id)
    if not k or k['activity_id'] != data['activity_id']:
        return HTMLResponse('<h2>Error</h2><p>Unknown student key.</p>', status_code=404)
    action = form.get('action')
    if action == 'restore':
        if not await run_in_threadpool(svc.restore_access, data['activity_id'], key_id):
            raise HTTPException(409, 'Access cannot be restored for this key. Reopen this activity to check.')
    elif k['status'] == 'revoked':
        raise HTTPException(404, 'Unknown student key.')
    elif action not in ('block', 'unblock', 'revoke'):
        raise HTTPException(400, 'Invalid key action')
    elif is_revoking(k) and action != 'revoke':
        raise HTTPException(409, 'Revocation is pending. Reopen this activity to check.')
    elif action == 'block':
        await run_in_threadpool(svc.block_student, k['id'])
    elif action == 'unblock':
        await run_in_threadpool(svc.unblock_student, k['id'])
    elif action == 'revoke':
        await run_in_threadpool(svc.revoke_key, k['id'])
    return await run_in_threadpool(_redirect, '', 'manage', form.get('token'))


# ── student ────────────────────────────────────────────────────────────
def _student_context(request, token, data, issued=None, error=None):
    svc = wiring.service()
    a = svc.store.get_activity(data['activity_id'])
    _linked_activity(svc.store.db, a)
    s = wiring.settings_for(a['organization_id'])
    latest = svc.store.get_latest_key(a['id'], data['lms_user_id'])
    key = latest if latest and latest['status'] != 'revoked' else None
    secret = (issued['secret'] if issued and key and key['id'] == issued['key_id']
              and key['status'] == 'active' else None)
    minutes = a.get('slot_minutes') or s.slot_minutes
    usage = None
    if latest:
        totals, this_slot = _usage(svc.store, a['id'], minutes)
        usage = {'total': totals.get(latest['lms_user_id'], {}).get('tokens', 0),
                 'slot': this_slot.get(latest['lms_user_id'], {}).get('tokens', 0)}
        if key:
            last_use = wiring.ledger().last_use(a['organization_id'], a['id'], key_id=key['id'])
            usage['last_use'] = _last_use_label(last_use.get(key['id']))
        for scope in ('slot', 'total'):
            limit = a[scope + '_tokens']
            if limit:
                usage[scope + '_left'] = max(0, limit - usage[scope])
        if a['pool_tokens']:
            usage['pool_left'] = max(0, a['pool_tokens'] - sum(row.get('tokens', 0) for row in totals.values()))
        if 'slot_left' in usage:
            usage['slot_left'] = min(usage[k] for k in ('slot_left', 'total_left', 'pool_left') if k in usage)
    stop = svc.teacher_stop(a['organization_id'], a['owner_email'], datetime.now(timezone.utc), a['id'])
    endpoint = public_endpoint(s.public_url)
    return _page('llm_access_student.html', {
        'stop': stop,
        'request': request, 'token': token, 'a': a, 'state': _state(a, slot_minutes=minutes), 'key': key, 'secret': secret, 'usage': usage,
        'revoking': is_revoking(key),
        'access_revoked': needs_restoration(latest),
        'restored': bool(latest and latest['status_reason'] == RESTORED),
        'pending': bool(key and key['id'] in svc.store.pending_policies(a['id'])),
        'endpoint': endpoint, 'examples': setup_examples(endpoint, a['models']) if key else [],
        'notice_version': s.notice_version, 'slot_minutes': minutes,
        'retention': s.notice_retention, 'contact': s.notice_contact,
        'usage_delay': timing.usage_delay_seconds(), 'error': error})


@router.get('/student')
def student_entry(request: Request):
    return _entry(request, 'student')


@router.post('/student')
def student_page(request: Request, token: str = Form('')):
    data = read_token(token, 'student')
    if not data:
        return expired()
    return _student_context(request, token, data)


@router.post('/issue')
async def issue(request: Request):
    form = await request.form()
    token = form.get('token', '')
    data = read_token(token, 'student')
    if not data:
        return expired()
    accepted = form.get('accept')
    if not isinstance(accepted, str) or not accepted:
        return _student_context(request, token, data, error='Read and accept the notice first.')
    svc = wiring.service()
    _linked_activity(svc.store.db, svc.store.get_activity(data['activity_id']))
    try:
        replace = form.get('rotate') == '1'
        options = {'expected_key_id': form.get('current_key', '')} if replace else {}
        issued = await run_in_threadpool(svc.rotate_key if replace else svc.issue_key,
                                         data['activity_id'], data['lms_user_id'],
                                         data.get('lms_email'), data.get('name'), accepted, **options)
    except KeyExists:
        return _student_context(request, token, data, error='You already have a key. Replace it if you lost it.')
    except (AllocationError, SettingsError, KeyChanged) as e:
        return _student_context(request, token, data, error=str(e))
    except ProxyError as e:
        logger.error(f'proxy refused key issuance: {e}')
        return _student_context(request, token, data, error='The LLM gateway is not reachable. Try again later.')
    return _student_context(request, token, data, issued=issued)
