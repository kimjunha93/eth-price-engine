"""V7(E1) regime-conditional exit-confirmation delay (SMA200 gate) on the full-history stack.

Pre-registration: work/backtest-sim/v7_regime_delay_prereg.md (frozen before this run).

Entry is identical to V7 for every variant:
    flat & Close_{i-1}>SMA20_{i-1} & RSI14_{i-1}>50  ->  buy at Open_i

Exit condition per day:  c_i = (Close_i < SMA20_i) or (RSI14_i < 50),  streak k_i = k_{i-1}+1 if c_i else 0
Regime per day:          A_i = Close_i > SMA200_i   (False while SMA200 is not computable)

    D1   exit when c_i has held 1 close                         (== published V7)
    R2   exit when c_i has held 2 closes if A_i, else 1 close    (SMA200 above -> 2-day confirm)
    R3   exit when c_i has held 3 closes if A_i, else 1 close    (SMA200 above -> 3-day confirm)

State-transition boundary (frozen): the regime of the decision day T is decided by T's close.
If the close drops below SMA200 today, today exits immediately even when yesterday already carried
a 1-day exit streak; the counter itself only counts consecutive c days and ignores the regime.

Fill: T close signal -> T+1 open fill, single all-in position, no same-day re-entry,
round-trip cost (1-0.0010)^2-1 = 0.1999%.

Run: python3 v7_regime_delay.py  ->  v7_regime_delay_results.json
"""
import hashlib
import json
import math
import pathlib
import statistics as st

import alltime_backtest as A

BST = pathlib.Path(__file__).parent
DATA = BST / "data" / "alltime"
COST = A.COST_SIDE
END = A.END
VARIANTS = ["D1", "R2", "R3"]
JUDGE_WINDOWS = ["primary_2018_2026", "full_history", "recent_2023_2026"]
WINDOWS = {
    "primary_2018_2026": ("2018-01-01", END),
    "recent_2023_2026": ("2023-08-26", END),
    "y2026": ("2026-01-01", END),
    "w2021_2026": ("2021-01-01", END),
    "binance_era": ("2017-08-17", END),
    "old_venue": ("1900-01-01", "2017-08-16"),
}
CRASH_YEARS = ["2014", "2018", "2022", "2026"]
BULL_BH_THRESHOLD = 50.0
SMA200_N = 200


# ------------------------------------------------------------------ signals
def indicator_arrays(days, bars):
    closes = [bars[d]["c"] for d in days]
    state, m20, r14 = A.state_map(days, closes)
    m200 = A.sma(closes, SMA200_N)
    above = {d: bool(m200[i] is not None and closes[i] > m200[i]) for i, d in enumerate(days)}
    return closes, state, m20, r14, above


def exit_flags(days, closes, m20, r14):
    """Per-day boolean building blocks of the exit condition (close-based only)."""
    below, rlow50 = {}, {}
    for i, d in enumerate(days):
        m, r = m20[i], r14[i]
        if m is None or r is None:
            below[d], rlow50[d] = False, False
        else:
            below[d] = closes[i] < m
            rlow50[d] = r < 50.0
    return below, rlow50


def streaks(days, below, rlow50):
    """k[d] = number of consecutive closes (ending at d) that satisfied the exit condition."""
    out, run = {}, 0
    for d in days:
        run = run + 1 if (below[d] or rlow50[d]) else 0
        out[d] = run
    return out


def exit_ready(days, below, rlow50, above, variant):
    """ready[d] = True when the exit is confirmed at that day's close (fill next open)."""
    k = streaks(days, below, rlow50)
    ready = {}
    for d in days:
        c = below[d] or rlow50[d]
        if not c:
            ready[d] = False
            continue
        if variant == "D1":
            v = True
        elif variant == "R2":
            v = (k[d] >= 2) if above[d] else True
        elif variant == "R3":
            v = (k[d] >= 3) if above[d] else True
        else:
            raise ValueError(variant)
        ready[d] = bool(v)
    return ready


