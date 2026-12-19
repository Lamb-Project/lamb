"""Conservative current-resource authority for immutable AAC snapshots.

An unrecognized command is not evidence of public/owner-only source data. Its
historical snapshot is withheld until a resource-specific authority is defined;
the caller gets a recovery instruction, never an automatic replay of a write.
"""

SAFE_LOCAL = frozenset({'help', 'docs.index', 'docs.read', 'skill.list', 'skill.load'})
TEST_LISTS = frozenset({'test.cases', 'test.scenarios', 'test.runs', 'test.evaluations'})
TEST_DETAILS = frozenset({'test.case-detail', 'test.scenario-detail', 'test.run-detail'})
ASSISTANT_READS = frozenset({'assistant.get', 'assistant.export'}) | TEST_LISTS | TEST_DETAILS
KB_READS = frozenset({'kb.get', 'kb.query', 'kb.jobs', 'kb.status'})
ANALYSIS_READS = frozenset({'analytics.analysis-context', 'analytics.reports', 'analytics.report', 'analytics.chat-detail', 'analytics.chats'})


def authority(key, args, payload, *, options=None):
    if key in SAFE_LOCAL:
        return {'version': 1, 'resources': []}
    kind = 'analysis' if key in ANALYSIS_READS else 'assistant' if key in ASSISTANT_READS else 'kb' if key in KB_READS else None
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
        if len(identity) <= 19 and identity.isdecimal() and 0 < int(identity) <= 2**63 - 1:
            return {'version': 1, 'resources': [{'kind': kind, 'id': int(identity)}]}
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


def require_current_authority(auth, origin, *, payload=None):
    key = origin['command']
    proof = origin.get('authority')
    if not isinstance(proof, dict) or proof.get('version') != 1:
        raise PermissionError('Saved result lacks current-resource authority. Run a fresh read for current details; never repeat a write to recover a result.')
    resources = proof.get('resources')
    if not isinstance(resources, list) or len(resources) > 100:
        raise PermissionError('Saved result authority is unavailable')
    if key in SAFE_LOCAL and not resources:
        return
    expected = 'analysis' if key in ANALYSIS_READS else 'assistant' if key in ASSISTANT_READS else 'kb' if key in KB_READS else None
    if expected is None or len(resources) != 1:
        raise PermissionError('Saved result requires a fresh resource-authorized read; do not repeat a write')
    for resource in resources:
        if resource.get('kind') != expected or type(resource.get('id')) is not int or resource['id'] <= 0:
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
        access = (auth.can_access_assistant(resource['id']) if expected == 'assistant'
                  else auth.can_access_kb(str(resource['id'])))
        if access not in {'owner', 'shared', 'org_admin'}:
            raise PermissionError('Result unavailable for your current resource permissions')
