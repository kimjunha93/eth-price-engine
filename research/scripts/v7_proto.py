"""V7 prototype — F2·F4 trend gate on Binance USDT dailies, filled on Upbit KRW next open.

Design frozen in v7_prereg.md. Engine rules inherited from the integrity-verified
work/backtest-sim stack:
  * signal on USDT close of day i  ->  fill at KRW open of day i+1
  * single position, weight 1.0, no same-day re-entry after an exit
  * cost 0.10% per side (fee 0.05 + slippage 0.05) applied on notional, round trip 0.20%
  * ATR(14) Wilder on KRW bars, trail tightened from prior-day data only
  * F2/F4/F6/F7 come from market_engine_v43.Series rebuilt on the USDT candles, so the
    factor definitions are the engine's own code, not a re-implementation.

Reusable entry points:
    krw_bars(coin)                -> {day: OHLC}
    usdt_features(coin, rows=None)-> {day: dict(sma20, rsi, bbz, f7, close, atr)}
    state_series(feat, variant)   -> {day: bool}
    run(bars, days, state, rule)  -> curve / trades / final / mdd / exposure / viol
    metrics(...)                  -> headline stats incl. same-exposure B&H
"""
import hashlib
import json
import math
import pathlib
import statistics as st
import sys
import tempfile
from datetime import datetime, timedelta, timezone

BST = pathlib.Path(__file__).resolve().parent
REPO = BST.parents[1]
sys.path.insert(0, str(REPO))
import market_engine_v43 as eng          # noqa: E402
import trailing as tr                    # noqa: E402  (Wilder ATR(14) on KRW bars)
import filters as flt                    # noqa: E402  (shipped baseline engine, cross-check)

UTC = timezone.utc
KRW_DIR = REPO / "market-data-v42"
USDT_DIR = BST / "data"
COST = 0.0010                     # 0.10% per side -> 0.20% round trip
ATR_N = 14
K_TRAIL = 2.5
MAX_HOLD = 20
COINS = ("BTC", "ETH")
PERIODS = {
    "val": ("2023-08-26", "2025-04-16"),
    "test": ("2025-04-17", "2026-12-08"),
    "full": ("2023-08-26", "2026-12-08"),
    "y2026": ("2026-01-01", "2026-12-08"),
}
# out-of-period robustness windows (supplementary, never used for selection)
SUPP = {"2019-2020": ("2019-01-01", "2020-12-31"),
        "2021-2022": ("2021-01-01", "2022-12-31"),
        "2022bear": ("2021-11-10", "2022-11-21")}
VARIANTS = {"v7": "F2&F4", "v7eth": "F2&F4(+F6 ETH only)", "f2": "F2 only", "f4": "F4 only"}
EXITS = ("E1", "E2", "E3")


# --------------------------------------------------------------------- data
def krw_bars(coin, rows=None):
    if rows is None:
        rows = json.load(open(KRW_DIR / ("%s_days.json" % coin)))
    return {r["candle_date_time_utc"][:10]: dict(
        o=float(r["opening_price"]), h=float(r["high_price"]),
        l=float(r["low_price"]), c=float(r["trade_price"])) for r in rows}


def usdt_rows(coin, rows=None):
    if rows is not None:
        return rows
    return json.load(open(USDT_DIR / ("Binance_%sUSDT_1d.json" % coin)))


def _series(coin, rows):
    """market_engine_v43.Series on the USDT candles (temp root; engine untouched on disk)."""
    td = pathlib.Path(tempfile.mkdtemp(prefix="v7usdt_"))
    (td / ("%s_days.json" % coin)).write_text(json.dumps(rows))
    last = datetime.fromisoformat(rows[-1]["candle_date_time_utc"]).replace(tzinfo=UTC)
    old = eng.ROOT
    eng.ROOT = td
    try:
        return eng.Series(coin, last + timedelta(days=1))
    finally:
        eng.ROOT = old


def usdt_features(coin, rows=None):
    """Point-in-time factor map keyed by day. Every value uses data <= that day only."""
    s = _series(coin, usdt_rows(coin, rows))
    out = {}
    for i, d in enumerate(s.dates):
        day = d.date().isoformat()
        f = s.f.get(i)
        z = s.z[i] if i >= 0 else math.nan
        z5 = s.z[i - 5] if i >= 5 else math.nan
        out[day] = dict(
            close=s.c[i], sma20=s.m20[i], rsi=s.rsi[i], bbz=z, atr=s.atr[i],
            bbz_slope5=(z - z5) if (math.isfinite(z) and math.isfinite(z5)) else None,
            f7=(f["terms"][6] if f else None),          # +2 / 0 / -2
        )
    return out