# ------------------------------------------------------------------- engine
def run_variant(bars, days, state, ready, cost=COST):
    eq, peak, mdd = 1.0, 1.0, 0.0
    curve, trades, held_days = {}, [], []
    pos, exit_day = None, None
    n = len(days)
    viol = dict(same_day_reentry=0, entry_exit_same_day=0, entry_not_after_signal=0,
                entry_px_mismatch=0, cost_formula=0, exit_px_mismatch=0, future_state=0)
    product = 1.0

    def close_pos(px, reason, j, d, fill_is_open):
        nonlocal eq, pos, exit_day, product
        gross = px / pos["entry_px"] - 1.0
        net = (1.0 + gross) * (1.0 - cost) ** 2 - 1.0
        eq *= (1.0 + net)
        product *= (1.0 + net)
        if pos["entry_day"] == d:
            viol["entry_exit_same_day"] += 1
        if fill_is_open and px != bars[d]["o"]:
            viol["exit_px_mismatch"] += 1
        trades.append(dict(signal_day=pos["signal_day"], entry_day=pos["entry_day"], exit_day=d,
                           entry_px=pos["entry_px"], exit_px=px, reason=reason,
                           held=j - pos["entry_index"], gross_pct=round(gross * 100, 4),
                           ret_pct=round(net * 100, 4)))
        pos, exit_day = None, d

    for j, d in enumerate(days):
        b = bars[d]
        prev = days[j - 1] if j > 0 else None
        was_long = pos is not None

        if pos is not None:
            raw, reason, is_open = None, None, False
            if prev is not None and ready.get(prev, False):
                raw, reason, is_open = b["o"], "trend", True
            elif j == n - 1:
                raw, reason = b["c"], "period_end"
            if raw is not None:
                close_pos(raw, reason, j, d, is_open)

        if was_long:
            held_days.append(d)
        mark = eq * (b["c"] / pos["entry_px"]) if pos is not None else eq
        curve[d] = mark
        peak = max(peak, mark)
        mdd = max(mdd, 1.0 - mark / peak)

        if pos is None and prev is not None and j < n - 1 and exit_day != d:
            if state.get(prev, False):
                pos = dict(signal_day=prev, entry_day=d, entry_index=j, entry_px=b["o"])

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


def build(coin):
    bars, days = A.splice(coin)
    closes, state, m20, r14, above = indicator_arrays(days, bars)
    below, r50 = exit_flags(days, closes, m20, r14)
    k = streaks(days, below, r50)
    ready = {v: exit_ready(days, below, r50, above, v) for v in VARIANTS}
    return dict(bars=bars, days=days, closes=closes, state=state, m20=m20, r14=r14, above=above,
                below=below, r50=r50, streak=k, ready=ready)


def annotate(D, trades):
    """Attach exit-side context to each trade: regime & exit streak at the decision close."""
    idx = {d: i for i, d in enumerate(D["days"])}
    out = []
    for t in trades:
        t = dict(t)
        j = idx[t["exit_day"]]
        sig = D["days"][j - 1] if j > 0 else None
        if t["reason"] == "trend" and sig is not None:
            t["exit_signal_day"] = sig
            t["exit_regime"] = "SMA200_위" if D["above"][sig] else "SMA200_아래"
            t["exit_streak"] = D["streak"][sig]
            # did the exit condition clear the next day (delay would have cancelled the exit)?
            nxt = D["days"][j + 1] if j + 1 < len(D["days"]) else None
            t["exit_cleared_next"] = (None if nxt is None
                                      else not (D["below"][nxt] or D["r50"][nxt]))
            # shadow: one more day held, then exit at that day's open
            t["shadow_1d_pct"] = (None if nxt is None
                                  else round((D["bars"][nxt]["o"] / t["exit_px"] - 1.0) * 100, 4))
        else:
            t["exit_signal_day"] = None
            t["exit_regime"] = "기간말"
            t["exit_streak"] = None
            t["exit_cleared_next"] = None
            t["shadow_1d_pct"] = None
        out.append(t)
    return out


