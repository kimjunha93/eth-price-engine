"""Assemble final tables: BH-FDR, shortlists, replay validation, bootstrap, results.json."""
from __future__ import annotations

import json
import time
import numpy as np
import pandas as pd
from scipy import stats

from common import bh_fdr, RES, OUT, SYMBOLS, TP_SL, TS, FEE_MKT, FEE_LMT
import analysis as AN

pd.set_option("display.width", 340)
pd.set_option("display.max_columns", 80)

t0 = time.time()

# ------------------------------------------------------------------ 1. load grids
a1 = pd.concat([pd.read_csv(RES / "axis1_partial_c0.csv"), pd.read_csv(RES / "axis1_partial_c1.csv")],
               ignore_index=True)
a2 = pd.read_csv(RES / "axis2_variants.csv")
m2 = a2[a2.fee == "mkt"].copy().reset_index(drop=True)
l2 = a2[a2.fee == "lmt"].copy().reset_index(drop=True)
assert len(a1) == 19776 and len(m2) == 288 and len(l2) == 288

# global BH-FDR across all primary tests (axis1 p_cluster, axis2 p_abs)
p_all = np.r_[a1["p_cluster"].to_numpy(float), m2["p_abs"].to_numpy(float)]
q_all = bh_fdr(p_all)
a1["q_global"] = q_all[:len(a1)]
m2["q_global"] = q_all[len(a1):]
a1["q_axis1"] = bh_fdr(a1["p_cluster"].to_numpy(float))
m2["q_axis2"] = bh_fdr(m2["p_abs"].to_numpy(float))
m2["q_xs_axis2"] = bh_fdr(m2["p_xs"].to_numpy(float))
# lmt fee variant: attach q from m2 order (same variant order) for completeness
l2["q_global"] = m2["q_global"].to_numpy(float)

# axis-2 identifiers
def a2_key(r):
    return f"P{r.period}_ph{r.phase}_L{r.L}_{r.direction}_N{r.N}_{r.filt}"
for d in (m2, l2):
    d["key"] = d.apply(a2_key, axis=1)
a1["key"] = (a1["trigger"] + " | " + a1["regime"] + " | P" + a1["P"].astype(str) + " | " + a1["exit"])

a1.to_csv(RES / "axis1_variants.csv", index=False)
m2.to_csv(RES / "axis2_variants_mkt.csv", index=False)
l2.to_csv(RES / "axis2_variants_lmt.csv", index=False)

# ------------------------------------------------------------------ 2. summary numbers
def band_mask_a1(df, lo=1.5, hi=4.0):
    return (df["days_per_trade_main"] >= lo) & (df["days_per_trade_main"] <= hi)

in_band_1 = a1[band_mask_a1(a1)].copy()
in_band_23_1 = a1[(a1["days_per_trade_main"] >= 2.0) & (a1["days_per_trade_main"] <= 3.0)].copy()
in_band_2 = m2[m2["period"].isin([2, 3])].copy()

summary = {
    "meta": {
        "run_date_kst": "2026-12-25",
        "data": "Binance spot 1h (10 majors: BTC,ETH,XRP,SOL,DOGE,ADA,AVAX,LINK,TRX,BCH) listing~2026-12-23 23:00 UTC; "
                "65,440 coin-hours up to 81,852 per coin; same cache as research/v7-close-hour-study/data",
        "axis1_eval": "2017-08-17 04:00 UTC ~ 2026-12-24 00:00 UTC (9.35y, full history per coin as listed)",
        "axis2_eval": "2020-01-01 ~ 2026-12-23 UTC (7.0y; 8 coins early 2020, SOL 2020-08-11 / AVAX 2020-09-22 join as listed)",
        "splits": "전반기 2020-01-01~2022-12-31 / 후반기 2023-01-01~2026-12-23 / ETF 이후 2024-01-01~2026-12-23",
        "fees": "primary: market 9bp per side = 0.18% round trip (incl. ~5bp slippage); sensitivity: limit/VIP 4bp per side = 0.08% round trip",
        "n_variants_axis1": int(len(a1)), "n_variants_axis2": int(len(m2)),
        "n_variants_total_primary": int(len(a1) + len(m2)),
        "n_runs_including_fee_sensitivity": int(len(a1) + 2 * len(m2)),
        "axis1_grid": "103 triggers x 4 regimes x 3 position limits x 16 exits = 19,776",
        "axis2_grid": "6 schedules (1d x1, 2d x2 phases, 3d x3 phases) x 2 lookback x 2 directions x 3 N x 4 cash filters = 288",
    },
    "axis1": {},
    "axis2": {},
}