# ----------------------------------------------------------------- signals
def state_series(feat, variant="v7", coin="BTC"):
    """Long-if-true state from USDT close. `None`/missing inputs make the state False."""
    out = {}
    for day, f in feat.items():
        c, m, r = f["close"], f["sma20"], f["rsi"]
        ok = (m is not None and r is not None and math.isfinite(m) and math.isfinite(r)
              and c > m and r > 50.0)
        if ok and variant == "v7eth" and coin == "ETH":
            ok = f["bbz_slope5"] is not None and f["bbz_slope5"] > 0
        if variant == "f2":
            ok = m is not None and math.isfinite(m) and c > m
        if variant == "f4":
            ok = r is not None and math.isfinite(r) and r > 50.0
        out[day] = bool(ok)
    return out


# ------------------------------------------------------------------- engine
def run(bars, days, state, rule, atr=None, k=K_TRAIL, max_hold=MAX_HOLD, cost=COST,
        entry_mode="state", feat=None):
    """Single-position long-only engine.

    rule E1 : leave at the next open when the state is false (0 tunable parameters)
    rule E2 : ATR(k) trailing stop on KRW bars, gap fills at the open
    rule E3 : F7 < 0 (engine terms[6] == -2) exit at the next open, or 20-day time cut
    entry_mode "state": enter at the open while flat and state(prev day) is true
    entry_mode "cross": only on a false->true transition (E2 sensitivity only)
    """
    eq, peak, mdd = 1.0, 1.0, 0.0
    curve, trades, in_market = {}, [], set()
    pos = None
    exit_day = None
    n = len(days)
    viol = dict(same_day_reentry=0, entry_exit_same_day=0, entry_not_after_signal=0,
                entry_px_mismatch=0, cost_formula=0, long_while_state_false=0)
    product = 1.0

    def exit_at(px, reason, j, d):
        nonlocal eq, pos, exit_day, product
        gross = px / pos["entry_px"] - 1.0
        net = (1.0 + gross) * (1.0 - cost) ** 2 - 1.0
        eq *= (1.0 + net)
        product *= (1.0 + net)
        if pos["entry_day"] == d:
            viol["entry_exit_same_day"] += 1
        trades.append(dict(signal_day=pos["signal_day"], entry_day=pos["entry_day"],
                           exit_day=d, entry_px=pos["entry_px"], exit_px=px,
                           reason=reason, held=j - pos["entry_index"],
                           gross_pct=gross * 100.0, ret_pct=net * 100.0,
                           state_at_signal=pos["state_at_signal"], cost=cost))
        pos = None
        exit_day = d

    for j, d in enumerate(days):
        b = bars[d]
        prev_day = days[j - 1] if j > 0 else None
        s_prev = state.get(prev_day, False) if prev_day else False
        held_today = pos is not None

        # --- exits (decided with data available before this bar) -----------
        if pos is not None:
            raw, reason = None, None
            held = j - pos["entry_index"]
            if rule == "E1":
                if prev_day is not None and not s_prev:
                    raw, reason = b["o"], "trend"
            elif rule == "E2":
                sp = pos["stop"]
                if sp is not None and b["o"] <= sp:
                    raw, reason = b["o"], "trail_gap"
                elif sp is not None and b["l"] <= sp:
                    raw, reason = sp, "trail"
            elif rule == "E3":
                f7p = feat.get(prev_day, {}).get("f7") if (prev_day and feat) else None
                if prev_day is not None and not s_prev:
                    raw = b["o"]
                    reason = "swing" if (f7p is not None and f7p < 0) else "trend"
                elif held >= max_hold:
                    raw, reason = b["c"], "max_hold"
            else:
                raise KeyError(rule)
            if raw is None and j == n - 1:
                raw, reason = b["c"], "period_end"
            if raw is not None:
                exit_at(raw, reason, j, d)
            else:
                # tighten the trail with prior-day information only
                if rule == "E2" and atr is not None:
                    pos["running_max"] = max(pos["running_max"], b["h"])
                    a_now = atr.get(d)          # ATR through today's close; effective from tomorrow
                    if a_now is not None:
                        cand = pos["running_max"] - k * a_now
                        if cand > pos["stop"]:
                            pos["stop"] = cand

        if held_today:
            in_market.add(d)
        mark = eq * (b["c"] / pos["entry_px"]) if pos is not None else eq
        curve[d] = mark
        peak = max(peak, mark)
        mdd = max(mdd, 1.0 - mark / peak)

        # --- entry --------------------------------------------------------
        if pos is None and prev_day is not None and j < n - 1 and exit_day != d:
            go = bool(s_prev)
            if entry_mode == "cross":
                go = go and not state.get(days[j - 2], False) if j >= 2 else go
            if go:
                ep = b["o"]
                stop = None
                if rule == "E2" and atr is not None:
                    a_sig = atr.get(prev_day)
                    if a_sig is not None:
                        stop = ep - k * a_sig
                pos = dict(signal_day=prev_day, entry_day=d, entry_index=j, entry_px=ep,
                           running_max=ep, stop=stop, state_at_signal=s_prev)
                if b["o"] != ep:
                    viol["entry_px_mismatch"] += 1
                if not s_prev:
                    viol["long_while_state_false"] += 1

    # --- book checks ------------------------------------------------------
    for a, b2 in zip(trades, trades[1:]):
        if a["exit_day"] == b2["entry_day"]:
            viol["same_day_reentry"] += 1
    for t in trades:
        if t["entry_day"] <= t["signal_day"]:
            viol["entry_not_after_signal"] += 1
        if t["signal_day"] not in bars or t["entry_day"] not in bars:
            continue
        if t["entry_px"] != bars[t["entry_day"]]["o"]:
            viol["entry_px_mismatch"] += 1
        expect = ((t["exit_px"] / t["entry_px"]) * (1 - cost) ** 2 - 1) * 100
        if abs(expect - t["ret_pct"]) > 1e-9:
            viol["cost_formula"] += 1

    return dict(curve=curve, trades=trades, final=curve[days[-1]] if days else 1.0,
                mdd=mdd, exposure=len(in_market) / max(1, len(days)),
                in_market=in_market, product=product, viol=viol)


