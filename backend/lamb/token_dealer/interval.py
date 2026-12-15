"""Short-window quota carried by one student across replacement keys."""
from .units import tokens_to_units


def window(activity, now):
    minutes = activity.get('slot_minutes') or activity['schedule'].get('slot_minutes') or 10
    duration = minutes * 60
    start = int(now.timestamp()) // duration * duration
    return minutes, start, start + duration


def prior_in_slot(store, ledger, activity, now, replacing=None):
    """Sum old keys in the active clock window, including any newly frozen spend.

    Final spend is a lifetime reading. Only the part absent from the log can
    be provisional. Apply that difference in the interval of retirement, then
    let the actual timestamps replace it as the spend log arrives.
    """
    if not activity.get('slot_tokens'):
        return {}
    aid = activity['id']
    retired = store.list_keys(activity_id=aid, statuses=('revoked',))
    if replacing:
        retired.append({**replacing, 'revoked_at': int(now.timestamp())})
    if not retired:
        return {}
    _, start, end = window(activity, now)
    _, recent = usage_totals(ledger, aid, retired, start, end)
    used = {}
    for key in retired:
        student = key['lms_user_id']
        tokens = recent.get(key['id'], {}).get('tokens', 0)
        used[student] = used.get(student, 0) + tokens
    return used


def usage_totals(ledger, aid, keys, start, end):
    """Apply the same provisional charges on the gateway, student and instructor paths."""
    recent = ledger.totals(activity_id=aid, since=start, before=end)
    total = ledger.totals(activity_id=aid)
    billed = ledger.billed(aid, total)
    for key in keys:
        if start <= (key.get('revoked_at') or 0) < end:
            kid = key['id']
            pending = billed.get(kid, 0) - total.get(kid, {}).get('tokens', 0)
            if pending > 0:
                row = recent.setdefault(kid, {'tokens': 0})
                row['tokens'] += pending
    for kid, tokens in billed.items():
        total.setdefault(kid, {})['tokens'] = tokens
    return total, recent


def slot_limit(minutes, tokens):
    return [{'budget_duration': f'{minutes}m', 'max_budget': tokens_to_units(tokens)}] if tokens else []


def slot_state(minutes, tokens):
    return f'{minutes}:{tokens}'


def slot_update(store, activity, key, now, used):
    """Return whether to pause the key, plus any nonzero gateway limit to apply."""
    if used is None or not activity.get('slot_tokens'):
        return False, None
    left = max(0, activity['slot_tokens'] - used)
    if left == 0:
        return True, None
    minutes, _, _ = window(activity, now)
    state = slot_state(minutes, left)
    obj = f"slot:{key['id']}"
    previous = store.get_sync_state(obj)
    if (previous and previous['applied'] == state) or (not previous and not used):
        return False, None
    return False, (obj, state, slot_limit(minutes, left))
