"""Exercise analytics SQL against a real SQLite database with colliding model IDs."""
import json
import sqlite3
import unittest
from types import SimpleNamespace
from tests.native_chat_analytics_fixture import create_reports,create_reviewer
from unittest.mock import Mock
from lamb.services.chat_analytics_service import ChatAnalyticsService


class AnalyticsIsolation(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        create_reports(self.db)
        for chat_id, models in [('own', ['lamb_assistant.25']), ('foreign', ['lamb_assistant.250']), ('suffix', ['other_lamb_assistant.25']), ('multi', ['another-model','lamb_assistant.25'])]:
            data = {'models': models, 'history': {'messages': {'q': {'role':'user','content':'Hi'}, 'a': {'role':'assistant','content':'Hello'}}}}
            self.db.execute('INSERT INTO activity_chat_reports VALUES (?,?,?,?,?,?,?,?,?)',(chat_id,1,chat_id,1789200000,1789200000,json.dumps(data),25 if 'lamb_assistant.25' in models else 250,1,None))
        self.service = ChatAnalyticsService.__new__(ChatAnalyticsService)
        self.service.lamb_db = SimpleNamespace(table_prefix="")
        self.service.reviewer = create_reviewer(self.db)
        self.db.executescript('''
            CREATE TABLE lamb_chats(id TEXT,user_id INTEGER,assistant_id INTEGER,title TEXT,created_at INTEGER,updated_at INTEGER,chat TEXT);
            CREATE TABLE Creator_users(id INTEGER,user_name TEXT,user_email TEXT);
        ''')
        self.service._get_lamb_chat_detail = Mock(return_value=None)
        def query(sql, params=(), fetch_one=False):
            cursor = self.db.execute(sql, params)
            return cursor.fetchone() if fetch_one else cursor.fetchall()
        self.service._execute_query = query

    def test_list_exact_membership(self):
        result = self.service.get_chats_for_assistant(25)
        self.assertNotIn('error', result)
        self.assertEqual({c['id'] for c in result['chats']}, {'own','multi'})

    def test_merged_sources_paginate_once(self):
        self.db.executemany('INSERT INTO lamb_chats VALUES(?,1,25,?, ?, ?, ?)',
                            [(cid, cid, stamp, stamp, '{}') for cid, stamp in [('lamb_a',1798761600), ('lamb_b',1577836800)]])
        pages = [self.service.get_chats_for_assistant(25, page=p, per_page=1) for p in range(1, 6)]
        self.assertEqual([len(p['chats']) for p in pages], [1, 1, 1, 1, 0])
        self.assertEqual(len({p['chats'][0]['id'] for p in pages[:4]}), 4)
        self.assertTrue(all(p['total'] == 4 for p in pages))

    def test_foreign_detail_denied(self):
        self.assertIsNone(self.service.get_chat_detail('foreign',25))
        self.assertIsNotNone(self.service.get_chat_detail('own',25))

    def test_counts_exact_membership(self):
        result = self.service.get_assistant_stats(25)
        self.assertNotIn('error', result)
        self.assertEqual(result['stats']['total_chats'],2)
        self.assertEqual(result['stats']['total_messages'],4)

    def test_timeline_exact_membership(self):
        for period in ['day','week','month']:
            with self.subTest(period=period):
                result = self.service.get_assistant_timeline(25,period=period)
                self.assertNotIn('error',result)
                self.assertEqual(sum(p['chat_count'] for p in result['data']),2)
