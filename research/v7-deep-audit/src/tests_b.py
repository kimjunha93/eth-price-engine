#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""V7 deep audit — tests 6..10 (block bootstrap, rolling windows, param grid, execution delay, trade removal)."""
import math
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import core  # noqa
import audit_lib as al  # noqa

START, END = core.COMMON_START, core.END_DATE


def _common_sleeves(fee=core.FEE, slip=core.SLIP):
    mk_ = al.mk()
    return {c: al.run_sleeve(mk_, c, START, END, fee=fee, slip=slip) for c in core.COINS}


# ------------------------------------------------------------------ 6. block bootstrap
def test06(n_paths=100000, block=20, seed=20261219, chunk=2500):
    mk_ = al.mk()
    dates = al.common_dates(mk_, core.COINS, START, END)
    sl = _common_sleeves()
    R = np.array([sl[c]["eq"][1:] / sl[c]["eq"][:-1] - 1.0 for c in core.COINS]).T  # T-1 x 10
    T = R.shape[0]
    cal_days = core._dates_diff_days(dates[0], dates[-1])
    yrs = cal_days / 365.25
    print("bootstrap R shape", R.shape, "yrs", round(yrs, 3), flush=True)
    rng = np.random.default_rng(seed)

    def run(Rm, n_paths, block, tag):
        Tt = Rm.shape[0]
        rp = Rm.mean(axis=1)  # equal-weight daily rebalanced portfolio return
        nb = int(math.ceil(Tt / block))
        offs = np.arange(block)
        stats = {k: [] for k in ("cagr", "mdd", "sharpe", "vol", "total")}
        w180_ret = []
        w365_ret = []
        p_any180_neg = []
        p_any365_neg = []
        for s in range(0, n_paths, chunk):
            m = min(chunk, n_paths - s)
            starts = rng.integers(0, Tt - block + 1, size=(m, nb))
            idx = (starts[:, :, None] + offs[None, None, :]).reshape(m, nb * block)[:, :Tt]
            paths = rp[idx]
            eq = np.cumprod(1.0 + paths, axis=1)
            cagr = eq[:, -1] ** (1.0 / yrs) - 1.0
            peak = np.maximum.accumulate(eq, axis=1)
            mdd = (eq / peak - 1.0).min(axis=1)
            mu = paths.mean(axis=1)
            sd = paths.std(axis=1, ddof=1)
            sharpe = mu / np.where(sd > 0, sd, np.nan) * math.sqrt(365)
            vol = sd * math.sqrt(365)
            stats["cagr"].append(cagr)
            stats["mdd"].append(mdd)
            stats["sharpe"].append(sharpe)
            stats["vol"].append(vol)
            stats["total"].append(eq[:, -1] - 1.0)
            # rolling 180/365-day returns inside each path (equity after the window / before)
            for w, store, anyneg in ((180, w180_ret, p_any180_neg), (365, w365_ret, p_any365_neg)):
                if Tt > w:
                    rw = eq[:, w:] / eq[:, :-w] - 1.0
                    store.append(rw.ravel()[::7].astype(np.float32))  # subsample every 7th window
                    anyneg.append((rw < 0).any(axis=1))
        out = {}
        for k, v in stats.items():
            a = np.concatenate([np.asarray(x) for x in v])
            a = a[np.isfinite(a)]
            out[k] = {"mean": float(a.mean()), "p5": float(np.percentile(a, 5)), "p25": float(np.percentile(a, 25)),
                      "median": float(np.median(a)), "p75": float(np.percentile(a, 75)),
                      "p95": float(np.percentile(a, 95))}
        for w, store, anyneg, key in ((180, w180_ret, p_any180_neg, "6m"), (365, w365_ret, p_any365_neg, "1y")):
            a = np.concatenate(store).astype(np.float64)
            out[key] = {"loss_prob_window": float((a < 0).mean()), "any_window_loss_prob": float(np.mean(np.concatenate(anyneg))),
                        "return_p5": float(np.percentile(a, 5)), "return_p25": float(np.percentile(a, 25)),
                        "return_median": float(np.median(a)), "return_p95": float(np.percentile(a, 95)),
                        "loss_gt10_prob": float((a < -0.10).mean()), "loss_gt20_prob": float((a < -0.20).mean()),
                        "loss_gt30_prob": float((a < -0.30).mean())}
        out["prob"] = {"cagr_ge_40": float((np.concatenate(stats["cagr"]) >= 0.40).mean()),
                       "cagr_ge_50": float((np.concatenate(stats["cagr"]) >= 0.50).mean()),
                       "mdd_le_25": float((np.concatenate(stats["mdd"]) <= -0.25).mean()),
                       "mdd_le_35": float((np.concatenate(stats["mdd"]) <= -0.35).mean()),
                       "sharpe_ge_1_5": float(np.nanmean(np.concatenate(stats["sharpe"]) >= 1.5))}
        out["n_paths"] = n_paths
        out["block"] = block
        out["T"] = Tt
        out["yrs"] = yrs
        print("bootstrap done", tag, out["cagr"]["median"], out["mdd"]["median"], flush=True)
        return out

    out = {"seed": seed, "n_paths": n_paths, "block_days": block, "window": [dates[0], dates[-1]],
           "method": "일별 슬리브 수익률 벡터(10종목)를 같은 날짜 블록으로 통째 샘플링 → 종목 간 동시 상관관계 보존. 포트폴리오 수익률=동일가중 평균(일간 리밸런싱 가정).",
           "all10": run(R, n_paths, block, "all10"),
           "majors3": run(R[:, [core.COINS.index(c) for c in core.MAJORS]], n_paths, block, "majors3"),
           "sensitivity_block": {}}
    for b in (5, 60):
        out["sensitivity_block"][str(b)] = run(R, 20000, b, f"block{b}")
    al.save_result("test06_bootstrap", out)
    return out


