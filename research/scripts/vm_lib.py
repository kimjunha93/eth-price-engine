"""Shared engine/data helpers for the volatility-compression & macro-liquidity review.

Reuses the frozen V7(E1) mechanics of work/backtest-sim/alltime_backtest.py
(state = Close>SMA20 & RSI14(Wilder)>50, T close signal -> T+1 open fill, E1 exit,
round trip (1-0.0010)^2-1, single position, no same-day re-entry) and adds:
  * a pluggable entry gate (macro filter / volatility-compression filter),
  * macro series (DXY, QQQ, US10Y) aligned with the exact Korea-09:00 close timing,
  * volatility-compression indicators + percentile ranks.
"""
import json
import math
import pathlib
import statistics as st

BST = pathlib.Path(__file__).parent
DATA_ALLTIME = BST / "data" / "alltime"
DATA_MACRO = BST / "data" / "macro"

COST_SIDE = 0.0010
END = "2026-12-09"
SPLICE = "2017-08-17"

SEGMENTS = {
    "BTC": [("Bitstamp_BTCUSD_1d", "2011-08-18", "2017-08-16"),
            ("Binance_BTCUSDT_1d", "2017-08-17", END)],
    "ETH": [("CMC_ETHUSD_1d", "2015-08-07", "2017-08-16"),
            ("Binance_ETHUSDT_1d", "2017-08-17", END)],
}


# ------------------------------------------------------------------ data
def _load_json(path):
    return json.loads(path.read_text())


def load_bars(fname):
    rows = _load_json(DATA_ALLTIME / (fname + ".json"))
    return {r["day"]: r for r in rows}


def splice(coin):
    bars, prov = {}, []
    for fname, s0, s1 in SEGMENTS[coin]:
        src = load_bars(fname)
        for d in sorted(d for d in src if s0 <= d <= s1):
            if d in bars:
                raise ValueError("duplicate %s %s" % (coin, d))
            bars[d] = src[d]
            prov.append((d, fname))
    return bars, sorted(bars)


def load_macro(name):
    rows = _load_json(DATA_MACRO / ("Yahoo_%s_1d.json" % name))
    return {r["day"]: r for r in rows}


def asof(sorted_days, d, shift=0):
    """Latest macro session date <= d (shift=0) or < d (shift=1). Returns None if none."""
    import bisect
    j = bisect.bisect_right(sorted_days, d) - 1 - shift
    return sorted_days[j] if j >= 0 else None


# ------------------------------------------------------------ indicators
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


def atr_wilder(bars, n=14):
    """Wilder ATR from o/h/l/c dicts in day order. True range uses the previous close."""
    out = [None] * len(bars)
    if len(bars) <= n:
        return out
    trs = []
    for i, b in enumerate(bars):
        if i == 0:
            trs.append(b["h"] - b["l"])
        else:
            pc = bars[i - 1]["c"]
            trs.append(max(b["h"] - b["l"], abs(b["h"] - pc), abs(b["l"] - pc)))
    a = st.mean(trs[1:n + 1])
    out[n] = a
    for i in range(n + 1, len(bars)):
        a = (a * (n - 1) + trs[i]) / n
        out[i] = a
    return out


def bb_width(vals, i, n=20):
    """(upper - lower) / mid with k=2 -> 4 * population stdev / mean."""
    if i < n - 1:
        return None
    w = vals[i - n + 1:i + 1]
    m = st.mean(w)
    if m == 0:
        return None
    return 4.0 * st.pstdev(w) / m


def pct_rank(vals, i, window):
    """Percentile rank of vals[i] inside the trailing `window` values ending at i (inclusive).
    0.0 = the lowest value of the window, 1.0 = the value equals the window maximum."""
    if i < window - 1:
        return None
    v = vals[i]
    if v is None:
        return None
    w = [x for x in vals[i - window + 1:i + 1] if x is not None]
    if len(w) < window:
        return None
    below = sum(1 for x in w if x < v)
    return below / len(w)


# ---------------------------------------------------------------- engine
def state_map(days, closes, **overrides):
    m20, r14 = sma(closes, 20), rsi_wilder(closes, 14)
    st_ = {}
    for i, d in enumerate(days):
        m, r = m20[i], r14[i]
        st_[d] = bool(m is not None and r is not None and closes[i] > m and r > 50.0)
    return st_, m20, r14


