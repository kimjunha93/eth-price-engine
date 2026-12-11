"""Independent audit of the 5 ChatGPT cross-check claims (report: ../reports/chatgpt_crosscheck_audit.md).

This script re-derives every number in that report from the frozen data, with its own data loader,
indicator code and two engines:

  ORIGINAL  the ordering used by alltime_backtest.py / v7_proto.py: the daily equity is marked
            BEFORE the entry is created and the round-trip cost is charged only on exit, so the
            entry day's intraday move and its entry fee land one day late ("T+1 .. T+2" lag).
  FIXED     entry fee charged at the entry open (notional x (1-cost)) and the same day marked at
            its close; the exit fee charged on exit. Terminal equity is identical by construction;
            only the path (and therefore MDD / Sharpe / Calmar) moves.

Sections
  1. alltime BTC/ETH and Upbit KRW BTC/ETH V7(E1): original vs fixed (report table 1-1)
  2. E2 ATR trail: entry-day stop check + entry-day running-max/ATR correction (report 1-2)
  3. start-point sensitivity, 2018/2020/2023 fresh accounts, V7 vs buy & hold (report 2-1)
  4. round-trip cost sensitivity 0.2% / 0.5% / 1.0% (report 2-2)
  5. adjacent parameter grid, 45 combos, 2018+ (report section 3)

Every reported number is written into EXPECTED below; the run compares actual vs expected and
prints PASS / FAIL per cell. `python3 audit_crosscheck.py` -> audit_crosscheck_results.json
Exit code is 0 when every check passes; 1 when any cell differs beyond tolerance.

Data: data/alltime/{Bitstamp,CMC,Binance}_*_1d.json (from alltime_fetch.py) and the repository's
market-data-v42/{BTC,ETH}_days.json (Upbit KRW). Set EPE_DATA_DIR to point at another copy.
No file outside this workspace is modified.
"""
import json
import math
import os
import pathlib
import statistics as st
import sys

BST = pathlib.Path(__file__).resolve().parent
REPO = BST.parents[1]
END = "2026-12-09"
KRW_WINDOW = ("2023-08-26", "2026-12-08")
COST_SIDE = 0.0010

SEGMENTS = {
    "BTC": [("Bitstamp_BTCUSD_1d", "2011-08-18", "2017-08-16"),
            ("Binance_BTCUSDT_1d", "2017-08-17", END)],
    "ETH": [("CMC_ETHUSD_1d", "2015-08-07", "2017-08-16"),
            ("Binance_ETHUSDT_1d", "2017-08-17", END)],
}


# ------------------------------------------------------------------ data
def find_data_dir():
    cands = []
    env = os.environ.get("EPE_DATA_DIR")
    if env:
        cands.append(pathlib.Path(env))
    cands += [BST / "data" / "alltime", REPO / "data" / "alltime",
              REPO.parent / "work" / "backtest-sim" / "data" / "alltime"]
    for c in cands:
        if (c / "Binance_BTCUSDT_1d.json").exists():
            return c
    raise SystemExit("data/alltime not found; run alltime_fetch.py or set EPE_DATA_DIR "
                     "(searched: %s)" % ", ".join(str(c) for c in cands))


DATA = find_data_dir()


def load(name):
    return {r["day"]: r for r in json.loads((DATA / (name + ".json")).read_text())}


def splice(coin):
    bars = {}
    for fname, s0, s1 in SEGMENTS[coin]:
        src = load(fname)
        for d in sorted(d for d in src if s0 <= d <= s1):
            if d in bars:
                raise ValueError("duplicate %s %s" % (coin, d))
            bars[d] = src[d]
    return bars, sorted(bars)


def krw_bars(coin):
    rows = json.loads((REPO / "market-data-v42" / ("%s_days.json" % coin)).read_text())
    return {r["candle_date_time_utc"][:10]: dict(o=float(r["opening_price"]), h=float(r["high_price"]),
                                                 l=float(r["low_price"]), c=float(r["trade_price"]))
            for r in rows}


# ------------------------------------------------------------- indicators
def sma(vals, n):
    out, s = [], 0.0
    for i, v in enumerate(vals):
        s += v
        if i >= n:
            s -= vals[i - n]
        out.append(s / n if i >= n - 1 else None)
    return out


