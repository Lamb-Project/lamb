"""Build the single LEGATUS guide set. See backend/aac-packs/README.md."""
import argparse
import hashlib
import json
import re
import os
import tempfile
from pathlib import Path
from lamb.aac.pack_loader import (packs_root, docs_root, load_pack, read_pack, parse_version, about,
                                  ABOUT, WORKSPACE, SUMMARY_LIMIT)
from lamb.aac.contract import validate_skill_contracts
from lamb.aac.documentation import validate_docs, content_metadata
from lamb.aac.capability_lint import processor_catalog, validate_capability_prose


def generate_ui_glossaries(path, locale_root):
    """Build canonical key/label entries; retain separately authored domain terms."""
    keys = json.loads((path/'glossary/ui-keys.json').read_text())
    if not isinstance(keys, list) or len(keys) != len(set(keys)):
        raise ValueError('UI glossary keys must be a unique list')
    for code in ('en', 'es', 'ca', 'eu'):
        bundle = locale_root/f'{code}.json'
        if not bundle.is_file():
            raise ValueError(f'Generating glossaries requires the frontend locale bundle: {bundle}')
        source = json.loads(bundle.read_text())
        labels = {}
        for key in keys:
            value = source
            for part in key.split('.'):
                if not isinstance(value, dict) or part not in value:
                    raise ValueError(f'Missing frontend glossary key: {code}/{key}')
                value = value[part]
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f'Frontend glossary label must be text: {code}/{key}')
            labels[key] = value
        target = path/'glossary'/f'{code}.yaml'
        glossary = json.loads(target.read_text())
        glossary['ui'] = labels
        target.write_text(json.dumps(glossary, ensure_ascii=False, indent=2)+'\n')


def validate_routing(pack):
    """Reject unusable recipes at build time. Guides are checked where they exist; a command
    needs none (issue #567), and which role may run a command is LAMB's policy, not the pack's."""
    import re
    from lamb.aac.skill_loader import list_skills, _parse_skill_file
    from lamb.aac.liteshell.shell import COMMAND_CONTRACTS
    skills = {item['id'] for item in list_skills(pack.skills_dir)}
    commands = set(COMMAND_CONTRACTS)
    layers = {'creator', 'lti', 'org_admin', 'admin'}
    routing = pack.data('routing.yaml')
    if any(key.startswith('moodle.') for key in routing['DEFAULT_SKILL']):
        from lamb.moodle.contract import command_specs
        from lamb.moodle.task_contract import task_specs
        from lamb.moodle.document_contract import document_specs
        commands |= {'moodle.' + key for key in document_specs() if 'moodle.' + key in routing['DEFAULT_SKILL']}
        # Packs before 1.11.8 predate the LAMB course inventory read (#521).
        commands |= {'moodle.'+key for key in command_specs()
                     if key != 'course.inventory' or 'moodle.course.inventory' in routing['DEFAULT_SKILL']} | {'moodle.import.file'}
        # Historical immutable packs predate the task vocabulary.
        if 'moodle.news' in routing['DEFAULT_SKILL']:
            commands |= {'moodle.'+key for key in task_specs() if 'moodle.'+key in routing['DEFAULT_SKILL']}
    if pack.manifest.get('command_layers'):
        raise ValueError('A pack cannot assign commands to roles; that policy lives in lamb.aac.authorization.COMMAND_LAYERS')
    for key, layer in pack.manifest.get('skill_layers', {}).items():
        if key not in skills or layer not in layers:
            raise ValueError(f'Invalid layer assignment: skill_layers/{key}/{layer}')
    if not set(routing['BOOTSTRAP']) <= commands:
        raise ValueError('Routing bootstrap names an unknown command')
    for skill, capabilities in routing['CAPABILITIES'].items():
        if skill not in skills or not set(capabilities) <= commands:
            raise ValueError(f'Invalid workflow capabilities: {skill}')
    for command, skill in routing['DEFAULT_SKILL'].items():
        if command not in commands or command not in routing['CAPABILITIES'].get(skill, []):
            raise ValueError(f'Default workflow cannot execute command: {command}/{skill}')
    for key in ('UNGUIDED_NOTE', 'ACTIVITY_SCOPE_NOTE', 'ACTIVITY_FULL_NOTE', 'ACTIVITY_NO_SCENARIO_NOTE',
                'ACTIVITY_SELECTED_NOTE', 'ACTIVITY_DECISION_NOTE'):
        note = routing.get(key)
        if note is not None and not (isinstance(note, str) and note.strip()):
            raise ValueError(f'{key} must be a non-empty sentence')
    hints = routing.get('USER_ROUTING', {})
    for pattern in [hints.get('negative', ''), hints.get('assistant_id', ''),
                    *hints.get('read_only_constraints', []), *hints.get('facts', {}).values()]:
        re.compile(pattern)
    for rule in hints.get('rules', []):
        re.compile(rule['pattern'])
        if rule['skill'] not in skills:
            raise ValueError(f'Unknown routed workflow: {rule["skill"]}')
        for name in rule.get('all_facts', []) + rule.get('any_facts', []) + rule.get('exclude_facts', []):
            if name not in {*hints.get('facts', {}), 'linked_assistant'}:
                raise ValueError(f'Unknown routing fact: {name}')
    assignments = pack.manifest.get('skill_layers', {})
    for file in pack.skills_dir.glob('*.md'):
        meta, _ = _parse_skill_file(file)
        for included in meta.get('includes', []):
            if included not in skills:
                raise ValueError(f'Unknown included skill: {included}')
            if assignments.get(included, 'creator') not in {'creator', assignments.get(meta['id'], 'creator')}:
                raise ValueError(f'Skill include crosses role layers: {meta["id"]}/{included}')


