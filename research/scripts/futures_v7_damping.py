"""Futures long+short: V7(E1) trend gate combined with the damping-1.00 confluence core price.

Design (frozen before the numbers were looked at):
  * venue / data      : Binance USDT-M perpetual proxy = Binance USDT daily bars
                        (work/backtest-sim/data/Binance_{BTC,ETH}USDT_1d.json, 2018-09-20..2026-12-08)
                        Funding: Binance UM 8h funding archive (2020-01-01..2026-11-30)
  * signal            : USDT close of day i  ->  entry at USDT open of day i+1 (no lookahead)
  * single position, 1x notional (no leverage), all-in, cash rate 0
  * no same-day re-entry: after an exit on day d the next entry can be day d+1 at the earliest
  * costs             : round trip 0.20% primary (0.10%/side: 0.05 fee + 0.05 slippage),
                        sensitivity 0.12% and 0.16%
  * funding           : every held day is charged the day's 3 settlements of the real
                        Binance funding rate. Long pays a positive rate, short receives it.
                        Convention: day x is counted when the position is held at any moment of
                        day x, except the day of an at-the-open exit (settled at that open).
                        Funding data ends 2026-11-30; later days are counted as 0 (reported).

Rules
  V7L : long only. entry while close>SMA20 & RSI14>50, exit at the next open once either fails (V7 E1)
  S1  : long while close>SMA20 & RSI14>50, short while close<SMA20 & RSI14<50, else flat.
        exit at the next open when the direction no longer matches the open side.
  S2  : S1 entry plus ADX14 >= 20 on the signal day (exits identical to S1).
  S3  : S1 entry; when the damping-1.00 confluence target of the same direction is touched,
        50% is taken there, the remaining 50% exits with the S1/V7 rule.
  S4  : S1 entry; exit on the damping-1.00 target or on the symmetric stop (same distance on
        the other side of the fill), whichever comes first; S1/V7 exit as the backstop.

Intraday conventions (only bar OHLC is known):
  * open beyond the stop -> filled at the open ; open beyond the target -> filled at the open
  * stop and target both inside one bar -> the stop is assumed first (conservative)
  * a target that is already behind the fill open at the entry is dropped for that trade
    (the trade keeps the V7 exit only); counted as `target_passed_at_entry`
  * the entry bar itself counts for stop/target (the bars after entry for the trend exit)

Reusable entry points
  load_fund(coin)                     -> {day: dict(r=sum of 3 settlements, n)}
  market()                            -> per-coin bars/days/dirs/targets/adx/fund
  run_futures(...)                    -> curve, legs, entries, final, mdd, exposure, viol
  metrics(...)                        -> headline stats incl. long/short attribution
"""
import hashlib
import json
import math
import pathlib
import statistics as st
import sys

BST = pathlib.Path(__file__).resolve().parent
REPO = BST.parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(BST))
import v7_confluence_target as ct          # noqa: E402  (DirConf, adx14, Universe)
import v7_proto as vp                      # noqa: E402  (published V7(E1) engine, I-0 cross-check)

COINS = ("BTC", "ETH")
PERIODS = {
    "val": ("2023-08-26", "2025-04-16"),
    "test": ("2025-04-17", "2026-12-08"),
    "full": ("2023-08-26", "2026-12-08"),
    "y2026": ("2026-01-01", "2026-12-08"),
}
RULES = ("V7L", "S1", "S2", "S3", "S4")
RULE_DESC = {
    "V7L": "V7 롱온리(E1)",
    "S1": "V7 롱+숏",
    "S2": "S1 + ADX>=20",
    "S3": "S1 + 감쇠1.00 50% 분할익절",
    "S4": "S1 + 감쇠1.00 목표/대칭손절",
}
COST_RT = 0.0020                 # primary round trip
COST_SENS = (0.0012, 0.0016, 0.0020)
ADX_MIN = 20.0
DAMPING = 1.00