def run_v7(bars, days, state, cost=COST_SIDE, allow_entry=None):
    """Frozen V7(E1) mechanics + optional extra entry gate `allow_entry(signal_day)->bool`.

    The gate never touches the exit: a position exits at the next open when the trend state
    of the previous day is false (E1), exactly as the published engine.
    """
    eq, peak, mdd = 1.0, 1.0, 0.0
    curve, trades, held_days = {}, [], []
    pos, exit_day, product = None, None, 1.0
    n = len(days)
    viol = dict(same_day_reentry=0, entry_exit_same_day=0, entry_not_after_signal=0,
                entry_px_mismatch=0, cost_formula=0)
    entry_signal_days = []

    def close_pos(px, reason, j, d):
        nonlocal eq, pos, exit_day, product
        gross = px / pos["entry_px"] - 1.0
        net = (1.0 + gross) * (1.0 - cost) ** 2 - 1.0
        eq *= (1.0 + net)
        product *= (1.0 + net)
        if pos["entry_day"] == d:
            viol["entry_exit_same_day"] += 1
        trades.append(dict(signal_day=pos["signal_day"], entry_day=pos["entry_day"], exit_day=d,
                           entry_px=pos["entry_px"], exit_px=px, reason=reason,
                           held=j - pos["entry_index"], gross_pct=round(gross * 100, 4),
                           ret_pct=round(net * 100, 4)))
        pos, exit_day = None, d

    for j, d in enumerate(days):
        b = bars[d]
        prev = days[j - 1] if j > 0 else None
        s_prev = state.get(prev, False) if prev else False
        was_long = pos is not None

        if pos is not None:
            raw, reason = None, None
            if prev is not None and not s_prev:
                raw, reason = b["o"], "trend"
            elif j == n - 1:
                raw, reason = b["c"], "period_end"
            if raw is not None:
                close_pos(raw, reason, j, d)

        if was_long:
            held_days.append(d)
        mark = eq * (b["c"] / pos["entry_px"]) if pos is not None else eq
        curve[d] = mark
        peak = max(peak, mark)
        mdd = max(mdd, 1.0 - mark / peak)

        if pos is None and prev is not None and j < n - 1 and exit_day != d:
            if state.get(prev, False) and (allow_entry is None or allow_entry(prev)):
                pos = dict(signal_day=prev, entry_day=d, entry_index=j, entry_px=b["o"])
                entry_signal_days.append(prev)
                if b["o"] != bars[d]["o"]:
                    viol["entry_px_mismatch"] += 1

    for a, b2 in zip(trades, trades[1:]):
        if a["exit_day"] == b2["entry_day"]:
            viol["same_day_reentry"] += 1
    for t in trades:
        if t["entry_day"] <= t["signal_day"]:
            viol["entry_not_after_signal"] += 1
        if t["entry_px"] != bars[t["entry_day"]]["o"]:
            viol["entry_px_mismatch"] += 1
        expect = ((t["exit_px"] / t["entry_px"]) * (1 - cost) ** 2 - 1) * 100
        if abs(expect - t["ret_pct"]) > 5e-4:
            viol["cost_formula"] += 1

    return dict(curve=curve, trades=trades, final=curve[days[-1]] if days else 1.0, mdd=mdd,
                exposure=len(held_days) / max(1, len(days)), held_days=set(held_days), viol=viol,
                product=product, signal_days=entry_signal_days)


def buy_hold(bars, days, cost=COST_SIDE):
    curve = {}
    entry = bars[days[0]]["o"]
    peak, mdd = 1.0, 0.0
    for d in days:
        mark = (1 - cost) * (bars[d]["c"] / entry)
        curve[d] = mark
        peak = max(peak, mark)
        mdd = max(mdd, 1.0 - mark / peak)
    final = curve[days[-1]] * (1 - cost)
    curve[days[-1]] = final
    return dict(curve=curve, final=final, mdd=mdd)


