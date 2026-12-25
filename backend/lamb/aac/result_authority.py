"""Conservative current-resource authority for immutable AAC snapshots.

An unrecognized command is not evidence of public/owner-only source data. Its
historical snapshot is withheld until a resource-specific authority is defined;
the caller gets a recovery instruction, never an automatic replay of a write.
"""

from uuid import UUID

SAFE_LOCAL = frozenset({'help', 'docs.index', 'docs.read', 'skill.list', 'skill.load'})
TEST_LISTS = frozenset({'test.cases', 'test.scenarios', 'test.runs', 'test.evaluations'})
TEST_DETAILS = frozenset({'test.case-detail', 'test.scenario-detail', 'test.run-detail'})
ASSISTANT_READS = frozenset({'assistant.get', 'assistant.export'}) | TEST_LISTS | TEST_DETAILS
KB_READS = frozenset({'kb.get', 'kb.query', 'kb.jobs', 'kb.status', 'kb.documents', 'kb.passages'})
LIBRARY_READS = frozenset({'library.get', 'library.items', 'library.item'})
ANALYSIS_READS = frozenset({'analytics.analysis-context', 'analytics.reports', 'analytics.report', 'analytics.chat-detail', 'analytics.chats'})


def _kind(key):
    for kind, commands in (('analysis', ANALYSIS_READS), ('assistant', ASSISTANT_READS), ('kb', KB_READS),
                           ('library', LIBRARY_READS)):
        if key in commands:
            return kind
    return None


def _identity(kind, value):
    """A positive integer. A Library, or a Knowledge Base inside LAMB, has a UUID."""
    text = str(value)
    if len(text) <= 19 and text.isdecimal() and 0 < int(text) <= 2**63 - 1:
        return int(text)
    if kind in ('kb', 'library'):
        try:
            return str(UUID(text))
        except ValueError:
            pass
    return None


def authority(key, args, payload, *, options=None):
    if key == 'rubric.get' and len(args) == 1:
        # The imported document can carry a different internal rubricId.
        # Only the storage ID chosen for this exact read identifies its source.
        data = payload.get('data') if payload.get('success') is True else None
        try:
            identity = str(UUID(str(args[0])))
        except ValueError:
            return None
        if isinstance(data, dict) and data.get('rubric_id') == identity == args[0]:
            return {'version': 1, 'resources': [{'kind': 'rubric', 'id': identity}]}
        return None
    if key in SAFE_LOCAL:
        return {'version': 1, 'resources': []}
    kind = _kind(key)
    if kind and args:
        identity = str(args[0])
        if key in TEST_DETAILS:
            # Detail commands start with the run or case ID. The live test
            # route authorizes the assistant and verifies that the item belongs to it.
            options = options or {}
            flag = options.get('assistant', options.get('a', '')) if key == 'test.run-detail' else ''
            identity = str(args[1] if len(args) > 1 else flag)
            data = payload.get('data')
            if isinstance(data, dict) and 'assistant_id' in data and str(data['assistant_id']) != identity:
                return None
        elif key in TEST_LISTS or key == 'analytics.chats':
            # A row's own id cannot authorize the enclosing collection.
            if not identity.isdecimal():
                return None
        elif kind in {'assistant', 'analysis'} and not identity.isdecimal():
            data = payload.get('data')
            identity = str(data.get('assistant_id' if kind == 'analysis' else 'id', '')) if isinstance(data, dict) else ''
        identity = _identity(kind, identity)
        if identity is not None:
            return {'version': 1, 'resources': [{'kind': kind, 'id': identity}]}
    return None


