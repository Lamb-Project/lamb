"""What teachers and students do: configure an LLM-access activity, get a key, rotate it, lose it.

Stage replacement keys before retiring their predecessors. Reconcile timetable changes,
late spend and failed proxy cleanup with the worker.
"""
import hashlib
import logging
import secrets
import sqlite3
from contextlib import nullcontext
from datetime import datetime, timezone
from functools import cache

from . import schedule as sched
from .proxy_client import ProxyError
from .interval import prior_in_slot, slot_limit, slot_state, slot_update
from .settings import SettingsError, check_limits, pool_sizing_warning
from .store import needs_restoration
from .units import tokens_to_units, units_to_tokens


EMAIL_WARNING = ('The LMS did not supply a teacher email. An allowance set for your usual email '
                 'will not apply to this activity. Ask the organization administrator to check your allowance.')


class AllocationError(ValueError):
    """The teacher's token allowance does not cover this."""


class KeyExists(ValueError):
    """The student already holds a key in this activity; the secret was shown once. Rotate instead."""


def user_ref(organization_id, lms_user_id):
    """The opaque reference the proxy sees instead of the student."""
    return 'lamb-u-' + hashlib.sha256(f'{organization_id}:{lms_user_id}'.encode()).hexdigest()[:16]


def desired_state(activity, key, now):
    """'open' or 'closed': what the proxy should do with this key now."""
    if key['status'] != 'active' or activity['status'] != 'active' or activity.get('invalid_controls'):
        return 'closed'
    return 'open' if sched.is_open(activity['schedule'], activity['override'], now) else 'closed'


def prior_spend(store, ledger, activity_id):
    """What each student used on earlier keys for this activity."""
    retired = store.list_keys(activity_id=activity_id, statuses=('revoked',))
    if not retired:
        return {}
    billed = ledger.billed(activity_id)
    used = {}
    for key in retired:
        student = key['lms_user_id']
        used[student] = used.get(student, 0) + billed.get(key['id'], 0)
    return used


def is_revoking(key):
    return bool(key and (key.get('status_reason') or '').startswith('revoking:'))


def _freeze_balance(ledger, client, key):
    info = client.key_info(key['proxy_token'])
    try:
        spent = units_to_tokens(info.get('spend'))
        if spent is None or spent < 0:
            raise ValueError
    except (AttributeError, TypeError, ValueError, OverflowError) as e:
        raise ProxyError(502, 'The gateway did not report current usage') from e
    ledger.freeze_spend(key['id'], key['activity_id'], spent)


def finish_revocation(store, ledger, client_for, key):
    """Retry after interruption. Never delete the only copy of a known balance."""
    with store.key_sync(key['id']):
        live = store.get_key(key['id'])
        if not is_revoking(live):
            return True
        return _retire_key(store, ledger, client_for, live)


def _retire_key(store, ledger, client_for, key):
    client = client_for(key['organization_id'])
    token = key['proxy_token']
    try:
        try:
            client.block_key(token)
            _freeze_balance(ledger, client, key)
        except ProxyError as exc:
            if exc.status != 404:
                raise
            # A previous attempt may already have removed this key.
        try:
            client.delete_keys([token])
        except ProxyError as exc:
            if exc.status != 404:
                raise
    except (ProxyError, sqlite3.Error) as exc:
        # Keep the durable request in place, including when a ledger is unavailable.
        logging.getLogger(__name__).warning('Gateway revocation pending for key %s (%s)',
                                            key['id'], type(exc).__name__)
        return False
    store.set_key_status(key['id'], 'revoked', key['status_reason'].partition(':')[2])
    return True


def discard_retired(store, client_for, key):
    """A rotated key has already been blocked. Retry deletion without losing the replacement."""
    obj = f"key:{key['id']}"
    try:
        client_for(key['organization_id']).delete_keys([key['proxy_token']])
    except ProxyError as e:
        if e.status != 404:
            store.record_error(obj, 'deleted', e)
            return False
    store.record_applied(obj, 'deleted')
    return True


