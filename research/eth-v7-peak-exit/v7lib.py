"""V7(E1) + peak-exit research library (ETHUSDT daily, data_usdt file).

Conventions copied from eth-price-engine work/backtest-sim/alltime_backtest.py:
  state_i = Close_i > SMA20_i and RSI14(Wilder)_i > 50
  flat & state_{i-1} true  -> enter at Open_i
  long & state_{i-1} false -> exit  at Open_i
  cost 0.10% per side ((1-c)^2 round trip), single position all-in, no same-day re-entry.
"""
import json, math, pathlib, statistics as st

ROOT = pathlib.Path(__file__).resolve().parents[2]
DATA = ROOT / "v6exp" / "data_usdt" / "ethusdt_binance_1d.json"
COST = 0.0010


def load_bars(path=DATA):
    rows = json.loads(pathlib.Path(path).read_text())
    days, bars = [], {}
    for r in rows:
        d = r["t"][:10]
        days.append(d)
        bars[d] = dict(o=float(r["o"]), h=float(r["h"]), l=float(r["l"]),
                       c=float(r["c"]), v=float(r["v"]))
    return days, bars


def sma(vals, n):
    out, s = [None] * len(vals), 0.0
    for i, v in enumerate(vals):
        s += v
        if i >= n:
            s -= vals[i - n]
        out[i] = s / n if i >= n - 1 else None
    return out


def rsi_wilder(vals, n=14):
    out = [None] * len(vals)
    if len(vals) <= n:
        return out
    gain = loss = 0.0
    for i in range(1, n + 1):
        ch = vals[i] - vals[i - 1]
        gain += max(ch, 0.0); loss += max(-ch, 0.0)
    ag, al = gain / n, loss / n
    out[n] = 100.0 if al == 0 else 100.0 - 100.0 / (1.0 + ag / al)
    for i in range(n + 1, len(vals)):
        ch = vals[i] - vals[i - 1]
        ag = (ag * (n - 1) + max(ch, 0.0)) / n
        al = (al * (n - 1) + max(-ch, 0.0)) / n
        out[i] = 100.0 if al == 0 else 100.0 - 100.0 / (1.0 + ag / al)
    return out


def features(days, bars):
    """Point-in-time daily features keyed by day (uses data <= day only)."""
    n = len(days)
    c = [bars[d]["c"] for d in days]
    h = [bars[d]["h"] for d in days]
    l = [bars[d]["l"] for d in days]
    o = [bars[d]["o"] for d in days]
    v = [bars[d]["v"] for d in days]
    m20 = sma(c, 20); m200 = sma(c, 200); r14 = rsi_wilder(c, 14); v20 = sma(v, 20)
    # rolling 20-day population stdev of close
    sd20 = [None] * n
    for i in range(19, n):
        w = c[i - 19:i + 1]
        mu = sum(w) / 20.0
        sd20[i] = math.sqrt(sum((x - mu) ** 2 for x in w) / 20.0)
    F = {}
    for i, d in enumerate(days):
        f = dict(i=i, o=o[i], h=h[i], l=l[i], c=c[i], v=v[i])
        f["sma20"] = m20[i]; f["sma200"] = m200[i]; f["rsi14"] = r14[i]; f["vol20"] = v20[i]
        f["bb_mid"] = m20[i]
        f["bb_up"] = (m20[i] + 2 * sd20[i]) if (m20[i] is not None and sd20[i] is not None) else None
        f["bb_dn"] = (m20[i] - 2 * sd20[i]) if (m20[i] is not None and sd20[i] is not None) else None
        f["bbz"] = ((c[i] - m20[i]) / sd20[i]) if (m20[i] is not None and sd20[i] not in (None, 0)) else None
        for k in (3, 5, 10, 14, 30):
            f["ret%d" % k] = (c[i] / c[i - k] - 1.0) if i >= k else None
        f["hi_sma20"] = (h[i] / m20[i] - 1.0) if m20[i] else None
        f["cl_sma20"] = (c[i] / m20[i] - 1.0) if m20[i] else None
        f["hi_sma200"] = (h[i] / m200[i] - 1.0) if m200[i] else None
        f["cl_sma200"] = (c[i] / m200[i] - 1.0) if m200[i] else None
        f["hi_bb_up"] = (h[i] / f["bb_up"] - 1.0) if f["bb_up"] else None
        f["cl_bb_up"] = (c[i] / f["bb_up"] - 1.0) if f["bb_up"] else None
        rng = h[i] - l[i]
        f["wick_up"] = ((h[i] - max(o[i], c[i])) / rng) if rng > 0 else 0.0
        f["wick_up_pct"] = ((h[i] - max(o[i], c[i])) / c[i]) if c[i] > 0 else 0.0
        f["vol_rel"] = (v[i] / v20[i]) if (v20[i] and v20[i] > 0) else None
        f["range_pct"] = (rng / c[i]) if c[i] > 0 else 0.0
        F[d] = f
    return F


def state_series(days, F):
    s = {}
    for d in days:
        f = F[d]
        s[d] = bool(f["sma20"] is not None and f["rsi14"] is not None
                    and f["c"] > f["sma20"] and f["rsi14"] > 50.0)
    return s


