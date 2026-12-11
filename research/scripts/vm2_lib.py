"""Shared engine for the V7-maximization review (3 axes).

Axis 1  multi-horizon ensemble   -> any 0..1 target weight per day, cost on |dw|
Axis 2  leverage / vol targeting -> weight may exceed 1, funding on (w-1), liquidation check
Axis 3  idle-cash rotation       -> several sleeves (coins + ETFs) in one portfolio

Conventions (identical to the published V7(E1) ledger, work/backtest-sim/vm_lib.py):
  * signal from the close of day T -> fill at the OPEN of T+1
  * one-side cost 0.10% charged on every |weight change| (round trip (1-c)^2 ~ 0.1999%)
  * 0% cash interest, no leverage unless asked for, no look-ahead
Daily P&L of one coin sleeve is split into the overnight gap (held at the previous weight,
C[T-1] -> O[T]) and the intraday part (new weight, O[T] -> C[T]) so that an all-in/all-out
weight series reproduces run_v7 of vm_lib.py.
ETFs are marked close-to-close on the US session that falls inside the coin day window:
coin day D (00:00 UTC D -> 00:00 UTC D+1) contains exactly US session D (13:30-21:00 UTC D),
so the sleeve return for window D is A[D]/A[D-1] on the total-return (dividend-reinvested)
series. The sleeve state for window D is taken from US data through session D-1, which is
known at 00:00 UTC D (D-1 close 21:00 UTC D-1). The only calendar approximation left is that
~3 of the 24h of that ETF return precede 00:00 UTC D; a one-day-later sensitivity is run in
vm2_axis3.py.
"""
import bisect
import json
import math
import pathlib
import statistics as st
import sys

BST = pathlib.Path(__file__).parent
MACRO = BST / "data" / "macro"

sys.path.insert(0, str(BST))
import vm_lib as L                                              # noqa: E402

COST = 0.0010                    # one side
FUND_YEAR = 0.10                 # borrowing cost on the part above 1.0x
FUND_DAY = FUND_YEAR / 365.0
END = L.END                      # 2026-12-09

WINDOWS = {
    "full": ("1900-01-01", END),
    "2018": ("2018-01-01", END),
    "2023": ("2023-08-26", END),          # Upbit KRW live window
    "2026": ("2026-01-01", END),
}


# ------------------------------------------------------------------ data
def coin_bars(coin):
    return L.splice(coin)


def krw_bars(coin):
    import v7_proto as vp
    return vp.krw_bars(coin)


def usdt_closes(coin):
    import v7_proto as vp
    rows = vp.usdt_rows(coin)
    rows = sorted(rows, key=lambda r: r["candle_date_time_utc"])
    return {r["candle_date_time_utc"][:10]: float(r["trade_price"]) for r in rows}


def etf(name):
    """Total-return adjusted close series + raw bars, keyed by US session day."""
    rows = json.loads((MACRO / ("Yahoo_%s_1d.json" % name)).read_text())
    rows.sort(key=lambda r: r["day"])
    try:
        divs = json.loads((MACRO / ("Yahoo_%s_dividends.json" % name)).read_text())
    except FileNotFoundError:
        divs = []
    dmap = {}
    for r in divs:
        dmap[r["day"]] = dmap.get(r["day"], 0.0) + r["amount"]
    adj, prev = {}, None
    for r in rows:
        c = r["c"]
        if prev is None:
            adj[r["day"]] = c
        else:
            ret = (c + dmap.get(r["day"], 0.0)) / prev_c - 1.0
            adj[r["day"]] = adj_last * (1.0 + ret)
        prev_c, adj_last = c, adj[r["day"]]
    days = [r["day"] for r in rows]
    bars = {r["day"]: r for r in rows}
    return dict(days=days, bars=bars, adj=adj, divs=divs, day_set=set(days))


def etf_ret(e, d):
    """Return of the US session that falls inside coin day window d (0 if no session)."""
    days = e["days"]
    j = bisect.bisect_left(days, d)
    if j >= len(days) or days[j] != d:
        return 0.0, None
    if j == 0:
        return 0.0, d
    return e["adj"][d] / e["adj"][days[j - 1]] - 1.0, d