def validate_question_bank(path):
    bank = json.loads(path.read_text())
    # pack_version names the release the bank was last evaluated on; that pack may be retired since.
    if bank['version'] != 'qa-1.1' or not isinstance(bank.get('pack_version'), str):
        raise ValueError('Question bank must identify the tested pack release')
    if set(bank['locales']) != {'en', 'es', 'ca', 'eu'} or not bank.get('evaluator_model'):
        raise ValueError('Question bank requires four locales and one fixed evaluator')
    expected_roles = {(kind, administration) for kind in ('creator', 'lti_creator') for administration in ('none', 'org_admin', 'admin')}
    if {(r['creator_kind'], r['administration']) for r in bank['roles']} != expected_roles:
        raise ValueError('Question bank role matrix is incomplete')
    anchors = {anchor for topic in json.loads((docs_root()/'manifest.json').read_text())['topics'].values() for anchor in topic['anchors']}
    ids = set()
    for case in bank['cases']:
        if case['id'] in ids or not case['criteria'] or set(case['prompts']) != set(bank['locales']):
            raise ValueError(f'Incomplete question bank case: {case["id"]}')
        ids.add(case['id'])
        if case.get('expected_anchor') and case['expected_anchor'] not in anchors:
            raise ValueError(f'Unknown question bank anchor: {case["expected_anchor"]}')
        if 'ca' not in case.get('zero_translate_locales', []):
            raise ValueError('Catalan acceptance must forbid translate calls')
    if not bank['human_review'].get('acceptance_requires_review'):
        raise ValueError('Model grades cannot substitute for human acceptance')
    return len(bank['cases']) * len(bank['roles']) * len(bank['locales'])


def check_references(pack):
    import re
    metadata=json.loads((docs_root()/'manifest.json').read_text())
    for file in pack.skills_dir.glob('*.md'):
        for topic, anchor in re.findall(r'lamb docs read ([a-z][a-z0-9-]*) --section ["\']?([a-z][a-z0-9-]*)',file.read_text()):
            if topic not in metadata['topics'] or anchor not in metadata['topics'][topic]['anchors']:
                raise ValueError(f'Unknown documentation anchor: {file.name}: {topic}/{anchor}')
    for code in ('en','es','ca','eu'):
        glossary=pack.data(f'glossary/{code}.yaml')
        if glossary.get('language')!=code or len(glossary.get('terms',[]))<12 or not glossary.get('ui'):
            raise ValueError(f'Incomplete locale glossary: {code}')
        forms=[f.casefold() for term in glossary['terms'] for f in term['forms']]
        if len(forms)!=len(set(forms)):
            raise ValueError(f'Ambiguous glossary forms: {code}')
        from lamb.aac.glossary import vocabulary
        vocabulary(glossary)
        # Build-time check only: the runtime image needs no frontend source checkout.
        bundle=packs_root().parent.parent/'frontend/svelte-app/src/lib/locales'/f'{code}.json'
        if bundle.is_file():
            ui=json.loads(bundle.read_text())
            for key,label in glossary['ui'].items():
                value=ui
                for part in key.split('.'):value=value[part]
                if value!=label:raise ValueError(f'UI glossary drift: {code}/{key}')
    validate_docs()


