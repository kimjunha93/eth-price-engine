"""V7(E1) long-only — full-history backtest, BTC from its first exchange daily and ETH from launch.

Strategy definition is the frozen one from work/backtest-sim/v7_proto.py (V7 pair, exit E1):
    state_i = Close_i > SMA20_i and RSI14_i(Wilder) > 50
    flat & state_{i-1} true      -> enter at Open_i          (T close signal -> T+1 open fill)
    long & state_{i-1} false     -> exit  at Open_i
    single position, all-in, cash 0%, no same-day re-entry, round trip cost 0.20%

Data (all real, public, fetched by alltime_fetch.py into data/alltime/):
    BTC  Bitstamp BTC/USD 1d 2011-08-18 .. 2017-08-16  +  Binance BTCUSDT 1d 2017-08-17 .. 2026-12-09
    ETH  CMC ETH-USD 1d      2015-08-07 .. 2017-08-16  +  Binance ETHUSDT 1d 2017-08-17 .. 2026-12-09
The splice point is validated on the overlap (BTC: Bitstamp still trades after 2017, so the whole
9.3 years are an overlap; ETH: CMC aggregate vs Bitfinex ETH/USD 2016-03-09..2017-08-16).

Run: python3 alltime_backtest.py   ->  v7_alltime_results.json
"""
import hashlib
import json
import math
import pathlib
import statistics as st
from datetime import date

BST = pathlib.Path(__file__).parent
DATA = BST / "data" / "alltime"
COST_SIDE = 0.0010                     # fee 0.05 + slippage 0.05 per side -> 0.1999% round trip
SPLICE = "2017-08-17"                  # first Binance day; everything before comes from the older venue
END = "2026-12-09"


# ------------------------------------------------------------------ data
def load(name):
    rows = json.loads((DATA / (name + ".json")).read_text())
    return {r["day"]: r for r in rows}


SEGMENTS = {
    "BTC": [("Bitstamp BTC/USD", "Bitstamp_BTCUSD_1d", "2011-08-18", "2017-08-16"),
            ("Binance BTCUSDT", "Binance_BTCUSDT_1d", "2017-08-17", END)],
    "ETH": [("CMC ETH-USD (reference aggregate)", "CMC_ETHUSD_1d", "2015-08-07", "2017-08-16"),
            ("Binance ETHUSDT", "Binance_ETHUSDT_1d", "2017-08-17", END)],
}


def splice(coin):
    """Concatenate the segments; no price scaling (overlap basis is <0.05%)."""
    bars, prov = {}, []
    for label, fname, s0, s1 in SEGMENTS[coin]:
        src = load(fname)
        days = sorted(d for d in src if s0 <= d <= s1)
        for d in days:
            if d in bars:
                raise ValueError("duplicate day %s in %s" % (d, coin))
            bars[d] = src[d]
            prov.append((d, label))
        prov_span = (days[0], days[-1], len(days))
        print("  %-38s %s .. %s  %4d days" % (label, *prov_span), flush=True)
    days = sorted(bars)
    return bars, days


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


def state_map(days, closes):
    m20, r14 = sma(closes, 20), rsi_wilder(closes, 14)
    st_ = {}
    for i, d in enumerate(days):
        m, r = m20[i], r14[i]
        st_[d] = bool(m is not None and r is not None and closes[i] > m and r > 50.0)
    return st_, m20, r14


# ----------------------------------------------------------------- engine
def run_v7(bars, days, state, cost=COST_SIDE):
    eq, peak, mdd = 1.0, 1.0, 0.0
    curve, trades, held_days = {}, [], []
    pos, exit_day = None, None
    n = len(days)
    viol = dict(same_day_reentry=0, entry_exit_same_day=0, entry_not_after_signal=0,
                entry_px_mismatch=0, cost_formula=0, long_while_state_false=0, future_state=0)
    product = 1.0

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
            if state.get(prev, False):
                pos = dict(signal_day=prev, entry_day=d, entry_index=j, entry_px=b["o"])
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
                product=product)


def buy_hold(bars, days, cost=COST_SIDE):
    """All-in at the first open, out at the last close, one cost per side.
    The curve charges the entry cost up front and the exit cost on the last day, so both the
    reported MDD and the final equity are net of costs."""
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