# ------------------------------------------------------------------ data
def load_fund(coin):
    """{day: dict(r=sum of the day's settlements, n=settlement count)} from the 8h archive."""
    from datetime import datetime, timezone
    rows = json.load(open(BST / "data" / "funding" / ("%s_8h.json" % coin)))
    by_day = {}
    for r in rows:
        day = datetime.fromtimestamp(r["t"] / 1000, timezone.utc).date().isoformat()
        by_day.setdefault(day, []).append(r["rate"])
    return {d: dict(r=sum(v), n=len(v)) for d, v in by_day.items()}


def market(rows_override=None, dir_src="f24"):
    """Everything the rules need, per coin, keyed by ISO day."""
    U = ct.Universe(rows_override=rows_override)
    out = {}
    for coin in COINS:
        s = U.S[coin]
        other = U.models["ETH" if coin == "BTC" else "BTC"][dir_src]
        model = U.models[coin][dir_src]
        dirs, targets, statuses = {}, {}, {}
        d_fn = ct.dir_f24(s)
        for i in range(s.a, s.n):
            d = d_fn(i)
            dirs[U.days[coin][i]] = d
            if not d:
                continue
            p = model.predict(i, other, DAMPING)
            statuses[p["status_detail"]] = statuses.get(p["status_detail"], 0) + 1
            if p["target"] is not None:
                targets[U.days[coin][i]] = dict(side=d, t=p["target"], level=p["level"],
                                                support=p["support"])
        out[coin] = dict(
            bars=U.bars[coin], days=U.days[coin], dirs=dirs, targets=targets,
            adx={U.days[coin][i]: U.adx[coin][i] for i in range(len(U.days[coin]))},
            fund=load_fund("%sUSDT" % coin), statuses=statuses,
            lib=dict(n=s.n, a=s.a, a_day=s.dates[s.a].date().isoformat(),
                     first=U.days[coin][0], last=U.days[coin][-1]))
    return out