def rsi_wilder(vals, n=14):
    out = [None] * len(vals)
    if len(vals) <= n:
        return out
    gain = loss = 0.0
    for i in range(1, n + 1):
        ch = vals[i] - vals[i - 1]
        gain += max(ch, 0.0)
        loss += max(-ch, 0.0)
    ag, al = gain / n, loss / n
    out[n] = 100.0 if al == 0 else 100.0 - 100.0 / (1.0 + ag / al)
    for i in range(n + 1, len(vals)):
        ch = vals[i] - vals[i - 1]
        ag = (ag * (n - 1) + max(ch, 0.0)) / n
        al = (al * (n - 1) + max(-ch, 0.0)) / n
        out[i] = 100.0 if al == 0 else 100.0 - 100.0 / (1.0 + ag / al)
    return out


def atr_wilder(ordered, n=14):
    out = [None] * len(ordered)
    if len(ordered) <= n:
        return out
    trs = []
    for i, b in enumerate(ordered):
        if i == 0:
            trs.append(b["h"] - b["l"])
        else:
            pc = ordered[i - 1]["c"]
            trs.append(max(b["h"] - b["l"], abs(b["h"] - pc), abs(b["l"] - pc)))
    a = st.mean(trs[1:n + 1])
    out[n] = a
    for i in range(n + 1, len(ordered)):
        a = (a * (n - 1) + trs[i]) / n
        out[i] = a
    return out


def state_map(days, closes, sma_n=20, rsi_n=14, rsi_thr=50.0):
    m, r = sma(closes, sma_n), rsi_wilder(closes, rsi_n)
    return {d: bool(m[i] is not None and r[i] is not None and closes[i] > m[i] and r[i] > rsi_thr)
            for i, d in enumerate(days)}


# -------------------------------------------------------------- engines
def run_v7(bars, days, state, cost=COST_SIDE, fixed=False):
    """V7(E1) single-position long-only engine. `fixed=False` reproduces the 2026-12-11 ordering
    (mark before entry, cost on exit); `fixed=True` charges the entry fee at the open and marks
    the entry day at its close."""
    eq, peak, mdd = 1.0, 1.0, 0.0
    curve, trades = {}, []
    pos, exit_day, base = None, None, None
    n = len(days)

    for j, d in enumerate(days):
        b = bars[d]
        prev = days[j - 1] if j > 0 else None
        s_prev = state.get(prev, False) if prev else False

        # ---- exit, decided with data available before this bar
        if pos is not None:
            raw = None
            if prev is not None and not s_prev:
                raw = b["o"]
            elif j == n - 1:
                raw = b["c"]
            if raw is not None:
                if fixed:
                    eq = base * (raw / pos["px"]) * (1.0 - cost)
                else:
                    gross = raw / pos["px"] - 1.0
                    eq *= (1.0 + (1.0 + gross) * (1.0 - cost) ** 2 - 1.0)
                trades.append(dict(entry_day=pos["entry_day"], exit_day=d, entry_px=pos["px"],
                                   exit_px=raw))
                pos, exit_day = None, d

        # ---- ORIGINAL: mark first, create the position after (the 1-day lag)
        if not fixed:
            mark = eq * (b["c"] / pos["px"]) if pos is not None else eq
            curve[d] = mark
            peak = max(peak, mark)
            mdd = max(mdd, 1.0 - mark / peak)
            if pos is None and prev is not None and j < n - 1 and exit_day != d and s_prev:
                pos = dict(entry_day=d, px=b["o"])
            continue

        # ---- FIXED: enter at the open, mark at the close
        if pos is None and prev is not None and j < n - 1 and exit_day != d and s_prev:
            base = eq * (1.0 - cost)
            pos = dict(entry_day=d, px=b["o"])
        mark = base * (b["c"] / pos["px"]) if pos is not None else eq
        curve[d] = mark
        peak = max(peak, mark)
        mdd = max(mdd, 1.0 - mark / peak)

    return dict(curve=curve, final=curve[days[-1]] if days else 1.0, mdd=mdd, trades=trades)


