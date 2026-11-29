import copy, json, unittest
from datetime import datetime, timezone
from unittest.mock import patch
import eth_external_log_v1 as x
class Test(unittest.TestCase):
    def setUp(self):
        self.p={'version':x.frozen.VERSION,'asof':'2026-11-29','registered_utc':'2026-11-30T00:02:00+00:00','rows':3350,'input_sha256':'0'*64,'code_sha256':x.pipeline.PIN,'forecasts':[{'synthetic_test_only':True}]}
        self.i={'title':x.title(self.p),'body':x.encode(x.envelope(self.p)),'user':{'login':x.BOT},'created_at':'2026-11-30T00:02:01Z','updated_at':'2026-11-30T00:02:01Z','number':99,'html_url':'synthetic-test'}
    def test_valid(self): self.assertEqual(x.verify(self.i),self.p)
    def test_timestamp_precision(self):
        p=dict(self.p,registered_utc="2026-11-30T00:02:01.900000+00:00");i=dict(self.i,body=x.encode(x.envelope(p)))
        self.assertEqual(x.verify(i),p)
    def test_tamper(self):
        i=copy.deepcopy(self.i);a=json.loads(i['body']);a['payload']['rows']+=1;i['body']=x.encode(a)
        with self.assertRaises(ValueError):x.verify(i)
    def test_edit(self):
        i=dict(self.i,updated_at='2026-11-30T00:03:00Z')
        with self.assertRaises(ValueError):x.verify(i)
    def test_late(self):
        i=dict(self.i,created_at='2026-11-30T00:10:00Z',updated_at='2026-11-30T00:10:00Z')
        with self.assertRaises(ValueError):x.verify(i)
    def test_author(self):
        with self.assertRaises(ValueError):x.verify(dict(self.i,user={'login':'other'}))
    def test_empty(self):
        p=dict(self.p,forecasts=[]);i=dict(self.i,body=x.encode(x.envelope(p)))
        with self.assertRaises(ValueError):x.verify(i)
    def test_retry(self):
        class G:
            def issues(s):return [self.i]
            def create(s,p):raise AssertionError('must not create')
        self.assertEqual(x.register(G(),dict(self.p,registered_utc='2026-11-30T00:03:00Z'))['number'],99)
    def test_duplicate(self):
        class G:
            def issues(s):return [self.i,self.i]
        with self.assertRaises(ValueError):x.register(G(),self.p)
    def test_conflict(self):
        class G:
            def issues(s):return [self.i]
        with self.assertRaises(ValueError):x.register(G(),dict(self.p,rows=999))
    def test_expired_post(self):
        class G:
            def issues(s):return []
            def create(s,p):raise AssertionError('must not post')
        with patch.object(x,'datetime') as dt:
            dt.fromisoformat.side_effect=datetime.fromisoformat;dt.now.return_value=datetime(2026,11,30,0,11,tzinfo=timezone.utc)
            with self.assertRaises(ValueError):x.register(G(),self.p)
    def test_real_snapshot_empty_log(self):
        from pathlib import Path
        class G:
            def issues(s):return []
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            seed=Path(td)/'seed.csv'; raw=Path(__file__).with_name('daily.csv').read_bytes().splitlines(keepends=True)
            seed.write_bytes(b''.join(raw[:3350]));a=x.audit(G(),seed)
            self.assertTrue(a['valid_for_review']);self.assertEqual(a['score']['completed_episodes'],0)
            self.assertEqual(a['score']['missed_eligible_checkpoints'],[])
if __name__=='__main__':unittest.main(verbosity=2)
