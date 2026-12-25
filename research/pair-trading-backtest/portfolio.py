"""Stage 3: basket portfolio simulation (45 pairs monitored, max K concurrent pairs).

Templates = 2 models x 5 windows x 4 ez x 2 xz x 2 div x 2 ploss x 4 ts x 5 filter = 6,400
x K in {3, 5} -> 12,800 portfolio simulations.

Outputs results/portfolio_all.pkl (one row per template-K) + results/portfolio_curves_*.npz for shortlist.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

from kernels import sim_portfolio, run_portfolio_batch, NMET_P

OUT = Path("/workspace/research/pair-trading-backtest")
RES = OUT / "results"

EZ = np.array([1.5, 2.0, 2.5, 3.0])
XZ = np.array([0.0, 0.5])
DIV = np.array([4.0, 4.5])
PL = np.array([0.05, 0.08])
TS = np.array([72.0, 168.0, 336.0, 0.0])
FILTERS = ["all", "corr30", "corr60", "adf30", "adf60"]
MODELS = ["ratio", "beta"]
WINDOWS = [72, 120, 240, 480, 720]
KS = np.array([3, 5])
FEE_SIDE = 0.0005


def decode_rules(c):
    """64 rule sims: idx = ((((xi*2 + di)*2 + pi)*4 + ti)*2 + ki)"""
    ki = c % 2; q = c // 2
    ti = q % 4; q //= 4
    pi = q % 2; q //= 2
    di = q % 2; q //= 2
    xi = q % 2
    return xi, di, pi, ti, ki


def main():
    args = sys.argv[1:]
    d = np.load(RES / "prep.npz", allow_pickle=False)
    N = int(d["N"])
    h1e = int(d["B_H1END"]); h2e = int(d["B_H2END"])
    pairs = d["pairs"]
    eval_start = d["eval_start"]
    meta = json.loads((RES / "prep_meta.json").read_text())
    pair_names = meta["pairs"]

    valid = d["valid"]; opens = d["opens"]; closes = d["closes"]
    npairs = len(pairs)
    okmat = np.zeros((npairs, N), bool)
    opA = np.zeros((npairs, N)); opB = np.zeros((npairs, N)); clA = np.zeros((npairs, N)); clB = np.zeros((npairs, N))
    for p, (ia, ib) in enumerate(pairs):
        okmat[p] = valid[ia] & valid[ib]
        opA[p] = opens[ia]; opB[p] = opens[ib]; clA[p] = closes[ia]; clB[p] = closes[ib]
    oknext = np.zeros((npairs, N), bool)
    oknext[:, :-1] = okmat[:, 1:]
    Fpmat = np.ascontiguousarray(d["Fpref"][:, :N + 1].astype(np.float64))   # (45, N+1)
    masks_all = d["masks"]     # (45, 5, N) bool

    start_i = int(d["B_EVAL0"])
    end_i = N
    day_end = (np.arange(N) % 24 == 23)
    n_days = int(day_end[start_i:end_i].sum())
    d_h1 = (pd.Timestamp("2023-01-01") - pd.Timestamp("2020-01-01")).days
    d_h2 = (pd.Timestamp("2024-01-01") - pd.Timestamp("2020-01-01")).days
    yrs_total = (pd.Timestamp("2026-12-24") - pd.Timestamp("2020-01-01")).days / 365.25
    yrs1 = (pd.Timestamp("2023-01-01") - pd.Timestamp("2020-01-01")).days / 365.25
    yrs2 = (pd.Timestamp("2024-01-01") - pd.Timestamp("2023-01-01")).days / 365.25
    yrs3 = (pd.Timestamp("2026-12-24") - pd.Timestamp("2024-01-01")).days / 365.25
    print("n_days", n_days, "d_h1", d_h1, "d_h2", d_h2, "yrs", yrs_total, yrs1, yrs2, yrs3)

    t_start = time.time()
    rows = []
    for mi, m in enumerate(MODELS):
        for wi, w in enumerate(WINDOWS):
            s = mi * 5 + wi
            zmat = np.ascontiguousarray(d["z_all"][:, s, :].astype(np.float64))
            zm = np.abs(zmat)
            for ei, ez in enumerate(EZ):
                for fi, fname in enumerate(FILTERS):
                    # ---- build entry event CSR for this (series, ez, filter)
                    t_parts = []; p_parts = []; a_parts = []
                    for p in range(npairs):
                        cand = (zm[p] >= ez) & masks_all[p, fi] & okmat[p] & oknext[p]
                        cand[:eval_start[p]] = False
                        cand[end_i - 1] = False
                        tt = np.flatnonzero(cand)
                        if len(tt):
                            t_parts.append(tt.astype(np.int32))
                            p_parts.append(np.full(len(tt), p, np.int32))
                            a_parts.append(zm[p, tt].astype(np.float32))
                    if t_parts:
                        ev_t = np.concatenate(t_parts); ev_p = np.concatenate(p_parts); ev_a = np.concatenate(a_parts)
                        order = np.lexsort((-ev_a, ev_t))
                        ev_pair = np.ascontiguousarray(ev_p[order])
                        ev_off = np.zeros(N + 1, np.int64)
                        cnt = np.bincount(ev_t, minlength=N)
                        ev_off[1:] = np.cumsum(cnt)
                    else:
                        ev_pair = np.zeros(1, np.int32)
                        ev_off = np.zeros(N + 1, np.int64)
                    nev = int(ev_off[N])
                    t0 = time.time()
                    out = run_portfolio_batch(
                        zmat, okmat, opA, opB, clA, clB, Fpmat, ev_pair, ev_off,
                        N, start_i, end_i, h1e, h2e, XZ, DIV, PL, TS, KS, FEE_SIDE, 1.0,
                        day_end, n_days, d_h1, d_h2, yrs_total, yrs1, yrs2, yrs3)
                    dt = time.time() - t0
                    for c in range(out.shape[0]):
                        xi, di, pi, ti, ki = decode_rules(c)
                        rows.append((s, m, w, ez, XZ[xi], DIV[di], PL[pi], TS[ti], fname, int(KS[ki]),
                                     nev, dt, *out[c]))
                    print(f"{m:5s} W={w:3d} ez={ez} f={fname:6s} nev={nev:7d} sims=64 {dt:.1f}s", flush=True)
    cols = ["s", "model", "W", "ez", "xz", "div", "ploss", "ts", "filter", "K", "nev", "dt"]
    mcols = ["n", "wins", "sum_net", "sumsq", "sum_gross", "sum_fund", "sum_hours", "final_eq",
             "cagr", "mdd", "cagr_h1", "cagr_h2", "cagr_etf", "n1", "n2", "n3",
             "avg_open", "max_open", "days_with", "worst", "maxh", "sharpe", "d_t", "eq1", "eq2", "totloss"]
    df = pd.DataFrame(rows, columns=cols + mcols)
    df.to_pickle(RES / "portfolio_all.pkl")
    print("total time", time.time() - t_start, "rows", len(df))


if __name__ == "__main__":
    main()
