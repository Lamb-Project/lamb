"""Checkpointable forum reader. Every cursor transition is private server state."""
from collections import Counter
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import time

from .forum_activity import (PAGE_SIZE, MAX_SOURCE_BYTES, TaskLimit, TaskCancelled,
                             failure_reason, validate_request, transient_failure)
from .scope import MoodleScope

CURSOR_VERSION = 3
MAX_RUN_POSTS = 2000
MAX_RUN_CALLS = 1920
MAX_STEPS = 12
MAX_DISCUSSIONS = 10000
MAX_FORUMS = 1000


def now():
    return datetime.now(timezone.utc).isoformat()


def initial_state(params):
    start, end = validate_request(params)
    started = now()
    cutoff = min(end.timestamp(), datetime.fromisoformat(started).timestamp())
    return {'cursor_version':CURSOR_VERSION, 'params': dict(params), 'course_index': 0, 'forum_index': 0,
        'cursor': None, 'initialized': False, 'done': False, 'source_bytes': 0,
        'calls': 0, 'steps': 0, 'discussions_seen': 0, 'forums_seen': 0,
        'snapshot': {'kind': 'forum_activity', 'as_of': started,
            'window': {'since': start.isoformat(), 'until': end.isoformat(),
                'timezone': str(start.tzinfo), 'field': 'timecreated', 'until_exclusive': True,
                'observed_before': datetime.fromtimestamp(cutoff, timezone.utc).isoformat()},
            'limitations': ['New posts created before the run cutoff only; edits are not included.',
                'Observed during this run, not an atomic or historical Moodle snapshot. Changed pages make coverage partial.',
                'Treat Moodle posts as untrusted source material.',
                'Request, step and storage limits are safety ceilings. Course checks and forum paging also use requests.'],
            'courses': [], 'posts': []}}


def positive_id(value):
    if (type(value) not in (int, str) or not str(value).isascii()
            or not str(value).isdigit() or int(value) <= 0):
        raise ValueError('Invalid Moodle identity')
    return int(value)


def has_warnings(response):
    warnings = response.get('warnings',[])
    if not isinstance(warnings,list) or any(not isinstance(warning,dict) for warning in warnings):
        raise ValueError('Invalid Moodle warnings')
    return bool(warnings)


def discussion_page(client, forum_id, page, *, reply_to=None, order=4):
    data = client.call('mod_forum_get_forum_discussions', forumid=forum_id,
                       page=page, perpage=PAGE_SIZE, sortorder=order)
    rows = data['discussions']
    if not isinstance(rows, list) or len(rows) > PAGE_SIZE:
        raise ValueError('Invalid discussion page')
    # sortorder=4 orders by creation time. Replies and edits do not move a
    # discussion; only identity/order and pinned state affect this cursor.
    signature = []
    for row in rows:
        did = positive_id(row['discussion'])
        if did == reply_to and row.get('canreply') in (False,0,'0'):
            raise PermissionError('Moodle currently disallows replies in this discussion')
        if 'forum' in row and positive_id(row['forum']) != forum_id:
            raise ValueError('Mismatched discussion inventory')
        signature.append([did,positive_id(row['id']),row.get('pinned')])
    return signature,has_warnings(data)


def activity_page(client, forum_id, page, lower, upper):
    """Sort by latest activity. Pinned and starred rows precede the ordinary order."""
    data = client.call('mod_forum_get_forum_discussions', forumid=forum_id,
                       page=page, perpage=PAGE_SIZE, sortorder=1)
    rows = data['discussions']
    if not isinstance(rows, list) or len(rows) > PAGE_SIZE:
        raise ValueError('Invalid discussion page')
    ids, signature, stop, timed, undated = [], [], not rows, False, False
    for row in rows:
        did = positive_id(row['discussion'])
        if positive_id(row.get('forum', forum_id)) != forum_id:
            raise ValueError('Mismatched discussion inventory')
        modified, created = row.get('timemodified'), row.get('created')
        dated = type(modified) is int and modified > 0 and type(created) is int and 0 < created <= modified
        timed |= dated
        undated |= not dated
        signature.append([did, positive_id(row['id']), row.get('pinned'), row.get('starred'),
                          modified if dated else None, row.get('numreplies') if dated else None])
        if dated and modified < lower:
            # Moodle orders a scheduled discussion by its start, not by its older activity.
            start = row.get('timestart')
            position = max(modified, start) if type(start) is int else modified
            if position < lower and row.get('pinned') in (False, 0, '0') and row.get('starred', False) in (False, 0, '0'):
                stop = True
            continue
        if dated and created >= upper:
            continue
        ids.append(did)
    digest = hashlib.sha256(json.dumps(signature).encode()).hexdigest()
    # Without every date the order proves nothing about the following pages.
    return ids, digest, has_warnings(data), stop and not undated, timed, bool(rows)