def run_all(D, variant, cost=COST):
    return run_variant(D["bars"], D["days"], D["state"], D["ready"][variant], cost=cost)


def window_run(D, variant, s0, s1, cost=COST):
    days = [d for d in D["days"] if s0 <= d <= s1]
    stt = {d: D["state"][d] for d in days}
    rd = {d: D["ready"][variant][d] for d in days}
    r = run_variant(D["bars"], days, stt, rd, cost=cost)
    if not days:
        return None, r, None
    b = A.buy_hold(D["bars"], days, cost=cost)
    return A.metrics(r, days, D["bars"], b), r, b


# --------------------------------------------------------------- diagnostics
def regime_stats(D, days, s0=None, s1=None):
    ds = [d for d in days if (s0 is None or d >= s0) and (s1 is None or d <= s1)]
    m200_ok = [d for d in ds if D["m20"] is not None]
    above = [d for d in ds if D["above"][d]]
    trans = sum(1 for a, b in zip(ds, ds[1:]) if D["above"][a] != D["above"][b])
    return dict(days=len(ds), days_above_sma200=len(above),
                above_share_pct=round(100 * len(above) / max(1, len(ds)), 1),
                regime_switches=trans)


def exit_anatomy(D, trades):
    """D1 exits split by regime: counts, returns, exit-streak mix, re-entry tax where it lives."""
    idx = {d: i for i, d in enumerate(D["days"])}
    buckets = {}
    for t in trades:
        g = t.get("exit_regime", "기간말")
        buckets.setdefault(g, []).append(t)
    out = {}
    for g, ts in buckets.items():
        rs = [t["ret_pct"] for t in ts]
        stk = {}
        for t in ts:
            key = ("-" if t.get("exit_streak") is None
                   else ("1일" if t["exit_streak"] == 1 else ("2일" if t["exit_streak"] == 2 else "3일+")))
            stk[key] = stk.get(key, 0) + 1
        out[g] = dict(n=len(ts), avg_ret_pct=round(st.mean(rs), 2) if rs else None,
                      win_rate_pct=round(100 * sum(1 for x in rs if x > 0) / len(rs), 1) if rs else None,
                      sum_ret_pct=round(sum(rs), 1),
                      streak_mix=stk)
    # re-entry gap (exit price -> next entry open on the very next day) by regime
    gaps = {}
    for a, b in zip(trades, trades[1:]):
        if idx[b["entry_day"]] != idx[a["exit_day"]] + 1:
            continue
        g = a.get("exit_regime", "기간말")
        gaps.setdefault(g, []).append((b["entry_px"] / a["exit_px"] - 1.0) * 100)
    gap_out = {}
    for g, gs in gaps.items():
        gap_out[g] = dict(n=len(gs), mean_pct=round(st.mean(gs), 2),
                          sum_pct=round(sum(gs), 1),
                          share_reentered_higher_pct=round(100 * sum(1 for x in gs if x > 0) / len(gs), 1))
    # shadow of a 1-day delay, only for D1 exits where R2/R3 actually delays (signal-day above SMA200)
    sh = [t["shadow_1d_pct"] for t in trades
          if t.get("exit_regime") == "SMA200_위" and t.get("shadow_1d_pct") is not None]
    clear = [t for t in trades if t.get("exit_regime") == "SMA200_위" and t.get("exit_cleared_next") is not None]
    s_sorted = sorted(sh)
    shadow = dict(n=len(s_sorted),
                  avg_pct=round(st.mean(s_sorted), 2) if s_sorted else None,
                  median_pct=round(st.median(s_sorted), 2) if s_sorted else None,
                  p10_pct=round(s_sorted[int(len(s_sorted) * 0.10)], 2) if s_sorted else None,
                  p25_pct=round(s_sorted[int(len(s_sorted) * 0.25)], 2) if s_sorted else None,
                  p75_pct=round(s_sorted[int(len(s_sorted) * 0.75)], 2) if s_sorted else None,
                  p90_pct=round(s_sorted[int(len(s_sorted) * 0.90)], 2) if s_sorted else None,
                  worst_pct=round(s_sorted[0], 2) if s_sorted else None,
                  best_pct=round(s_sorted[-1], 2) if s_sorted else None,
                  share_positive_pct=round(100 * sum(1 for x in s_sorted if x > 0) / len(s_sorted), 1) if s_sorted else None,
                  share_worse_than_m5pct=round(100 * sum(1 for x in s_sorted if x < -5) / len(s_sorted), 1) if s_sorted else None,
                  sum_pct=round(sum(s_sorted), 1) if s_sorted else None,
                  delay_applicable_exits=len(clear),
                  cleared_next_share_pct=round(100 * sum(1 for t in clear if t["exit_cleared_next"]) / len(clear), 1) if clear else None)
    return dict(by_regime=out, reentry_gap=gap_out, shadow_1d_when_delayed=shadow)