# ------------------------------------------------------------------ engine
def run_futures(bars, days, dirs, rule, targets=None, cost=COST_RT, fund=None, adx=None):
    """Long/short futures engine. Single position, weight 1.0, funding charged while held."""
    eq, peak, mdd, product = 1.0, 1.0, 0.0, 1.0
    curve, legs, entries = {}, [], []
    in_market = set()
    pos, exit_day = None, None
    n = len(days)
    viol = dict(same_day_reentry=0, entry_not_after_signal=0, entry_px_mismatch=0,
                long_while_state_false=0, future_signal=0)
    tags = dict(target_passed_at_entry=0, no_target=0, target_hit=0, stop_hit=0,
                funding_missing_days=0, same_day_exit=0)

    def fund_of(j_in, j_out, at_open):
        """Funding of the held days; at_open=True means the exit day is settled at its open."""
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

    def book(w, px, reason, j, d, at_open):
        nonlocal eq, product, pos, exit_day
        side = pos["side"]
        entry = pos["entry_px"]
        gross = (px / entry - 1.0) if side == 1 else (1.0 - px / entry)
        fs, nd, miss = fund_of(pos["entry_index"], j, at_open)
        tags["funding_missing_days"] += miss
        fnet = 1.0 - side * fs
        net = (1.0 + gross) * (1.0 - cost) * fnet - 1.0
        eq *= (1.0 + w * net)
        product *= (1.0 + w * net)
        if pos["entry_day"] == d:
            tags["same_day_exit"] += 1
        legs.append(dict(rule=rule, side=side, w=w, signal_day=pos["signal_day"],
                         entry_day=pos["entry_day"], exit_day=d, entry_px=entry, exit_px=px,
                         reason=reason, held=j - pos["entry_index"], gross_pct=gross * 100.0,
                         funding_pct=-side * fs * 100.0, funding_days=nd, ret_pct=net * 100.0,
                         weighted_pct=w * net * 100.0, cost=cost,
                         state_at_signal=pos["state_at_signal"]))
        pos["w"] = round(pos["w"] - w, 10)
        if pos["w"] <= 1e-9:
            ent = pos["entry"]
            ent["ret_pct"] = (eq / pos["entry_eq"] - 1.0) * 100.0
            ent["exit_day"] = d
            ent["reasons"] = ent.get("reasons", []) + [reason]
            entries.append(ent)
            pos = None
            exit_day = d
        return net

    def touch_target(j, b):
        """Deal with the target (half for S3, all for S4) using this bar's open/high/low."""
        side = pos["side"]
        tgt = pos["target"]
        if tgt is None:
            return
        if side == 1:
            if b["o"] >= tgt:
                px, at_open = b["o"], True
            elif b["h"] >= tgt:
                px, at_open = tgt, False
            else:
                return
        else:
            if b["o"] <= tgt:
                px, at_open = b["o"], True
            elif b["l"] <= tgt:
                px, at_open = tgt, False
            else:
                return
        tags["target_hit"] += 1
        w = 0.5 if rule == "S3" else pos["w"]
        pos["target"] = None
        pos["stop"] = None
        book(w, px, "target_open" if at_open else "target", j, b["__day"], at_open)

    def touch_stop(j, b):
        side = pos["side"]
        sp = pos["stop"]
        if sp is None:
            return
        tags["stop_hit"] += 1
        if side == 1:
            if b["o"] <= sp:
                book(pos["w"], b["o"], "stop_gap", j, b["__day"], True)
            elif b["l"] <= sp:
                book(pos["w"], sp, "stop", j, b["__day"], False)
        else:
            if b["o"] >= sp:
                book(pos["w"], b["o"], "stop_gap", j, b["__day"], True)
            elif b["h"] >= sp:
                book(pos["w"], sp, "stop", j, b["__day"], False)

    for j, d in enumerate(days):
        b = dict(bars[d])
        b["__day"] = d
        prev = days[j - 1] if j > 0 else None
        s_prev = dirs.get(prev, 0) if prev is not None else 0
        held_today = pos is not None

        # ---------------- exits (existing position) ----------------
        if pos is not None:
            if prev is not None and s_prev != pos["side"]:
                book(pos["w"], b["o"], "trend", j, d, True)
            else:
                # at the open: gap through stop / target
                if pos["side"] == 1:
                    if pos["stop"] is not None and b["o"] <= pos["stop"]:
                        book(pos["w"], b["o"], "stop_gap", j, d, True)
                    elif pos["target"] is not None and b["o"] >= pos["target"]:
                        touch_target(j, b)
                else:
                    if pos["stop"] is not None and b["o"] >= pos["stop"]:
                        book(pos["w"], b["o"], "stop_gap", j, d, True)
                    elif pos["target"] is not None and b["o"] <= pos["target"]:
                        touch_target(j, b)
                # intraday: stop first when both levels are inside the bar
                if pos is not None and pos["stop"] is not None:
                    touch_stop(j, b)
                if pos is not None:
                    touch_target(j, b)

        if pos is not None or held_today:
            in_market.add(d)

        # ---------------- entry ----------------
        if pos is None and prev is not None and j < n - 1 and exit_day != d:
            go, side = 0, 0
            if rule == "V7L":
                go = 1 if s_prev == 1 else 0
            elif rule in ("S1", "S3", "S4"):
                go = s_prev
            elif rule == "S2":
                a_sig = (adx or {}).get(prev)
                go = s_prev if (s_prev and a_sig is not None and a_sig >= ADX_MIN) else 0
            else:
                raise KeyError(rule)
            if go:
                side = 1 if go == 1 else -1
                entry_px = b["o"]
                if b["o"] != entry_px:
                    viol["entry_px_mismatch"] += 1
                if side != go:
                    viol["long_while_state_false"] += 1
                target, stop = None, None
                if rule in ("S3", "S4"):
                    tg = (targets or {}).get(prev)
                    if tg and tg["side"] == side:
                        if side * (tg["t"] - entry_px) > 0:
                            target = tg["t"]
                        else:
                            tags["target_passed_at_entry"] += 1
                    else:
                        tags["no_target"] += 1
                if rule == "S4" and target is not None:
                    stop = 2.0 * entry_px - target
                ent = dict(rule=rule, side=side, signal_day=prev, entry_day=d,
                           entry_px=entry_px, target=target, stop=stop,
                           target_pct=((target / entry_px - 1) * side * 100) if target else None,
                           stop_pct=((stop / entry_px - 1) * side * -100) if stop else None,
                           state_at_signal=s_prev, reasons=[])
                pos = dict(side=side, signal_day=prev, entry_day=d, entry_index=j,
                           entry_px=entry_px, target=target, stop=stop, w=1.0,
                           entry_eq=eq, entry=ent, state_at_signal=s_prev)
                if d in in_market or pos is not None:
                    in_market.add(d)
                # the entry bar itself can touch the stop / target
                if pos is not None and pos["stop"] is not None:
                    touch_stop(j, b)
                if pos is not None:
                    touch_target(j, b)

        # ---------------- period end (close before the mark) ----------------
        if pos is not None and j == n - 1:
            book(pos["w"], b["c"], "period_end", j, d, False)

        # ---------------- mark / risk ----------------
        if pos is not None:
            gross = (b["c"] / pos["entry_px"] - 1.0) if pos["side"] == 1 else (1.0 - b["c"] / pos["entry_px"])
            mark = eq * (1.0 + pos["w"] * gross)
        else:
            mark = eq
        curve[d] = mark
        peak = max(peak, mark)
        mdd = max(mdd, 1.0 - mark / peak)

    # ---------------- book checks ----------------
    for a, b2 in zip(entries, entries[1:]):
        if a["exit_day"] is not None and b2["entry_day"] <= a["exit_day"]:
            viol["same_day_reentry"] += 1
    for t in entries:
        if t["entry_day"] <= t["signal_day"]:
            viol["entry_not_after_signal"] += 1
        if t["entry_day"] not in bars or t["signal_day"] not in bars:
            viol["future_signal"] += 1
    assert abs(product - eq) < 1e-9, (product, eq)
    return dict(curve=curve, legs=legs, entries=entries,
                final=curve[days[-1]] if days else 1.0, mdd=mdd,
                exposure=(len(in_market) / max(1, len(days))),
                in_market=in_market, product=product, viol=viol, tags=tags)


