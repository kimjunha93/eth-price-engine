"""V7.1 = V7(E1) long-only + 감쇠 1.00 50% 분할익절 — 사전등록 대조 백테스트.

Frozen design: work/backtest-sim/v71_split_tp_prereg.md (written before any number was computed).

Baseline  V7      : F2&F4 state (USDT close) -> 100% at the next open; 100% out at the next open
                    once the state is false (E1, 0 parameters).
Candidate V7.1    : same entries/exits, plus: while holding, if the damping-1.00 confluence LONG
                    target fixed at the signal day is touched -> sell 50% there; the remaining 50%
                    exits on the V7 rule. No second split inside one trade.

Venues
  spot : Upbit KRW dailies, USDT signal close i -> KRW open i+1, round trip 0.20% primary
         (per side 0.10% = fee 0.05 + slippage 0.05, the published V7 basis) and 0.10% sensitivity
  fut  : Binance USDT dailies, USDT open i+1, 1x notional, round trip 0.20% primary
         (0.16 / 0.12 sensitivity) + real Binance UM 8h funding on every held day (long pays)

Accounting: each trade is sized on the equity at its entry (base_eq). A closed leg contributes
w*net to that base, exactly as if half the equity were sold and the rest marked at cost-free
market value. Final equity of a trade = base*(1+sum(w*net)), which is the exact split accounting
(two half-notional exits = additive, not compounded).
"""
import hashlib
import json
import math
import pathlib
import statistics as st
import sys

BST = pathlib.Path(__file__).resolve().parent
REPO = BST.parents[1]
sys.path.insert(0, str(BST))
sys.path.insert(0, str(REPO))
import v7_proto as vp                 # noqa: E402  (published V7 engine, I-0 cross-check)
import futures_v7_damping as fvd      # noqa: E402  (targets, funding, published V7L numbers)

COINS = ("BTC", "ETH")
PERIODS = {
    "val": ("2023-08-26", "2025-04-16"),
    "test": ("2025-04-17", "2026-12-08"),
    "full": ("2023-08-26", "2026-12-08"),
    "y2026": ("2026-01-01", "2026-12-08"),
}
MODES = ("V7", "V7.1")
VENUES = ("spot", "fut")
RT_PRIMARY = 0.0020
RT_SENS = {"spot": (0.0010, 0.0015, 0.0020), "fut": (0.0012, 0.0016, 0.0020)}
SPLIT_W = 0.5