a1_pos = a1[a1["EV_mkt"] > 0]
axis1_s = {
    "n": int(len(a1)),
    "n_ev_pos_mkt": int((a1["EV_mkt"] > 0).sum()),
    "n_ev_pos_lmt": int((a1["EV_lmt"] > 0).sum()),
    "ev_quantiles": {str(q): float(a1["EV_mkt"].quantile(q)) for q in (0.01, 0.05, 0.25, 0.5, 0.75, 0.95, 0.99)},
    "n_q_lt_005": int((a1["q_global"] < 0.05).sum()),
    "n_q_lt_005_ev_pos": int(((a1["q_global"] < 0.05) & (a1["EV_mkt"] > 0)).sum()),
    "n_q_lt_005_ev_pos_both_halves": int(((a1["q_global"] < 0.05) & (a1["EV_mkt"] > 0) & (a1["cagr_h1"] > 0) & (a1["cagr_h2"] > 0)).sum()),
    "n_q_lt_005_ev_pos_all3": int(((a1["q_global"] < 0.05) & (a1["EV_mkt"] > 0) & (a1["cagr_h1"] > 0) & (a1["cagr_h2"] > 0) & (a1["cagr_etf"] > 0)).sum()),
    "band_1_5_4d": {
        "n": int(len(in_band_1)),
        "ev_pos_mkt": int((in_band_1["EV_mkt"] > 0).sum()),
        "ev_pos_lmt": int((in_band_1["EV_lmt"] > 0).sum()),
        "cagr_main_pos": int((in_band_1["cagr_main"] > 0).sum()),
        "q_lt_005": int((in_band_1["q_global"] < 0.05).sum()),
        "q_lt_005_ev_pos": int(((in_band_1["q_global"] < 0.05) & (in_band_1["EV_mkt"] > 0)).sum()),
        "best_ev_mkt": float(in_band_1["EV_mkt"].max()),
        "median_ev_mkt": float(in_band_1["EV_mkt"].median()),
        "best_cagr_main": float(in_band_1["cagr_main"].max()),
        "median_cagr_main": float(in_band_1["cagr_main"].median()),
    },
    "band_2_3d": {
        "n": int(len(in_band_23_1)),
        "ev_pos_mkt": int((in_band_23_1["EV_mkt"] > 0).sum()),
        "ev_pos_lmt": int((in_band_23_1["EV_lmt"] > 0).sum()),
        "cagr_main_pos": int((in_band_23_1["cagr_main"] > 0).sum()),
        "best_ev_mkt": float(in_band_23_1["EV_mkt"].max()),
        "median_ev_mkt": float(in_band_23_1["EV_mkt"].median()),
        "best_cagr_main": float(in_band_23_1["cagr_main"].max()),
        "median_cagr_main": float(in_band_23_1["cagr_main"].median()),
    },
    "by_regime_median_ev": a1.groupby("regime")["EV_mkt"].median().round(5).to_dict(),
    "by_family_median_ev": a1.groupby("family")["EV_mkt"].median().round(5).to_dict(),
    "by_family_n": a1.groupby("family")["EV_mkt"].size().to_dict(),
    "by_exit_median_ev": a1.groupby("exit")["EV_mkt"].median().round(5).to_dict(),
    "by_P_median_ev": a1.groupby("P")["EV_mkt"].median().round(5).to_dict(),
}
summary["axis1"] = axis1_s

# axis-2 summary
def a2_summary(df):
    out = {
        "n": int(len(df)),
        "cagr_median": float(df["cagr_full"].median()),
        "cagr_best": float(df["cagr_full"].max()),
        "ev_pos": int((df["EV"] > 0).sum()),
        "ev_excess_pos": int((df["EV_excess"] > 0).sum()),
        "q_lt_005_abs": int((df["q_global"] < 0.05).sum()),
        "q_lt_005_xs": int((df["q_xs_axis2"] < 0.05).sum()),
        "both_halves_pos": int(((df["cagr_h1"] > 0) & (df["cagr_h2"] > 0)).sum()),
        "all3_pos": int(((df["cagr_h1"] > 0) & (df["cagr_h2"] > 0) & (df["cagr_etf"] > 0)).sum()),
        "etf_pos": int((df["cagr_etf"] > 0).sum()),
    }
    return out