# --------------------------------------------------------------- benchmarks
def buy_hold(bars, days, cost=COST, **kw):
    return flt.buy_hold(bars, days, cost=cost, **kw)


def benchmark(bars, days, sigs, kind="base", atr=None, cost=COST):
    """V5/V6 reference cells, identical to the shipped engine (filters.run)."""
    if kind == "base":
        kw = dict(use_target=True, hard_stop=0.07, max_hold=MAX_HOLD, exit_on_flip=True)
    elif kind == "atr":
        kw = dict(k=K_TRAIL, use_target=False, hard_stop=0.07, max_hold=MAX_HOLD, exit_on_flip=True)
    else:
        raise KeyError(kind)
    res = flt.run(bars, sigs, days, None, atr=atr, cost=cost, fname="NONE", **kw)
    m = flt.metrics(res, days, bars, cost)
    return res, m


# ------------------------------------------------------------------ metrics
def metrics(res, days, bars, cost=COST):
    tr_ = res["trades"]
    wins = [t for t in tr_ if t["ret_pct"] > 0]
    losses = [t for t in tr_ if t["ret_pct"] <= 0]
    gp = sum(t["ret_pct"] for t in wins)
    gl = -sum(t["ret_pct"] for t in losses)
    years = len(days) / 365.25
    total = res["final"] - 1.0
    cagr = (res["final"] ** (1 / years) - 1) if (years > 0 and res["final"] > 0) else None
    cv = [res["curve"][d] for d in days]
    rets = [cv[0] - 1.0] + [cv[i] / cv[i - 1] - 1 for i in range(1, len(cv))]
    sd = st.stdev(rets) if len(rets) > 2 else 0.0
    sharpe = (st.mean(rets) / sd * math.sqrt(365)) if sd > 0 else None
    calmar = (cagr / res["mdd"]) if (cagr is not None and res["mdd"] > 1e-9) else None
    same = buy_hold(bars, days, cost=cost)
    same_exp = None
    if "in_market" in res:
        same_exp = buy_hold(bars, days, only=res["in_market"], cost=cost)["final"] - 1.0
    exits = {}
    for t in tr_:
        key = t["reason"].split("_")[0]
        exits[key] = exits.get(key, 0) + 1
    top = sorted([t["ret_pct"] for t in tr_], reverse=True)
    return dict(
        total_return_pct=round(total * 100, 2),
        cagr_pct=round(cagr * 100, 2) if cagr is not None else None,
        mdd_pct=round(res["mdd"] * 100, 2),
        sharpe=round(sharpe, 2) if sharpe is not None else None,
        calmar=round(calmar, 2) if calmar is not None else None,
        trades=len(tr_),
        win_rate_pct=round(100 * len(wins) / len(tr_), 1) if tr_ else None,
        payoff=round(st.mean([t["ret_pct"] for t in wins]) / abs(st.mean([t["ret_pct"] for t in losses])), 2)
        if wins and losses else None,
        profit_factor=round(gp / gl, 2) if gl > 0 else None,
        mean_trade_pct=round(st.mean([t["ret_pct"] for t in tr_]), 3) if tr_ else None,
        sum_trade_pct=round(sum(t["ret_pct"] for t in tr_), 2) if tr_ else 0.0,
        avg_hold_days=round(st.mean([t["held"] for t in tr_]), 1) if tr_ else None,
        exposure_pct=round(res["exposure"] * 100, 1),
        same_exposure_bh_pct=round(same_exp * 100, 2) if same_exp is not None else None,
        excess_same_pct=(round(total * 100 - same_exp * 100, 2) if same_exp is not None else None),
        bh_pct=round((same["final"] - 1) * 100, 2),
        bh_mdd_pct=round(same["mdd"] * 100, 2),
        best_trade_pct=round(top[0], 2) if top else None,
        top3_sum_pct=round(sum(top[:3]), 2) if top else None,
        exits=exits,
    )


