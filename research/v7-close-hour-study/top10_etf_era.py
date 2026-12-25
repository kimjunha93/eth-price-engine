"""Top-10 (자산 추세 시그널 유니버스) V7(E1) 24 close-hour study — 2024-01-01 ~ 2026-12-23 (ETF era).

Universe: the 10 symbols in mini-apps/crypto-v50/app.py TOP10_ASSETS
  BTC, ETH, XRP, SOL, DOGE, ADA, AVAX, LINK, TRX, BCH  (all *USDT spot on Binance)

Data: research/v7-close-hour-study/data/{SYM}_1h.csv.gz
  - 5 existing symbols: full history, trimmed here to 2023-11-30 00:00 UTC onward
  - 5 new symbols: collected by collect_top10.py from 2023-11-30 00:00 UTC
  -> all 10 cover exactly the same 1h window (26,880 bars, 0 gaps), common days = 1,118 (2023-12-02..2026-12-23)

Method: identical to core.py (24 KST close-hour daily bars, common-day filter, V7(E1) Close>SMA20 & RSI14>50,
9bp per side). Warm-up runs over Dec 2023 (first trade 2023-12-22); performance is measured
2024-01-01..2026-12-23 (base = equity at 2023-12-31 close) and per calendar year 2024 / 2025 / 2026.
Combined: equal 1/10 weight across the 10 symbols, rebalanced daily.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

import core

HERE = Path(__file__).resolve().parent
RES = HERE / "results"
RES.mkdir(parents=True, exist_ok=True)

SYMBOLS = ["BTCUSDT", "ETHUSDT", "XRPUSDT", "SOLUSDT", "DOGEUSDT",
           "ADAUSDT", "AVAXUSDT", "LINKUSDT", "TRXUSDT", "BCHUSDT"]
NAMES = {"BTCUSDT": "BTC", "ETHUSDT": "ETH", "XRPUSDT": "XRP", "SOLUSDT": "SOL", "DOGEUSDT": "DOGE",
         "ADAUSDT": "ADA", "AVAXUSDT": "AVAX", "LINKUSDT": "LINK", "TRXUSDT": "TRX", "BCHUSDT": "BCH"}
KO = {"BTCUSDT": "비트코인", "ETHUSDT": "이더리움", "XRPUSDT": "리플", "SOLUSDT": "솔라나", "DOGEUSDT": "도지코인",
      "ADAUSDT": "에이다", "AVAXUSDT": "아발란체", "LINKUSDT": "체인링크", "TRXUSDT": "트론", "BCHUSDT": "비트코인캐시"}

DATA_START = pd.Timestamp("2023-11-30", tz="UTC")
PERIODS = {
    "full": (pd.Timestamp("2024-01-01", tz="UTC"), pd.Timestamp("2026-12-23", tz="UTC")),
    "2024": (pd.Timestamp("2024-01-01", tz="UTC"), pd.Timestamp("2024-12-31", tz="UTC")),
    "2025": (pd.Timestamp("2025-01-01", tz="UTC"), pd.Timestamp("2025-12-31", tz="UTC")),
    "2026": (pd.Timestamp("2026-01-01", tz="UTC"), pd.Timestamp("2026-12-23", tz="UTC")),
}
KEY_HOURS = [0, 9, 14, 15, 16, 17, 18]


def load_trimmed(sym: str) -> pd.DataFrame:
    h = core.load_hourly(sym)
    return h[h.index >= DATA_START]


def period_metrics(curve: np.ndarray, days: pd.DatetimeIndex, trades: list,
                   a: pd.Timestamp, b: pd.Timestamp, held: np.ndarray | None = None) -> dict:
    mask = (days >= a) & (days <= b)
    ii = np.where(mask)[0]
    i0, i1 = int(ii[0]), int(ii[-1])
    ib = i0 - 1
    assert ib >= 0
    eq = curve[ib:i1 + 1].astype(float)
    yrs = (days[i1] - days[ib]).days / 365.25
    total = eq[-1] / eq[0] - 1.0
    cagr = (eq[-1] / eq[0]) ** (1.0 / yrs) - 1.0 if eq[-1] > 0 else float("nan")
    peak = np.maximum.accumulate(eq)
    dd = 1.0 - eq / peak
    mdd = float(dd.max())
    i_tr = int(dd.argmax())
    i_pk = int(np.argmax(eq[:i_tr + 1])) if i_tr > 0 else 0
    r = eq[1:] / eq[:-1] - 1.0
    sd = float(np.std(r, ddof=1)) if len(r) > 1 else float("nan")
    sharpe = float(np.mean(r) / sd * np.sqrt(365)) if sd > 0 else float("nan")
    neg = r[r < 0]
    downside = float(np.sqrt(np.mean(neg ** 2))) if len(neg) else float("nan")
    sortino = float(np.mean(r) / downside * np.sqrt(365)) if downside and downside > 0 else float("nan")
    calmar = float(cagr / mdd) if mdd > 0 else float("nan")
    # trades entered in the period
    tr = [t for t in trades if i0 <= t["entry_idx"] <= i1]
    rets = np.array([t["ret_pct"] for t in tr]) if tr else np.array([])
    wins = rets[rets > 0]
    losses = rets[rets <= 0]
    gp = float(wins.sum()) if len(wins) else 0.0
    gl = float(-losses.sum()) if len(losses) else 0.0
    if held is None:
        held = np.zeros(len(days), bool)
        for t in trades:
            held[t["entry_idx"]:t["exit_idx"]] = True
    return dict(
        cagr_pct=round(cagr * 100, 2),
        total_return_pct=round(total * 100, 2),
        mdd_pct=round(mdd * 100, 2),
        calmar=round(calmar, 2) if np.isfinite(calmar) else None,
        sharpe=round(sharpe, 2),
        sortino=round(sortino, 2) if np.isfinite(sortino) else None,
        vol_ann_pct=round(sd * np.sqrt(365) * 100, 1) if np.isfinite(sd) else None,
        trades=len(tr),
        win_rate_pct=round(100 * len(wins) / len(tr), 1) if tr else None,
        avg_trade_pct=round(float(rets.mean()), 2) if tr else None,
        profit_factor=round(gp / gl, 2) if gl > 0 else None,
        exposure_pct=round(100 * float(np.mean(held[i0:i1 + 1])), 1),
        n_days=int(i1 - i0 + 1),
        years=round(yrs, 2),
    )


def rank_hours(d: dict) -> dict:
    """d: {"0": {"cagr_pct":..}, ...} -> add rank (1 = highest CAGR) in place."""
    order = sorted(d.keys(), key=lambda k: -d[k]["cagr_pct"])
    rk = {k: i + 1 for i, k in enumerate(order)}
    for k in d:
        d[k]["rank"] = rk[k]
    return rk


def block_bootstrap_idx(n, block, reps, rng):
    nb = int(np.ceil(n / block))
    starts = rng.integers(0, n, size=(reps, nb))
    offs = np.arange(block)
    idx = (starts[:, :, None] + offs[None, None, :]) % n
    return idx.reshape(reps, nb * block)[:, :n]


def ann_from_mean_log(m):
    return (np.exp(m * 365.0) - 1.0) * 100.0


def bootstrap_tests(X: np.ndarray, blocks=(10, 30, 60), reps=5000, seed=7) -> dict:
    """X: (T,24) daily log returns over the evaluation window. Benchmark = 00시 (and 09시)."""
    T = X.shape[0]
    base_mean = X.mean(axis=0)
    out = {}
    for block in blocks:
        idx = block_bootstrap_idx(T, block, reps, np.random.default_rng(seed + block))
        boot = np.stack([X[idx, H].mean(axis=1) for H in range(24)], axis=1)  # (B,24)
        res = {}

        def pair(dvec, bvec, ref=0):
            # dvec: (T,) observed paired log-return difference; bvec: (B,) bootstrap means
            obs = float(dvec.mean())
            null = bvec - obs
            p = (np.sum(np.abs(null) >= abs(obs) - 1e-15) + 1) / (reps + 1)
            lo, hi = np.percentile(bvec, [2.5, 97.5])
            # ann %p relative to benchmark mean
            return dict(obs_mean_log_diff=round(obs, 6),
                        obs_ann_diff_pp=round(float(ann_from_mean_log(base_mean[ref] + obs) - ann_from_mean_log(base_mean[ref])), 2),
                        p_two_sided=round(float(p), 4),
                        ci95_ann_diff_pp=[round(float(ann_from_mean_log(base_mean[ref] + lo) - ann_from_mean_log(base_mean[ref])), 2),
                                          round(float(ann_from_mean_log(base_mean[ref] + hi) - ann_from_mean_log(base_mean[ref])), 2)])
        for H in [0, 9, 14, 15, 16, 17, 18]:
            res[f"h{H:02d}_vs_h00"] = pair(X[:, H] - X[:, 0], boot[:, H] - boot[:, 0])
        res["block_14_18_vs_h00"] = pair(X[:, 14:19].mean(axis=1) - X[:, 0], boot[:, 14:19].mean(axis=1) - boot[:, 0])
        res["block_13_15_vs_h00"] = pair(X[:, 13:16].mean(axis=1) - X[:, 0], boot[:, 13:16].mean(axis=1) - boot[:, 0])
        res["block_12_15_vs_h00"] = pair(X[:, 12:16].mean(axis=1) - X[:, 0], boot[:, 12:16].mean(axis=1) - boot[:, 0])
        res["block_14_18_vs_h09"] = pair(X[:, 14:19].mean(axis=1) - X[:, 9], boot[:, 14:19].mean(axis=1) - boot[:, 9], ref=9)
        res["h15_vs_h09"] = pair(X[:, 15] - X[:, 9], boot[:, 15] - boot[:, 9], ref=9)
        res["h00_vs_h09"] = pair(X[:, 0] - X[:, 9], boot[:, 0] - boot[:, 9], ref=9)

        # per-hour vs 00 (two-sided) + Holm
        pv = {}
        for H in range(24):
            if H == 0:
                continue
            d = X[:, H] - X[:, 0]
            obs = d.mean()
            null = (boot[:, H] - boot[:, 0]) - obs
            pv[H] = round(float((np.sum(np.abs(null) >= abs(obs) - 1e-15) + 1) / (reps + 1)), 4)
        res["pvals_vs_h00"] = {str(k): v for k, v in pv.items()}
        items = sorted(pv.items(), key=lambda kv: kv[1])
        m = len(items); holm = {}; prev = 0.0
        for k, (H, p) in enumerate(items):
            adj = min(1.0, max(prev, p * (m - k)))
            holm[H] = round(adj, 4); prev = adj
        res["holm_vs_h00"] = {str(k): v for k, v in holm.items()}
        res["min_raw_p_vs_h00"] = min(pv.values())
        res["n_holm_sig_vs_h00"] = int(sum(1 for v in holm.values() if v < 0.05))

        # White's Reality Check: max over hours of (mean - bench)
        for bench in (0, 9):
            diffs = X - X[:, [bench]]
            dm = diffs.mean(axis=0)
            best = int(dm.argmax()); obs_max = float(dm.max())
            bd = np.stack([diffs[idx, H].mean(axis=1) - diffs[:, H].mean() for H in range(24)], axis=1)
            p_rc = (np.sum(bd.max(axis=1) >= obs_max - 1e-15) + 1) / (reps + 1)
            res[f"reality_check_max_vs_h{bench:02d}"] = dict(
                best_hour=best,
                obs_ann_diff_pp=round(float(ann_from_mean_log(base_mean[bench] + obs_max) - ann_from_mean_log(base_mean[bench])), 2),
                p=round(float(p_rc), 4))

        # dispersion: observed spread of mean log return vs bootstrap spread
        obs_spread = float(base_mean.max() - base_mean.min())
        spread_b = boot.max(axis=1) - boot.min(axis=1)
        p_spread = (np.sum(spread_b >= obs_spread - 1e-15) + 1) / (reps + 1)
        res["dispersion"] = dict(
            obs_best=int(base_mean.argmax()), obs_worst=int(base_mean.argmin()),
            obs_best_ann=round(float(ann_from_mean_log(base_mean.max())), 2),
            obs_worst_ann=round(float(ann_from_mean_log(base_mean.min())), 2),
            obs_spread_ann_pp=round(float(ann_from_mean_log(base_mean.max()) - ann_from_mean_log(base_mean.min())), 2),
            boot_spread_median_pp=round(float(ann_from_mean_log(base_mean.min() + np.median(spread_b)) - ann_from_mean_log(base_mean.min())), 2),
            p_spread=round(float(p_spread), 4))
        out[f"block{block}"] = res
    return out


def symbol_bootstrap(Xs: dict, reps=3000, block=30, seed=11) -> dict:
    """Per-symbol compact tests: 15 vs 00, 14-18 vs 00, 00 vs 09, RC max vs 00, dispersion."""
    out = {}
    for sym, X in Xs.items():
        T = X.shape[0]
        base = X.mean(axis=0)
        idx = block_bootstrap_idx(T, block, reps, np.random.default_rng(seed + len(sym)))
        boot = np.stack([X[idx, H].mean(axis=1) for H in range(24)], axis=1)
        row = {}

        def pair(dvec, bvec, ref=0):
            obs = float(dvec.mean())
            null = bvec - obs
            p = (np.sum(np.abs(null) >= abs(obs) - 1e-15) + 1) / (reps + 1)
            return dict(obs_ann_diff_pp=round(float(ann_from_mean_log(base[ref] + obs) - ann_from_mean_log(base[ref])), 2),
                        p=round(float(p), 4))
        row["h15_vs_h00"] = pair(X[:, 15] - X[:, 0], boot[:, 15] - boot[:, 0])
        row["h15_vs_h09"] = pair(X[:, 15] - X[:, 9], boot[:, 15] - boot[:, 9], ref=9)
        row["block_14_18_vs_h00"] = pair(X[:, 14:19].mean(axis=1) - X[:, 0], boot[:, 14:19].mean(axis=1) - boot[:, 0])
        row["block_13_15_vs_h00"] = pair(X[:, 13:16].mean(axis=1) - X[:, 0], boot[:, 13:16].mean(axis=1) - boot[:, 0])
        row["h00_vs_h09"] = pair(X[:, 0] - X[:, 9], boot[:, 0] - boot[:, 9], ref=9)
        diffs = X - X[:, [0]]
        dm = diffs.mean(axis=0)
        best = int(dm.argmax()); obs_max = float(dm.max())
        bd = np.stack([diffs[idx, H].mean(axis=1) - diffs[:, H].mean() for H in range(24)], axis=1)
        row["reality_check_max_vs_h00"] = dict(best_hour=best,
                                              obs_ann_diff_pp=round(float(ann_from_mean_log(base[0] + obs_max) - ann_from_mean_log(base[0])), 2),
                                              p=round(float((np.sum(bd.max(axis=1) >= obs_max - 1e-15) + 1) / (reps + 1)), 4))
        obs_spread = float(base.max() - base.min())
        spread_b = boot.max(axis=1) - boot.min(axis=1)
        row["dispersion"] = dict(obs_best=int(base.argmax()), obs_worst=int(base.argmin()),
                                 obs_spread_ann_pp=round(float(ann_from_mean_log(base.max()) - ann_from_mean_log(base.min())), 2),
                                 boot_spread_median_pp=round(float(ann_from_mean_log(base.min() + np.median(spread_b)) - ann_from_mean_log(base.min())), 2),
                                 p_spread=round(float((np.sum(spread_b >= obs_spread - 1e-15) + 1) / (reps + 1)), 4))
        out[sym] = row
    return out


def main():
    out = {"meta": {}, "symbols": {}, "combined": {}, "summary": {}, "tests": {}}

    # ---- data & calendars ----
    hourly = {s: load_trimmed(s) for s in SYMBOLS}
    day_sets = []
    for s in SYMBOLS:
        days = core.common_days(hourly[s])
        days = days[days >= pd.Timestamp("2023-12-01", tz="UTC")]
        day_sets.append(set(days))
        out["symbols"].setdefault(s, {})["data"] = dict(
            bars=int(len(hourly[s])), first=str(hourly[s].index[0]), last=str(hourly[s].index[-1]),
            common_days=int(len(days)), first_day=str(days[0].date()), last_day=str(days[-1].date()),
            days_2024plus=int((days >= PERIODS["full"][0]).sum()))
    common = set.intersection(*day_sets)
    days = pd.DatetimeIndex(sorted(common))
    assert (days[0] == pd.Timestamp("2023-12-02", tz="UTC")) and (days[-1] == pd.Timestamp("2026-12-23", tz="UTC"))
    T = len(days)
    out["meta"] = dict(
        universe=SYMBOLS, names=NAMES, ko=KO,
        data_window="2023-11-30 00:00 UTC (2023-12-02 KST daily bars) -> 2026-12-23 23:00 UTC",
        eval_periods={k: [str(a.date()), str(b.date())] for k, (a, b) in PERIODS.items()},
        common_days=T, first_day=str(days[0].date()), last_day=str(days[-1].date()),
        cost_per_side_bp=9, rule="V7(E1): Close>SMA20 & RSI14(Wilder)>50, buy next open, sell next open, no same-day re-entry, all-in",
        warmup="daily bars from 2023-12-02; first trade 2023-12-22; performance base = equity at 2023-12-31 close",
        combined="equal 1/10 weight, rebalanced daily: r_comb(t,H) = mean_i r_i(t,H)")

    # ---- per symbol/hour backtest ----
    curves = {}   # sym -> (T,24)
    rets = {}     # sym -> (T,24) simple daily returns (t=0 -> 0)
    trades_all = {}
    held_all = {}
    for s in SYMBOLS:
        h = hourly[s]
        cv = np.ones((T, 24))
        rt = np.zeros((T, 24))
        trd = {}
        hld = np.zeros((T, 24), bool)
        sym_cd = core.common_days(h)
        sym_cd = sym_cd[sym_cd >= pd.Timestamp("2023-12-01", tz="UTC")]
        for H in range(24):
            d = core.build_daily(h, H).reindex(days)
            assert d["open"].notna().all()
            f = core.features_from_daily(d)
            r = core.run_v7(f)
            c = r["curve"].copy()
            c[:r["start"]] = 1.0
            cv[:, H] = c
            rt[1:, H] = c[1:] / c[:-1] - 1.0
            for t in r["trades"]:
                t["entry_day"] = str(days[t["entry_idx"]].date())
                t["exit_day"] = str(days[t["exit_idx"]].date())
                hld[t["entry_idx"]:t["exit_idx"], H] = True
            trd[str(H)] = r["trades"]
        curves[s] = cv
        rets[s] = rt
        trades_all[s] = trd
        held_all[s] = hld

    # ---- combined 1/10 daily rebalanced ----
    comb_ret = np.mean(np.stack([rets[s] for s in SYMBOLS], axis=0), axis=0)  # (T,24)
    comb_cv = np.cumprod(1.0 + comb_ret, axis=0)   # rets[0]=0 -> eq[0]=1, eq[t]=eq[t-1]*(1+r[t])
    comb_held = np.mean(np.stack([held_all[s].astype(float) for s in SYMBOLS], axis=0), axis=0)

    # ---- metrics: symbol x hour x period ----
    for s in SYMBOLS:
        sd = out["symbols"][s]
        sd["periods"] = {}
        for pname, (a, b) in PERIODS.items():
            d = {}
            for H in range(24):
                d[str(H)] = period_metrics(curves[s][:, H], days, trades_all[s][str(H)], a, b)
            rank_hours(d)
            sd["periods"][pname] = d

    comb = out["combined"]
    comb["periods"] = {}
    for pname, (a, b) in PERIODS.items():
        d = {}
        for H in range(24):
            d[str(H)] = period_metrics(comb_cv[:, H], days, [], a, b, held=comb_held[:, H])
            d[str(H)]["avg_exposure_pct"] = round(100 * float(comb_held[(days >= a) & (days <= b), H].mean()), 1)
        rank_hours(d)
        comb["periods"][pname] = d

    # annual returns (calendar year compounding) for combined and symbols for reference
    # ---- summary tables ----
    full = "full"
    # 1) per-hour average rank across 10 symbols (full) and in combined
    avg_rank = {}
    for H in range(24):
        rs = [out["symbols"][s]["periods"][full][str(H)]["rank"] for s in SYMBOLS]
        cgs = [out["symbols"][s]["periods"][full][str(H)]["cagr_pct"] for s in SYMBOLS]
        avg_rank[str(H)] = dict(
            mean_rank=round(float(np.mean(rs)), 2), median_rank=round(float(np.median(rs)), 1),
            n_top5=int(sum(r <= 5 for r in rs)), n_bottom5=int(sum(r >= 20 for r in rs)),
            n_rank1=int(sum(r == 1 for r in rs)), n_rank24=int(sum(r == 24 for r in rs)),
            mean_cagr_pct=round(float(np.mean(cgs)), 2), median_cagr_pct=round(float(np.median(cgs)), 2),
            combined_rank=out["combined"]["periods"][full][str(H)]["rank"],
            combined_cagr_pct=out["combined"]["periods"][full][str(H)]["cagr_pct"])
    out["summary"]["by_hour_across10"] = avg_rank

    # 2) per-symbol best/worst
    per_sym = {}
    for s in SYMBOLS:
        d = out["symbols"][s]["periods"][full]
        order = sorted(d.keys(), key=lambda k: d[k]["rank"])
        ranks = {H: d[str(H)]["rank"] for H in range(24)}
        cg = {H: d[str(H)]["cagr_pct"] for H in range(24)}
        r1418 = [ranks[H] for H in range(14, 19)]
        per_sym[s] = dict(
            top5=[(int(k), d[k]["cagr_pct"], d[k]["mdd_pct"]) for k in order[:5]],
            bottom3=[(int(k), d[k]["cagr_pct"], d[k]["mdd_pct"]) for k in order[-3:]],
            rank_00=ranks[0], rank_09=ranks[9], rank_15=ranks[15],
            cagr_00=cg[0], cagr_09=cg[9], cagr_15=cg[15],
            cagr_14_18_mean=round(float(np.mean([cg[H] for H in range(14, 19)])), 2),
            rank_14_18=[ranks[H] for H in range(14, 19)],
            mean_rank_14_18=round(float(np.mean(r1418)), 1),
            cagr_13_15_mean=round(float(np.mean([cg[H] for H in range(13, 16)])), 2),
            mean_rank_13_15=round(float(np.mean([ranks[H] for H in range(13, 16)])), 1),
            best_hour=int(order[0]), best_cagr=d[order[0]]["cagr_pct"],
            worst_hour=int(order[-1]), worst_cagr=d[order[-1]]["cagr_pct"],
            spread_pp=round(d[order[0]]["cagr_pct"] - d[order[-1]]["cagr_pct"], 2),
            h15_beats_h00=bool(d["15"]["cagr_pct"] > d["0"]["cagr_pct"]),
            h15_beats_h09=bool(d["15"]["cagr_pct"] > d["9"]["cagr_pct"]),
            block1418_beats_h00=bool(np.mean([cg[H] for H in range(14, 19)]) > cg[0]),
        )
    out["summary"]["per_symbol_full"] = per_sym

    # 3) combined per-year top5 / bottom3
    cyt = {}
    for pname in ["full", "2024", "2025", "2026"]:
        d = comb["periods"][pname]
        order = sorted(d.keys(), key=lambda k: d[k]["rank"])
        cyt[pname] = dict(
            top5=[(int(k), d[k]["cagr_pct"], d[k]["mdd_pct"]) for k in order[:5]],
            bottom3=[(int(k), d[k]["cagr_pct"], d[k]["mdd_pct"]) for k in order[-3:]])
    out["summary"]["combined_top_bottom_by_period"] = cyt

    # 3b) yearly ranks for combined & symbols
    for target, src in [("combined", comb_cv)] + [(s, curves[s]) for s in SYMBOLS]:
        pass

    # 4) cross-symbol rank concordance (full-period CAGR ranks)
    rank_mat = np.array([[out["symbols"][s]["periods"][full][str(H)]["rank"] for H in range(24)] for s in SYMBOLS])
    m, n = rank_mat.shape
    Rsum = rank_mat.sum(axis=0)
    S = float(np.sum((Rsum - n * (m + 1) / 2.0) ** 2))
    W = 12.0 * S / (m ** 2 * (n ** 3 - n))
    chi2 = m * (n - 1) * W
    p_W = float(stats.chi2.sf(chi2, n - 1))
    pair_rhos = {}
    rhos = []
    for i in range(m):
        for j in range(i + 1, m):
            rho, p = stats.spearmanr(rank_mat[i], rank_mat[j])
            pair_rhos[f"{NAMES[SYMBOLS[i]]}~{NAMES[SYMBOLS[j]]}"] = dict(spearman=round(float(rho), 3), p=round(float(p), 4))
            rhos.append(float(rho))
    # concordance per year also
    conc_year = {}
    for pname in ["2024", "2025", "2026"]:
        rm = np.array([[out["symbols"][s]["periods"][pname][str(H)]["rank"] for H in range(24)] for s in SYMBOLS])
        Rs = rm.sum(axis=0)
        Sy = float(np.sum((Rs - n * (m + 1) / 2.0) ** 2))
        Wy = 12.0 * Sy / (m ** 2 * (n ** 3 - n))
        conc_year[pname] = dict(kendall_W=round(float(Wy), 3), chi2=round(float(m * (n - 1) * Wy), 1),
                                p=round(float(stats.chi2.sf(m * (n - 1) * Wy, n - 1)), 4))
    out["summary"]["kendall_W_full"] = dict(W=round(float(W), 3), chi2=round(float(chi2), 1), p=round(p_W, 4),
                                                 mean_pairwise_spearman=round(float(np.mean(rhos)), 3),
                                                 median_pairwise_spearman=round(float(np.median(rhos)), 3),
                                                 n_positive_pairs=int(sum(r > 0 for r in rhos)), n_pairs=len(rhos))
    out["summary"]["concordance_by_year"] = conc_year
    out["summary"]["pairwise_spearman"] = pair_rhos

    # 5) year-to-year rank stability inside each symbol + combined
    def year_rank_corr(per):
        # per: dict period -> {H: {...}} with rank
        res = {}
        for a, b in [("2024", "2025"), ("2025", "2026"), ("2024", "2026")]:
            va = [per[a][str(H)]["cagr_pct"] for H in range(24)]
            vb = [per[b][str(H)]["cagr_pct"] for H in range(24)]
            rho, p = stats.spearmanr(va, vb)
            res[f"{a}_vs_{b}"] = dict(spearman=round(float(rho), 3), p=round(float(p), 4))
        return res

    stab = {"combined": year_rank_corr(comb["periods"])}
    for s in SYMBOLS:
        stab[s] = year_rank_corr(out["symbols"][s]["periods"])
    out["summary"]["year_rank_stability"] = stab

    # 6) count how often 15시 is in top-5 / top-10 across symbol-years (30 cases), 00시, 09시
    cnt = {}
    for H in [0, 9, 14, 15, 16, 17, 18]:
        top5 = 0; top10 = 0; bottom5 = 0; rank1 = 0
        for s in SYMBOLS:
            for pname in ["2024", "2025", "2026"]:
                r = out["symbols"][s]["periods"][pname][str(H)]["rank"]
                top5 += r <= 5; top10 += r <= 10; bottom5 += r >= 20; rank1 += r == 1
        cnt[str(H)] = dict(top5=top5, top10=top10, bottom5=bottom5, rank1=rank1, n=30)
    out["summary"]["key_hour_symbol_year_counts"] = cnt

    # ---- statistical tests ----
    a, b = PERIODS["full"]
    mask = (days >= a) & (days <= b)
    ii = np.where(mask)[0]
    X_comb = np.log1p(comb_ret[ii[0]:ii[-1] + 1])
    out["tests"]["combined"] = bootstrap_tests(X_comb, blocks=(10, 30, 60), reps=5000)
    Xs = {s: np.log1p(rets[s][ii[0]:ii[-1] + 1]) for s in SYMBOLS}
    out["tests"]["per_symbol_block30"] = symbol_bootstrap(Xs, reps=3000, block=30)

    # count of symbols with positive diff (15 vs 00 etc.)
    pos = {}
    for key in ["h15_vs_h00", "h15_vs_h09", "block_14_18_vs_h00", "block_13_15_vs_h00", "h00_vs_h09"]:
        pos[key] = dict(n_positive=int(sum(out["tests"]["per_symbol_block30"][s][key]["obs_ann_diff_pp"] > 0 for s in SYMBOLS)),
                        n_sig_p05=int(sum(out["tests"]["per_symbol_block30"][s][key]["p"] < 0.05 for s in SYMBOLS)))
    out["tests"]["per_symbol_sign_counts"] = pos

    # ---- top trade sensitivity for combined: not meaningful (no trades), skip. Add per-symbol top-trade sensitivity? ----
    # 7) sensitivity: remove best trade per hour (symbol level) - optional, compute for combined via symbols? skip.
    # Instead: leave-one-symbol-out combined rank of 15시 / top hours (robustness)
    loso = {}
    for drop in SYMBOLS:
        keep = [s for s in SYMBOLS if s != drop]
        cr = np.mean(np.stack([rets[s] for s in keep], axis=0), axis=0)
        cv = np.cumprod(1.0 + cr, axis=0)
        d = {}
        for H in range(24):
            d[str(H)] = period_metrics(cv[:, H], days, [], a, b)
        rank_hours(d)
        order = sorted(d.keys(), key=lambda k: -d[k]["cagr_pct"])
        loso[NAMES[drop]] = dict(best=int(order[0]), best_cagr=d[order[0]]["cagr_pct"],
                                 rank_15=d["15"]["rank"], rank_00=d["0"]["rank"], rank_09=d["9"]["rank"],
                                 cagr_15=d["15"]["cagr_pct"], top5=[int(k) for k in order[:5]])
    out["summary"]["leave_one_symbol_out"] = loso

    with open(RES / "top10_2024_etf_era.json", "w") as fh:
        json.dump(out, fh, indent=1, default=str)
    print("saved top10_2024_etf_era.json")

    # ---- console summary ----
    print("\n=== COMBINED full (2024-01-01~2026-12-23) ===")
    df = pd.DataFrame(comb["periods"]["full"]).T.sort_values("rank")
    print(df[["rank", "cagr_pct", "total_return_pct", "mdd_pct", "calmar", "sharpe"]].to_string())
    print("\n=== 10-symbol mean rank by hour (full) ===")
    ar = pd.DataFrame(avg_rank).T
    print(ar.sort_values("mean_rank").to_string())
    print("\n=== per symbol key ranks ===")
    for s in SYMBOLS:
        p = per_sym[s]
        print(NAMES[s], "best", p["best_hour"], p["best_cagr"], "| 00", p["rank_00"], p["cagr_00"],
              "| 09", p["rank_09"], p["cagr_09"], "| 15", p["rank_15"], p["cagr_15"],
              "| 14-18", p["rank_14_18"], "| top5", [x[0] for x in p["top5"]], "| bot3", [x[0] for x in p["bottom3"]])
    print("\n=== combined tests block30 ===")
    t = out["tests"]["combined"]["block30"]
    for k in ["h15_vs_h00", "h15_vs_h09", "block_14_18_vs_h00", "block_13_15_vs_h00", "block_12_15_vs_h00", "block_14_18_vs_h09", "h00_vs_h09",
              "reality_check_max_vs_h00", "reality_check_max_vs_h09", "dispersion"]:
        print(k, t[k])
    print("min raw p", t["min_raw_p_vs_h00"], "n holm sig", t["n_holm_sig_vs_h00"])
    print("\nKendall W", out["summary"]["kendall_W_full"], "by year", conc_year)
    print("\nsign counts", pos)


if __name__ == "__main__":
    main()