# ------------------------------------------------------------------ engine
def run(bars, days, dirs, targets=None, mode="V7", leg_mult=1.0, fund=None,
        mark_after_entry=True):
    n = len(days)
    eq = 1.0
    curve, in_market, trades, legs_out = {}, set(), [], []
    peak, mdd = 1.0, 0.0
    pos, exit_day = None, None
    viol = dict(same_day_reentry=0, entry_not_next_bar=0, entry_px_mismatch=0,
                exit_before_entry=0, long_while_state_false=0, leg_weight_sum=0)
    tags = dict(target_hit=0, target_open=0, target_intraday=0, target_passed_at_entry=0,
                no_target=0, split_same_day=0, funding_missing_days=0)

    def fund_sum(j_in, j_out, at_open):
        if fund is None:
            return 0.0, 0, 0
        end = j_out if at_open else j_out + 1
        tot, nd, miss = 0.0, 0, 0
        for k in range(j_in, end):
            rec = (fund or {}).get(days[k])
            if not rec or not rec.get("n"):
                miss += 1
                continue
            tot += rec["r"]
            nd += 1
        return tot, nd, miss

    def book_leg(px, reason, j, d, at_open, w):
        nonlocal eq, pos, exit_day
        p = pos
        gross = px / p["entry_px"] - 1.0
        fs, nd, miss = fund_sum(p["entry_index"], j, at_open)
        tags["funding_missing_days"] += miss
        net = (1.0 + gross) * leg_mult * (1.0 - fs) - 1.0
        p["contrib"] += w * net
        p["remaining"] = p["remaining"] - w
        leg = dict(side=1, w=w, signal_day=p["signal_day"], entry_day=p["entry_day"], exit_day=d,
                   entry_px=p["entry_px"], exit_px=px, reason=reason, held=j - p["entry_index"],
                   gross_pct=gross * 100.0, funding_pct=-fs * 100.0, funding_days=nd,
                   ret_pct=net * 100.0, weighted_pct=w * net * 100.0, leg_mult=leg_mult,
                   base_eq=p["base_eq"])
        legs_out.append(leg)
        p["legs"].append(leg)
        if p["remaining"] <= 1e-9:
            if abs(sum(x["w"] for x in p["legs"]) - 1.0) > 1e-9:
                viol["leg_weight_sum"] += 1
            tr = dict(signal_day=p["signal_day"], entry_day=p["entry_day"], exit_day=d,
                      entry_index=p["entry_index"], exit_index=j, entry_px=p["entry_px"],
                      exit_px=px, target_px=p["target_px"], target_pct=p["target_pct"],
                      reached_target=p["reached"], ret_pct=p["contrib"] * 100.0,
                      held=j - p["entry_index"], base_eq=p["base_eq"],
                      reasons=[x["reason"] for x in p["legs"]],
                      w_sum=sum(x["w"] for x in p["legs"]))
            eq = p["base_eq"] * (1.0 + p["contrib"])
            trades.append(tr)
            pos = None
            exit_day = d

    def mark_day(d, b):
        nonlocal peak, mdd
        if pos is not None:
            mark = pos["base_eq"] * (1.0 + pos["contrib"]
                                     + pos["remaining"] * (b["c"] / pos["entry_px"] - 1.0))
        else:
            mark = eq
        curve[d] = mark
        peak = max(peak, mark)
        mdd = max(mdd, 1.0 - mark / peak)

    for j, d in enumerate(days):
        b = bars[d]
        prev = days[j - 1] if j > 0 else None
        s_prev = dirs.get(prev, 0) if prev is not None else 0
        held_today = pos is not None

        # ---------------- exits (data known before this bar) ----------------
        if pos is not None:
            if prev is not None and s_prev != 1:
                book_leg(b["o"], "trend", j, d, True, pos["remaining"])
            elif pos["live"] is not None and b["o"] >= pos["live"]:
                pos["reached"] = True
                tags["target_hit"] += 1
                tags["target_open"] += 1
                if j == pos["entry_index"]:
                    tags["split_same_day"] += 1
                pos["live"] = None               # one split per trade, never re-split
                book_leg(b["o"], "target_open", j, d, True, SPLIT_W)
            elif pos["live"] is not None and b["h"] >= pos["live"]:
                pos["reached"] = True
                tags["target_hit"] += 1
                tags["target_intraday"] += 1
                if j == pos["entry_index"]:
                    tags["split_same_day"] += 1
                px_t = pos["live"]
                pos["live"] = None
                book_leg(px_t, "target", j, d, False, SPLIT_W)
            if pos is not None and j == n - 1:
                book_leg(b["c"], "period_end", j, d, False, pos["remaining"])

        if pos is not None or held_today:
            in_market.add(d)

        if not mark_after_entry:
            mark_day(d, b)

        # ---------------- entry ----------------
        if pos is None and prev is not None and j < n - 1 and exit_day != d and s_prev == 1:
            ep = b["o"]
            tgt, tpct = None, None
            if mode == "V7.1":
                tg = (targets or {}).get(prev)
                if tg and tg["side"] == 1:
                    if tg["t"] > ep:
                        tgt, tpct = tg["t"], (tg["t"] / ep - 1.0) * 100.0
                    else:
                        tags["target_passed_at_entry"] += 1
                else:
                    tags["no_target"] += 1
            pos = dict(signal_day=prev, entry_day=d, entry_index=j, entry_px=ep, base_eq=eq,
                       remaining=1.0, contrib=0.0, target_px=tgt, live=tgt, target_pct=tpct,
                       reached=False, legs=[])
            in_market.add(d)
            # the entry bar itself can touch the target
            if tgt is not None and b["h"] >= tgt:
                pos["reached"] = True
                tags["target_hit"] += 1
                tags["target_intraday"] += 1
                tags["split_same_day"] += 1
                pos["live"] = None
                book_leg(tgt, "target", j, d, False, SPLIT_W)

        if mark_after_entry:
            mark_day(d, b)

    # ---------------- book checks ----------------
    idx = {d: k for k, d in enumerate(days)}
    for a, b2 in zip(trades, trades[1:]):
        if a["exit_day"] == b2["entry_day"]:
            viol["same_day_reentry"] += 1
    for t in trades:
        if t["entry_index"] != idx[t["signal_day"]] + 1:
            viol["entry_not_next_bar"] += 1
        if t["exit_index"] < t["entry_index"]:
            viol["exit_before_entry"] += 1
        if t["entry_px"] != bars[t["entry_day"]]["o"]:
            viol["entry_px_mismatch"] += 1
    for lg in legs_out:
        exp = ((1.0 + lg["gross_pct"] / 100.0) * lg["leg_mult"]
               * (1.0 + lg["funding_pct"] / 100.0) - 1.0) * 100.0
        if abs(exp - lg["ret_pct"]) > 1e-9:
            viol["cost_formula"] = viol.get("cost_formula", 0) + 1
    prod = 1.0
    for t in trades:
        prod *= (1.0 + t["ret_pct"] / 100.0)
    return dict(curve=curve, trades=trades, legs=legs_out,
                final=curve[days[-1]] if days else 1.0, mdd=mdd,
                exposure=len(in_market) / max(1, len(days)), in_market=in_market,
                product=prod, final_eq=eq, viol=viol, tags=tags)