axis2_s = {
    "all": a2_summary(m2),
    "by_period": {str(k): a2_summary(m2[m2.period == k]) for k in (1, 2, 3)},
    "by_direction": {k: a2_summary(m2[m2.direction == k]) for k in ("mom", "rev")},
    "by_filter": {k: a2_summary(m2[m2.filt == k]) for k in ("none", "btc_sma20", "all_neg", "or")},
    "by_lookback": {str(k): a2_summary(m2[m2.L == k]) for k in (1, 2)},
    "by_N": {str(k): a2_summary(m2[m2.N == k]) for k in (1, 2, 3)},
}
# mean EV / EV_excess per group
axis2_s["group_means"] = {
    "by_period": {str(k): {"mean_EV": float(m2[m2.period == k]["EV"].mean()),
                           "mean_EV_excess": float(m2[m2.period == k]["EV_excess"].mean()),
                           "median_cagr": float(m2[m2.period == k]["cagr_full"].median())} for k in (1, 2, 3)},
    "by_direction": {k: {"mean_EV": float(m2[m2.direction == k]["EV"].mean()),
                         "mean_EV_excess": float(m2[m2.direction == k]["EV_excess"].mean()),
                         "median_cagr": float(m2[m2.direction == k]["cagr_full"].median())} for k in ("mom", "rev")},
    "by_filter": {k: {"mean_EV": float(m2[m2.filt == k]["EV"].mean()),
                      "mean_EV_excess": float(m2[m2.filt == k]["EV_excess"].mean()),
                      "median_cagr": float(m2[m2.filt == k]["cagr_full"].median())} for k in ("none", "btc_sma20", "all_neg", "or")},
}
summary["axis2"] = axis2_s

bh = json.load(open(RES / "axis2_benchmarks.json"))
summary["benchmarks_2020_2026"] = bh

# ------------------------------------------------------------------ 3. shortlists
cols1 = ["trigger", "regime", "P", "exit", "n_trades", "n_trades_main", "days_per_trade", "days_per_trade_main",
         "win_mkt", "win_lmt", "EV_mkt", "EV_lmt", "cagr_full", "cagr_main", "cagr_h1", "cagr_h2", "cagr_etf",
         "mdd_realized", "p_cluster", "q_global"]
cols2 = ["period", "phase", "L", "direction", "N", "filt", "n_rebal", "rebal_per_month", "chg_legs_per_month",
         "avg_turnover", "win", "EV", "EV_excess", "cagr_full", "cagr_h1", "cagr_h2", "cagr_etf", "mdd", "sharpe",
         "p_abs", "p_xs", "q_global", "q_xs_axis2"]

# in-band (2~3 day) candidates: axis2 period 2/3 + axis1 main-window 1.5~4 days
band = []
for _, r in m2[m2.period.isin([2, 3])].iterrows():
    band.append({"axis": 2, "key": r["key"], "days_per_trade": float(r["period"]), "cagr_2020_2026": float(r["cagr_full"]),
                 "EV_pct": float(r["EV"] * 100), "EV_excess_pct": float(r["EV_excess"] * 100),
                 "cagr_h1": float(r["cagr_h1"]), "cagr_h2": float(r["cagr_h2"]), "cagr_etf": float(r["cagr_etf"]),
                 "mdd": float(r["mdd"]), "p_abs": float(r["p_abs"]), "q": float(r["q_global"]),
                 "p_xs": float(r["p_xs"]), "q_xs": float(r["q_xs_axis2"])})
for _, r in in_band_1.iterrows():
    band.append({"axis": 1, "key": r["key"], "days_per_trade": float(r["days_per_trade_main"]),
                 "cagr_2020_2026": float(r["cagr_main"]), "EV_pct": float(r["EV_mkt"] * 100),
                 "EV_excess_pct": np.nan, "cagr_h1": float(r["cagr_h1"]), "cagr_h2": float(r["cagr_h2"]),
                 "cagr_etf": float(r["cagr_etf"]), "mdd": float(r["mdd_realized"]), "p_abs": float(r["p_cluster"]),
                 "q": float(r["q_global"]), "p_xs": np.nan, "q_xs": np.nan})
band = pd.DataFrame(band).sort_values("cagr_2020_2026", ascending=False).reset_index(drop=True)
band.to_csv(RES / "shortlist_in_band.csv", index=False)

