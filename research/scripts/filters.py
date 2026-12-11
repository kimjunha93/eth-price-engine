"""V6-USDT entry-filter test on the calibrated engine (see filter_prereg.md).

Baseline entry: V6-USDT direction=+1, support>=2, gap>=1%, signal at close i -> fill at open i+1.
Calibrated engine rules (from trailing.py):
  * no same-day re-entry after an exit (asserted 0)
  * ATR(14) trail updated from prior-day data only
Exit rules under test:
  (a) trail   : k=2.5 ATR trail, no target, -7% hard stop, flip exit, 20-day cut
  (b) hold20  : no target, no stop, no trail, flip exit, 20-day cut
Filters: NONE, SMA50/100/200, VOL10/VOL12, SUP3, SMA100+VOL, SMA200+VOL.
Costs: c10 = 0.05%/side (legacy), c20 = 0.10%/side (fee 0.05 + slippage 0.05, decision basis).

Writes filter_results.json. Integrity checks live in filter_integrity.py and run from here.
"""
import hashlib
import json
import math
import pathlib
import statistics as st

import backtest as bt
import trailing as tr

REPO = pathlib.Path(__file__).resolve().parents[1]
DATA = str(REPO / "market-data-v42" / "%s_days.json")
FEE = 0.0005
COSTS = {"c10": 0.0005, "c20": 0.0010}
PERIODS = bt.PERIODS
ATR_N = 14

EXITS = {
    "trail2.5": dict(k=2.5, use_target=False, hard_stop=0.07, max_hold=20, exit_on_flip=True),
    "hold20": dict(k=None, use_target=False, hard_stop=None, max_hold=20, exit_on_flip=True),
}

FILTERS = ["NONE", "SMA50", "SMA100", "SMA200", "VOL10", "VOL12", "SUP3", "SMA100+VOL", "SMA200+VOL"]

FILTER_LABEL = {
    "NONE": "필터 없음 (기준선)",
    "SMA50": "Close > SMA50",
    "SMA100": "Close > SMA100",
    "SMA200": "Close > SMA200",
    "VOL10": "거래대금 > 20일평균 ×1.0",
    "VOL12": "거래대금 > 20일평균 ×1.2",
    "SUP3": "support ≥ 3",
    "SMA100+VOL": "SMA100 AND 거래대금 > 평균",
    "SMA200+VOL": "SMA200 AND 거래대금 > 평균",
}


# ---------------------------------------------------------------- data
def load_bars(coin):
    rows = json.load(open(DATA % coin))
    out = {}
    for r in rows:
        out[r["candle_date_time_utc"][:10]] = dict(
            o=float(r["opening_price"]), h=float(r["high_price"]), l=float(r["low_price"]),
            c=float(r["trade_price"]),
            v=float(r["candle_acc_trade_price"]),        # KRW traded value (filter input)
            vq=float(r["candle_acc_trade_volume"]))      # coin volume (robustness only)
    return out


def sma_map(bars, n, field="c"):
    """Simple moving average including day t, built only from data up to t."""
    days = sorted(bars)
    out, s = {}, 0.0
    for i, d in enumerate(days):
        s += bars[d][field]
        if i >= n:
            s -= bars[days[i - n]][field]
        if i >= n - 1:
            out[d] = s / n
    return out


def build_maps(bars):
    """All filter inputs as point-in-time maps keyed by day."""
    return dict(
        sma50=sma_map(bars, 50), sma100=sma_map(bars, 100), sma200=sma_map(bars, 200),
        vol20=sma_map(bars, 20, field="v"), volq20=sma_map(bars, 20, field="vq"),
    )


# ---------------------------------------------------------------- filters
def filter_ok(name, day, sig, maps):
    """True if the entry is allowed. Reads only day `day` (= signal day i) and earlier."""
    if name == "NONE":
        return True
    if name == "SUP3":
        return (sig.get("support") or 0) >= 3
    close = maps["close"][day]
    if name == "SMA50":
        s = maps["sma50"].get(day)
        return s is not None and close > s
    if name == "SMA100":
        s = maps["sma100"].get(day)
        return s is not None and close > s
    if name == "SMA200":
        s = maps["sma200"].get(day)
        return s is not None and close > s
    if name in ("VOL10", "VOL12"):
        av = maps["vol20"].get(day)
        mult = 1.0 if name == "VOL10" else 1.2
        return av is not None and maps["vol"][day] > av * mult
    if name == "SMA100+VOL":
        s = maps["sma100"].get(day)
        av = maps["vol20"].get(day)
        return (s is not None and close > s and av is not None and maps["vol"][day] > av)
    if name == "SMA200+VOL":
        s = maps["sma200"].get(day)
        av = maps["vol20"].get(day)
        return (s is not None and close > s and av is not None and maps["vol"][day] > av)
    raise KeyError(name)