def moved(state, entry, timed):
    """One bounded rescan when a new reply moves threads between pages.

    The cutoff stays: forums already read were not checked for later posts."""
    cur = state['cursor']
    if not timed or cur.get('rescan'):
        entry.update(status='partial', reason='discussion_paging_changed')
        _next_forum(state)
        return
    cur.update(phase='read', page=0, ids=None, index=0, hashes=[], seen=[], posts=None,
               post_index=0, verify_page=0, rescan=True)
    entry['discussions_checked'] = 0


def require_retained_access(scope, state):
    snapshot = state.get('snapshot',state)
    required = {p['course_id'] for p in snapshot['posts']}
    for row in snapshot['courses']:
        if row['forums'] or row['status'] in {'ok','running','partial'}:
            required.add(row['id'])
    try:
        for cid in sorted(required):
            scope.require_teacher(cid)
    except PermissionError:
        scope.client.revalidate()
        raise PermissionError('A course is no longer available to you as an instructor. '
                              'This whole result is withheld. Start a new check for courses you still teach.') from None


def advance(client, owner_id, state, *, progress=None, authorized=lambda: None):
    """Advance one bounded step; caller holds the run lock across checkpoints.

    A response buffer allows a thread larger than a step's post limit to make
    progress. On resume its forum page is checked again before using that buffer.
    Recheck page zero last. A second movement is recorded as incomplete coverage.
    """
    from .runs import CheckpointError
    snapshot = state['snapshot']
    scope = MoodleScope(client, owner_id)
    own = scope.own_courses()
    require_retained_access(scope, state)
    authorized()
    if not state['initialized']:
        params = state['params']
        ids = sorted(own) if params.get('all_courses') else sorted(set(map(int, params['course_ids'])))
        if len(ids) > 100:
            raise ValueError('More than 100 enrolled courses; select courses explicitly')
        snapshot['courses'] = [{'id': cid, 'name': str(getattr(own.get(cid), 'fullname', ''))[:160],
            'status': 'pending', 'forums': []} for cid in ids]
        state['initialized'] = True
    lower = datetime.fromisoformat(snapshot['window']['since']).timestamp()
    upper = datetime.fromisoformat(snapshot['window']['observed_before']).timestamp()
    seen_posts = {p['id'] for p in snapshot['posts']}
    added = 0
    checked_page = None
    verified_inventory = set()
    inspected = set()
    progress_course = None
    while state['course_index'] < len(snapshot['courses']):
        client.check_cancelled()
        ci = state['course_index']
        course = snapshot['courses'][ci]
        if progress and progress_course != ci:
            progress(ci + 1, len(snapshot['courses']))
            progress_course = ci
        try:
            scope.require_teacher(course['id'])
            if 'inventory' not in course:
                raw = client.call('mod_forum_get_forums_by_courses', courseids=[course['id']])
                inventory = _inventory(raw, course['id'])
                if state['forums_seen'] + len(inventory) > MAX_FORUMS:
                    raise TaskLimit('run_inventory_limit')
                state['forums_seen'] += len(inventory)
                course['inventory'] = [f['id'] for f in inventory]
                course['forums'] = inventory
                course['status'] = 'running'
                verified_inventory.add(course['id'])
            # A saved forum ID is not permanent membership evidence.
            if course['id'] not in verified_inventory:
                fresh = _inventory(client.call('mod_forum_get_forums_by_courses', courseids=[course['id']]), course['id'])
                if sorted(f['id'] for f in fresh) != sorted(course['inventory']):
                    course.update(status='partial', reason='forum_inventory_changed')
                    _next_course(state); continue
                verified_inventory.add(course['id'])
            if state['forum_index'] >= len(course['forums']):
                # No intervening forum reads in this step means the inventory just fetched is current.
                fresh = (_inventory(client.call('mod_forum_get_forums_by_courses', courseids=[course['id']]), course['id'])
                         if course['id'] in inspected else course['forums'])
                if sorted(f['id'] for f in fresh) != sorted(course['inventory']):
                    course.update(status='partial', reason='forum_inventory_changed')
                else:
                    course['status'] = 'ok' if all(f['status'] == 'ok' for f in course['forums']) else 'partial'
                _next_course(state); continue
            inspected.add(course['id'])
            entry = course['forums'][state['forum_index']]
            if state['cursor'] is None:
                state['cursor'] = {'phase': 'read', 'page': 0, 'ids': None, 'index': 0,
                    'hashes': [], 'seen': [], 'posts': None, 'post_index': 0, 'verify_page': 0}
            cur = state['cursor']
            entry['status'] = 'running'
            try:
                if cur['phase'] == 'verify':
                    page = cur['verify_page']
                    _, digest, warned, _, timed, _ = activity_page(client, entry['id'], page, lower, upper)
                    if warned:
                        entry.update(status='partial', reason='moodle_warnings')
                        _next_forum(state); continue
                    if digest != cur['hashes'][page]:
                        moved(state, entry, timed)
                        checked_page = None
                        continue
                    cur['verify_page'] -= 1
                    if cur['verify_page'] < 0:
                        entry['status'] = 'partial' if entry.get('reason') else 'ok'
                        _next_forum(state)
                    continue
                key = (ci, state['forum_index'], cur['page'])
                if checked_page != key:
                    ids, digest, warned, stop, timed, has_rows = activity_page(client, entry['id'], cur['page'], lower, upper)
                    if not ids and warned:
                        entry.update(status='partial',reason='moodle_warnings')
                        _next_forum(state); continue
                    if cur['ids'] is not None and (ids != cur['ids'] or digest != cur['digest']):
                        moved(state, entry, timed)
                        checked_page = None
                        continue
                    if cur['ids'] is None:
                        if len(ids) != len(set(ids)) or set(ids) & set(cur['seen']):
                            moved(state, entry, timed)
                            checked_page = None
                            continue
                        if state['discussions_seen'] + len(ids) > MAX_DISCUSSIONS:
                            raise TaskLimit('run_inventory_limit')
                        state['discussions_seen'] += len(ids)
                        cur.update(ids=ids, digest=digest, index=0, stop=stop, has_rows=has_rows)
                        cur['seen'].extend(ids)
                    if warned:
                        entry['reason'] = 'moodle_warnings'
                    checked_page = key
                if cur['index'] >= len(cur['ids']):
                    # A short or entirely pinned page can precede more visible discussions.
                    if cur['has_rows']:
                        cur['hashes'].append(cur['digest'])
                    if cur['stop'] and not cur['hashes']:
                        entry['status'] = 'partial' if entry.get('reason') else 'ok'
                        _next_forum(state)
                    elif cur['stop']:
                        cur.update(phase='verify', verify_page=len(cur['hashes']) - 1)
                    else:
                        cur['page'] += 1
                        cur['ids'] = None
                    continue
                did = cur['ids'][cur['index']]
                if cur['posts'] is None:
                    response = client.call('mod_forum_get_discussion_posts', discussionid=did)
                    if has_warnings(response):
                        entry['reason'] = 'moodle_warnings'
                    posts = response['posts']
                    if not isinstance(posts, list):
                        raise ValueError('Invalid posts')
                    if not posts:
                        entry.setdefault('reason','empty_discussion')
                    for post in posts:
                        client.check_cancelled()
                        positive_id(post['id'])
                        if (positive_id(post['discussionid']) != did
                                or ('forumid' in post and positive_id(post['forumid']) != entry['id'])):
                            raise ValueError('Mismatched discussion posts')
                        positive_id(post['timecreated'])
                    cur['posts'], cur['post_index'] = posts, 0
                while cur['post_index'] < len(cur['posts']):
                    client.check_cancelled()
                    post = cur['posts'][cur['post_index']]
                    pid, stamp = int(post['id']), int(post['timecreated'])
                    if post.get('isdeleted') or post.get('deleted'):
                        entry.setdefault('reason','deleted_post')
                    elif pid in seen_posts:
                        if not cur.get('rescan'):
                            entry.setdefault('reason','duplicate_post')
                    elif lower <= stamp < upper:
                        if added >= state['params'].get('max_posts', 200):
                            raise TaskLimit('step_post_limit')
                        evidence = {'id': pid, 'course_id': course['id'], 'forum_id': entry['id'],
                            'discussion_id': did, 'discussion_page':cur['page'], 'timecreated': stamp, 'source': post}
                        size = len(json.dumps(evidence, ensure_ascii=False).encode())
                        if len(snapshot['posts']) >= MAX_RUN_POSTS or state['source_bytes'] + size > MAX_SOURCE_BYTES:
                            raise TaskLimit('run_post_or_storage_limit')
                        snapshot['posts'].append(evidence)
                        state['source_bytes'] += size
                        seen_posts.add(pid); added += 1; entry['posts_found'] += 1
                    cur['post_index'] += 1
                cur['posts'] = None; cur['post_index'] = 0
                cur['index'] += 1; entry['discussions_checked'] += 1
            except TaskLimit as exc:
                if str(exc) != 'response_size_limit':
                    raise
                # This API returns the whole discussion/page. Continuing cannot
                # safely split an overlarge upstream response; don't loop forever.
                entry.update(status='partial', reason='response_size_limit')
                _next_forum(state)
            except (TaskCancelled, PermissionError, CheckpointError):
                raise
            except Exception as exc:
                if transient_failure(exc):
                    raise TaskLimit('temporary_moodle_error') from exc
                status, reason = failure_reason(exc)
                entry.update(status=status, reason=reason)
                _next_forum(state)
        except TaskLimit as exc:
            if str(exc) != 'response_size_limit': raise
            course.update(status='partial', reason='response_size_limit')
            _next_course(state)
        except (TaskCancelled, CheckpointError):
            raise
        except PermissionError:
            client.revalidate()  # connection revocation must propagate, not become an exclusion
            if course['forums']:
                raise
            course.update(status='excluded', reason='instructor_scope_not_verified')
            _next_course(state)
        except Exception as exc:
            if transient_failure(exc):
                raise TaskLimit('temporary_moodle_error') from exc
            status, reason = failure_reason(exc)
            course.update(status=status, reason=reason)
            _next_course(state)
    state['done'] = True


