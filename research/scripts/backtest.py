"""Spot long-only backtest of V5.0 (KRW) and V6-USDT signals on Upbit daily bars.

Fix pass: single fee application, exposure counted on every day a position is held,
and two honest controls added (buy&hold on exactly the same in-market days).
"""
import json, math, pathlib, statistics as st

REPO = pathlib.Path(__file__).resolve().parents[1]

FEE = 0.0005
PERIODS = {"val": ("2023-08-26", "2025-04-16"), "test": ("2025-04-17", "2026-12-06"),
           "full": ("2023-08-26", "2026-12-06")}

def load_bars(coin):
    rows = json.load(open(str(REPO / "market-data-v42" / ("%s_days.json" % coin))))
    return {r["candle_date_time_utc"][:10]: dict(o=float(r["opening_price"]), h=float(r["high_price"]),
                                                 l=float(r["low_price"]), c=float(r["trade_price"])) for r in rows}

def daterange(start, end, bars):
    return sorted(d for d in bars if start <= d <= end)

def entry_ok(sig, gap_min):
    return (sig["direction"] == 1 and (sig["support"] or 0) >= 2
            and sig["gap_pct"] is not None and sig["gap_pct"] >= gap_min)

def short_ok(sig, gap_min):
    return (sig["direction"] == -1 and (sig["support"] or 0) >= 2
            and sig["gap_pct"] is not None and sig["gap_pct"] <= -gap_min)

def run(bars, sigs, days, gap_min=1.0, stop=0.07, max_hold=20, allow_short=False,
        exit_on_flip=True, target_exit=True):
    eq, peak, mdd = 1.0, 1.0, 0.0
    curve, trades, in_market = {}, [], set()
    pos = None
    for j, d in enumerate(days):
        b = bars[d]
        prev = sigs.get(days[j - 1]) if j > 0 else None
        held_today = pos is not None
        if pos is not None:
            side, ep, tgt, sp = pos["side"], pos["raw_entry_px"], pos["target"], pos["stop"]
            exit_raw = None; reason = None
            held = j - pos["entry_index"]
            if side == 1:
                if sp is not None and b["o"] <= sp: exit_raw, reason = b["o"], "stop_gap"
                elif sp is not None and b["l"] <= sp: exit_raw, reason = sp, "stop"
                elif target_exit and tgt is not None and b["o"] >= tgt: exit_raw, reason = b["o"], "target_gap"
                elif target_exit and tgt is not None and b["h"] >= tgt: exit_raw, reason = tgt, "target"
            else:
                if sp is not None and b["o"] >= sp: exit_raw, reason = b["o"], "stop_gap"
                elif sp is not None and b["h"] >= sp: exit_raw, reason = sp, "stop"
                elif target_exit and tgt is not None and b["o"] <= tgt: exit_raw, reason = b["o"], "target_gap"
                elif target_exit and tgt is not None and b["l"] <= tgt: exit_raw, reason = tgt, "target"
            if exit_raw is None and held >= max_hold:
                exit_raw, reason = b["c"], "max_hold"
            if exit_raw is None and held >= 1 and exit_on_flip and prev is not None:
                flip = (prev["direction"] == -1) if side == 1 else (prev["direction"] == 1)
                if flip: exit_raw, reason = b["o"], "flip"
            if exit_raw is None and j == len(days) - 1:
                exit_raw, reason = b["c"], "period_end"
            if exit_raw is not None:
                # entry_px already includes the entry fee; apply the exit fee here.
                gross = side * (exit_raw / pos["raw_entry_px"] - 1)
                net = (1 + gross) * (1 - FEE) ** 2 - 1
                eq *= (1 + net)
                trades.append(dict(side=side, entry_day=pos["entry_day"], exit_day=d,
                                   entry_px=round(pos["raw_entry_px"], 2), exit_px=round(exit_raw, 2),
                                   reason=reason, held=held, ret_pct=round(net * 100, 4),
                                   target=pos["target"], gap_at_entry=pos["gap_at_entry"]))
                pos = None
        if held_today:
            in_market.add(d)
        mark = eq * (1 + pos["side"] * (b["c"] / pos["raw_entry_px"] - 1)) if pos is not None else eq
        curve[d] = mark
        peak = max(peak, mark)
        mdd = max(mdd, 1 - mark / peak)
        if pos is None and prev is not None and j < len(days) - 1:
            long_sig, short_sig = entry_ok(prev, gap_min), (allow_short and short_ok(prev, gap_min))
            if long_sig or short_sig:
                side = 1 if long_sig else -1
                ep = b["o"]
                tgt = prev["target_krw"]
                sp = ep * (1 - stop) if side == 1 else ep * (1 + stop)
                if tgt is not None and ((side == 1 and tgt <= ep) or (side == -1 and tgt >= ep)):
                    tgt = None
                pos = dict(side=side, entry_day=d, entry_index=j, raw_entry_px=ep,
                           target=tgt, stop=sp, gap_at_entry=prev["gap_pct"])
    return dict(curve=curve, trades=trades, final=curve[days[-1]] if days else 1.0,
                mdd=mdd, exposure=len(in_market) / max(1, len(days)), in_market=in_market)