def curve_diff(base, other, days):
    """Share of days the variant curve sits above/below the D1 curve, and the end-point gap."""
    up = down = 0
    mx_up, mx_dn = 0.0, 0.0
    for d in days:
        r = other["curve"][d] / base["curve"][d]
        if r > 1 + 1e-12:
            up += 1
        elif r < 1 - 1e-12:
            down += 1
        mx_up = max(mx_up, r - 1)
        mx_dn = min(mx_dn, r - 1)
    return dict(share_days_above_pct=round(100 * up / max(1, up + down), 1),
                max_lead_pct=round(mx_up * 100, 2), max_lag_pct=round(mx_dn * 100, 2))


def agg_year(yearly, mode):
    rows = {r["year"]: r for r in yearly}
    if mode == "bull":
        ys = [r for r in yearly if r["bh_pct"] is not None and r["bh_pct"] >= BULL_BH_THRESHOLD]
    else:
        ys = [rows[y] for y in CRASH_YEARS if y in rows]
    if not ys:
        return None
    if mode == "bull":
        g = 1.0
        for r in ys:
            g *= (1 + r["v7_pct"] / 100.0)
        return dict(years=[r["year"] for r in ys], value=round((g ** (1 / len(ys)) - 1) * 100, 2),
                    bh_value=round((math.prod(1 + r["bh_pct"] / 100 for r in ys) ** (1 / len(ys)) - 1) * 100, 2))
    return dict(years=[r["year"] for r in ys], value=round(st.mean([r["v7_pct"] for r in ys]), 2),
                bh_value=round(st.mean([r["bh_pct"] for r in ys]), 2))


# --------------------------------------------------------------- integrity
def trunc_check(D, variant, T, cost=COST):
    days = [d for d in D["days"] if d <= T]
    bars = {d: D["bars"][d] for d in days}
    closes, _, m20, r14, above = indicator_arrays(days, bars)
    below, r50 = exit_flags(days, closes, m20, r14)
    rd = exit_ready(days, below, r50, above, variant)
    st_sub, _, _ = A.state_map(days, closes)
    sub = run_variant(bars, days, st_sub, rd, cost=cost)
    full = run_all(D, variant, cost=cost)
    key = lambda t: (t["entry_day"], t["exit_day"], round(t["entry_px"], 6), round(t["exit_px"], 6))
    ref = [t for t in full["trades"] if t["exit_day"] < T]
    got = [t for t in sub["trades"] if t["exit_day"] < T]
    mism = sum(1 for a, b in zip([key(t) for t in ref], [key(t) for t in got]) if a != b)
    # regime flag on the truncated rebuild must equal the full-history one up to T
    flag_mism = sum(1 for d in days if rd[d] != D["ready"][variant][d])
    reg_mism = sum(1 for d in days if above[d] != D["above"][d])
    return dict(cut=T, checked=len(ref), got=len(got), mismatches=mism,
                exitflag_mismatches=flag_mism, regime_mismatches=reg_mism,
                ok=(mism == 0 and len(ref) == len(got) and flag_mism == 0))