def run_e2(bars, days, state, atr, cost=COST_SIDE, entry_day_check=False, k=2.5):
    """V7 entries with an ATR(k) Wilder trailing stop (v7_proto 'E2' rule).

    entry_day_check=False reproduces the published engine (exits and trail updates only happen
    from the day AFTER entry, so the entry-day low and high are ignored).
    entry_day_check=True runs the trail update on the entry bar itself (running max including the
    entry-day high, stop tightened with the entry-day ATR) and tests the entry-day low against the
    initial stop.
    """
    eq, curve, trades = 1.0, {}, []
    pos, exit_day = None, None
    n = len(days)
    entry_day_stop_hits = 0
    peak, mdd = 1.0, 0.0

    for j, d in enumerate(days):
        b = bars[d]
        prev = days[j - 1] if j > 0 else None
        s_prev = state.get(prev, False) if prev else False

        if pos is not None:
            raw, reason = None, None
            sp = pos["stop"]
            if sp is not None and b["o"] <= sp:
                raw, reason = b["o"], "trail_gap"
            elif sp is not None and b["l"] <= sp:
                raw, reason = sp, "trail"
            if raw is None and j == n - 1:
                raw, reason = b["c"], "period_end"
            if raw is not None:
                gross = raw / pos["entry_px"] - 1.0
                net = (1.0 + gross) * (1.0 - cost) ** 2 - 1.0
                eq *= (1.0 + net)
                trades.append(dict(entry_day=pos["entry_day"], exit_day=d, entry_px=pos["entry_px"],
                                   exit_px=raw, reason=reason, ret_pct=net * 100.0))
                pos, exit_day = None, d
            else:
                if atr.get(d) is not None:
                    pos["rmax"] = max(pos["rmax"], b["h"])
                    cand = pos["rmax"] - k * atr[d]
                    if pos["stop"] is not None and cand > pos["stop"]:
                        pos["stop"] = cand

        mark = eq * (b["c"] / pos["entry_px"]) if pos is not None else eq
        curve[d] = mark
        peak = max(peak, mark)
        mdd = max(mdd, 1.0 - mark / peak)

        if pos is None and prev is not None and j < n - 1 and exit_day != d and s_prev:
            ep = b["o"]
            a_sig = atr.get(prev)
            stop = ep - k * a_sig if a_sig is not None else None
            rmax = ep
            if entry_day_check:
                rmax = max(ep, b["h"])
                if stop is not None and b["l"] <= stop:
                    entry_day_stop_hits += 1
                if stop is not None and atr.get(d) is not None:
                    cand = rmax - k * atr[d]
                    if cand > stop:
                        stop = cand
            pos = dict(entry_day=d, entry_px=ep, rmax=rmax, stop=stop, entry_index=j)

    return dict(curve=curve, final=curve[days[-1]] if days else 1.0, trades=trades, mdd=mdd,
                entry_day_stop_hits=entry_day_stop_hits)


def buy_hold(bars, days, cost=COST_SIDE):
    entry = bars[days[0]]["o"]
    curve, peak, mdd = {}, 1.0, 0.0
    for d in days:
        v = (1.0 - cost) * (bars[d]["c"] / entry)
        curve[d] = v
        peak = max(peak, v)
        mdd = max(mdd, 1.0 - v / peak)
    final = curve[days[-1]] * (1.0 - cost)
    curve[days[-1]] = final
    return dict(curve=curve, final=final, mdd=mdd)