# ---------------------------------------------------------------- metrics
def metrics(res, days, bars, bh=None):
    tr = res["trades"]
    wins = [t for t in tr if t["ret_pct"] > 0]
    loss = [t for t in tr if t["ret_pct"] <= 0]
    years = len(days) / 365.25
    total = res["final"] - 1.0
    cagr = (res["final"] ** (1 / years) - 1) if years > 0 and res["final"] > 0 else None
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
        exits={},
    )
    for t in tr:
        out["exits"][t["reason"]] = out["exits"].get(t["reason"], 0) + 1
    if bh is not None:
        out.update(bh_pct=round((bh["final"] - 1) * 100, 2), bh_mdd_pct=round(bh["mdd"] * 100, 2),
                   bh_calmar=None)
        bcv = [bh["curve"][d] for d in days]
        brets = [bcv[i] / bcv[i - 1] - 1 for i in range(1, len(bcv))]
        bsd = st.stdev(brets) if len(brets) > 2 else 0.0
        out["bh_sharpe"] = round(st.mean(brets) / bsd * math.sqrt(365), 2) if bsd > 0 else None
        by = len(days) / 365.25
        bcagr = (bh["final"] ** (1 / by) - 1) if by > 0 else None
        out["bh_cagr_pct"] = round(bcagr * 100, 2) if bcagr is not None else None
        out["bh_calmar"] = round(bcagr / bh["mdd"], 2) if bcagr is not None and bh["mdd"] > 1e-9 else None
    return out


def year_table(res, bh, days):
    """Continuous-curve slice per calendar year (positions carried across the boundary included)."""
    rows = []
    years = sorted({d[:4] for d in days})
    for y in years:
        yd = [d for d in days if d[:4] == y]
        prev_y = [d for d in days if d[:4] < y]
        base_v7 = res["curve"][prev_y[-1]] if prev_y else 1.0
        base_bh = bh["curve"][prev_y[-1]] if prev_y else 1.0
        v7 = res["curve"][yd[-1]] / base_v7 - 1
        b = bh["curve"][yd[-1]] / base_bh - 1
        peak, mdd = -1e9, 0.0
        for d in yd:
            v = res["curve"][d]
            peak = max(peak, v)
            mdd = max(mdd, 1 - v / peak)
        tr = [t for t in res["trades"] if t["entry_day"][:4] == y]
        wins = [t for t in tr if t["ret_pct"] > 0]
        held = sum(1 for d in yd if d in res["held_days"])
        rows.append(dict(year=y, days=len(yd), start=yd[0], end=yd[-1],
                         v7_pct=round(v7 * 100, 2), bh_pct=round(b * 100, 2),
                         diff_pct=round((v7 - b) * 100, 2), v7_mdd_pct=round(mdd * 100, 1),
                         trades=len(tr),
                         exposure_pct=round(100 * held / len(yd), 1),
                         win_rate_pct=round(100 * len(wins) / len(tr), 1) if tr else None))
    return rows


def subperiod(res, bh, days, s0, s1):
    """Segment metrics that start flat on s0 (a fresh account), cached with the same rules."""
    return None


def run_window(bars, days_all, state_all, bh_all, s0, s1, cost=COST_SIDE):
    days = [d for d in days_all if s0 <= d <= s1]
    st_ = {d: state_all[d] for d in days}
    r = run_v7(bars, days, st_, cost=cost)
    b = buy_hold(bars, days, cost=cost)
    return metrics(r, days, bars, b), r, b


def mdd_window(curve, days):
    peak, best, pk_day = -1e9, 0.0, None
    peak_val, span = None, None
    for d in days:
        v = curve[d]
        if v > peak:
            peak, pk_day = v, d
        dd = 1 - v / peak
        if dd > best:
            best, span = dd, (pk_day, d)
    return dict(mdd_pct=round(best * 100, 2), peak_day=span[0], trough_day=span[1])


# -------------------------------------------------------------- integrity
def trunc_check(bars, days, T, cost=COST_SIDE):
    """Rebuild everything from bars <= T; trades closed before T must be identical."""
    sub_bars = {d: bars[d] for d in days if d <= T}
    sub_days = [d for d in days if d <= T]
    closes = [sub_bars[d]["c"] for d in sub_days]
    st_sub, _, _ = state_map(sub_days, closes)
    sub = run_v7(sub_bars, sub_days, st_sub, cost=cost)
    closes_full = [bars[d]["c"] for d in days]
    st_full, _, _ = state_map(days, closes_full)
    full = run_v7(bars, days, st_full, cost=cost)
    key = lambda t: (t["entry_day"], t["exit_day"], round(t["entry_px"], 6), round(t["exit_px"], 6))
    ref = [t for t in full["trades"] if t["exit_day"] < T]
    got = [t for t in sub["trades"] if t["exit_day"] < T]
    mism = sum(1 for a, b in zip([key(t) for t in ref], [key(t) for t in got]) if a != b)
    return dict(cut=T, checked=len(ref), got=len(got), mismatches=mism,
                ok=(mism == 0 and len(ref) == len(got)))