def enrich_maps(bars, maps):
    maps["close"] = {d: bars[d]["c"] for d in bars}
    maps["vol"] = {d: bars[d]["v"] for d in bars}
    return maps


# ---------------------------------------------------------------- engine
def run(bars, sigs, days, maps, atr=None, k=None, gap_min=1.0, hard_stop=0.07, max_hold=20,
        exit_on_flip=True, use_target=True, no_same_day=True, cost=FEE, fname="NONE"):
    eq, peak, mdd = 1.0, 1.0, 0.0
    curve, trades, in_market = {}, [], set()
    pos = None
    exit_day = None
    n = len(days)
    viol = dict(same_day_reentry=0, entry_exit_same_day=0, entry_px_mismatch=0,
                filter_bypass=0)
    for j, d in enumerate(days):
        b = bars[d]
        prev = sigs.get(days[j - 1]) if j > 0 else None
        held_today = pos is not None
        if pos is not None:
            exit_raw = None
            reason = None
            held = j - pos["entry_index"]
            sp = pos["stop"]
            if sp is not None and b["o"] <= sp:
                exit_raw, reason = b["o"], pos["stop_reason"] + "_gap"
            elif sp is not None and b["l"] <= sp:
                exit_raw, reason = sp, pos["stop_reason"]
            elif use_target and pos["target"] is not None and b["o"] >= pos["target"]:
                exit_raw, reason = b["o"], "target_gap"
            elif use_target and pos["target"] is not None and b["h"] >= pos["target"]:
                exit_raw, reason = pos["target"], "target"
            if exit_raw is None and max_hold is not None and held >= max_hold:
                exit_raw, reason = b["c"], "max_hold"
            if exit_raw is None and held >= 1 and exit_on_flip and prev is not None and prev["direction"] == -1:
                exit_raw, reason = b["o"], "flip"
            if exit_raw is None and j == n - 1:
                exit_raw, reason = b["c"], "period_end"
            if exit_raw is not None:
                gross = exit_raw / pos["raw_entry_px"] - 1
                net = (1 + gross) * (1 - cost) ** 2 - 1
                eq *= (1 + net)
                if pos["entry_day"] == d:
                    viol["entry_exit_same_day"] += 1
                trades.append(dict(
                    signal_day=pos["signal_day"], entry_day=pos["entry_day"], exit_day=d,
                    entry_px=pos["raw_entry_px"], exit_px=exit_raw, reason=reason, held=held,
                    ret_pct=net * 100, gap_at_entry=pos["gap_at_entry"],
                    support_at_signal=pos["support_at_signal"],
                    atr_pct=(100 * pos["atr_at_entry"] / pos["raw_entry_px"]) if pos["atr_at_entry"] else None,
                    cost=cost))
                pos = None
                exit_day = d
            else:
                if k is not None and atr is not None:
                    rm = max(pos["running_max"], b["h"])
                    pos["running_max"] = rm
                    a = atr.get(d)
                    if a is not None:
                        cand = rm - k * a
                        if cand > pos["trail_stop"]:
                            pos["trail_stop"] = cand
                            hard = pos["hard_stop"]
                            if hard is None or cand >= hard:
                                pos["stop"], pos["stop_reason"] = cand, "trail"
                            else:
                                pos["stop"], pos["stop_reason"] = hard, "stop"
        if held_today:
            in_market.add(d)
        mark = eq * (1 + (b["c"] / pos["raw_entry_px"] - 1)) if pos is not None else eq
        curve[d] = mark
        peak = max(peak, mark)
        mdd = max(mdd, 1 - mark / peak)
        fresh = pos is None and prev is not None and j < n - 1
        if fresh and no_same_day and exit_day == d:
            fresh = False
        if fresh:
            ok = (prev["direction"] == 1 and (prev["support"] or 0) >= 2
                  and prev["gap_pct"] is not None and prev["gap_pct"] >= gap_min)
            if ok and fname != "NONE":
                ok = filter_ok(fname, days[j - 1], prev, maps)
            if ok:
                ep = b["o"]
                tgt = prev["target_krw"] if use_target else None
                if tgt is not None and tgt <= ep:
                    tgt = None
                hard = ep * (1 - hard_stop) if hard_stop is not None else None
                a_entry = atr.get(days[j - 1]) if (k is not None and atr is not None and j > 0) else None
                trail_stop = ep - k * a_entry if (a_entry is not None) else None
                stop, stop_reason = None, None
                if hard is not None and trail_stop is not None:
                    stop, stop_reason = (trail_stop, "trail") if trail_stop >= hard else (hard, "stop")
                elif hard is not None:
                    stop, stop_reason = hard, "stop"
                elif trail_stop is not None:
                    stop, stop_reason = trail_stop, "trail"
                pos = dict(signal_day=days[j - 1], entry_day=d, entry_index=j, raw_entry_px=ep,
                           target=tgt, hard_stop=hard,
                           trail_stop=trail_stop if trail_stop is not None else -1e18,
                           running_max=ep, stop=stop, stop_reason=stop_reason,
                           gap_at_entry=prev["gap_pct"],
                           support_at_signal=prev["support"], atr_at_entry=a_entry)
                if b["o"] != ep:
                    viol["entry_px_mismatch"] += 1
    return dict(curve=curve, trades=trades, final=curve[days[-1]] if days else 1.0,
                mdd=mdd, exposure=len(in_market) / max(1, len(days)), in_market=in_market,
                viol=viol)