def etf_state(e, shift=1):
    """V7(E1) state of the ETF on its own daily bars (Close>SMA20 & RSI14>50).
    shift=1 -> the state of session D-1 is what window D may use (known at 00:00 UTC D)."""
    days = e["days"]
    closes = [e["adj"][d] for d in days]
    raw, _, _ = L.state_map(days, closes)
    out = {}
    for j, d in enumerate(days):
        src = days[j - shift] if j - shift >= 0 else None
        out[d] = bool(raw[src]) if src else False
    return out


# ------------------------------------------------------------- indicators
def state_series(days, closes, sma_n, rsi_n, rsi_thr=50.0):
    m = L.sma(closes, sma_n)
    r = L.rsi_wilder(closes, rsi_n)
    out = {}
    for i, d in enumerate(days):
        a, b = m[i], r[i]
        out[d] = bool(a is not None and b is not None and closes[i] > a and b > rsi_thr)
    return out


def vol20(days, closes):
    """Annualised 20-bar realised vol of log returns, known at the close of each day."""
    lr = [None] + [math.log(closes[i] / closes[i - 1]) for i in range(1, len(closes))]
    out = {}
    for i, d in enumerate(days):
        if i < 20:
            out[d] = None
            continue
        w = lr[i - 19:i + 1]
        out[d] = st.stdev(w) * math.sqrt(365.0)
    return out


# ------------------------------------------------------------------ engine
def run_port(days, weights, coins, etfs=None, cost=COST, funding=True, liq_check=True):
    """weights[d][sleeve] = target weight for the window that starts at the open of d.

    coins: {name: bars}   (bars[day] has o/h/l/c)
    etfs : {name: etf dict}
    Equity is marked at the close of each coin day. A fractional/oversized weight is
    allowed; every |change| pays `cost`; leverage above 1.0 pays FUND_DAY per day.
    Returns curve, weights history, turnover, funding paid, liquidation info.
    """
    etfs = etfs or {}
    n = len(days)
    eq, peak, mdd = 1.0, 1.0, 0.0
    curve, w_hist = {}, {}
    turn_total, fund_total, cost_total = 0.0, 0.0, 0.0
    liq = dict(events=0, first_day=None, worst_day=None, worst_day_ret=0.0, min_equity=1.0)
    prev_w = {s: 0.0 for s in list(coins) + list(etfs)}
    held = []

    for j, d in enumerate(days):
        w_new = {s: float(weights.get(d, {}).get(s, 0.0)) for s in prev_w}
        turn = sum(abs(w_new[s] - prev_w[s]) for s in prev_w)
        turn_total += turn
        cost_total += cost * turn

        gross = 0.0
        # coins: unchanged weight -> exact close/close ratio (reproduces run_v7 bit for bit);
        # a weight change is filled at the open, so the day splits into gap (old weight)
        # and intraday (new weight), multiplied out so a full flip stays exact.
        for s, bars in coins.items():
            b = bars.get(d)
            if b is None:
                continue
            if j == 0 or days[j - 1] not in bars:
                continue
            pc = bars[days[j - 1]]["c"]
            if w_new[s] == prev_w[s]:
                if w_new[s] != 0.0:
                    gross += w_new[s] * (b["c"] / pc - 1.0)
                continue
            gap = b["o"] / pc - 1.0
            if liq_check and prev_w[s] > 0 and prev_w[s] * gap <= -1.0:
                liq["events"] += 1
                liq["first_day"] = liq["first_day"] or d
            gross += (1.0 + prev_w[s] * gap) * (1.0 + w_new[s] * (b["c"] / b["o"] - 1.0)) - 1.0
            if liq_check and w_new[s] > 1.0 and w_new[s] * (b["l"] / b["o"] - 1.0) <= -1.0:
                liq["events"] += 1
                liq["first_day"] = liq["first_day"] or d
        # ETFs: close-to-close over the US session inside the window
        for s, e in etfs.items():
            if w_new[s] == 0.0:
                continue
            ret, _ = etf_ret(e, d)
            if ret:
                gross += w_new[s] * ret
        fund = 0.0
        if funding:
            fund = FUND_DAY * sum(max(0.0, w_new[s] - 1.0) for s in coins)
            fund_total += fund
        r = (1.0 + gross - fund) * (1.0 - cost * turn) - 1.0
        if r <= -1.0:
            eq = 0.0
        else:
            eq *= (1.0 + r)
        curve[d] = eq
        w_hist[d] = w_new
        if any(w_new[s] > 0 for s in w_new):
            held.append(d)
        peak = max(peak, eq)
        mdd = max(mdd, 1.0 - eq / peak if peak > 0 else 0.0)
        if r < liq["worst_day_ret"]:
            liq["worst_day_ret"], liq["worst_day"] = r, d
        liq["min_equity"] = min(liq["min_equity"], eq)
        prev_w = w_new

    # liquidation of the final position at the last close (same convention as run_v7)
    if curve:
        last_w = w_hist[days[-1]]
        exit_cost = cost * sum(last_w.values())
        cost_total += exit_cost
        curve[days[-1]] = curve[days[-1]] * (1.0 - exit_cost)

    return dict(curve=curve, final=curve[days[-1]] if days else 1.0, mdd=mdd, w_hist=w_hist,
                turnover=turn_total, funding=fund_total, cost=cost_total, liq=liq,
                exposure=st.mean([sum(w_hist[d].values()) for d in days]) if days else 0.0,
                held_days=set(held))


