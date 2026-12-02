"""Controlled completion failures with real persisted run records, without provider calls."""
import asyncio
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as N
from unittest.mock import AsyncMock,Mock,patch
from contextlib import ExitStack
from lamb.lamb_classes import Assistant
from lamb.services.test_service import TestService

class BatchFailure(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.path=Path(temp.name)/'runs.db'
        with sqlite3.connect(self.path) as db:
            db.execute('CREATE TABLE assistant_test_runs(id TEXT,assistant_id INTEGER,scenario_id TEXT,input_messages TEXT,output TEXT,token_usage TEXT,assistant_snapshot TEXT,model_used TEXT,elapsed_ms REAL,created_at TEXT)')
        self.service=TestService.__new__(TestService)
        self.service._prefix=''
        self.service.db=N(get_connection=lambda:sqlite3.connect(self.path))
        self.service.list_scenarios=Mock(return_value=[{'id':str(i),'title':f'Case {i}','messages':[{'role':'user','content':str(i)}]} for i in range(3)])

    def pipeline(self, failure):
        stack=ExitStack();self.addCleanup(stack.close)
        # Since #555 (4980c489) run_scenario passes the assistant through the real
        # prepare_assistant(), which needs the production Assistant model (id,
        # organization_id, model_copy). Keep that step unpatched so the batch
        # exercises the current pipeline.
        assistant=self.assistant=Assistant(id=25,organization_id=1,name='Batch',description='',owner='owner@test',
            api_callback='{}',system_prompt='Test',prompt_template='',pre_retrieval_endpoint='',
            post_retrieval_endpoint='',RAG_endpoint='',RAG_Top_k=0,RAG_collections='')
        stack.enter_context(patch('lamb.services.assistant_service.AssistantService',return_value=N(get_assistant_by_id=Mock(return_value=assistant))))
        base='lamb.completions.main.'
        stack.enter_context(patch(base+'get_assistant_details',return_value=assistant))
        stack.enter_context(patch(base+'resolve_completion_config',side_effect=lambda a,p:p))
        stack.enter_context(patch(base+'parse_plugin_config',return_value={'connector':'test','llm':'controlled','rag_processor':'no_rag','prompt_processor':'simple_augment'}))
        output={'choices':[{'message':{'content':'Completed'}}],'model':'controlled'}
        connector=AsyncMock(side_effect=[output,failure,output])
        stack.enter_context(patch(base+'load_and_validate_plugins',return_value=(None,{'test':connector},None)))
        stack.enter_context(patch(base+'get_rag_context',AsyncMock(return_value={})))
        self.prepared=[]
        def process(body,details,*args):
            self.prepared.append(details);return body['messages']
        stack.enter_context(patch(base+'process_completion_request',side_effect=process))
        return connector

    async def test_timeout_returns_partial_results_and_continues(self):
        connector=self.pipeline(TimeoutError('Injected completion timeout'))
        results=await self.service.run_all_scenarios(25,'owner@test')
        self.assertEqual(len(results),3)
        self.assertIn('id',results[0]);self.assertIn('id',results[2])
        self.assertIn('Injected completion timeout',results[1]['error'])
        self.assertEqual(results[1]['scenario_id'],'1')
        self.assertEqual(connector.await_count,3)
        # Each scenario went through prepare_assistant: processing receives its own copy
        # (PromptContext.prepare returns model_copy), never the loaded assistant itself.
        self.assertEqual([(a.id,a.organization_id,a.system_prompt) for a in self.prepared],[(25,1,'Test')]*3)
        self.assertFalse(any(a is self.assistant for a in self.prepared))
        self.assertEqual(len({id(a) for a in self.prepared}),3)
        saved=self.service.list_runs(25)
        self.assertEqual({r['scenario_id'] for r in saved},{'0','2'})
        for result in [results[0],results[2]]:
            self.assertEqual(self.service.get_run(result['id'])['output']['choices'][0]['message']['content'],'Completed')
        # The failed attempt is returned as an error, not saved as a successful run.

    async def test_cancel_preserves_finished_run_without_starting_later_scenario(self):
        connector=self.pipeline(asyncio.CancelledError())
        with self.assertRaises(asyncio.CancelledError):
            await self.service.run_all_scenarios(25,'owner@test')
        self.assertEqual(connector.await_count,2)
        self.assertEqual([r['scenario_id'] for r in self.service.list_runs(25)],['0'])