# ----------------------------------------------------------------- metrics
def metrics(res, days, bars, leg_mult, fund=None):
    tr_ = res["trades"]
    legs = res["legs"]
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
    bh = fvd.buy_hold(bars, days, cost=1.0 - leg_mult) if leg_mult < 1 else None
    exits = {}
    for lg in legs:
        k = lg["reason"].split("_")[0]
        exits[k] = exits.get(k, 0) + 1
    reached = [t for t in tr_ if t["reached_target"]]
    top = sorted([t["ret_pct"] for t in tr_], reverse=True)
    return dict(
        total_return_pct=round(total * 100, 2),
        cagr_pct=round(cagr * 100, 2) if cagr is not None else None,
        mdd_pct=round(res["mdd"] * 100, 2),
        sharpe=round(sharpe, 2) if sharpe is not None else None,
        calmar=round(calmar, 2) if calmar is not None else None,
        trades=len(tr_), legs=len(legs),
        win_rate_pct=round(100 * len(wins) / len(tr_), 1) if tr_ else None,
        payoff=round(st.mean([t["ret_pct"] for t in wins]) / abs(st.mean([t["ret_pct"] for t in losses])), 2)
        if (wins and losses) else None,
        profit_factor=round(gp / gl, 2) if gl > 0 else None,
        mean_trade_pct=round(st.mean([t["ret_pct"] for t in tr_]), 3) if tr_ else None,
        sum_trade_pct=round(sum(t["ret_pct"] for t in tr_), 2) if tr_ else 0.0,
        avg_hold_days=round(st.mean([t["held"] for t in tr_]), 1) if tr_ else None,
        exposure_pct=round(res["exposure"] * 100, 1),
        best_trade_pct=round(top[0], 2) if top else None,
        top3_sum_pct=round(sum(top[:3]), 2) if top else None,
        funding_total_pct=round(sum(lg["funding_pct"] * lg["w"] for lg in legs), 2),
        split_leg_share_pct=round(100.0 * sum(lg["w"] for lg in legs if lg["reason"].startswith("target"))
                                  / max(1e-12, sum(lg["w"] for lg in legs)), 1),
        reached_trades=len(reached),
        reached_rate_pct=round(100 * len(reached) / len(tr_), 1) if tr_ else None,
        reached_ret_mean_pct=round(st.mean([t["ret_pct"] for t in reached]), 3) if reached else None,
        first_half_pct=round(sum(lg["weighted_pct"] for lg in legs if lg["reason"].startswith("target")), 2),
        second_half_pct=round(sum(lg["weighted_pct"] for lg in legs if not lg["reason"].startswith("target")), 2),
        exits=exits,
        tags={k: v for k, v in res["tags"].items() if k != "funding_missing_days"},
        funding_missing_days=res["tags"]["funding_missing_days"],
        bh_pct=round((bh["final"] - 1) * 100, 2) if bh else None,
        bh_mdd_pct=round(bh["mdd"] * 100, 2) if bh else None,
        viol=res["viol"],
        curve={d: round(v, 6) for d, v in res["curve"].items()},
    )