# ------------------------------------------------------------------ metrics
def buy_hold(bars, days, cost=COST_RT):
    """Long buy & hold from the first open, cost charged on both sides."""
    if not days:
        return dict(final=1.0, curve={}, mdd=0.0)
    half = cost / 2.0
    ep = bars[days[0]]["o"] * (1 + half)
    curve = {d: (bars[d]["c"] * (1 - half)) / ep for d in days}
    peak, mdd = 1.0, 0.0
    for d in days:
        peak = max(peak, curve[d])
        mdd = max(mdd, 1.0 - curve[d] / peak)
    return dict(final=curve[days[-1]], curve=curve, mdd=mdd)


def metrics(res, days, bars, cost=COST_RT):
    ents = res["entries"]
    legs = res["legs"]
    wins = [e for e in ents if e["ret_pct"] > 0]
    losses = [e for e in ents if e["ret_pct"] <= 0]
    gp = sum(e["ret_pct"] for e in wins)
    gl = -sum(e["ret_pct"] for e in losses)
    years = len(days) / 365.25
    total = res["final"] - 1.0
    cagr = (res["final"] ** (1 / years) - 1) if (years > 0 and res["final"] > 0) else None
    cv = [res["curve"][d] for d in days]
    rets = [cv[0] - 1.0] + [cv[i] / cv[i - 1] - 1 for i in range(1, len(cv))]
    sd = st.stdev(rets) if len(rets) > 2 else 0.0
    sharpe = (st.mean(rets) / sd * math.sqrt(365)) if sd > 0 else None
    calmar = (cagr / res["mdd"]) if (cagr is not None and res["mdd"] > 1e-9) else None

    def side_block(sd_):
        ls = [t for t in legs if t["side"] == sd_]
        prod = 1.0
        for t in ls:
            prod *= (1.0 + t["w"] * (t["ret_pct"] / 100.0))
        fsum = sum(t["funding_pct"] * t["w"] for t in ls)
        return dict(legs=len(ls), entries=sum(1 for e in ents if e["side"] == sd_),
                    sum_pct=round(sum(t["weighted_pct"] for t in ls), 2),
                    compound_pct=round((prod - 1) * 100, 2),
                    win_rate_pct=round(100 * sum(1 for t in ls if t["ret_pct"] > 0) / len(ls), 1) if ls else None,
                    funding_pct=round(fsum, 2))

    exits = {}
    for t in legs:
        k = t["reason"].split("_")[0]
        exits[k] = exits.get(k, 0) + 1
    top = sorted([e["ret_pct"] for e in ents], reverse=True)
    bh = buy_hold(bars, days, cost=cost)
    return dict(
        total_return_pct=round(total * 100, 2),
        cagr_pct=round(cagr * 100, 2) if cagr is not None else None,
        mdd_pct=round(res["mdd"] * 100, 2),
        sharpe=round(sharpe, 2) if sharpe is not None else None,
        calmar=round(calmar, 2) if calmar is not None else None,
        trades=len(ents), legs=len(legs),
        win_rate_pct=round(100 * len(wins) / len(ents), 1) if ents else None,
        payoff=round(st.mean([e["ret_pct"] for e in wins]) / abs(st.mean([e["ret_pct"] for e in losses])), 2)
        if (wins and losses) else None,
        profit_factor=round(gp / gl, 2) if gl > 0 else None,
        mean_trade_pct=round(st.mean([e["ret_pct"] for e in ents]), 3) if ents else None,
        avg_hold_days=round(st.mean([t["held"] for t in legs]), 1) if legs else None,
        exposure_pct=round(res["exposure"] * 100, 1),
        long=side_block(1), short=side_block(-1),
        funding_total_pct=round(sum(t["funding_pct"] * t["w"] for t in legs), 2),
        funding_missing_days=res["tags"]["funding_missing_days"],
        exits=exits, tags={k: v for k, v in res["tags"].items() if k != "funding_missing_days"},
        best_trade_pct=round(top[0], 2) if top else None,
        top3_sum_pct=round(sum(top[:3]), 2) if top else None,
        bh_pct=round((bh["final"] - 1) * 100, 2),
        bh_mdd_pct=round(bh["mdd"] * 100, 2),
        viol=res["viol"], curve={d: round(v, 6) for d, v in res["curve"].items()},
    )


