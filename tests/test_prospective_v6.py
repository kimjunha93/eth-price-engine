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
