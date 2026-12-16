"""Use the pinned Firecrawl client on loopback. The fake crawler never fetches a source URL."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json
import threading
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from plugins.url_ingest import URLIngestPlugin


class Fixture:
    def __init__(self,capacity=2):
        self.capacity=capacity
        self.lock=threading.Lock()
        self.active={}
        self.accepted=Counter()
        self.polls=Counter()
        self.starts=Counter()
        self.peak=0
        self.rejected=0
        self.submission=Counter()
        self.fail_poll=set()
        self.refuse=set()
        self.fail_start=set()
        self.fail_always=None
        self.poll_always=None
        self.status='completed'
        self.empty=False
        self.retry_after='0'

    def __enter__(self):
        state=self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):
                pass

            def answer(self,status,data):
                body=json.dumps(data).encode()
                self.send_response(status)
                self.send_header('Content-Type','application/json')
                self.send_header('Content-Length',str(len(body)))
                self.send_header('Retry-After',state.retry_after)
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                assert self.path=='/v2/crawl'
                body=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                target=body['url']
                with state.lock:
                    state.starts[target]+=1
                    state.submission[target]=body
                    if target in state.refuse:
                        self.answer(403,{'error':'PRIVATE'}); return
                    if state.fail_always or len(state.active)>=state.capacity or target in state.fail_start:
                        state.fail_start.discard(target)
                        state.rejected+=1
                        self.answer(state.fail_always or 429,{'success':False,'error':'PRIVATE remote message'})
                        return
                    key=str(uuid4())
                    state.active[key]=target
                    state.peak=max(state.peak,len(state.active))
                    state.accepted[target]+=1
                self.answer(200,{'success':True,'id':key,'url':state.base+'/v2/crawl/'+key})

            def do_GET(self):
                key=self.path.split('/')[-1]
                time.sleep(.025)
                with state.lock:
                    target=state.active[key]
                    state.polls[target]+=1
                    if state.poll_always or target in state.fail_poll:
                        state.fail_poll.discard(target)
                        self.answer(state.poll_always or 429,{'success':False,'error':'PRIVATE remote message'})
                        return
                    del state.active[key]
                docs=[] if state.empty else [{'markdown':'Contents of '+target,'metadata':{'title':'Exercise','sourceURL':target}}]
                self.answer(200,{'success':True,'status':state.status,'completed':len(docs),'total':len(docs),
                                 'expiresAt':'2030-01-01T00:00:00.000Z','creditsUsed':1,'data':docs})

        self.server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        self.base='http://127.0.0.1:'+str(self.server.server_address[1])
        self.thread=threading.Thread(target=self.server.serve_forever,args=(.01,),daemon=True)
        self.thread.start()
        return self

    def __exit__(self,*args):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)


def target(n):
    return 'https://course.example.invalid/'+str(n)


def batch(fixture):
    def ingest(n):
        try:
            docs=URLIngestPlugin().ingest('',url=target(n),api_url=fixture.base,api_key='local-test',
                                          limit=1,max_discovery_depth=0,timeout=12)
        except Exception as error:
            return str(error)[:110]
        return [r['text'] for r in docs]==['Contents of '+target(n)]
    with ThreadPoolExecutor(max_workers=3) as pool:
        return list(pool.map(ingest,range(50)))


class TestUrlJobs(unittest.TestCase):
    def ingest(self,item,**kw):
        return URLIngestPlugin().ingest('',api_url=item.base,api_key='local-test',**kw)

    def test_fifty_independent_small_urls_with_two_crawler_slots(self):
        with Fixture() as item, patch('plugins._crawl_jobs.SLOTS',threading.BoundedSemaphore(2)):
            self.assertEqual(batch(item),[True]*50)
            self.assertEqual(item.accepted,Counter(target(i) for i in range(50)))
            self.assertEqual(item.polls,item.accepted)
            self.assertEqual(item.rejected,0)
            self.assertLessEqual(item.peak,2)
            self.assertFalse(item.active)
            self.assertEqual(item.submission[target(0)]['maxDiscoveryDepth'],0)

    @patch('plugins._crawl_jobs.retry_delay',return_value=0)
    def test_rate_limit_before_start_then_rate_limit_on_same_job(self,_):
        with Fixture() as item:
            item.fail_start.add(target(1))
            item.fail_poll.add(target(1))
            docs=self.ingest(item,url=target(1))
            self.assertEqual(item.starts[target(1)],2)
            self.assertEqual(item.accepted[target(1)],1)
            self.assertEqual(item.polls[target(1)],2)
            self.assertEqual(docs[0]['metadata']['page_url'],target(1))

    def test_explicit_refusal_or_ambiguous_submission_is_not_replayed(self):
        for code in (400,401,402,403,408,500,502,503,504):
            with self.subTest(status=code),Fixture() as item:
                item.fail_always=code
                with self.assertRaisesRegex(ValueError,str(code)) as error:
                    self.ingest(item,url=target(1))
                self.assertEqual(item.starts[target(1)],1)
                self.assertNotIn('PRIVATE',str(error.exception))

    def test_lost_acknowledgement_cannot_duplicate_a_crawl(self):
        import requests
        with Fixture() as item,patch('requests.post',side_effect=requests.ReadTimeout('PRIVATE')) as submit:
            with self.assertRaisesRegex(ValueError,'not be confirmed') as err:
                self.ingest(item,url=target(1))
            self.assertNotIn('PRIVATE',str(err.exception))
            self.assertEqual(submit.call_count,1)
            self.assertGreater(submit.call_args.kwargs['timeout'],0)

    @patch('plugins._crawl_jobs.retry_delay',return_value=0)
    def test_transient_poll_errors_do_not_start_a_replacement_job(self,_):
        from plugins._crawl_jobs import MAX_ATTEMPTS
        for code in (429,503):
            with self.subTest(status=code), Fixture() as item:
                item.poll_always=code
                with self.assertRaisesRegex(ValueError,'rate limit|after several attempts') as err:
                    self.ingest(item,url=target(5))
                self.assertNotIn('PRIVATE',str(err.exception))
                self.assertEqual(item.accepted[target(5)],1)
                self.assertEqual(item.polls[target(5)],MAX_ATTEMPTS)

    def test_retry_after_is_respected_within_queue_budget(self):
        from plugins._crawl_jobs import retry_delay
        self.assertEqual(retry_delay('7',0),7)
        with Fixture() as item:
            item.fail_always=429
            item.retry_after='3600'
            with self.assertRaisesRegex(ValueError,'remaining timeout'):
                self.ingest(item,url=target(0),timeout=2)
            self.assertEqual(sum(item.starts.values()),1)
        with Fixture() as item,patch('plugins._crawl_jobs.SLOTS',threading.BoundedSemaphore(0)):
            with self.assertRaisesRegex(ValueError,'queue timed out'):
                self.ingest(item,url=target(0),timeout=.01)
            self.assertFalse(item.starts)

    def test_empty_failed_and_cancelled_crawls_are_distinct(self):
        for status in ('completed','failed','cancelled'):
            with self.subTest(status=status),Fixture() as item:
                item.status=status
                item.empty=status=='completed'
                with self.assertRaisesRegex(ValueError,'readable Markdown' if item.empty else status):
                    self.ingest(item,url=target(2))
                self.assertEqual(item.starts[target(2)],1)

    def test_url_list_uses_each_approved_source_and_reports_partial_content(self):
        with Fixture() as item:
            item.refuse.add(target(2))
            docs=self.ingest(item,urls=[target(i) for i in range(3)])
            self.assertEqual([r['text'] for r in docs],['Contents of '+target(i) for i in (0,1)])
            self.assertEqual(item.starts,Counter(target(i) for i in range(3)))
            self.assertTrue(all(r['metadata']['failed_url_count']==1 for r in docs))

    def test_invalid_inputs_stop_before_submission(self):
        with Fixture() as item:
            for kw in ({'url':target(2),'timeout':-1},{'url':target(2),'timeout':float('inf')},
                       {'urls':[]},{'urls':[target(4),'invalid']},{'urls':target(2)}):
                with self.assertRaises(ValueError):
                    self.ingest(item,**kw)
            self.assertFalse(item.starts)