GUIDES = 'Guides in this version'
REQUIRED_SECTIONS = ('What this version is for', 'What changed', GUIDES)
AUDIENCE = {'creator': 'Every creator', 'lti': 'Creators who arrive from the LMS',
            'org_admin': 'Organization administrators', 'admin': 'System administrators'}


def guides_table(pack):
    """The guide list of ABOUT.md, generated from the pack so that it cannot drift from it."""
    from lamb.aac.skill_loader import list_skills
    assignments = pack.manifest.get('skill_layers', {})
    cell = lambda text: str(text).replace('|', '/').replace('\n', ' ').strip()
    rows = ['| Guide | What it helps with | For | Needs |', '|---|---|---|---|']
    for skill in sorted(list_skills(pack.skills_dir), key=lambda item: item['id']):
        rows.append(f"| `{skill['id']}` | {cell(skill['description'])} | {AUDIENCE[assignments.get(skill['id'], 'creator')]} | "
                    f"{'Moodle connected' if skill.get('requires_integration') == 'moodle' else ''} |")
    return '\n'.join(rows)


def about_sections(document):
    """{heading: body} for the second-level headings of a pack document."""
    parts = re.split(r'^## (.+)$', document, flags=re.M)
    return {parts[i].strip(): parts[i + 1].strip() for i in range(1, len(parts), 2)}


def write_guides(pack):
    """Replace the generated guide list in the workspace document."""
    file = pack.path / ABOUT
    text = file.read_text(encoding='utf-8')
    pattern = re.compile(rf'(^## {re.escape(GUIDES)}\n)(.*?)(?=^## |\Z)', flags=re.M | re.S)
    if not pattern.search(text):
        raise ValueError(f'{ABOUT} needs a "## {GUIDES}" section')
    file.write_text(pattern.sub(lambda m: m.group(1) + '\n' + guides_table(pack) + '\n\n', text).rstrip('\n') + '\n', encoding='utf-8')


def validate_about(pack):
    """Every pack tells an organization administrator what it is and what changed."""
    summary, document = about(pack)
    if not summary or len(summary) > SUMMARY_LIMIT:
        raise ValueError(f'Pack {pack.version}: {ABOUT} must start with a summary line of at most {SUMMARY_LIMIT} characters')
    sections = about_sections(document)
    for heading in REQUIRED_SECTIONS:
        if not sections.get(heading):
            raise ValueError(f'Pack {pack.version}: {ABOUT} needs a "## {heading}" section')
    if sections[GUIDES] != guides_table(pack):
        raise ValueError(f'Pack {pack.version}: the guide list in {ABOUT} is out of date; run the build with --write')


def check_installed(root=None):
    root = Path(root or packs_root()).resolve()
    if any((root / "releases").rglob("manifest.yaml")):
        raise ValueError("Only one LEGATUS guide set may be installed")
    pack = load_pack(root=root)
    validate_about(pack)
    return {"verified": [pack.version]}


def _stamp(root, version):
    """Validate before replacing the sole release marker atomically."""
    root = Path(root or packs_root()).resolve()
    path = root / WORKSPACE / "manifest.yaml"
    manifest = json.loads(path.read_text())
    manifest["version"] = version
    with tempfile.NamedTemporaryFile(dir=root, mode="w", delete=False) as handle:
        temp = Path(handle.name)
        try:
            json.dump(manifest, handle, indent=2)
            handle.write("\n")
            handle.close()
            temp.chmod(path.stat().st_mode & 0o777)
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)
    return version


