# -*- coding: utf-8 -*-
"""Step 1: reproduce the closed-form models with the independent engine."""
import sys, time
import numpy as np
import pandas as pd

from indep_engine import build_features, simulate, metrics, curves, read_models, verify_input_hashes, HERE, CLOSURE
from models_indep import build_configs, EXOTIC

pd.set_option("display.width", 220)
pd.set_option("display.max_columns", 40)

t0 = time.time()
h = verify_input_hashes()
print("input hashes ok:", h.ok.all(), "n=", len(h))
F = build_features("bithumb")
print("features built", F["o"].shape, "nan in window o/c:", np.isnan(F["o"][3:]).sum(), np.isnan(F["c"][3:]).sum())
print("S vs RSI>50 mismatch (both defined):", int((F["S_full"] & F["rsi_ok"]).sum()), "vs S:", int(F["S_full"].sum()))
# where S differs from (sma & rsi>50)
diff = (F["S_full"] != (F["sma_ok"] & F["rsi_ok"]))
print("S != (sma20 and RSI>50) rows (full history):", int(diff.sum()), "of", diff.size)
diff_w = diff[-1543:]
print("  inside si grid:", int(diff_w.sum()))

cfg = build_configs(F)
print("closed-form models:", len(cfg), "exotic skipped:", EXOTIC)
cur = curves()
models = read_models()
names = list(cfg)
sig = simulate(F, {k: cfg[k] for k in names})
r_ref = cur[names].to_numpy(float)
r_ref = np.vstack([r_ref[:1] / 1e7 - 1.0, r_ref[1:] / r_ref[:-1] - 1.0])
err = np.abs(sig["r"] - r_ref).max(0)
res = pd.DataFrame({"maxErr": err, "curveErr": np.abs(sig["curve"] - cur[names].to_numpy(float) / 1e7).max(0)}, index=names).sort_values("maxErr", ascending=False)
print(res.head(20).to_string(float_format=lambda x: f"{x:.2e}"))
bad = res[res.maxErr > 1e-7]
print("models with err>1e-7:", len(bad), list(bad.index))
print("elapsed", time.time() - t0)