def run_v7(days, bars, state, F, cost=COST, exit_fn=None, split_fn=None, block_reentry=True):
    """V7(E1) engine with optional early-exit / split hooks.

    Timing: signal evaluated at CLOSE of day t (data <= t) -> fill at OPEN of t+1.
      exit_fn(info) -> bool : sell remaining 100% at next open (reason "early")
      split_fn(info) -> bool : sell 50% at next open (first trigger only, reason "split");
                               remaining 50% runs to the V7(E1) trend exit.
    info = dict(day, f, held, entry_day, entry_px, below200_entry)
    """
    eq = 1.0
    curve, trades = {}, []
    pos, exit_day = None, None
    wait_reset = False
    n = len(days)

    def close_pos(px, reason, j, d):
        nonlocal eq, pos, exit_day
        if not pos.get("split_done"):
            net_mult = (px / pos["entry_px"]) * (1 - cost) ** 2
            new_eq = pos["entry_equity"] * net_mult
            trades.append(dict(kind="full", signal_day=pos["signal_day"], entry_day=pos["entry_day"],
                               exit_day=d, entry_px=pos["entry_px"], exit_px=px, reason=reason,
                               held=j - pos["entry_index"], gross_pct=(px / pos["entry_px"] - 1) * 100,
                               ret_pct=(net_mult - 1) * 100))
        else:
            half = pos["qty_half"]
            new_eq = pos["cash"] + half * px * (1 - cost)
            r1 = (pos["split_px"] / pos["entry_px"]) * (1 - cost) ** 2 - 1.0
            r2 = (px / pos["entry_px"]) * (1 - cost) ** 2 - 1.0
            combined = 0.5 * (1 + r1) + 0.5 * (1 + r2) - 1.0
            trades.append(dict(kind="split_exit", signal_day=pos["signal_day"], entry_day=pos["entry_day"],
                               exit_day=d, entry_px=pos["entry_px"], exit_px=px, reason=reason,
                               split_day=pos.get("split_day"), split_px=pos.get("split_px"),
                               held=j - pos["entry_index"], gross_pct=(px / pos["entry_px"] - 1) * 100,
                               ret_pct=combined * 100, ret_first_pct=r1 * 100, ret_second_pct=r2 * 100))
        eq = new_eq
        pos = None
        exit_day = d

    def do_split(px, j, d):
        nonlocal eq
        half = pos["qty_full"] / 2.0
        pos["cash"] = half * px * (1 - cost)
        pos["qty_half"] = half
        pos["split_day"] = d
        pos["split_px"] = px
        pos["split_index"] = j
        pos["split_done"] = True
        eq_mark = pos["cash"] + half * px  # approx at fill
        return eq_mark

    def mark_at(px):
        if not pos.get("split_done"):
            return pos["qty_full"] * px
        return pos["cash"] + pos["qty_half"] * px

    for j, d in enumerate(days):
        b = bars[d]; f = F[d]
        prev = days[j - 1] if j > 0 else None
        s_prev = state.get(prev, False) if prev else False

        # ---- open: exits ----
        if pos is not None:
            if prev is not None and not s_prev:
                close_pos(b["o"], "trend", j, d)
            elif pos.get("pending_exit"):
                close_pos(b["o"], "early", j, d)
                wait_reset = True
            elif pos.get("pending_split") and not pos.get("split_done"):
                do_split(b["o"], j, d)
            if pos is not None:
                pos.pop("pending_exit", None)
                pos.pop("pending_split", None)

        # ---- open: entry ----
        if pos is None and prev is not None and j < n - 1 and exit_day != d and state.get(prev, False) \
                and not (wait_reset and block_reentry):
            pos = dict(entry_day=d, entry_index=j, signal_day=prev, entry_px=b["o"],
                       split_done=False, pending_exit=False, pending_split=False,
                       qty_full=None, cash=0.0, qty_half=None)
            pos["entry_equity"] = eq
            pos["qty_full"] = eq * (1 - cost) / b["o"]
            pos["below200_entry"] = bool(f["sma200"] is not None and f["c"] < f["sma200"])

        # ---- period end ----
        if pos is not None and j == n - 1:
            close_pos(b["c"], "period_end", j, d)

        # ---- close: mark ----
        curve[d] = mark_at(b["c"]) if pos is not None else eq

        # ---- close: reset re-entry block once the trend state is off ----
        if wait_reset and not state[d]:
            wait_reset = False

        # ---- close: signals for next open ----
        if pos is not None and j < n - 1:
            info = dict(day=d, f=f, held=j - pos["entry_index"], entry_day=pos["entry_day"],
                        entry_px=pos["entry_px"], below200_entry=pos["below200_entry"], pos=pos)
            if not pos.get("split_done") and split_fn is not None and split_fn(info):
                pos["pending_split"] = True
            if exit_fn is not None and exit_fn(info):
                pos["pending_exit"] = True

    return dict(curve=curve, trades=trades, final=curve[days[-1]], mdd=None)