# -------------------------------------------------------------- comparison
def paired(base_res, cand_res):
    """Same-entry paired comparison (compounding makes total sums approximate)."""
    bmap = {t["entry_day"]: t for t in base_res["trades"]}
    rows = []
    for t in cand_res["trades"]:
        b = bmap.get(t["entry_day"])
        if b is None:
            continue
        rows.append(dict(entry_day=t["entry_day"], exit_day_b=b["exit_day"], exit_day_c=t["exit_day"],
                         base_pct=round(b["ret_pct"], 3), cand_pct=round(t["ret_pct"], 3),
                         delta_pct=round(t["ret_pct"] - b["ret_pct"], 3),
                         target_pct=None if t["target_pct"] is None else round(t["target_pct"], 2),
                         reached=t["reached_target"], held_b=b["held"], held_c=t["held"]))
    r = [x for x in rows if x["reached"]]
    nr = [x for x in rows if not x["reached"]]
    return dict(
        matched=len(rows),
        reached=dict(n=len(r), base_sum=round(sum(x["base_pct"] for x in r), 2),
                     cand_sum=round(sum(x["cand_pct"] for x in r), 2),
                     delta_sum=round(sum(x["delta_pct"] for x in r), 2),
                     mean_delta=round(st.mean([x["delta_pct"] for x in r]), 3) if r else None,
                     wins_helped=sum(1 for x in r if x["delta_pct"] > 0),
                     wins_hurt=sum(1 for x in r if x["delta_pct"] < 0)),
        not_reached=dict(n=len(nr), base_sum=round(sum(x["base_pct"] for x in nr), 2),
                         cand_sum=round(sum(x["cand_pct"] for x in nr), 2),
                         delta_sum=round(sum(x["delta_pct"] for x in nr), 2)),
        rows=rows,
    )


def rebase_targets(coin, M, KRW):
    """The confluence target is a USDT price. For the KRW venue the same *percentage* distance is
    carried onto the KRW series at the signal day's own KRW/USDT implied rate:
    target_krw = target_usdt * (KRW close_i / USDT close_i). Venue-invariant distance, own price path."""
    out = {}
    for d, tg in M[coin]["targets"].items():
        if d not in KRW[coin]:
            continue
        kc, uc = KRW[coin][d]["c"], M[coin]["bars"][d]["c"]
        out[d] = dict(tg, t=tg["t"] * (kc / uc))
    return out


# --------------------------------------------------------------- integrity
def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def poison_rows(coin, T, factor=3.0):
    rows = json.load(open(BST / "data" / ("Binance_%sUSDT_1d.json" % coin)))
    out = []
    for r in rows:
        r2 = dict(r)
        if r["candle_date_time_utc"][:10] > T:
            for k in ("opening_price", "high_price", "low_price", "trade_price"):
                r2[k] = float(r[k]) * factor
        out.append(r2)
    return out


def poison_krw(coin, T, factor=3.0):
    rows = json.load(open(vp.KRW_DIR / ("%s_days.json" % coin)))
    out = []
    for r in rows:
        r2 = dict(r)
        if r["candle_date_time_utc"][:10] > T:
            for k in ("opening_price", "high_price", "low_price", "trade_price"):
                r2[k] = float(r[k]) * factor
        out.append(r2)
    return out


def sig_map(M, coin, T, targets):
    out = {}
    for d in M[coin]["days"]:
        if d > T:
            continue
        out[d] = (M[coin]["dirs"].get(d, 0), targets.get(d))
    return out


def trades_key(res, T):
    return [(t["entry_day"], t["exit_day"], round(t["entry_px"], 6), round(t["exit_px"], 6),
             tuple(t["reasons"]), round(t["ret_pct"], 6))
            for t in res["trades"] if t["exit_day"] < T]