def _require_analysis_sources(auth, assistant_id, command, payload):
    """Check all sources in the saved result, even for a pointer into just one row."""
    import sqlite3
    from fastapi import HTTPException
    from creator_interface.analytics_router import analytics_service
    from lamb.services.activity_analysis import AnalysisStore

    denied = 'Saved analysis sources changed or cannot be verified. Request a fresh analysis read.'
    data = payload.get('data') if isinstance(payload, dict) else None
    references = []
    try:
        if command in ('analytics.report', 'analytics.reports'):
            # The list contains summaries only. Resolve immutable reports in the
            # original assistant and organization to retrieve their actual sources.
            store = AnalysisStore()
            reports = data if command == 'analytics.reports' else [data]
            if not isinstance(reports, list):
                raise PermissionError(denied)
            for summary in reports:
                report = store.get(auth, assistant_id, summary['id'])
                references.extend(report['evidence'])
        elif command == 'analytics.analysis-context':
            if data['assistant_id'] != assistant_id or not isinstance(data['conversations'], list):
                raise PermissionError(denied)
            if any(ref.get('identified') for ref in data['evidence']):
                raise PermissionError(denied)
            for chat in data['conversations']:
                references.append({'source': chat['source'], 'chat_id': chat['chat_id'],
                                   'identified': bool(chat.get('originator'))})
            if [(r['source'], r['chat_id']) for r in references] != [
                    (r['source'], r['chat_id']) for r in data['evidence']]:
                raise PermissionError(denied)
        elif command in ('analytics.chats', 'analytics.chat-detail'):
            if command == 'analytics.chat-detail':
                user = data['user']
                # Older detail pages omitted source and used a null id for activity chats.
                chats = [{'id': data['id'], 'source': data.get('source', 'activity'),
                          'user_id': user['id'], 'user_name': user.get('name'), 'user_email': user.get('email')}]
                if data.get('originator'):
                    raise PermissionError(denied)
            else:
                chats = data['chats']
            if not isinstance(chats, list):
                raise PermissionError(denied)
            for chat in chats:
                if any(chat.get(field) is not None for field in ('user_id', 'user_name', 'user_email', 'originator')):
                    raise PermissionError(denied)
                references.append({'source': chat['source'], 'chat_id': chat['id']})
        else:
            raise PermissionError(denied)
        if not analytics_service.for_auth(auth).can_read_references(assistant_id, references):
            raise PermissionError(denied)
    except (HTTPException, sqlite3.Error, KeyError, TypeError, AttributeError, ValueError):
        raise PermissionError(denied) from None


def _require_rubric(auth, resources, payload):
    """Reuse the live rubric reader on every page, including a read after an edit."""
    from lamb.auth_context import allows_organization_shares
    from lamb.evaluaitor.rubric_database import RubricDatabaseManager

    denied = 'This rubric is no longer available. Check the current rubric in Creator.'
    saved = payload.get('data') if isinstance(payload, dict) and payload.get('success') is True else None
    if not isinstance(saved, dict) or not saved.get('rubric_id'):
        raise PermissionError(denied)
    identity = saved['rubric_id']
    if resources != [{'kind': 'rubric', 'id': identity}]:
        raise PermissionError(denied)
    email = auth.user['email']
    org = auth.organization['id']
    current = RubricDatabaseManager().get_rubric_by_id(identity, email)
    if (not current or not saved.get('owner_email') or not saved.get('id')
            or saved.get('organization_id') != org or current.get('organization_id') != org
            or any(saved[field] != current.get(field) for field in ('id', 'rubric_id', 'owner_email'))):
        raise PermissionError(denied)
    if saved['owner_email'] != email and not (
            allows_organization_shares(auth) and saved.get('is_public') == 1 and current.get('is_public') == 1):
        raise PermissionError(denied)


def require_current_authority(auth, origin, *, payload=None):
    key = origin['command']
    proof = origin.get('authority')
    if not isinstance(proof, dict) or proof.get('version') != 1:
        raise PermissionError('Saved result lacks current-resource authority. Run a fresh read for current details; never repeat a write to recover a result.')
    resources = proof.get('resources')
    if not isinstance(resources, list) or len(resources) > 100:
        raise PermissionError('Saved result authority is unavailable')
    if key == 'rubric.get':
        return _require_rubric(auth, resources, payload)
    if key in SAFE_LOCAL and not resources:
        return
    expected = _kind(key)
    if expected is None or len(resources) != 1:
        raise PermissionError('Saved result requires a fresh resource-authorized read; do not repeat a write')
    for resource in resources:
        if resource.get('kind') != expected or _identity(expected, resource.get('id')) != resource.get('id'):
            raise PermissionError('Saved result authority is unavailable')
        if expected == 'analysis':
            from creator_interface.analytics_router import check_assistant_access_for_analytics
            if check_assistant_access_for_analytics(auth, resource['id']) != 'full':
                raise PermissionError('Analysis evidence requires current full analytics access')
            _require_analysis_sources(auth, resource['id'], key, payload)
            continue
        if key in TEST_DETAILS or key in TEST_LISTS:
            from lamb.teacher_access import can_inspect
            if not can_inspect(auth, resource['id']):
                raise PermissionError('Saved tests require current access to inspect this assistant')
            continue
        check = getattr(auth, f'can_access_{expected}')
        access = check(resource['id'] if expected == 'assistant' else str(resource['id']))
        if access not in {'owner', 'shared', 'org_admin'}:
            raise PermissionError('Result unavailable for your current resource permissions')