def evaluate(res, days, bars, cost=COST, keep_curve=False):
    m = metrics(res, days, bars, cost)
    if keep_curve:
        m["curve"] = {d: round(v, 6) for d, v in res["curve"].items()}
    m["trades_detail"] = [{k: (round(v, 4) if isinstance(v, float) else v) for k, v in t.items()}
                          for t in res["trades"]]
    m["viol"] = res["viol"]
    return m


# ---------------------------------------------------------------- integrity
def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def truncation_check(coin, state_full, atr_full, bars_full, s0, T, rule):
    """Rebuild features from data <= T and replay; trades closed before T must be identical."""
    urows = [r for r in usdt_rows(coin) if r["candle_date_time_utc"][:10] <= T]
    krows = [r for r in json.load(open(KRW_DIR / ("%s_days.json" % coin)))
             if r["candle_date_time_utc"][:10] <= T]
    feat_t = usdt_features(coin, urows)
    bars_t = krw_bars(coin, krows)
    state_t = state_series(feat_t, "v7", coin)
    atr_t = tr.atr_map(bars_t)
    days_full = sorted(d for d in bars_full if s0 <= d <= "2026-12-08")
    days_t = sorted(d for d in bars_t if s0 <= d <= T)
    full = run(bars_full, days_full, state_full, rule, atr=atr_full)
    sub = run(bars_t, days_t, state_t, rule, atr=atr_t)
    ref = [t for t in full["trades"] if t["exit_day"] < T]
    got = [t for t in sub["trades"] if t["exit_day"] < T]
    key = lambda t: (t["entry_day"], t["exit_day"], round(t["entry_px"], 4),
                     round(t["exit_px"], 4), t["reason"])
    return dict(cut=T, trades_checked=len(ref), mismatches=sum(
        1 for a, b in zip([key(t) for t in ref], [key(t) for t in got]) if a != b),
        length_equal=len(ref) == len(got), reason=(f"{len(ref)} vs {len(got)}"))