# ------------------------------------------------------------------ 7. rolling windows
def test07():
    mk_ = al.mk()
    dates = al.common_dates(mk_, core.COINS, START, END)
    sl = _common_sleeves()
    out = {"window": [dates[0], dates[-1]], "definitions": {"90": "90거래일(약 3개월) 창", "180": "180거래일(약 6개월) 창", "365": "365거래일(약 12개월) 창"}, "all10": None, "majors3": None, "per_coin": {}}
    for label, coins in (("all10", core.COINS), ("majors3", core.MAJORS)):
        eq = np.mean([sl[c]["eq"] for c in coins], axis=0)
        out[label] = core.rolling_windows(eq, dates, (90, 180, 365))
    for c in core.COINS:
        out["per_coin"][c] = core.rolling_windows(sl[c]["eq"], dates, (180, 365))
    al.save_result("test07_rolling", out)
    return out


# ------------------------------------------------------------------ 8. parameter grid
def test08():
    mk_ = al.mk()
    dates = al.common_dates(mk_, core.COINS, START, END)
    smas = [10, 15, 20, 25, 30, 40, 50, 60]
    rsis = [40, 45, 50, 55, 60]
    out = {"window": [dates[0], dates[-1]], "smas": smas, "rsis": rsis, "grid_all10": {}, "grid_majors3": {}}
    cache = {}
    for k in smas:
        for r in rsis:
            sl = {}
            for c in core.COINS:
                d = mk_[c]
                si, ei = d["idx"][START], d["idx"][END] + 1
                tg = core.shift_to_exec(core.v7_signal(d["c"], sma_k=k, rsi_k=14, rsi_th=r))
                sl[c] = core.run_binary(d, tg, start_idx=si, end_idx=ei)
            m10, _ = al.basket_metrics(sl, core.COINS)
            m3, _ = al.basket_metrics(sl, core.MAJORS)
            key = f"{k}_{r}"
            cache[key] = {
                "all10": {x: m10[x] for x in ("cagr", "mdd", "sharpe", "calmar", "trades", "avg_cash", "total_return")},
                "majors3": {x: m3[x] for x in ("cagr", "mdd", "sharpe", "calmar", "trades", "avg_cash", "total_return")},
            }
    out["grid_all10"] = {k: v["all10"] for k, v in cache.items()}
    out["grid_majors3"] = {k: v["majors3"] for k, v in cache.items()}

    def plateau_stats(grid, key="cagr"):
        vals = np.array([[grid[f"{k}_{r}"][key] for r in rsis] for k in smas], dtype=float)
        base = grid["20_50"][key]
        best = vals.max()
        # neighbors of 20_50 (indices 2,2)
        nb = [vals[2, 1] if False else None]
        neigh = []
        for di in (-1, 0, 1):
            for dj in (-1, 0, 1):
                if di == 0 and dj == 0:
                    continue
                i, j = 2 + di, 2 + dj
                if 0 <= i < len(smas) and 0 <= j < len(rsis):
                    neigh.append(vals[i, j])
        # smoothness: mean |diff| between adjacent cells
        adj = np.mean(np.abs(np.diff(vals, axis=0))) + np.mean(np.abs(np.diff(vals, axis=1)))
        order = np.sort(vals.ravel())[::-1]
        rank = int(1 + (vals.ravel() > base).sum())
        return {"baseline_20_50": base, "best": float(best), "worst": float(vals.min()), "median": float(np.median(vals)),
                "mean": float(vals.mean()), "std": float(vals.std()),
                "neighbor_mean": float(np.mean(neigh)), "neighbor_min": float(np.min(neigh)),
                "rank_of_20_50": rank, "n_cells": int(vals.size),
                "frac_within_10pct_of_best": float(np.mean(vals >= best * 0.9)),
                "adjacent_mean_abs_diff": float(adj),
                "table": [[float(x) for x in row] for row in vals]}

    out["plateau_all10"] = plateau_stats(out["grid_all10"], "cagr")
    out["plateau_majors3"] = plateau_stats(out["grid_majors3"], "cagr")
    out["plateau_all10_sharpe"] = plateau_stats(out["grid_all10"], "sharpe")
    # full-history per-coin grid rank: is (20,50) robust across coins?
    per_coin = {}
    for c in core.COINS:
        d = mk_[c]
        vals = []
        for k in smas:
            for r in rsis:
                tg = core.shift_to_exec(core.v7_signal(d["c"], sma_k=k, rsi_k=14, rsi_th=r))
                rr = core.run_binary(d, tg, start_idx=0)
                vals.append((rr["eq"][-1] - 1.0, k, r))
        vals_sorted = sorted(vals, reverse=True)
        rank = [i + 1 for i, v in enumerate(vals_sorted) if v[1] == 20 and v[2] == 50][0]
        base = [v for v in vals if v[1] == 20 and v[2] == 50][0][0]
        best = vals_sorted[0]
        per_coin[c] = {"rank_of_20_50": rank, "n": len(vals), "base_total": float(base),
                       "best_total": float(best[0]), "best_params": [best[1], best[2]]}
    out["per_coin_full_history_rank"] = per_coin
    al.save_result("test08_param_grid", out)
    return out


