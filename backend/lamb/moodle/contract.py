"""Generate the Moodle shell vocabulary from the installed library's Click map.

Only metadata and parameter parsing are reused. Never invoke CLI callbacks: they
load workstation profiles and render terminal output. Execution uses services.
"""
from dataclasses import dataclass
from functools import lru_cache
import shlex

import click
from moodle_cli.cli.readonly import READONLY_COMMANDS, _full_groups
from moodle_cli.glossary import help_for_command

# Local keyring/profile inspection has no meaning inside a Creator session.
EXCLUDED_GROUPS = frozenset({'auth'})
CURATED_WRITES = frozenset({'forum.post', 'forum.reply', 'assign.grade'})


@dataclass(frozen=True)
class CommandSpec:
    key: str
    description: str
    policy: str
    parser: click.Command

    def parse(self, arguments):
        try:
            # Parsing is deliberately separate from invoke(). No CLI context/client.
            with self.parser.make_context(self.key, list(arguments)) as context:
                values = dict(context.params)
                if self.key in {'forum.reply','forum.posts'}:
                    for key in ('forum_id','discussion_id','discussion_page'):
                        if values.get(key) is None:
                            values.pop(key,None)
                    if 'discussion_page' in values and 'forum_id' not in values:
                        raise ValueError('Specify --forum-id together with --discussion-page')
                return values
        except click.ClickException as exc:
            raise ValueError(exc.format_message() + self.quote_hint(arguments)) from None
        except click.exceptions.Exit:
            raise ValueError('Use the Moodle command reference for help') from None

    def quote_hint(self, arguments):
        """JAP round 4, DEMO run n: 'moodle course search Rooftop Apiculture 204' got 'Got unexpected
        extra arguments' and LEGATUS passed it on to the professor. Show the quoted command."""
        takes_value = {}
        for param in self.parser.params:
            if isinstance(param, click.Option):
                for name in [*param.opts, *param.secondary_opts]:
                    takes_value[name] = not (param.is_flag or param.count)
        positional, options, tokens, i = [], [], list(arguments), 0
        while i < len(tokens):
            token = tokens[i]
            name = token.split('=', 1)[0]
            if name in takes_value:
                options.append(token)
                if takes_value[name] and '=' not in token and i + 1 < len(tokens):
                    i += 1
                    options.append(tokens[i])
            else:
                positional.append(token)
            i += 1
        expected = sum(isinstance(param, click.Argument) for param in self.parser.params)
        if expected < 1 or len(positional) <= expected:
            return ''
        value = ' '.join(positional[expected - 1:])
        command = ' '.join(['moodle', *self.key.split('.'), *map(shlex.quote, positional[:expected - 1]),
                            f'"{value}"', *map(shlex.quote, options)])
        return (f'. If "{value}" is one value, such as a name with spaces, put it in quotes: {command}.'
                ' Do not ask the user to spell a name again.')

    def reference(self):
        with click.Context(self.parser, info_name='moodle ' + self.key.replace('.', ' ')) as ctx:
            return self.parser.get_help(ctx) + '\nPolicy: ' + self.policy


# LAMB reads built on reviewed standard web services, beyond the installed moodle-cli catalogue.
LAMB_READS = frozenset({'course.inventory', 'assign.statement'})


