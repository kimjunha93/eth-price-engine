"""Stage 1: individual-pair grid backtest (45 pairs x 640 rule combos x 10 z-series = 288,000).

Outputs results/grid_pair_{p:02d}.npz per pair (checkpoint) and results/grid_meta.json.
Usage:  python3 grid.py            (all missing pairs)
        python3 grid.py 0 1 2      (specific pair indices)
        python3 grid.py test       (timing test on pair 0, series 0)
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

from kernels import run_series, NMET

OUT = Path("/workspace/research/pair-trading-backtest")
RES = OUT / "results"

EZ = np.array([1.5, 2.0, 2.5, 3.0])
XZ = np.array([0.0, 0.5])
DIV = np.array([4.0, 4.5])
PL = np.array([0.05, 0.08])
TS = np.array([72.0, 168.0, 336.0, 0.0])   # 0 = no time stop
FEE_SIDE = 0.0005                            # 5bp per side on total capital -> round-trip 0.10%


def combo_table():
    rows = []
    for ei, ez in enumerate(EZ):
        for xi, xz in enumerate(XZ):
            for di, dv in enumerate(DIV):
                for pi, pl in enumerate(PL):
                    for ti, ts in enumerate(TS):
                        for fi in range(5):
                            rows.append((ei, xi, di, pi, ti, fi, ez, xz, dv, pl, ts))
    return pd.DataFrame(rows, columns=["ei", "xi", "di", "pi", "ti", "fi",
                                        "ez", "xz", "div", "ploss", "ts"])


def load_prep():
    d = np.load(RES / "prep.npz", allow_pickle=False)
    return d


def main():
    args = sys.argv[1:]
    d = load_prep()
    N = int(d["N"])
    listed = d["listed"]
    h1e = int(d["B_H1END"]); h2e = int(d["B_H2END"])
    pairs = d["pairs"]
    eval_start = d["eval_start"]
    windows = d["windows"]

    meta = json.loads((RES / "prep_meta.json").read_text())
    pair_names = meta["pairs"]

    if args and args[0] == "test":
        p = 0
        ia, ib = pairs[p]
        ok = np.ascontiguousarray(d["valid"][ia] & d["valid"][ib])
        opA = np.ascontiguousarray(d["opens"][ia].astype(np.float64))
        opB = np.ascontiguousarray(d["opens"][ib].astype(np.float64))
        clA = np.ascontiguousarray(d["closes"][ia].astype(np.float64))
        clB = np.ascontiguousarray(d["closes"][ib].astype(np.float64))
        Fp = np.ascontiguousarray(d["Fpref"][p])
        masks = np.ascontiguousarray(d["masks"][p])
        z = np.ascontiguousarray(d["z_all"][p, 0].astype(np.float64))
        t0 = time.time()
        out = run_series(z, ok, opA, opB, clA, clB, Fp, masks, int(eval_start[p]), N, h1e, h2e,
                         FEE_SIDE, EZ, XZ, DIV, PL, TS)
        print("compile+run 1 series:", time.time() - t0, "s; shape", out.shape)
        t0 = time.time()
        out2 = run_series(z, ok, opA, opB, clA, clB, Fp, masks, int(eval_start[p]), N, h1e, h2e,
                          FEE_SIDE, EZ, XZ, DIV, PL, TS)
        print("2nd run 1 series:", time.time() - t0, "s")
        print("sample n trades:", np.percentile(out[:, 0], [0, 25, 50, 75, 100]))
        print("sample avg net (first 5):", out[:5, 3] / np.maximum(out[:5, 0], 1))
        return

    todo = [int(a) for a in args] if args else list(range(len(pairs)))
    ct = combo_table()
    t_all = time.time()
    for p in todo:
        fp = RES / f"grid_pair_{p:02d}.npz"
        if fp.exists() and not args:
            continue
        t0 = time.time()
        ia, ib = pairs[p]
        ok = np.ascontiguousarray(d["valid"][ia] & d["valid"][ib])
        opA = np.ascontiguousarray(d["opens"][ia].astype(np.float64))
        opB = np.ascontiguousarray(d["opens"][ib].astype(np.float64))
        clA = np.ascontiguousarray(d["closes"][ia].astype(np.float64))
        clB = np.ascontiguousarray(d["closes"][ib].astype(np.float64))
        Fp = np.ascontiguousarray(d["Fpref"][p])
        masks = np.ascontiguousarray(d["masks"][p])
        starts = int(eval_start[p])
        allout = np.zeros((10, 640, NMET), np.float64)
        for s in range(10):
            z = np.ascontiguousarray(d["z_all"][p, s].astype(np.float64))
            out = run_series(z, ok, opA, opB, clA, clB, Fp, masks, starts, N, h1e, h2e,
                             FEE_SIDE, EZ, XZ, DIV, PL, TS)
            allout[s] = out
        np.savez(fp, out=allout, pair=p, start=starts)
        print(f"[{p:02d}] {pair_names[p]:9s} done in {time.time()-t0:.1f}s  "
              f"n_trades med={np.median(allout[:, :, 0]):.0f}  best EV={np.max(allout[:, :, 3]/np.maximum(allout[:,:,0],1)):.4%}",
              flush=True)
    print("all done", time.time() - t_all)


if __name__ == "__main__":
    main()
