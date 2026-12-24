"""Activity timetables: when an LLM-access activity is open.

A schedule is a dict stored as JSON on the activity:

    {"timezone": "Europe/Madrid",
     "mode": "always" | "weekly",
     "weekly": [{"days": [0, 2], "start": "15:00", "end": "17:00"}],   # 0 = Monday
     "from": "2026-10-12", "until": "2026-12-20"}                     # optional, inclusive, local dates

The instructor's override ("auto", "open", "closed") wins over the timetable. Times must fall
on the slot granularity (10 minutes by default) because the proxy's budget windows are aligned
to the clock (:00, :10, :20 ...).
"""
from datetime import date, datetime, time as dtime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

OVERRIDES = ('auto', 'open', 'closed')


class ScheduleError(ValueError):
    pass


def _hm(value):
    try:
        h, m = value.split(':')
        t = dtime(int(h), int(m))
    except (AttributeError, ValueError):
        raise ScheduleError(f'time must be HH:MM, got {value!r}')
    return t


def validate(schedule, slot_minutes=10):
    """Return a normalised copy of schedule or raise ScheduleError."""
    if not isinstance(schedule, dict):
        raise ScheduleError('schedule must be an object')
    tz = schedule.get('timezone') or 'UTC'
    try:
        ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError):
        raise ScheduleError(f'unknown time zone {tz!r}')
    mode = schedule.get('mode', 'always')
    if mode not in ('always', 'weekly'):
        raise ScheduleError('mode must be "always" or "weekly"')
    weekly = []
    if mode == 'weekly':
        entries = schedule.get('weekly') or []
        if not entries:
            raise ScheduleError('a weekly schedule needs at least one window')
        for w in entries:
            days = w.get('days')
            if not days or not all(isinstance(d, int) and 0 <= d <= 6 for d in days):
                raise ScheduleError('days must be a non-empty list of 0 (Monday) to 6 (Sunday)')
            start, end = _hm(w.get('start')), _hm(w.get('end'))
            for t in (start, end):
                if t.minute % slot_minutes:
                    raise ScheduleError(f'times must fall on {slot_minutes}-minute steps, got {t:%H:%M}')
            if not start < end:
                raise ScheduleError('a window must end after it starts, on the same day')
            weekly.append({'days': sorted(set(days)), 'start': f'{start:%H:%M}', 'end': f'{end:%H:%M}'})
    bounds = {}
    for k in ('from', 'until'):
        if schedule.get(k):
            try:
                bounds[k] = date.fromisoformat(schedule[k]).isoformat()
            except ValueError:
                raise ScheduleError(f'{k} must be YYYY-MM-DD')
    if 'from' in bounds and 'until' in bounds and bounds['from'] > bounds['until']:
        raise ScheduleError('from must not be after until')
    if 'margin_minutes' in schedule:
        minutes = schedule['margin_minutes']
        if type(minutes) is not int or not 0 <= minutes <= 1440:
            raise ScheduleError('margin_minutes must be a whole number from 0 to 1440')
        bounds['margin_minutes'] = minutes
    return {'timezone': tz, 'mode': mode, 'weekly': weekly, **bounds}


def is_open(schedule, override='auto', now=None):
    """True if the activity is open at now (aware datetime, default: current UTC time)."""
    if override == 'open':
        return True
    if override == 'closed':
        return False
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    zone = ZoneInfo(schedule.get('timezone') or 'UTC')
    margin = _margin(schedule)
    if not margin:
        return _scheduled(schedule, now.astimezone(zone))

    # Access is open if any teaching time falls in [now - margin, now + margin].
    # Use real instants across midnight and the two clock changes. The class
    # date, not the student's arrival date, must fall inside the term.
    start, end = now - margin, now + margin
    local = start.astimezone(zone)
    if _scheduled(schedule, local):
        return True
    day = local.date()
    while day <= end.astimezone(zone).date():
        for point in _boundaries(day, zone, schedule['weekly']):
            if start < point <= end and _scheduled(schedule, point.astimezone(zone)):
                return True
        day += timedelta(days=1)
    return False


def _margin(schedule):
    minutes = schedule.get('margin_minutes', 0) if schedule.get('mode') == 'weekly' else 0
    return timedelta(minutes=minutes)