def metrics(res, days, bh=None):
    cv = [res["curve"][d] for d in days]
    final = res["final"]
    years = len(days) / 365.25
    cagr = (final ** (1 / years) - 1) if years > 0 and final > 0 else None
    rets = [cv[i] / cv[i - 1] - 1 for i in range(1, len(cv)) if cv[i - 1] > 0]
    sd = st.stdev(rets) if len(rets) > 2 else 0.0
    sharpe = (st.mean(rets) / sd * math.sqrt(365)) if sd > 0 else None
    calmar = (cagr / res["mdd"]) if (cagr is not None and res["mdd"] > 1e-9) else None
    out = dict(
        total_return_pct=round((final - 1) * 100, 2),
        cagr_pct=round(cagr * 100, 2) if cagr is not None else None,
        mdd_pct=round(res["mdd"] * 100, 2),
        calmar=round(calmar, 2) if calmar is not None else None,
        sharpe=round(sharpe, 2) if sharpe is not None else None,
        exposure_pct=round(res["exposure"] * 100, 1),
        turnover_per_year=round(res["turnover"] / years, 1) if years else None,
        cost_drag_pct_per_year=round(100 * res["cost"] / years, 2) if years else None,
        funding_pct_per_year=round(100 * res["funding"] / years, 2) if years else None,
        worst_day_pct=round(res["liq"]["worst_day_ret"] * 100, 2),
        worst_day=res["liq"]["worst_day"],
        liq_events=res["liq"]["events"],
        days=len(days), first=days[0], last=days[-1],
    )
    if bh is not None:
        by = len(days) / 365.25
        out.update(bh_pct=round((bh["final"] - 1) * 100, 2),
                   bh_cagr_pct=round((bh["final"] ** (1 / by) - 1) * 100, 2) if by > 0 else None,
                   bh_mdd_pct=round(bh["mdd"] * 100, 2))
    return out


def year_table(res, days):
    rows = []
    for y in sorted({d[:4] for d in days}):
        yd = [d for d in days if d[:4] == y]
        prev = [d for d in days if d[:4] < y]
        base = res["curve"][prev[-1]] if prev else 1.0
        end = res["curve"][yd[-1]]
        r = end / base - 1 if base > 0 else -1.0
        peak, mdd = -1e9, 0.0
        for d in yd:
            peak = max(peak, res["curve"][d])
            mdd = max(mdd, 1 - res["curve"][d] / peak) if peak > 0 else 0.0
        wavg = st.mean([sum(res["w_hist"][d].values()) for d in yd])
        rows.append(dict(year=y, days=len(yd), ret_pct=round(r * 100, 2),
                         mdd_pct=round(mdd * 100, 1), avg_w=round(wavg, 3)))
    return rows


def buy_hold(bars, days, cost=COST):
    return L.buy_hold(bars, days, cost=cost)


def sub_days(days, tag):
    s0, s1 = WINDOWS[tag]
    return [d for d in days if s0 <= d <= s1]


def window_metrics(days, weights, coins, etfs=None, tag="full", **kw):
    wd = sub_days(days, tag)
    res = run_port(wd, weights, coins, etfs=etfs, **kw)
    return metrics(res, wd), res