# ---------------------------------------------------------------- metrics
def buy_hold(bars, days, only=None, cost=FEE):
    eq, curve, peak, mdd = 1.0, {}, 1.0, 0.0
    ep = None
    for kk, d in enumerate(days):
        b = bars[d]
        in_mkt = True if only is None else (d in only)
        if ep is None and in_mkt:
            ep = b["o"] * (1 + cost)
        mark = eq * (b["c"] * (1 - cost)) / ep if ep is not None else eq
        if ep is not None and not in_mkt:
            prev = bars[days[kk - 1]]
            eq = eq * (prev["c"] * (1 - cost)) / ep
            ep = None
            mark = eq
        curve[d] = mark
        peak = max(peak, mark)
        mdd = max(mdd, 1 - mark / peak)
    return dict(curve=curve, final=(curve[days[-1]] if days else 1.0), mdd=mdd)


def metrics(res, days, bars, cost):
    tr_ = res["trades"]
    wins = [t for t in tr_ if t["ret_pct"] > 0]
    losses = [t for t in tr_ if t["ret_pct"] <= 0]
    gp = sum(t["ret_pct"] for t in wins)
    gl = -sum(t["ret_pct"] for t in losses)
    years = len(days) / 365.25
    total = res["final"] - 1
    cagr = (res["final"] ** (1 / years) - 1) if years > 0 and res["final"] > 0 else None
    cv = [res["curve"][d] for d in days]
    rets = [cv[0] / 1.0 - 1] + [cv[i] / cv[i - 1] - 1 for i in range(1, len(cv))]
    sd = st.stdev(rets) if len(rets) > 2 else 0.0
    sharpe = (st.mean(rets) / sd * math.sqrt(365)) if sd > 0 else None
    same_exp = (buy_hold(bars, days, only=res["in_market"], cost=cost)["final"] - 1)
    exits = {}
    for t in tr_:
        key = t["reason"].replace("_gap", "")
        exits[key] = exits.get(key, 0) + 1
    return dict(
        total_return_pct=round(total * 100, 2),
        cagr_pct=round(cagr * 100, 2) if cagr is not None else None,
        mdd_pct=round(res["mdd"] * 100, 2),
        trades=len(tr_),
        win_rate_pct=round(100 * len(wins) / len(tr_), 1) if tr_ else None,
        avg_win_pct=round(st.mean([t["ret_pct"] for t in wins]), 2) if wins else None,
        avg_loss_pct=round(st.mean([t["ret_pct"] for t in losses]), 2) if losses else None,
        payoff=round(st.mean([t["ret_pct"] for t in wins]) / abs(st.mean([t["ret_pct"] for t in losses])), 2)
        if wins and losses else None,
        profit_factor=round(gp / gl, 2) if gl > 0 else None,
        mean_trade_pct=round(st.mean([t["ret_pct"] for t in tr_]), 3) if tr_ else None,
        sum_trade_pct=round(sum(t["ret_pct"] for t in tr_), 2) if tr_ else 0.0,
        avg_hold_days=round(st.mean([t["held"] for t in tr_]), 1) if tr_ else None,
        exposure_pct=round(res["exposure"] * 100, 1),
        sharpe=round(sharpe, 2) if sharpe is not None else None,
        same_exposure_bh_pct=round(same_exp * 100, 2),
        excess_pct=round(total * 100 - same_exp * 100, 2),
        best_trade_pct=round(max((t["ret_pct"] for t in tr_), default=0), 2),
        exits=exits,
    )


