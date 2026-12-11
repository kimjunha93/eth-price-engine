"""Pre-registered ATR(14) trailing-stop exit test (see trailing_prereg.md).

Entry/execution identical to baseline (V6-USDT support>=2 long, gap>=1%,
signal at close i -> fill at open i+1, fee 0.05%/side). Only the exit rule changes.

Two fill engines:
  no_same_day=True  (PRIMARY) a new position can only be opened when the account was already
                    flat before that day's open. Prevents the shipped engine's artefact where a
                    position exits at the target intraday and re-buys at the same day's open.
  no_same_day=False shipped `backtest.run` behaviour, kept for cross-check.
  With k=None and use_target=True both engines reproduce backtest.evaluate exactly.

Writes trailing_results.json.
"""
import json
import backtest as bt

FEE = bt.FEE
PERIODS = bt.PERIODS
ATR_N = 14
KS = (1.5, 2.0, 2.5, 3.0)


def atr_map(bars):
    """Wilder ATR(14) on KRW daily bars, point-in-time (uses closes up to day t)."""
    days = sorted(bars)
    tr = []
    for i, d in enumerate(days):
        b = bars[d]
        if i == 0:
            tr.append(b["h"] - b["l"])
        else:
            pc = bars[days[i - 1]]["c"]
            tr.append(max(b["h"] - b["l"], abs(b["h"] - pc), abs(b["l"] - pc)))
    out = {}
    if len(days) > ATR_N:
        a = sum(tr[:ATR_N]) / ATR_N
        out[days[ATR_N - 1]] = a
        for i in range(ATR_N, len(days)):
            a = (a * (ATR_N - 1) + tr[i]) / ATR_N
            out[days[i]] = a
    return out


def run(bars, sigs, days, atr=None, k=None, gap_min=1.0, hard_stop=0.07, max_hold=20,
        exit_on_flip=True, use_target=True, no_same_day=True):
    eq, peak, mdd = 1.0, 1.0, 0.0
    curve, trades, in_market = {}, [], set()
    pos = None
    exit_day = None
    n = len(days)
    for j, d in enumerate(days):
        b = bars[d]
        prev = sigs.get(days[j - 1]) if j > 0 else None
        held_today = pos is not None
        if pos is not None:
            exit_raw = None; reason = None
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
                net = (1 + gross) * (1 - FEE) ** 2 - 1
                eq *= (1 + net)
                trades.append(dict(entry_day=pos["entry_day"], exit_day=d,
                                   entry_px=round(pos["raw_entry_px"], 2), exit_px=round(exit_raw, 2),
                                   reason=reason, held=held, ret_pct=round(net * 100, 4),
                                   gap_at_entry=pos["gap_at_entry"],
                                   atr_pct=round(100 * pos["atr_at_entry"] / pos["raw_entry_px"], 2)
                                   if pos["atr_at_entry"] else None))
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
                pos = dict(entry_day=d, entry_index=j, raw_entry_px=ep, target=tgt,
                           hard_stop=hard,
                           trail_stop=trail_stop if trail_stop is not None else -1e18,
                           running_max=ep, stop=stop, stop_reason=stop_reason,
                           gap_at_entry=prev["gap_pct"], atr_at_entry=a_entry)
    return dict(curve=curve, trades=trades, final=curve[days[-1]] if days else 1.0,
                mdd=mdd, exposure=len(in_market) / max(1, len(days)), in_market=in_market)


def evaluate(bars, sigs, days, **kw):
    res = run(bars, sigs, days, **kw)
    m = bt.metrics(res, days)
    m["exits"] = {}
    for t in res["trades"]:
        key = t["reason"].replace("_gap", "")
        m["exits"][key] = m["exits"].get(key, 0) + 1
    m["same_exposure_bh_pct"] = round((bt.buy_hold(bars, days, only=res["in_market"])["final"] - 1) * 100, 2)
    m["curve"] = {d: round(v, 6) for d, v in res["curve"].items()}
    m["trades_detail"] = res["trades"]
    return m


def grid():
    """All 16 pre-registered structural cells: k x flip x time cut (target always removed)."""
    rows = []
    for k in KS:
        for flip in (True, False):
            for hold in (20, None):
                rows.append(dict(id="T%.1f|flip=%s|hold=%s" % (k, "exit" if flip else "hold",
                                                               hold if hold else "none"),
                                 k=k, use_target=False, exit_on_flip=flip, max_hold=hold))
    return rows


def r(m, keys):
    return {k: m[k] for k in keys}


KEEP = ("total_return_pct", "cagr_pct", "mdd_pct", "trades", "win_rate_pct", "avg_win_pct",
        "avg_loss_pct", "payoff", "profit_factor", "avg_hold_days", "exposure_pct",
        "same_exposure_bh_pct", "exits", "curve", "trades_detail", "mean_trade_pct")


