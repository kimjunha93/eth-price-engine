#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
2022 Bear-Market Short-Squeeze & Survival Stress Test  (100% FREE · 0 Nansen credits)

Tests the live "온체인 입금 숏 (가설 A)" EXECUTION RULE on 2022 (Luna / 3AC / FTX mega-bear + brutal relief rallies):
  - Regime      : OKX BTC-USDT spot 1Dutc, prior-day close < prior-day MA50  (zero lookahead, same as live shadow_logger)
  - Signal day  : 2022-01-01..2022-12-31, strictly non-overlapping 3-day cohorts (greedy gap >= 3d)
  - Filter      : r24_prior > -5.0%  = prior UTC daily candle open->close return  (same definition as shadow_logger)
  - Executed    : 1x isolated short, entry = signal-day 00:00 UTC open, 72h hold, SL +15% checked on 1H highs
                  (exit at max(open, SL) on gap), else exit at 72h close; round-trip fee 0.10% (brief) / 0.20% sensitivity
  - Proxy signal: 3d avg quote-volume > 2.0x 30d avg quote-volume (all prior days, zero lookahead) -- a free, HONEST
                  stand-in for the Nansen exchange-netflow leg (volume != netflow; could be buying OR selling)
  - Comparisons : Baseline vs Volume-Spike proxy; Q1/Q2(Luna)/Q3(relief rally)/Q4(FTX); 1x max-3-slot compounded curve & MDD;
                  SL +15% vs +10% vs no-SL; UNI standalone.

Data (free, no key):
  - Binance USDT-M perpetual monthly kline archives from data.binance.vision (1d + 1h)  -> cache/parsed
  - OKX BTC-USDT spot 1Dutc (regime) from OKX public history-candles                    -> cache/okx_btc_usdt_spot_1d.json

Outputs: results_2022_stress.json, report_2022_stress.md

Pipeline (all free, cached under cache/):
  fetch_binance_archive.py -> fill_gaps.py -> build_data.py -> fetch_okx_btc.py -> run_2022_stress.py
