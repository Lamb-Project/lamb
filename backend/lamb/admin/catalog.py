"""The allowlisted administrative surface shared by the CLI and LEGATUS.

Paths are application-owned. Callers cannot supply a configuration path, an
endpoint, a secret field or an arbitrary JSON replacement.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from urllib.parse import urlsplit, urlunsplit


@dataclass(frozen=True)
class Field:
    label: str
    path: tuple[str, ...]
    kind: str
    default: object
    choices: tuple[str, ...] = ()
    minimum: int = 0
    maximum: int = 10**12

    def validate(self, value):
        valid = False
        if self.kind == 'boolean':
            valid = type(value) is bool
        elif self.kind == 'integer':
            valid = type(value) is int and self.minimum <= value <= self.maximum
        elif self.kind in {'text', 'choice', 'url'}:
            valid = isinstance(value, str) and len(value) <= 16000 and '\x00' not in value
            if self.kind == 'choice':
                valid = valid and value in self.choices
            elif self.kind == 'url' and valid and value:
                try:
                    url = urlsplit(value)
                    _ = url.port  # Reject malformed or out-of-range ports.
                    valid = (url.scheme in {'http', 'https'} and bool(url.hostname)
                             and url.username is None and url.password is None
                             and not url.query and not url.fragment
                             and not any(ord(c) <= 32 for c in value) and '\\' not in value)
                    if valid:
                        value = urlunsplit((url.scheme, url.netloc, url.path.rstrip('/'), '', ''))
                except ValueError:
                    valid = False
        elif self.kind == 'strings':
            valid = (isinstance(value, list) and len(value) <= 500
                     and all(isinstance(item, str) and len(item) <= 256 and '\x00' not in item
                             for item in value) and len(set(value)) == len(value))
        if not valid:
            # Never include the rejected value in an exception or log.
            raise ValueError(f'Invalid value for {self.label}')
        return deepcopy(value)

    def read(self, config):
        current = config
        for key in self.path:
            if not isinstance(current, dict):
                raise ValueError('Stored settings require correction in the human form')
            if key not in current:
                return deepcopy(self.default)
            current = current[key]
        return self.validate(current)

    def write(self, config, value):
        current = config
        for key in self.path[:-1]:
            current = current.setdefault(key, {})
            if not isinstance(current, dict):
                raise ValueError('Stored settings require correction in the human form')
        current[self.path[-1]] = deepcopy(value)

    def public(self, name):
        result = {'name': name, 'label': self.label, 'type': self.kind}
        if self.choices:
            result['choices'] = list(self.choices)
        if self.kind == 'integer':
            result.update(minimum=self.minimum, maximum=self.maximum)
        return result


@dataclass(frozen=True)
class Section:
    label: str
    bundle: str
    fields: dict[str, Field]
    form_section: str = 'general'
    system_only: bool = False
    impact: str = 'The saved organization settings will change.'


def field(label, path, kind, default, **kwargs):
    return Field(label, tuple(path.split('.')), kind, default, **kwargs)


SETUP = 'setups.default'
SECTIONS = {
    'creator-api': Section('Creator API access', 'People and access', {
        'enabled': field('Creators may issue personal API keys', 'features.api_access', 'boolean', False),
    }, impact='Controls whether creators in this organization may issue personal API keys.'),
    'moodle': Section('Moodle connector', 'LMS connections', {
        'enabled': field('Moodle connector enabled', 'moodle.enabled', 'boolean', False),
        'base_url': field('Allowed Moodle base URL', 'moodle.base_url', 'url', ''),
        'mode': field('Access mode', 'moodle.mode', 'choice', 'readonly', choices=('readonly', 'full')),
        'write_groups': field('Permitted write groups', 'moodle.write_groups', 'strings', []),
        'allow_grade_write': field('Reviewed grade writes permitted', 'moodle.allow_grade_write', 'boolean', False),
    }, 'moodle', impact='Sets the organization policy. Teacher credentials, Moodle permissions and individual write approvals still apply.'),
    'models': Section('Providers and models', 'AI and knowledge', {
        **{f'{provider}_{key}': field(f'{provider} {label}', f'{SETUP}.providers.{provider}.{key}', kind, default)
           for provider in ('openai', 'ollama')
           for key, label, kind, default in (
               ('enabled', 'enabled', 'boolean', True), ('models', 'enabled models', 'strings', []),
               ('default_model', 'default model', 'text', ''))},
        'default_provider': field('Organization default provider', f'{SETUP}.global_default_model.provider', 'choice', '', choices=('', 'openai', 'ollama')),
        'default_model': field('Organization default model', f'{SETUP}.global_default_model.model', 'text', ''),
        'small_fast_provider': field('Small fast provider', f'{SETUP}.small_fast_model.provider', 'choice', '', choices=('', 'openai', 'ollama')),
        'small_fast_model': field('Small fast model', f'{SETUP}.small_fast_model.model', 'text', ''),
    }, 'api', impact='Changes organization model availability and defaults. Existing assistants retain their saved model choice.'),
    'assistant-defaults': Section('Assistant defaults', 'AI and knowledge', {
        name: field(label, f'assistant_defaults.{name}', kind, default)
        for name, label, kind, default in (
            ('connector', 'Default connector', 'text', ''), ('llm', 'Default model', 'text', ''),
            ('system_prompt', 'Default system prompt', 'text', ''),
            ('prompt_template', 'Default prompt template', 'text', ''),
            ('rag_processor', 'Retrieval processor', 'text', 'no_rag'),
            ('rag_top_k', 'Retrieval passage count', 'integer', 5))
    }, 'defaults', impact='Fills new assistant forms. Existing assistants keep their saved settings.'),
    'agent': Section('LEGATUS configuration', 'LEGATUS', {
        'provider': field('Agent provider', f'{SETUP}.aac.provider', 'choice', '', choices=('', 'openai', 'ollama')),
        'model': field('Agent model', f'{SETUP}.aac.model', 'text', ''),
        'utility_provider': field('Translation utility provider', f'{SETUP}.aac.utility_provider', 'choice', '', choices=('', 'openai', 'ollama')),
        'utility_model': field('Translation utility model', f'{SETUP}.aac.utility_model', 'text', ''),
        'pack_line': field('Stored knowledge pack line', f'{SETUP}.aac.pack_line', 'choice', None, choices=('stable', 'legacy-1', 'legacy-2', 'rc', 'beta')),
        'pack_dev_mode': field('Development mode', f'{SETUP}.aac.pack_dev_mode', 'boolean', False),
    }, impact='Changes agent configuration. Administrative human approval cannot be disabled.'),
    'organization-limits': Section('Declared organization limits', 'Organizations', {
        name: field(label, f'limits.usage.{name}', 'integer', default)
        for name, label, default in (
            ('tokens_per_month', 'Declared tokens per month', 1000000),
            ('max_assistants', 'Declared assistant limit', 100),
            ('max_assistants_per_user', 'Declared assistants per user', 10),
            ('storage_gb', 'Declared storage allowance (GB)', 10))
    }, system_only=True, impact='Changes declared configuration. This does not establish that every resource limit is enforced.'),
    'organization-features': Section('Organization features', 'Organizations', {
        name: field(label, f'features.{name}', 'boolean', True)
        for name, label in (('rag_enabled', 'Retrieval enabled'), ('lti_publishing', 'LTI publishing enabled'))
    }, system_only=True),
}

# These operations have existing, authorized human surfaces. Sensitive values
# never enter this command catalog, a command argument or an agent response.
FORMS = {
    'providers': ('Provider credentials and endpoints', 'AI and knowledge', 'settings', 'api', False),
    'knowledge': ('Knowledge service and embedding credentials', 'AI and knowledge', 'settings', 'kb', False),
    'assistant-defaults': ('Advanced assistant defaults', 'AI and knowledge', 'settings', 'defaults', False),
    'legatus': ('Complete LEGATUS configuration', 'LEGATUS', 'settings', 'api', False),
    'enrollment': ('Signup and creator codes', 'People and access', 'settings', 'general', False),
    'people': ('Members, passwords and sharing permissions', 'People and access', 'users', '', False),
    'assistants': ('Assistant access and sharing', 'Teaching', 'assistants', '', False),
    'activities': ('LMS activities and ownership', 'Teaching', 'lti-activities', '', False),
    'student-access': ('Student LLM access', 'Teaching', 'settings', 'token-dealer', False),
    'lms-access': ('Allowed LMS installations', 'LMS connections', 'settings', 'general', False),
    'creator-launch': ('LTI Creator credentials', 'LMS connections', 'settings', 'lti-creator', False),
    'organizations': ('Organization lifecycle, migration and export', 'Organizations', 'organizations', '', True),
    'system-roles': ('System and organization administrator roles', 'People', 'users', '', True),
    'lti-platforms': ('Global LTI credentials and platform registrations', 'LMS connections', 'lti-settings', '', True),
    'costs': ('Assistant costs and quotas', 'Usage', 'cost-management', '', True),
}


def section_for(name, installation_authority):
    section = SECTIONS.get(name)
    if section is None:
        raise ValueError('Unknown administrative settings area; use admin menu')
    if section.system_only and not installation_authority:
        raise PermissionError('This operation requires installation administrator mode')
    return section


def project(section, config):
    """Explicit projection, never a generic config sanitizer."""
    return {name: item.read(config) for name, item in section.fields.items()}


def propose_config(section_name, config, changes, installation_authority):
    section = section_for(section_name, installation_authority)
    if not isinstance(changes, dict) or not changes or set(changes) - section.fields.keys():
        raise ValueError('Use only the named nonsecret fields in admin menu; credentials require the human form')
    updated = deepcopy(config)
    before = project(section, config)
    for name, value in changes.items():
        item = section.fields[name]
        item.write(updated, item.validate(value))
    validate_section(section_name, updated)
    after = project(section, updated)
    rows = [{'field': name, 'label': item.label, 'before': before[name], 'after': after[name]}
            for name, item in section.fields.items() if before[name] != after[name]]
    if not rows:
        raise ValueError('No values changed; there is nothing to approve')
    return updated, rows


def validate_section(name, config):
    if name == 'moodle':
        from lamb.moodle.policy import MoodlePolicy
        policy = MoodlePolicy.from_config(config)
        if policy.mode == 'readonly' and (policy.write_groups or policy.allow_grade_write):
            raise ValueError('Disable write permissions when selecting read-only Moodle access')
    elif name == 'agent':
        from lamb.aac.preferences import validate_settings
        from lamb.aac.pack_loader import load_pack
        setup = config['setups']['default']
        checked = validate_settings(setup['aac'], setup.get('providers', {}))
        load_pack(checked)
    elif name == 'models':
        setup = config['setups']['default']
        providers = setup.get('providers', {})
        for provider in ('openai', 'ollama'):
            entry = providers.get(provider, {})
            if entry.get('default_model') and entry['default_model'] not in entry.get('models', []):
                raise ValueError('Each provider default must be included in its enabled models')
        for key in ('global_default_model', 'small_fast_model'):
            model = setup.get(key, {})
            provider, selected = model.get('provider', ''), model.get('model', '')
            if bool(provider) != bool(selected):
                raise ValueError('Choose both a provider and a model, or clear both')
            if provider and (providers.get(provider, {}).get('enabled') is False
                             or selected not in providers.get(provider, {}).get('models', [])):
                raise ValueError('Choose a model enabled in this organization')