def reconcile_key(store, client_for, activity, key, applied, now, out, used=None, slot_used=None,
                  policy_revision=None, *, immediate=False):
    """Enforce the timetable and expiry, including late charges against previous keys."""
    # The batch query is enough for a quiet key. A teacher must still wait
    # for any gateway request already in flight, even if the snapshot agrees.
    if not immediate and _pending(store, activity, key, applied, now, used, slot_used, policy_revision) is None:
        return
    with store.key_sync(key['id']):
        live = store.sync_target(key['id'])
        if not live or live['proxy_token'] != key['proxy_token']:
            return
        if activity['status'] != 'active' and live['status'] == 'active':
            # Next cycle will include the current allowance and any earlier usage.
            return
        # A new policy can change how previous usage must be counted. Its
        # own reconciliation has the corresponding ledger and interval data.
        if (live['total_tokens'], live['slot_tokens']) != (activity['total_tokens'], activity['slot_tokens']):
            return
        if not live['slot_minutes']:
            live['slot_minutes'] = activity.get('slot_minutes')
        elif activity.get('slot_minutes') and live['slot_minutes'] != activity['slot_minutes']:
            return
        current = dict(key, status=live['key_status'], expires_at=live['expires_at'])
        change = _pending(store, live, current, live['applied'], now, used, slot_used, live['policy_revision'])
        if change:
            _apply_key(store, client_for, live, current, live['applied'], now, out, used, slot_used, change)


def _pending(store, activity, key, applied, now, used, slot_used, policy_revision):
    if activity['status'] != 'active':
        # Closing a class must not need a readable timetable, changes to
        # the allowance or acknowledgement of a pending policy update.
        return None if applied == 'closed' else ('closed', key['expires_at'], None, None, None)
    want = desired_state(activity, key, now)
    expires_at = sched.expiry(activity)
    new_budget = None
    if used is not None and activity['total_tokens']:
        remaining = max(0, activity['total_tokens'] - used)
        if not remaining:
            want = 'closed'
        budget_obj = f"budget:{key['id']}"
        previous = store.get_sync_state(budget_obj)
        if remaining and (not previous or previous['applied'] != str(remaining)):
            new_budget = remaining
    exhausted, new_slot = slot_update(store, activity, key, now, slot_used)
    if exhausted:
        want = 'closed'
    if want == applied and key['expires_at'] == expires_at and not new_budget and not new_slot and not policy_revision:
        return
    return want, expires_at, new_budget, new_slot, policy_revision


def _apply_key(store, client_for, activity, key, applied, now, out, used, slot_used, change):
    want, expires_at, new_budget, new_slot, policy_revision = change
    obj = f"key:{key['id']}"
    client = None
    try:
        client = client_for(activity['organization_id'])
        # Close before extending a deadline, and only open after the new limits are in place.
        if want == 'closed' and want != applied:
            store.start_transition(obj, want)
            client.block_key(key['proxy_token'])
            store.record_applied(obj, want)
            out['closed'] += 1
        if policy_revision:
            # One idempotent request carries the entire desired key policy.
            # A stale worker never acknowledges a later teacher edit.
            total = activity['total_tokens']
            remaining = max(0, total - (used or 0)) if total else None
            minutes = activity.get('slot_minutes') or 10
            limit = activity.get('slot_tokens')
            left = max(0, limit - (slot_used or 0)) if limit else None
            client.update_key(key['proxy_token'], models=activity['models'],
                              max_budget=tokens_to_units(remaining),
                              budget_limits=slot_limit(minutes, left or limit))
            if used is not None and total:
                store.record_applied(f"budget:{key['id']}", str(remaining))
            if slot_used is not None and limit:
                store.record_applied(f"slot:{key['id']}", slot_state(minutes, left or limit))
            if not store.finish_policy(key['id'], policy_revision):
                out['errors'] += 1
                return
            policy_revision = None
        else:
            if new_budget:
                client.update_key(key['proxy_token'], max_budget=tokens_to_units(new_budget))
                store.record_applied(f"budget:{key['id']}", str(new_budget))
            if new_slot:
                slot_obj, state, limits = new_slot
                client.update_key(key['proxy_token'], budget_limits=limits)
                store.record_applied(slot_obj, state)
        if key['expires_at'] != expires_at:
            # LiteLLM 1.102.1 accepts "-1" to remove a previously set expiry on update.
            client.update_key(key['proxy_token'], duration=sched.duration(expires_at, now) or '-1')
            store.record_expiry(key['id'], expires_at)
        if want == 'open' and want != applied:
            store.start_transition(obj, want)
            client.unblock_key(key['proxy_token'])
            out['opened'] += 1
        store.record_applied(obj, want)
    except ProxyError as e:
        if policy_revision and client and want == 'open':
            # Avoid leaving an older, possibly broader grant in use while a
            # reduced limit or model list waits for delivery.
            try:
                client.block_key(key['proxy_token'])
                store.record_applied(obj, 'closed')
                out['closed'] += 1
            except ProxyError:
                pass  # The pending revision still requires another attempt.
        store.record_error(obj, want, f'Gateway request failed ({e.status})')
        out['errors'] += 1
        logging.getLogger(__name__).warning('reconcile %s -> %s failed: %s', obj, want, e.status)