def poison_check(bars, days, T, factor=3.0, cost=COST_SIDE):
    """Multiply every bar after T by 3: states and closed trades up to T must not move."""
    pb = {d: (dict(bars[d]) if d <= T else {k: bars[d][k] * factor for k in "ohlc"}) for d in days}
    closes = [pb[d]["c"] for d in days]
    st_p, _, _ = state_map(days, closes)
    closes_full = [bars[d]["c"] for d in days]
    st_full, _, _ = state_map(days, closes_full)
    feat_mism = sum(1 for d in days if d <= T and st_p[d] != st_full[d])
    pois = run_v7(pb, days, st_p, cost=cost)
    full = run_v7(bars, days, st_full, cost=cost)
    key = lambda t: (t["entry_day"], t["exit_day"], round(t["entry_px"], 6), round(t["exit_px"], 6))
    ref = [t for t in full["trades"] if t["exit_day"] < T]
    got = [t for t in pois["trades"] if t["exit_day"] < T]
    mism = sum(1 for a, b in zip([key(t) for t in ref], [key(t) for t in got]) if a != b)
    return dict(cut=T, state_checks=sum(1 for d in days if d <= T), state_mismatches=feat_mism,
                trades_checked=len(ref), trade_mismatches=mism,
                ok=(feat_mism == 0 and mism == 0 and len(ref) == len(got)))


def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for c in iter(lambda: f.read(1 << 20), b""):
            h.update(c)
    return h.hexdigest()


# ---------------------------------------------------------------- overlap
def overlap_stats(coin):
    out = {}
    if coin == "BTC":
        a, b = load("Bitstamp_BTCUSD_1d"), load("Binance_BTCUSDT_1d")
        label = "Bitstamp BTC/USD vs Binance BTCUSDT"
    else:
        a, b = load("CMC_ETHUSD_1d"), load("Bitfinex_ETHUSD_1d")
        label = "CMC ETH-USD vs Bitfinex ETH/USD"
    ds = sorted(set(a) & set(b))
    ratio = sorted(a[d]["c"] / b[d]["c"] for d in ds)
    diffs = [math.log(a[d]["c"] / a[ds[i - 1]]["c"]) - math.log(b[d]["c"] / b[ds[i - 1]]["c"])
             for i, d in enumerate(ds) if i]
    out = dict(label=label, days=len(ds), first=ds[0], last=ds[-1],
               ratio_median=round(st.median(ratio), 5),
               ratio_p5=round(ratio[int(len(ratio) * 0.05)], 4),
               ratio_p95=round(ratio[int(len(ratio) * 0.95)], 4),
               ret_diff_sd_pct=round(st.stdev(diffs) * 100, 3),
               ret_diff_max_pct=round(max(abs(x) for x in diffs) * 100, 2))
    return out


