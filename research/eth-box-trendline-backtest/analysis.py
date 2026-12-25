"""결과 집계·검증 계산 -> results/analysis.json."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from common import (COST, COST_LIMIT, START, Data, baseline_buy_hold, baseline_v7,
                    slice_metrics, trade_stats)
from grid import run_grid, summarize_grid
from reversion import run_reversion, summarize_rev
from trendline import Lines, run_trendline, summarize_tl

HERE = Path(__file__).resolve().parent
OUT = HERE / "results"


def dd_episodes(equity: np.ndarray, days, start: int = START, top: int = 5):
    e = equity[start:].astype(float)
    d = days[start:]
    eps = []
    cur_peak = e[0]
    cur_peak_i = 0
    trough_i = 0
    for i in range(1, len(e)):
        if e[i] >= cur_peak:
            if trough_i > cur_peak_i and e[trough_i] < cur_peak:
                eps.append(dict(peak=str(d[cur_peak_i].date()), trough=str(d[trough_i].date()),
                                depth_pct=round((1 - e[trough_i] / cur_peak) * 100, 1),
                                recovery=str(d[i].date()), days=int(i - cur_peak_i),
                                trough_days=int(trough_i - cur_peak_i)))
            cur_peak = e[i]
            cur_peak_i = i
            trough_i = i
        elif e[i] < e[trough_i]:
            trough_i = i
    if trough_i > cur_peak_i:
        eps.append(dict(peak=str(d[cur_peak_i].date()), trough=str(d[trough_i].date()),
                        depth_pct=round((1 - e[trough_i] / cur_peak) * 100, 1),
                        recovery=None, days=int(len(e) - 1 - cur_peak_i),
                        trough_days=int(trough_i - cur_peak_i)))
    eps.sort(key=lambda x: -x["depth_pct"])
    return eps[:top]


def remove_best_trade(equity: np.ndarray, trades: list[dict], D: Data) -> dict:
    """최고 수익 거래 1건을 0% 수익으로 바꾼 뒤의 전기간 CAGR."""
    if not trades:
        return dict(best_trade_pct=None, cagr_without_best=None, trades_minus1=0)
    best = max(trades, key=lambda t: t["ret_pct"])
    r = best["ret_pct"] / 100.0
    ex = min(int(best["exit_idx"]), D.n - 1)
    eq = equity.copy().astype(float)
    eq[ex:] = eq[ex:] / (1 + r)
    m = slice_metrics(np.concatenate([[0], eq[1:] / eq[:-1] - 1]), D)[0] if False else None
    rr = np.zeros(D.n)
    rr[START:] = eq[START:] / np.concatenate([[1.0], eq[START:-1]]) - 1.0
    mm = slice_metrics(rr, D)[0]
    return dict(best_trade_pct=round(best["ret_pct"], 2),
                best_entry_day=D.date(best["entry_idx"]), best_exit_day=D.date(ex),
                cagr_without_best=mm["cagr_pct"], mdd_without_best=mm["mdd_pct"])


def block_bootstrap_diff(r_strat: np.ndarray, r_v7: np.ndarray, block: int = 30, B: int = 3000,
                         seed: int = 0) -> dict:
    """30일 원형 블록 부트스트랩: 연율화 로그수익 차이의 평균/유의성."""
    a = np.log1p(r_strat[START:])
    b = np.log1p(r_v7[START:])
    x = a - b
    n = len(x)
    rng = np.random.default_rng(seed)
    nb = int(np.ceil(n / block))
    starts = rng.integers(0, n, size=(B, nb))
    idx = (starts[:, :, None] + np.arange(block)[None, None, :]) % n
    idx = idx.reshape(B, -1)[:, :n]
    means = x[idx].mean(axis=1) * 365.25
    obs = x.mean() * 365.25
    p_one = float(np.mean(means <= 0))  # P(bootstrap 차이 <= 0): 작을수록 유의하게 V7 초과
    return dict(ann_logret_diff_pct=round(obs * 100, 2),
                ci95_low_pct=round(float(np.percentile(means, 2.5)) * 100, 2),
                ci95_high_pct=round(float(np.percentile(means, 97.5)) * 100, 2),
                p_value=round(p_one, 4))


def yearly_returns(r: np.ndarray, D: Data) -> dict:
    yrs = np.array([int(str(d)[:4]) for d in D.days])
    out = {}
    for y in sorted(set(yrs)):
        m = (yrs == y) & (np.arange(D.n) >= START)
        if m.sum():
            out[str(y)] = round((np.prod(1 + r[m]) - 1) * 100, 1)
    return out


def main():
    D = Data()
    A = {}

    # ---------------- baselines
    bh = baseline_buy_hold(D)
    v7 = baseline_v7(D)
    bhm, _ = slice_metrics(bh["r"], D)
    v7m, _ = slice_metrics(v7["r"], D)
    A["baselines"] = dict(
        buy_hold=dict(**bhm, yearly=yearly_returns(bh["r"], D)),
        v7=dict(**v7m, trades=v7["trade_stats"]["trades"], win_rate_pct=v7["trade_stats"]["win_rate_pct"],
                exposure_pct=v7["trade_stats"]["exposure_pct"],
                yearly=yearly_returns(v7["r"], D)),
    )
    np.save(OUT / "eq_v7.npy", v7["curve"])
    np.save(OUT / "eq_buy_hold.npy", bh["equity"])

    # ---------------- sweep summaries
    grid = json.load(open(OUT / "grid_sweep.json"))
    rev = json.load(open(OUT / "reversion_sweep.json"))
    tl = json.load(open(OUT / "trendline_sweep.json"))

    def fam_summary(rows, v7_cagr=v7m["cagr_pct"], v7_oos=v7m["oos_cagr_pct"], v7_calmar=v7m["calmar"]):
        c = [r["cagr_pct"] for r in rows]
        return dict(n=len(rows), median_cagr_pct=round(float(np.median(c)), 2),
                    max_cagr_pct=round(float(np.max(c)), 2),
                    min_cagr_pct=round(float(np.min(c)), 2),
                    n_beat_v7_full=int(sum(1 for r in rows if r["cagr_pct"] > v7_cagr)),
                    n_beat_v7_oos=int(sum(1 for r in rows if r["oos_cagr_pct"] > v7_oos)),
                    n_beat_v7_calmar=int(sum(1 for r in rows if r["calmar"] > v7_calmar)),
                    n_beat_bh_full=int(sum(1 for r in rows if r["cagr_pct"] > bhm["cagr_pct"])),
                    max_oos_cagr_pct=round(float(np.max([r["oos_cagr_pct"] for r in rows])), 2),
                    max_calmar=round(float(np.max([r["calmar"] for r in rows])), 2))

    A["sweep_summary"] = dict(
        grid_lim4=fam_summary(grid["lim4"]),
        grid_mkt9=fam_summary(grid["mkt9"]),
        reversion=fam_summary(rev),
        trendline_A=fam_summary([r for r in tl if r["strategy"] == "A"]),
        trendline_B=fam_summary([r for r in tl if r["strategy"] == "B"]),
    )

    # ---------------- featured variants
    feat = {}
    g_rows = {r["id"]: r for r in grid["lim4"]}
    r_rows = {r["id"]: r for r in rev}
    t_rows = {r["id"]: r for r in tl}

    def pick(rows, key, rev=False):
        return sorted(rows, key=lambda r: -r[key])

    grid_feats = ["wide365_K10_breakout_nostop_lim4", "wide365_K10_breakout_stop3_lim4",
                  "roll60_K10_breakout_nostop_lim4", "roll30_K10_breakout_stop5_lim4",
                  "roll14_K10_daily_stop3_lim4", "roll14_K10_daily_nostop_lim4",
                  "roll14_K20_daily_nostop_lim4", "roll30_K10_breakout_nostop_lim4",
                  "roll30_K10_daily_nostop_lim4", "expand_K20_nostop_lim4"]
    rev_feats = ["donch60_tol0_mid_stop3_touch", "donch60_tol0_mid_nostop_touch" if "donch60_tol0_mid_nostop_touch" in r_rows else "donch60_tol0_mid_stop5_touch",
                 "donch20_tol2_mid_nostop_close", "donch20_tol0_mid_stop8_close",
                 "donch20_tol2_mid_stop5_close", "donch60_tol2_mid_nostop_close"]
    tl_feats = ["tlA_support_w3_M8_stop8_buf0", "tlA_support_w3_M6_nostop_buf5",
                "tlA_support_failed_w3_M6_stop8_buf5", "tlB_line_break_w3_M6_stop4_buf10",
                "tlB_resistance_w3_M6_stop2_buf0", "tlB_line_break_w5_M8_stop4_buf5"]

    featured = []
    for vid in grid_feats:
        if vid in g_rows:
            r = g_rows[vid]
            eq = np.load(OUT / f"eq_{vid}.npy")
            featured.append({**r, "family": "grid", "id": vid,
                             "dd_episodes": dd_episodes(eq, D.days),
                             "yearly": yearly_returns(np.concatenate([[0.0], eq[1:] / eq[:-1] - 1]), D)})
    for vid in rev_feats:
        if vid in r_rows:
            r = r_rows[vid]
            eq = np.load(OUT / f"eq_{vid}.npy")
            featured.append({**r, "family": "reversion", "id": vid,
                             "worst_trades": r.get("worst_trades", []),
                             "dd_episodes": dd_episodes(eq, D.days),
                             "yearly": yearly_returns(np.concatenate([[0.0], eq[1:] / eq[:-1] - 1]), D)})
    for vid in tl_feats:
        if vid in t_rows:
            r = t_rows[vid]
            eq = np.load(OUT / f"eq_{vid}.npy")
            featured.append({**r, "family": "trendline", "id": vid,
                             "worst_trades": r.get("worst_trades", []),
                             "dd_episodes": dd_episodes(eq, D.days),
                             "yearly": yearly_returns(np.concatenate([[0.0], eq[1:] / eq[:-1] - 1]), D)})
    A["featured"] = featured

    # ---------------- validation for the top candidates (bootstrap + best-trade removal + neighbours)
    val = {}
    v7_r = v7["r"]

    def bootstrap_for(eq):
        rr = np.zeros(D.n)
        rr[START:] = eq[START:] / np.concatenate([[1.0], eq[START:-1]]) - 1.0
        return block_bootstrap_diff(rr, v7_r)

    # grid top
    for vid in ["wide365_K10_breakout_nostop_lim4", "wide365_K10_breakout_stop3_lim4", "roll60_K10_breakout_nostop_lim4"]:
        if vid in g_rows:
            eq = np.load(OUT / f"eq_{vid}.npy")
            val[vid] = dict(bootstrap_vs_v7=bootstrap_for(eq))
    # reversion top
    for vid in ["donch60_tol0_mid_stop3_touch"]:
        eq = np.load(OUT / f"eq_{vid}.npy")
        val[vid] = dict(bootstrap_vs_v7=bootstrap_for(eq))
    # trendline top: rerun to get trades for best-trade removal
    L36 = Lines(D, w=3, M=6)
    L38 = Lines(D, w=3, M=8)
    L58 = Lines(D, w=5, M=8)
    tl_specs = [
        ("tlA_support_w3_M8_stop8_buf0", L38, dict(strategy="A", exit_mode="support", stop=0.08, buf=0.0)),
        ("tlA_support_w3_M6_nostop_buf5", L36, dict(strategy="A", exit_mode="support", stop=None, buf=0.005)),
        ("tlB_line_break_w3_M6_stop4_buf10", L36, dict(strategy="B", exit_mode="line_break", stop=0.04, buf=0.01)),
        ("tlB_line_break_w5_M8_stop4_buf5", L58, dict(strategy="B", exit_mode="line_break", stop=0.04, buf=0.005)),
    ]
    for vid, L, kw in tl_specs:
        res = run_trendline(D, L, **kw)
        tr = [t for t in res["trades"] if np.isfinite(t["ret_pct"])]
        eq = res["equity"]
        val[vid] = dict(bootstrap_vs_v7=bootstrap_for(eq),
                        remove_best_trade=remove_best_trade(eq, tr, D),
                        all_trades=[dict(entry=D.date(t["entry_idx"]), exit=D.date(min(t["exit_idx"], D.n - 1)),
                                         ret_pct=round(t["ret_pct"], 2), reason=t["reason"],
                                         held=int(t["held"])) for t in tr])

    # V7 same stats for comparison
    v7_trades = [dict(entry_idx=t["entry_idx"], exit_idx=t["exit_idx"], ret_pct=t["ret_pct"]) for t in v7["trades"]]
    val["v7_remove_best_trade"] = remove_best_trade(v7["curve"], v7_trades, D)
    A["validation"] = val

    # ---------------- neighbour stability for trendline best
    def neighbour(rows, vid, dims):
        base = [r for r in rows if r["id"] == vid][0]
        nbrs = []
        for r in rows:
            if r["id"] == vid:
                continue
            if all(r[k] == base[k] for k in dims):
                nbrs.append(r)
        return dict(n=len(nbrs),
                    n_beat_v7_full=int(sum(1 for r in nbrs if r["cagr_pct"] > v7m["cagr_pct"])),
                    n_beat_v7_oos=int(sum(1 for r in nbrs if r["oos_cagr_pct"] > v7m["oos_cagr_pct"])),
                    median_cagr=round(float(np.median([r["cagr_pct"] for r in nbrs])), 2) if nbrs else None,
                    median_calmar=round(float(np.median([r["calmar"] for r in nbrs])), 2) if nbrs else None)
    A["neighbours"] = dict(
        tlA=neighbour(tl, "tlA_support_w3_M8_stop8_buf0", ["strategy", "w", "exit_mode", "stop_pct"]),
        tlB=neighbour(tl, "tlB_line_break_w3_M6_stop4_buf10", ["strategy", "w", "exit_mode", "stop_pct"]),
    )

    # ---------------- catastrophic examples
    yr = np.array([int(str(d)[:4]) for d in D.days])
    # biggest single-day drops of ETH in the evaluation period
    dr = np.zeros(D.n)
    dr[1:] = D.c[1:] / D.c[:-1] - 1
    worst_days = np.argsort(dr[START:])[:10] + START
    A["eth_worst_days"] = [dict(date=D.date(i), daily_ret_pct=round(dr[i] * 100, 1),
                                 high=D.h[i], low=D.l[i]) for i in worst_days]
    # monthly worst for context
    A["eth_worst_drawdowns"] = dd_episodes(np.concatenate([[1.0], D.c[1:] / D.c[0]]), D.days, START, top=6)

    # stop events of featured stop grid variants
    stops_out = {}
    for vid in ["roll14_K10_daily_stop3_lim4", "roll30_K10_breakout_stop5_lim4", "wide365_K10_breakout_stop3_lim4"]:
        p = OUT / f"stops_{vid}.json"
        if p.exists():
            st = json.load(open(p))
            st.sort(key=lambda s: s["loss_vs_prev_close_pct"])
            stops_out[vid] = dict(events=len(st), worst=st[:5],
                                  total_events_by_year={str(y): sum(1 for s in st if s["year"] == y) for y in sorted(set(s["year"] for s in st))})
    A["stop_events"] = stops_out

    # no-stop grid: worst daily losses
    for vid in ["roll14_K10_daily_nostop_lim4", "roll14_K20_daily_nostop_lim4", "roll30_K10_breakout_nostop_lim4"]:
        if vid in g_rows:
            eq = np.load(OUT / f"eq_{vid}.npy")
            rr = np.zeros(D.n); rr[START:] = eq[START:] / np.concatenate([[1.0], eq[START:-1]]) - 1
            wi = np.argsort(rr[START:])[:5] + START
            if "nostop_worst_days" not in A:
                A["nostop_worst_days"] = {}
            A["nostop_worst_days"][vid] = [dict(date=D.date(i), ret_pct=round(rr[i] * 100, 1)) for i in wi]

    json.dump(A, open(OUT / "analysis.json", "w"), ensure_ascii=False, indent=1, default=float)
    print("saved analysis.json")
    print("sweep_summary:", json.dumps(A["sweep_summary"], ensure_ascii=False))
    for f in featured:
        print(f"{f['family']:9s} {f['id']:42s} CAGR {f['cagr_pct']:7.2f} MDD {f['mdd_pct']:6.2f} Cal {f['calmar']:5.2f} "
              f"IS {f['is_cagr_pct']:6.2f} OOS {f['oos_cagr_pct']:7.2f} tr {f.get('trades', f.get('grid_sells'))}")
    print(json.dumps(A["validation"].get("tlA_support_w3_M8_stop8_buf0", {}).get("bootstrap_vs_v7", {})))
    print(json.dumps(A["validation"].get("tlB_line_break_w3_M6_stop4_buf10", {}).get("bootstrap_vs_v7", {})))
    print(json.dumps(A["validation"].get("v7_remove_best_trade", {})))
    print(A["neighbours"])


if __name__ == "__main__":
    main()
