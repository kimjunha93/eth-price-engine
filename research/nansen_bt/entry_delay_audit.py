#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Entry-delay · slippage · strict 3-slot portfolio realism audit
for the Nansen exchange-inflow short study (bear3y_results.json).

0 Nansen credits. Only uses:
  - local 1H candle caches (bear3y_cache/1h, leverage_cache/1h), or
  - free OKX public history-candles 1H when a cached bar is missing.

Scenarios (1x isolated short, SL +15%, 72h hold):
  S0 original        : entry = t0 00:00 UTC 1H open, fee 0.20% RT, exit t0+72h
  S1 delay1h         : entry = t0+1h 1H open, exit t0+73h (72h from actual entry),
                       SL +15% checked from t0+1h onward (fill max(open, SL))
  S2 delay1h+slip    : S1 + 0.10% slippage -> 0.30% total RT cost (fee 0.20 + slip 0.10)

Rules:
  HYP_A    : ex >= $300,000 AND ex_ratio > 2.0 AND r24_prior_pct > -5.0  (n=115)
  Baseline : all 263 baseline trades (ex > $100k AND ex_ratio > 2.0)

Periods:
  ALL_108d : 108 selected signal dates, 2025-03-11 ~ 2026-12-28
  IS       : 2025-03-11 ~ 2026-04-30 (73 dates, the sample the hypothesis came from)
  OOS      : 2026-05-01 ~ 2026-12-28 (35 dates, strict out-of-sample)

For each rule x period x scenario:
  - n, k, WR, mean, median, SL hit rate
  - date-clustered EW basket t / p (two-sided, df = k-1)
  - UNCONSTRAINED portfolio (published rule, bear3y_study.portfolio_sim):
    per-date top-3 by ex_ratio, w=min(0.50, 1/n), compounding, same-symbol
    re-entry skipped while held (72h). Cohorts may overlap.
  - STRICT slot portfolio: max 3 concurrent slots, 1/3 of equity each,
    1x isolated, NO overlapping positions (a new entry needs a free slot and
    the same symbol cannot be held twice). Returns are realised slot-by-slot
    (compounding), plus an hourly mark-to-market equity path (1H closes).