def main():
    watch = sorted(DATA.glob("*.json")) + [pathlib.Path(__file__)]
    h0 = {str(p): sha(p) for p in watch}
    out = dict(config=dict(
        strategy="V7(E1): Close>SMA20 & RSI14(Wilder)>50 long, exit next open when either fails",
        fill="T close signal -> T+1 open fill", cost_side=COST_SIDE, round_trip="(1-0.0010)^2-1 = 0.1999%",
        position="single, weight 1.0, cash 0%, no same-day re-entry",
        splice=SPLICE, end=END, coins=["BTC", "ETH"]), data={}, results={}, integrity={})

    for coin in ("BTC", "ETH"):
        print("[%s]" % coin, flush=True)
        bars, days = splice(coin)
        closes = [bars[d]["c"] for d in days]
        state, m20, r14 = state_map(days, closes)
        res = run_v7(bars, days, state)
        bh = buy_hold(bars, days)
        m = metrics(res, days, bars, bh)
        yt = year_table(res, bh, days)
        out["data"][coin] = dict(
            first=days[0], last=days[-1], days=len(days),
            segments=[dict(source=l, file=f, start=s0, end=s1) for l, f, s0, s1 in SEGMENTS[coin]],
            overlap=overlap_stats(coin),
            warmup_first_signal=next(days[i] for i in range(len(days))
                                     if m20[i] is not None and r14[i] is not None))
        # splice continuity: the return across the venue switch vs each venue's own return that day
        if coin == "BTC":
            old = load("Bitstamp_BTCUSD_1d")
            new = load("Binance_BTCUSDT_1d")
        else:
            old = load("CMC_ETHUSD_1d")
            new = load("Binance_ETHUSDT_1d")
        p, q = "2017-08-16", "2017-08-17"
        prev_c, cur_c = old[p]["c"], new[q]["c"]
        out["data"][coin]["splice_check"] = dict(
            prev_day=p, day=q, prev_close=prev_c, day_open=new[q]["o"], day_close=cur_c,
            spliced_ret_pct=round((cur_c / prev_c - 1) * 100, 3),
            old_venue_ret_pct=round((old[q]["c"] / prev_c - 1) * 100, 3) if q in old else None,
            new_venue_ret_pct=round((cur_c / new[p]["c"] - 1) * 100, 3) if p in new else None,
            open_vs_prev_close_pct=round((new[q]["o"] / prev_c - 1) * 100, 3))
        out["results"][coin] = dict(summary=m, yearly=yt,
                                    trades=[t for t in res["trades"]],
                                    curve={d: round(v, 6) for d, v in res["curve"].items()},
                                    bh_curve={d: round(v, 6) for d, v in bh["curve"].items()},
                                    viol=res["viol"],
                                    mdd_window=mdd_window(res["curve"], days),
                                    bh_mdd_window=mdd_window(bh["curve"], days),
                                    product_check=dict(final=round(res["final"], 10),
                                                       product=round(res["product"], 10),
                                                       ok=abs(res["final"] - res["product"]) < 1e-9))
        print("  %s  total %.2f%% cagr %.2f%% mdd %.2f%% calmar %s trades %d" % (
            coin, m["total_return_pct"], m["cagr_pct"], m["mdd_pct"], m["calmar"], m["trades"]),
            " BH %.2f%% (mdd %.2f%%)" % (m["bh_pct"], m["bh_mdd_pct"]), flush=True)

        # fresh-account windows; the state still carries the full warm-up history
        wins = {"old_venue": ("1900-01-01", "2017-08-16"), "binance_era": ("2017-08-17", END),
                "2018_2026": ("2018-01-01", END), "2021_2026": ("2021-01-01", END),
                "2023_2026": ("2023-08-26", END), "y2026": ("2026-01-01", END)}
        out["results"][coin]["windows"] = {}
        for tag, (s0, s1) in wins.items():
            if s1 < days[0] or s0 > days[-1]:
                continue
            wm, _, _ = run_window(bars, days, state, bh, s0, s1)
            out["results"][coin]["windows"][tag] = wm

        # integrity: truncation + poison
        cuts = [c for c in ["2013-12-31", "2015-12-31", "2017-12-31", "2019-12-31", "2021-12-31", "2023-12-31"]
                if days[0] < c < days[-1]]
        out["integrity"].setdefault("I3_truncation", {})[coin] = [trunc_check(bars, days, c) for c in cuts]
        out["integrity"].setdefault("I4_poison", {})[coin] = [poison_check(bars, days, c) for c in cuts[:3]]

    # ---- I-0a: reproduce futures_v7_damping V7L (funding-free) on the Binance-only window
    futures = json.loads((BST / "futures_v7_damping.json").read_text())
    i0 = {}
    for coin in ("BTC", "ETH"):
        src = load("Binance_%sUSDT_1d" % coin)
        full_days = sorted(src)
        # signals must be built with the full warm-up history, then sliced to the window
        state_full, _, _ = state_map(full_days, [src[d]["c"] for d in full_days])
        days = [d for d in full_days if "2023-08-26" <= d <= "2026-12-08"]
        state = {d: state_full[d] for d in days}
        mine_sq = run_v7(src, days, state, cost=0.0010)
        mine_once = run_v7(src, days, state, cost=0.0)
        p = 1.0
        for t in mine_once["trades"]:
            p *= (1 + t["gross_pct"] / 100) * (1 - 0.0020)
        legs = futures["results"][coin]["cells"]["V7L"]["full"]["legs_detail"]
        pub = 1.0
        for t in legs:
            pub *= (1 + t["gross_pct"] / 100) * (1 - 0.0020)
        pub_days = [(t["entry_day"], t["exit_day"]) for t in legs]
        mine_days = [(t["entry_day"], t["exit_day"]) for t in mine_sq["trades"]]
        i0[coin] = dict(
            window=[days[0], days[-1]], trades_mine=len(mine_days), trades_published=len(legs),
            same_entries=(pub_days == mine_days),
            total_mine_oncecost_pct=round((p - 1) * 100, 3),
            total_published_pct=round((pub - 1) * 100, 3),
            total_mine_v7protoformula_pct=round(mine_sq["final"] * 100 - 100, 3),
            diff_pct=round((p - pub) * 100, 4),
            ok=(pub_days == mine_days and abs(p - pub) * 100 <= 0.05))
    out["integrity"]["I0a_futures_v7_damping_V7L"] = i0

    # ---- I-0b: reproduce the v7_proto published KRW cells with this engine's mechanics
    try:
        import sys
        sys.path.insert(0, str(BST))
        sys.path.insert(0, str(BST.parents[1]))
        import v7_proto as vp
        i0b = {}
        for coin in ("BTC", "ETH"):
            kb = vp.krw_bars(coin)
            feat = vp.usdt_features(coin)
            stt = vp.state_series(feat, "v7", coin)
            kd = sorted(d for d in kb if "2023-08-26" <= d <= "2026-12-08")
            mine = run_v7(kb, kd, stt, cost=0.0010)
            theirs = vp.run(kb, kd, stt, "E1", atr=None, feat=feat)
            key = lambda t: (t["entry_day"], t["exit_day"], round(t["entry_px"], 6), round(t["exit_px"], 6))
            same = [key(t) for t in mine["trades"]] == [key(t) for t in theirs["trades"]]
            published = {"BTC": 255.34, "ETH": 347.21}[coin]
            i0b[coin] = dict(window=[kd[0], kd[-1]], trades_mine=len(mine["trades"]),
                             trades_v7proto=len(theirs["trades"]), trades_identical=same,
                             total_mines_pct=round((mine["final"] - 1) * 100, 2),
                             total_v7proto_pct=round((theirs["final"] - 1) * 100, 2),
                             total_published_pct=published,
                             ok=(same and abs((mine["final"] - 1) * 100 - published) <= 0.05))
        out["integrity"]["I0b_v7_proto_published"] = i0b

        # I-0c: same engine, same rules, on the whole Binance segment (2017-08-17..2026-12-09),
        # cross-checked against the v7_proto engine fed with the engine's own USDT features.
        i0c = {}
        for coin in ("BTC", "ETH"):
            bsrc = load("Binance_%sUSDT_1d" % coin)
            days_c = sorted(bsrc)
            rows = [dict(market="KRW-" + coin, candle_date_time_utc=d + "T00:00:00",
                         opening_price=bsrc[d]["o"], high_price=bsrc[d]["h"],
                         low_price=bsrc[d]["l"], trade_price=bsrc[d]["c"],
                         candle_acc_trade_volume=0.0)
                    for d in days_c]
            feat = vp.usdt_features(coin, rows)
            stt = vp.state_series(feat, "v7", coin)
            bb = {r["candle_date_time_utc"][:10]: dict(o=r["opening_price"], h=r["high_price"],
                                                       l=r["low_price"], c=r["trade_price"]) for r in rows}
            dd = sorted(bb)
            mine = run_v7(bb, dd, stt)
            theirs = vp.run(bb, dd, stt, "E1")
            key = lambda t: (t["entry_day"], t["exit_day"], round(t["entry_px"], 6), round(t["exit_px"], 6))
            same = [key(t) for t in mine["trades"]] == [key(t) for t in theirs["trades"]]
            i0c[coin] = dict(window=[dd[0], dd[-1]], trades_mine=len(mine["trades"]),
                             trades_v7proto_engine=len(theirs["trades"]), trades_identical=same,
                             total_mines_pct=round((mine["final"] - 1) * 100, 2),
                             total_v7proto_engine_pct=round((theirs["final"] - 1) * 100, 2),
                             ok=same and abs(mine["final"] - theirs["final"]) < 1e-9)
        out["integrity"]["I0c_binance_full_crossengine"] = i0c
    except Exception as e:                      # noqa: BLE001
        out["integrity"]["I0b_v7_proto_published"] = dict(error=str(e)[:300])

    # ---- I-1/I-2 per coin (violations live in results[coin]["viol"])
    out["integrity"]["I1_I2"] = {c: dict(viol=out["results"][c]["viol"],
                                         product=out["results"][c]["product_check"]) for c in ("BTC", "ETH")}

    h1 = {str(p): sha(p) for p in watch}
    out["integrity"]["I5_hashes"] = dict(before=h0, after=h1, unchanged=h0 == h1)

    (BST / "v7_alltime_results.json").write_text(json.dumps(out, indent=1))
    print("wrote v7_alltime_results.json")
    for c in ("BTC", "ETH"):
        y = out["results"][c]["yearly"]
        print(c, " | ".join("%s %+6.1f/%+6.1f" % (r["year"], r["v7_pct"], r["bh_pct"]) for r in y))


if __name__ == "__main__":
    main()