def run_v7_w(bars, days, state, weight, cost=COST_SIDE):
    """Same as run_v7, but the position size is weight(signal_day) (1.0 = full).
    Used only for the 'position sizing' variant of the macro test."""
    eq, peak, mdd = 1.0, 1.0, 0.0
    curve, trades, held_days = {}, [], []
    pos, exit_day = None, None
    n = len(days)
    for j, d in enumerate(days):
        b = bars[d]
        prev = days[j - 1] if j > 0 else None
        s_prev = state.get(prev, False) if prev else False
        was_long = pos is not None
        if pos is not None:
            raw = None
            if prev is not None and not s_prev:
                raw = b["o"]
            elif j == n - 1:
                raw = b["c"]
            if raw is not None:
                gross = raw / pos["entry_px"] - 1.0
                net = (1.0 + gross) * (1.0 - cost) ** 2 - 1.0
                eq *= (1.0 + pos["w"] * net)
                trades.append(dict(signal_day=pos["signal_day"], entry_day=pos["entry_day"],
                                   exit_day=d, entry_px=pos["entry_px"], exit_px=raw,
                                   held=j - pos["entry_index"], w=pos["w"],
                                   ret_pct=round(pos["w"] * net * 100, 4)))
                pos, exit_day = None, d
        if was_long:
            held_days.append(d)
        mark = eq * (1 + pos["w"] * (b["c"] / pos["entry_px"] - 1.0)) if pos is not None else eq
        curve[d] = mark
        peak = max(peak, mark)
        mdd = max(mdd, 1.0 - mark / peak)
        if pos is None and prev is not None and j < n - 1 and exit_day != d:
            if state.get(prev, False):
                w = weight(prev)
                if w > 0:
                    pos = dict(signal_day=prev, entry_day=d, entry_index=j, entry_px=b["o"], w=w)
    return dict(curve=curve, trades=trades, final=curve[days[-1]] if days else 1.0, mdd=mdd,
                exposure=len(held_days) / max(1, len(days)), held_days=set(held_days),
                viol={}, product=None)


def metrics(res, days, bh=None):
    tr = res["trades"]
    wins = [t for t in tr if t["ret_pct"] > 0]
    loss = [t for t in tr if t["ret_pct"] <= 0]
    years = len(days) / 365.25
    final = res["final"]
    total = final - 1.0
    cagr = (final ** (1 / years) - 1) if years > 0 and final > 0 else None
    cv = [res["curve"][d] for d in days]
    rets = [cv[i] / cv[i - 1] - 1 for i in range(1, len(cv))]
    sd = st.stdev(rets) if len(rets) > 2 else 0.0
    sharpe = (st.mean(rets) / sd * math.sqrt(365)) if sd > 0 else None
    calmar = (cagr / res["mdd"]) if (cagr is not None and res["mdd"] > 1e-9) else None
    out = dict(
        total_return_pct=round(total * 100, 2),
        cagr_pct=round(cagr * 100, 2) if cagr is not None else None,
        mdd_pct=round(res["mdd"] * 100, 2),
        calmar=round(calmar, 2) if calmar is not None else None,
        sharpe=round(sharpe, 2) if sharpe is not None else None,
        trades=len(tr),
        win_rate_pct=round(100 * len(wins) / len(tr), 1) if tr else None,
        payoff=round(st.mean([t["ret_pct"] for t in wins]) / abs(st.mean([t["ret_pct"] for t in loss])), 2)
        if wins and loss else None,
        profit_factor=round(sum(t["ret_pct"] for t in wins) / abs(sum(t["ret_pct"] for t in loss)), 2)
        if wins and loss else None,
        avg_hold_days=round(st.mean([t["held"] for t in tr]), 1) if tr else None,
        exposure_pct=round(res["exposure"] * 100, 1),
        days=len(days), first=days[0], last=days[-1],
    )
    if bh is not None:
        by = len(days) / 365.25
        bcagr = (bh["final"] ** (1 / by) - 1) if by > 0 else None
        out.update(bh_pct=round((bh["final"] - 1) * 100, 2),
                   bh_mdd_pct=round(bh["mdd"] * 100, 2),
                   bh_cagr_pct=round(bcagr * 100, 2) if bcagr is not None else None)
    return out


def window(bars, days_all, state_all, s0, s1, allow_entry=None, cost=COST_SIDE, bh=True):
    days = [d for d in days_all if s0 <= d <= s1]
    st_ = {d: state_all[d] for d in days}
    r = run_v7(bars, days, st_, cost=cost, allow_entry=allow_entry)
    b = buy_hold(bars, days, cost=cost) if bh else None
    return metrics(r, days, b), r, b


def year_table(res, bh, days):
    rows = []
    for y in sorted({d[:4] for d in days}):
        yd = [d for d in days if d[:4] == y]
        prev = [d for d in days if d[:4] < y]
        base = res["curve"][prev[-1]] if prev else 1.0
        r = res["curve"][yd[-1]] / base - 1
        peak, mdd = -1e9, 0.0
        for d in yd:
            peak = max(peak, res["curve"][d])
            mdd = max(mdd, 1 - res["curve"][d] / peak)
        tr = [t for t in res["trades"] if t["entry_day"][:4] == y]
        wins = [t for t in tr if t["ret_pct"] > 0]
        held = sum(1 for d in yd if d in res["held_days"])
        rows.append(dict(year=y, days=len(yd), ret_pct=round(r * 100, 2),
                         mdd_pct=round(mdd * 100, 1), trades=len(tr),
                         exposure_pct=round(100 * held / len(yd), 1),
                         win_rate_pct=round(100 * len(wins) / len(tr), 1) if tr else None))
    return rows