# ------------------------------------------------------------------ 4. replay validation (axis 1)
R = AN.Axis1Replay()
grid0 = int(R.grid[0])

def replay_validate(trigger, regime, P, tp, sl, T, do_boot=True):
    sim = R.replay(trigger, regime, P, tp, sl, T)
    eqd = R.daily_equity(sim)
    bs = R.boundary_stats(sim, eqd)
    bm = R.ew_benchmark_per_trade(sim)
    exc = sim["ret"] - bm
    te, pe, ne = AN.cluster_day_test(sim["entry"], sim["ret"], grid0)
    tx, px, nx = AN.cluster_day_test(sim["entry"], exc, grid0)
    out = {
        "trigger": trigger, "regime": regime, "P": P, "tp": tp, "sl": sl, "T": T,
        "n_trades": int(sim["n"]), "n_trades_main": int(np.sum(sim["entry"] >= R.B["2020"])),
        "EV_mkt": float(sim["ret"].mean()), "win_mkt": float((sim["ret"] > 0).mean()),
        "eq_end": float(sim["eq"]),
        "cagr_full": bs["cagr_full"], "cagr_main": bs["cagr_main"], "cagr_h1": bs["cagr_h1"],
        "cagr_h2": bs["cagr_h2"], "cagr_etf": bs["cagr_etf"],
        "mdd_daily_mtm": bs["mdd"], "mdd_realized": float(sim["mdd_realized"]),
        "EW_bench_mean": float(np.nanmean(bm)), "excess_mean": float(np.nanmean(exc)),
        "t_excess": tx, "p_excess": px, "n_days_excess": nx,
        "t_abs": te, "p_abs": pe,
    }
    if do_boot:
        b5 = AN.block_bootstrap_cagr(eqd, block=5, B=5000, seed=42)
        b20 = AN.block_bootstrap_cagr(eqd, block=20, B=2000, seed=43)
        out["boot5_p_le0"] = b5["p_le0"]; out["boot5_ci_lo"] = b5["ci_lo"]; out["boot5_ci_hi"] = b5["ci_hi"]
        out["boot20_p_le0"] = b20["p_le0"]
    return out, eqd

# 4a. systematic excess test for all FDR-pass positive-EV axis-1 variants
fdr_pos = a1[(a1["q_global"] < 0.05) & (a1["EV_mkt"] > 0)].copy()
exc_rows = []
for i, r in fdr_pos.iterrows():
    try:
        v, _ = replay_validate(r["trigger"], r["regime"], int(r["P"]), float(r["tp"]), float(r["sl"]), int(r["T"]), do_boot=False)
        exc_rows.append({"trigger": r["trigger"], "regime": r["regime"], "P": int(r["P"]), "exit": r["exit"],
                         "EV_mkt": r["EV_mkt"], "excess_mean": v["excess_mean"], "p_excess": v["p_excess"],
                         "EW_bench_mean": v["EW_bench_mean"], "n_trades": v["n_trades"],
                         "mdd_daily_mtm": v["mdd_daily_mtm"], "cagr_main": v["cagr_main"]})
    except Exception as e:  # noqa
        print("replay fail", r["trigger"], e)
ex_df = pd.DataFrame(exc_rows)
ex_df["q_excess_in_subset"] = bh_fdr(ex_df["p_excess"].to_numpy(float))
ex_df.to_csv(RES / "axis1_fdr_pass_excess.csv", index=False)
summary["axis1"]["fdr_pass_excess"] = {
    "n": int(len(ex_df)),
    "excess_pos": int((ex_df["excess_mean"] > 0).sum()),
    "excess_p_lt_005": int((ex_df["p_excess"] < 0.05).sum()),
    "excess_q_subset_lt_005": int((ex_df["q_excess_in_subset"] < 0.05).sum()),
    "median_EW_bench_mean": float(ex_df["EW_bench_mean"].median()),
    "median_excess_mean": float(ex_df["excess_mean"].median()),
}
print("excess systematic:", summary["axis1"]["fdr_pass_excess"])