def _scheduled(schedule, local):
    day = local.date().isoformat()
    if schedule.get('from') and day < schedule['from']:
        return False
    if schedule.get('until') and day > schedule['until']:
        return False
    if schedule.get('mode', 'always') == 'always':
        return True
    t = local.time()
    for w in schedule.get('weekly', []):
        if local.weekday() in w['days'] and _hm(w['start']) <= t < _hm(w['end']):
            return True
    return False


def _boundaries(day, zone, windows):
    """UTC instants where a local shift can start or finish on this date."""
    midnight = datetime.combine(day, dtime(0), zone)
    tomorrow = midnight + timedelta(days=1)
    first, last = midnight.astimezone(timezone.utc), tomorrow.astimezone(timezone.utc)
    changes = {first, last}
    for window in windows:
        if day.weekday() in window['days']:
            for field in ('start', 'end'):
                wall = datetime.combine(day, _hm(window[field]), zone)
                # A clock moving back can cross the same boundary twice.
                changes.update(wall.replace(fold=fold).astimezone(timezone.utc) for fold in (0, 1))
    if midnight.utcoffset() != tomorrow.utcoffset():
        # A spring gap can jump directly into or past an open window. Include
        # the transition itself even if no configured local time exists there.
        lo, hi = first, last
        while hi - lo > timedelta(minutes=1):
            middle = lo + timedelta(minutes=(hi - lo) // timedelta(minutes=2))
            if middle.astimezone(zone).utcoffset() == midnight.utcoffset():
                lo = middle
            else:
                hi = middle
        changes.add(hi)
    return sorted(changes)


def next_change(schedule, override='auto', now=None, slot_minutes=10, horizon_days=None):
    """Return the next actual change, in UTC, including distant start and end dates.

    Keep slot_minutes for existing callers. Slot lengths constrain the saved
    wall times at validation. They do not determine the UTC offset of a school.
    """
    if override in ('open', 'closed'):
        return None
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    zone = ZoneInfo(schedule.get('timezone') or 'UTC')
    margin = _margin(schedule)
    today = (now - margin).astimezone(zone).date()
    first = max(today, date.fromisoformat(schedule['from'])) if schedule.get('from') else today
    last = date.fromisoformat(schedule['until']) if schedule.get('until') else None
    if last and last < today:
        return None
    horizon = now + timedelta(days=horizon_days) if horizon_days is not None else None
    if schedule.get('mode', 'always') == 'always':
        change = (datetime.combine(first, dtime(0), zone).astimezone(timezone.utc)
                  if first > today else end_of_validity(schedule))
        return change if change and (horizon is None or change <= horizon) else None

    state = is_open(schedule, override, now)
    # A clock change can skip one week's class. Include the last class
    # separately if overlapping margins make a longer stretch continuous.
    days = {first + timedelta(days=i) for i in range(17)}
    if last:
        days = {day for day in days if day <= last}
        if state and margin:
            days.update(last - timedelta(days=i) for i in range(8))
    candidates = set()
    for day in days:
        for boundary in _boundaries(day, zone, schedule.get('weekly', [])):
            candidates.update((boundary - margin, boundary + margin))
    for candidate in sorted(candidates):
        if horizon and candidate > horizon:
            break
        if candidate > now and is_open(schedule, override, candidate) != state:
            return candidate
    return None


def end_of_validity(schedule):
    """End of 'until' in UTC, before applying a teacher override, or None."""
    if not schedule.get('until'):
        return None
    tz = ZoneInfo(schedule.get('timezone') or 'UTC')
    return datetime.combine(date.fromisoformat(schedule['until']) + timedelta(days=1), dtime(0), tz).astimezone(timezone.utc)


def expiry(activity):
    """Desired proxy expiry as an epoch, or None while a teacher forces access open."""
    end = None if activity['override'] == 'open' else end_of_validity(activity['schedule'])
    return int((end + _margin(activity['schedule'])).timestamp()) if end else None


def duration(expires_at, now):
    """LiteLLM takes a relative duration. A past deadline is also blocked explicitly."""
    if expires_at is None:
        return None
    return f'{max(1, int(expires_at - now.timestamp()))}s'