# ------------------------------------------------------------ statistics
def welch_t(a, b):
    """Welch t-test on means; returns (t, approx two-sided p) using the normal tail."""
    if len(a) < 3 or len(b) < 3:
        return None, None
    ma, mb = st.mean(a), st.mean(b)
    va, vb = st.variance(a), st.variance(b)
    se = math.sqrt(va / len(a) + vb / len(b))
    if se <= 0:
        return None, None
    t = (ma - mb) / se
    return round(t, 2), round(2 * (1 - norm_cdf(abs(t))), 5)


def norm_cdf(x):
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def trade_perm(yes, no, key, iters=10000, seed=7):
    """Label-permutation test on trade-return differences (mean and median)."""
    import random as _r
    rng = _r.Random(seed)
    a = [t[key] for t in yes if t.get(key) is not None]
    b = [t[key] for t in no if t.get(key) is not None]
    if len(a) < 8 or len(b) < 8:
        return None
    obs_mean = st.mean(a) - st.mean(b)
    obs_med = st.median(a) - st.median(b)
    pool = a + b
    n = len(a)
    hm = hmed = 0
    for _ in range(iters):
        rng.shuffle(pool)
        m1, m2 = st.mean(pool[:n]), st.mean(pool[n:])
        if abs(m1 - m2) >= abs(obs_mean):
            hm += 1
        d1, d2 = st.median(pool[:n]), st.median(pool[n:])
        if abs(d1 - d2) >= abs(obs_med):
            hmed += 1
    return dict(n_yes=len(a), n_no=len(b), diff_mean=round(obs_mean, 2),
                p_mean=round((hm + 1) / (iters + 1), 4),
                diff_median=round(obs_med, 2), p_median=round((hmed + 1) / (iters + 1), 4))


def rand_gate_control(bars, days, state, allow, s0, s1, iters=300, seed=11):
    """Same number of allowed signal days as the real gate, chosen at random among the days
    where the V7 trend state was true. Shows whether a filter's gain is more than the
    mechanical effect of trading less."""
    import random as _r
    rng = _r.Random(seed)
    wd = [d for d in days if s0 <= d <= s1]
    cand = [d for d in wd if state.get(d, False)]
    allowed = [d for d in cand if allow.get(d)]
    if len(allowed) < 5 or len(cand) < 20:
        return None
    k = len(allowed)
    realset = set(allowed)
    st_w = {d: state[d] for d in wd}
    real = metrics(run_v7(bars, wd, st_w, allow_entry=lambda d: d in realset), wd)
    cagrs, calmars, mdds = [], [], []
    for _ in range(iters):
        pick = set(rng.sample(cand, k))
        m = metrics(run_v7(bars, wd, st_w, allow_entry=lambda d, p=pick: d in p), wd)
        cagrs.append(m["cagr_pct"]); calmars.append(m["calmar"] or 0.0); mdds.append(m["mdd_pct"])
    cagrs.sort(); calmars.sort(); mdds.sort()
    pct = lambda arr, v: round(100.0 * sum(1 for x in arr if x < v) / len(arr), 1)
    return dict(allowed_days=k, candidates=len(cand), real_cagr=real["cagr_pct"],
                real_calmar=real["calmar"], real_mdd=real["mdd_pct"],
                rand_cagr_med=round(st.median(cagrs), 2),
                rand_cagr_p5=round(cagrs[int(0.05 * len(cagrs))], 2),
                rand_cagr_p95=round(cagrs[int(0.95 * len(cagrs))], 2),
                rand_calmar_med=round(st.median(calmars), 2),
                rand_mdd_med=round(st.median(mdds), 2),
                calmar_pctile=pct(calmars, real["calmar"] or 0.0),
                cagr_pctile=pct(cagrs, real["cagr_pct"]))


def two_prop_z(k1, n1, k2, n2):
    if n1 < 5 or n2 < 5:
        return None, None
    p1, p2 = k1 / n1, k2 / n2
    p = (k1 + k2) / (n1 + n2)
    se = math.sqrt(p * (1 - p) * (1 / n1 + 1 / n2))
    if se <= 0:
        return None, None
    z = (p1 - p2) / se
    return round(z, 2), round(2 * (1 - norm_cdf(abs(z))), 5)