# 4b. shortlisted axis-1 candidates: full validation (bootstrap, etc.)
sel1 = [
    ("drop12h_-10pct+rsi<=20", "btc_sma200", 2, 0.03, 0.02, 12),
    ("drop4h_-7pct+rsi<=20", "btc_sma200", 3, 0.03, 0.02, 12),
    ("drop12h_-10pct+rsi<=20", "btc_sma200", 3, 0.03, 0.02, 6),
    ("drop4h_-7pct+rsi<=20", "btc_sma200", 3, 0.03, 0.02, 6),
    ("drop4h_-10pct+bbz<=-2.5", "btc24>-3%", 2, 0.04, 0.03, 24),
    ("drop4h_-7pct+bbz<=-2.5", "btc24>-3%", 1, 0.04, 0.03, 12),
    ("drop4h_-7pct+bbz<=-2.0", "all", 2, 0.04, 0.03, 6),
    ("drop12h_-7pct+bbz<=-2.5", "all", 2, 0.04, 0.03, 6),
    ("drop12h_-7pct+rsi<=25", "btc_sma200", 3, 0.03, 0.02, 6),
    ("drop12h_-7pct+bbz<=-2.5", "btc_sma200", 2, 0.04, 0.03, 6),
]
val1 = []
eq_store = {}
for k, (trig, reg, P, tp, sl, T) in enumerate(sel1):
    v, eqd = replay_validate(trig, reg, P, tp, sl, T, do_boot=True)
    key = f"{trig} | {reg} | P{P} | TP{int(tp*100)}%/SL-{int(sl*100)}%/T{T}h"
    v["key"] = key
    # look up grid q
    row = a1[(a1["trigger"] == trig) & (a1["regime"] == reg) & (a1["P"] == P) & (a1["tp"] == tp) & (a1["sl"] == sl) & (a1["T"] == T)]
    if len(row):
        v["q_global"] = float(row["q_global"].iloc[0]); v["p_cluster_grid"] = float(row["p_cluster"].iloc[0])
    val1.append(v)
    eq_store[key] = eqd
    print(f"V1[{k}] {key}: n={v['n_trades']} EV={v['EV_mkt']*100:.3f}% mainCAGR={v['cagr_main']*100:.2f}% "
          f"MTM_MDD={v['mdd_daily_mtm']*100:.1f}% excess={v['excess_mean']*100:.3f}% p_exc={v['p_excess']:.3f} "
          f"boot p0={v['boot5_p_le0']:.3f} q={v.get('q_global', np.nan):.4f}")
val1_df = pd.DataFrame(val1)
val1_df.to_csv(RES / "shortlist_axis1_validation.csv", index=False)

# save daily equity for validated axis-1 candidates (for chart)
pd.DataFrame({k: v for k, v in eq_store.items()}).to_csv(RES / "shortlist_axis1_equity.csv.gz", compression="gzip")

# ------------------------------------------------------------------ 5. axis-2 shortlist validation (bootstrap from saved curves)
cv = pd.read_csv(RES / "axis2_curves.csv.gz", index_col=0, parse_dates=True)
sel2_keys = ["P3_ph2_L1_mom_N1_btc_sma20", "P3_ph2_L1_mom_N2_btc_sma20", "P3_ph2_L2_mom_N1_btc_sma20",
             "P3_ph2_L1_mom_N2_or", "P3_ph0_L2_mom_N1_btc_sma20", "P3_ph0_L2_mom_N1_none",
             "P2_ph1_L2_mom_N1_or", "P2_ph0_L2_mom_N1_btc_sma20", "P1_ph0_L2_mom_N1_or",
             "P3_ph1_L1_mom_N1_btc_sma20", "P3_ph0_L1_mom_N1_btc_sma20", "P3_ph2_L1_mom_N1_none"]
val2 = []
for k in sel2_keys:
    r = m2[m2["key"] == k].iloc[0]
    eqd = cv[k]
    b5 = AN.block_bootstrap_cagr(eqd, block=5, B=5000, seed=42)
    b20 = AN.block_bootstrap_cagr(eqd, block=20, B=2000, seed=43)
    val2.append({"key": k, "period": int(r.period), "phase": int(r.phase), "L": int(r.L), "direction": r.direction,
                 "N": int(r.N), "filt": r.filt, "n_rebal": int(r.n_rebal),
                 "win": float(r.win), "EV": float(r.EV), "EV_excess": float(r.EV_excess),
                 "cagr_full": float(r.cagr_full), "cagr_h1": float(r.cagr_h1), "cagr_h2": float(r.cagr_h2),
                 "cagr_etf": float(r.cagr_etf), "mdd": float(r.mdd), "sharpe": float(r.sharpe),
                 "p_abs": float(r.p_abs), "q_global": float(r.q_global), "p_xs": float(r.p_xs),
                 "q_xs_axis2": float(r.q_xs_axis2),
                 "boot5_p_le0": b5["p_le0"], "boot5_ci_lo": b5["ci_lo"], "boot5_ci_hi": b5["ci_hi"],
                 "boot20_p_le0": b20["p_le0"]})
