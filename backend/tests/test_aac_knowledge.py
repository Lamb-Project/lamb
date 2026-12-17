"""Role scoping, registry provenance and pack-prefix lifetime contracts."""
import copy
import unittest
from types import SimpleNamespace as N
from unittest.mock import AsyncMock, patch
from lamb.aac.brief import role_axes, session_brief, render_brief, processor_registry, capability_map
from lamb.aac.pack_loader import load_pack, allowed_skills, render_prefix, Pack
from lamb.aac.authorization import allowed_commands, COMMAND_LAYERS
from lamb.aac.session_guidance import refresh_guidance, POLICY_VERSION
from lamb.aac.liteshell.shell import LiteShell
from tests.aac_knowledge_fixtures import CAPABILITIES

# Independent expected role matrix, including the additive sixth combination.
ROLE_FIXTURES = [
    ('creator', False, False, 'none', ['creator']),
    ('lti_creator', False, False, 'none', ['creator', 'lti']),
    ('creator', True, False, 'org_admin', ['creator', 'org_admin']),
    ('lti_creator', True, False, 'org_admin', ['creator', 'lti', 'org_admin']),
    ('creator', False, True, 'admin', ['creator', 'org_admin', 'admin']),
    ('lti_creator', True, True, 'admin', ['creator', 'lti', 'org_admin', 'admin']),
]