@lru_cache(maxsize=1)
def command_specs():
    groups = _full_groups()
    keys = {f'{group}.{name}' for group, names in READONLY_COMMANDS.items()
            if group not in EXCLUDED_GROUPS for name in names} | CURATED_WRITES
    result = {}
    for key in sorted(keys):
        group, name = key.split('.')
        try:
            source = groups[group].commands[name]
        except KeyError:
            raise RuntimeError(f'Installed Moodle command map drift: {key}') from None
        # Fail closed if a future library revision adds parsing callbacks: they
        # could perform I/O even without invoking the command callback itself.
        if any(parameter.callback for parameter in source.params):
            raise RuntimeError(f'Moodle parameter callback requires review: {key}')
        parser = click.Command(name, params=list(source.params), help=source.help,
                               add_help_option=False, context_settings={'allow_extra_args': False})
        # The pinned library labels this SUBWIKI_ID and sends subwikiid,
        # but Moodle's documented endpoint takes wikiid. Keep the command
        # vocabulary while explicitly correcting its argument and service.
        if key == 'wiki.pages':
            parser = click.Command(name, params=[click.Argument(['wiki_id'], type=click.IntRange(min=1))],
                                   help='List pages in a wiki activity (WIKI_ID from course contents).', add_help_option=False)
        if key in {'forum.reply','forum.posts'}:
            parser.params.extend([
                click.Option(['--forum-id'], type=click.IntRange(min=1),
                             help='Choose the forum in the verified course for the live discussion check.'),
                click.Option(['--discussion-page'],type=click.IntRange(min=0,max=9999),
                             help='Optional zero-based page in activity order, as shown by Moodle news.'),
            ])
            if key=='forum.reply':
                parser.params.append(click.Option(['--discussion-id'],type=click.IntRange(min=1),
                    help='Verify this exact discussion for a nested reply when its posts have not been read here.'))
        if key == 'assign.grade':
            parser.params.append(click.Option(['--rationale'], required=True, help='Reason for the proposed grade, recorded with the approved action.'))
        # Same canonical field guidance as upstream --help; model results carry it too.
        notes = help_for_command(key)
        parser.epilog = 'Field meanings and limitations:\n\n' + notes if notes else None
        result[key] = CommandSpec(key, parser.help or '', 'ask' if key in CURATED_WRITES else 'auto', parser)
    # LAMB read over the same core_course_get_contents: one row per module with section,
    # parent section and files, for tasks over many activities and resources (#521).
    inventory = click.Command('inventory', params=[click.Argument(['course_id'], type=click.IntRange(min=1)),
        click.Option(['--modname'], default=None, help='Only modules of this type, e.g. resource, assign, forum, page.'),
        click.Option(['--mimetype'], default=None, help='Only modules with a file of this MIME type, e.g. application/pdf.')],
        help='List every course module with its section, parent section and files.', add_help_option=False)
    result['course.inventory'] = CommandSpec('course.inventory', inventory.help, 'auto', inventory)
    statement = click.Command('statement', params=[click.Argument(['assign_id'], type=click.IntRange(min=1))],
        help=('Read one assignment description and activity instructions available to the teacher in the selected '
              'course. Use the assignment ID from assign list. Files and link targets are omitted. '
              'Show both fields and any gaps to the teacher for confirmation.'), add_help_option=False)
    result['assign.statement'] = CommandSpec('assign.statement', statement.help, 'auto', statement)
    return result


@lru_cache(maxsize=1)
def cache_specs():
    sections = click.Choice(['course', 'forums', 'assignments', 'enrolment', 'calendar'])
    result = {}
    for key, desc in (('sync', 'Refresh the private course cache'),
                      ('cache.show', 'Read a private cache section with its sync time')):
        parser = click.Command(key.split('.')[-1], params=[
            click.Argument(['course_id'], type=click.IntRange(min=1)),
            click.Option(['--section'], required=key == 'cache.show', type=sections),
        ], help=desc, add_help_option=False)
        result[key] = CommandSpec(key, desc, 'auto', parser)
    return result


def shell_specs():
    """The same Click metadata drives discovery and parsing. Filter by live access before displaying it."""
    from .document_contract import document_specs
    from .task_contract import task_specs
    return {**command_specs(), **task_specs(), **document_specs(), **cache_specs()}


def help_spec(tokens):
    """Recognize only a command path followed by help. Values after -- still belong to the parser."""
    if len(tokens) not in (3, 4) or tokens[0] != 'moodle' or tokens[-1] not in ('--help', '-h'):
        return None
    path = tokens[1:-1]
    if path == ['forum', 'activity']:
        return shell_specs()['news']
    key = '.'.join(path)
    if path != key.split('.'):
        return None
    return shell_specs().get(key)


def prepare_moodle(command):
    """Strict CLI tokenization and typed parameters without executing anything."""
    tokens = shlex.split(command)
    from .task_contract import parse_task
    task = parse_task(tokens)
    if task is not None:
        return task
    from .document_contract import parse_document
    document = parse_document(tokens)
    if document is not None:
        return document
    if tokens[:2] == ['moodle', 'sync']:
        spec = cache_specs()['sync']
        return spec, spec.parse(tokens[2:])
    if tokens[:3] == ['moodle', 'cache', 'show']:
        spec = cache_specs()['cache.show']
        return spec, spec.parse(tokens[3:])
    if len(tokens) < 3 or tokens[0] != 'moodle':
        raise ValueError('Use moodle GROUP COMMAND; consult the Moodle command reference')
    key = '.'.join(tokens[1:3])
    spec = command_specs().get(key)
    if spec is None:
        raise ValueError(f'Unknown or unavailable Moodle command: {key}')
    return spec, spec.parse(tokens[3:])


def command_reference(*, enabled=False, connected=False, write_groups=(), allow_grade_write=False):
    if not (enabled and connected):
        return ''
    selected = []
    for key, spec in command_specs().items():
        if spec.policy == 'ask':
            if key.startswith('forum.') and 'forum' not in write_groups:
                continue
            if key == 'assign.grade' and not allow_grade_write:
                continue
        selected.append(spec.reference())
    return '# Moodle command reference\n\n' + '\n\n'.join(selected)