def start(version, root=None):
    previous = load_pack(root=root)
    if not re.fullmatch(r"\d+\.\d+", version) or parse_version(version)[:3] <= parse_version(previous.version)[:3]:
        raise ValueError("Start a newer major.minor version")
    return _stamp(root, version + "-beta.1")


def bump(root=None):
    root = Path(root or packs_root()).resolve()
    # The author may have changed the guides before calling --bump --write.
    version = json.loads((root / WORKSPACE / "manifest.yaml").read_text())["version"]
    if parse_version(version)[3] != 0:
        raise ValueError("Start a development version first")
    return _stamp(root, version.rsplit(".", 1)[0] + "." + str(parse_version(version)[4] + 1))


def _promote_and_report(target, root=None):
    report = build(root=root)
    version = report["version"]
    stage = parse_version(version)[3]
    if target == "rc" and stage == 0:
        following = version.split("-")[0] + "-rc.1"
    elif target == "stable" and stage in (0, 1):
        following = version.split("-")[0]
    else:
        raise ValueError("Promote a development set to rc or stable, or an rc to stable")
    _stamp(root, following)
    return {**build(root=root), "promoted": following}


def promote(target, root=None):
    return _promote_and_report(target, root)["promoted"]


def content_hashes(path):
    return {str(p.relative_to(path)):hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(path.rglob('*')) if p.is_file() and str(p.relative_to(path)) not in ('manifest.yaml', ABOUT)}


def rehash(root=None):
    """Record the workspace content in its manifest and refresh its generated guide list."""
    path = Path(root or packs_root()).resolve() / WORKSPACE
    manifest = json.loads((path / 'manifest.yaml').read_text())
    manifest['hashes'] = content_hashes(path)
    (path / 'manifest.yaml').write_text(json.dumps(manifest, indent=2) + '\n')
    write_guides(read_pack(path))
    return read_pack(path)


def _validate_content(pack):
    validate_skill_contracts(pack)
    validate_routing(pack)
    check_references(pack)
    stored_catalog = pack.data('capability-catalog.json')
    for category, entries in processor_catalog().items():
        if stored_catalog.get(category) != entries:
            raise ValueError(f'Capability catalogue differs from module metadata: {category}')
    return validate_capability_prose(pack, docs_root())


def build(write=False, root=None):
    root = Path(root or packs_root()).resolve()
    path=root/WORKSPACE
    if write:
        generate_ui_glossaries(path, packs_root().parent.parent/'frontend/svelte-app/src/lib/locales')
        (path/'capability-catalog.json').write_text(json.dumps(processor_catalog(), ensure_ascii=False, indent=2)+'\n')
        rehash(root)
        doc_manifest_path = docs_root()/'manifest.json'
        doc_manifest = json.loads(doc_manifest_path.read_text())
        doc_manifest.update(content_metadata(docs_root(), doc_manifest))
        doc_manifest_path.write_text(json.dumps(doc_manifest, ensure_ascii=False, indent=2)+'\n')
    hashes=content_hashes(path)
    pack=read_pack(path)
    installed=check_installed(root)
    references = _validate_content(pack)
    qa_cells = validate_question_bank(root/'qa-1.1/bank.json')
    return {'version':pack.version,'hash':pack.fingerprint,'files':len(hashes),'qa_cells':qa_cells,'capability_references':references,
            'docs_coverage':json.loads((docs_root()/'manifest.json').read_text())['coverage'], **installed}


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__,formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--write',action='store_true')
    parser.add_argument('--start',metavar='VERSION')
    parser.add_argument('--bump',action='store_true')
    parser.add_argument('--promote',choices=['rc','stable'])
    options=parser.parse_args()
    if options.promote:
        if options.start or options.bump or options.write:
            parser.error('Run workspace edits and promotion in separate commands')
        report = _promote_and_report(options.promote)
    else:
        if options.start: start(options.start)
        if options.bump: bump()
        report = build(options.write)
    print(json.dumps(report, indent=2))