# ------------------------------------------------------------------ 9. execution delay
def _hourly_open(h, date_str, target_hour):
    """open price of the hourly bar starting at/after target_hour KST on date_str; None if unavailable."""
    ts = h["idx"]
    for hh in range(target_hour, 24):
        key = f"{date_str}T{hh:02d}:00:00"
        if key in ts:
            return float(h["o"][ts[key]]), hh - target_hour
    return None


def test09():
    mk_ = al.mk()
    dates = al.common_dates(mk_, core.COINS, START, END)
    out = {"window": [dates[0], dates[-1]], "delays": {}}
    hourly = {c: core.load_hourly(c) for c in core.COINS}
    # precompute delayed open arrays per coin
    delayed = {}
    fallback = {}
    for c in core.COINS:
        d = mk_[c]
        n = len(d["dates"])
        h = hourly[c]
        arr = {"0h": d["o"].copy(), "1h": np.empty(n), "4h": np.empty(n), "24h": np.empty(n)}
        fb = {"1h": 0, "4h": 0, "missing": 0}
        for i, dt in enumerate(d["dates"]):
            for name, hh in (("1h", 1), ("4h", 4)):
                r = _hourly_open(h, dt, hh)
                if r is None:
                    arr[name][i] = d["c"][i]
                    fb["missing"] += 1
                else:
                    arr[name][i] = r[0]
                    if r[1] > 0:
                        fb[name] += 1
            arr["24h"][i] = d["o"][i + 1] if i + 1 < n else d["c"][i]
        delayed[c] = arr
        fallback[c] = fb

    for name in ("0h", "1h", "4h", "24h"):
        sl = {}
        trade_ret = {}
        for c in core.COINS:
            d = dict(mk_[c])
            tg = core.shift_to_exec(core.v7_signal(d["c"]))
            if name == "24h":
                tg2 = np.zeros_like(tg)
                tg2[1:] = tg[:-1]
                tg = tg2
                d2 = d
            else:
                d2 = dict(d)
                d2["o"] = delayed[c][name]
            si, ei = d["idx"][START], d["idx"][END] + 1
            r = core.run_binary(d2, tg, start_idx=si, end_idx=ei)
            sl[c] = r
        m10, b10 = al.basket_metrics(sl, core.COINS)
        m3, _ = al.basket_metrics(sl, core.MAJORS)
        out["delays"][name] = {
            "all10": {k: m10[k] for k in ("cagr", "total_return", "mdd", "sharpe", "calmar", "trades", "win_rate", "payoff")},
            "majors3": {k: m3[k] for k in ("cagr", "total_return", "mdd", "sharpe", "calmar", "trades", "win_rate", "payoff")},
            "avg_trade_ret_all10": float(np.mean([t["ret"] for t in b10["trades"]])),
            "fallback": {c: fallback[c] for c in core.COINS} if name in ("1h", "4h") else None,
        }
    out["note"] = ("0h=신호 다음날 00:00 KST 시가. 1h/4h=같은 날 01:00/04:00 KST 1시간봉 시가(해당 봉 결측 시 당일 다음 가용 1시간봉 시가, 그날 봉이 없으면 당일 종가로 대체). "
                   "24h=신호 다음날 00:00에서 하루 더 미룬 다음 다음날 00:00 시가(=신호 시프트). 진입·청산 모두 동일 지연 적용.")
    al.save_result("test09_delay", out)
    return out


