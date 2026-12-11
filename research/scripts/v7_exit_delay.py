"""V7(E1) exit-confirmation-delay test on the full-history stack.

Pre-registration: work/backtest-sim/v7_exit_delay_prereg.md (frozen before this run).

Variants (entry identical to V7; only the exit confirmation differs):
    D1       exit when c has held 1 close      (c = Close<SMA20 or RSI14<50)   == published V7
    D2       exit when c has held 2 consecutive closes
    D3       exit when c has held 3 consecutive closes
    S2       exit when Close<SMA20 held 2 consecutive closes, OR RSI14<45 on 1 close
    S2_pure  exit when Close<SMA20 held 2 consecutive closes (RSI unused)

Fill: T close signal -> T+1 open fill, single all-in position, no same-day re-entry,
round-trip cost (1-0.0010)^2-1 = 0.1999%.

Run: python3 v7_exit_delay.py  ->  v7_exit_delay_results.json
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
VARIANTS = ["D1", "D2", "D3", "S2", "S2_pure"]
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


# ------------------------------------------------------------------ signals
def indicator_arrays(days, bars):
    closes = [bars[d]["c"] for d in days]
    state, m20, r14 = A.state_map(days, closes)
    return closes, state, m20, r14


def exit_flags(days, closes, m20, r14):
    """Per-day boolean building blocks of the exit condition (close-based only)."""
    below, rlow50, rlow45 = {}, {}, {}
    for i, d in enumerate(days):
        m, r = m20[i], r14[i]
        if m is None or r is None:
            below[d], rlow50[d], rlow45[d] = False, False, False
        else:
            below[d] = closes[i] < m
            rlow50[d] = r < 50.0
            rlow45[d] = r < 45.0
    return below, rlow50, rlow45


def exit_ready(days, below, rlow50, rlow45, variant):
    """ready[d] = True when the exit is confirmed at that day's close (fill next open)."""
    ready = {}
    for i, d in enumerate(days):
        if variant == "D1":
            v = below[d] or rlow50[d]
        elif variant == "D2":
            v = i >= 1 and (below[d] or rlow50[d]) and (below[days[i - 1]] or rlow50[days[i - 1]])
        elif variant == "D3":
            v = i >= 2 and all((below[days[k]] or rlow50[days[k]]) for k in (i, i - 1, i - 2))
        elif variant == "S2":
            sma2 = i >= 1 and below[d] and below[days[i - 1]]
            v = sma2 or rlow45[d]
        elif variant == "S2_pure":
            v = i >= 1 and below[d] and below[days[i - 1]]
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
        s_prev = state.get(prev, False) if prev else False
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


def build(coin):
    bars, days = A.splice(coin)
    closes, state, m20, r14 = indicator_arrays(days, bars)
    below, r50, r45 = exit_flags(days, closes, m20, r14)
    ready = {v: exit_ready(days, below, r50, r45, v) for v in VARIANTS}
    return dict(bars=bars, days=days, closes=closes, state=state, m20=m20, r14=r14,
                below=below, r50=r50, r45=r45, ready=ready)


def run_all(D, variant, cost=COST):
    return run_variant(D["bars"], D["days"], D["state"], D["ready"][variant], cost=cost)


def window_run(D, variant, s0, s1, cost=COST):
    days = [d for d in D["days"] if s0 <= d <= s1]
    stt = {d: D["state"][d] for d in days}
    rd = {d: D["ready"][variant][d] for d in days}
    r = run_variant(D["bars"], days, stt, rd, cost=cost)
    b = A.buy_hold(D["bars"], days, cost=cost)
    return A.metrics(r, days, D["bars"], b), r, b


# --------------------------------------------------------------- diagnostics
def break_runlen(state, days):
    """runlen[d] = length of the consecutive 'state false' run that day d belongs to (0 if state true)."""
    out, run = {}, 0
    for d in days:
        run = 0 if state[d] else run + 1
        out[d] = run
    return out


def runlen_at_exit_signal(state, days, exit_signal_day):
    """How many consecutive days (starting at the exit signal day) the exit condition stayed true."""
    i = days.index(exit_signal_day)
    k = 0
    while i + k < len(days) and not state[days[i + k]]:
        k += 1
    return k