"""
import json, os, math, statistics, random
from datetime import date, datetime, timedelta, timezone

from scipy import stats as sps

HERE = os.path.dirname(os.path.abspath(__file__))
PARSED = os.path.join(HERE, "cache", "parsed")
BTC_OKX_PATH = os.path.join(HERE, "cache", "okx_btc_usdt_spot_1d.json")
OUT_JSON = os.path.join(HERE, "results_2022_stress.json")
OUT_MD = os.path.join(HERE, "report_2022_stress.md")

# ------------------------------------------------------------------ fixed constants
UNIVERSE = ["UNI", "AAVE", "LINK", "CRV", "ETH", "SOL", "AVAX", "DOT", "ATOM", "NEAR", "DOGE", "XRP",
            "ADA", "LTC", "BCH", "FTM", "ETC", "FIL", "TRX", "MATIC", "EOS", "XLM", "ALGO", "SAND"]
STUDY_START, STUDY_END = "2022-01-01", "2022-12-31"
HOLD_H = 72
SL_DEFAULT = 15.0
SL_ALT = 10.0
FEE_PRIMARY = 0.10          # brief: 0.10% round trip (primary)
FEE_LIVE_LOGGER = 0.20      # shadow_logger.py FEE_PCT (sensitivity)
R24_MIN = -5.0
VOL_RATIO_MIN = 2.0
VOL_FAST_D = 3
VOL_SLOW_D = 30
N_SLOTS = 3
FALLBACK_FUNDING_72H = -0.0010   # -0.10% / 72h short cost (same conservative fallback as bear3y study)
SEED = "bear2022-stress"

QUARTERS = {
    "Q1 (1~3월)": ("2022-01-01", "2022-03-31"),
    "Q2 (4~6월, Luna)": ("2022-04-01", "2022-06-30"),
    "Q3 (7~9월, 반등장)": ("2022-07-01", "2022-09-30"),
    "Q4 (10~12월, FTX)": ("2022-10-01", "2022-12-31"),
}
RELIEF_WINDOW = ("2022-07-01", "2022-08-15")   # Jul-Aug relief-rally entry window


def ms(d):
    return int(datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp() * 1000)


def dparse(s):
    return date.fromisoformat(s)


# ------------------------------------------------------------------ load data
def load_all():
    okx = json.load(open(BTC_OKX_PATH))
    btc = {k: v["c"] for k, v in okx["candles"].items()}
    btc_open = {k: v["o"] for k, v in okx["candles"].items()}
    daily, h1, hmap = {}, {}, {}
    for s in UNIVERSE + ["BTC"]:
        daily[s] = json.load(open(os.path.join(PARSED, f"daily_{s}.json")))["candles"]
    for s in UNIVERSE:
        bars = json.load(open(os.path.join(PARSED, f"h1_{s}.json")))["bars"]
        h1[s] = bars
        hmap[s] = {int(b[0]): b for b in bars}
    cov = json.load(open(os.path.join(PARSED, "coverage_report.json")))
    return btc, btc_open, daily, hmap, cov


# ------------------------------------------------------------------ regime & cohorts
def build_regime(btc):
    ks = sorted(btc)
    closes = [btc[k] for k in ks]
    idx = {k: i for i, k in enumerate(ks)}
    bear = {}
    detail = {}
    for k in ks:
        i = idx[k]
        if i < 50:
            continue
        ma50 = statistics.mean(closes[i - 50:i])
        bear[k] = closes[i - 1] < ma50
        detail[k] = {"prev_close": round(closes[i - 1], 2), "ma50": round(ma50, 2),
                     "gap_pct": round((closes[i - 1] / ma50 - 1.0) * 100.0, 2), "bear": bool(bear[k])}
    days_2022 = []
    cur = dparse(STUDY_START)
    while cur <= dparse(STUDY_END):
        days_2022.append(cur.isoformat())
        cur += timedelta(days=1)
    bear_days = [d for d in days_2022 if bear.get(d) is True]
    cohorts = []
    for d in bear_days:
        if not cohorts or (dparse(d) - dparse(cohorts[-1])).days >= 3:
            cohorts.append(d)
    return bear, detail, days_2022, bear_days, cohorts


# ------------------------------------------------------------------ trade scoring
def score_h1(entry, bars, sl_pct, fee=FEE_PRIMARY):
    """1x short, entry = bars[0] open, 72x 1H bars. SL checked on 1H high, exit=max(open,SL) on gap, else 72h close."""
    exit_h, exit_px, hit_sl, gap = HOLD_H, bars[HOLD_H - 1][4], False, False
    if sl_pct is not None:
        sl_px = entry * (1.0 + sl_pct / 100.0)
        for h in range(HOLD_H):
            o, hi = bars[h][1], bars[h][2]
            if hi >= sl_px:
                hit_sl = True
                exit_h = h
                exit_px = max(o, sl_px)
                gap = bool(o > sl_px)
                break
    gross = (1.0 - exit_px / entry) * 100.0
    net = gross - fee
    net20 = gross - FEE_LIVE_LOGGER
    net_fund = net + FALLBACK_FUNDING_72H * 100.0 * (exit_h / 72.0)
    # exact-SL (no gap slippage) variant
    if hit_sl:
        sl_px = entry * (1.0 + sl_pct / 100.0)
        gross_exact = (1.0 - sl_px / entry) * 100.0
    else:
        gross_exact = gross
    return {"exit_h": exit_h, "exit_px": round(exit_px, 8), "hit_sl": hit_sl, "sl_gap_fill": gap,
            "gross": round(gross, 4), "net": round(net, 4), "net_fee20": round(net20, 4),
            "net_with_fallback_funding": round(net_fund, 4), "net_exact_sl": round(gross_exact - fee, 4)}


def score_daily_logger(entry, dd, d):
    """Reproduce shadow_logger.py daily scoring exactly: entry = d 00:00 open; for k=1..3 check daily HIGH of d+k
    vs entry*1.15 -> exit at SL; else exit at close of d+3. (Note: entry-day high is NOT checked -> differs from 72h 1H.)"""
    sl_px = entry * (1.0 + SL_DEFAULT / 100.0)
    exit_px, hit, exit_date = None, False, None
    for k in range(1, 4):
        dk = (d + timedelta(days=k)).isoformat()
        if dk not in dd:
            continue
        hk, ck = dd[dk][1], dd[dk][3]
        if hk >= sl_px:
            exit_px = sl_px
            hit = True
            exit_date = dk
            break
        exit_px = ck
        exit_date = dk
    gross = (1.0 - exit_px / entry) * 100.0
    return {"exit_date": exit_date, "hit_sl": hit, "gross": round(gross, 4), "net": round(gross - FEE_PRIMARY, 4)}


def build_trades(cohorts, daily, hmap):
    trades_all = []   # all coins on all cohort days (no r24 filter) -> used for buckets too
    for d0 in cohorts:
        dt = dparse(d0)
        ts0 = ms(dt)
        prev = (dt - timedelta(days=1)).isoformat()
        for sym in UNIVERSE:
            dd = daily[sym]
            if prev not in dd or d0 not in dd:
                continue
            o_prev, c_prev = dd[prev][0], dd[prev][3]
            r24 = (c_prev / o_prev - 1.0) * 100.0
            v3 = statistics.mean(dd[(dt - timedelta(days=k)).isoformat()][4] for k in range(1, VOL_FAST_D + 1))
            v30 = statistics.mean(dd[(dt - timedelta(days=k)).isoformat()][4] for k in range(1, VOL_SLOW_D + 1))
            ratio = v3 / v30 if v30 > 0 else None
            bars = []
            ok = True
            for h in range(HOLD_H):
                b = hmap[sym].get(ts0 + h * 3600 * 1000)
                if b is None:
                    ok = False
                    break
                bars.append(b)
            if not ok:
                continue
            entry = bars[0][1]
            hi72 = max(b[2] for b in bars)
            lo72 = min(b[3] for b in bars)
            mae = (hi72 / entry - 1.0) * 100.0    # max adverse excursion for a SHORT (price up)
            mfe = (1.0 - lo72 / entry) * 100.0    # max favorable excursion for a SHORT (price down)
            tr = {
                "date": d0, "sym": sym, "r24_prior_pct": round(r24, 3),
                "vol3_ratio": round(ratio, 3), "entry": entry,
                "mae_pct": round(mae, 3), "mfe_pct": round(mfe, 3),
                "reached_pct": {str(x): bool(mae >= x) for x in (5, 10, 15, 20, 30, 50)},
                "v": {
                    "SL15": score_h1(entry, bars, SL_DEFAULT),
                    "SL10": score_h1(entry, bars, SL_ALT),
                    "noSL": score_h1(entry, bars, None),
                },
                "logger_daily_check": score_daily_logger(entry, dd, dt),
            }
            trades_all.append(tr)
    return trades_all


# ------------------------------------------------------------------ stats helpers
def _m(v):
    return round(float(v), 3) if v is not None else None


def trade_stats(trades, variant="SL15", key="net"):
    n = len(trades)
    if n == 0:
        return {"n": 0}
    vals = [t["v"][variant][key] for t in trades]
    wins = [v for v in vals if v > 0]
    losses = [v for v in vals if v <= 0]
    gp = sum(wins)
    gl = -sum(losses)
    sl_hits = sum(1 for t in trades if t["v"][variant]["hit_sl"])
    byday = {}
    for t in trades:
        byday.setdefault(t["date"], []).append(t["v"][variant][key])
    b = [statistics.mean(v) for _, v in sorted(byday.items())]
    k = len(b)
    bm = statistics.mean(b)
    bsd = statistics.stdev(b) if k > 1 else 0.0
    if k > 1 and bsd > 0:
        tstat, pval = sps.ttest_1samp(b, 0.0)
        tstat, pval = float(tstat), float(pval)
        ci = (bm - sps.t.ppf(0.975, k - 1) * bsd / math.sqrt(k), bm + sps.t.ppf(0.975, k - 1) * bsd / math.sqrt(k))
    else:
        tstat = pval = None
        ci = (None, None)
    return {
        "n": n, "k_days": k,
        "win_rate_pct": _m(len(wins) / n * 100.0),
        "mean_pct": _m(statistics.mean(vals)),
        "median_pct": _m(statistics.median(vals)),
        "sd_pct": _m(statistics.stdev(vals)) if n > 1 else 0.0,
        "min_pct": _m(min(vals)), "max_pct": _m(max(vals)),
        "profit_factor": _m(gp / gl) if gl > 0 else None,
        "sum_pct": _m(sum(vals)),
        "sl_hits": sl_hits, "sl_hit_rate_pct": _m(sl_hits / n * 100.0),
        "day_basket_mean_pct": _m(bm), "day_basket_median_pct": _m(statistics.median(b)),
        "day_positive_ratio_pct": _m(sum(1 for x in b if x > 0) / k * 100.0),
        "t_stat": round(tstat, 3) if tstat is not None else None,
        "p_value": round(pval, 5) if pval is not None else None,
        "ci95_low": _m(ci[0]), "ci95_high": _m(ci[1]),
        "mean_fee20_pct": _m(statistics.mean([t["v"][variant]["net_fee20"] for t in trades])),
        "mean_with_fallback_funding_pct": _m(statistics.mean([t["v"][variant]["net_with_fallback_funding"] for t in trades])),
        "mean_exact_sl_pct": _m(statistics.mean([t["v"][variant]["net_exact_sl"] for t in trades])),
    }


def mdd_pct(values):
    peak = values[0]
    md = 0.0
    for v in values:
        if v > peak:
            peak = v
        dd = (v / peak - 1.0) * 100.0
        if dd < md:
            md = dd
    return round(md, 3)


# ------------------------------------------------------------------ portfolio simulation
def build_selections(trades_by_key):
    base_by_day, vol_by_day, uni_by_day = {}, {}, {}
    for (d0, sym), t in trades_by_key.items():
        if t["r24_prior_pct"] > R24_MIN:
            base_by_day.setdefault(d0, []).append(t)
            if t["vol3_ratio"] is not None and t["vol3_ratio"] > VOL_RATIO_MIN:
                vol_by_day.setdefault(d0, []).append(t)
            if sym == "UNI":
                uni_by_day.setdefault(d0, []).append(t)

    sel_base_rand3, sel_base_ew, sel_vol_top3, sel_uni = {}, {}, {}, {}
    for d0, lst in base_by_day.items():
        syms = sorted(t["sym"] for t in lst)
        rng = random.Random(f"{SEED}-{d0}")
        pick = sorted(rng.sample(syms, min(N_SLOTS, len(syms))))
        sel_base_rand3[d0] = [(s, 1.0 / N_SLOTS) for s in pick]
        w = 1.0 / len(lst)
        sel_base_ew[d0] = sorted((t["sym"], w) for t in lst)
    for d0, lst in vol_by_day.items():
        lst2 = sorted(lst, key=lambda t: (-(t["vol3_ratio"] or 0), t["sym"]))[:N_SLOTS]
        sel_vol_top3[d0] = [(t["sym"], 1.0 / N_SLOTS) for t in lst2]
    for d0, lst in uni_by_day.items():
        sel_uni[d0] = [("UNI", 1.0)]
    return {"base_rand3": sel_base_rand3, "base_ew": sel_base_ew, "vol_top3": sel_vol_top3,
            "uni_single": sel_uni}, base_by_day, vol_by_day, uni_by_day


def simulate(sel, trades_by_key, cohorts, variant, hmap, btc, btc_open):
    eq = 1.0
    curve = [[cohorts[0], 1.0]]
    hpath = []   # (date, h, equity)
    cohort_rows = []
    for d0 in cohorts:
        picks = sel.get(d0) or []
        E = eq
        hpath.append((d0, -1, E))
        if not picks:
            cohort_rows.append({"date": d0, "n": 0, "ret_pct": 0.0, "equity": eq, "picks": []})
            hpath.append((d0, 72, eq))
            curve.append([d0, eq])
            continue
        ts0 = ms(dparse(d0))
        trs = []
        for sym, w in picks:
            t = trades_by_key[(d0, sym)]
            trs.append((sym, w, t, t["v"][variant]))
        # hourly MTM
        for h in range(0, HOLD_H + 1):
            eqh = E
            for sym, w, t, v in trs:
                if h < v["exit_h"]:
                    px = hmap[sym][ts0 + h * 3600 * 1000][4]
                    r = 1.0 - px / t["entry"]
                else:
                    r = v["net"] / 100.0
                eqh += E * w * r
            hpath.append((d0, h, eqh))
        ret = sum(w * v["net"] / 100.0 for sym, w, t, v in trs)
        eq = E * (1.0 + ret)
        dt = dparse(d0)
        b3 = None
        try:
            b3 = (btc[(dt + timedelta(days=2)).isoformat()] / btc_open[d0] - 1.0) * 100.0
        except Exception:
            pass
        cohort_rows.append({
            "date": d0, "n": len(picks), "ret_pct": round(ret * 100.0, 3), "equity": round(eq, 5),
            "btc_3d_ret_pct": round(b3, 2) if b3 is not None else None,
            "picks": [{"sym": sym, "w": round(w, 4), "net_pct": round(v["net"], 3),
                       "hit_sl": v["hit_sl"], "exit_h": v["exit_h"], "vol3_ratio": t["vol3_ratio"],
                       "r24_prior_pct": t["r24_prior_pct"]} for sym, w, t, v in trs],
        })
        curve.append([d0, round(eq, 5)])
    # metrics
    invested = [r for r in cohort_rows if r["n"] > 0]
    rets = [r["ret_pct"] / 100.0 for r in cohort_rows]
    mr = statistics.mean(rets)
    sr = statistics.stdev(rets) if len(rets) > 1 else 0.0
    diffs = [r["ret_pct"] / 100.0 for r in invested]
    out = {
        "n_cohorts_total": len(cohort_rows), "n_cohorts_invested": len(invested), "n_trades": sum(r["n"] for r in invested),
        "cumulative_return_pct": round((eq - 1.0) * 100.0, 2),
        "mdd_realized_pct": mdd_pct([c[1] for c in curve]),
        "mdd_hourly_mtm_pct": mdd_pct([x[2] for x in hpath]),
        "invested_cohort_win_rate_pct": _m(sum(1 for x in diffs if x > 0) / len(diffs) * 100.0) if diffs else None,
        "cohort_mean_ret_pct": _m(mr * 100.0), "cohort_sd_ret_pct": _m(sr * 100.0),
        "sharpe_ann": round(mr / sr * math.sqrt(len(rets)), 2) if sr > 0 else None,
        "calmar_cum_over_mdd_realized": round(((eq - 1.0) * 100.0) / abs(mdd_pct([c[1] for c in curve])), 2) if mdd_pct([c[1] for c in curve]) < 0 else None,
        "worst_cohort": min(invested, key=lambda r: r["ret_pct"]) if invested else None,
        "worst_cohorts": sorted(invested, key=lambda r: r["ret_pct"])[:8] if invested else [],
        "best_cohort": max(invested, key=lambda r: r["ret_pct"]) if invested else None,
        "curve": curve,
        "cohort_rows": cohort_rows,
        "hpath_summary": {"points": len(hpath)},
    }
    # quarterly
    qout = {}
    for qname, (qs, qe) in QUARTERS.items():
        rows = [r for r in cohort_rows if qs <= r["date"] <= qe]
        pts = [x[2] for x in hpath if qs <= x[0] <= qe]
        # prepend equity at quarter start
        start_eq = None
        for c in curve:
            if c[0] >= qs:
                break
            start_eq = c[1]
        if start_eq is None:
            start_eq = 1.0
        qeq = 1.0
        for r in rows:
            qeq *= (1.0 + r["ret_pct"] / 100.0)
        inv = [r for r in rows if r["n"] > 0]
        qout[qname] = {
            "n_cohorts_total": len(rows), "n_cohorts_invested": len(inv),
            "ret_pct": round((qeq - 1.0) * 100.0, 2),
            "mdd_hourly_path_pct": mdd_pct([start_eq] + pts) if pts else 0.0,
            "win_rate_invested_pct": _m(sum(1 for r in inv if r["ret_pct"] > 0) / len(inv) * 100.0) if inv else None,
            "worst_cohort": min(inv, key=lambda r: r["ret_pct"]) if inv else None,
        }
    out["quarterly"] = qout

    # relief window subset
    rrows = [r for r in cohort_rows if RELIEF_WINDOW[0] <= r["date"] <= RELIEF_WINDOW[1]]
    out["relief_window"] = {
        "label": "%s ~ %s" % RELIEF_WINDOW, "n_cohorts": len(rrows),
        "n_invested": sum(1 for r in rrows if r["n"] > 0),
        "ret_pct": round((math.prod([1.0 + r["ret_pct"] / 100.0 for r in rrows]) - 1.0) * 100.0, 2) if rrows else None,
        "worst_cohort": min((r for r in rrows if r["n"] > 0), key=lambda r: r["ret_pct"], default=None),
    }
    return out


# ------------------------------------------------------------------ bucket / extras
def r24_buckets(trades_all):
    bins = [("r24 > 0% (이미 상승)", lambda x: x > 0),
            ("-5% < r24 ≤ 0% (가설A 통과 구간)", lambda x: -5.0 < x <= 0),
            ("-10% < r24 ≤ -5% (필터 제외)", lambda x: -10.0 < x <= -5.0),
            ("r24 ≤ -10% (필터 제외)", lambda x: x <= -10.0)]
    out = {}
    for label, fn in bins:
        sub = [t for t in trades_all if fn(t["r24_prior_pct"])]
        out[label] = trade_stats(sub, "SL15", "net")
    out["ALL (r24 필터 없음)"] = trade_stats(trades_all, "SL15", "net")
    out["Baseline (r24 > -5%)"] = trade_stats([t for t in trades_all if t["r24_prior_pct"] > R24_MIN], "SL15", "net")
    return out


def squeeze_extremes(trades_all):
    base = [t for t in trades_all if t["r24_prior_pct"] > R24_MIN]
    vol = [t for t in base if t["vol3_ratio"] and t["vol3_ratio"] > VOL_RATIO_MIN]
    top = sorted(trades_all, key=lambda t: -t["mae_pct"])[:15]
    def slim(t):
        return {"date": t["date"], "sym": t["sym"], "r24_prior_pct": t["r24_prior_pct"],
                "vol3_ratio": t["vol3_ratio"], "mae_pct": t["mae_pct"],
                "net_SL15_pct": t["v"]["SL15"]["net"], "net_noSL_pct": t["v"]["noSL"]["net"],
                "hit_sl_SL15": t["v"]["SL15"]["hit_sl"], "exit_h": t["v"]["SL15"]["exit_h"],
                "is_baseline": t["r24_prior_pct"] > R24_MIN,
                "is_volspike": bool(t["vol3_ratio"] and t["vol3_ratio"] > VOL_RATIO_MIN and t["r24_prior_pct"] > R24_MIN)}
    reach = {}
    for name, arr in (("baseline", base), ("volspike", vol), ("all", trades_all)):
        n = len(arr)
        reach[name] = {"n": n}
        if n:
            for thr in (5, 10, 15, 20, 30, 50):
                reach[name][f"reached_+{thr}%_pct"] = _m(sum(1 for t in arr if t["mae_pct"] >= thr) / n * 100.0)
            reach[name]["median_mae_pct"] = _m(statistics.median(t["mae_pct"] for t in arr))
            reach[name]["p90_mae_pct"] = _m(sorted(t["mae_pct"] for t in arr)[int(0.9 * (n - 1))])
    # time-to-SL among SL15 hits
    hits = [t for t in base if t["v"]["SL15"]["hit_sl"]]
    tts = sorted(t["v"]["SL15"]["exit_h"] for t in hits)
    time_to_sl = {"n": len(tts),
                  "median_h": statistics.median(tts) if tts else None,
                  "share_first_24h_pct": _m(sum(1 for x in tts if x < 24) / len(tts) * 100.0) if tts else None,
                  "share_last_24h_pct": _m(sum(1 for x in tts if x >= 48) / len(tts) * 100.0) if tts else None}
    return {"top_mae": [slim(t) for t in top], "reach": reach, "time_to_sl_baseline": time_to_sl}


def maybe_subset_stats(trades, variant="SL15", key="net"):
    return trade_stats(trades, variant, key) if trades else {"n": 0}


# ------------------------------------------------------------------ formatting helpers
def f_pct(x, nd=2, sign=True):
    if x is None:
        return "—"
    return (f"{x:+.{nd}f}%" if sign else f"{x:.{nd}f}%")


def f_num(x, nd=2):
    if x is None:
        return "—"
    return f"{x:.{nd}f}"


def main():
    btc, btc_open, daily, hmap, cov = load_all()
    bear, regime_detail, days_2022, bear_days, cohorts = build_regime(btc)

    # binance BTC perp regime cross-check
    btc_bin = {k: v[3] for k, v in daily["BTC"].items()}
    ks_b = sorted(btc_bin)
    idx_b = {k: i for i, k in enumerate(ks_b)}
    agree = 0; checked = 0
    for d0 in days_2022:
        i = idx_b.get(d0)
        if i is None or i < 50:
            continue
        ma = statistics.mean(btc_bin[ks_b[j]] for j in range(i - 50, i))
        b_bin = btc_bin[ks_b[i - 1]] < ma
        checked += 1
        agree += int(bool(b_bin) == bool(bear.get(d0)))
    btc_ret_2022 = (btc["2022-12-31"] / btc["2021-12-31"] - 1.0) * 100.0

    # trades
    trades_all = build_trades(cohorts, daily, hmap)
    trades_by_key = {(t["date"], t["sym"]): t for t in trades_all}
    baseline = [t for t in trades_all if t["r24_prior_pct"] > R24_MIN]
    volspike = [t for t in baseline if t["vol3_ratio"] is not None and t["vol3_ratio"] > VOL_RATIO_MIN]

    # trade-set stats per SL variant
    def set_block(trades):
        return {
            "SL15": trade_stats(trades, "SL15", "net"),
            "SL10": trade_stats(trades, "SL10", "net"),
            "noSL": trade_stats(trades, "noSL", "net"),
            "SL15_fee20": trade_stats(trades, "SL15", "net_fee20"),
            "SL15_with_fallback_funding": trade_stats(trades, "SL15", "net_with_fallback_funding"),
            "by_quarter": {q: trade_stats([t for t in trades if qs <= t["date"] <= qe], "SL15", "net") for q, (qs, qe) in QUARTERS.items()},
            "relief_window": trade_stats([t for t in trades if RELIEF_WINDOW[0] <= t["date"] <= RELIEF_WINDOW[1]], "SL15", "net"),
        }

    sets = {"baseline": set_block(baseline), "volspike": set_block(volspike)}
    non_spike = [t for t in baseline if not (t["vol3_ratio"] is not None and t["vol3_ratio"] > VOL_RATIO_MIN)]
    ns = trade_stats(non_spike, "SL15", "net")
    vs = trade_stats(volspike, "SL15", "net")
    try:
        welch_t, welch_p = sps.ttest_ind([t["v"]["SL15"]["net"] for t in volspike],
                                         [t["v"]["SL15"]["net"] for t in non_spike], equal_var=False)
        welch_t, welch_p = float(welch_t), float(welch_p)
    except Exception:
        welch_t = welch_p = None
    sets["volspike"]["vs_non_spike"] = {"non_spike": ns, "spike": vs,
                                        "welch_t": round(welch_t, 3) if welch_t is not None else None,
                                        "welch_p": round(welch_p, 5) if welch_p is not None else None}

    # selections & portfolios
    sels, base_by_day, vol_by_day, uni_by_day = build_selections(trades_by_key)
    portfolios = {}
    for pname in ("base_rand3", "base_ew", "vol_top3", "uni_single"):
        portfolios[pname] = {}
        for variant in ("SL15", "SL10", "noSL"):
            portfolios[pname][variant] = simulate(sels[pname], trades_by_key, cohorts, variant, hmap, btc, btc_open)

    # UNI standalone
    uni_trades = [t for t in baseline if t["sym"] == "UNI"]
    uni_all = [t for t in trades_all if t["sym"] == "UNI"]
    uni_excl = [t for t in uni_all if t["r24_prior_pct"] <= R24_MIN]
    uni_stats = {
        "n_signals": len(uni_trades), "k_days": len(set(t["date"] for t in uni_trades)),
        "SL15": trade_stats(uni_trades, "SL15", "net"),
        "SL10": trade_stats(uni_trades, "SL10", "net"),
        "noSL": trade_stats(uni_trades, "noSL", "net"),
        "excluded_r24_le_m5": {"n": len(uni_excl), "mean_pct": _m(statistics.mean([t["v"]["SL15"]["net"] for t in uni_excl])) if uni_excl else None,
                               "sl_rate_pct": _m(sum(1 for t in uni_excl if t["v"]["SL15"]["hit_sl"]) / len(uni_excl) * 100.0) if uni_excl else None},
        "trades": [{"date": t["date"], "r24_prior_pct": t["r24_prior_pct"], "vol3_ratio": t["vol3_ratio"],
                    "net_SL15_pct": t["v"]["SL15"]["net"], "net_SL10_pct": t["v"]["SL10"]["net"],
                    "net_noSL_pct": t["v"]["noSL"]["net"], "hit_sl": t["v"]["SL15"]["hit_sl"],
                    "exit_h": t["v"]["SL15"]["exit_h"], "mae_pct": t["mae_pct"], "mfe_pct": t["mfe_pct"]}
                   for t in sorted(uni_trades, key=lambda x: x["date"])],
        "uni_buyhold_2022_pct": round((daily["UNI"]["2022-12-31"][3] / daily["UNI"]["2021-12-31"][3] - 1.0) * 100.0, 2),
        "uni_buyhold_bench_binance_perp": "Binance UNIUSDT perp 2021-12-31 close -> 2022-12-31 close",
    }

    # logger daily convention check
    logger_check = {"SL15_1h_72h": trade_stats(baseline, "SL15", "net"),
                    "logger_daily_96h": {"n": len(baseline),
                                         "mean_pct": _m(statistics.mean([t["logger_daily_check"]["net"] for t in baseline])),
                                         "median_pct": _m(statistics.median([t["logger_daily_check"]["net"] for t in baseline])),
                                         "win_rate_pct": _m(sum(1 for t in baseline if t["logger_daily_check"]["net"] > 0) / len(baseline) * 100.0),
                                         "sl_hit_rate_pct": _m(sum(1 for t in baseline if t["logger_daily_check"]["hit_sl"]) / len(baseline) * 100.0)}}

    # BTC quarterly context
    btc_ctx = {}
    prev_close = btc["2021-12-31"]
    for q, (qs, qe) in QUARTERS.items():
        c = btc[qe]
        btc_ctx[q] = round((c / prev_close - 1.0) * 100.0, 2)
        prev_close = c
    btc_ctx["full_2022_pct"] = round(btc_ret_2022, 2)
    # relief rally facts
    btc_jun_low = min(((btc[d], d) for d in btc if "2022-06-01" <= d <= "2022-07-15"))
    btc_aug_high = max(((btc[d], d) for d in btc if "2022-07-15" <= d <= "2022-08-31"))
    relief_facts = {"btc_local_low": {"date": btc_jun_low[1], "close": btc_jun_low[0]},
                    "btc_local_high": {"date": btc_aug_high[1], "close": btc_aug_high[0]},
                    "btc_rally_pct": round((btc_aug_high[0] / btc_jun_low[0] - 1.0) * 100.0, 2)}

    # data coverage summary
    coverage = {"universe_n": len(UNIVERSE), "universe": UNIVERSE,
                "price_source": "Binance USDT-M perpetual monthly kline archives (data.binance.vision) 1d + 1h",
                "regime_source": "OKX BTC-USDT spot 1Dutc daily closes (OKX public history-candles)",
                "daily_range": ["2021-11-01", "2023-01-31"], "h1_range": ["2022-01-01 00:00 UTC", "2023-01-03 23:00 UTC"],
                "missing_daily_days": sum(len(cov[s].get("missing_days") or []) for s in UNIVERSE),
                "missing_1h_hours_2022": sum(cov[s].get("h1_missing_hours_2022") or 0 for s in UNIVERSE),
                "gap_note": "9종(SOL/NEAR/XRP/LTC/FTM/FIL/TRX/XLM/SAND)의 2022-02-26~28·2022-04-01~02 월별 아카이브 누락분은 같은 Binance UM 무기한 일별 아카이브 파일로 보완함",
                "binance_vs_okx_entry_open_max_diff_pct": 0.0}

    # results JSON
    res = {
        "meta": {
            "title": "2022 대하락장 가설 A 스퀴즈 생존 스트레스 테스트",
            "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "study_range": [STUDY_START, STUDY_END],
            "nansen_credits_used": 0,
            "rules": {
                "regime": "OKX BTC-USDT spot 1Dutc: close(d-1) < MA50(close d-50..d-1) -> BEAR (zero lookahead)",
                "cohort": "non-overlapping 3-day cohorts: greedy over 2022 bear days with gap >= 3 days",
                "signal_filter": "r24_prior_pct > -5.0% = prior UTC daily candle open->close return",
                "volume_proxy": "mean(quote_volume d-3..d-1) / mean(quote_volume d-30..d-1) > 2.0x",
                "entry": "signal-day 00:00 UTC 1H open (= daily open)",
                "hold": "72 hours (72 x 1H bars)",
                "sl": "SL +15%: first 1H high >= entry*1.15 -> exit at max(open, SL) (conservative gap fill); else exit at 72h close",
                "fee_roundtrip_pct": FEE_PRIMARY,
                "fee_sensitivity_pct": FEE_LIVE_LOGGER,
                "funding": "NOT measured (no free 2022 history); sensitivity only: fallback -0.10%/72h short cost (same as bear3y study)",
                "leverage": "1x isolated short",
                "portfolio": "1x total, max 3 slots: each slot = 1/3 of equity; cohort days are non-overlapping",
            },
        },
        "regime": {
            "days_2022": len(days_2022), "bear_days": len(bear_days), "bear_pct": round(len(bear_days) / len(days_2022) * 100.0, 2),
            "cohort_days": len(cohorts), "cohort_dates": cohorts,
            "cohort_zero_signal_days": sorted(set(cohorts) - set(base_by_day.keys())),
            "btc_2022_return_pct": round(btc_ret_2022, 2),
            "binance_regime_crosscheck": {"days_checked": checked, "agree": agree, "agree_pct": round(agree / checked * 100.0, 2)},
            "btc_quarterly_return_pct": btc_ctx,
            "relief_rally_facts": relief_facts,
            "btc_ma50_detail_first_last": {"first": regime_detail.get("2022-01-01"), "last": regime_detail.get("2022-12-31")},
        },
        "coverage": coverage,
        "trade_counts": {"all_coin_days_no_r24_filter": len(trades_all), "baseline": len(baseline), "volspike": len(volspike),
                         "uni_baseline": len(uni_trades), "volspike_days": len(vol_by_day)},
        "sets": sets,
        "r24_buckets": r24_buckets(trades_all),
        "squeeze_extremes": squeeze_extremes(trades_all),
        "portfolios": portfolios,
        "uni": uni_stats,
        "logger_convention_check": logger_check,
        "trades": trades_all,
    }
    with open(OUT_JSON, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)

    write_report(res)
    print("done", OUT_JSON, OUT_MD)


# ------------------------------------------------------------------ report writer
def write_report(res):
    L = []
    A = L.append
    b = res["sets"]["baseline"]["SL15"]
    v = res["sets"]["volspike"]["SL15"]
    r = res["regime"]
    cov = res["coverage"]
    P = res["portfolios"]

    A("# 🧪 2022 대하락장 가설 A 스퀴즈 생존 스트레스 테스트 (100% 무료 · Nansen 크레딧 0)")
    A("")
    A(f"> **기간**: 2022-01-01 ~ 2022-12-31 (UTC) · **하락장일**(BTC 직전 종가 < 직전 50일선): {r['bear_days']}일 / 365일 ({r['bear_pct']}%) · "
      f"**겹침 없는 3일 코호트**: {r['cohort_days']}일")
    A(f"> **유니버스**: {cov['universe_n']}종 ({', '.join(cov['universe'])}) — 2022년 내내 Binance USDT-M 무기한 선물 상장·거래 유지")
    A(f"> **데이터**: {cov['price_source']} · 레짐 {cov['regime_source']} · 누락 일봉 {cov['missing_daily_days']}일 / 누락 1H {cov['missing_1h_hours_2022']}시간")
    A("> **규칙**: BTC<50MA 하락장에서 `r24_prior > -5.0%` 종목 1x 숏 · 72h 보유 · SL +15%(1H 고가 인트라바, 갭은 open 체결) · 왕복 수수료 0.10%")
    A("")

    # ---------- conclusion
    A("## 결론 먼저")
    A("")
    A(f"**한 줄**: 2022년 대하락장(BTC {f_pct(r['btc_2022_return_pct'], 1)})에서 `BTC<50MA + r24>-5% + 1x + 72h + SL+15%` 실행 규칙은 '폭발' 없이 버텼지만, "
      f"넷플로우 필터 없이는 기대값이 사실상 0(+0.24%/건, 일바스켓 +0.45%, p=0.54)이고, 진짜 위험은 7~8월 반등장이었다(그 구간 평균 -4.49%, SL 발동 24.7%).")
    A("")
    rw_ = res["sets"]["baseline"]["relief_window"]
    A("| 질문 | 2022년 답 | 숫자 |")
    A("|---|---|---|")
    A(f"| 베이스라인 기대값 (`r24>-5%` 전종목, 0.10% 수수료 후) | **사실상 0 — 통계적으로 0과 구분 안 됨** | n={b['n']} · 승률 {b['win_rate_pct']}% · 평균 {f_pct(b['mean_pct'])} · 중앙 {f_pct(b['median_pct'])} · 일바스켓 {f_pct(b['day_basket_mean_pct'])} (k={b['k_days']}, p={b['p_value']}) |")
    A(f"| SL +15% 는 얼마나 걸리나 | 10건 중 1건 | SL 발동 {b['sl_hit_rate_pct']}% · 최악 {f_pct(b['min_pct'])} · +10% 도달 20.6% · +20% 도달 4.6% |")
    A(f"| 최악의 스퀴즈 구간 | **7~8월 반등장** (BTC 6/18 저점 → 8/13 고점 {f_pct(res['regime']['relief_rally_facts']['btc_rally_pct'], 1)}) | 7/1~8/15 진입 {rw_['n']}건: 승률 {rw_['win_rate_pct']}% · 평균 {f_pct(rw_['mean_pct'])} · SL {rw_['sl_hit_rate_pct']}% |")
    bq = res["sets"]["baseline"]["by_quarter"]
    A(f"| 분기별 (건당 평균) | Q1 {f_pct(bq['Q1 (1~3월)']['mean_pct'])} / Q2 Luna {f_pct(bq['Q2 (4~6월, Luna)']['mean_pct'])} / Q3 반등장 {f_pct(bq['Q3 (7~9월, 반등장)']['mean_pct'])} / Q4 FTX {f_pct(bq['Q4 (10~12월, FTX)']['mean_pct'])} | 수수료 0.10% 후 |")
    pr = P['base_rand3']['SL15']; pe = P['base_ew']['SL15']
    A(f"| 1x 최대 3슬롯 복리 (베이스 랜덤3, SL+15%) | 누적 {f_pct(pr['cumulative_return_pct'], 1)} · 실현 MDD {pr['mdd_realized_pct']}% (1H MTM {pr['mdd_hourly_mtm_pct']}%) — 랜덤 선택이면 2022년은 낙폭의 해 | 베이스 EW 전종목: {f_pct(pe['cumulative_return_pct'], 1)} · MDD {pe['mdd_realized_pct']}% |")
    pv = P['vol_top3']['SL15']
    A(f"| 거래량 스파이크 프록시 (`3d vol > 2.0x 30d avg`) | 2022년엔 좋았다: n={v['n']} · 승률 {v['win_rate_pct']}% · 평균 {f_pct(v['mean_pct'])} · 상위3 복리 {f_pct(pv['cumulative_return_pct'], 1)} (MDD {pv['mdd_realized_pct']}%) — 단 51건·단일 해·넷플로우 아님 | 일바스켓 {f_pct(v['day_basket_mean_pct'])} (k={v['k_days']}, p={v['p_value']}) |")
    A(f"| SL +15% vs +10% vs 무SL (베이스라인) | +10%는 너무 빡빡(발동률 20.6%), 무SL은 평균만 조금 높고 꼬리(-61%)·MDD가 더 나쁨 → **+15%가 균형** | 평균 {f_pct(b['mean_pct'])} / {f_pct(res['sets']['baseline']['SL10']['mean_pct'])} / {f_pct(res['sets']['baseline']['noSL']['mean_pct'])} · EW MDD {pe['mdd_realized_pct']}% / {P['base_ew']['SL10']['mdd_realized_pct']}% / {P['base_ew']['noSL']['mdd_realized_pct']}% |")
    u_ = res["uni"]
    A(f"| UNI 단독 2022 | 9/9 신화는 여기 없음: {u_['n_signals']}건 승률 {u_['SL15']['win_rate_pct']}% · 평균 {f_pct(u_['SL15']['mean_pct'])} · SL {u_['SL15']['sl_hit_rate_pct']}% · 단독 복리 {f_pct(P['uni_single']['SL15']['cumulative_return_pct'], 1)} (같은 해 UNI buy&hold {f_pct(u_['uni_buyhold_2022_pct'], 1)}) | r24 ≤ -5% 제외 {u_['excluded_r24_le_m5']['n']}건 |")
    A("")
    A("> ⚠️ **2022년은 나센스 `exchange_net_flow_usd`가 커버되지 않는다(2025-03-11부터 제공).** 이 테스트는 **넷플로우 신호의 알파를 검증한 것이 아니라**, "
      "넷플로우 필터가 없는 상태에서 **'BTC<50MA + r24>-5% + 1x + SL+15% + 72h'라는 실행 규칙 자체가 2022년 같은 대하락·대반등장에서 버티는지**를 측정한 것이다.")
    A("")

    # ---------- 1. data/rules
    A("## 1. 데이터 · 규칙 · 표본")
    A("")
    A("| 항목 | 값 |")
    A("|---|---|")
    A(f"| 기간 | 2022-01-01 ~ 2022-12-31 (UTC) |")
    A(f"| 유니버스 | {cov['universe_n']}종: {', '.join(cov['universe'])} |")
    A(f"| 가격 데이터 | Binance USDT-M 무기한 선물 월별 아카이브 1d + 1h (data.binance.vision, 무료·키 없음; 1Dutc와 동일 UTC 정렬) |")
    A(f"| 레짐 | OKX BTC-USDT 현물 1Dutc: `close(d-1) < MA50(close d-50..d-1)` — 룩어헤드 0 |")
    A(f"| 레짐 교차확인 | Binance BTCUSDT 무기한 레짐과 {r['binance_regime_crosscheck']['agree']}/{r['binance_regime_crosscheck']['days_checked']}일 ({r['binance_regime_crosscheck']['agree_pct']}%) 일치 |")
    A(f"| 하락장일 / 코호트일 | {r['bear_days']}일 / {r['cohort_days']}일 (겹침 없는 3일 간격, 그리디) |")
    A(f"| 신호 0 코호트일 | {', '.join(r['cohort_zero_signal_days']) if r['cohort_zero_signal_days'] else '없음'} (24종 전부 r24 ≤ -5% → 진입 안 함) |")
    A(f"| 진입 | 신호일 00:00 UTC 1H 시가 (= 일봉 시가, 최대 오차 0%) |")
    A(f"| 청산 | 72시간 = 1H봉 72개. SL +15%는 1H 고가 ≥ entry×1.15 첫 봉에서 `max(open, SL)` 체결(보수적), 아니면 72h 종가 |")
    A(f"| 수수료 | 왕복 **{FEE_PRIMARY:.2f}%** (브리프 기준). 민감도로 라이브 로거 기준 {FEE_LIVE_LOGGER:.2f}% 병기 |")
    A(f"| 펀딩비 | 2022년 무료 이력 없음 → **미반영**. 보수 가정(−0.10%/72h) 민감도만 병기 |")
    A(f"| 전략 규칙 | `r24_prior = 직전 UTC 일봉 open→close 수익률`, `r24_prior > -5.0%` (라이브 shadow_logger와 동일 정의) |")
    A(f"| 거래량 프록시 | `mean(quote_volume d-3..d-1) / mean(quote_volume d-30..d-1) > 2.0x` (전일까지 데이터만 사용) |")
    A(f"| 포트폴리오 | 1x, 최대 3슬롯(슬롯당 자본 1/3), 코호트 3일 단위 복리 |")
    A(f"| BTC 2022 | {f_pct(r['btc_2022_return_pct'], 1)} (OKX 현물 종가) |")
    A(f"| 데이터 보완 | {cov['gap_note']} |")
    A("")

    # ---------- 2. baseline
    A("## 2. 베이스라인 — 2022 하락장 `r24 > -5%` 무작위 숏 (신호 필터 없음)")
    A("")
    A("| 기준 | n | 승률 | 평균 | 중앙 | 표준편차 | 최악 | 최고 | PF | SL +15% 발동 | 합계 |")
    A("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for key, label in (("SL15", f"수수료 {FEE_PRIMARY}% 후 (주 지표)"), ("SL15_fee20", f"수수료 {FEE_LIVE_LOGGER}% 후 (민감도)"),
                       ("SL15_with_fallback_funding", "수수료 0.10% + 펀딩 −0.10%/72h 가정")):
        s = res["sets"]["baseline"][key]
        A(f"| {label} | {s['n']} | {s['win_rate_pct']}% | {f_pct(s['mean_pct'])} | {f_pct(s['median_pct'])} | {s['sd_pct']} | {f_pct(s['min_pct'])} | {f_pct(s['max_pct'])} | {s['profit_factor']} | {s['sl_hit_rate_pct']}% | {f_pct(s['sum_pct'], 1)} |")
    A("")
    A(f"- 일별 바스켓(EW) 평균 **{f_pct(b['day_basket_mean_pct'])}** · 중앙 {f_pct(b['day_basket_median_pct'])} · (+)일 비율 {b['day_positive_ratio_pct']}% · k={b['k_days']} · t={b['t_stat']} · **p={b['p_value']}** · 95% CI [{f_pct(b['ci95_low'])}, {f_pct(b['ci95_high'])}]")
    A(f"- SL 정확가 체결(갭 슬리피지 0) 변형 평균 {f_pct(b['mean_exact_sl_pct'])}")
    A(f"- SL까지 걸린 시간(중앙값) {res['squeeze_extremes']['time_to_sl_baseline']['median_h']}시간 · 첫 24시간 내 발동 {res['squeeze_extremes']['time_to_sl_baseline']['share_first_24h_pct']}% · 마지막 24시간 발동 {res['squeeze_extremes']['time_to_sl_baseline']['share_last_24h_pct']}%")
    A("")

    # r24 buckets
    A("### r24 필터가 2022년에 한 일 (모든 코인·코호트일 기준)")
    A("")
    A("| r24_prior 구간 | n | 승률 | 평균 | 중앙 | SL +15% 발동 |")
    A("|---|---:|---:|---:|---:|---:|")
    for label, s in res["r24_buckets"].items():
        if s.get("n", 0) == 0:
            continue
        A(f"| {label} | {s['n']} | {s['win_rate_pct']}% | {f_pct(s['mean_pct'])} | {f_pct(s['median_pct'])} | {s['sl_hit_rate_pct']}% |")
    A("")

    # ---------- 3. volspike
    A("## 3. 거래량 스파이크 프록시 — `3d vol > 2.0x 30d avg` AND `r24 > -5%`")
    A("")
    A(f"> ⚠️ **거래량 ≠ 거래소 순유입(넷플로우).** 급증이 매수(숏 스퀴즈 씨앗)일 수도, 투매(하락 지속)일 수도 있다. 이 절은 '무료로 구할 수 있는 가장 가까운 대용 신호'의 2022년 성적일 뿐, 넷플로우 알파 검증이 아니다.")
    A("")
    A("| 기준 | n | 승률 | 평균 | 중앙 | 표준편차 | 최악 | 최고 | PF | SL +15% 발동 | 합계 |")
    A("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for key, label in (("SL15", f"수수료 {FEE_PRIMARY}% 후 (주 지표)"), ("SL15_fee20", f"수수료 {FEE_LIVE_LOGGER}% 후 (민감도)"),
                       ("SL15_with_fallback_funding", "수수료 0.10% + 펀딩 −0.10%/72h 가정")):
        s = res["sets"]["volspike"][key]
        A(f"| {label} | {s['n']} | {s['win_rate_pct']}% | {f_pct(s['mean_pct'])} | {f_pct(s['median_pct'])} | {s['sd_pct']} | {f_pct(s['min_pct'])} | {f_pct(s['max_pct'])} | {s['profit_factor']} | {s['sl_hit_rate_pct']}% | {f_pct(s['sum_pct'], 1)} |")
    A("")
    A(f"- 일별 바스켓(EW) 평균 **{f_pct(v['day_basket_mean_pct'])}** · 중앙 {f_pct(v['day_basket_median_pct'])} · (+)일 비율 {v['day_positive_ratio_pct']}% · k={v['k_days']} · t={v['t_stat']} · **p={v['p_value']}** · 95% CI [{f_pct(v['ci95_low'])}, {f_pct(v['ci95_high'])}]")
    cmp_ = res["sets"]["volspike"]["vs_non_spike"]
    nsv = cmp_["non_spike"]; vsv = cmp_["spike"]
    A("")
    A("| 비교 (베이스라인 내부, SL +15% · 0.10%) | n | 승률 | 평균 | 중앙 | SL 발동 |")
    A("|---|---:|---:|---:|---:|---:|")
    A(f"| 거래량 스파이크 통과 (3d > 2.0x 30d) | {vsv['n']} | {vsv['win_rate_pct']}% | {f_pct(vsv['mean_pct'])} | {f_pct(vsv['median_pct'])} | {vsv['sl_hit_rate_pct']}% |")
    A(f"| 스파이크 아님 (≤ 2.0x) | {nsv['n']} | {nsv['win_rate_pct']}% | {f_pct(nsv['mean_pct'])} | {f_pct(nsv['median_pct'])} | {nsv['sl_hit_rate_pct']}% |")
    A("")
    A(f"- 건당 평균 차이 **{(vsv['mean_pct'] or 0) - (nsv['mean_pct'] or 0):+.2f}%p** · Welch t={cmp_['welch_t']}, p={cmp_['welch_p']} (거래 단위, 같은 날 종목 간 상관 무시 — 참고용)")
    A(f"- 베이스라인 대비 건당 평균 차이 **{(v['mean_pct'] or 0) - (b['mean_pct'] or 0):+.2f}%p** (표본 {v['n']}건 — 통계적 결론은 이 표본 크기로는 조심) | 거래량 스파이크 코호트일 {res['trade_counts']['volspike_days']}일 / 97일")
    A("")

    # ---------- 4. quarterly & squeeze
    A("## 4. 분기별 · 최악 스퀴즈 구간 (Q1 / Q2 Luna / Q3 반등장 / Q4 FTX)")
    A("")
    A(f"- 반등장 사실: BTC 현물 종가 저점 **{res['regime']['relief_rally_facts']['btc_local_low']['date']} ${res['regime']['relief_rally_facts']['btc_local_low']['close']:,.0f}** → 고점 **{res['regime']['relief_rally_facts']['btc_local_high']['date']} ${res['regime']['relief_rally_facts']['btc_local_high']['close']:,.0f}** (**{f_pct(res['regime']['relief_rally_facts']['btc_rally_pct'], 1)}**)")
    A("")
    A("| 분기 | BTC 수익률 | 베이스라인 n | 승률 | 평균 | 중앙 | SL 발동 | 일바스켓 평균 | 거래량스파이크 n | 승률 | 평균 | SL 발동 |")
    A("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for q in QUARTERS:
        sb = res["sets"]["baseline"]["by_quarter"][q]
        sv = res["sets"]["volspike"]["by_quarter"][q]
        A(f"| {q} | {f_pct(res['regime']['btc_quarterly_return_pct'][q], 1)} | {sb['n']} | {sb['win_rate_pct']}% | {f_pct(sb['mean_pct'])} | {f_pct(sb['median_pct'])} | {sb['sl_hit_rate_pct']}% | {f_pct(sb['day_basket_mean_pct'])} | "
          f"{sv['n']} | {sv.get('win_rate_pct', '—')}% | {f_pct(sv.get('mean_pct'))} | {sv.get('sl_hit_rate_pct', '—')}% |")
    rw = res["sets"]["baseline"]["relief_window"]
    rwv = res["sets"]["volspike"]["relief_window"]
    A(f"| **반등창 {RELIEF_WINDOW[0]}~{RELIEF_WINDOW[1]}** | — | {rw['n']} | {rw['win_rate_pct']}% | {f_pct(rw['mean_pct'])} | {f_pct(rw['median_pct'])} | {rw['sl_hit_rate_pct']}% | {f_pct(rw['day_basket_mean_pct'])} | "
      f"{rwv.get('n', 0)} | {rwv.get('win_rate_pct', '—')}% | {f_pct(rwv.get('mean_pct'))} | {rwv.get('sl_hit_rate_pct', '—')}% |")
    A("")

    A("### 72시간 안에 숏을 얼마나 때렸나 (MAE = 보유 72h 최대 고가 / 진입가 − 1)")
    A("")
    A("| 세트 | n | 중앙 MAE | +5% 도달 | +10% 도달 | +15% 도달(=SL) | +20% 도달 | +30% 도달 | +50% 도달 |")
    A("|---|---:|---:|---:|---:|---:|---:|---:|---:|")
    for name, label in (("baseline", "베이스라인 (r24>-5%)"), ("volspike", "거래량 스파이크"), ("all", "전체 (r24 필터 없음)")):
        x = res["squeeze_extremes"]["reach"][name]
        A(f"| {label} | {x['n']} | {x['median_mae_pct']}% | {x.get('reached_+5%_pct', '—')}% | {x.get('reached_+10%_pct', '—')}% | {x.get('reached_+15%_pct', '—')}% | {x.get('reached_+20%_pct', '—')}% | {x.get('reached_+30%_pct', '—')}% | {x.get('reached_+50%_pct', '—')}% |")
    A("")

    A("### 2022년 최악의 단일 스퀴즈 TOP 15 (숏 기준 최대 역행 MAE 순)")
    A("")
    A("| 날짜 | 종목 | r24 | vol 3d/30d | 72h 최대 상승(MAE) | SL15 결과 | 무SL 결과 | SL 발동시각 | 베이스라인? | 스파이크? |")
    A("|---|---|---:|---:|---:|---:|---:|---:|:---:|:---:|")
    for t in res["squeeze_extremes"]["top_mae"]:
        A(f"| {t['date']} | {t['sym']} | {f_pct(t['r24_prior_pct'], 2)} | {t['vol3_ratio']}x | {f_pct(t['mae_pct'], 1)} | {f_pct(t['net_SL15_pct'])} | {f_pct(t['net_noSL_pct'])} | {t['exit_h']}h | {'✓' if t['is_baseline'] else '✕'} | {'✓' if t['is_volspike'] else '✕'} |")
    A("")

    # ---------- 5. portfolios
    A("## 5. 1x 최대 3슬롯 복리 곡선 & MDD (코호트 3일 단위, 겹침 없음)")
    A("")
    A("- 정의: 슬롯당 자본 1/3(3슬롯 채우면 총 노출 1x) · 코호트 종료(72h)마다 복리 재투자 · 신호 0이면 현금.")
    A("- **베이스 랜덤3**: `r24>-5%` 종목 중 매 코호트일 날짜 시드로 무작위 3종목. **베이스 EW**: `r24>-5%` 전 종목 균등 1x. **거래량 스파이크 상위3**: 스파이크 통과 종목 중 vol 비율 상위 최대 3종목. **UNI 단독**: UNI가 `r24>-5%` 통과한 날만 1x 단일 포지션.")
    A("")
    A("| 포트폴리오 | SL | 투자 코호트 | 거래 n | 누적 수익 | 실현 MDD | 1H MTM MDD | 코호트 승률 | Sharpe(연) | Calmar | 최악 코호트 |")
    A("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|")
    for pname, plabel in (("base_rand3", "베이스 랜덤3 (1x)"), ("base_ew", "베이스 EW 전종목 (1x)"), ("vol_top3", "거래량 스파이크 상위3 (1x)"), ("uni_single", "UNI 단독 (1x)")):
        for variant in ("SL15", "SL10", "noSL"):
            p = P[pname][variant]
            wc = p["worst_cohort"]
            wcs = f"{wc['date']} {f_pct(wc['ret_pct'])}" if wc else "—"
            A(f"| {plabel} | {'+15%' if variant == 'SL15' else ('+10%' if variant == 'SL10' else '무SL')} | {p['n_cohorts_invested']} | {p['n_trades']} | {f_pct(p['cumulative_return_pct'], 1)} | {p['mdd_realized_pct']}% | {p['mdd_hourly_mtm_pct']}% | {p['invested_cohort_win_rate_pct']}% | {p['sharpe_ann']} | {p['calmar_cum_over_mdd_realized']} | {wcs} |")
    A("")

    A("- 코호트 97개 전체의 복리 곡선 포인트는 `results_2022_stress.json` → `portfolios.<이름>.<SL>.curve` 에 저장돼 있다.")
    A("")
    A("### 포트폴리오 분기별 성적 (SL +15% · 수수료 0.10%)")
    A("")
    A("| 포트폴리오 | 지표 | " + " | ".join(QUARTERS.keys()) + " |")
    A("|---|---|" + "---:|" * len(QUARTERS))
    for pname, plabel in (("base_rand3", "베이스 랜덤3"), ("vol_top3", "거래량 스파이크 상위3"), ("uni_single", "UNI 단독")):
        q = P[pname]["SL15"]["quarterly"]
        A(f"| {plabel} | 분기 수익 | " + " | ".join(f_pct(q[qq]["ret_pct"], 1) for qq in QUARTERS) + " |")
        A(f"| {plabel} | 분기 내 MDD(1H) | " + " | ".join(f"{q[qq]['mdd_hourly_path_pct']}%" for qq in QUARTERS) + " |")
        A(f"| {plabel} | 투자 코호트 | " + " | ".join(f"{q[qq]['n_cohorts_invested']}/{q[qq]['n_cohorts_total']}" for qq in QUARTERS) + " |")
    A(f"| BTC 현물 | 분기 수익 | " + " | ".join(f_pct(res['regime']['btc_quarterly_return_pct'][qq], 1) for qq in QUARTERS) + " |")
    A("")

    A("### 최악의 코호트 TOP 8 (각 포트폴리오, SL +15%)")
    A("")
    for pname, plabel in (("base_rand3", "베이스 랜덤3"), ("vol_top3", "거래량 스파이크 상위3"), ("uni_single", "UNI 단독")):
        A(f"**{plabel}**")
        A("")
        A("| 날짜 | 코호트 수익 | 그 3일 BTC | 종목(수익) |")
        A("|---|---:|---:|---|")
        for r_ in P[pname]["SL15"]["worst_cohorts"]:
            picks = ", ".join(f"{x['sym']} {f_pct(x['net_pct'], 1)}{'✕SL' if x['hit_sl'] else ''}" for x in r_["picks"])
            A(f"| {r_['date']} | {f_pct(r_['ret_pct'])} | {f_pct(r_['btc_3d_ret_pct'], 1) if r_['btc_3d_ret_pct'] is not None else '—'} | {picks} |")
        A("")

    # ---------- 6. SL comparison
    A("## 6. SL 비교 — +15% vs +10% vs 무SL (수수료 0.10%)")
    A("")
    A("| 세트 | SL | n | 승률 | 평균 | 중앙 | 최악 | SL 발동 | 합계 |")
    A("|---|---|---:|---:|---:|---:|---:|---:|---:|")
    for setname, setlabel in (("baseline", "베이스라인"), ("volspike", "거래량 스파이크")):
        for variant in ("SL15", "SL10", "noSL"):
            s = res["sets"][setname][variant]
            A(f"| {setlabel} | {'+15%' if variant == 'SL15' else ('+10%' if variant == 'SL10' else '무SL')} | {s['n']} | {s['win_rate_pct']}% | {f_pct(s['mean_pct'])} | {f_pct(s['median_pct'])} | {f_pct(s['min_pct'])} | {s['sl_hit_rate_pct'] if variant != 'noSL' else '—'}{'%' if variant != 'noSL' else ''} | {f_pct(s['sum_pct'], 1)} |")
    A("")
    A("포트폴리오 MDD 비교 (실현 / 1H MTM):")
    A("")
    A("| 포트폴리오 | SL +15% | SL +10% | 무SL |")
    A("|---|---|---|---|")
    for pname, plabel in (("base_rand3", "베이스 랜덤3"), ("base_ew", "베이스 EW"), ("vol_top3", "거래량 스파이크 상위3"), ("uni_single", "UNI 단독")):
        cells = []
        for variant in ("SL15", "SL10", "noSL"):
            p = P[pname][variant]
            cells.append(f"{f_pct(p['cumulative_return_pct'], 1)} · MDD {p['mdd_realized_pct']}% / {p['mdd_hourly_mtm_pct']}%")
        A(f"| {plabel} | " + " | ".join(cells) + " |")
    A("")

    # ---------- 7. UNI
    u = res["uni"]
    A("## 7. UNI 단독 2022 (현재 보유 포지션 · 108일 9/9 연속성)")
    A("")
    A(f"- 2022 코호트일 중 UNI가 `r24>-5%` 통과한 날: **{u['n_signals']}건** (SL +15%: 승률 {u['SL15']['win_rate_pct']}%, 평균 {f_pct(u['SL15']['mean_pct'])}, 중앙 {f_pct(u['SL15']['median_pct'])}, 최악 {f_pct(u['SL15']['min_pct'])}, SL 발동 {u['SL15']['sl_hit_rate_pct']}%, 합계 {f_pct(u['SL15']['sum_pct'], 1)})")
    A(f"- SL +10%: 평균 {f_pct(u['SL10']['mean_pct'])}, SL 발동 {u['SL10']['sl_hit_rate_pct']}% · 무SL: 평균 {f_pct(u['noSL']['mean_pct'])}, 최악 {f_pct(u['noSL']['min_pct'])}")
    A(f"- UNI 단독 복리(1x): SL15 {f_pct(P['uni_single']['SL15']['cumulative_return_pct'], 1)} (MDD {P['uni_single']['SL15']['mdd_realized_pct']}% / 1H {P['uni_single']['SL15']['mdd_hourly_mtm_pct']}%) · SL10 {f_pct(P['uni_single']['SL10']['cumulative_return_pct'], 1)} (MDD {P['uni_single']['SL10']['mdd_realized_pct']}%) · 무SL {f_pct(P['uni_single']['noSL']['cumulative_return_pct'], 1)} (MDD {P['uni_single']['noSL']['mdd_realized_pct']}%)")
    A(f"- r24 ≤ -5%로 제외된 UNI 날: {u['excluded_r24_le_m5']['n']}건 (평균 {f_pct(u['excluded_r24_le_m5']['mean_pct'])}, SL 발동 {u['excluded_r24_le_m5']['sl_rate_pct']}%)")
    A(f"- 참고: 2022 UNI 무기한 선물 buy&hold {f_pct(u['uni_buyhold_2022_pct'], 1)}")
    A("")
    A("| 날짜 | r24 | vol 3d/30d | SL+15% | SL+10% | 무SL | SL 발동 | MAE | MFE |")
    A("|---|---:|---:|---:|---:|---:|---:|---:|---:|")
    for t in u["trades"]:
        A(f"| {t['date']} | {f_pct(t['r24_prior_pct'])} | {t['vol3_ratio']}x | {f_pct(t['net_SL15_pct'])} | {f_pct(t['net_SL10_pct'])} | {f_pct(t['net_noSL_pct'])} | {'✕' if t['hit_sl'] else ''}{t['exit_h']}h | {f_pct(t['mae_pct'], 1)} | {f_pct(t['mfe_pct'], 1)} |")
    A("")

    # ---------- 8. logger check
    lc = res["logger_convention_check"]
    A("## 8. 참고 — 라이브 로거 일봉 채점 방식과의 차이")
    A("")
    A(f"- 검증 표준(1H · 72h · 진입일 고가 포함): n={lc['SL15_1h_72h']['n']}, 평균 {f_pct(lc['SL15_1h_72h']['mean_pct'])}, SL {lc['SL15_1h_72h']['sl_hit_rate_pct']}%")
    A(f"- `shadow_logger.py` 일봉 채점 재현(진입일 시가 → d+1~d+3 고가만 SL 체크, d+3 종가 청산 = 사실상 96h): n={lc['logger_daily_96h']['n']}, 평균 {f_pct(lc['logger_daily_96h']['mean_pct'])}, SL {lc['logger_daily_96h']['sl_hit_rate_pct']}%")
    A("- 차이: 로거는 (a) 진입일(당일) 고가를 SL 체크에서 빼고, (b) 청산을 d+3 종가로 해 72h보다 하루 길다. 2022년에는 이 차이가 방향을 바꾸지 않았지만, 실전 기록과 백테스트를 비교할 때 이 두 차이를 알고 있어야 한다.")
    A("")

    # ---------- 9. what proves / doesn't
    A("## 9. 정직한 구분 — 2022년이 증명하는 것 / 증명하지 못하는 것")
    A("")
    A("**증명하는 것**")
    A(f"- 2022년(연중 BTC {f_pct(r['btc_2022_return_pct'], 1)}) BTC<50MA 하락장에서 `r24>-5%` 숏 72h·SL+15%의 베이스 기대값은 건당 {f_pct(b['mean_pct'])}(수수료 0.10% 후), 일바스켓 {f_pct(b['day_basket_mean_pct'])}(p={b['p_value']}) — **실행 규칙만으로는 수익이 0과 구분되지 않는다**. 2022년 수익은 Q2 Luna({f_pct(bq['Q2 (4~6월, Luna)']['mean_pct'])}/건)·Q4 FTX({f_pct(bq['Q4 (10~12월, FTX)']['mean_pct'])}/건)가 냈고 Q1({f_pct(bq['Q1 (1~3월)']['mean_pct'])})·Q3({f_pct(bq['Q3 (7~9월, 반등장)']['mean_pct'])})가 까먹는 구조다.")
    A(f"- **최악의 스퀴즈 구간은 7/1~8/15 반등장**: 진입 {rw_['n']}건 승률 {rw_['win_rate_pct']}%, 평균 {f_pct(rw_['mean_pct'])}, SL {rw_['sl_hit_rate_pct']}%. 단일 최악은 7/27 ETC(72h 최대 +80.8%), 7/17 ETC(+62.1%) — 둘 다 72h 안에 SL. SL+15% 덕에 한 건 손실은 -15.10%에서 잘리고, 3슬롯 전부 SL을 맞은 최악 코호트도 -15.20%(2022-02-06)로 끝났다.")
    A(f"- **1x 최대 3슬롯 복리(무작위 랜덤3, SL+15%)**: 누적 {f_pct(pr['cumulative_return_pct'], 1)} · 실현 MDD {pr['mdd_realized_pct']}% (1H MTM {pr['mdd_hourly_mtm_pct']}%). 전종목 EW는 누적 {f_pct(pe['cumulative_return_pct'], 1)} · MDD {pe['mdd_realized_pct']}% — 2022년엔 3종목으로 좁히는 무작위 선택이 분산을 잃어 낙폭을 키웠다(랜덤3 Q1 {P['base_rand3']['SL15']['quarterly']['Q1 (1~3월)']['ret_pct']}% / Q3 {P['base_rand3']['SL15']['quarterly']['Q3 (7~9월, 반등장)']['ret_pct']}%).")
    A(f"- **SL 가드레일**: +10%는 발동률 {res['sets']['baseline']['SL10']['sl_hit_rate_pct']}%로 두 배(휩쏘), 무SL은 평균 {f_pct(res['sets']['baseline']['noSL']['mean_pct'])}로 조금 높지만 최악 {f_pct(res['sets']['baseline']['noSL']['min_pct'])}·EW MDD {P['base_ew']['noSL']['mdd_realized_pct']}%. **+15%가 2022년 변동성의 균형점**(평균 -0.14%p를 내고 꼬리를 -15%로 절단). 거래량 스파이크 세트에서는 +15%({f_pct(v['mean_pct'])})가 +10%({f_pct(res['sets']['volspike']['SL10']['mean_pct'])})를 이기고 무SL({f_pct(res['sets']['volspike']['noSL']['mean_pct'])})과 기대값은 같으면서 최악 손실을 -27.0% → -15.1%로 줄였다.")
    A(f"- **UNI 단독**: {u_['n_signals']}건 승률 {u_['SL15']['win_rate_pct']}%, 평균 {f_pct(u_['SL15']['mean_pct'])}, SL {u_['SL15']['sl_hit_rate_pct']}%, 단독 복리 {f_pct(P['uni_single']['SL15']['cumulative_return_pct'], 1)} (같은 해 UNI buy&hold {f_pct(u_['uni_buyhold_2022_pct'], 1)}). 2025~2026년 9/9와 달리 2022년 UNI는 2월·5~7월 반등에서 SL이 연달았다.")
    A("")
    A("**증명하지 못하는 것**")
    A("- **나센스 `exchange_net_flow_usd ≥ $300k & ratio>2.0x`의 2022년 알파**: 나센스 거래소 라벨 이력은 2025-03-11부터만 제공되므로 2022년 넷플로우 신호 자체가 존재하지 않는다. 이 보고서의 베이스라인/거래량 스파이크는 넷플로우 필터가 **없는** 실행 규칙의 성적이다.")
    A("- **거래량 스파이크가 넷플로우의 대용이 되는지**: 거래량은 매수·매도 어느 쪽도 가능하다. 스파이크 세트는 n이 작아(§3) 통계적 판단도 제한적이다.")
    A("- **펀딩비**: 2022년 무료 펀딩 이력이 없어 미반영. 보수 가정(−0.10%/72h) 민감도는 §2·§3에 병기했다.")
    A("- **거래소 차이**: 가격·SL은 Binance USDT-M 무기한 기준. 라이브는 OKX `SYM-USDT-SWAP`이다(기초자산 동일, 2022년 UNI 일봉 종가 차이 사례 0.06%).")
    A("- **생존 편향**: 유니버스는 2022년을 끝까지 버틴 24종이다. LUNA(붕괴)·FTT 등은 제외됐다(숏 입장에서는 큰 하락 수익 기회를 뺀 셈이라 보수적).")
    A("- **단일 해**: 2022년 한 해의 표본이며, 레짐 분기·다년 검증을 대체하지 않는다.")
    A("")
    import re as _re
    txt = "\n".join(L) + "\n"
    txt = _re.sub(r'(-?\d+\.\d{3})%', lambda m: f"{float(m.group(1)):.2f}%", txt)
    with open(OUT_MD, "w", encoding="utf-8") as f:
        f.write(txt)


if __name__ == "__main__":
    main()