def _mark(pos, px, eq_dummy):
    """Mark-to-market equity of an open position.

    pos['entry_equity'] was equity at entry; qty_full = entry_equity*(1-c)/entry_px.
    If split done: half was sold at split_px and cash kept; remaining qty_half held.
    """
    if not pos.get("split_done"):
        return pos["qty_full"] * px
    return pos["cash"] + pos["qty_half"] * px


def _split_leg(pos, px, j, d, cost, trades):
    # half of the full qty sold at px (net of cost), cash held
    half = pos["qty_full"] / 2.0
    proceeds = half * px * (1 - cost)
    pos["cash"] = pos.get("cash", 0.0) + proceeds
    pos["qty_half"] = half
    pos["split_day"] = d
    pos["split_px"] = px
    pos["split_index"] = j
    # entry gross cost for the half was already paid at entry (qty_full = eq*(1-c)/px)
    ret_half = (px / pos["entry_px"]) * (1 - cost) ** 2 - 1.0
    trades.append(dict(kind="split", signal_day=None, entry_day=pos["entry_day"], exit_day=d,
                       entry_px=pos["entry_px"], exit_px=px, reason="split",
                       held=j - pos["entry_index"], gross_pct=(px / pos["entry_px"] - 1) * 100,
                       ret_pct=ret_half * 100))


def _close_leg(pos, px, reason, j, d, cost, eq, trades):
    if not pos.get("split_done"):
        # full position
        net_mult = (px / pos["entry_px"]) * (1 - cost) ** 2
        new_eq = pos["entry_equity"] * net_mult
        pos["eq_after"] = new_eq
        trades.append(dict(kind="full", signal_day=pos["signal_day"], entry_day=pos["entry_day"],
                           exit_day=d, entry_px=pos["entry_px"], exit_px=px, reason=reason,
                           held=j - pos["entry_index"], gross_pct=(px / pos["entry_px"] - 1) * 100,
                           ret_pct=(net_mult - 1) * 100))
    else:
        # half already sold at split: cash + remaining half qty * px * (1-cost)
        half = pos["qty_half"]
        cash = pos["cash"]
        rem = half * px * (1 - cost)
        new_eq = cash + rem
        pos["eq_after"] = new_eq
        # combined trade metric (two legs)
        r1 = (pos["split_px"] / pos["entry_px"]) * (1 - cost) ** 2 - 1.0
        r2 = (px / pos["entry_px"]) * (1 - cost) ** 2 - 1.0
        combined = 0.5 * (1 + r1) + 0.5 * (1 + r2) - 1.0
        trades.append(dict(kind="split_exit", signal_day=pos["signal_day"], entry_day=pos["entry_day"],
                           exit_day=d, entry_px=pos["entry_px"], exit_px=px, reason=reason,
                           split_day=pos.get("split_day"), split_px=pos.get("split_px"),
                           held=j - pos["entry_index"], gross_pct=(px / pos["entry_px"] - 1) * 100,
                           ret_pct=combined * 100, ret_first_half_pct=r1 * 100,
                           ret_second_half_pct=r2 * 100))


def metrics(curve, days, trades, bars, initial=1.0):
    final = curve[days[-1]]
    years = len(days) / 365.25
    total = final / initial - 1.0
    cagr = final ** (1 / years) - 1.0 if final > 0 else None
    cv = [curve[d] for d in days]
    rets = [cv[i] / cv[i - 1] - 1.0 for i in range(1, len(cv))]
    sd = st.stdev(rets) if len(rets) > 2 else 0.0
    sharpe = st.mean(rets) / sd * math.sqrt(365) if sd > 0 else None
    peak, mdd = cv[0], 0.0
    for x in cv:
        peak = max(peak, x); mdd = max(mdd, 1 - x / peak)
    full = [t for t in trades if t["kind"] in ("full", "split_exit")]
    wins = [t for t in full if t["ret_pct"] > 0]
    losses = [t for t in full if t["ret_pct"] <= 0]
    gp = sum(t["ret_pct"] for t in wins); gl = -sum(t["ret_pct"] for t in losses)
    return dict(
        final=round(final, 6), total_return_pct=round(total * 100, 2),
        cagr_pct=round(cagr * 100, 2) if cagr is not None else None,
        mdd_pct=round(mdd * 100, 2), calmar=round(cagr / mdd, 2) if (cagr and mdd > 1e-9) else None,
        sharpe=round(sharpe, 2) if sharpe else None,
        trades=len(full), win_rate_pct=round(100 * len(wins) / len(full), 1) if full else None,
        mean_trade_pct=round(st.mean([t["ret_pct"] for t in full]), 3) if full else None,
        median_trade_pct=round(st.median([t["ret_pct"] for t in full]), 3) if full else None,
        profit_factor=round(gp / gl, 2) if gl > 0 else None,
        payoff=round(st.mean([t["ret_pct"] for t in wins]) / abs(st.mean([t["ret_pct"] for t in losses])), 2)
        if wins and losses else None,
        avg_hold_days=round(st.mean([t["held"] for t in full]), 1) if full else None,
        sum_trade_pct=round(sum(t["ret_pct"] for t in full), 1),
    )