def diagnostics(bars, days, state, base, extra_days=2):
    """D1 trade anatomy: exit-break length buckets and the 2-day shadow continuation P&L."""
    idx = {d: i for i, d in enumerate(days)}
    buckets = {}
    shadow = []
    for t in base["trades"]:
        # the exit signal day is the close that confirmed the exit (prev of exit day)
        j = idx[t["exit_day"]]
        sig = days[j - 1] if j > 0 else None
        if sig is None:
            continue
        rl = runlen_at_exit_signal(state, days, sig)
        b = "1일" if rl == 1 else ("2일" if rl == 2 else "3일+")
        buckets.setdefault(b, []).append(t["ret_pct"])
        if t["reason"] == "trend":
            k = j + extra_days
            if k < len(days):
                shadow.append((bars[days[k]]["o"] / t["exit_px"] - 1.0) * 100)
            else:
                shadow.append((bars[days[-1]]["c"] / t["exit_px"] - 1.0) * 100)
    out = {}
    for b, rs in buckets.items():
        out[b] = dict(n=len(rs), avg_ret_pct=round(st.mean(rs), 2),
                      win_rate_pct=round(100 * sum(1 for x in rs if x > 0) / len(rs), 1),
                      total_ret_sum_pct=round(sum(rs), 1))
    # re-entry gap after a baseline exit: exit price -> next entry open (same day+1 only)
    gaps = {}
    for a, b2 in zip(base["trades"], base["trades"][1:]):
        ja, jb = idx[a["exit_day"]], idx[b2["entry_day"]]
        if jb != ja + 1:
            continue
        sig = days[ja - 1] if ja > 0 else None
        rl = runlen_at_exit_signal(state, days, sig) if sig else 0
        key = "1일" if rl == 1 else ("2일" if rl == 2 else "3일+")
        gaps.setdefault(key, []).append((b2["entry_px"] / a["exit_px"] - 1.0) * 100)
    gap_out = {}
    for b, gs in gaps.items():
        gap_out[b] = dict(n=len(gs), mean_gap_pct=round(st.mean(gs), 2),
                          sum_gap_pct=round(sum(gs), 1),
                          share_reentered_higher_pct=round(100 * sum(1 for x in gs if x > 0) / len(gs), 1),
                          mean_gap_when_higher_pct=round(st.mean([x for x in gs if x > 0]), 2)
                          if any(x > 0 for x in gs) else None)
    sh = sorted(shadow)
    diag = dict(exit_break_buckets=out, reentry_gap=gap_out, shadow_2day=dict(
        n=len(sh), avg_pct=round(st.mean(sh), 2) if sh else None,
        median_pct=round(st.median(sh), 2) if sh else None,
        p25_pct=round(sh[int(len(sh) * 0.25)], 2) if sh else None,
        p75_pct=round(sh[int(len(sh) * 0.75)], 2) if sh else None,
        worst_pct=round(sh[0], 2) if sh else None,
        best_pct=round(sh[-1], 2) if sh else None,
        share_positive_pct=round(100 * sum(1 for x in sh if x > 0) / len(sh), 1) if sh else None,
        share_worse_than_m5pct=round(100 * sum(1 for x in sh if x < -5) / len(sh), 1) if sh else None))
    return diag


def agg_year(yearly, mode, coin):
    """mode 'bull': geometric mean of variant/bh over years with bh_pct >= threshold.
    mode 'crash': arithmetic mean over the fixed crash years present."""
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
    closes = [bars[d]["c"] for d in days]
    _, st_sub, m20, r14 = indicator_arrays(days, bars)
    below, r50, r45 = exit_flags(days, closes, m20, r14)
    rd = exit_ready(days, below, r50, r45, variant)
    sub = run_variant(bars, days, st_sub, rd, cost=cost)
    full = run_all(D, variant, cost=cost)
    key = lambda t: (t["entry_day"], t["exit_day"], round(t["entry_px"], 6), round(t["exit_px"], 6))
    ref = [t for t in full["trades"] if t["exit_day"] < T]
    got = [t for t in sub["trades"] if t["exit_day"] < T]
    mism = sum(1 for a, b in zip([key(t) for t in ref], [key(t) for t in got]) if a != b)
    return dict(cut=T, checked=len(ref), got=len(got), mismatches=mism,
                ok=(mism == 0 and len(ref) == len(got)))