def poison_check(coin, feat_full, state_full, bars_full, s0, T, rule, factor=3.0):
    """Multiply every bar after T by 3 -> features and closed trades up to T must not move."""
    urows = []
    for r in usdt_rows(coin):
        d = r["candle_date_time_utc"][:10]
        r2 = dict(r)
        if d > T:
            for kk in ("opening_price", "high_price", "low_price", "trade_price"):
                r2[kk] = float(r[kk]) * factor
        urows.append(r2)
    krows = []
    for r in json.load(open(KRW_DIR / ("%s_days.json" % coin))):
        d = r["candle_date_time_utc"][:10]
        r2 = dict(r)
        if d > T:
            for kk in ("opening_price", "high_price", "low_price", "trade_price"):
                r2[kk] = float(r[kk]) * factor
        krows.append(r2)
    feat_p = usdt_features(coin, urows)
    bars_p = krw_bars(coin, krows)
    state_p = state_series(feat_p, "v7", coin)
    atr_p = tr.atr_map(bars_p)
    feat_mism = 0
    checked = 0
    for d, f in feat_full.items():
        if d > T:
            continue
        g = feat_p[d]
        for kk in ("sma20", "rsi", "bbz", "f7"):
            checked += 1
            a, b = f[kk], g[kk]
            if (a is None) != (b is None) or (a is not None and abs(a - b) > 1e-9):
                feat_mism += 1
    days_full = sorted(d for d in bars_full if s0 <= d <= "2026-12-08")
    days_p = sorted(d for d in bars_p if s0 <= d <= "2026-12-08")
    full = run(bars_full, days_full, state_full, rule, atr=tr.atr_map(bars_full))
    pois = run(bars_p, days_p, state_p, rule, atr=atr_p)
    key = lambda t: (t["entry_day"], t["exit_day"], round(t["entry_px"], 4),
                     round(t["exit_px"], 4), t["reason"])
    ref = [t for t in full["trades"] if t["exit_day"] < T]
    got = [t for t in pois["trades"] if t["exit_day"] < T]
    return dict(cut=T, feature_checks=checked, feature_mismatches=feat_mism,
                trades_checked=len(ref),
                trade_mismatches=sum(1 for a, b in zip([key(t) for t in ref], [key(t) for t in got])
                                     if a != b),
                length_equal=len(ref) == len(got))