Costs: fee 0.20% round trip (S0/S1); S2 adds 0.10% slippage -> 0.30% total RT.
Funding is NOT applied here (the brief's cost model is fee + slippage only).
For direct comparison, the published funding-included S0 reference numbers
(net_with_funding_pct, identical to bear3y_oos_validation.json) are reported
alongside and cross-checked.

Outputs: entry_delay_audit.json, entry_delay_audit.md (next to this file).
"""
import json
import math
import os
import statistics
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
RESULTS_PATH = os.path.join(HERE, "bear3y_results.json")
CACHE_DIRS = (os.path.join(HERE, "bear3y_cache", "1h"), os.path.join(HERE, "leverage_cache", "1h"))
OUT_JSON = os.path.join(HERE, "entry_delay_audit.json")
OUT_MD = os.path.join(HERE, "entry_delay_audit.md")

FEE_PCT = 0.20
SLIP_EXTRA_PCT = 0.10
SL_PCT = 15.0
HOLD_H = 72
HYP_A_MIN_EX = 300_000.0
HYP_A_MIN_RATIO = 2.0
HYP_A_R24_MIN_PCT = -5.0
N_SLOTS = 3
HOUR_MS = 3600 * 1000

OKX_HISTORY_CANDLES_1H = "https://www.okx.com/api/v5/market/history-candles?instId={inst}&bar=1H&after={after}&limit=100"
OKX_UA = "onchain-short-entry-delay-audit/1.0"

try:
    from scipy import stats as _sps  # type: ignore
except Exception:  # pragma: no cover
    _sps = None


# ----------------------------------------------------------------------------
# time helpers
# ----------------------------------------------------------------------------
def dparse(s):
    return datetime.strptime(s, "%Y-%m-%d").replace(tzinfo=timezone.utc)


def ts_ms(s):
    return int(dparse(s).timestamp() * 1000)


# ----------------------------------------------------------------------------
# 1H bars: cache first, free OKX history-candles fallback (no Nansen)
# ----------------------------------------------------------------------------
def _okx_get(url, timeout=15):
    req = urllib.request.Request(url, headers={"User-Agent": OKX_UA})
    return json.loads(urllib.request.urlopen(req, timeout=timeout).read().decode())


def fetch_okx_1h_window(inst, start_ms, n=HOLD_H + 1, timeout=15):
    """[start_ms, start_ms + (n-1)h] OKX 1H bars ascending [ts,o,hi,lo,c]."""
    end_ms = start_ms + (n - 1) * HOUR_MS
    after = end_ms + HOUR_MS
    bars = {}
    for _ in range(6):
        try:
            j = _okx_get(OKX_HISTORY_CANDLES_1H.format(inst=inst, after=after), timeout=timeout)
        except Exception:
            break
        if str(j.get("code")) != "0":
            break
        dd = j.get("data") or []
        if not dd:
            break
        for r in dd:
            t = int(r[0])
            if start_ms <= t <= end_ms:
                bars[t] = [t, float(r[1]), float(r[2]), float(r[3]), float(r[4])]
        oldest = min(int(r[0]) for r in dd)
        if oldest <= start_ms:
            break
        after = oldest
        time.sleep(0.12)
    return [bars[t] for t in sorted(bars)]


def contiguous_from(bars, start_ms, n):
    """True iff bars[0..n-1] are exactly start_ms + i*3600000 (zero gaps)."""
    if not bars or len(bars) < n:
        return False
    for i in range(n):
        if int(bars[i][0]) != start_ms + i * HOUR_MS:
            return False
    return True


def load_1h_bars(sym, date, use_okx_fetch=True):
    """Return (bars73, source). bars73 = 73 consecutive 1H bars from d 00:00 UTC
    (index 0 = t0, index 72 = the hour [t0+72h, t0+73h) whose close is t0+73h)."""
    start_ms = ts_ms(date)
    for base in CACHE_DIRS:
        p = os.path.join(base, f"{sym}_{date}.json")
        if os.path.exists(p):
            try:
                d = json.load(open(p, encoding="utf-8"))
                bars = d.get("bars") or []
            except Exception:
                bars = []
            if contiguous_from(bars, start_ms, HOLD_H + 1):
                return bars[: HOLD_H + 1], "cache"
    if use_okx_fetch:
        for inst in (f"{sym}-USDT-SWAP", f"{sym}-USDT"):
            try:
                bars = fetch_okx_1h_window(inst, start_ms, HOLD_H + 1)
            except Exception:
                bars = []
            if contiguous_from(bars, start_ms, HOLD_H + 1):
                return bars[: HOLD_H + 1], "okx_fetch"
    return [], "missing"


# ----------------------------------------------------------------------------
# trade evaluation under a scenario
# ----------------------------------------------------------------------------
def evaluate_trade(bars, delay_h=0, cost_pct=FEE_PCT):
    """1x short from bars[delay_h].open for 72h (bars[delay_h..delay_h+71]).
    SL +15%: first 1H high >= entry*1.15 -> exit at max(open, SL).
    Else exit at the close of the 72nd hour (bars[delay_h+71].close).
    cost_pct = total round-trip cost (fee [+ slippage]) deducted from gross %.
    """
    i0 = int(delay_h)
    entry = float(bars[i0][1])
    sl_px = entry * (1.0 + SL_PCT / 100.0)
    hit_sl = False
    sl_gap_fill = False
    exit_px = float(bars[i0 + HOLD_H - 1][4])
    exit_h = HOLD_H
    exit_idx = i0 + HOLD_H - 1
    for k in range(HOLD_H):
        b = bars[i0 + k]
        o, hi = float(b[1]), float(b[2])
        if hi >= sl_px:
            hit_sl = True
            exit_h = k
            exit_idx = i0 + k
            if o > sl_px:
                exit_px = o
                sl_gap_fill = True
            else:
                exit_px = sl_px
            break
    gross = (1.0 - exit_px / entry) * 100.0
    net = gross - cost_pct
    entry_ts = int(bars[i0][0])
    exit_ts = int(bars[i0 + HOLD_H - 1][0]) + HOUR_MS if not hit_sl else int(bars[i0 + k][0])
    return {
        "entry": entry,
        "sl_price": sl_px,
        "exit_price": exit_px,
        "exit_h": exit_h,
        "exit_idx": exit_idx,
        "hit_sl": hit_sl,
        "sl_gap_fill": sl_gap_fill,
        "gross_pct": gross,
        "net_pct": net,
        "entry_ts": entry_ts,
        "exit_ts": exit_ts,
        "bars_adj": bars[i0: i0 + HOLD_H],   # 72 bars from the actual entry
    }


SCENARIOS = {
    "S0_original_t0_fee020": {"label": "Exact original (entry t0, fee 0.20%)",
                              "delay_h": 0, "cost_pct": FEE_PCT},
    "S1_delay1h_fee020": {"label": "Realistic +1h delay (entry t0+1h, exit t0+73h, fee 0.20%)",
                          "delay_h": 1, "cost_pct": FEE_PCT},
    "S2_delay1h_slip010_fee030": {"label": "Realistic +1h delay + 0.10% slippage (0.30% total RT)",
                                  "delay_h": 1, "cost_pct": FEE_PCT + SLIP_EXTRA_PCT},
}
SCENARIO_ORDER = ["S0_original_t0_fee020", "S1_delay1h_fee020", "S2_delay1h_slip010_fee030"]


def is_hyp_a(t):
    r = t.get("r24_prior_pct")
    return ((t.get("ex") or 0) >= HYP_A_MIN_EX
            and (t.get("ex_ratio") or 0) > HYP_A_MIN_RATIO
            and r is not None and r > HYP_A_R24_MIN_PCT)


# ----------------------------------------------------------------------------
# statistics
# ----------------------------------------------------------------------------
def _t_p_two_sided(t, df):
    if _sps is not None:
        return float(2.0 * _sps.t.sf(abs(t), df))
    return math.erfc(abs(t) / math.sqrt(2.0))


def _t_crit_975(df):
    if _sps is not None:
        return float(_sps.t.ppf(0.975, df))
    return 1.96


def trade_stats(rets, sl_flags):
    n = len(rets)
    if n == 0:
        return {"n": 0}
    wins = [x for x in rets if x > 0]
    losses = [x for x in rets if x <= 0]
    gp = sum(x for x in rets if x > 0)
    gl = -sum(x for x in rets if x < 0)
    return {
        "n": n,
        "win_rate_pct": round(len(wins) / n * 100.0, 2),
        "mean_pct": round(statistics.mean(rets), 3),
        "median_pct": round(statistics.median(rets), 3),
        "sd_pct": round(statistics.stdev(rets), 3) if n >= 2 else None,
        "min_pct": round(min(rets), 3),
        "max_pct": round(max(rets), 3),
        "profit_factor": round(gp / gl, 3) if gl > 0 else None,
        "sl_hits": int(sum(1 for f in sl_flags if f)),
        "sl_hit_rate_pct": round(sum(1 for f in sl_flags if f) / n * 100.0, 2),
    }


def cluster_stats(vals):
    k = len(vals)
    if k == 0:
        return {"k": 0}
    mean = statistics.mean(vals)
    out = {"k": k, "mean_pct": round(mean, 3), "median_pct": round(statistics.median(vals), 3),
           "positive_days": int(sum(1 for v in vals if v > 0)),
           "positive_day_rate_pct": round(sum(1 for v in vals if v > 0) / k * 100.0, 2),
           "min_pct": round(min(vals), 3), "max_pct": round(max(vals), 3)}
    if k >= 2:
        sd = statistics.stdev(vals)
        se = sd / math.sqrt(k)
        out["sd_pct"] = round(sd, 3)
        if se > 0:
            t = mean / se
            out["t_stat"] = round(t, 3)
            out["p_value"] = round(_t_p_two_sided(t, k - 1), 5)
            tc = _t_crit_975(k - 1)
            out["ci95_pct"] = [round(mean - tc * se, 3), round(mean + tc * se, 3)]
        else:
            out["t_stat"] = None
            out["p_value"] = None
            out["ci95_pct"] = [round(mean, 3), round(mean, 3)]
    return out


def ew_by_date(trades, ret_key="net_pct"):
    by = {}
    for t in trades:
        by.setdefault(t["date"], []).append(t[ret_key])
    return {d: statistics.mean(v) for d, v in by.items()}


# ----------------------------------------------------------------------------
# portfolio A: published unconstrained rule (port of bear3y_study.portfolio_sim)
#   per-date top3 by ex_ratio, w=min(0.50, 1/n), compounding per cohort,
#   same-symbol re-entry skipped while held 72h. Cohorts may overlap.
# ----------------------------------------------------------------------------
def portfolio_unconstrained(all_trades, ret_key="net_pct"):
    by_date = {}
    for t in all_trades:
        by_date.setdefault(t["date"], []).append(t)
    dates = sorted(by_date)
    held_until = {}
    groups = []
    for d in dates:
        d_ts = ts_ms(d)
        cand = [t for t in by_date[d] if held_until.get(t["sym"], -1) <= d_ts]
        cand.sort(key=lambda t: (-(t.get("ex_ratio") or 0.0), t["sym"]))
        sel = cand[:3]
        if not sel:
            continue
        w = min(0.50, 1.0 / len(sel))
        for t in sel:
            held_until[t["sym"]] = d_ts + HOLD_H * HOUR_MS
        groups.append({"date": d, "ts": d_ts, "positions": [(t, w) for t in sel]})
    if not groups:
        return {"n_groups": 0, "n_trades": 0}
    eq = 1.0
    group_log = []
    t0 = groups[0]["ts"]
    total_h = (groups[-1]["ts"] - t0) // HOUR_MS + HOLD_H + 1
    eq_close = [None] * total_h
    for g in groups:
        outs = [(t, w, t[ret_key] / 100.0) for t, w in g["positions"]]
        eq_before = eq
        total = sum(w * r for _, w, r in outs)
        idx0 = int((g["ts"] - t0) // HOUR_MS)
        for h in range(HOLD_H):
            c_close = 0.0
            for t, w, r in outs:
                if t["exit_h"] <= h:
                    c_close += w * r
                else:
                    bars = t.get("bars_adj") or []
                    if len(bars) > h:
                        px_c = bars[h][4]
                        c_close += w * ((1.0 - px_c / t["entry"]) - t["cost_pct"] / 100.0)
                    else:
                        c_close += w * r
            eq_close[idx0 + h] = eq_before * (1.0 + c_close)
        eq = eq_before * (1.0 + total)
        group_log.append({"date": g["date"], "n_pos": len(outs),
                          "ret_pct": round(total * 100.0, 3), "equity_after": round(eq, 6)})
        end_idx = idx0 + HOLD_H
        if end_idx < total_h:
            eq_close[end_idx] = eq
    last = 1.0
    for i in range(total_h):
        if eq_close[i] is None:
            eq_close[i] = last
        else:
            last = eq_close[i]
    peak = 1.0
    mdd = 0.0
    for i in range(total_h):
        peak = max(peak, eq_close[i])
        mdd = max(mdd, 1.0 - eq_close[i] / peak if peak > 0 else 0.0)
    peak_r = 1.0
    mdd_r = 0.0
    for g in group_log:
        peak_r = max(peak_r, g["equity_after"])
        mdd_r = max(mdd_r, 1.0 - g["equity_after"] / peak_r)
    grets = [g["ret_pct"] / 100.0 for g in group_log]
    cum = (eq - 1.0) * 100.0
    avg_gap = None
    sharpe = None
    if len(groups) >= 2:
        gaps = [(ts_ms(b["date"]) - ts_ms(a["date"])) / 86400000.0 for a, b in zip(groups, groups[1:])]
        avg_gap = statistics.mean(gaps)
        sd = statistics.stdev(grets)
        if sd > 0 and avg_gap:
            sharpe = round(statistics.mean(grets) / sd * math.sqrt(365.0 / avg_gap), 3)
    return {
        "n_groups": len(groups),
        "n_trades": sum(g["n_pos"] for g in group_log),
        "cumulative_return_pct": round(cum, 2),
        "final_equity_x": round(eq, 4),
        "mdd_realized_pct": round(-mdd_r * 100.0, 2),
        "mdd_hourly_close_pct": round(-mdd * 100.0, 2),
        "worst_cluster_pct": round(min(grets) * 100.0, 3),
        "best_cluster_pct": round(max(grets) * 100.0, 3),
        "avg_cluster_gap_days": round(avg_gap, 2) if avg_gap else None,
        "sharpe_ann_cluster": sharpe,
        "calmar_cum_over_mdd_realized": round(cum / abs(mdd_r * 100.0), 3) if mdd_r > 1e-12 else None,
    }


# ----------------------------------------------------------------------------
# portfolio B: STRICT slot cap (max 3 concurrent, 1/3 each, 1x isolated)
#   - a new entry needs a free slot (previous position's exit_ts <= entry_ts)
#   - the same symbol cannot be held twice (repeat-open skipped)
#   - candidates on a date ranked by ex_ratio desc (published ranking)
#   - slot capital = equity_book / 3 at entry; realised on exit -> compounds
# ----------------------------------------------------------------------------
def portfolio_strict_slots(all_trades, ret_key="net_pct", n_slots=N_SLOTS):
    by_date = {}
    for t in all_trades:
        by_date.setdefault(t["date"], []).append(t)
    slots = []          # open positions: dict(sym, alloc, exit_ts, entry_ts, ret, trade, date)
    pos_log = []        # every entered position (in entry order)
    skipped_cap = []
    skipped_sym = []
    cash = 1.0
    for d in sorted(by_date):
        cands = sorted(by_date[d], key=lambda t: (-(t.get("ex_ratio") or 0.0), t["sym"]))
        ent_ts = min(t["entry_ts"] for t in cands)
        # release positions that have already exited by the new entry timestamp
        still = []
        for p in slots:
            if p["exit_ts"] <= ent_ts:
                cash += p["alloc"] * (1.0 + p["ret"] / 100.0)
            else:
                still.append(p)
        slots = still
        for t in cands:
            if any(p["sym"] == t["sym"] for p in slots):
                skipped_sym.append(t)
                continue
            if len(slots) >= n_slots:
                skipped_cap.append(t)
                continue
            eq_book = cash + sum(p["alloc"] for p in slots)
            alloc = min(eq_book / float(n_slots), cash)
            cash -= alloc
            p = {"sym": t["sym"], "alloc": alloc, "exit_ts": t["exit_ts"], "entry_ts": t["entry_ts"],
                 "ret": t[ret_key], "trade": t, "date": t["date"]}
            slots.append(p)
            pos_log.append(p)
    # close whatever is still open at the end of the period
    for p in slots:
        cash += p["alloc"] * (1.0 + p["ret"] / 100.0)
    slots = []
    if not pos_log:
        return {"n_signals": len(all_trades), "n_entered": 0, "n_skipped_cap": len(skipped_cap),
                "n_skipped_symbol_open": len(skipped_sym), "trade_level": {"n": 0}, "cluster_ew": {"k": 0},
                "skipped_cap_trades": [], "skipped_symbol_trades": []}

    # ----- realised equity path (positions realised in exit-time order) -----
    events = sorted(pos_log, key=lambda p: (p["exit_ts"], p["sym"]))
    eq_r = 1.0
    peak_r = 1.0
    mdd_r = 0.0
    for p in events:
        eq_r += p["alloc"] * (p["ret"] / 100.0)
        peak_r = max(peak_r, eq_r)
        mdd_r = max(mdd_r, 1.0 - eq_r / peak_r if peak_r > 0 else 0.0)

    # ----- hourly mark-to-market equity path (1H closes, causal: close of last completed bar) -----
    first_ts = min(p["entry_ts"] for p in pos_log)
    last_ts = max(p["exit_ts"] for p in pos_log)
    h0 = first_ts // HOUR_MS
    h1 = last_ts // HOUR_MS
    peak = 1.0
    mdd = 0.0
    for h in range(h0, h1 + 2):
        t_ms = h * HOUR_MS
        val = 0.0
        entered_alloc = 0.0
        for p in pos_log:
            if p["entry_ts"] > t_ms:
                continue
            entered_alloc += p["alloc"]
            if t_ms >= p["exit_ts"]:
                val += p["alloc"] * (1.0 + p["ret"] / 100.0)
            else:
                k = int((t_ms - p["entry_ts"]) // HOUR_MS)
                tr = p["trade"]
                if k <= 0:
                    mtm = -tr["cost_pct"] / 100.0      # just entered: price = entry, only cost
                else:
                    bars = tr.get("bars_adj") or []
                    if k - 1 < len(bars):
                        px_c = bars[k - 1][4]
                        mtm = (1.0 - px_c / tr["entry"]) - tr["cost_pct"] / 100.0
                    else:
                        mtm = p["ret"] / 100.0
                val += p["alloc"] * (1.0 + mtm)
        val += (1.0 - entered_alloc)      # uninvested cash
        peak = max(peak, val)
        mdd = max(mdd, 1.0 - val / peak if peak > 0 else 0.0)

    rets = [p["ret"] for p in pos_log]
    ew = ew_by_date([{"date": p["date"], ret_key: p["ret"]} for p in pos_log], ret_key)
    cum = (eq_r - 1.0) * 100.0
    return {
        "n_signals": len(all_trades),
        "n_entered": len(pos_log),
        "n_skipped_cap": len(skipped_cap),
        "n_skipped_symbol_open": len(skipped_sym),
        "k_entered_dates": len(ew),
        "trade_level": trade_stats(rets, [p["trade"]["hit_sl"] for p in pos_log]),
        "cluster_ew": cluster_stats(list(ew.values())),
        "cumulative_return_pct": round(cum, 2),
        "final_equity_x": round(eq_r, 4),
        "mdd_realized_pct": round(-mdd_r * 100.0, 2),
        "mdd_hourly_close_pct": round(-mdd * 100.0, 2),
        "skipped_cap_trades": [{"date": t["date"], "sym": t["sym"], "ex_ratio": round(t.get("ex_ratio") or 0.0, 2),
                                "net_pct": round(t[ret_key], 2)} for t in skipped_cap],
        "skipped_symbol_trades": [{"date": t["date"], "sym": t["sym"]} for t in skipped_sym],
    }


# ----------------------------------------------------------------------------
# rule x period evaluation
# ----------------------------------------------------------------------------
def evaluate_subset(trades, ret_key="net_pct"):
    n = len(trades)
    if n == 0:
        return {"n": 0, "k": 0}
    rets = [t[ret_key] for t in trades]
    ew = ew_by_date(trades, ret_key)
    return {
        "n": n,
        "k": len(ew),
        "trade_level": trade_stats(rets, [t["hit_sl"] for t in trades]),
        "cluster_ew": cluster_stats(list(ew.values())),
        "portfolio_unconstrained_top3_cap50": portfolio_unconstrained(trades, ret_key),
    }


def main():
    res = json.load(open(RESULTS_PATH, encoding="utf-8"))
    raw_trades = res["trades"]
    selected = sorted(res["coverage"]["selected_dates"])
    assert len(raw_trades) == 263, len(raw_trades)

    is_dates = [d for d in selected if d <= "2026-04-30"]
    oos_dates = [d for d in selected if d >= "2026-05-01"]
    assert (len(selected), len(is_dates), len(oos_dates)) == (108, 73, 35), (len(selected), len(is_dates), len(oos_dates))
    periods = {"ALL_108d": set(selected), "IS_2025_03_to_2026_04": set(is_dates),
               "OOS_2026_05_to_12": set(oos_dates)}
    PERIOD_ORDER = ["ALL_108d", "IS_2025_03_to_2026_04", "OOS_2026_05_to_12"]

    # ---------- load 1H bars ----------
    src_count = {"cache": 0, "okx_fetch": 0, "missing": 0}
    missing = []
    bars_by_key = {}
    for t in raw_trades:
        key = (t["sym"], t["date"])
        if key in bars_by_key:
            continue
        bars, src = load_1h_bars(t["sym"], t["date"])
        bars_by_key[key] = bars
        src_count[src] += 1
        if src == "missing":
            missing.append({"sym": t["sym"], "date": t["date"]})
    assert not missing, f"missing 1H bars: {missing[:5]}"

    # ---------- evaluate every trade in every scenario ----------
    out = {
        "meta": {
            "title": "Entry-delay · slippage · strict 3-slot portfolio realism audit (Nansen exchange-inflow short)",
            "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "source": "research/nansen_bt/bear3y_results.json (263 baseline trades, 108 signal dates)",
            "nansen_api_calls": 0,
            "bar_sources": src_count,
            "rules": {
                "HYP_A": "ex_inflow_usd >= 300000 AND ex_ratio > 2.0 AND r24_prior_pct > -5.0 (same as bear3y_oos_validation)",
                "Baseline": "all 263 baseline trades (ex > $100k AND ex_ratio > 2.0)",
            },
            "periods": {k: {"n_dates": len(v), "first": min(v), "last": max(v)} for k, v in periods.items()},
            "cost_model": {
                "S0_original_t0_fee020": "1x short, entry = d 00:00 UTC 1H open, SL +15% (1H high, max(open,SL)), exit d+72h close, fee 0.20% RT",
                "S1_delay1h_fee020": "entry = d+1h 1H open (post-scan execution), SL checked from d+1h onward, exit d+73h close (72h from actual entry), fee 0.20% RT",
                "S2_delay1h_slip010_fee030": "S1 + 0.10% slippage (flat deduction from gross) = 0.30% total RT cost",
            },
            "funding": "NOT included (fee + slippage only). Published funding-included S0 reference is reported separately and cross-checked.",
            "strict_slot_portfolio": "max 3 concurrent slots, 1/3 of book equity each, 1x isolated, no overlapping positions (entry needs a free slot; same symbol cannot be held twice); candidates ranked by ex_ratio desc; realised gains compound.",
        },
        "bar_sources": src_count,
        "scenarios": {},
        "strict_slot_portfolio": {},
        "published_funding_included_reference": {},
    }

    trades_scen = {}
    for sname in SCENARIO_ORDER:
        sc = SCENARIOS[sname]
        trs = []
        for t in raw_trades:
            bars = bars_by_key[(t["sym"], t["date"])]
            ev = evaluate_trade(bars, delay_h=sc["delay_h"], cost_pct=sc["cost_pct"])
            trs.append({
                "sym": t["sym"], "date": t["date"], "ex": t["ex"], "ex_ratio": t["ex_ratio"],
                "r24_prior_pct": t["r24_prior_pct"], "group": t["group"], "hyp_a": is_hyp_a(t),
                "hit_sl": ev["hit_sl"], "exit_h": ev["exit_h"], "exit_price": ev["exit_price"],
                "entry": ev["entry"], "gross_pct": ev["gross_pct"], "net_pct": ev["net_pct"],
                "cost_pct": sc["cost_pct"], "entry_ts": ev["entry_ts"], "exit_ts": ev["exit_ts"],
                "sl_gap_fill": ev["sl_gap_fill"], "bars_adj": ev["bars_adj"],
                "sl_pct_ref": SL_PCT,
            })
        trades_scen[sname] = trs

    # ---------- cross-check S0 against stored bear3y_results (ex-funding) ----------
    s0_by_key = {(t["sym"], t["date"]): t for t in trades_scen["S0_original_t0_fee020"]}
    mism = []
    for t in raw_trades:
        e = s0_by_key[(t["sym"], t["date"])]
        # stored exit_price is rounded to 8 decimals (visible on sub-cent tokens like PEPE),
        # so compare it with a rounding-aware tolerance; net_pct must match at 4 decimals.
        ok = (bool(e["hit_sl"]) == bool(t["hit_sl"]) and int(e["exit_h"]) == int(t["exit_h"])
              and abs(e["exit_price"] - float(t["exit_price"])) <= max(1.5e-8, abs(float(t["exit_price"])) * 1e-3)
              and abs(round(e["net_pct"], 4) - float(t["net_ex_funding_pct"])) <= 0.00011)
        if not ok:
            mism.append({"sym": t["sym"], "date": t["date"], "ours": [e["hit_sl"], e["exit_h"], e["exit_price"], round(e["net_pct"], 4)],
                         "stored": [t["hit_sl"], t["exit_h"], t["exit_price"], t["net_ex_funding_pct"]]})
    out["validation_S0_vs_bear3y_results"] = {"checked": len(raw_trades), "mismatches": len(mism), "examples": mism[:5]}
    assert not mism, f"S0 original does not reproduce bear3y_results: {mism[:3]}"

    # ---------- per-scenario rule x period stats ----------
    for sname in SCENARIO_ORDER:
        trs = trades_scen[sname]
        out["scenarios"][sname] = {"label": SCENARIOS[sname]["label"], "rules": {}}
        for rname, fn in (("HYP_A", lambda t: t["hyp_a"]), ("Baseline", lambda t: True)):
            out["scenarios"][sname]["rules"][rname] = {}
            for pname in PERIOD_ORDER:
                sub = [t for t in trs if t["date"] in periods[pname] and fn(t)]
                out["scenarios"][sname]["rules"][rname][pname] = evaluate_subset(sub)

    # ---------- strict slot portfolio (S0 reference, S1, S2) ----------
    for sname in SCENARIO_ORDER:
        trs = trades_scen[sname]
        out["strict_slot_portfolio"][sname] = {"label": SCENARIOS[sname]["label"], "rules": {}}
        for rname, fn in (("HYP_A", lambda t: t["hyp_a"]), ("Baseline", lambda t: True)):
            out["strict_slot_portfolio"][sname]["rules"][rname] = {}
            for pname in PERIOD_ORDER:
                sub = [t for t in trs if t["date"] in periods[pname] and fn(t)]
                st = portfolio_strict_slots(sub)
                # cluster stats restricted to executed trades are already in st["cluster_ew"]
                if not st.get("n_entered"):
                    st = {"n_signals": len(sub), "n_entered": 0, "trade_level": {"n": 0}, "cluster_ew": {"k": 0}}
                out["strict_slot_portfolio"][sname]["rules"][rname][pname] = st

    # ---------- published funding-included reference (S0, stored net_with_funding_pct) ----------
    ref_trades = []
    for t in raw_trades:
        e = s0_by_key[(t["sym"], t["date"])]
        ref_trades.append({
            "sym": t["sym"], "date": t["date"], "ex_ratio": t["ex_ratio"], "hyp_a": is_hyp_a(t),
            "hit_sl": t["hit_sl"], "exit_h": t["exit_h"], "entry": t["entry"],
            "net_pct": t["net_with_funding_pct"], "cost_pct": FEE_PCT,
            "bars_adj": e["bars_adj"], "entry_ts": e["entry_ts"], "exit_ts": e["exit_ts"],
        })
    for rname, fn in (("HYP_A", lambda t: t["hyp_a"]), ("Baseline", lambda t: True)):
        out["published_funding_included_reference"][rname] = {}
        for pname in PERIOD_ORDER:
            sub = [t for t in ref_trades if t["date"] in periods[pname] and fn(t)]
            out["published_funding_included_reference"][rname][pname] = evaluate_subset(sub)

    with open(OUT_JSON, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)

    write_md(out)
    print_summary(out)
    return out


# ----------------------------------------------------------------------------
# markdown report
# ----------------------------------------------------------------------------
def _tl(s):
    tl = s.get("trade_level") or {}
    return tl


def _pf(s):
    return s.get("portfolio_unconstrained_top3_cap50") or {}


def write_md(out):
    S = out["scenarios"]
    ST = out["strict_slot_portfolio"]
    REF = out["published_funding_included_reference"]
    P = ["ALL_108d", "IS_2025_03_to_2026_04", "OOS_2026_05_to_12"]
    PL = {"ALL_108d": "ALL 108d", "IS_2025_03_to_2026_04": "IS (2025-03~2026-04)", "OOS_2026_05_to_12": "OOS (2026-05~12)"}
    md = []
    md.append("# 📉 진입 지연·슬리피지·3슬롯 엄격 포트폴리오 재검증 — 온체인 입금 숏 (0 Nansen 크레딧)")
    md.append("")
    md.append(f"- 생성: {out['meta']['created_at']} · 원자료: `bear3y_results.json` (263 기준선 거래 / 108 신호일)")
    bs = out["bar_sources"]
    md.append(f"- 1H 캔들: 캐시 {bs.get('cache', 0)}건 · OKX 신규 {bs.get('okx_fetch', 0)}건 · 결측 {bs.get('missing', 0)}건 (73봉 연속·무결측 확인)")
    md.append(f"- S0 원본 재현 검증: {out['validation_S0_vs_bear3y_results']['checked']}건 중 불일치 {out['validation_S0_vs_bear3y_results']['mismatches']}건 (hit_sl·exit_h·exit_price·net 동일)")
    md.append("")
    md.append("**시나리오**")
    md.append("- `S0 원본`: 진입 = d 00:00 UTC 1H 시가 · SL +15%(1H 고가, max(open,SL)) · 청산 d+72h 종가 · 수수료 0.20% RT")
    md.append("- `S1 +1h 지연`: 진입 = d+1h 1H 시가(스캔 후 실제 체결 가정) · SL은 d+1h부터 검사 · 청산 d+73h 종가(실제 진입부터 72h) · 0.20% RT")
    md.append("- `S2 +1h 지연 + 슬리피지`: S1 + 0.10% 슬리피지 → 왕복 총비용 0.30%")
    md.append("- 포트폴리오 `비제한`: 발표 규칙(신호일별 ex_ratio 상위 3종목, w=min(0.5,1/n), 코호트 겹침 허용)")
    md.append("- 포트폴리오 `엄격 3슬롯`: 동시 최대 3슬롯 × 자산 1/3씩 · 1배 격리 · 중복 포지션 금지(빈 슬롯 있어야 신규 진입, 같은 심볼 보유 중 재진입 금지) · 실현 복리")
    md.append("- **펀딩비는 미반영**(비용 = 수수료+슬리피지만). 발표 수치(펀딩 포함)는 맨 아래 참고표에 별도 병기.")
    md.append("")

    # ---- headline summary (generated from the numbers, no hand-typed values) ----
    md.append("## 0. 한눈 요약 (HYP_A · 비용 = 수수료+슬리피지, 펀딩 미반영)")
    md.append("")
    for pname in ("ALL_108d", "OOS_2026_05_to_12"):
        s0 = S["S0_original_t0_fee020"]["rules"]["HYP_A"][pname]; tl0 = _tl(s0); cl0 = s0["cluster_ew"]; pf0 = _pf(s0)
        s1 = S["S1_delay1h_fee020"]["rules"]["HYP_A"][pname]; tl1 = _tl(s1); cl1 = s1["cluster_ew"]; pf1 = _pf(s1)
        s2 = S["S2_delay1h_slip010_fee030"]["rules"]["HYP_A"][pname]; tl2 = _tl(s2); cl2 = s2["cluster_ew"]; pf2 = _pf(s2)
        st1 = ST["S1_delay1h_fee020"]["rules"]["HYP_A"][pname]
        st2 = ST["S2_delay1h_slip010_fee030"]["rules"]["HYP_A"][pname]
        md.append(f"- **{PL[pname]}** — S0 원본: 평균 {tl0['mean_pct']:+.2f}%, 일바스켓 p={cl0.get('p_value')}, 누적 {pf0.get('cumulative_return_pct'):+.1f}%, 실현 MDD {pf0.get('mdd_realized_pct')}%")
        md.append(f"  - S1 `+1h 지연`: 평균 {tl1['mean_pct']:+.2f}% ({tl1['mean_pct']-tl0['mean_pct']:+.2f}pp), 승률 {tl1['win_rate_pct']}% ({tl1['win_rate_pct']-tl0['win_rate_pct']:+.2f}pp), SL {tl1['sl_hit_rate_pct']}% ({tl1['sl_hit_rate_pct']-tl0['sl_hit_rate_pct']:+.2f}pp), 일바스켓 p={cl1.get('p_value')}, 누적 {pf1.get('cumulative_return_pct'):+.1f}%, 실현 MDD {pf1.get('mdd_realized_pct')}%")
        md.append(f"  - S2 `+1h 지연 +0.10% 슬리피지`: 평균 {tl2['mean_pct']:+.2f}% ({tl2['mean_pct']-tl0['mean_pct']:+.2f}pp vs S0), 일바스켓 p={cl2.get('p_value')}, 누적 {pf2.get('cumulative_return_pct'):+.1f}%, 실현 MDD {pf2.get('mdd_realized_pct')}%")
        md.append(f"  - `엄격 3슬롯` (S1): 진입 {st1.get('n_entered')}/{st1.get('n_signals')} (슬롯부족 제외 {st1.get('n_skipped_cap')}) · 누적 {st1.get('cumulative_return_pct'):+.1f}% · 실현 MDD {st1.get('mdd_realized_pct')}% · 1H MTM MDD {st1.get('mdd_hourly_close_pct')}% — (S2): 누적 {st2.get('cumulative_return_pct'):+.1f}% · 실현 MDD {st2.get('mdd_realized_pct')}%")
    for pname in ("ALL_108d", "OOS_2026_05_to_12"):
        b0 = S["S0_original_t0_fee020"]["rules"]["Baseline"][pname]; bt0 = _tl(b0); bc0 = b0["cluster_ew"]
        b1 = S["S1_delay1h_fee020"]["rules"]["Baseline"][pname]; bt1 = _tl(b1); bc1 = b1["cluster_ew"]
        b2 = S["S2_delay1h_slip010_fee030"]["rules"]["Baseline"][pname]; bt2 = _tl(b2); bc2 = b2["cluster_ew"]
        bst = ST["S1_delay1h_fee020"]["rules"]["Baseline"][pname]
        md.append(f"- **Baseline {PL[pname]}** — 평균 S0 {bt0['mean_pct']:+.2f}% → S1 {bt1['mean_pct']:+.2f}% → S2 {bt2['mean_pct']:+.2f}% · 일바스켓 p {bc0.get('p_value')} → {bc1.get('p_value')} → {bc2.get('p_value')} · 3슬롯(S1) 진입 {bst.get('n_entered')}/{bst.get('n_signals')} (슬롯부족 제외 {bst.get('n_skipped_cap')}) · 누적 {bst.get('cumulative_return_pct'):+.1f}% · 실현 MDD {bst.get('mdd_realized_pct')}%")
    md.append("- 읽는 법: S1·S2가 S0보다 나빠지지 않았으면 진입가 룩어헤드가 수익의 원천은 아니라는 뜻. S0와 S1·S2의 차이는 같은 비용 기준(수수료 0.20%만)에서 비교해야 하므로, 발표 수치(펀딩 포함 +4.09%/+5.34%)는 3절 참고표로 따로 봐야 한다.")
    md.append("")

    # headline
    def _line(scn, rule, pname):
        s = S[scn]["rules"][rule][pname]
        tl = _tl(s)
        cl = s.get("cluster_ew") or {}
        pf = _pf(s)
        return (f"n={tl.get('n')} · k={s.get('k')} · 승률 {tl.get('win_rate_pct')}% · 평균 {tl.get('mean_pct'):+.2f}% · "
                f"중앙 {tl.get('median_pct'):+.2f}% · SL {tl.get('sl_hit_rate_pct')}% · 일바스켓 t={cl.get('t_stat')} p={cl.get('p_value')} · "
                f"비제한 누적 {pf.get('cumulative_return_pct'):+.1f}% MDD {pf.get('mdd_realized_pct')}%")

    md.append("## 1. HYP_A (115건) — 시나리오별 핵심 수치")
    md.append("")
    for pname in P:
        md.append(f"### {PL[pname]}")
        md.append("")
        md.append("| 시나리오 | n | k | 승률 | 평균 | 중앙 | SL | 일바스켓 평균 | t | p |")
        md.append("|---|---|---|---|---|---|---|---|---|---|")
        for scn, nm in (("S0_original_t0_fee020", "S0 원본"), ("S1_delay1h_fee020", "S1 +1h 지연"), ("S2_delay1h_slip010_fee030", "S2 지연+슬리피지 0.10%")):
            s = S[scn]["rules"]["HYP_A"][pname]
            tl = _tl(s); cl = s.get("cluster_ew") or {}
            md.append(f"| {nm} | {tl.get('n')} | {s.get('k')} | {tl.get('win_rate_pct')}% | {tl.get('mean_pct'):+.2f}% | "
                      f"{tl.get('median_pct'):+.2f}% | {tl.get('sl_hit_rate_pct')}% | {cl.get('mean_pct'):+.3f}% | {cl.get('t_stat')} | {cl.get('p_value')} |")
        md.append("")
        md.append("| 시나리오 | 비제한 누적 | 비제한 실현 MDD | 비제한 1H MTM MDD | Sharpe | **엄격 3슬롯 진입/제외(슬롯부족)** | **엄격 3슬롯 누적** | **엄격 3슬롯 실현 MDD** | **엄격 3슬롯 1H MTM MDD** |")
        md.append("|---|---|---|---|---|---|---|---|---|")
        for scn, nm in (("S0_original_t0_fee020", "S0 원본"), ("S1_delay1h_fee020", "S1 +1h 지연"), ("S2_delay1h_slip010_fee030", "S2 지연+슬리피지 0.10%")):
            s = S[scn]["rules"]["HYP_A"][pname]; pf = _pf(s)
            st = ST[scn]["rules"]["HYP_A"][pname]
            md.append(f"| {nm} | {pf.get('cumulative_return_pct'):+.1f}% | {pf.get('mdd_realized_pct')}% | {pf.get('mdd_hourly_close_pct')}% | {pf.get('sharpe_ann_cluster')} | "
                      f"{st.get('n_entered')} / {st.get('n_skipped_cap')} | {st.get('cumulative_return_pct', 0):+.1f}% | {st.get('mdd_realized_pct')}% | {st.get('mdd_hourly_close_pct')}% |")
        md.append("")
        st = ST["S1_delay1h_fee020"]["rules"]["HYP_A"][pname]
        tl = st.get("trade_level") or {}
        md.append(f"- 엄격 3슬롯(S1 +1h 지연) 실행 거래만: n={tl.get('n')} · 승률 {tl.get('win_rate_pct')}% · 평균 {tl.get('mean_pct')}% · 중앙 {tl.get('median_pct')}% · SL {tl.get('sl_hit_rate_pct')}% · 일바스켓 p={(st.get('cluster_ew') or {}).get('p_value')}")
        md.append("")

    md.append("## 2. Baseline (263건) — 시나리오별 핵심 수치")
    md.append("")
    for pname in P:
        md.append(f"### {PL[pname]}")
        md.append("")
        md.append("| 시나리오 | n | k | 승률 | 평균 | 중앙 | SL | 일바스켓 평균 | t | p |")
        md.append("|---|---|---|---|---|---|---|---|---|---|")
        for scn, nm in (("S0_original_t0_fee020", "S0 원본"), ("S1_delay1h_fee020", "S1 +1h 지연"), ("S2_delay1h_slip010_fee030", "S2 지연+슬리피지 0.10%")):
            s = S[scn]["rules"]["Baseline"][pname]
            tl = _tl(s); cl = s.get("cluster_ew") or {}
            md.append(f"| {nm} | {tl.get('n')} | {s.get('k')} | {tl.get('win_rate_pct')}% | {tl.get('mean_pct'):+.2f}% | "
                      f"{tl.get('median_pct'):+.2f}% | {tl.get('sl_hit_rate_pct')}% | {cl.get('mean_pct'):+.3f}% | {cl.get('t_stat')} | {cl.get('p_value')} |")
        md.append("")
        md.append("| 시나리오 | 비제한 누적 | 비제한 실현 MDD | 비제한 1H MTM MDD | Sharpe | **엄격 3슬롯 진입/제외(슬롯부족)** | **엄격 3슬롯 누적** | **엄격 3슬롯 실현 MDD** | **엄격 3슬롯 1H MTM MDD** |")
        md.append("|---|---|---|---|---|---|---|---|---|")
        for scn, nm in (("S0_original_t0_fee020", "S0 원본"), ("S1_delay1h_fee020", "S1 +1h 지연"), ("S2_delay1h_slip010_fee030", "S2 지연+슬리피지 0.10%")):
            s = S[scn]["rules"]["Baseline"][pname]; pf = _pf(s)
            st = ST[scn]["rules"]["Baseline"][pname]
            md.append(f"| {nm} | {pf.get('cumulative_return_pct'):+.1f}% | {pf.get('mdd_realized_pct')}% | {pf.get('mdd_hourly_close_pct')}% | {pf.get('sharpe_ann_cluster')} | "
                      f"{st.get('n_entered')} / {st.get('n_skipped_cap')} | {st.get('cumulative_return_pct', 0):+.1f}% | {st.get('mdd_realized_pct')}% | {st.get('mdd_hourly_close_pct')}% |")
        md.append("")

    md.append("## 3. 참고 — 발표 수치(펀딩 포함, S0 원본 그대로 재현)")
    md.append("")
    md.append("| 규칙 | 구간 | n | k | 승률 | 평균 | 중앙 | SL | 일바스켓 t | p | 비제한 누적 | 실현 MDD | 1H MTM MDD |")
    md.append("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for rname in ("HYP_A", "Baseline"):
        for pname in P:
            s = REF[rname][pname]; tl = _tl(s); cl = s.get("cluster_ew") or {}; pf = _pf(s)
            md.append(f"| {rname} | {PL[pname]} | {tl.get('n')} | {s.get('k')} | {tl.get('win_rate_pct')}% | {tl.get('mean_pct'):+.2f}% | "
                      f"{tl.get('median_pct'):+.2f}% | {tl.get('sl_hit_rate_pct')}% | {cl.get('t_stat')} | {cl.get('p_value')} | "
                      f"{pf.get('cumulative_return_pct'):+.1f}% | {pf.get('mdd_realized_pct')}% | {pf.get('mdd_hourly_close_pct')}% |")
    md.append("")

    # ---- deltas ----
    md.append("## 4. 지연·비용·슬롯이 만든 변화 (HYP_A, ALL 108d / OOS)")
    md.append("")
    for pname in ("ALL_108d", "OOS_2026_05_to_12"):
        s0 = S["S0_original_t0_fee020"]["rules"]["HYP_A"][pname]; tl0 = _tl(s0); pf0 = _pf(s0); cl0 = s0["cluster_ew"]
        s1 = S["S1_delay1h_fee020"]["rules"]["HYP_A"][pname]; tl1 = _tl(s1); pf1 = _pf(s1); cl1 = s1["cluster_ew"]
        s2 = S["S2_delay1h_slip010_fee030"]["rules"]["HYP_A"][pname]; tl2 = _tl(s2); pf2 = _pf(s2); cl2 = s2["cluster_ew"]
        st1 = ST["S1_delay1h_fee020"]["rules"]["HYP_A"][pname]
        md.append(f"- **{PL[pname]}**: 평균 {tl0['mean_pct']:+.2f}% → {tl1['mean_pct']:+.2f}% (지연) → {tl2['mean_pct']:+.2f}% (+슬리피지) · "
                  f"일바스켓 p {cl0.get('p_value')} → {cl1.get('p_value')} → {cl2.get('p_value')} · "
                  f"비제한 누적 {pf0.get('cumulative_return_pct'):+.1f}% → {pf1.get('cumulative_return_pct'):+.1f}% → {pf2.get('cumulative_return_pct'):+.1f}% · "
                  f"실현 MDD {pf0.get('mdd_realized_pct')}% → {pf1.get('mdd_realized_pct')}% → {pf2.get('mdd_realized_pct')}% · "
                  f"3슬롯(S1) 누적 {st1.get('cumulative_return_pct', 0):+.1f}% · 실현 MDD {st1.get('mdd_realized_pct')}% · 진입 {st1.get('n_entered')}/{st1.get('n_signals')} (슬롯부족 제외 {st1.get('n_skipped_cap')})")
    md.append("")
    md.append("### 해석 시 주의")
    md.append("- 수익 지표는 모두 1배 격리 숏 · SL +15% 기준이며, 펀딩비는 여기서 미반영. 원 보고서의 +4.09%(ALL) / +5.34%(OOS)는 **펀딩 포함** 수치(참고표 3절)다.")
    md.append("- 108개 신호일은 애초에 간격 ≥ 3일로 선택돼 다른 날짜 코호트 간 포지션 겹침이 없다. 3슬롯 상한은 같은 날 신호가 4건 이상인 날에만 작동한다.")
    md.append("- OOS 표본은 k=24일(51건)로 작다. 시나리오 간 차이가 통계적 유의성 경계를 넘나드는 경우 해석은 '유지/약화' 정도로만 본다.")
    md.append("- 슬리피지 0.10%는 진입·청산 양쪽 합산 왕복 비용으로 gross 수익률에서 일괄 차감했다(수수료 0.20%와 동일한 방식).")
    md.append("")
    with open(OUT_MD, "w", encoding="utf-8") as f:
        f.write("\n".join(md))


def print_summary(out):
    S = out["scenarios"]; ST = out["strict_slot_portfolio"]
    for rule in ("HYP_A", "Baseline"):
        print("==", rule)
        for scn in SCENARIO_ORDER:
            for pname in ("ALL_108d", "IS_2025_03_to_2026_04", "OOS_2026_05_to_12"):
                s = S[scn]["rules"][rule][pname]; tl = s["trade_level"]; cl = s["cluster_ew"]; pf = s["portfolio_unconstrained_top3_cap50"]
                st = ST[scn]["rules"][rule][pname]
                print(f"  {scn:28s} {pname:24s} n={tl['n']:3d} k={s['k']:2d} win={tl['win_rate_pct']:5.1f}% mean={tl['mean_pct']:+6.2f}% "
                      f"med={tl['median_pct']:+6.2f}% SL={tl['sl_hit_rate_pct']:5.1f}% | cl t={cl.get('t_stat')} p={cl.get('p_value')} | "
                      f"pf cum={pf.get('cumulative_return_pct'):+.1f}% mddR={pf.get('mdd_realized_pct')}% | "
                      f"3slot enter={st.get('n_entered')}/{st.get('n_signals', tl['n'])} skipCap={st.get('n_skipped_cap')} "
                      f"cum={st.get('cumulative_return_pct', 0):+.1f}% mddR={st.get('mdd_realized_pct')}%")


if __name__ == "__main__":
    main()
