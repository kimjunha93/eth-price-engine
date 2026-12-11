"""Unit tests for phase3_shadow_logger (append-only log, idempotency, grading, causality).

    python3 -m unittest phase3_shadow_logger_test -v
"""
import hashlib
import json
import pathlib
import tempfile
import unittest

import phase3_shadow_logger as L
import phase3_lib as P
import wave_prediction_lib as W


def _log_digest(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


class ShadowLoggerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = pathlib.Path(tempfile.mkdtemp(prefix="p3shadow_"))
        cls.log = cls.tmp / "log.jsonl"
        # a real, closed window of ETH history so the model has something to say
        cls.bars, cls.days = L.bars_window("ETH", "2021-06-30")
        cls.asof = cls.days[-1]

    def test_01_prediction_is_written_and_deterministic(self):
        r = L.run(("ETH",), self.asof, path=self.log)
        self.assertEqual(r["predictions"], 1)
        rows = L.read_log(self.log)
        self.assertEqual(len(rows), 1)
        p = rows[0]
        for key in ("pred_id", "data_asof", "price", "regime", "p_up_d_state",
                    "target_b_run", "model_version", "data_hash"):
            self.assertIn(key, p)
        # same inputs -> same inputs hash and same frozen prediction (reproducible)
        p2 = L.build_prediction("ETH", self.asof, self.bars, self.days)
        self.assertEqual(p["data_hash"], p2["data_hash"])
        self.assertEqual(p["target_b_run"], p2["target_b_run"])
        self.assertEqual(p["p_up_d_knn"], p2["p_up_d_knn"])

    def test_02_rerun_is_idempotent_and_never_overwrites(self):
        before = self.log.read_text()
        digest = _log_digest(self.log)
        r = L.run(("ETH",), self.asof, path=self.log)
        self.assertEqual(r["predictions"], 0)
        self.assertEqual(r["noop"], 1)
        after = self.log.read_text()
        self.assertTrue(after.startswith(before), "existing bytes must be preserved")
        self.assertEqual(before, after[:len(before)])
        self.assertNotEqual(digest, _log_digest(self.log))   # a noop line was appended
        preds = [x for x in L.read_log(self.log) if x["event"] == "prediction"]
        self.assertEqual(len(preds), 1)

    def test_03_grade_is_appended_once_when_pivot_confirms(self):
        # walk forward: three months later the next pivot must be confirmed
        bars, days = L.bars_window("ETH", "2021-12-31")
        preds, grades, _, _ = L.state(L.read_log(self.log))
        new = L.grade_predictions("ETH", bars, days, preds, grades)
        self.assertEqual(len(new), 1)
        g = new[0]
        self.assertEqual(g["event"], "grade")
        self.assertIn("actual_price", g)
        self.assertIsNotNone(g["y_up_abs"])
        self.assertTrue(g["actual_pivot_day"] <= g["actual_confirm_day"])
        self.assertGreater(g["actual_confirm_day"], preds[g["pred_id"]]["data_asof"])
        L.append(new, self.log)
        # grading again adds nothing
        preds, grades, _, _ = L.state(L.read_log(self.log))
        self.assertEqual(L.grade_predictions("ETH", bars, days, preds, grades), [])

    def test_04_no_grade_before_confirmation(self):
        rows = L.read_log(self.log)
        preds, grades, _, _ = L.state(rows)
        p = list(preds.values())[0]
        # the very same day the prediction was made, nothing can be graded
        self.assertEqual(L.grade_predictions("ETH", self.bars, self.days, {p["pred_id"]: p}, {}), [])

    def test_05_amendments_and_invalidations_keep_history(self):
        rows = L.read_log(self.log)
        pid = rows[0]["pred_id"]
        before = self.log.read_text()
        L.append([dict(event="amendment", pred_id=pid, amended_at="2026-12-12T00:00:00Z",
                       field="target_m_atr", previous_hash="deadbeef",
                       previous_value=1.0, new_value=2.0, reason="unit test")], self.log)
        L.append([dict(event="invalidation", pred_id=pid, invalidated_at="2026-12-12T00:00:00Z",
                       reason="unit test")], self.log)
        after = self.log.read_text()
        self.assertTrue(after.startswith(before))
        st = L.run(("ETH",), self.asof, path=self.log, status=True)
        self.assertEqual(st["invalid"], 1)
        self.assertEqual(st["amendments"], 1)
        # the original prediction line is still intact
        self.assertEqual([x for x in L.read_log(self.log) if x["event"] == "prediction"][0], rows[0])

    def test_06_causality_future_bars_do_not_change_the_record(self):
        # poison every bar after asof with a 40x shift; the frozen record must be identical
        asof = self.days[-1]
        bars, days = L.bars_window("ETH", "2021-12-31")
        self.assertTrue(any(d > asof for d in days))
        pb = {}
        for d in days:
            r = bars[d]
            pb[d] = dict(r) if d <= asof else dict(o=r["o"] * 40, h=r["h"] * 40,
                                                   l=r["l"] * 40, c=r["c"] * 40, v=1.0)
        a = L.build_prediction("ETH", asof, bars, days)
        b = L.build_prediction("ETH", asof, pb, days)
        for key in ("price", "regime", "p_up_d_state", "p_up_d_knn", "target_b_run",
                    "target_m_atr", "target_m_knn", "target_m_ens", "data_hash"):
            self.assertEqual(a[key], b[key], key)

    def test_07_data_hash_depends_only_on_data_up_to_asof(self):
        asof = "2021-03-31"
        b1, d1 = L.bars_window("ETH", asof)
        rows = [dict(day=d, o=b1[d]["o"], h=b1[d]["h"], l=b1[d]["l"], c=b1[d]["c"],
                     v=b1[d].get("v", 0.0)) for d in d1]
        h1 = P.data_hash("ETH", rows, asof)
        b2, d2 = L.bars_window("ETH", "2021-12-31")
        rows2 = [dict(day=d, o=b2[d]["o"], h=b2[d]["h"], l=b2[d]["l"], c=b2[d]["c"],
                      v=b2[d].get("v", 0.0)) for d in d2 if d <= asof]
        self.assertEqual(h1, P.data_hash("ETH", rows2, asof))
        b3, d3 = L.bars_window("ETH", asof)
        rows3 = [dict(day=d, o=b3[d]["o"], h=b3[d]["h"], l=b3[d]["l"], c=b3[d]["c"] * 1.01,
                      v=b3[d].get("v", 0.0)) for d in d3]
        self.assertNotEqual(h1, P.data_hash("ETH", rows3, asof))

    def test_08_regime_is_one_of_five(self):
        rows = L.read_log(self.log)
        for r in rows:
            if r["event"] == "prediction":
                self.assertIn(r["regime"], list(P.REGIMES.values()) + ["NA"])


if __name__ == "__main__":
    unittest.main()