def buy_hold(bars, days, only=None):
    """Buy&hold. With `only`, hold each consecutive run of those days (buy the first open,
    sell the last close of the run) and stay in cash between runs, so exposure matches
    the strategy being tested."""
    eq, curve, peak, mdd = 1.0, {}, 1.0, 0.0
    ep = None
    for k, d in enumerate(days):
        b = bars[d]
        in_mkt = True if only is None else (d in only)
        if ep is None and in_mkt:
            ep = b["o"] * (1 + FEE)
        if ep is not None:
            mark = eq * (b["c"] * (1 - FEE)) / ep
        else:
            mark = eq
        if ep is not None and not in_mkt:
            # the run ended yesterday: settle at yesterday's close and sit in cash today
            prev = bars[days[k - 1]]
            eq = eq * (prev["c"] * (1 - FEE)) / ep
            ep = None
            mark = eq
        curve[d] = mark
        peak = max(peak, mark); mdd = max(mdd, 1 - mark / peak)
    return dict(curve=curve, trades=[], final=(curve[days[-1]] if days else 1.0), mdd=mdd,
                exposure=1.0 if only is None else len(only) / len(days))

def metrics(res, days):
    tr = res["trades"]
    wins = [t for t in tr if t["ret_pct"] > 0]
    losses = [t for t in tr if t["ret_pct"] <= 0]
    gp = sum(t["ret_pct"] for t in wins); gl = -sum(t["ret_pct"] for t in losses)
    years = len(days) / 365.25
    total = res["final"] - 1
    cagr = (res["final"] ** (1 / years) - 1) if years > 0 and res["final"] > 0 else None
    return dict(days=len(days), total_return_pct=round(total * 100, 2),
                cagr_pct=round(cagr * 100, 2) if cagr is not None else None,
                mdd_pct=round(res["mdd"] * 100, 2), trades=len(tr),
                win_rate_pct=round(100 * len(wins) / len(tr), 1) if tr else None,
                avg_win_pct=round(st.mean([t["ret_pct"] for t in wins]), 2) if wins else None,
                avg_loss_pct=round(st.mean([t["ret_pct"] for t in losses]), 2) if losses else None,
                payoff=round(st.mean([t["ret_pct"] for t in wins]) / abs(st.mean([t["ret_pct"] for t in losses])), 2) if wins and losses else None,
                profit_factor=round(gp / gl, 2) if gl > 0 else None,
                avg_hold_days=round(st.mean([t["held"] for t in tr]), 1) if tr else None,
                exposure_pct=round(res["exposure"] * 100, 1),
                exits={k: sum(1 for t in tr if t["reason"].startswith(k)) for k in ("target", "stop", "flip", "max_hold", "period_end")},
                mean_trade_pct=round(st.mean([t["ret_pct"] for t in tr]), 3) if tr else None,
                sum_trade_pct=round(sum(t["ret_pct"] for t in tr), 2) if tr else 0.0)

def evaluate(bars, sigs, days, **kw):
    res = run(bars, sigs, days, **kw)
    m = metrics(res, days)
    m["same_exposure_bh_pct"] = round((buy_hold(bars, days, only=res["in_market"])["final"] - 1) * 100, 2)
    m["curve"] = {d: round(v, 6) for d, v in res["curve"].items()}
    m["trades_detail"] = res["trades"]
    return m

def main():
    signals = json.load(open("signals.json"))
    out = {"config": dict(fee_per_side=FEE, gap_min_pct=1.0, stop_pct=-7, max_hold_days=20,
                          execution="signal at close i -> fill at open i+1; inside a day the stop is checked before the target",
                          periods=PERIODS)}
    for coin in ("BTC", "ETH"):
        bars = load_bars(coin)
        sigs = {r["day"]: r for r in signals[coin]}
        out[coin] = {}
        for per, (s0, s1) in PERIODS.items():
            days = daterange(s0, s1, bars)
            block = {"buy_and_hold": buy_hold(bars, days)}
            block["buy_and_hold"].pop("in_market", None)
            bh = block["buy_and_hold"]
            block["buy_and_hold"] = {k: (v if k != "curve" else {d: round(x, 6) for d, x in v.items()}) for k, v in bh.items()}
            block["buy_and_hold"].update(metrics(dict(trades=[], final=bh["final"], mdd=bh["mdd"], exposure=1.0), days))
            for tag in ("v5", "v6"):
                block[tag] = evaluate(bars, {d: sigs[d][tag] for d in sigs}, days)
            block["v5_both"] = evaluate(bars, {d: sigs[d]["v5"] for d in sigs}, days, allow_short=True)
            block["v6_both"] = evaluate(bars, {d: sigs[d]["v6"] for d in sigs}, days, allow_short=True)
            block["v5_anytarget"] = evaluate(bars, {d: sigs[d]["v5"] for d in sigs}, days, gap_min=0.0)
            block["v6_anytarget"] = evaluate(bars, {d: sigs[d]["v6"] for d in sigs}, days, gap_min=0.0)
            out[coin][per] = block
    json.dump(out, open("results_full.json", "w"), indent=1)
    for coin in ("BTC", "ETH"):
        print("=" * 90); print(coin)
        for per in ("val", "test", "full"):
            print(" --", per)
            for k in ("buy_and_hold", "v5", "v6", "v5_anytarget", "v6_anytarget", "v5_both", "v6_both"):
                m = out[coin][per][k]
                print("  %-13s tot %8s%% cagr %7s%% mdd %6s%% n=%3s win %5s pf %5s payoff %5s hold %5s exp %5s%% sameExp %8s%%" % (
                    k, m["total_return_pct"], m["cagr_pct"], m["mdd_pct"], m["trades"], m["win_rate_pct"],
                    m["profit_factor"], m["payoff"], m["avg_hold_days"], m["exposure_pct"],
                    m.get("same_exposure_bh_pct", "n/a")))

if __name__ == "__main__":
    main()
