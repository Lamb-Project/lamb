"""Organization settings for LLM Access. Token limits stop runaway clients."""
import os
from dataclasses import dataclass, field

from lamb.system_time import DEFAULT_ZONE

STUDENT_INTERVAL = 100_000
STUDENT_TOTAL = 5_000_000
TEACHER_INTERVAL = 10_000_000
TEACHER_TOTAL = 500_000_000


NOTICE_VERSION = '2026-12-15'


class SettingsError(ValueError):
    pass


@dataclass
class Settings:
    enabled: bool = False
    proxy_url: str = ''
    proxy_admin_key: str = field(default='', repr=False)
    public_url: str = ''
    teacher_allowance_tokens: int = TEACHER_TOTAL
    teacher_interval_tokens: int = TEACHER_INTERVAL
    default_model: str = ''
    teacher_allowances: dict = field(default_factory=dict)
    models: list = field(default_factory=list)
    slot_minutes: int = 10
    margin_minutes: int = 15
    timezone: str = DEFAULT_ZONE

    notice_retention: str = ''
    notice_contact: str = ''

    @property
    def notice_version(self):
        """Record the wording shown on the page the student actually acknowledged."""
        if not (self.notice_retention or self.notice_contact):
            return NOTICE_VERSION
        import hashlib
        import json
        text = json.dumps([self.notice_retention, self.notice_contact], ensure_ascii=True)
        return NOTICE_VERSION + ':' + hashlib.sha256(text.encode()).hexdigest()

    def allowance_for(self, *emails):
        """Token allowance of one teacher, or None for no limit. The first address with its own allowance counts."""
        for email in emails:
            if email and email.lower() in self.teacher_allowances:
                return self.teacher_allowances[email.lower()]
        return self.teacher_allowance_tokens


def from_org_config(config, env=os.environ):
    raw = (config or {}).get('token_dealer') or {}
    margin = raw.get('margin_minutes', 15)
    if type(margin) is not int or not 0 <= margin <= 1440:
        raise SettingsError('Access margin must be a whole number from 0 to 1440 minutes')
    slot = int(raw.get('slot_minutes', 10))
    if slot <= 0 or 60 % slot:
        raise SettingsError('slot_minutes must divide 60')
    allowances = {k.lower(): int(v) for k, v in (raw.get('teacher_allowances') or {}).items()}
    default = raw.get('teacher_allowance_tokens')
    interval = raw.get('teacher_interval_tokens')
    if any(type(n) is not int or n < 0 for n in (default, interval) if n is not None):
        raise SettingsError('Teacher limits must be non-negative whole numbers')
    models = list(raw.get('models') or [])
    setup = ((config or {}).get('setups') or {}).get('default') or {}
    target = raw.get('default_model') or (setup.get('global_default_model') or {}).get('model')
    if target not in models:
        target = models[0] if models else ''
    proxy_url = (raw.get('proxy_url') or env.get('TOKEN_DEALER_PROXY_URL', '')).rstrip('/')
    return Settings(
        enabled=bool(raw.get('enabled', False)),
        proxy_url=proxy_url,
        proxy_admin_key=raw.get('proxy_admin_key') or env.get('TOKEN_DEALER_PROXY_ADMIN_KEY', ''),
        public_url=(raw.get('public_url') or env.get('TOKEN_DEALER_PUBLIC_URL') or proxy_url).rstrip('/'),
        teacher_allowance_tokens=TEACHER_TOTAL if default is None else default,
        teacher_interval_tokens=TEACHER_INTERVAL if interval is None else interval,
        default_model=target,
        teacher_allowances=allowances,
        models=models,
        slot_minutes=slot,
        margin_minutes=margin,
        timezone=(config or {}).get('system_timezone') or DEFAULT_ZONE,
        notice_retention=raw.get('notice_retention') or '',
        notice_contact=raw.get('notice_contact') or '',
    )


def limits(pool, interval, total):
    """Zero means unlimited only on the optional activity ceiling."""
    if interval is None:
        interval = STUDENT_INTERVAL
    if total is None:
        total = STUDENT_TOTAL
    for name, value, minimum in (('pool_tokens', pool if pool is not None else 0, 0),
                                 ('slot_tokens', interval, 1), ('total_tokens', total, 1)):
        if type(value) is not int or value < minimum:
            raise SettingsError(f'{name} must be a whole number of at least {minimum}')
    return pool or None, interval, total


def pool_sizing_warning(pool_tokens, slot_tokens, students):
    """Rehearsal finding (2026-10-11): a pool protects nobody unless the per-student slot caps add
    up to less than the pool's share per slot. Returns a warning string or None."""
    if not pool_tokens or not slot_tokens or not students:
        return None
    demand = slot_tokens * students
    if demand > pool_tokens:
        return (f'{students} students × {slot_tokens} tokens per slot = {demand} tokens, more than the '
                f'pool of {pool_tokens}: the first heavy users can exhaust it for everyone')
    return None