def metrics(res, days, bh=None):
    years = len(days) / 365.25
    final = res["final"]
    cagr = final ** (1.0 / years) - 1.0 if years > 0 and final > 0 else None
    cv = [res["curve"][d] for d in days]
    rets = [cv[i] / cv[i - 1] - 1.0 for i in range(1, len(cv))]
    sd = st.stdev(rets) if len(rets) > 2 else 0.0
    sharpe = st.mean(rets) / sd * math.sqrt(365) if sd > 0 else None
    calmar = cagr / res["mdd"] if cagr is not None and res["mdd"] > 1e-9 else None
    out = dict(total_pct=round((final - 1.0) * 100.0, 2),
               cagr_pct=round(cagr * 100.0, 2) if cagr is not None else None,
               mdd_pct=round(res["mdd"] * 100.0, 2),
               sharpe=round(sharpe, 2) if sharpe is not None else None,
               calmar=round(calmar, 2) if calmar is not None else None,
               trades=len(res["trades"]), days=len(days), first=days[0], last=days[-1])
    if bh is not None:
        by = len(days) / 365.25
        bcagr = bh["final"] ** (1.0 / by) - 1.0
        out.update(bh_pct=round((bh["final"] - 1.0) * 100.0, 2),
                   bh_cagr_pct=round(bcagr * 100.0, 2), bh_mdd_pct=round(bh["mdd"] * 100.0, 2),
                   bh_calmar=round(bcagr / bh["mdd"], 2) if bh["mdd"] > 1e-9 else None)
    return out


# ------------------------------------------------------- expected values
# every cell copied from research/reports/chatgpt_crosscheck_audit.md
EXPECTED = {
    "table_1_1": {
        "alltime_BTC": dict(before=dict(total=1765772.63, cagr=89.39, mdd=73.20, sharpe=1.48, calmar=1.22),
                            after=dict(total=1765772.63, cagr=89.39, mdd=73.20, sharpe=1.48, calmar=1.22)),
        "alltime_ETH": dict(before=dict(total=1843136.82, cagr=137.72, mdd=54.81, sharpe=1.55, calmar=2.51),
                            after=dict(total=1843136.82, cagr=137.72, mdd=54.81, sharpe=1.57, calmar=2.51)),
        "krw_BTC": dict(before=dict(total=255.34, cagr=47.05, mdd=24.46, sharpe=1.55, calmar=1.92),
                        after=dict(total=255.34, cagr=47.05, mdd=24.43, sharpe=1.55, calmar=1.93)),
        "krw_ETH": dict(before=dict(total=347.21, cagr=57.70, mdd=22.29, sharpe=1.37, calmar=2.59),
                        after=dict(total=347.21, cagr=57.70, mdd=22.21, sharpe=1.38, calmar=2.60)),
    },
    "table_1_2": dict(entry_day_stops=dict(BTC=0, ETH=0),
                      e2_before=dict(BTC=157.27, ETH=227.70),
                      e2_after=dict(BTC=171.26, ETH=244.37)),
    "table_2_1": {
        "BTC": {"2018-01-01": dict(total=906.17, cagr=29.47, mdd=57.68, calmar=0.51, bh=266.97, bh_cagr=15.65, bh_mdd=81.18, bh_calmar=0.19),
                "2020-01-01": dict(total=618.46, cagr=32.86, mdd=57.68, calmar=0.57, bh=599.52, bh_cagr=32.35, bh_mdd=76.63, bh_calmar=0.42),
                "2023-01-01": dict(total=148.60, cagr=26.00, mdd=34.52, calmar=0.75, bh=204.27, bh_cagr=32.64, bh_mdd=65.44, bh_calmar=0.50)},
        "ETH": {"2018-01-01": dict(total=2983.95, cagr=46.75, mdd=54.61, calmar=0.86, bh=105.61, bh_cagr=8.40, bh_mdd=93.97, bh_calmar=0.09),
                "2020-01-01": dict(total=2545.30, cagr=60.31, mdd=43.87, calmar=1.37, bh=1066.87, bh_cagr=42.48, bh_mdd=79.30, bh_calmar=0.54),
                "2023-01-01": dict(total=153.90, cagr=26.68, mdd=31.50, calmar=0.85, bh=26.00, bh_cagr=6.04, bh_mdd=72.48, bh_calmar=0.08)},
    },
    # (coin, window, cost) -> (cagr, calmar)
    "table_2_2": {
        ("BTC", "all", 0.20): (89.39, 1.22), ("BTC", "all", 0.50): (79.72, 1.08), ("BTC", "all", 1.00): (64.66, 0.87),
        ("BTC", "2018", 0.20): (29.47, 0.51), ("BTC", "2018", 0.50): (22.40, 0.37), ("BTC", "2018", 1.00): (11.45, 0.17),
        ("ETH", "all", 0.20): (137.72, 2.51), ("ETH", "all", 0.50): (126.64, 2.23), ("ETH", "all", 1.00): (109.29, 1.82),
        ("ETH", "2018", 0.20): (46.75, 0.86), ("ETH", "2018", 0.50): (39.63, 0.70), ("ETH", "2018", 1.00): (28.50, 0.47),
    },
    "grid_45": {
        "BTC": dict(base_calmar=0.51, base_cagr=29.47, base_mdd=57.68, base_rank=27,
                    top=dict(sma=25, rsi_n=14, thr=55, calmar=1.44, cagr=48.51),
                    worst=dict(sma=10, rsi_n=10, thr=45, calmar=0.31)),
        "ETH": dict(base_calmar=0.86, base_cagr=46.75, base_mdd=54.61, base_rank=8,
                    top=dict(sma=30, rsi_n=14, thr=50, calmar=1.05, cagr=52.30),
                    worst=dict(sma=10, rsi_n=10, thr=45, calmar=0.27)),
    },
}