def evaluate(bars, sigs, days, maps, cost, fname, exit_kw, atr=None):
    res = run(bars, sigs, days, maps, atr=atr, cost=cost, fname=fname, **exit_kw)
    m = metrics(res, days, bars, cost)
    m["curve"] = {d: round(v, 6) for d, v in res["curve"].items()}
    m["trades_detail"] = res["trades"]
    m["viol"] = res["viol"]
    return m


# ---------------------------------------------------------------- integrity helpers
def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


WATCH = ["filters.py", "filter_prereg.md", "signals.json",
         str(REPO / "market-data-v42" / "BTC_days.json"),
         str(REPO / "market-data-v42" / "ETH_days.json")]


def hash_snapshot():
    return {p: sha256(p) for p in WATCH}


def poison_check(bars, maps, signals_coin, cuts, factor=3.0):
    """I-2: multiply every bar after `cut`; filter truth values up to `cut` must not move."""
    bad = 0
    checks = 0
    for cut in cuts:
        b2 = {}
        for d, b in bars.items():
            if d > cut:
                b2[d] = {kk: vv * factor for kk, vv in b.items()}
            else:
                b2[d] = dict(b)
        m2 = enrich_maps(b2, build_maps(b2))
        m1 = enrich_maps(bars, maps) if "close" not in maps else maps
        for rec in signals_coin:
            d = rec["day"]
            if d > cut:
                continue
            for f in FILTERS:
                checks += 1
                if filter_ok(f, d, rec["v6"], m1) != filter_ok(f, d, rec["v6"], m2):
                    bad += 1
    return dict(checks=checks, mismatches=bad)


def truncation_check(bars, sigs, maps, atr, cuts, coin, cost=0.0010):
    """I-3: cut the data at T; trades closed before T must be identical to the full run."""
    out = {}
    for exit_name, kw in EXITS.items():
        for fname in ("NONE", "SMA200+VOL"):
            full = run(bars, sigs, bt.daterange("2023-08-26", "2026-12-06", bars), maps,
                       atr=atr, cost=cost, fname=fname, **kw)["trades"]
            full = [t for t in full if t["reason"] != "period_end"]
            worst = 0
            checked = 0
            for T in cuts:
                days_t = [d for d in sorted(bars) if "2023-08-26" <= d <= T]
                sub = run(bars, sigs, days_t, maps, atr=atr, cost=cost, fname=fname, **kw)["trades"]
                sub = [t for t in sub if t["exit_day"] < T and t["reason"] != "period_end"]
                ref = [t for t in full if t["exit_day"] < T]
                checked += len(ref)
                if [(t["entry_day"], t["exit_day"], round(t["entry_px"], 4), round(t["exit_px"], 4),
                     t["reason"]) for t in sub] != \
                   [(t["entry_day"], t["exit_day"], round(t["entry_px"], 4), round(t["exit_px"], 4),
                     t["reason"]) for t in ref]:
                    worst += 1
            out["%s|%s" % (exit_name, fname)] = dict(cut_mismatches=worst, trades_checked=checked)
    return out


def check_trades(trades, bars, cost, fname, maps=None, sig6=None):
    """I-4/I-5/I-6/I-7a on a single run's trade list."""
    errs = []
    if fname != "NONE" and maps is not None and sig6 is not None:
        for t in trades:
            if not filter_ok(fname, t["signal_day"], sig6[t["signal_day"]], maps):
                errs.append(("filter_gate_bypassed", t["entry_day"]))
    for a, b in zip(trades, trades[1:]):
        if a["exit_day"] == b["entry_day"]:
            errs.append(("same_day_reentry", a["exit_day"]))
    for t in trades:
        if t["entry_day"] == t["exit_day"]:
            errs.append(("entry_exit_same_day", t["entry_day"]))
        if t["entry_day"] <= t["signal_day"]:
            errs.append(("entry_not_after_signal", t["entry_day"]))
        if t["entry_px"] != bars[t["entry_day"]]["o"]:
            errs.append(("entry_px", t["entry_day"]))
        expect = ((t["exit_px"] / t["entry_px"]) * (1 - cost) ** 2 - 1) * 100
        if abs(expect - t["ret_pct"]) > 1e-9:
            errs.append(("cost_formula", t["entry_day"]))
        if t["support_at_signal"] < 2:
            errs.append(("support_lt2", t["entry_day"]))
        if fname == "SUP3" and t["support_at_signal"] < 3:
            errs.append(("sup3", t["entry_day"]))
    return errs