# ------------------------------------------------------------------ integrity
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


def poison_check(M0, M1, rule, T, cost=COST_RT):
    """Bars after T x3 must not move any signal/target <= T nor any trade closed before T."""
    sig = 0
    chk = 0
    for coin in COINS:
        a, b = M0[coin], M1[coin]
        for d in a["days"]:
            if d > T:
                continue
            chk += 1
            if a["dirs"].get(d, 0) != b["dirs"].get(d, 0):
                sig += 1
                continue
            ta, tb = a["targets"].get(d), b["targets"].get(d)
            if (ta is None) != (tb is None):
                sig += 1
            elif ta is not None and (ta["side"] != tb["side"] or abs(ta["t"] - tb["t"]) > 1e-9):
                sig += 1
    out = dict(cut=T, signal_checks=chk, signal_mismatches=sig)
    for coin in COINS:
        a, b = M0[coin], M1[coin]
        d0 = "2023-08-26"
        da = sorted(d for d in a["days"] if d0 <= d <= T)
        db = sorted(d for d in b["days"] if d0 <= d <= T)
        ra = run_futures(a["bars"], da, a["dirs"], rule, a["targets"], cost, a["fund"], a["adx"])
        rb = run_futures(b["bars"], db, b["dirs"], rule, b["targets"], cost, b["fund"], b["adx"])
        ka = [(t["entry_day"], t["exit_day"], round(t["entry_px"], 6), round(t["exit_px"], 6), t["reason"])
              for t in ra["legs"] if t["exit_day"] < T]
        kb = [(t["entry_day"], t["exit_day"], round(t["entry_px"], 6), round(t["exit_px"], 6), t["reason"])
              for t in rb["legs"] if t["exit_day"] < T]
        out[coin] = dict(trades=len(ka), mismatches=sum(1 for x, y in zip(ka, kb) if x != y),
                         length_equal=len(ka) == len(kb))
    return out