# ------------------------------------------------------------------ main
def main():
    out = dict(script="audit_crosscheck.py", data_dir=str(DATA), end=END, cost_side=COST_SIDE,
               sections={}, checks=[])
    checks = out["checks"]

    def check(cid, what, expected, actual, tol, note=""):
        if isinstance(expected, list):
            ok = expected == actual
        else:
            ok = expected is not None and actual is not None and abs(actual - expected) <= tol
        checks.append(dict(id=cid, what=what, expected=expected, actual=actual, tol=tol,
                           ok=bool(ok), note=note))
        return ok

    # ---------------------------------------------------------- 1-1
    print("[1-1] V7(E1) original vs fixed ordering", flush=True)
    t11 = {}
    for coin in ("BTC", "ETH"):
        bars, days = splice(coin)
        closes = [bars[d]["c"] for d in days]
        S = state_map(days, closes)
        before = metrics(run_v7(bars, days, S, fixed=False), days)
        after = metrics(run_v7(bars, days, S, fixed=True), days)
        t11["alltime_" + coin] = dict(before=before, after=after)
        for tag, got in (("before", before), ("after", after)):
            exp = EXPECTED["table_1_1"]["alltime_" + coin][tag]
            for k_src, k_exp in (("total_pct", "total"), ("cagr_pct", "cagr"), ("mdd_pct", "mdd"),
                                 ("sharpe", "sharpe"), ("calmar", "calmar")):
                check("1-1/%s/%s/%s" % (coin, tag, k_exp), "alltime %s %s" % (coin, tag),
                      exp[k_exp], got[k_src], 0.005 if k_exp in ("total",) else 0.011)

    for coin in ("BTC", "ETH"):
        kb = krw_bars(coin)
        us = load("Binance_%sUSDT_1d" % coin)
        ud = sorted(us)
        S = state_map(ud, [us[d]["c"] for d in ud])
        days = [d for d in sorted(kb) if KRW_WINDOW[0] <= d <= KRW_WINDOW[1]]
        sw = {d: S.get(d, False) for d in days}
        before = metrics(run_v7(kb, days, sw, fixed=False), days)
        after = metrics(run_v7(kb, days, sw, fixed=True), days)
        t11["krw_" + coin] = dict(before=before, after=after)
        for tag, got in (("before", before), ("after", after)):
            exp = EXPECTED["table_1_1"]["krw_" + coin][tag]
            for k_src, k_exp in (("total_pct", "total"), ("cagr_pct", "cagr"), ("mdd_pct", "mdd"),
                                 ("sharpe", "sharpe"), ("calmar", "calmar")):
                check("1-1/KRW-%s/%s/%s" % (coin, tag, k_exp), "KRW %s %s" % (coin, tag),
                      exp[k_exp], got[k_src], 0.005 if k_exp in ("total",) else 0.011)
    out["sections"]["table_1_1"] = t11

    # ---------------------------------------------------------- 1-2
    print("[1-2] E2 ATR trail, entry-day check", flush=True)
    t12 = {}
    for coin in ("BTC", "ETH"):
        kb = krw_bars(coin)
        kall = sorted(kb)
        a = atr_wilder([kb[d] for d in kall])
        ATR = {d: a[i] for i, d in enumerate(kall)}
        us = load("Binance_%sUSDT_1d" % coin)
        ud = sorted(us)
        S = state_map(ud, [us[d]["c"] for d in ud])
        days = [d for d in kall if KRW_WINDOW[0] <= d <= KRW_WINDOW[1]]
        sw = {d: S.get(d, False) for d in days}
        before = run_e2(kb, days, sw, ATR, entry_day_check=False)
        after = run_e2(kb, days, sw, ATR, entry_day_check=True)
        mb = metrics(before, days)
        ma = metrics(after, days)
        t12[coin] = dict(entry_day_stop_hits=after["entry_day_stop_hits"],
                         e2_before=mb, e2_after=ma, trades_before=len(before["trades"]),
                         trades_after=len(after["trades"]))
        check("1-2/%s/entry_day_stops" % coin, "%s entry-day stop hits" % coin,
              EXPECTED["table_1_2"]["entry_day_stops"][coin], after["entry_day_stop_hits"], 0)
        check("1-2/%s/e2_before" % coin, "%s E2 original" % coin,
              EXPECTED["table_1_2"]["e2_before"][coin], mb["total_pct"], 0.005)
        check("1-2/%s/e2_after" % coin, "%s E2 corrected" % coin,
              EXPECTED["table_1_2"]["e2_after"][coin], ma["total_pct"], 0.005)
    out["sections"]["table_1_2"] = t12

    # ---------------------------------------------------------- 2-1
    print("[2-1] start-point sensitivity", flush=True)
    t21 = {}
    for coin in ("BTC", "ETH"):
        bars, days = splice(coin)
        closes = [bars[d]["c"] for d in days]
        S = state_map(days, closes)
        t21[coin] = {}
        for s0 in ("2018-01-01", "2020-01-01", "2023-01-01"):
            wd = [d for d in days if d >= s0]
            sw = {d: S[d] for d in wd}
            m = metrics(run_v7(bars, wd, sw, cost=COST_SIDE, fixed=True), wd, buy_hold(bars, wd))
            t21[coin][s0] = m
            exp = EXPECTED["table_2_1"][coin][s0]
            for k_src, k_exp in (("total_pct", "total"), ("cagr_pct", "cagr"), ("mdd_pct", "mdd"),
                                 ("calmar", "calmar"), ("bh_pct", "bh"), ("bh_cagr_pct", "bh_cagr"),
                                 ("bh_mdd_pct", "bh_mdd"), ("bh_calmar", "bh_calmar")):
                check("2-1/%s/%s/%s" % (coin, s0, k_exp), "%s from %s %s" % (coin, s0, k_exp),
                      exp[k_exp], m[k_src], 0.02 if "pct" in k_exp else 0.011)
    out["sections"]["table_2_1"] = t21

    # ---------------------------------------------------------- 2-2
    print("[2-2] cost sensitivity", flush=True)
    t22 = {}
    for coin in ("BTC", "ETH"):
        bars, days = splice(coin)
        closes = [bars[d]["c"] for d in days]
        S = state_map(days, closes)
        for rt, side in ((0.20, 0.0010), (0.50, 0.0025), (1.00, 0.0050)):
            m_all = metrics(run_v7(bars, days, S, cost=side, fixed=True), days)
            wd = [d for d in days if d >= "2018-01-01"]
            m_18 = metrics(run_v7(bars, wd, {d: S[d] for d in wd}, cost=side, fixed=True), wd)
            t22["%s/%s/%s" % (coin, "all", rt)] = m_all
            t22["%s/%s/%s" % (coin, "2018", rt)] = m_18
            for tag, m in (("all", m_all), ("2018", m_18)):
                exp = EXPECTED["table_2_2"][(coin, tag, rt)]
                check("2-2/%s/%s/%s/cagr" % (coin, tag, rt), "%s %s rt %.2f%% CAGR" % (coin, tag, rt),
                      exp[0], m["cagr_pct"], 0.011)
                check("2-2/%s/%s/%s/calmar" % (coin, tag, rt), "%s %s rt %.2f%% Calmar" % (coin, tag, rt),
                      exp[1], m["calmar"], 0.011)
    out["sections"]["table_2_2"] = t22

    # ---------------------------------------------------------- 3
    print("[3] 45-combination adjacent grid (2018+)", flush=True)
    grid = {}
    for coin in ("BTC", "ETH"):
        bars, days = splice(coin)
        closes = [bars[d]["c"] for d in days]
        wd = [d for d in days if d >= "2018-01-01"]
        rows = []
        for sn in (10, 15, 20, 25, 30):
            for rn in (10, 14, 21):
                for thr in (45, 50, 55):
                    S = state_map(days, closes, sn, rn, thr)
                    res = run_v7(bars, wd, {d: S[d] for d in wd}, COST_SIDE, fixed=True)
                    m = metrics(res, wd)
                    years = len(wd) / 365.25
                    raw = (res["final"] ** (1.0 / years) - 1.0) / res["mdd"] if res["mdd"] > 1e-9 else None
                    rows.append(dict(sma=sn, rsi_n=rn, thr=thr, cagr_pct=m["cagr_pct"],
                                     mdd_pct=m["mdd_pct"], calmar=m["calmar"], calmar_raw=raw))
        # the report ranks by unrounded Calmar (ties then keep insertion order)
        rows.sort(key=lambda r: -r["calmar_raw"])
        base = next(r for r in rows if (r["sma"], r["rsi_n"], r["thr"]) == (20, 14, 50))
        base_rank = rows.index(base) + 1
        grid[coin] = dict(rows=rows, base=base, base_rank=base_rank, n=len(rows),
                          top=rows[0], worst=rows[-1])
        exp = EXPECTED["grid_45"][coin]
        check("3/%s/base_calmar" % coin, "%s SMA20/RSI14/50 Calmar" % coin, exp["base_calmar"], base["calmar"], 0.011)
        check("3/%s/base_cagr" % coin, "%s SMA20/RSI14/50 CAGR" % coin, exp["base_cagr"], base["cagr_pct"], 0.011)
        check("3/%s/base_mdd" % coin, "%s SMA20/RSI14/50 MDD" % coin, exp["base_mdd"], base["mdd_pct"], 0.011)
        check("3/%s/base_rank" % coin, "%s SMA20/RSI14/50 rank" % coin, exp["base_rank"], base_rank, 0,
              "rank on unrounded Calmar; near-ties can shift it by one")
        check("3/%s/top_calmar" % coin, "%s top Calmar" % coin, exp["top"]["calmar"], rows[0]["calmar"], 0.011)
        check("3/%s/top_cagr" % coin, "%s top CAGR" % coin, exp["top"]["cagr"], rows[0]["cagr_pct"], 0.011)
        check("3/%s/top_params" % coin, "%s top parameters (sma,rsi_n,thr)" % coin,
              [exp["top"]["sma"], exp["top"]["rsi_n"], exp["top"]["thr"]],
              [rows[0]["sma"], rows[0]["rsi_n"], rows[0]["thr"]], 0)
        check("3/%s/worst_calmar" % coin, "%s worst Calmar" % coin, exp["worst"]["calmar"],
              rows[-1]["calmar"], 0.011)
        check("3/%s/worst_params" % coin, "%s worst parameters (sma,rsi_n,thr)" % coin,
              [exp["worst"]["sma"], exp["worst"]["rsi_n"], exp["worst"]["thr"]],
              [rows[-1]["sma"], rows[-1]["rsi_n"], rows[-1]["thr"]], 0)
    out["sections"]["grid_45"] = grid

    # -------------------------------------------------------- summary
    total = len(checks)
    failed = [c for c in checks if not c["ok"]]
    out["summary"] = dict(checks=total, passed=total - len(failed), failed=len(failed),
                          failed_ids=[c["id"] for c in failed])
    (BST / "audit_crosscheck_results.json").write_text(json.dumps(out, indent=1))
    print("\n%d checks, %d passed, %d failed" % (total, total - len(failed), len(failed)))
    for c in failed:
        print("  FAIL %-34s expected %s got %s  %s" % (c["id"], c["expected"], c["actual"], c["note"]))
    print("wrote audit_crosscheck_results.json")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
