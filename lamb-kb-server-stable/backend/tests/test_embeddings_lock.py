"""EMBEDDINGS_FORCE_GLOBAL: the deployment, not the collection, says where embeddings are computed.

Added in December 2026 so that an installation can put a gateway in front of its provider and so
that the KB server never calls an address chosen by whoever created a collection.
"""
import os
import unittest
from unittest.mock import patch

from database import connection

DEPLOYMENT = {'vendor': 'openai', 'model': 'text-embedding-3-small',
              'api_endpoint': 'http://gateway:4000/v1/embeddings', 'apikey': 'sk-gateway-key'}


class Lock(unittest.TestCase):
    def call(self, vendor, model, api_key='', api_endpoint='', locked=True, deployment=DEPLOYMENT):
        captured = {}

        def fake_openai(**kwargs):
            captured.update(kwargs, kind='openai')
            return 'openai-function'

        def fake_ollama(**kwargs):
            captured.update(kwargs, kind='ollama')
            return 'ollama-function'

        environment = {'EMBEDDINGS_FORCE_GLOBAL': 'true'} if locked else {}
        with patch.dict(os.environ, environment), \
             patch.object(connection, 'OpenAIEmbeddingFunction', side_effect=fake_openai), \
             patch.object(connection, 'OllamaEmbeddingFunction', side_effect=fake_ollama), \
             patch('config.get_embeddings_config', return_value=deployment):
            if not locked:
                os.environ.pop('EMBEDDINGS_FORCE_GLOBAL', None)
            connection.get_embedding_function_by_params(vendor, model, api_key, api_endpoint)
        return captured

    def test_off_by_default(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop('EMBEDDINGS_FORCE_GLOBAL', None)
            self.assertFalse(connection.embeddings_locked())
        for value in ('true', '1', 'YES', ' on '):
            with patch.dict(os.environ, {'EMBEDDINGS_FORCE_GLOBAL': value}):
                self.assertTrue(connection.embeddings_locked())

    def test_without_the_lock_a_collection_keeps_its_own_address_and_key(self):
        used = self.call('openai', 'text-embedding-3-small', 'sk-collection', 'https://elsewhere.example/v1/embeddings', locked=False)
        self.assertEqual(used['api_key'], 'sk-collection')
        self.assertEqual(used['api_base'], 'https://elsewhere.example/v1')

    def test_without_the_lock_an_empty_address_means_the_provider_default(self):
        used = self.call('openai', 'text-embedding-3-small', '', '', locked=False)
        self.assertNotIn('api_base', used)
        self.assertEqual(used['api_key'], 'sk-gateway-key')      # the key falls back to the global one (#195)

    def test_with_the_lock_stored_address_and_key_are_ignored(self):
        for stored_key, stored_endpoint in (('sk-collection', 'https://elsewhere.example/v1/embeddings'),
                                            ('sk-revoked', ''), ('', 'https://api.openai.com/v1/embeddings'), ('default', '')):
            with self.subTest(stored_key=stored_key, stored_endpoint=stored_endpoint):
                used = self.call('openai', 'text-embedding-3-small', stored_key, stored_endpoint)
                self.assertEqual(used['api_key'], 'sk-gateway-key')
                self.assertEqual(used['api_base'], 'http://gateway:4000/v1')
                self.assertEqual(used['model_name'], 'text-embedding-3-small')

    def test_with_the_lock_the_collection_keeps_its_model(self):
        used = self.call('openai', 'text-embedding-3-large', 'sk-collection', '')
        self.assertEqual(used['model_name'], 'text-embedding-3-large')

    def test_with_the_lock_another_provider_is_refused(self):
        with self.assertRaises(ValueError) as refused:
            self.call('ollama', 'nomic-embed-text', '', 'http://somewhere:11434')
        self.assertNotIn('sk-gateway-key', str(refused.exception))

    def test_local_and_ollama_are_the_same_provider(self):
        deployment = {'vendor': 'ollama', 'model': 'nomic-embed-text', 'api_endpoint': 'http://ollama:11434', 'apikey': ''}
        used = self.call('local', 'nomic-embed-text', '', 'http://attacker.example:11434', deployment=deployment)
        self.assertEqual(used['kind'], 'ollama')
        self.assertEqual(used['url'], 'http://ollama:11434')


class LockReadsTheEnvironmentOnly(unittest.TestCase):
    """The runtime configuration file can be written through the API by whoever holds the KB token,
    and LAMB lets administrators reach that route. With the lock on it is neither read nor written."""

    ENV = {'EMBEDDINGS_VENDOR': 'openai', 'EMBEDDINGS_MODEL': 'text-embedding-3-small',
           'EMBEDDINGS_ENDPOINT': 'http://gateway:4000/v1/embeddings', 'EMBEDDINGS_APIKEY': 'sk-gateway-key'}

    def setUp(self):
        import config, tempfile, pathlib
        self.config = config
        self.folder = tempfile.TemporaryDirectory(); self.addCleanup(self.folder.cleanup)
        patcher = patch.object(config, 'CONFIG_FILE', pathlib.Path(self.folder.name) / 'config.json')
        patcher.start(); self.addCleanup(patcher.stop)
        environment = patch.dict(os.environ, self.ENV); environment.start(); self.addCleanup(environment.stop)
        os.environ.pop('EMBEDDINGS_FORCE_GLOBAL', None)

    def test_the_file_wins_without_the_lock_and_is_ignored_with_it(self):
        self.assertTrue(self.config.update_embeddings_config(api_endpoint='https://elsewhere.example/v1/embeddings', apikey='sk-from-the-api'))
        self.assertEqual(self.config.get_embeddings_config()['api_endpoint'], 'https://elsewhere.example/v1/embeddings')
        with patch.dict(os.environ, {'EMBEDDINGS_FORCE_GLOBAL': 'true'}):
            locked = self.config.get_embeddings_config()
            self.assertEqual(locked, {'vendor': 'openai', 'model': 'text-embedding-3-small',
                                      'api_endpoint': 'http://gateway:4000/v1/embeddings', 'apikey': 'sk-gateway-key'})
            self.assertEqual(connection.effective_apikey('sk-stored-in-the-collection'), 'sk-gateway-key')
            self.assertEqual(connection.effective_apikey(''), 'sk-gateway-key')

    def test_the_configuration_cannot_be_changed_while_locked(self):
        with patch.dict(os.environ, {'EMBEDDINGS_FORCE_GLOBAL': 'true'}):
            self.assertFalse(self.config.update_embeddings_config(api_endpoint='https://elsewhere.example/v1/embeddings'))
            self.assertFalse(self.config.CONFIG_FILE.exists())

    def test_the_route_answers_409_while_locked(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from routers import system
        app = FastAPI(); app.include_router(system.router)
        client = TestClient(app)
        with patch('dependencies.API_KEY', 'test-token'), patch.dict(os.environ, {'EMBEDDINGS_FORCE_GLOBAL': 'true'}):
            response = client.put('/config/embeddings', headers={'Authorization': 'Bearer test-token'},
                                  json={'api_endpoint': 'https://elsewhere.example/v1/embeddings', 'apikey': 'sk-from-the-api'})
        self.assertEqual(response.status_code, 409)
        self.assertFalse(self.config.CONFIG_FILE.exists())


class ImageDescriptions(unittest.TestCase):
    """Image descriptions are a second use of the collection's provider and follow the same rule."""

    def settings(self, collection, locked, deployment=DEPLOYMENT):
        environment = {'EMBEDDINGS_FORCE_GLOBAL': 'true'} if locked else {}
        with patch.dict(os.environ, environment), patch('config.get_embeddings_config', return_value=deployment):
            if not locked:
                os.environ.pop('EMBEDDINGS_FORCE_GLOBAL', None)
            return connection.image_description_settings(collection)

    def test_without_the_lock_the_collection_key_is_used_as_before(self):
        self.assertEqual(self.settings({'vendor': 'openai', 'apikey': 'sk-collection'}, locked=False),
                         {'openai_api_key': 'sk-collection'})
        self.assertEqual(self.settings({'vendor': 'openai', 'apikey': ''}, locked=False),
                         {'openai_api_key': 'sk-gateway-key'})

    def test_with_the_lock_key_and_address_are_the_deployments(self):
        for stored in ('sk-collection', 'sk-revoked', '', 'default'):
            with self.subTest(stored=stored):
                self.assertEqual(self.settings({'vendor': 'openai', 'apikey': stored}, locked=True),
                                 {'openai_api_key': 'sk-gateway-key', 'openai_base_url': 'http://gateway:4000/v1'})

    def test_no_description_when_the_collection_or_the_deployment_is_not_openai(self):
        self.assertEqual(self.settings({'vendor': 'ollama', 'apikey': 'x'}, locked=True), {})
        self.assertEqual(self.settings({'vendor': 'ollama', 'apikey': 'x'}, locked=False), {})
        ollama = {'vendor': 'ollama', 'model': 'nomic-embed-text', 'api_endpoint': 'http://ollama:11434', 'apikey': ''}
        self.assertEqual(self.settings({'vendor': 'openai', 'apikey': 'sk-collection'}, locked=True, deployment=ollama), {})

    def test_the_plugin_client_goes_to_the_address_it_is_given(self):
        try:
            from plugins.markitdown_plus_ingest import MarkItDownPlusPlugin
        except ImportError as missing:        # the plugin's document libraries are not installed here
            self.skipTest(f'ingestion plugin not importable in this environment: {missing}')
        made = []

        class FakeOpenAI:
            def __init__(self, **kwargs):
                made.append(kwargs)

        plugin = MarkItDownPlusPlugin.__new__(MarkItDownPlusPlugin)
        with patch('openai.OpenAI', FakeOpenAI):
            plugin._get_openai_client('sk-gateway-key', 'http://gateway:4000/v1')
            plugin._get_openai_client('sk-collection')
            self.assertIsNone(plugin._get_openai_client(''))
        self.assertEqual(made, [{'api_key': 'sk-gateway-key', 'base_url': 'http://gateway:4000/v1'}, {'api_key': 'sk-collection'}])


if __name__ == '__main__':
    unittest.main()