def main():
    signals = json.load(open("signals.json"))
    h0 = hash_snapshot()
    out = dict(config=dict(
        fee_per_side_usd=FEE, costs=COSTS, periods=PERIODS, filters=FILTERS,
        filter_labels=FILTER_LABEL, filter_inputs="close of signal day i (inclusive); volume = candle_acc_trade_price",
        exits={k: v for k, v in EXITS.items()},
        execution="signal at close i -> fill at open i+1; no same-day re-entry after an exit; "
                  "stop checked before target; gap fills at open",
        primary_cost="c20", legacy_cost="c10"),
        integrity={}, coins={})

    all_errs = []
    for coin in ("BTC", "ETH"):
        bars = load_bars(coin)
        maps = enrich_maps(bars, build_maps(bars))
        atr = tr.atr_map(bars)
        sigs = {r["day"]: r for r in signals[coin]}
        C = out["coins"][coin] = {}

        # --- I-0 reproduction of previously published numbers (trailing_results.md / trailing_controls.json)
        PUB = {("BTC", "trail2.5"): {"val": 187.45, "test": -1.26, "full": 183.84},
               ("ETH", "trail2.5"): {"val": 24.2, "test": 94.69, "full": 141.88},
               ("BTC", "hold20"): {"val": 215.71, "test": -2.70, "full": 207.18},
               ("ETH", "hold20"): {"val": 105.98, "test": 84.76, "full": 280.56}}
        rep = {}
        for exit_name, eks in EXITS.items():
            for per, (s0, s1) in PERIODS.items():
                days_p = bt.daterange(s0, s1, bars)
                mp = evaluate(bars, {d: sigs[d]["v6"] for d in sigs}, days_p, maps, COSTS["c10"],
                              "NONE", eks, atr=atr)["total_return_pct"]
                pub = PUB[(coin, exit_name)][per]
                rep["%s_%s" % (exit_name, per)] = dict(mine=mp, published=pub,
                                                        ok=abs(mp - pub) <= 0.05)
        out["integrity"].setdefault("I0_reproduction", {})[coin] = rep

        # --- I-2 poison / I-3 truncation
        cuts = ["2024-03-01", "2025-04-16", "2026-01-15"]
        out["integrity"].setdefault("I2_poison", {})[coin] = poison_check(bars, maps, signals[coin], cuts)
        tcuts = ["2024-09-30", "2025-04-16", "2026-03-31"]
        out["integrity"].setdefault("I3_truncation", {})[coin] = truncation_check(
            bars, {d: sigs[d]["v6"] for d in sigs}, maps, atr, tcuts, coin)

        # --- results grid
        for exit_name, eks in EXITS.items():
            C[exit_name] = {}
            for fname in FILTERS:
                C[exit_name][fname] = {}
                base_days = None
                for cost_name, cost in COSTS.items():
                    for per, (s0, s1) in PERIODS.items():
                        days = bt.daterange(s0, s1, bars)
                        r = evaluate(bars, {d: sigs[d]["v6"] for d in sigs}, days, maps, cost, fname, eks, atr=atr)
                        errs = check_trades(r["trades_detail"], bars, cost, fname, maps,
                                            {d: sigs[d]["v6"] for d in sigs})
                        if errs:
                            all_errs.append((coin, exit_name, fname, cost_name, per, errs[:5], len(errs)))
                        C[exit_name][fname].setdefault(cost_name, {})[per] = r
        print(coin, "done", flush=True)

    # I-7b: in a single-position engine a blocked entry frees the slot, so the filtered trade set is
    # NOT a subset of the baseline set. Record kept/dropped/added instead of asserting subset (addendum A1).
    out["integrity"]["I7_entryset_retiming"] = {}
    for coin in ("BTC", "ETH"):
        for exit_name in EXITS:
            for per in PERIODS:
                base = {t["entry_day"] for t in
                        out["coins"][coin][exit_name]["NONE"]["c10"][per]["trades_detail"]}
                for fname in FILTERS:
                    got = {t["entry_day"] for t in
                           out["coins"][coin][exit_name][fname]["c10"][per]["trades_detail"]}
                    out["integrity"]["I7_entryset_retiming"]["%s|%s|%s|%s" % (coin, exit_name, fname, per)] = dict(
                        kept=len(got & base), dropped=len(base - got), added=len(got - base),
                        base=len(base), filtered=len(got))
    out["integrity"]["violations"] = all_errs

    h1 = hash_snapshot()
    out["integrity"]["I8_hashes"] = dict(before=h0, after=h1, unchanged=h0 == h1)

    json.dump(out, open("filter_results.json", "w"))
    print("wrote filter_results.json; violations:", len(all_errs))
    if all_errs:
        raise SystemExit("INTEGRITY FAILURE")


if __name__ == "__main__":
    main()
