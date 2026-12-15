"""The KB service verifies a Moodle job before returning any input for embedding."""
from importlib import import_module
import json
from pathlib import Path
import tempfile
import unittest

from services.moodle_workload import verify


class WorkloadTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.work = Path(work.name)

    def test_bad_counts_and_expansion_denied(self):
        for plan in [None, {}, {'passages':False,'converted_bytes':3,'embedding_bytes':4},
                     {'passages':10001,'converted_bytes':3,'embedding_bytes':4},
                     {'passages':1,'converted_bytes':3,'embedding_bytes':4}]:
            with self.assertRaises(ValueError):
                verify({'moodle_workload':plan}, 'expanded')

    def test_simple_ingest_enforces_actual_post_split_work_and_ordinary_jobs_still_work(self):
        from plugins.simple_ingest import SimpleIngestPlugin
        plugin = SimpleIngestPlugin()
        path = self.work/'reading.txt'
        path.write_text('reading ' * 128)
        opts = {'chunk_size':256,'chunk_overlap':120}
        ordinary = plugin.ingest(str(path), **opts)
        self.assertGreater(len(ordinary), 2)
        plan = dict(passages=len(ordinary), converted_bytes=path.stat().st_size,
                    embedding_bytes=sum(len(row['text'].encode()) for row in ordinary))
        measured = plugin.ingest(str(path), **opts, moodle_workload=json.dumps(plan))
        self.assertEqual(len(measured),plan['passages'])
        for key in ('passages','embedding_bytes','converted_bytes'):
            with self.assertRaisesRegex(ValueError, 'Moodle'):
                plugin.ingest(str(path), **opts, moodle_workload=dict(plan, **{key:plan[key]-1}))

    def test_markitdown_expansion_stops_before_preview_or_embedding(self):
        cls = import_module('plugins.markitdown-ingest-plugin').MarkItDownIngestPlugin
        path = self.work/'short.csv'
        path.write_text('Name,Score\nA,0\nB,1\n')
        plan = dict(passages=1,converted_bytes=path.stat().st_size,embedding_bytes=1000)
        with self.assertRaisesRegex(ValueError, 'Moodle'):
            cls().ingest(str(path), moodle_workload=plan)
        self.assertEqual(list(self.work.iterdir()),[path])
        # Counts produced by the independent LAMB preflight on this CSV.
        plan.update(converted_bytes=50,embedding_bytes=50)
        self.assertEqual(len(cls().ingest(str(path),moodle_workload=json.dumps(plan))),1)
