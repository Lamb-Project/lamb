"""Aggregate LLM Access reporting. Proxy budget units are never currency."""
from decimal import Decimal
from math import isfinite


def _estimate(name, inp, out, rates):
    if not inp and not out:
        return Decimal(0)
    price = rates.get(name)
    if not name or not price or not all(isinstance(n, (int, float)) and isfinite(n) and n >= 0 for n in price):
        return None
    return (inp * Decimal(str(price[0])) + out * Decimal(str(price[1]))) / 1_000_000


def _summary(models, pending, rates):
    totals = dict(used=pending, pending=pending, ok=0, failed=0, input=0, output=0, models=[])
    total = None if pending else Decimal(0)
    for name in sorted(models):
        ok, failed, inp, out = models[name]
        usd = _estimate(name, inp, out, rates)
        totals['models'].append(dict(name=name, ok=ok, failed=failed, input=inp, output=out,
                                     used=inp + out, estimated_usd=None if usd is None else format(usd, 'f')))
        for field in ('ok', 'failed', 'used', 'input', 'output'):
            totals[field] += totals['models'][-1][field]
        total = None if usd is None or total is None else total + usd
    totals['estimated_usd'] = None if total is None else format(total, 'f')
    return totals


def _add(models, name, counts):
    buckets = models.setdefault(name, [0, 0, 0, 0])
    for i, count in enumerate(counts):
        buckets[i] += count


def usage_report(service, ledger, organization_id, settings):
    """Report all recorded use, reserving the teacher allowance view for current commitments."""
    activities, keys, context, rates = service.store.report_catalog(organization_id)
    rows, pending = ledger.organization_usage(organization_id, keys)
    from datetime import datetime, timezone
    from .service import teacher_usage
    owners, balances, addresses = teacher_usage(service.store, ledger, organization_id, settings, datetime.now(timezone.utc))
    teachers, courses, models = {}, {}, {}
    for a in activities:
        aid = a['id']
        origin, course_id, title = context.get(aid, (None, None, None))
        group = (origin, course_id) if origin and course_id else (None, aid)
        course = courses.setdefault(group, dict(
            ref=aid, name=title or a['context_title'] or '', grouped=bool(origin and course_id),
            activities=[], by_model={}, pending=0))
        by_model = {}
        for name, *counts in rows.get(aid, ()):
            for destination in (by_model, course['by_model'], models):
                _add(destination, name, counts)
        stats = _summary(by_model, pending.get(aid, 0), rates)
        course['pending'] += stats['pending']
        label = a['activity_name'] or f'Activity {aid}'
        course['activities'].append(dict(id=aid, name=label, status=a['status'], **stats))
        if a['status'] != 'active' and not stats['used'] and not stats['pending']:
            continue
        students = sum(s in ('active', 'blocked') for s in keys.get(aid, {}).values())
        email = (a.get('owner_email') or '').lower()
        account = owners.get(aid) or email
        teacher = teachers.setdefault(account, dict(
            email=email, name=a.get('owner_name') or email, allowance=settings.allowance_for(*addresses.get(account, [email])),
            interval_used=balances.get(account, (0, 0))[1], used=balances.get(account, (0, 0))[0], activities=[]))
        teacher['activities'].append(dict(
            id=aid, name=label, course=course['name'], override=a.get('override'),
            pool_tokens=a.get('pool_tokens'), slot_tokens=a.get('slot_tokens'),
            total_tokens=a.get('total_tokens'), students=students, used=stats['used'],
            refused=stats['failed']))
    for course in courses.values():
        course.update(_summary(course.pop('by_model'), course['pending'], rates))
    return dict(teachers=sorted(teachers.values(), key=lambda row: row["email"]), slot_minutes=settings.slot_minutes,
                courses=list(courses.values()), **_summary(models, sum(pending.values()), rates))