class KnowledgeTests(unittest.IsolatedAsyncioTestCase):
    async def test_restricted_command_is_absent_and_cannot_execute_or_leak_help(self):
        # Exercise LAMB's own role contract across reference, menu and dispatch (#567: the pack
        # assigns no command to a role). No current educator command is administrative.
        from lamb.aac.contract import command_reference
        from lamb.aac.pack_build import validate_routing
        pack = load_pack()
        manifest = copy.deepcopy(pack.manifest)
        manifest['command_layers'] = {'assistant.config': 'org_admin'}
        with self.assertRaisesRegex(ValueError, 'cannot assign commands to roles'):
            validate_routing(Pack(pack.path, manifest, 'role-fixture'))
        self.assertEqual(COMMAND_LAYERS, {})
        for layers, permitted in [(['creator'], False),
                                  (['creator', 'lti'], False),
                                  (['creator', 'org_admin'], True),
                                  (['creator', 'org_admin', 'admin'], True)]:
            with self.subTest(layers=layers), patch.dict(COMMAND_LAYERS, {'assistant.config': 'org_admin'}):
                commands = allowed_commands(layers)
                self.assertEqual('assistant.config' in commands, permitted)
                self.assertEqual('- lamb assistant config:' in command_reference(commands), permitted)
                shell = LiteShell(server_url='unused', token='fake', user_email='teacher@test', organization_id=4)
                shell.allowed_commands = commands
                self.assertEqual('lamb assistant config' in shell.get_available_commands(), permitted)
                with patch.object(shell, '_get_http', side_effect=AssertionError('must not allocate HTTP')):
                    help_result = await shell.execute('lamb assistant config --help')
                    self.assertEqual(help_result.success, permitted)
                    if not permitted:
                        result = await shell.execute('lamb assistant config')
                        self.assertFalse(result.success)
                        self.assertIn('outside your role', result.error)

    async def test_december_beta_session_resumes_with_or_without_a_pending_edit(self):
        # A beta session saved on the native dev build. A changed guide needs
        # its own version, even if the stable and legacy packs are unchanged.
        version = '2.1-beta.1'
        digest = '9f799ec0580664a11af302d2e030d2f146c568a0ed77e327bbd8eb28c1d25b4b'
        pack = load_pack({'pack_line': 'beta', 'pack_dev_mode': True})
        brief = session_brief(self.auth(), 'en', CAPABILITIES, {}, pack)
        brief.update(pack_version=version, pack_hash=digest)
        saved = {'brief': brief, 'pack_version': version, 'pack_hash': digest,
                 'policy_version': POLICY_VERSION, 'system_prompt': 'Previous instructions.'}
        action = {'command': 'lamb assistant update 7 --description exact'}
        for pending in (None, action):
            with self.subTest(pending=bool(pending)):
                agent = N(pack=pack, system_prompt='')
                state = copy.deepcopy(saved)
                session = {'pending_action': copy.deepcopy(pending)}
                notice = refresh_guidance(agent, state, session, None)
                if pending:
                    self.assertIsNone(notice)
                    self.assertEqual(state, saved)
                    self.assertEqual(session['pending_action'], action)
                    notice = refresh_guidance(agent, state, {}, None)
                self.assertEqual(bool(notice), pack.version != version)
                self.assertEqual(state['pack_hash'], pack.fingerprint)
                self.assertEqual(state['brief']['pack_version'], pack.version)
                self.assertIsNone(refresh_guidance(agent, state, {}, None))

    async def test_pending_approval_survives_a_retired_pack_then_refreshes_on_next_turn_once(self):
        """LAMB 0.7 shipped pack 1.11.17, and after an upgrade the conversations pinned to it answered
        "pack 1.11.17 is not installed". Only the packs of the lines are installed now, so a pending
        approval keeps its exact action and its text, and the conversation takes the organization's pack."""
        from lamb.aac import router
        auth = self.auth()
        with self.assertRaisesRegex(ValueError, 'not installed'):
            load_pack(version='1.11.17')
        brief = session_brief(auth, 'en', CAPABILITIES, {}, load_pack())
        brief.update(pack_version='1.11.17', pack_hash='hash-of-the-retired-pack')
        state = {'brief': brief, 'pack_version':'1.11.17', 'pack_hash':'hash-of-the-retired-pack',
                 'policy_version':POLICY_VERSION, 'system_prompt':'The instructions the retired pack gave.', 'active_snapshot':'saved'}
        session = {'id':'fixture', 'skill_info':state, 'pending_action':{'command':'lamb assistant update 7 --description exact'},
                   'conversation':[{'role':'user','content':'Original request'}]}
        with patch.object(router, '_resolve_agent_llm', return_value=(N(), 'fake')), patch.object(router, 'SessionLogger'):
            pending = router._build_agent(auth, session)
            self.assertEqual(pending.pack.version, load_pack().version)
            self.assertEqual(pending.skill_state['pack_version'], '1.11.17')
            self.assertEqual(pending.pending_action, session['pending_action'])
            self.assertEqual(pending.system_prompt, state['system_prompt'])
            self.assertEqual(pending.conversation, session['conversation'])
            resumed = dict(session, pending_action=None, skill_info=copy.deepcopy(pending.skill_state))
            updated = router._build_agent(auth, resumed)
            self.assertEqual(updated.pack.version, load_pack().version)
            self.assertNotEqual(updated.system_prompt, state['system_prompt'])
            self.assertEqual(updated.conversation[0], session['conversation'][0])
            self.assertEqual(len(updated.conversation), 2)
            repeated = router._build_agent(auth, dict(resumed, skill_info=copy.deepcopy(updated.skill_state), conversation=copy.deepcopy(updated.conversation)))
            self.assertEqual(repeated.conversation, updated.conversation)
            self.assertEqual(repeated.system_prompt, updated.system_prompt)

    async def test_invalid_pack_does_not_allocate_provider_client(self):
        from lamb.aac import router
        auth = self.auth()
        with patch.object(router, '_resolve_agent_llm') as allocate, patch.object(router, 'SessionLogger'), \
                patch('lamb.aac.pack_loader.load_pack', side_effect=ValueError('AAC pack 2.0 is not installed; ask the administrator')):
            with self.assertRaises(ValueError): router._build_agent(auth, {'id':'invalid','skill_info':{'brief':{}}})
            allocate.assert_not_called()

    def auth(self, kind='creator', org_admin=False, system_admin=False):
        return N(user={'id': 7, 'email': 'teacher@test', 'auth_provider': kind},
                 organization={'id': 4, 'name': 'School', 'slug': 'school'},
                 is_org_admin=org_admin, is_system_admin=system_admin)

    async def test_role_axes_and_rendered_prefix_exclude_unassigned_material(self):
        pack = load_pack()
        for kind, org_admin, system_admin, administration, layers in ROLE_FIXTURES:
            with self.subTest(kind=kind, administration=administration):
                auth = self.auth(kind, org_admin, system_admin)
                expected = {'creator_kind': kind, 'administration': administration, 'layers': layers}
                self.assertEqual(role_axes(auth), expected)
                brief = session_brief(auth, 'ca', CAPABILITIES, {'translated_sections': 0, 'total_sections': 86}, pack)
                self.assertEqual({key: brief[key] for key in expected}, expected)
                self.assertEqual(brief['organization'], {'id': 4, 'name': 'School', 'slug': 'school'})
                self.assertEqual(brief['user'], {'id': 7, 'email': 'teacher@test'})
                self.assertNotIn('course', brief)
                self.assertNotIn('activity', brief)
                self.assertEqual(brief['glossary']['language'], 'ca')
                prefix = render_prefix(pack, brief)
                self.assertTrue(prefix.startswith(render_brief(brief)))
                for layer, marker in [('lti', '# LMS-bound creator scope'), ('org_admin', '# Organisation administrator scope'), ('admin', '# System administrator scope')]:
                    self.assertEqual(marker in prefix, layer in layers)
                self.assertEqual('test-lti-tools' in allowed_skills(pack, layers), system_admin)

    async def test_capabilities_equal_loaded_plugins_and_unavailable_kb_is_explicit(self):
        from lamb.completions.main import load_plugins
        registry = processor_registry()
        for category, plugin_type in [('rag_processors', 'rag'), ('prompt_processors', 'pps'), ('connectors', 'connectors')]:
            self.assertEqual({item['id'] for item in registry[category]}, set(load_plugins(plugin_type)))
            for item in registry[category]:
                self.assertTrue(item['description'].strip())
                self.assertNotIn('\n', item['description'])
        with patch('creator_interface.knowledges_router.kb_server_manager.get_ingestion_plugins', AsyncMock(return_value={'plugins': [{'name': 'registered-plugin', 'description': 'Module description'}]})):
            result = await capability_map(self.auth(), [N(path='/mounted', app=N(routes=[N(path='/lti/launch')]))])
        self.assertEqual(result['ingestion_plugins'], {'status': 'available', 'items': [{'id': 'registered-plugin', 'description': 'Module description'}]})
        self.assertTrue(result['lti']['available'])
        with patch('creator_interface.knowledges_router.kb_server_manager.get_ingestion_plugins', AsyncMock(side_effect=OSError('offline'))):
            result = await capability_map(self.auth())
        self.assertEqual(result['ingestion_plugins'], {'status': 'unavailable', 'items': []})
        self.assertFalse(result['lti']['available'])

    async def test_direct_skill_load_enforces_role_and_selected_pack(self):
        pack = load_pack()
        shell = LiteShell(server_url='unused', token='fake', user_email='teacher@test', organization_id=4, user_id=7)
        shell.knowledge = {'pack': pack, 'brief': {'layers': ['creator']}}
        result = await shell.execute('lamb skill list')
        self.assertTrue(result.success, result.error)
        self.assertNotIn('test-lti-tools', [row['id'] for row in result.data])
        result = await shell.execute('lamb skill load test-lti-tools')
        self.assertFalse(result.success)
        self.assertIn('outside your role', result.error)
        shell.knowledge['brief']['layers'] += ['org_admin', 'admin']
        result = await shell.execute('lamb skill load test-lti-tools')
        self.assertTrue(result.success, result.error)
        self.assertEqual(result.data['skill_id'], 'test-lti-tools')

    async def test_prefix_is_stable_and_refreshes_once_on_pack_change(self):
        pack = load_pack()
        state = {'ui_language': 'ca', 'brief': session_brief(self.auth(), 'ca', CAPABILITIES, {}, pack)}
        a = N(pack=pack, system_prompt='')
        self.assertIsNone(refresh_guidance(a, state, {}, 'unused'))
        first = copy.deepcopy(state)
        self.assertIsNone(refresh_guidance(a, state, {}, 'unused'))
        self.assertEqual(state, first)
        newer = Pack(pack.path, {**pack.manifest, 'version': '1.1.1'}, 'new-release-hash')
        a.pack = newer
        notice = refresh_guidance(a, state, {}, 'unused')
        self.assertIn('actualitzat', notice)
        self.assertEqual(state['pack_version'], '1.1.1')
        self.assertNotEqual(state['system_prompt'], first['system_prompt'])
        changed = copy.deepcopy(state)
        self.assertIsNone(refresh_guidance(a, state, {}, 'unused'))
        self.assertEqual(state, changed)
        a.pack = Pack(pack.path, newer.manifest, 'tampered')
        with self.assertRaisesRegex(ValueError, 'without a new version'): refresh_guidance(a, state, {}, 'unused')