def poison_check(D, variant, T, factor=3.0, cost=COST):
    days = D["days"]
    pb = {d: (dict(D["bars"][d]) if d <= T else {k: D["bars"][d][k] * factor for k in "ohlc"})
          for d in days}
    closes = [pb[d]["c"] for d in days]
    _, st_p, m20, r14, above = indicator_arrays(days, pb)
    below, r50 = exit_flags(days, closes, m20, r14)
    rd = exit_ready(days, below, r50, above, variant)
    flag_mism = sum(1 for d in days if d <= T and rd[d] != D["ready"][variant][d])
    st_mism = sum(1 for d in days if d <= T and st_p[d] != D["state"][d])
    reg_mism = sum(1 for d in days if d <= T and above[d] != D["above"][d])
    pois = run_variant(pb, days, st_p, rd, cost=cost)
    full = run_all(D, variant, cost=cost)
    key = lambda t: (t["entry_day"], t["exit_day"], round(t["entry_px"], 6), round(t["exit_px"], 6))
    ref = [t for t in full["trades"] if t["exit_day"] < T]
    got = [t for t in pois["trades"] if t["exit_day"] < T]
    mism = sum(1 for a, b in zip([key(t) for t in ref], [key(t) for t in got]) if a != b)
    return dict(cut=T, state_mismatches=st_mism, exitflag_mismatches=flag_mism,
                regime_mismatches=reg_mism, trades_checked=len(ref), trade_mismatches=mism,
                ok=(st_mism == 0 and flag_mism == 0 and reg_mism == 0 and mism == 0
                    and len(ref) == len(got)))


def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for c in iter(lambda: f.read(1 << 20), b""):
            h.update(c)
    return h.hexdigest()