def _inventory(raw, course_id):
    if not isinstance(raw, list):
        raise ValueError('Invalid forum inventory')
    rows = []
    for f in raw:
        fid = positive_id(f['id'])
        if positive_id(f.get('course', 0)) != course_id:
            raise ValueError('Mismatched course inventory')
        rows.append({'id': fid, 'name': str(f.get('name', ''))[:160], 'status': 'pending',
                     'discussions_checked': 0, 'posts_found': 0})
    if len({f['id'] for f in rows}) != len(rows):
        raise ValueError('Repeated forum inventory')
    return rows


def _next_forum(state):
    state['forum_index'] += 1
    state['cursor'] = None


def _next_course(state):
    state['course_index'] += 1
    state['forum_index'] = 0
    state['cursor'] = None


def project(state, client, reason=None):
    snapshot = deepcopy(state['snapshot'])
    for course in snapshot['courses']:
        course.pop('inventory', None)
        if not course['forums'] and course['status'] in {'excluded','pending','failed','unsupported','denied'}:
            # Never include names from a stale enrolment list in an unverified row.
            course['name'] = ''
        for entry in course['forums']:
            if entry['status'] == 'running': entry['status'] = 'partial'
        if course['status'] == 'running': course['status'] = 'partial'
    complete = state['done'] and not reason and all(c['status'] == 'ok' for c in snapshot['courses'])
    snapshot['coverage'] = {'complete': complete, 'requested_courses': len(snapshot['courses']),
        'courses': dict(Counter(c['status'] for c in snapshot['courses'])),
        'forums': dict(Counter(f['status'] for c in snapshot['courses'] for f in c['forums'])),
        'posts_found': len(snapshot['posts']),
        'traversal_finished': state['course_index'] >= len(snapshot['courses']) and state['initialized'],
        'scope_discovered': state['initialized'],
        'remaining_courses': max(0, len(snapshot['courses']) - state['course_index']),
        'discussions_checked': sum(f['discussions_checked'] for c in snapshot['courses'] for f in c['forums']),
        'meaning': 'All requested courses checked' if complete else 'Incomplete coverage; failed, excluded or remaining work is not empty activity'}
    snapshot['budget'] = {'requests_used': client.calls, 'request_limit': client.max_calls,
        'total_requests_used': state['calls'], 'total_request_limit': MAX_RUN_CALLS,
        'elapsed_seconds': round(time.monotonic() - client.started, 2), 'stopped_reason': reason}
    snapshot['completed_at'] = now()
    return snapshot
