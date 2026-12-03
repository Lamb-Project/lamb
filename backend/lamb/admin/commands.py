"""Administrative shell grammar and safe HTTP dispatch, shared by every pack line."""
import json
import re

from .catalog import FORMS, SECTIONS

ROOT = '/creator/admin/control'
CONTRACTS = {
    'admin.menu': (0, 0, 'mode org'),
    'admin.mode': (1, 1, 'org'),
    'admin.status': (0, 0, ''),
    'admin.read': (1, 1, 'org'),
    'admin.propose': (1, 1, 'changes org'),
    'admin.form': (1, 1, 'org'),
    'admin.change': (1, 1, ''),
}
SAFE_COMPANIONS = {'help', 'docs.index', 'docs.read', 'session.rename'}


def validate_command(key, args, options):
    minimum, maximum, names = CONTRACTS[key]
    if not minimum <= len(args) <= maximum or set(options) - set(names.split()):
        raise ValueError('Use the documented administrative command arguments. Credentials and bypass flags are not accepted.')
    if 'org' in options and (not isinstance(options['org'], str)
                             or not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,80}', options['org'])):
        raise ValueError('Use the target organization slug from admin menu')
    if key == 'admin.mode' and args[0] not in {'admin', 'org-admin', 'creator'}:
        raise ValueError('Choose admin, org-admin or creator mode')
    if 'mode' in options and options['mode'] not in {'admin', 'org-admin'}:
        raise ValueError('Choose admin or org-admin mode')
    if key in {'admin.read', 'admin.propose'} and args[0] not in SECTIONS:
        raise ValueError('Unknown administrative settings area; use admin menu')
    if key == 'admin.form' and args[0] not in FORMS:
        raise ValueError('Unknown human form; use admin menu')
    if key == 'admin.change' and not re.fullmatch(r'adm_[a-f0-9]{32}', args[0]):
        raise ValueError('Use the change identifier returned by the administrative proposal')
    if key == 'admin.propose':
        try:
            changes = json.loads(options.get('changes', ''))
        except (ValueError, TypeError):
            raise ValueError('Supply --changes as an object of documented nonsecret fields') from None
        section = SECTIONS[args[0]]
        if not isinstance(changes, dict) or not changes or set(changes) - section.fields.keys():
            raise ValueError('Only documented nonsecret fields are allowed. Use admin form for credentials.')
        for name, value in changes.items():
            section.fields[name].validate(value)


def apply_mode(shell):
    """Restore the session's tool boundary after a mode change or a new turn."""
    state = shell.knowledge.get('state', {})
    original = getattr(shell, 'administrative_base_commands', None)
    if original is None:
        from lamb.aac.liteshell.shell import COMMAND_CONTRACTS
        original = set(shell.allowed_commands if shell.allowed_commands is not None else COMMAND_CONTRACTS)
        shell.administrative_base_commands = original
    if state.get('administration'):
        shell.allowed_commands = original & (set(CONTRACTS) | SAFE_COMPANIONS)
    else:
        shell.allowed_commands = set(original)


async def execute(ctx, key, args, options):
    state = ctx.knowledge.setdefault('state', {})
    saved = state.get('administration') or {}
    if key == 'admin.status' and not saved:
        return {'mode': 'creator', 'organization': None,
                'message': 'Choose an explicit administrative context with lamb admin mode before preparing changes.'}
    if key == 'admin.mode' and args[0] == 'creator':
        state.pop('administration', None)
        return {'mode': 'creator', 'message': 'Administrative context ended. No organization setting changed.'}
    params = {'mode': saved.get('mode', 'org-admin')}
    if saved.get('org'):
        params['org'] = saved['org']
    params.update({name: options[name] for name in ('mode', 'org') if name in options})
    if key == 'admin.mode':
        params = {'mode': args[0], **({'org': options['org']} if 'org' in options else {})}
    if key in {'admin.menu', 'admin.mode', 'admin.status'}:
        result = await ctx.http.get(ROOT + '/menu', params=params)
        if key == 'admin.mode':
            selected = result.get('organization')
            state['administration'] = {'mode': result['mode'], 'org': selected['slug'] if selected else None}
        if key in {'admin.mode', 'admin.status'}:
            return {name: result[name] for name in ('mode', 'organization', 'approval', 'credentials')}
        return result
    if not saved:
        raise ValueError('Choose an explicit context first: lamb admin mode admin or lamb admin mode org-admin')
    if key == 'admin.read':
        return await ctx.http.get(ROOT + '/settings/' + args[0], params=params)
    if key == 'admin.form':
        return await ctx.http.get(ROOT + '/forms/' + args[0], params=params)
    if key == 'admin.change':
        return await ctx.http.get(ROOT + '/changes/' + args[0])
    if key == 'admin.propose':
        return await ctx.http.post(ROOT + '/proposals', json={
            'section': args[0], 'changes': json.loads(options['changes']), **params})
    raise ValueError('Unsupported administrative command')


async def decide_reply(agent, proposal, approve):
    """Only called by the trusted user-confirmation controller, never a tool."""
    import asyncio
    from .store import Store
    store = Store()
    if approve:
        current = await asyncio.to_thread(store.get, agent.shell.user_id, proposal['id'])
        reviewed = ('id', 'organization', 'mode', 'section', 'changes', 'impact',
                    'created_at', 'expires_at', 'digest')
        if any(current.get(key) != proposal.get(key) for key in reviewed):
            raise ValueError('The displayed administrative review changed; prepare a new proposal')
        return await asyncio.to_thread(
            store.approve, agent.shell.user_id, proposal['id'], proposal['digest'],
            [row['field'] for row in proposal['changes']], source_session=agent.shell.session_id)
    return await asyncio.to_thread(store.reject, agent.shell.user_id, proposal['id'])