def main():
    signals = json.load(open("signals.json"))
    out = dict(config=dict(fee_per_side=FEE, gap_min_pct=1.0, hard_stop_pct=-7, periods=PERIODS,
                           atr=ATR_N, atr_method="wilder ATR(14) on KRW daily bars, point-in-time",
                           trailing="stop_t = max(stop_{t-1}, running_max_high - k*ATR(14)_{t-1}), "
                                    "checked vs the day's low, gap fills at open",
                           entry="signal at close i -> fill at open i+1",
                           primary_engine=("no_same_day=True: no entry at the open of a day on which a "
                                           "position was already exited; applied to baseline and variants alike")),
               coins={})
    for coin in ("BTC", "ETH"):
        bars = bt.load_bars(coin)
        atr = atr_map(bars)
        sigs = {r_["day"]: r_ for r_ in signals[coin]}
        C = out["coins"][coin] = {}
        # 0) sanity: engine must equal the shipped baseline when k is None
        chk = {}
        for per, (s0, s1) in PERIODS.items():
            days = bt.daterange(s0, s1, bars)
            ref = bt.evaluate(bars, {d: sigs[d]["v6"] for d in sigs}, days)
            mine = evaluate(bars, {d: sigs[d]["v6"] for d in sigs}, days, no_same_day=False)
            chk[per] = dict(ref=ref["total_return_pct"], mine=mine["total_return_pct"],
                            same=ref["total_return_pct"] == mine["total_return_pct"])
        C["_sanity_vs_shipped"] = chk

        # 1) primary engine: baseline, 16-cell grid, diagnostics, V5 reference
        for tag in ("v6", "v5"):
            C[tag] = {}
            for per, (s0, s1) in PERIODS.items():
                days = bt.daterange(s0, s1, bars)
                ssig = {d: sigs[d][tag] for d in sigs}
                blk = C[tag].setdefault("BSL", {})
                blk[per] = r(evaluate(bars, ssig, days), KEEP)
                for cell in grid():
                    blk = C[tag].setdefault(cell["id"], {})
                    kw = {kk: vv for kk, vv in cell.items() if kk != "id"}
                    blk[per] = r(evaluate(bars, ssig, days, atr=atr, **kw), KEEP)
        # V5 needs only the 4 primary cells + baseline to keep the file small
        for vid in list(C["v5"].keys()):
            if vid != "BSL" and "flip=exit|hold=20" not in vid:
                C["v5"].pop(vid)

        # 2) diagnostics on the primary engine
        C["diag"] = {}
        for per, (s0, s1) in PERIODS.items():
            days = bt.daterange(s0, s1, bars)
            ssig = {d: sigs[d]["v6"] for d in sigs}
            for name, kw in (("nohard_k2.0", dict(k=2.0, use_target=False, hard_stop=None, max_hold=None)),
                             ("nohard_k3.0", dict(k=3.0, use_target=False, hard_stop=None, max_hold=None)),
                             ("gap0_k2.0", dict(k=2.0, use_target=False, gap_min=0.0)),
                             ("gap0_k2.5", dict(k=2.5, use_target=False, gap_min=0.0))):
                C["diag"].setdefault(name, {})[per] = r(evaluate(bars, ssig, days, atr=atr, **kw), KEEP)
        # no signal at all: buy&hold and the flat 20-day hold on the same entry set
        C["bh"] = {}
        for per, (s0, s1) in PERIODS.items():
            days = bt.daterange(s0, s1, bars)
            bh = bt.buy_hold(bars, days)
            mm = bt.metrics(dict(trades=[], final=bh["final"], mdd=bh["mdd"], exposure=1.0), days)
            mm["curve"] = {d: round(v, 6) for d, v in bh["curve"].items()}
            C["bh"][per] = mm

        # 3) shipped-engine cross-check (baseline + 4 primary cells only)
        C["shipped"] = {}
        for per, (s0, s1) in PERIODS.items():
            days = bt.daterange(s0, s1, bars)
            ssig = {d: sigs[d]["v6"] for d in sigs}
            C["shipped"].setdefault("BSL", {})[per] = r(evaluate(bars, ssig, days, no_same_day=False), KEEP)
            for k in KS:
                C["shipped"].setdefault("T%.1f|flip=exit|hold=20" % k, {})[per] = r(
                    evaluate(bars, ssig, days, atr=atr, k=k, use_target=False, no_same_day=False), KEEP)
        print(coin, "done", flush=True)

    json.dump(out, open("trailing_results.json", "w"))

    for coin in ("BTC", "ETH"):
        print("=" * 108); print(coin, "V6 — primary engine")
        for vid in ["BSL"] + [c["id"] for c in grid()]:
            cells = []
            for per in ("val", "test", "full"):
                m = out["coins"][coin]["v6"][vid][per]
                cells.append("%8.1f%%(mdd%5.1f,n%3d)" % (m["total_return_pct"], m["mdd_pct"], m["trades"]))
            print("%-26s %s" % (vid, " ".join(cells)))


if __name__ == "__main__":
    main()
