"""Regression tests on actual function ASTs; no market data or network needed.
Run: python3 -m unittest phase3_integrity_test -v
These are synthetic code tests, not performance evidence.
"""
import ast
import pathlib
import unittest

HERE = pathlib.Path(__file__).resolve().parent

def load_function(file, name, ns=None):
    tree = ast.parse((HERE / file).read_text())
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name)
    env = dict(ns or {})
    exec(compile(ast.Module(body=[node], type_ignores=[]), file, "exec"), env)
    return env[name]

class Regression(unittest.TestCase):
    def test_calibration_releases_only_confirmed(self):
        class Cal:
            def __init__(self): self.seen = []
            def add(self, *args): self.seen.append(args)
        cal = Cal()
        release = load_function("phase3_run.py", "release_confirmed")
        pending = [(20, ("abs", "m"), 1., 1), (10, ("ext", "m"), -1., 0)]
        pending = release(cal, pending, 9)
        self.assertEqual(len(cal.seen), 0)
        pending = release(cal, pending, 10)
        self.assertEqual(cal.seen, [(("ext", "m"), -1., 0)])
        pending = release(cal, pending, 20)
        self.assertEqual(len(cal.seen), 2)
        self.assertEqual(pending, [])

    def test_previous_same_type(self):
        f = load_function("phase3_shadow_logger.py", "previous_same_type")
        piv = [{"type": "low", "price": 80}, {"type": "high", "price": 110},
               {"type": "low", "price": 90}]
        self.assertEqual(f(piv, 2, 1), 110)
        self.assertEqual(f(piv, 1, -1), 80)

    def test_invalid_and_legacy_not_graded(self):
        f = load_function("phase3_shadow_logger.py", "eligible_predictions", {"MODEL_VERSION": "v2"})
        preds = {"a": {"model_version": "v2"}, "b": {"model_version": "v2"},
                 "c": {"model_version": "v1"}}
        self.assertEqual(set(f(preds, {"b"})), {"a"})

    def test_entry_fee_and_final_liquidation(self):
        f = load_function("phase3_lib.py", "run_spot")
        days = ["a", "b", "c"]
        bars = {d: {"o": 100., "c": 100.} for d in days}
        for w in (1., .5):
            res = f(bars, days, [True, True, False], [False]*3, [w]*3, .01)
            self.assertAlmostEqual(res["curve"]["b"], 1-w*.01)
            final = 1+w*(.99**2-1)
            self.assertAlmostEqual(res["final"], final)
            self.assertAlmostEqual(res["curve"]["c"], final)
            self.assertAlmostEqual(res["mdd"], 1-final)

    def test_live_end_updates_only_final_segment(self):
        ns = {"SEGMENTS": {"BTC": [("old","2011","2017"),("new","2017","2026")]},
              "RATIO_CACHE": {"v":1}, "TRAIN_CACHE": {"v":1}}
        f = load_function("wave_prediction_lib.py", "configure_live_end", ns)
        f("2027")
        self.assertEqual(ns["SEGMENTS"]["BTC"], [("old","2011","2017"),("new","2017","2027")])
        self.assertEqual(ns["RATIO_CACHE"], {})
        self.assertEqual(ns["TRAIN_CACHE"], {})

    def test_all_modified_python_parses(self):
        for file in ("phase3_run.py", "phase3_lib.py", "phase3_shadow_logger.py",
                     "wave_prediction_lib.py", "alltime_fetch.py", "phase3_shadow_logger_test.py"):
            ast.parse((HERE / file).read_text(), filename=file)

if __name__ == "__main__":
    unittest.main()