val2_df = pd.DataFrame(val2)
val2_df.to_csv(RES / "shortlist_axis2_validation.csv", index=False)
print(val2_df[["key", "cagr_full", "cagr_h1", "cagr_h2", "cagr_etf", "mdd", "p_xs", "q_xs_axis2", "boot5_p_le0"]].round(4).to_string())

# phase robustness for top configs (period 3)
phase_tab = []
for L, N, filt, direction, period in [(1, 1, "btc_sma20", "mom", 3), (1, 2, "btc_sma20", "mom", 3),
                                      (2, 1, "btc_sma20", "mom", 3), (2, 1, "none", "mom", 3),
                                      (2, 1, "or", "mom", 2), (2, 1, "btc_sma20", "mom", 2),
                                      (1, 1, "btc_sma20", "mom", 2), (1, 2, "btc_sma20", "mom", 2)]:
    sub = m2[(m2.period == period) & (m2.L == L) & (m2.N == N) & (m2.filt == filt) & (m2.direction == direction)]
    for _, r in sub.iterrows():
        phase_tab.append({"period": period, "L": L, "N": N, "filt": filt, "direction": direction, "phase": int(r.phase),
                          "cagr_full": float(r.cagr_full), "cagr_h1": float(r.cagr_h1), "cagr_h2": float(r.cagr_h2),
                          "cagr_etf": float(r.cagr_etf), "mdd": float(r.mdd), "EV": float(r.EV),
                          "EV_excess": float(r.EV_excess), "p_xs": float(r.p_xs)})
phase_df = pd.DataFrame(phase_tab)
phase_df.to_csv(RES / "axis2_phase_robustness.csv", index=False)
phase_agg = phase_df.groupby(["period", "L", "N", "filt", "direction"]).agg(
    cagr_mean=("cagr_full", "mean"), cagr_min=("cagr_full", "min"), cagr_max=("cagr_full", "max"),
    ev_excess_mean=("EV_excess", "mean"), n_phases=("phase", "size")).reset_index()
phase_agg.to_csv(RES / "axis2_phase_agg.csv", index=False)
print(phase_agg.round(4).to_string())

# benchmarks → also periodic splits for chart
summary["benchmarks_2020_2026"] = bh

# ------------------------------------------------------------------ 6. top tables for results.json
def df_records(df, n=None, cols=None):
    d = df if n is None else df.head(n)
    if cols:
        d = d[cols]
    return json.loads(d.round(6).to_json(orient="records"))

top_in_band = band.head(10)
top_fdr1 = a1[(a1["q_global"] < 0.05) & (a1["EV_mkt"] > 0) & (a1["cagr_h1"] > 0) & (a1["cagr_h2"] > 0)].sort_values("cagr_main", ascending=False)
top_in_band_a1 = in_band_1.sort_values("EV_mkt", ascending=False)

summary["shortlists"] = {
    "in_band_2_3d_top": df_records(top_in_band),
    "axis1_fdr_pos_both_halves_top": df_records(top_fdr1, 15, cols1),
    "axis1_in_band_top_by_ev": df_records(top_in_band_a1, 10, cols1),
    "axis2_top_by_cagr": df_records(m2.sort_values("cagr_full", ascending=False), 12, ["key"] + cols2),
    "axis2_top_by_excess": df_records(m2.sort_values("EV_excess", ascending=False), 10, ["key"] + cols2),
    "axis2_period1_top": df_records(m2[m2.period == 1].sort_values("cagr_full", ascending=False), 6, ["key"] + cols2),
}
summary["validation_axis1"] = json.loads(val1_df.round(6).to_json(orient="records"))
summary["validation_axis2"] = json.loads(val2_df.round(6).to_json(orient="records"))
summary["phase_robustness"] = json.loads(phase_df.round(6).to_json(orient="records"))

with open(OUT / "results.json", "w") as f:
    json.dump(summary, f, ensure_ascii=False, indent=1, default=float)

print("written results.json; total time", round(time.time() - t0, 1))