def main():
    watch = sorted(DATA.glob("*.json")) + [pathlib.Path(__file__)]
    h0 = {str(p): sha(p) for p in watch}
    published = json.loads((BST / "v7_alltime_results.json").read_text())

    out = dict(config=dict(
        strategy="V7 entry (Close>SMA20 & RSI14>50) with regime-conditional exit-confirmation delay",
        variants=dict(D1="1 close always (== published V7)",
                      R2="2 consecutive closes while Close>SMA200, else 1",
                      R3="3 consecutive closes while Close>SMA200, else 1"),
        regime="Close > SMA200 (same-day close); False while SMA200 not computable",
        state_transition="decision day's own close decides the regime; drop below SMA200 exits immediately",
        cost_side=COST, round_trip="(1-0.0010)^2-1 = 0.1999%",
        fill="T close signal -> T+1 open fill", position="single, all-in, cash 0%, no same-day re-entry",
        windows=WINDOWS, judge_windows=JUDGE_WINDOWS, crash_years=CRASH_YEARS,
        bull_bh_threshold=BULL_BH_THRESHOLD, mdd_tolerance_pct=0.0,
        prereg="v7_regime_delay_prereg.md"), data={}, results={}, diag={}, integrity={}, verdict={})

    Ds = {}
    for coin in ("BTC", "ETH"):
        print("[%s]" % coin, flush=True)
        D = build(coin)
        Ds[coin] = D
        days = D["days"]
        out["data"][coin] = dict(first=days[0], last=days[-1], days=len(days))
        out["results"][coin] = {}
        d1 = run_all(D, "D1")
        primary_curves = {}
        out["diag"][coin] = dict(
            full_history=regime_stats(D, days),
            primary=regime_stats(D, days, "2018-01-01", END),
            recent=regime_stats(D, days, "2023-08-26", END),
            d1_exit_anatomy=exit_anatomy(D, annotate(D, d1["trades"])))
        out["diag"][coin]["d1_exit_anatomy"]["by_variant"] = {}
        for v in VARIANTS:
            r = run_all(D, v)
            bh = A.buy_hold(D["bars"], days)
            m = A.metrics(r, days, D["bars"], bh)
            yt = A.year_table(r, bh, days)
            cell = dict(full=m, yearly=yt, windows={},
                        trades=annotate(D, r["trades"]), viol=r["viol"],
                        curve={d: round(x, 6) for d, x in r["curve"].items()},
                        product_check=dict(final=round(r["final"], 10), product=round(r["product"], 10),
                                           ok=abs(r["final"] - r["product"]) < 1e-9))
            for tag, (s0, s1) in WINDOWS.items():
                if s1 < days[0] or s0 > days[-1]:
                    continue
                wm, wr, _ = window_run(D, v, s0, s1)
                if tag in ("primary_2018_2026",):
                    wm["curve"] = {d: round(x, 6) for d, x in wr["curve"].items()}
                    primary_curves[v] = wr
                cell["windows"][tag] = wm
            cell["bull"] = agg_year(yt, "bull")
            cell["crash"] = agg_year(yt, "crash")
            cell["full"]["curve_diff_vs_D1"] = None
            out["results"][coin][v] = cell
            if v != "D1":
                cell["full"]["curve_diff_vs_D1"] = curve_diff(d1, r, days)
                wd = [d for d in days if "2018-01-01" <= d <= END]
                cell["windows"]["primary_2018_2026"]["curve_diff_vs_D1"] = curve_diff(
                    primary_curves["D1"], primary_curves[v], wd)
            w = cell["windows"]["primary_2018_2026"]
            print("  %-3s full %.1f%% mdd %.2f%% calmar %s | 2018+ %.1f%% mdd %.2f%% calmar %s "
                  "| 2023+ %.1f%% mdd %.2f%% calmar %s | trades %d | bull %s | crash %s" % (
                      v, m["total_return_pct"], m["mdd_pct"], m["calmar"],
                      w["total_return_pct"], w["mdd_pct"], w["calmar"],
                      cell["windows"]["recent_2023_2026"]["total_return_pct"],
                      cell["windows"]["recent_2023_2026"]["mdd_pct"],
                      cell["windows"]["recent_2023_2026"]["calmar"],
                      m["trades"], cell["bull"]["value"], cell["crash"]["value"]), flush=True)

            # per-variant exit anatomy (regime split of its own exits)
            out["diag"][coin]["d1_exit_anatomy"]["by_variant"][v] = exit_anatomy(D, cell["trades"])

        # ---- judgement per window (pre-registered: Calmar up AND MDD not worse, both coins)
        base_full = out["results"][coin]["D1"]["full"]
        for v in ("R2", "R3"):
            out["verdict"].setdefault(v, {})[coin] = {}
            for tag in JUDGE_WINDOWS:
                if tag == "full_history":
                    a, b = base_full, out["results"][coin][v]["full"]
                else:
                    a = out["results"][coin]["D1"]["windows"][tag]
                    b = out["results"][coin][v]["windows"][tag]
                calmar_up = b["calmar"] > a["calmar"]
                mdd_ok = b["mdd_pct"] <= a["mdd_pct"] + 1e-9
                out["verdict"][v][coin][tag] = dict(
                    calmar_d1=a["calmar"], calmar_var=b["calmar"], calmar_up=calmar_up,
                    mdd_d1_pct=a["mdd_pct"], mdd_var_pct=b["mdd_pct"], mdd_ok=mdd_ok,
                    total_d1_pct=a["total_return_pct"], total_var_pct=b["total_return_pct"],
                    ok=(calmar_up and mdd_ok))

        # ---- integrity
        cuts = [c for c in ["2013-12-31", "2015-12-31", "2017-12-31", "2019-12-31", "2021-12-31", "2023-12-31"]
                if days[0] < c < days[-1]]
        out["integrity"].setdefault("I1_I2", {})[coin] = {
            v: dict(viol=out["results"][coin][v]["viol"], product=out["results"][coin][v]["product_check"])
            for v in VARIANTS}
        out["integrity"].setdefault("I3_truncation", {})[coin] = {
            v: [trunc_check(D, v, c) for c in cuts] for v in VARIANTS}
        out["integrity"].setdefault("I4_poison", {})[coin] = {
            v: [poison_check(D, v, c) for c in cuts[:3]] for v in VARIANTS}

        # ---- I-0: D1 must reproduce the published V7 exactly
        pub = published["results"][coin]
        key = lambda t: (t["entry_day"], t["exit_day"], round(t["entry_px"], 6), round(t["exit_px"], 6))
        mine = out["results"][coin]["D1"]
        trades_equal = [key(t) for t in mine["trades"]] == [key(t) for t in pub["trades"]]
        i0 = dict(trades_published=len(pub["trades"]), trades_mine=len(mine["trades"]),
                  trades_identical=trades_equal,
                  final_published=round(pub["summary"]["total_return_pct"], 2),
                  final_mine=mine["full"]["total_return_pct"],
                  final_diff_pct=round(mine["full"]["total_return_pct"] - pub["summary"]["total_return_pct"], 4),
                  windows={})
        for tag, ptag in (("primary_2018_2026", "2018_2026"), ("recent_2023_2026", "2023_2026"),
                          ("y2026", "y2026")):
            a, b = mine["windows"][tag], pub["windows"][ptag]
            same = all(abs(a[k] - b[k]) <= 1e-6 if isinstance(b[k], (int, float)) else a[k] == b[k]
                       for k in ("total_return_pct", "cagr_pct", "mdd_pct", "trades", "exposure_pct"))
            i0["windows"][ptag] = dict(mine=a["total_return_pct"], published=b["total_return_pct"],
                                      trades_mine=a["trades"], trades_published=b["trades"], ok=same)
        i0["ok"] = (trades_equal and abs(i0["final_diff_pct"]) <= 0.01
                    and all(v["ok"] for v in i0["windows"].values()))
        out["integrity"].setdefault("I0_D1_reproduction", {})[coin] = i0

    # ---- I-6 determinism: rebuild BTC and compare trade signatures
    D = build("BTC")
    sig = {v: [tuple(t[k] for k in ("entry_day", "exit_day", "entry_px", "exit_px", "ret_pct"))
               for t in run_all(D, v)["trades"]] for v in VARIANTS}
    sig2 = {v: [tuple(t[k] for k in ("entry_day", "exit_day", "entry_px", "exit_px", "ret_pct"))
                for t in run_all(D, v)["trades"]] for v in VARIANTS}
    out["integrity"]["I6_determinism"] = dict(BTC_trades_identical=(sig == sig2),
                                              counts={v: len(sig[v]) for v in VARIANTS})

    # ---- overall verdict (strict: every judge window, every coin, per variant)
    for v in ("R2", "R3"):
        cells = out["verdict"][v]
        passed = all(cells[c][t]["ok"] for c in cells for t in cells[c])
        fails = ["%s/%s(Calmar %s·MDD %s)" % (c, t, "↑" if cells[c][t]["calmar_up"] else "↓",
                                              "OK" if cells[c][t]["mdd_ok"] else "악화")
                 for c in cells for t in cells[c] if not cells[c][t]["ok"]]
        out["verdict"][v]["_overall"] = dict(passed=passed, fails=fails)

    h1 = {str(p): sha(p) for p in watch}
    out["integrity"]["I5_hashes"] = dict(before=h0, after=h1, unchanged=h0 == h1, files=sorted(h0))

    (BST / "v7_regime_delay_results.json").write_text(json.dumps(out, indent=1))
    print("wrote v7_regime_delay_results.json")
    for v in ("R2", "R3"):
        print(v, "PASS" if out["verdict"][v]["_overall"]["passed"] else "REJECT",
              out["verdict"][v]["_overall"]["fails"])


def run_all_window(D, variant, s0, s1, cost=COST):
    days = [d for d in D["days"] if s0 <= d <= s1]
    stt = {d: D["state"][d] for d in days}
    rd = {d: D["ready"][variant][d] for d in days}
    r = run_variant(D["bars"], days, stt, rd, cost=cost)
    return A.metrics(r, days, D["bars"], A.buy_hold(D["bars"], days, cost=cost)), r


if __name__ == "__main__":
    main()