def poison_check(D, variant, T, factor=3.0, cost=COST):
    days = D["days"]
    pb = {d: (dict(D["bars"][d]) if d <= T else {k: D["bars"][d][k] * factor for k in "ohlc"})
          for d in days}
    closes = [pb[d]["c"] for d in days]
    _, st_p, m20, r14 = indicator_arrays(days, pb)
    below, r50, r45 = exit_flags(days, closes, m20, r14)
    rd = exit_ready(days, below, r50, r45, variant)
    rd_full = D["ready"][variant]
    flag_mism = sum(1 for d in days if d <= T and rd[d] != rd_full[d])
    st_mism = sum(1 for d in days if d <= T and st_p[d] != D["state"][d])
    pois = run_variant(pb, days, st_p, rd, cost=cost)
    full = run_all(D, variant, cost=cost)
    key = lambda t: (t["entry_day"], t["exit_day"], round(t["entry_px"], 6), round(t["exit_px"], 6))
    ref = [t for t in full["trades"] if t["exit_day"] < T]
    got = [t for t in pois["trades"] if t["exit_day"] < T]
    mism = sum(1 for a, b in zip([key(t) for t in ref], [key(t) for t in got]) if a != b)
    return dict(cut=T, state_mismatches=st_mism, exitflag_mismatches=flag_mism,
                trades_checked=len(ref), trade_mismatches=mism,
                ok=(st_mism == 0 and flag_mism == 0 and mism == 0 and len(ref) == len(got)))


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
        strategy="V7 entry (Close>SMA20 & RSI14>50) with exit-confirmation delay; D1 == published V7",
        variants={v: v for v in VARIANTS}, cost_side=COST, round_trip="(1-0.0010)^2-1 = 0.1999%",
        fill="T close signal -> T+1 open fill", position="single, all-in, cash 0%, no same-day re-entry",
        windows=WINDOWS, crash_years=CRASH_YEARS, bull_bh_threshold=BULL_BH_THRESHOLD,
        prereg="v7_exit_delay_prereg.md"), data={}, results={}, diag={}, integrity={})

    Ds = {}
    for coin in ("BTC", "ETH"):
        print("[%s]" % coin, flush=True)
        D = build(coin)
        Ds[coin] = D
        days = D["days"]
        out["data"][coin] = dict(first=days[0], last=days[-1], days=len(days))
        out["results"][coin] = {}
        out["diag"][coin] = diagnostics(D["bars"], days, D["state"], run_all(D, "D1"))
        for v in VARIANTS:
            r = run_all(D, v)
            bh = A.buy_hold(D["bars"], days)
            m = A.metrics(r, days, D["bars"], bh)
            yt = A.year_table(r, bh, days)
            cell = dict(full=m, yearly=yt,
                        windows={}, trades=r["trades"], viol=r["viol"],
                        curve={d: round(v, 6) for d, v in r["curve"].items()},
                        product_check=dict(final=round(r["final"], 10), product=round(r["product"], 10),
                                           ok=abs(r["final"] - r["product"]) < 1e-9))
            for tag, (s0, s1) in WINDOWS.items():
                if s1 < days[0] or s0 > days[-1]:
                    continue
                wm, wr, _ = window_run(D, v, s0, s1)
                if tag == "primary_2018_2026":
                    wm["curve"] = {d: round(x, 6) for d, x in wr["curve"].items()}
                    wm["held_days"] = [d for d in wr["curve"] if d in wr["held_days"]]
                cell["windows"][tag] = wm
            cell["bull"] = agg_year(yt, "bull", coin)
            cell["crash"] = agg_year(yt, "crash", coin)
            out["results"][coin][v] = cell
            w = cell["windows"].get("primary_2018_2026", {})
            print("  %-7s full %.1f%% mdd %.2f%% calmar %s | 2018+ %.1f%% mdd %.2f%% calmar %s "
                  "| 2023+ %.1f%% | bull %s | crash %s | trades %d" % (
                      v, m["total_return_pct"], m["mdd_pct"], m["calmar"],
                      w.get("total_return_pct", 0), w.get("mdd_pct", 0), w.get("calmar", 0),
                      cell["windows"].get("recent_2023_2026", {}).get("total_return_pct", 0),
                      cell["bull"]["value"], cell["crash"]["value"], m["trades"]), flush=True)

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

    h1 = {str(p): sha(p) for p in watch}
    out["integrity"]["I5_hashes"] = dict(before=h0, after=h1, unchanged=h0 == h1, files=sorted(h0))

    (BST / "v7_exit_delay_results.json").write_text(json.dumps(out, indent=1))
    print("wrote v7_exit_delay_results.json")


if __name__ == "__main__":
    main()