def main():
    watch = [str(BST / "data" / ("Binance_%sUSDT_1d.json" % c)) for c in COINS] + \
            [str(BST / "data" / "funding" / ("%sUSDT_8h.json" % c)) for c in COINS] + \
            [str(vp.KRW_DIR / ("%s_days.json" % c)) for c in COINS] + [__file__]
    h0 = {p: sha256(p) for p in watch}

    M = fvd.market()
    KRW = {c: vp.krw_bars(c) for c in COINS}
    STATE = {}
    for c in COINS:
        feat = vp.usdt_features(c)
        STATE[c] = vp.state_series(feat, "v7", c)
    dirs_krw = {c: {d: (1 if STATE[c].get(d) else 0) for d in M[c]["days"]} for c in COINS}
    dir_mismatch = {c: sum(1 for d in M[c]["days"] if dirs_krw[c][d] != (1 if M[c]["dirs"].get(d, 0) == 1 else 0))
                    for c in COINS}
    TGT = {v: {} for v in VENUES}
    for c in COINS:
        TGT["spot"][c] = rebase_targets(c, M, KRW)
        TGT["fut"][c] = M[c]["targets"]
    MARKS = {"spot": False, "fut": True}   # each venue keeps its own published engine's mark convention

    out = dict(
        title="V7.1 (V7 롱온리 + 감쇠 1.00 50% 분할익절) 대조 백테스트",
        written="2026-12-10",
        prereg="work/backtest-sim/v71_split_tp_prereg.md",
        config=dict(round_trip_primary=RT_PRIMARY, rt_sens=RT_SENS, split=SPLIT_W,
                    periods=PERIODS, modes=list(MODES), venues=list(VENUES),
                    execution=dict(spot="USDT close i -> KRW open i+1",
                                   fut="USDT close i -> USDT open i+1"),
                    split_rule="damping-1.00 LONG confluence target fixed at signal day; "
                               "open>=target -> open fill, else high>=target -> target fill; "
                               "50% out once, remainder on V7 E1",
                    funding="Binance UM 8h archive, every held day, long pays positive"),
        meta={c: M[c]["lib"] for c in COINS},
        integrity={}, pair={}, results={})

    out["integrity"]["I0_signal_source"] = dict(krw_dirs_vs_f24_mismatch=dir_mismatch)

    # ---- I-0a: KRW baseline identical to published v7_proto
    i0a = {}
    for c in COINS:
        bars = KRW[c]
        i0a[c] = {}
        for per, (s0, s1) in PERIODS.items():
            days = sorted(d for d in bars if s0 <= d <= s1)
            mine = run(bars, days, dirs_krw[c], None, "V7", (1 - 0.0010) ** 2, None)
            ref = vp.run(bars, days, STATE[c], "E1")
            km = [(t["entry_day"], t["exit_day"]) for t in mine["trades"]]
            kr = [(t["entry_day"], t["exit_day"]) for t in ref["trades"]]
            i0a[c][per] = dict(mine_pct=round((mine["final"] - 1) * 100, 2),
                               v7proto_pct=round((ref["final"] - 1) * 100, 2),
                               trades_mine=len(km), trades_ref=len(kr),
                               identical=abs(mine["final"] - ref["final"]) < 1e-9 and km == kr)
    out["integrity"]["I0a_krw_baseline_vs_v7_proto"] = i0a

    # ---- I-0b: USDT baseline identical to published futures V7L
    fj = json.load(open(BST / "futures_v7_damping.json"))
    i0b = {}
    for c in COINS:
        i0b[c] = {}
        for per, (s0, s1) in PERIODS.items():
            days = sorted(d for d in M[c]["days"] if s0 <= d <= s1)
            mine = run(M[c]["bars"], days, M[c]["dirs"], None, "V7", 1 - RT_PRIMARY, M[c]["fund"])
            ref = fj["results"][c]["cells"]["V7L"][per]
            i0b[c][per] = dict(mine_pct=round((mine["final"] - 1) * 100, 2),
                               published_pct=ref["total_return_pct"],
                               mine_mdd=round(mine["mdd"] * 100, 2), published_mdd=ref["mdd_pct"],
                               trades_mine=len(mine["trades"]), trades_pub=ref["trades"],
                               ok=(abs((mine["final"] - 1) * 100 - ref["total_return_pct"]) < 0.02
                                   and len(mine["trades"]) == ref["trades"]))
    out["integrity"]["I0b_usdt_baseline_vs_futures_v7_damping"] = i0b

    # ---- main grid
    for venue in VENUES:
        out["results"][venue] = {}
        for c in COINS:
            bars = KRW[c] if venue == "spot" else M[c]["bars"]
            dirs = dirs_krw[c] if venue == "spot" else M[c]["dirs"]
            fund = None if venue == "spot" else M[c]["fund"]
            leg_mult = (1 - RT_PRIMARY / 2) ** 2 if venue == "spot" else 1 - RT_PRIMARY
            out["results"][venue][c] = {}
            for mode in MODES:
                cells = {}
                for per, (s0, s1) in PERIODS.items():
                    days = sorted(d for d in bars if s0 <= d <= s1)
                    res = run(bars, days, dirs, TGT[venue][c], mode, leg_mult, fund,
                              mark_after_entry=MARKS[venue])
                    cells[per] = metrics(res, days, bars, leg_mult, fund)
                    if per == "full":
                        cells["full"]["trades_detail"] = res["trades"]
                        cells["full"]["legs_detail"] = res["legs"]
                        cells["cost_sens"] = {}
                        for rt in RT_SENS[venue]:
                            lm = (1 - rt / 2) ** 2 if venue == "spot" else 1 - rt
                            r2 = run(bars, days, dirs, TGT[venue][c], mode, lm, fund,
                                     mark_after_entry=MARKS[venue])
                            cells["cost_sens"]["%.4f" % rt] = round((r2["final"] - 1) * 100, 2)
                out["results"][venue][c][mode] = cells

    # ---- paired comparison on the full period
    for venue in VENUES:
        for c in COINS:
            bars = KRW[c] if venue == "spot" else M[c]["bars"]
            dirs = dirs_krw[c] if venue == "spot" else M[c]["dirs"]
            fund = None if venue == "spot" else M[c]["fund"]
            leg_mult = (1 - RT_PRIMARY / 2) ** 2 if venue == "spot" else 1 - RT_PRIMARY
            days = sorted(d for d in bars if PERIODS["full"][0] <= d <= PERIODS["full"][1])
            rb = run(bars, days, dirs, TGT[venue][c], "V7", leg_mult, fund,
                     mark_after_entry=MARKS[venue])
            rc = run(bars, days, dirs, TGT[venue][c], "V7.1", leg_mult, fund,
                     mark_after_entry=MARKS[venue])
            out["pair"].setdefault(venue, {})[c] = paired(rb, rc)

    # ---- integrity I-1 / I-2 per cell (full period)
    chk = {}
    for venue in VENUES:
        for c in COINS:
            bars = KRW[c] if venue == "spot" else M[c]["bars"]
            dirs = dirs_krw[c] if venue == "spot" else M[c]["dirs"]
            fund = None if venue == "spot" else M[c]["fund"]
            leg_mult = (1 - RT_PRIMARY / 2) ** 2 if venue == "spot" else 1 - RT_PRIMARY
            days = sorted(d for d in bars if PERIODS["full"][0] <= d <= PERIODS["full"][1])
            for mode in MODES:
                res = run(bars, days, dirs, TGT[venue][c], mode, leg_mult, fund,
                          mark_after_entry=MARKS[venue])
                bad = 0
                for lg in res["legs"]:
                    exp = ((1.0 + lg["gross_pct"] / 100.0) * lg["leg_mult"]
                           * (1.0 + lg["funding_pct"] / 100.0) - 1.0) * 100.0
                    if abs(exp - lg["ret_pct"]) > 1e-12:
                        bad += 1
                chk["%s_%s_%s" % (venue, c, mode)] = dict(
                    trades=len(res["trades"]), legs=len(res["legs"]),
                    formula_mismatch=bad,
                    final_eq_product_ok=abs(res["product"] - res["final_eq"]) < 1e-9
                    and abs(res["final_eq"] - res["final"]) < 1e-9,
                    viol=res["viol"])
    out["integrity"]["I1_I2_execution_cost"] = chk

    # ---- I-3 poison: bars after T x3 must not move signals, targets or closed trades <= T
    i3 = {}
    for T in ("2025-04-16", "2026-03-31"):
        M1 = fvd.market(rows_override={c: poison_rows(c, T) for c in COINS})
        KRW1 = {c: vp.krw_bars(c, poison_krw(c, T)) for c in COINS}
        dirs_krw_T = {}
        for c in COINS:
            urows = [r for r in json.load(open(BST / "data" / ("Binance_%sUSDT_1d.json" % c)))
                     if r["candle_date_time_utc"][:10] <= T]
            st_t = vp.state_series(vp.usdt_features(c, urows), "v7", c)
            dirs_krw_T[c] = {d: (1 if st_t.get(d) else 0) for d in KRW1[c]}
        TGT1 = {v: {} for v in VENUES}
        for c in COINS:
            TGT1["spot"][c] = rebase_targets(c, M1, KRW1)
            TGT1["fut"][c] = M1[c]["targets"]
        smis = 0
        n_days = 0
        rec = dict(cut=T, signal_target_days=0,
                   signal_target_mismatches=0,
                   library_cut_same=(M1["BTC"]["lib"]["a_day"] == M["BTC"]["lib"]["a_day"]),
                   venues={})
        for venue in VENUES:
            rec["venues"][venue] = {}
            for c in COINS:
                bars0 = KRW[c] if venue == "spot" else M[c]["bars"]
                bars1 = KRW1[c] if venue == "spot" else M1[c]["bars"]
                dirs0 = dirs_krw[c] if venue == "spot" else M[c]["dirs"]
                dirs1 = dirs_krw_T[c] if venue == "spot" else M1[c]["dirs"]
                fund0 = None if venue == "spot" else M[c]["fund"]
                fund1 = None if venue == "spot" else M1[c]["fund"]
                leg_mult = (1 - RT_PRIMARY / 2) ** 2 if venue == "spot" else 1 - RT_PRIMARY
                d0 = sorted(d for d in bars0 if PERIODS["full"][0] <= d <= T)
                d1 = sorted(d for d in bars1 if PERIODS["full"][0] <= d <= T)
                a0 = sig_map(M, c, T, TGT[venue][c])
                a1 = sig_map(M1, c, T, TGT1[venue][c])
                bm = sum(1 for d in a0 if a0[d] != a1.get(d))
                rec["signal_target_days"] += len(a0)
                rec["signal_target_mismatches"] += bm
                smis += bm
                row = {}
                for mode in MODES:
                    r0 = run(bars0, d0, dirs0, TGT[venue][c], mode, leg_mult, fund0,
                             mark_after_entry=MARKS[venue])
                    r1 = run(bars1, d1, dirs1, TGT1[venue][c], mode, leg_mult, fund1,
                             mark_after_entry=MARKS[venue])
                    k0, k1 = trades_key(r0, T), trades_key(r1, T)
                    row[mode] = dict(trades=len(k0), mismatches=sum(1 for a, b in zip(k0, k1) if a != b),
                                     length_equal=len(k0) == len(k1))
                rec["venues"][venue][c] = row
        i3[T] = rec
        print("poison", T, smis, flush=True)
    out["integrity"]["I3_poison"] = i3

    # ---- I-4 determinism
    det = {}
    for c in COINS:
        days = sorted(d for d in M[c]["days"] if PERIODS["full"][0] <= d <= PERIODS["full"][1])
        a = run(M[c]["bars"], days, M[c]["dirs"], TGT["fut"][c], "V7.1", 1 - RT_PRIMARY, M[c]["fund"])
        b = run(M[c]["bars"], days, M[c]["dirs"], TGT["fut"][c], "V7.1", 1 - RT_PRIMARY, M[c]["fund"])
        det[c] = abs(a["final"] - b["final"]) < 1e-15 and a["trades"] == b["trades"]
    out["integrity"]["I4_determinism"] = det

    h1 = {p: sha256(p) for p in watch}
    out["integrity"]["I5_hashes"] = dict(before=h0, after=h1, unchanged=h0 == h1)

    json.dump(out, open(BST / "v71_split_tp_results.json", "w"), indent=1)

    for venue in VENUES:
        print("=" * 128)
        print(venue.upper())
        for c in COINS:
            for mode in MODES:
                cells = []
                for per in ("val", "test", "full", "y2026"):
                    m = out["results"][venue][c][mode][per]
                    cells.append("%8s%%(mdd%5s,cal%5s,n%3d,wr%5s,exp%4s)" % (
                        m["total_return_pct"], m["mdd_pct"], m["calmar"], m["trades"],
                        m["win_rate_pct"], m["exposure_pct"]))
                print("%-4s %-5s %s" % (c, mode, " ".join(cells)))
            p = out["pair"][venue][c]
            print("%-4s pair reached=%d delta_sum=%s (helped %d / hurt %d) not=%d" % (
                c, p["reached"]["n"], p["reached"]["delta_sum"],
                p["reached"]["wins_helped"], p["reached"]["wins_hurt"],
                p["not_reached"]["n"]))
    print("wrote v71_split_tp_results.json")


if __name__ == "__main__":
    main()