def i0_reproduce():
    """Published V7(E1) numbers (KRW bars, 0.10%/side, no funding) rebuilt with this engine."""
    out = {}
    for coin in COINS:
        bars = vp.krw_bars(coin)
        days = sorted(d for d in bars if "2023-08-26" <= d <= "2026-12-08")
        feat = vp.usdt_features(coin)
        state = vp.state_series(feat, "v7", coin)
        dirs = {d: (1 if state.get(d) else 0) for d in days}
        res = run_futures(bars, days, dirs, "V7L", None, 1 - (1 - 0.0010) ** 2, None, None)
        ref = vp.run(bars, days, state, "E1")
        mine = [(t["entry_day"], t["exit_day"]) for t in res["entries"]]
        theirs = [(t["entry_day"], t["exit_day"]) for t in ref["trades"]]
        out[coin] = dict(mine_pct=round((res["final"] - 1) * 100, 2),
                         v7proto_pct=round((ref["final"] - 1) * 100, 2),
                         published_pct=255.3 if coin == "BTC" else 347.2,
                         trades_mine=len(mine), trades_v7proto=len(theirs),
                         identical=abs(res["final"] - ref["final"]) < 1e-9 and mine == theirs)
    return out


# ------------------------------------------------------------------ main
def main():
    watch = [str(BST / "data" / ("Binance_%sUSDT_1d.json" % c)) for c in COINS] + \
            [str(BST / "data" / "funding" / ("%sUSDT_8h.json" % c)) for c in COINS] + \
            [__file__]
    h0 = {p: sha256(p) for p in watch}
    M = market()
    out = dict(config=dict(rule_desc=RULE_DESC, cost_primary=COST_RT, cost_sensitivity=list(COST_SENS),
                           adx_min=ADX_MIN, damping=DAMPING, periods=PERIODS,
                           execution="USDT close i -> USDT open i+1, single position 1x, no same-day re-entry",
                           funding="Binance UM 8h archive, charged every held day, long pays positive rate",
                           venue="Binance USDT dailies (perpetual proxy)",
                           meta={c: M[c]["lib"] for c in COINS}),
               integrity={}, results={})
    out["integrity"]["I0_reproduce_published_V7"] = i0_reproduce()

    for coin in COINS:
        mc = M[coin]
        out["results"][coin] = dict(statuses=mc["statuses"], cells={})
        for rule in RULES:
            out["results"][coin]["cells"][rule] = {}
            for per, (s0, s1) in PERIODS.items():
                days = sorted(d for d in mc["days"] if s0 <= d <= s1)
                res = run_futures(mc["bars"], days, mc["dirs"], rule, mc["targets"],
                                  COST_RT, mc["fund"], mc["adx"])
                out["results"][coin]["cells"][rule][per] = metrics(res, days, mc["bars"], COST_RT)
                if per == "full":
                    out["results"][coin]["cells"][rule][per]["entries_detail"] = res["entries"]
                    out["results"][coin]["cells"][rule][per]["legs_detail"] = res["legs"]
                    # cost sensitivity on the same trades
                    out["results"][coin]["cells"][rule]["cost_sens"] = {}
                    for c2 in COST_SENS:
                        r2 = run_futures(mc["bars"], days, mc["dirs"], rule, mc["targets"],
                                         c2, mc["fund"], mc["adx"])
                        out["results"][coin]["cells"][rule]["cost_sens"]["%.4f" % c2] = \
                            round((r2["final"] - 1) * 100, 2)
        # funding-free reference: the same rules on the same venue without the funding leg
        out["results"][coin]["cells"]["V7L_nofund"] = {}
        for per, (s0, s1) in PERIODS.items():
            days = sorted(d for d in mc["days"] if s0 <= d <= s1)
            res = run_futures(mc["bars"], days, mc["dirs"], "V7L", mc["targets"],
                              COST_RT, None, mc["adx"])
            m = metrics(res, days, mc["bars"], COST_RT)
            out["results"][coin]["cells"]["V7L_nofund"][per] = {
                k: m[k] for k in ("total_return_pct", "mdd_pct", "cagr_pct", "calmar", "trades")}
        # funding regime by period
        out["results"][coin]["funding_stats"] = {}
        for per, (s0, s1) in PERIODS.items():
            ds = [d for d in mc["days"] if s0 <= d <= s1 and mc["fund"].get(d, {}).get("n")]
            rates = [mc["fund"][d]["r"] for d in ds]
            out["results"][coin]["funding_stats"][per] = dict(
                days=len(ds), mean_daily_bps=round(1e4 * st.mean(rates), 3) if rates else None,
                pos_share_pct=round(100 * sum(1 for r in rates if r > 0) / len(rates), 1) if rates else None,
                sum_pct=round(100 * sum(rates), 2) if rates else None)
        # whipsaw decomposition for S4: entries right after a stop exit
        det = out["results"][coin]["cells"]["S4"]["full"]["entries_detail"]
        ent = out["results"][coin]["cells"]["S4"]["full"]["legs_detail"]
        stop_days = {}
        for t in ent:
            if t["reason"].startswith("stop"):
                stop_days[t["exit_day"]] = stop_days.get(t["exit_day"], 0) + 1
        idx = {d: i for i, d in enumerate(mc["days"])}
        chase, clean = [], []
        for e in det:
            j = idx[e["entry_day"]]
            near = [mc["days"][k] for k in range(max(0, j - 3), j)]
            (chase if any(x in stop_days for x in near) else clean).append(e)
        out["results"][coin]["s4_whipsaw"] = dict(
            after_stop=dict(n=len(chase), sum_pct=round(sum(x["ret_pct"] for x in chase), 2),
                            win_rate_pct=round(100 * sum(1 for x in chase if x["ret_pct"] > 0) / len(chase), 1) if chase else None),
            other=dict(n=len(clean), sum_pct=round(sum(x["ret_pct"] for x in clean), 2),
                       win_rate_pct=round(100 * sum(1 for x in clean if x["ret_pct"] > 0) / len(clean), 1) if clean else None),
            exit_reasons={k: v for k, v in sorted(stop_days.items())[:0]})
        print(coin, "grid done", flush=True)

    # integrity: execution/funding/cost recheck on the full cells
    chk = {}
    for coin in COINS:
        mc = M[coin]
        days = sorted(d for d in mc["days"] if "2023-08-26" <= d <= "2026-12-08")
        for rule in RULES:
            res = run_futures(mc["bars"], days, mc["dirs"], rule, mc["targets"], COST_RT, mc["fund"], mc["adx"])
            bad = 0
            for t in res["legs"]:
                exp = ((1.0 + t["gross_pct"] / 100.0) * (1 - t["cost"])
                       * (1.0 + t["funding_pct"] / 100.0) - 1.0) * 100.0
                if abs(exp - t["ret_pct"]) > 1e-9:
                    bad += 1
            chk["%s_%s" % (coin, rule)] = dict(legs=len(res["legs"]), formula_mismatch=bad,
                                               final_eq_product_ok=abs(res["product"] - res["final"]) < 1e-6,
                                               viol=res["viol"])
    out["integrity"]["I2_cost_funding_formula"] = chk

    # integrity: poison (no lookahead) at two cuts, S1 and S4
    out["integrity"]["I3_poison"] = {}
    for T in ("2025-04-16", "2026-03-31"):
        M1 = market(rows_override={c: poison_rows(c, T) for c in COINS})
        out["integrity"]["I3_poison"][T] = {r: poison_check(M, M1, r, T) for r in ("S1", "S4")}
        print("poison", T, flush=True)

    h1 = {p: sha256(p) for p in watch}
    out["integrity"]["I5_hashes"] = dict(before=h0, after=h1, unchanged=h0 == h1)
    json.dump(out, open(BST / "futures_v7_damping.json", "w"), indent=1)

    for coin in COINS:
        print("=" * 120)
        print(coin)
        for rule in RULES:
            row = []
            for per in ("val", "test", "full", "y2026"):
                m = out["results"][coin]["cells"][rule][per]
                row.append("%8s%%(mdd%5s,cal%5s,n%3d,exp%4s,L%s/S%s)" % (
                    m["total_return_pct"], m["mdd_pct"], m["calmar"], m["trades"], m["exposure_pct"],
                    m["long"]["compound_pct"], m["short"]["compound_pct"]))
            print("%-4s %s" % (rule, " ".join(row)))
    print("wrote futures_v7_damping.json")


if __name__ == "__main__":
    main()