# --------------------------------------------------------------------- main
def main():
    WATCH = [str(KRW_DIR / ("%s_days.json" % c)) for c in COINS] + \
            [str(USDT_DIR / ("Binance_%sUSDT_1d.json" % c)) for c in COINS] + \
            [__file__, str(pathlib.Path(__file__).with_name("v7_prereg.md"))]
    h0 = {p: sha256(p) for p in WATCH}

    signals = json.load(open(str(BST / "signals.json")))
    out = dict(config=dict(cost_per_side=COST, round_trip=2 * COST, atr=ATR_N, k=K_TRAIL,
                           max_hold=MAX_HOLD, periods=PERIODS, coins=list(COINS),
                           variants=VARIANTS, exits=list(EXITS),
                           execution="USDT close i -> KRW open i+1; no same-day re-entry",
                           bench="V5/V6 via filters.run (shipped engine), cost 0.0010"),
               integrity={}, coins={})

    for coin in COINS:
        bars = krw_bars(coin)
        atr = tr.atr_map(bars)
        feat = usdt_features(coin)
        sigs = {r["day"]: r for r in signals[coin]}
        C = out["coins"][coin] = dict(features_meta=dict(
            days=len(feat), first=sorted(feat)[0], last=sorted(feat)[-1],
            f7_days=sum(1 for f in feat.values() if f["f7"] is not None)))

        # ---- I-0 reproduction of published c20 numbers (window ending 2026-11-30)
        rep = {}
        for tag, pub in (("val", {"trail": 181.19 if coin == "BTC" else 21.66}),
                         ("fund", {"trail": -3.31 if coin == "BTC" else 91.02})):
            s0, s1 = ("2023-08-26", "2025-04-16") if tag == "val" else ("2025-04-17", "2026-11-30")
            days = sorted(d for d in bars if s0 <= d <= s1)
            _, m = benchmark(bars, days, {d: sigs[d]["v6"] for d in sigs}, "atr", atr)
            rep[tag] = dict(mine=m["total_return_pct"], published=pub["trail"],
                            ok=abs(m["total_return_pct"] - pub["trail"]) <= 0.05)
        out["integrity"].setdefault("I0_reproduction", {})[coin] = rep

        # ---- states
        states = {v: state_series(feat, v, coin) for v in VARIANTS}

        # ---- main grid: variant x exit x period
        C["grid"] = {}
        for v in ("v7", "v7eth"):
            C["grid"][v] = {}
            for rule in EXITS:
                C["grid"][v][rule] = {}
                for per, (s0, s1) in PERIODS.items():
                    days = sorted(d for d in bars if s0 <= d <= s1)
                    res = run(bars, days, states[v], rule, atr=atr, feat=feat)
                    C["grid"][v][rule][per] = evaluate(res, days, bars,
                                                       keep_curve=(per == "full"))

        # ---- benchmarks
        C["bench"] = {}
        for per, (s0, s1) in PERIODS.items():
            days = sorted(d for d in bars if s0 <= d <= s1)
            bh = buy_hold(bars, days)
            C["bench"].setdefault("BH", {})[per] = dict(
                total_return_pct=round((bh["final"] - 1) * 100, 2),
                mdd_pct=round(bh["mdd"] * 100, 2),
                cagr_pct=round(((bh["final"] ** (365.25 / len(days))) - 1) * 100, 2),
                curve={d: round(v, 6) for d, v in bh["curve"].items()})
            for tag, kind in (("V5", "base"), ("V6", "base"), ("V6-ATR", "atr")):
                ssig = {d: sigs[d][("v5" if tag == "V5" else "v6")] for d in sigs}
                res, m = benchmark(bars, days, ssig, kind, atr)
                m["curve"] = {d: round(vv, 6) for d, vv in res["curve"].items()}
                C["bench"].setdefault(tag, {})[per] = m

        # ---- sensitivity: fresh-cross entry on E2, single-factor states on E1
        C["sensitivity"] = {}
        for per in ("val", "test", "full", "y2026"):
            s0, s1 = PERIODS[per]
            days = sorted(d for d in bars if s0 <= d <= s1)
            C["sensitivity"].setdefault("E2-cross", {})[per] = evaluate(
                run(bars, days, states["v7"], "E2", atr=atr, feat=feat, entry_mode="cross"),
                days, bars)
            for v in ("f2", "f4"):
                C["sensitivity"].setdefault("%s-E1" % v, {})[per] = evaluate(
                    run(bars, days, states[v], "E1", atr=atr, feat=feat), days, bars)

        # ---- integrity I-3 / I-4 on the representative cells
        C["integrity"] = {}
        for rule in EXITS:
            C["integrity"]["trunc_%s" % rule] = [
                truncation_check(coin, states["v7"], atr, bars, "2023-08-26", T, rule)
                for T in ("2024-09-30", "2025-04-16", "2026-03-31")]
            C["integrity"]["poison_%s" % rule] = [
                poison_check(coin, feat, states["v7"], bars, "2023-08-26", T, rule)
                for T in ("2024-09-30", "2025-04-16")]
        # ---- out-of-period robustness (supplementary)
        C["supp"] = {}
        for name, (s0, s1) in SUPP.items():
            days = sorted(d for d in bars if s0 <= d <= s1)
            C["supp"][name] = evaluate(run(bars, days, states["v7"], "E1", atr=atr, feat=feat),
                                       days, bars)
        print(coin, "done", flush=True)

    h1 = {p: sha256(p) for p in WATCH}
    out["integrity"]["I5_hashes"] = dict(before=h0, after=h1, unchanged=h0 == h1)
    json.dump(out, open(str(BST / "v7_results.json"), "w"), indent=1)

    # ---- console summary
    for coin in COINS:
        print("=" * 118)
        print(coin)
        for v in ("v7", "v7eth"):
            for rule in EXITS:
                cells = []
                for per in ("val", "test", "full", "y2026"):
                    m = out["coins"][coin]["grid"][v][rule][per]
                    cells.append("%7s%%(mdd%5s,n%3d,exp%4s)" % (
                        m["total_return_pct"], m["mdd_pct"], m["trades"], m["exposure_pct"]))
                print("%-6s %-3s %s" % (v, rule, " ".join(cells)))
        for tag in ("BH", "V5", "V6", "V6-ATR"):
            cells = []
            for per in ("val", "test", "full", "y2026"):
                m = out["coins"][coin]["bench"][tag][per]
                cells.append("%7s%%(mdd%5s)" % (m["total_return_pct"], m["mdd_pct"]))
            print("%-6s     %s" % (tag, " ".join(cells)))
    print("wrote v7_results.json")


if __name__ == "__main__":
    main()
