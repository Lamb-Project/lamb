"""Deterministic administrative review: every effective difference stays visible."""
import json


def render_review(proposal, language='en'):
    from lamb.aac.approvals import plain, block
    labels = {
        'en': ('Organization', 'Before', 'After', 'Impact'),
        'es': ('Organización', 'Antes', 'Después', 'Efecto'),
        'ca': ('Organització', 'Abans', 'Després', 'Efecte'),
        'eu': ('Erakundea', 'Lehen', 'Ondoren', 'Eragina'),
    }.get(language, ('Organization', 'Before', 'After', 'Impact'))
    organization = proposal['organization']
    rows = [f'**{labels[0]}:** {plain(organization["name"])} ({plain(organization["slug"])})']
    for change in proposal['changes']:
        rows += ['', f'**{plain(change["label"])}**', labels[1] + ':',
                 block(json.dumps(change['before'], ensure_ascii=False, indent=2)), labels[2] + ':',
                 block(json.dumps(change['after'], ensure_ascii=False, indent=2))]
    rows += ['', f'**{labels[3]}:** {plain(proposal["impact"])}']
    return '\n'.join(rows)
