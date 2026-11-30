"""Offline synthetic tests; no historical or prospective performance claims."""
import datetime as dt
import hashlib
import json
import pathlib
import tempfile
import unittest
from unittest.mock import patch
import eth_prospective_v6 as p
import eth_prospective_summary_v6 as s

class PaperTests(unittest.TestCase):
    def setUp(self):
        self.a=p.FIRST
        self.e=self.a+p.H
        self.x=self.e+p.W
        self.record={"anchor":self.a.isoformat(),"entry":self.e.isoformat(),"exit":self.x.isoformat(),
                     "captured_at":(self.a+dt.timedelta(minutes=10)).isoformat(),
                     "prediction":{"up_frequency":.6,"components":{"price":.4}},
                     "base_price":100.,"base_log_targets":[0.,0.,0.]}
        self.receipt={"verified_at_server":(self.a+dt.timedelta(minutes=20)).isoformat()}
    def rows(self, close):
        return [[(self.a+i*p.H).isoformat(),100.,max(100.,close),min(100.,close),close,1.] for i in range(169)]
    def result(self, close):
        with patch.object(p,"candles",return_value=self.rows(close)),patch.object(p,"now",return_value=self.x+p.H):
            return p.score(self.record,self.receipt)
    def test_cost_and_direction(self):
        r=self.result(110.)
        self.assertAlmostEqual(r["outcomes"]["ensemble"]["net_return"]["0.002"],.0979)
        self.assertAlmostEqual(r["outcomes"]["price"]["net_return"]["0.002"],-.1021)
        self.assertEqual(r["outcomes"]["cash"]["net_return"]["0.002"],0.)
        self.assertTrue(r["outcomes"]["ensemble"]["correct"])
        self.assertFalse(r["outcomes"]["price"]["correct"])
        self.assertEqual(len(r["outcomes"]["price"]["equity_marks_base_cost"]),169)
    def test_loss_and_drawdown(self):
        r=self.result(90.)
        self.assertAlmostEqual(r["outcomes"]["ensemble"]["net_return"]["0.002"],-.1019)
        self.assertAlmostEqual(r["outcomes"]["ensemble"]["window_mdd_hourly"],-.1019)
        self.assertAlmostEqual(r["outcomes"]["price"]["net_return"]["0.002"],.0981)
    def test_depletion_no_recovery(self):
        rows=self.rows(90.)
        rows[1][2]=210.
        rows[1][4]=210.
        with patch.object(p,"candles",return_value=rows),patch.object(p,"now",return_value=self.x+p.H):
            r=p.score(self.record,self.receipt)
        short=r["outcomes"]["price"]
        self.assertTrue(short["paper_equity_depleted_base_cost"])
        self.assertEqual(short["net_return"]["0.002"],-1.)
        self.assertAlmostEqual(short["uncapped_proxy_net_return"]["0.002"],.0981)
        self.assertEqual(short["window_mdd_hourly"],-1.)
        self.assertTrue(all(v==0 for v in short["equity_marks_base_cost"][1:]))
    def test_summary_retains_depletion(self):
        a=dt.datetime(2025,1,2,tzinfo=dt.timezone.utc)
        e=a+p.H;x=e+p.W
        r=self.result(210.)
        r.update(anchor=a.isoformat(),entry=e.isoformat(),exit=x.isoformat(),scored_at=(x+p.H).isoformat())
        i=dict(self.record,anchor=a.isoformat(),entry=e.isoformat(),exit=x.isoformat(),captured_at=(a+dt.timedelta(minutes=10)).isoformat())
        with tempfile.TemporaryDirectory() as folder,patch.object(s,"ROOT",pathlib.Path(folder)),patch.object(s,"FIRST",a):
            name=p.stamp(a)+".json"
            ip=pathlib.Path(folder)/"issues"/name
            p.write_new(ip,i)
            p.write_new(pathlib.Path(folder)/"receipts"/name,{"verified_at_server":(a+dt.timedelta(minutes=20)).isoformat(),"file_sha256":hashlib.sha256(ip.read_bytes()).hexdigest()})
            p.write_new(pathlib.Path(folder)/"scores"/name,r)
            report=s.aggregate()
            self.assertEqual(report["valid_completed"],1)
            self.assertEqual(report["metrics"]["price"]["net_compound_pct"],-100.)
            self.assertEqual(report["metrics"]["price"]["mdd_hourly_pct"],-100.)
            self.assertEqual(report["metrics"]["price"]["depleted_windows"],1)
    def test_late_issue(self):
        self.receipt["verified_at_server"]=self.e.isoformat()
        with patch.object(p,"candles") as mock:
            with self.assertRaisesRegex(ValueError,"late issue"):p.score(self.record,self.receipt)
            mock.assert_not_called()
    def test_write_once(self):
        with tempfile.TemporaryDirectory() as folder:
            f=pathlib.Path(folder)/"issue.json"
            p.write_new(f,{"a":1})
            with self.assertRaises(FileExistsError):p.write_new(f,{"a":2})
            self.assertEqual(json.loads(f.read_text()),{"a":1})
    def test_summary_empty(self):
        with tempfile.TemporaryDirectory() as folder,patch.object(s,"ROOT",pathlib.Path(folder)):
            r=s.aggregate()
            self.assertEqual(r["valid_completed"],0)
            self.assertTrue(all(v is None for v in r["metrics"].values()))

if __name__=="__main__":unittest.main()
