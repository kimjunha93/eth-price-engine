"""Stage 2: assemble individual-pair grid results -> metrics table + FDR."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

OUT = Path("/workspace/research/pair-trading-backtest")
RES = OUT / "results"

EZ = [1.5, 2.0, 2.5, 3.0]
XZ = [0.0, 0.5]
DIV = [4.0, 4.5]
PL = [0.05, 0.08]
TS = [72.0, 168.0, 336.0, 0.0]
TS_LAB = ["72h", "168h", "336h", "none"]
FILTERS = ["all", "corr30", "corr60", "adf30", "adf60"]
MODELS = ["ratio", "beta"]
WINDOWS = [72, 120, 240, 480, 720]

T_END = pd.Timestamp("2026-12-24", tz="UTC")
EVAL0 = pd.Timestamp("2020-01-01", tz="UTC")
H1_END = pd.Timestamp("2023-01-01", tz="UTC")
H2_END = pd.Timestamp("2024-01-01", tz="UTC")


def bh_fdr(p):
    p = np.asarray(p, float)
    q = np.full_like(p, np.nan)
    m = np.isfinite(p)
    pv = p[m]
    n = len(pv)
    if n == 0:
        return q
    order = np.argsort(pv)
    ranked = pv[order] * n / np.arange(1, n + 1)
    ranked = np.minimum.accumulate(ranked[::-1])[::-1]
    ranked = np.minimum(ranked, 1.0)
    out = np.empty(n)
    out[order] = ranked
    q[m] = out
    return q


def build_table():
    meta = json.loads((RES / "prep_meta.json").read_text())
    pair_names = meta["pairs"]
    diag = pd.read_csv(RES / "pair_diagnostics.csv")
    pieces = []
    for p in range(45):
        d = np.load(RES / f"grid_pair_{p:02d}.npz")
        out = d["out"]           # (10 series, 640 combos, 18 metrics)
        start_idx = int(d["start"])
        start_ts = pd.Timestamp("2019-01-01", tz="UTC") + pd.Timedelta(hours=start_idx)
        yrs_total = (T_END - start_ts).days / 365.25
        yrs_h1 = (H1_END - start_ts).days / 365.25
        yrs_h2 = (H2_END - H1_END).days / 365.25
        yrs_etf = (T_END - H2_END).days / 365.25
        # combo table
        rows = []
        for s in range(10):
            m = MODELS[s // 5]; w = WINDOWS[s % 5]
            for c in range(640):
                q = c
                fi = q % 5; q //= 5
                ti = q % 4; q //= 4
                pi = q % 2; q //= 2
                di = q % 2; q //= 2
                xi = q % 2; q //= 2
                ei = q % 4
                rows.append((s, m, w, EZ[ei], XZ[xi], DIV[di], PL[pi], TS[ti], fi))
        ct = pd.DataFrame(rows, columns=["s", "model", "W", "ez", "xz", "div", "ploss", "ts", "fi"])
        flat = out.reshape(6400, 18)
        df = pd.DataFrame(flat, columns=["n", "wins", "sum_log", "sum_net", "sumsq", "sum_gross",
                                          "sum_fund", "sum_hours", "n1", "sl1", "n2", "sl2",
                                          "n3", "sl3", "mdd", "worst", "maxh", "nlong"])
        df = pd.concat([ct, df], axis=1)
        df["pair"] = pair_names[p]
        df["p_idx"] = p
        df["start"] = str(start_ts.date())
        df["yrs_total"] = yrs_total
        df["yrs_h1"] = yrs_h1
        df["yrs_h2"] = yrs_h2
        df["yrs_etf"] = yrs_etf
        pieces.append(df)
    g = pd.concat(pieces, ignore_index=True)
    g["filter"] = g["fi"].map(lambda k: FILTERS[k])
    g["ts_lab"] = g["ts"].map(lambda k: TS_LAB[int(np.where(np.array(TS) == k)[0][0])])
    g["win_rate"] = g["wins"] / g["n"].replace(0, np.nan)
    g["avg_net"] = g["sum_net"] / g["n"].replace(0, np.nan)
    g["avg_gross"] = g["sum_gross"] / g["n"].replace(0, np.nan)
    g["avg_fund"] = g["sum_fund"] / g["n"].replace(0, np.nan)
    g["avg_hours"] = g["sum_hours"] / g["n"].replace(0, np.nan)
    var = (g["sumsq"] / g["n"].replace(0, np.nan) - g["avg_net"] ** 2).clip(lower=0)
    g["std_net"] = np.sqrt(var)
    with np.errstate(divide="ignore", invalid="ignore"):
        g["t_stat"] = g["avg_net"] / (g["std_net"] / np.sqrt(g["n"]))
    g["p_val"] = np.where(g["n"] >= 5, stats.t.sf(g["t_stat"].fillna(0), df=np.maximum(g["n"] - 1, 1)), np.nan)
    g["p_val"] = np.where(g["avg_net"] > 0, g["p_val"], np.where(np.isfinite(g["p_val"]), 1.0, np.nan))
    g["q_val"] = bh_fdr(g["p_val"].to_numpy())
    g["cagr"] = np.exp(g["sum_log"] / g["yrs_total"]) - 1
    g["cagr_h1"] = np.where(g["n1"] > 0, np.exp(g["sl1"] / g["yrs_h1"]) - 1, 0.0)
    g["cagr_h2"] = np.where(g["n2"] > 0, np.exp(g["sl2"] / g["yrs_h2"]) - 1, 0.0)
    g["cagr_etf"] = np.where(g["n3"] > 0, np.exp(g["sl3"] / g["yrs_etf"]) - 1, 0.0)
    g["total_ret"] = np.exp(g["sum_log"]) - 1
    g["trades_per_year"] = g["n"] / g["yrs_total"]
    g["days_per_trade"] = 365.25 / g["trades_per_year"]
    g.to_parquet(RES / "grid_all.parquet") if False else g.to_pickle(RES / "grid_all.pkl")
    return g


if __name__ == "__main__":
    g = build_table()
    print("rows", len(g), "pairs", g.pair.nunique())
    print("n>=5:", (g.n >= 5).sum(), " avg_net>0:", (g.avg_net > 0).sum())
    print("FDR q<0.05:", (g.q_val < 0.05).sum(), " q<0.10:", (g.q_val < 0.10).sum(), " q<0.25:", (g.q_val < 0.25).sum())
    print("\n-- avg_net quantiles (%) --")
    print((g.avg_net.quantile([.01, .05, .25, .5, .75, .95, .99]) * 100).round(4))
    print("\n-- top 15 by avg_net (n>=30) --")
    cols = ["pair", "model", "W", "ez", "xz", "div", "ploss", "ts_lab", "filter", "n", "win_rate",
            "avg_net", "avg_gross", "avg_fund", "avg_hours", "t_stat", "q_val", "cagr", "cagr_h1", "cagr_h2", "cagr_etf", "mdd"]
    t = g[g.n >= 30].sort_values("avg_net", ascending=False).head(15)[cols]
    print(t.to_string(index=False, float_format=lambda x: f"{x:.4f}"))
    print("\n-- top 15 by q_val --")
    t2 = g[g.n >= 30].sort_values("q_val").head(15)[cols]
    print(t2.to_string(index=False, float_format=lambda x: f"{x:.4f}"))
    print("\n-- top 15 by cagr (n>=30) --")
    t3 = g[g.n >= 30].sort_values("cagr", ascending=False).head(15)[cols]
    print(t3.to_string(index=False, float_format=lambda x: f"{x:.4f}"))
