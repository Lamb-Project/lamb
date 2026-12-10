"""Validate a human-selected administrative session without starting a model turn."""
import re

from .store import Store


def context_for(actor_id, selection, store=None):
    if not isinstance(selection, dict) or set(selection) - {'mode', 'org'}:
        raise ValueError('Choose an administrative mode and an optional organization slug')
    mode, slug = selection.get('mode'), selection.get('org')
    if not isinstance(mode, str) or mode not in {'admin', 'org-admin'}:
        raise ValueError('Choose admin or org-admin mode')
    if slug is not None and (not isinstance(slug, str) or not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,80}', slug)):
        raise ValueError('Choose an organization from the administrative menu')
    menu = (store or Store()).menu(actor_id, mode, slug)
    organization = menu['organization']
    return {'mode': mode, 'org': organization['slug'] if organization else None}