class TokenDealerService:
    def __init__(self, store, settings_for, client_for, ledger=None):
        """settings_for(org_id) -> Settings; client_for(org_id) -> ProxyClient."""
        self.store, self.settings_for, self.client_for = store, settings_for, client_for
        self._ledger = ledger

    @property
    def ledger(self):
        if self._ledger is None:
            from .wiring import ledger
            self._ledger = ledger()
        return self._ledger

    # ── allocation ─────────────────────────────────────────────────────
    def allocated(self, organization_id, owner_email, exclude_activity=None):
        """Tokens a teacher has committed: activity pools, plus per-student totals of issued keys
        in activities without a pool. Slot-only keys commit nothing up front."""
        total = 0
        for a in self.store.list_activities(organization_id=organization_id, owner_email=owner_email):
            if a['id'] == exclude_activity:
                continue
            if a['pool_tokens']:
                total += a['pool_tokens']
            elif a['total_tokens']:
                total += a['total_tokens'] * len(self.store.list_keys(activity_id=a['id']))
        return total

    def _check_allocation(self, settings, organization_id, owner_email, extra, exclude_activity=None):
        allowance = settings.allowance_for(owner_email)
        if allowance is None:
            return
        used = self.allocated(organization_id, owner_email, exclude_activity)
        if used + extra > allowance:
            message = f'This needs {extra} tokens. The teacher has {allowance - used} of {allowance} left.'
            if (owner_email or '').lower().endswith('@lamb-lti.local'):
                message += ' ' + EMAIL_WARNING
            raise AllocationError(message)

    def can_create_activity(self, organization_id, owner_email):
        """Whether this teacher could set up an activity whose students get keys: the smallest
        limits the organization's policy accepts must fit in what is left of the allowance.
        A policy with a pool needs at least one token of pool; per-student limits alone commit
        nothing when the activity is created."""
        settings = self.settings_for(organization_id)
        if not settings.enabled:
            return False
        smallest = 1 if settings.policy in ('pool', 'both') else 0
        try:
            self._check_allocation(settings, organization_id, owner_email, smallest)
        except AllocationError:
            return False
        return True

    # ── activities ─────────────────────────────────────────────────────
    def configure_activity(self, organization_id, resource_link_id, owner_email, models, schedule,
                           pool_tokens=None, slot_tokens=None, total_tokens=None, owner_name=None,
                           context_id=None, context_title=None, activity_name=None, requested_interval=None):
        """Create the activity, or update it if this LTI resource link already has one. Returns
        (activity_id, warnings)."""
        settings = self.settings_for(organization_id)
        if not settings.enabled:
            raise SettingsError('LLM access is not enabled for this organization')
        check_limits(settings.policy, pool_tokens, slot_tokens, total_tokens)
        bad = [m for m in models if m not in settings.models]
        if not models or bad:
            raise SettingsError(f'models must be chosen from {settings.models}')
        existing = self.store.get_activity_by_resource_link(resource_link_id)
        if existing and existing['organization_id'] != organization_id:
            raise SettingsError('this LTI link belongs to another organization')
        # A timetable edit must not change the rate of an existing allowance.
        minutes = (existing or {}).get('slot_minutes') or settings.slot_minutes
        if requested_interval is not None:
            if requested_interval != settings.slot_minutes:
                raise SettingsError('The organization interval changed. Reload the activity and check it again.')
            minutes = requested_interval
        schedule = sched.validate(schedule, minutes)
        saved_schedule = {**schedule, 'slot_minutes': minutes}
        committed = pool_tokens or 0
        if existing and total_tokens and not pool_tokens:
            committed = total_tokens * len(self.store.list_keys(activity_id=existing['id']))
        self._check_allocation(settings, organization_id, owner_email, committed,
                               exclude_activity=existing['id'] if existing else None)
        client = self.client_for(organization_id)
        fields = dict(models=models, schedule=saved_schedule, pool_tokens=pool_tokens, slot_tokens=slot_tokens,
                      total_tokens=total_tokens, owner_email=owner_email, owner_name=owner_name,
                      context_id=context_id, context_title=context_title, activity_name=activity_name)
        if existing is None:
            team_id = client.create_team(f'lamb-{organization_id}-{resource_link_id}-{secrets.token_hex(3)}', models,
                                         tokens_to_units(pool_tokens),
                                         {'lamb_org': organization_id, 'lamb_resource_link': resource_link_id})
            try:
                activity_id = self.store.create_activity(resource_link_id=resource_link_id, organization_id=organization_id,
                                                         proxy_team_id=team_id, **fields)
            except Exception:
                client.delete_team(team_id)
                raise
        else:
            activity_id = existing['id']
            client.update_team(existing['proxy_team_id'], models=models, max_budget=tokens_to_units(pool_tokens))
            interval_changed = slot_tokens and existing.get('slot_minutes') != minutes
            changed = bool(interval_changed or (existing['slot_tokens'], existing['total_tokens'], existing['models'])
                           != (slot_tokens, total_tokens, models))
            self.store.update_activity(activity_id, sync_key_policy=changed,
                                       repair_controls=existing.get('invalid_controls', False), **fields)
            if changed or existing['schedule'] != schedule or self.store.pending_policies(activity_id):
                self.apply_now(activity_id)
        return activity_id, self.warnings(activity_id)

    def warnings(self, activity_id):
        a = self.store.get_activity(activity_id)
        keys = self.store.list_keys(activity_id=activity_id)
        w = pool_sizing_warning(a['pool_tokens'], a['slot_tokens'], len(keys))
        warnings = [w] if w else []
        if a.get('invalid_controls'):
            warnings.append('Check the timetable and models. LAMB cannot read the saved settings. '
                            'The activity owner must choose the models, hours and time zone again. '
                            'The new timetable replaces Open now. A manual closure stays in force. '
                            'Existing keys may still work until the gateway confirms closure.')
        if any(is_revoking(k) for k in keys):
            warnings.append('Revocation pending. The gateway may still accept the affected key. '
                            'The worker will retry. Reopen this activity to check.')
        pending = len(self.store.pending_policies(activity_id))
        if pending:
            warnings.append(f'Saved in LAMB. Waiting for the gateway to apply the model or limit change '
                            f'to {pending} student key(s). The worker will retry. Check again before class.')
        if (a['owner_email'] or '').lower().endswith('@lamb-lti.local'):
            warnings.append(EMAIL_WARNING)
        return warnings

    def set_override(self, activity_id, override, now=None):
        if override not in sched.OVERRIDES:
            raise SettingsError(f'override must be one of {sched.OVERRIDES}')
        self.store.update_activity(activity_id, override=override)
        return self.apply_now(activity_id, now=now)

    def apply_now(self, activity_id, key_ids=None, now=None):
        """Tell the proxy at once what a teacher's action means for the activity's keys, instead of
        waiting for the worker's next cycle. A key the proxy refuses is recorded and left to the
        worker, which retries it. Returns {'opened': n, 'closed': n, 'errors': n}."""
        out = {'opened': 0, 'closed': 0, 'errors': 0}
        a = self.store.get_activity(activity_id)
        if a is None:
            return out
        now = now or datetime.now(timezone.utc)
        client_for = cache(self.client_for)
        prior, carried = {}, {}
        if a.get('invalid_controls'):
            a['status'] = 'unavailable'
        if a['status'] == 'active':
            if a['total_tokens']:
                prior = prior_spend(self.store, self.ledger, activity_id)
            if a['slot_tokens'] and not a.get('slot_minutes'):
                a['slot_minutes'] = self.settings_for(a['organization_id']).slot_minutes
            carried = prior_in_slot(self.store, self.ledger, a, now)
        for k in self.store.list_keys(activity_id=activity_id):
            if is_revoking(k) or (key_ids is not None and k['id'] not in key_ids):
                continue
            reconcile_key(self.store, client_for, a, k, None, now, out, prior.get(k['lms_user_id']),
                          carried.get(k['lms_user_id']), immediate=True)
        return out

    # ── keys ───────────────────────────────────────────────────────────
    def issue_key(self, activity_id, lms_user_id, user_email=None, user_name=None, notice_version=None, now=None):
        """Show the secret once. Only its prefix and the proxy's identifier are persisted."""
        return self._issue(activity_id, lms_user_id, user_email, user_name, notice_version, now, replace=False)

    def rotate_key(self, activity_id, lms_user_id, user_email=None, user_name=None, notice_version=None, now=None,
                   *, expected_key_id=None):
        # Wait for any opening before freezing the old balance. The swap
        # still checks the exact key and instructor status in its transaction.
        current = self.store.get_current_key(activity_id, lms_user_id)
        key_id = current['id'] if current else 0
        with self.store.key_sync(key_id) if current else nullcontext():
            return self._issue(activity_id, lms_user_id, user_email, user_name, notice_version, now,
                               replace=True, expected_key_id=key_id if expected_key_id is None else expected_key_id)

    def _issue(self, activity_id, lms_user_id, user_email, user_name, notice_version, now, *, replace,
               expected_key_id=None):
        a = self.store.get_activity(activity_id)
        if a is None or a['status'] != 'active':
            raise SettingsError('this activity is not active')
        if a.get('invalid_controls'):
            raise SettingsError('Ask your instructor to check the timetable and models before taking a key.')
        latest = self.store.get_latest_key(activity_id, lms_user_id)
        if needs_restoration(latest):
            raise SettingsError('Your instructor revoked this key. Ask them to restore access to this activity.')
        old = latest if latest and latest['status'] != 'revoked' else None
        if is_revoking(old):
            raise SettingsError('Your instructor requested removal of this key. Please wait for confirmation.')
        if old and old['status'] == 'blocked':
            raise SettingsError('Your instructor has blocked this key. Ask them to unblock it.')
        if old and not replace:
            raise KeyExists('a key was already issued; rotate it to get a new secret')
        if replace and (not old or (expected_key_id is not None and str(old['id']) != str(expected_key_id))):
            raise SettingsError('Your key has changed. Open this activity again.')
        settings = self.settings_for(a['organization_id'])
        if notice_version is not None and notice_version != settings.notice_version:
            raise SettingsError('Read and accept the notice again. The school has updated it.')
        if not settings.enabled:
            raise SettingsError('LLM access is not enabled for this organization')
        # A replacement uses the same commitment, even when the teacher has no allowance left.
        if not replace and a['total_tokens'] and not a['pool_tokens']:
            self._check_allocation(settings, a['organization_id'], a['owner_email'], a['total_tokens'])
        ref = user_ref(a['organization_id'], lms_user_id)
        expires_at = sched.expiry(a)
        now = now or datetime.now(timezone.utc)
        is_open = sched.is_open(a['schedule'], a['override'], now)
        client = self.client_for(a['organization_id'])
        remaining = a['total_tokens']
        if remaining:
            spent = prior_spend(self.store, self.ledger, activity_id).get(str(lms_user_id), 0)
            remaining -= spent
            if remaining <= 0:
                raise AllocationError('You have used the total for this activity.')
        # Prepare a fresh secret before changing the old key. Nobody can use it until delivery.
        alias = f"lamb-{a['organization_id']}-{a['resource_link_id']}/{ref}/{secrets.token_hex(3)}"
        k = client.generate_key(a['models'], ref, a['proxy_team_id'], alias,
                                {'lamb_org': a['organization_id'], 'lamb_activity': activity_id},
                                tokens_to_units(remaining), tokens_to_units(a['slot_tokens']),
                                f"{a.get('slot_minutes') or settings.slot_minutes}m", sched.duration(expires_at, now))
        frozen = False
        try:
            if not is_open:
                client.block_key(k['token'])
            if old:
                # A lost acknowledgement can mean the block took effect.
                # Force the next reconciliation to consult the teacher's
                # current controls, even after a process restart.
                self.store.start_transition(f"key:{old['id']}", 'closed')
                client.block_key(old['proxy_token'])
                frozen = True
                _freeze_balance(self.ledger, client, old)
                if remaining is not None:
                    charged = self.ledger.billed(activity_id)[old['id']]
                    remaining -= charged
                    if remaining <= 0:
                        raise AllocationError('You have used the total for this activity.')
                    if charged:
                        client.update_key(k['token'], max_budget=tokens_to_units(remaining))
            applied_slot = None
            if a['slot_tokens']:
                minutes = a.get('slot_minutes') or settings.slot_minutes
                carried = prior_in_slot(self.store, self.ledger, {**a, 'slot_minutes': minutes}, now, old)
                used = carried.get(str(lms_user_id), 0)
                if used:
                    left = max(0, a['slot_tokens'] - used)
                    if left:
                        client.update_key(k['token'], budget_limits=slot_limit(minutes, left))
                        applied_slot = slot_state(minutes, left)
                    elif is_open:
                        client.block_key(k['token'])
                        is_open = False
            key_id = self.store.create_key(
                activity_id, a['organization_id'], lms_user_id, ref, k['key'][:7], k['token'],
                user_email, user_name, expires_at, notice_version, replaces=old['id'] if old else None,
                applied='open' if is_open else 'closed', slot_state=applied_slot,
                expected_latest_id=latest['id'] if latest else 0)
        except Exception:
            try:
                client.delete_keys([k['token']])
            finally:
                if frozen:
                    # Re-read teacher controls. A concurrent block must never be undone.
                    current = self.store.get_current_key(activity_id, lms_user_id)
                    if current and current['id'] == old['id']:
                        self.store.record_applied(f"key:{old['id']}", 'closed')
                        self.apply_now(activity_id, key_ids={old['id']}, now=now)
            raise
        if old:
            discard_retired(self.store, lambda _: client, old)
        return {'key_id': key_id, 'secret': k['key'], 'prefix': k['key'][:7], 'endpoint': settings.public_url}

    def revoke_key(self, key_id, reason='instructor'):
        key = self.store.begin_revocation(key_id, reason)
        return key is None or finish_revocation(self.store, self.ledger, self.client_for, key)

    def restore_access(self, activity_id, key_id):
        """The student must still accept the notice and qualify for a new key."""
        return self.store.restore_access(activity_id, key_id)

    def block_student(self, key_id, reason='instructor', now=None):
        """Keep the key but refuse it, in the proxy at once."""
        self.store.set_key_status(key_id, 'blocked', reason)
        return self.apply_now(self.store.get_key(key_id)['activity_id'], key_ids={key_id}, now=now)

    def unblock_student(self, key_id, now=None):
        self.store.set_key_status(key_id, 'active', None)
        return self.apply_now(self.store.get_key(key_id)['activity_id'], key_ids={key_id}, now=now)