# ------------------------------------------------------------------ 10. remove top trades
def test10():
    mk_ = al.mk()
    dates = al.common_dates(mk_, core.COINS, START, END)
    base = _common_sleeves()
    trades = []
    for c in core.COINS:
        for t in base[c]["trades"]:
            tt = dict(t)
            tt["log"] = math.log(1 + t["ret"]) if 1 + t["ret"] > 0 else -99
            trades.append(tt)
    trades_sorted = sorted(trades, key=lambda t: -t["log"])
    N = len(trades_sorted)
    out = {"window": [dates[0], dates[-1]], "n_trades": N,
           "baseline": None, "removals": {}}
    m0, _ = al.basket_metrics(base, core.COINS)
    out["baseline"] = {k: m0[k] for k in ("cagr", "mdd", "sharpe", "calmar", "total_return", "trades")}
    m0m, _ = al.basket_metrics(base, core.MAJORS)
    out["baseline_majors3"] = {k: m0m[k] for k in ("cagr", "mdd", "sharpe", "calmar", "total_return", "trades")}
    for p in (0.01, 0.03, 0.05, 0.10):
        k = int(round(p * N))
        rem = trades_sorted[:k]
        rem_by_coin = {}
        for t in rem:
            rem_by_coin.setdefault(t["coin"], []).append(t)
        sl = {}
        for c in core.COINS:
            d = mk_[c]
            tg = core.shift_to_exec(core.v7_signal(d["c"]))
            for t in rem_by_coin.get(c, []):
                tg[t["entry_idx"]:t["exit_idx"]] = False
            si, ei = d["idx"][START], d["idx"][END] + 1
            sl[c] = core.run_binary(d, tg, start_idx=si, end_idx=ei)
        m, b = al.basket_metrics(sl, core.COINS)
        mm, _ = al.basket_metrics(sl, core.MAJORS)
        out["removals"][f"{int(p*100)}pct"] = {
            "k": k, "share_of_trades": k / N,
            "removed_avg_ret": float(np.mean([t["ret"] for t in rem])),
            "removed_min_ret": float(min(t["ret"] for t in rem)),
            "removed_coins": {c: len(v) for c, v in rem_by_coin.items()},
            "all10": {x: m[x] for x in ("cagr", "mdd", "sharpe", "calmar", "total_return", "trades", "avg_cash")},
            "majors3": {x: mm[x] for x in ("cagr", "mdd", "sharpe", "calmar", "total_return", "trades")},
        }
    al.save_result("test10_remove_top", out)
    return out


if __name__ == "__main__":
    which = sys.argv[1:] or ["6", "7", "8", "9", "10"]
    for w in which:
        print("=== test", w, flush=True)
        {"6": test06, "7": test07, "8": test08, "9": test09, "10": test10}[w]()
