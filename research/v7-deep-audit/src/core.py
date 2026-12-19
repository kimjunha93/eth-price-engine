#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
V7 deep audit — core library: data, indicators, backtest engines, metrics.

Conventions
-----------
* Daily bars are Bithumb KRW daily candles labelled by KST date (a '2026-12-18' bar runs
  2026-12-18 00:00 KST -> 2026-12-19 00:00 KST).
* A signal for execution day i is computed from information available at close of day i-1.
* Execution at the open of day i. Costs: one-way fee 4bp (Bithumb promo-tier basis) and
  one-way slippage 5bp (sensitivity 5/10/20/30/50bp elsewhere). Buy fill = open*(1+fee)*(1+slip),
  sell fill = open*(1-fee)*(1-slip).
* Daily equity is marked at the close.
"""
import csv
import math
import os
from datetime import date

import numpy as np

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(BASE, "data")

COINS = ["BTC", "ETH", "XRP", "SOL", "DOGE", "ADA", "AVAX", "LINK", "TRX", "BCH"]
MAJORS = ["BTC", "ETH", "SOL"]
ALTS = ["XRP", "DOGE", "ADA", "AVAX", "LINK", "TRX", "BCH"]
FEE = 0.0004
SLIP = 0.0005
END_DATE = "2026-12-18"
COMMON_START = "2022-03-11"


# ------------------------------------------------------------------ data
def load_daily(path=None):
    """Return {coin: {'dates': [...], 'o','h','l','c','v','val': np.ndarray}}"""
    path = path or os.path.join(DATA, "bithumb_daily.csv")
    by = {}
    with open(path, encoding="utf-8") as f:
        for r in csv.DictReader(f):
            d = by.setdefault(r["coin"], {"dates": [], "o": [], "h": [], "l": [], "c": [], "v": [], "val": []})
            d["dates"].append(r["date"])
            d["o"].append(float(r["open"]))
            d["h"].append(float(r["high"]))
            d["l"].append(float(r["low"]))
            d["c"].append(float(r["close"]))
            d["v"].append(float(r["volume"]))
            d["val"].append(float(r["value_quote"]))
    out = {}
    for coin in COINS:
        if coin not in by:
            continue
        d = by[coin]
        for k in ("o", "h", "l", "c", "v", "val"):
            d[k] = np.asarray(d[k], dtype=float)
        d["coin"] = coin
        d["idx"] = {dt: i for i, dt in enumerate(d["dates"])}
        out[coin] = d
    return out


def load_upbit_daily():
    return load_daily(os.path.join(DATA, "upbit_daily.csv"))


def load_binance_daily():
    return load_daily(os.path.join(DATA, "binance_daily.csv"))


def load_hourly(coin):
    """Return dict ts-> row index arrays: ts list (KST 'YYYY-MM-DDTHH:MM:SS'), o,h,l,c."""
    path = os.path.join(DATA, "bithumb_1h", f"{coin}.csv")
    ts, o, h, l, c, v = [], [], [], [], [], []
    with open(path, encoding="utf-8") as f:
        for r in csv.DictReader(f):
            ts.append(r["ts_kst"])
            o.append(float(r["open"]))
            h.append(float(r["high"]))
            l.append(float(r["low"]))
            c.append(float(r["close"]))
            v.append(float(r["volume"]))
    return {"ts": ts, "o": np.asarray(o), "h": np.asarray(h), "l": np.asarray(l), "c": np.asarray(c),
            "v": np.asarray(v), "idx": {t: i for i, t in enumerate(ts)}}


# ------------------------------------------------------------------ indicators
def sma(x, k):
    x = np.asarray(x, dtype=float)
    out = np.full(len(x), np.nan)
    if len(x) >= k:
        cs = np.cumsum(np.insert(x, 0, 0.0))
        out[k - 1:] = (cs[k:] - cs[:-k]) / k
    return out


def ema(x, k):
    x = np.asarray(x, dtype=float)
    out = np.full(len(x), np.nan)
    if len(x) < k:
        return out
    alpha = 2.0 / (k + 1.0)
    out[k - 1] = x[:k].mean()
    for i in range(k, len(x)):
        out[i] = alpha * x[i] + (1 - alpha) * out[i - 1]
    return out


def rsi_wilder(c, k=14):
    """Wilder RSI: seed = simple mean of first k changes, then Wilder smoothing."""
    c = np.asarray(c, dtype=float)
    n = len(c)
    out = np.full(n, np.nan)
    if n <= k:
        return out
    ch = np.diff(c)
    ag = np.maximum(ch[:k], 0).sum() / k
    al = np.maximum(-ch[:k], 0).sum() / k
    out[k] = 100.0 if al == 0 else 100.0 - 100.0 / (1.0 + ag / al)
    for i in range(k + 1, n):
        ag = ((k - 1) * ag + max(ch[i - 1], 0.0)) / k
        al = ((k - 1) * al + max(-ch[i - 1], 0.0)) / k
        out[i] = 100.0 if al == 0 else 100.0 - 100.0 / (1.0 + ag / al)
    return out


def atr(h, l, c, k=14):
    h, l, c = map(lambda z: np.asarray(z, dtype=float), (h, l, c))
    n = len(c)
    tr = np.full(n, np.nan)
    tr[0] = h[0] - l[0]
    for i in range(1, n):
        tr[i] = max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1]))
    out = np.full(n, np.nan)
    if n <= k:
        return out
    out[k] = tr[1:k + 1].mean()
    for i in range(k + 1, n):
        out[i] = (out[i - 1] * (k - 1) + tr[i]) / k
    return out


def adx(h, l, c, k=14):
    h, l, c = map(lambda z: np.asarray(z, dtype=float), (h, l, c))
    n = len(c)
    tr = np.zeros(n)
    pdm = np.zeros(n)
    ndm = np.zeros(n)
    for i in range(1, n):
        tr[i] = max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1]))
        up = h[i] - h[i - 1]
        dn = l[i - 1] - l[i]
        pdm[i] = up if (up > dn and up > 0) else 0.0
        ndm[i] = dn if (dn > up and dn > 0) else 0.0
    out = np.full(n, np.nan)
    if n <= 2 * k + 1:
        return out
    # Wilder smoothing of TR, +DM, -DM with seed = sum over first k
    atr_s = tr[1:k + 1].sum()
    pdm_s = pdm[1:k + 1].sum()
    ndm_s = ndm[1:k + 1].sum()
    dx = np.full(n, np.nan)
    for i in range(k + 1, n):
        atr_s = atr_s - atr_s / k + tr[i]
        pdm_s = pdm_s - pdm_s / k + pdm[i]
        ndm_s = ndm_s - ndm_s / k + ndm[i]
        pdi = 100.0 * pdm_s / atr_s if atr_s > 0 else 0.0
        ndi = 100.0 * ndm_s / atr_s if atr_s > 0 else 0.0
        dx[i] = 100.0 * abs(pdi - ndi) / (pdi + ndi) if (pdi + ndi) > 0 else 0.0
    first = k + 1 + k - 1  # index where k DX values have accumulated: k+1 .. 2k
    if first < n:
        out[first] = np.nanmean(dx[k + 1:first + 1])
        for i in range(first + 1, n):
            out[i] = (out[i - 1] * (k - 1) + dx[i]) / k
    return out


# ------------------------------------------------------------------ signals
def v7_signal(c, sma_k=20, rsi_k=14, rsi_th=50.0):
    """Signal evaluated at close: close > SMA(sma_k) AND RSI(rsi_k) > rsi_th."""
    s = sma(c, sma_k)
    r = rsi_wilder(c, rsi_k)
    with np.errstate(invalid="ignore"):
        return (c > s) & (r > rsi_th)


def shift_to_exec(sig):
    """Target for execution day i = signal of day i-1 (day 0 = False)."""
    t = np.zeros(len(sig), dtype=bool)
    t[1:] = sig[:-1]
    return t


# ------------------------------------------------------------------ engines
def _dates_diff_days(d0, d1):
    return (date.fromisoformat(d1[:10]) - date.fromisoformat(d0[:10])).days


def run_binary(d, target, fee=FEE, slip=SLIP, start_idx=0, initial=1.0, end_idx=None):
    """
    All-in / all-out engine on one coin.
    d        : bar dict for the coin (o, c, dates)
    target   : bool array - True => want to be long on this day (exec at open)
    returns dict(eq (from start_idx..end_idx), dates, pos(bool per day), trades, open_trade, cost_paid)
    """
    n = len(d["dates"]) if end_idx is None else end_idx
    op, cl = d["o"], d["c"]
    buy_mult = (1 + fee) * (1 + slip)
    sell_mult = (1 - fee) * (1 - slip)
    cash = initial
    shares = 0.0
    holding = False
    entry = None
    eq_list = []
    dates = []
    pos = []
    trades = []
    cost = 0.0
    for i in range(start_idx, n):
        if target[i] and not holding:
            fill = op[i] * buy_mult
            cost += cash * (1 - 1.0 / buy_mult)
            shares = cash / fill
            cash = 0.0
            holding = True
            entry = {"entry_idx": i, "entry_date": d["dates"][i], "entry_price": float(op[i]),
                     "entry_fill": float(fill)}
        elif (not target[i]) and holding:
            fill = op[i] * sell_mult
            proceeds = shares * fill
            cost += shares * (op[i] - fill)
            trades.append({
                "coin": d.get("coin"), "entry_idx": entry["entry_idx"], "entry_date": entry["entry_date"],
                "entry_price": entry["entry_price"], "entry_fill": entry["entry_fill"],
                "exit_idx": i, "exit_date": d["dates"][i], "exit_price": float(op[i]), "exit_fill": float(fill),
                "ret": float(fill / entry["entry_fill"] - 1.0),
                "hold_days": _dates_diff_days(entry["entry_date"], d["dates"][i]),
                "status": "closed"})
            cash = proceeds
            shares = 0.0
            holding = False
            entry = None
        eq = shares * cl[i] if holding else cash
        eq_list.append(eq)
        dates.append(d["dates"][i])
        pos.append(holding)
    open_trade = None
    if holding:
        last = n - 1
        open_trade = {"coin": d.get("coin"), "entry_idx": entry["entry_idx"], "entry_date": entry["entry_date"],
                      "entry_price": entry["entry_price"], "entry_fill": entry["entry_fill"],
                      "exit_idx": None, "exit_date": d["dates"][last], "exit_price": float(cl[last]),
                      "ret": float(cl[last] / entry["entry_fill"] - 1.0),
                      "hold_days": _dates_diff_days(entry["entry_date"], d["dates"][last]),
                      "status": "open_mtm"}
    eq = np.asarray(eq_list, dtype=float)
    return {"eq": eq, "dates": dates, "pos": np.asarray(pos, dtype=bool), "trades": trades,
            "open_trade": open_trade, "cost_paid": cost, "start_idx": start_idx,
            "end_date": dates[-1] if dates else None}


def run_portfolio(market, coins, weight_fn, dates, fee=FEE, slip=SLIP, initial=1.0):
    """
    Integrated multi-coin account, DAILY rebalanced to target weights at each day's open.
    weight_fn(coin, i, date) -> target fraction of TOTAL equity for that coin on that day
    (must be decided from information up to close of the previous day).
    Returns equity (aligned with dates), cash_ratio series, turnover, cost.
    """
    n = len(dates)
    idx = {}
    for c in coins:
        m = market[c]["idx"]
        idx[c] = np.array([m.get(dt, -1) for dt in dates])
    # require all present (common window)
    cash = initial
    shares = {c: 0.0 for c in coins}
    eq = np.empty(n)
    cash_ratio = np.empty(n)
    turnover = 0.0
    cost = 0.0
    buy_mult = (1 + fee) * (1 + slip)
    sell_mult = (1 - fee) * (1 - slip)
    for i in range(n):
        # value at open
        v_open = cash
        for c in coins:
            j = idx[c][i]
            if j >= 0:
                v_open += shares[c] * market[c]["o"][j]
        for c in coins:
            j = idx[c][i]
            if j < 0:
                continue
            op = market[c]["o"][j]
            w = weight_fn(c, i, dates[i])
            target_val = w * v_open
            cur_val = shares[c] * op
            delta = target_val - cur_val
            if abs(delta) > 1e-12 * max(1.0, v_open):
                turnover += abs(delta) / v_open
                if delta > 0:
                    cost += delta * (1 - 1.0 / buy_mult)
                    shares[c] += delta / (op * buy_mult)
                    cash -= delta
                else:
                    proceeds = (-delta) * sell_mult
                    cost += (-delta) - proceeds
                    shares[c] -= (-delta) / op
                    cash += proceeds
        v = cash
        invested = 0.0
        for c in coins:
            j = idx[c][i]
            if j >= 0:
                val = shares[c] * market[c]["c"][j]
                v += val
                invested += val
        eq[i] = v
        cash_ratio[i] = 1.0 - (invested / v if v > 0 else 0.0)
    return {"eq": eq, "dates": list(dates), "cash_ratio": cash_ratio, "turnover": turnover, "cost": cost}


def run_portfolio_event(market, coins, weight_fn, dates, fee=FEE, slip=SLIP, initial=1.0):
    """
    Integrated account that trades ONLY when the target-weight vector changes (buy-and-hold
    between changes). On a change day at the open the account is rebalanced to the new target
    weights (sell excess first, then buy), using that day's open.
    """
    n = len(dates)
    idx = {c: np.array([market[c]["idx"].get(dt, -1) for dt in dates]) for c in coins}
    cash = initial
    shares = {c: 0.0 for c in coins}
    eq = np.empty(n)
    cash_ratio = np.empty(n)
    prev_w = None
    cost = 0.0
    turnover = 0.0
    buy_mult = (1 + fee) * (1 + slip)
    sell_mult = (1 - fee) * (1 - slip)
    event_count = 0
    for i in range(n):
        w = np.array([weight_fn(c, i, dates[i]) for c in coins])
        if prev_w is None or np.max(np.abs(w - prev_w)) > 1e-9:
            v_open = cash + sum(shares[c] * market[c]["o"][idx[c][i]] for c in coins if idx[c][i] >= 0)
            # sells
            for k, c in enumerate(coins):
                j = idx[c][i]
                if j < 0:
                    continue
                op = market[c]["o"][j]
                target_val = w[k] * v_open
                cur_val = shares[c] * op
                if cur_val > target_val + 1e-12 * v_open:
                    sell_val = cur_val - target_val
                    proceeds = sell_val * sell_mult
                    cost += sell_val - proceeds
                    turnover += sell_val / v_open
                    shares[c] -= sell_val / op
                    cash += proceeds
            # buys
            for k, c in enumerate(coins):
                j = idx[c][i]
                if j < 0:
                    continue
                op = market[c]["o"][j]
                target_val = w[k] * v_open
                cur_val = shares[c] * op
                if target_val > cur_val + 1e-12 * v_open:
                    buy_val = target_val - cur_val
                    if buy_val > cash:
                        buy_val = cash
                    cash -= buy_val
                    cost += buy_val * (1 - 1.0 / buy_mult)
                    turnover += buy_val / v_open
                    shares[c] += buy_val / (op * buy_mult)
            prev_w = w
            event_count += 1
        v = cash + sum(shares[c] * market[c]["c"][idx[c][i]] for c in coins if idx[c][i] >= 0)
        eq[i] = v
        inv = sum(shares[c] * market[c]["c"][idx[c][i]] for c in coins if idx[c][i] >= 0)
        cash_ratio[i] = 1.0 - inv / v
    return {"eq": eq, "dates": list(dates), "cash_ratio": cash_ratio, "turnover": turnover, "cost": cost,
            "events": event_count}


# ------------------------------------------------------------------ metrics
def cagr(eq_end, d0, d1):
    yrs = _dates_diff_days(d0, d1) / 365.25
    if yrs <= 0:
        return None
    if eq_end <= 0:
        return -1.0
    return float(eq_end ** (1.0 / yrs) - 1.0)


def max_drawdown(eq):
    eq = np.asarray(eq, dtype=float)
    peak = np.maximum.accumulate(eq)
    dd = eq / peak - 1.0
    return float(dd.min())


def drawdown_duration(eq, dates=None):
    """Longest peak-to-recovery span in calendar days (0 until prior peak regained)."""
    eq = np.asarray(eq, dtype=float)
    peak = -1.0
    peak_idx = 0
    max_len = 0
    for i, v in enumerate(eq):
        if v >= peak:
            peak = v
            peak_idx = i
        else:
            if dates:
                ln = _dates_diff_days(dates[peak_idx], dates[i])
            else:
                ln = i - peak_idx
            if ln > max_len:
                max_len = ln
    if dates and eq[-1] < np.max(eq):
        # ongoing drawdown to the end
        pk = int(np.argmax(eq))
        max_len = max(max_len, _dates_diff_days(dates[pk], dates[-1]))
    return int(max_len)


def _clean(x, nd=6):
    if x is None:
        return None
    if isinstance(x, (float, np.floating)):
        if math.isnan(x) or math.isinf(x):
            return None
        return round(float(x), nd)
    if isinstance(x, (np.integer,)):
        return int(x)
    return x


def daily_returns(eq):
    eq = np.asarray(eq, dtype=float)
    return eq[1:] / eq[:-1] - 1.0


def perf_metrics(eq, dates, trades=None, cash_ratio=None, open_trade=None, eq0=1.0):
    eq = np.asarray(eq, dtype=float)
    r = daily_returns(eq)
    n = len(eq)
    out = {
        "start": dates[0], "end": dates[-1], "days": _dates_diff_days(dates[0], dates[-1]),
        "total_return": eq[-1] / eq0 - 1.0 if n else None,
        "cagr": cagr(eq[-1] / eq0, dates[0], dates[-1]) if n else None,
        "mdd": max_drawdown(eq),
        "sharpe": (float(r.mean() / r.std(ddof=1) * math.sqrt(365)) if n > 2 and r.std(ddof=1) > 0 else None),
        "sortino": (float(r.mean() * math.sqrt(365) / math.sqrt(np.mean(np.minimum(r, 0) ** 2)))
                    if n > 2 and np.mean(np.minimum(r, 0) ** 2) > 0 else None),
        "vol_annual": float(r.std(ddof=1) * math.sqrt(365)) if n > 2 else None,
        "calmar": None,
        "dd_duration_days": drawdown_duration(eq, dates),
    }
    if out["cagr"] is not None and out["mdd"] < 0:
        out["calmar"] = out["cagr"] / abs(out["mdd"])
    if cash_ratio is not None:
        out["avg_cash"] = float(np.mean(cash_ratio))
    if trades is not None:
        out.update(trade_stats(trades))
    out["_eq"] = eq
    out["_dates"] = dates
    return out


def trade_stats(trades):
    if not trades:
        return {"trades": 0}
    rets = np.array([t["ret"] for t in trades], dtype=float)
    wins = rets[rets > 0]
    losses = rets[rets <= 0]
    out = {
        "trades": int(len(rets)),
        "wins": int(len(wins)),
        "win_rate": float(len(wins) / len(rets)),
        "avg_win": float(wins.mean()) if len(wins) else 0.0,
        "avg_loss": float(losses.mean()) if len(losses) else 0.0,
        "payoff": float(wins.mean() / abs(losses.mean())) if len(wins) and len(losses) and losses.mean() != 0 else None,
        "profit_factor": float(wins.sum() / abs(losses.sum())) if len(losses) and losses.sum() != 0 else None,
        "expectancy": float(rets.mean()),
        "median_ret": float(np.median(rets)),
        "avg_hold_days": float(np.mean([t["hold_days"] for t in trades])),
        "avg_hold_win": float(np.mean([t["hold_days"] for t in trades if t["ret"] > 0])) if len(wins) else None,
        "avg_hold_loss": float(np.mean([t["hold_days"] for t in trades if t["ret"] <= 0])) if len(losses) else None,
    }
    # max consecutive losses (by exit order)
    ts = sorted(trades, key=lambda t: (t["exit_date"], t.get("coin", "")))
    cur = mx = 0
    for t in ts:
        if t["ret"] <= 0:
            cur += 1
            mx = max(mx, cur)
        else:
            cur = 0
    out["max_consec_losses"] = mx
    return out


def summary_metrics(eq, dates, trades=None, cash_ratio=None, open_trade=None, eq0=1.0):
    """perf_metrics without the raw series."""
    m = perf_metrics(eq, dates, trades, cash_ratio, open_trade, eq0)
    m.pop("_eq", None)
    m.pop("_dates", None)
    return {k: _clean(v) for k, v in m.items()}


# ------------------------------------------------------------------ regime labels (BTC 90d return)
def btc_regime_labels(bars_btc, up_th=0.10, down_th=-0.10, lookback=90):
    """date -> 'up' | 'down' | 'side' using BTC's trailing 90-calendar-day return (bar-index)."""
    c = bars_btc["c"]
    dates = bars_btc["dates"]
    lab = {}
    for i, dt in enumerate(dates):
        if i < lookback:
            lab[dt] = None
        else:
            r = c[i] / c[i - lookback] - 1.0
            lab[dt] = "up" if r >= up_th else ("down" if r <= down_th else "side")
    return lab


def regime_performance(eq, dates, labels):
    eq = np.asarray(eq, dtype=float)
    r = daily_returns(eq)
    d = dates[1:]
    acc = {"up": [], "down": [], "side": []}
    for dt, rr in zip(d, r):
        lb = labels.get(dt)
        if lb:
            acc[lb].append(rr)
    out = {}
    for k, v in acc.items():
        if v:
            v = np.asarray(v)
            out[k] = {"days": int(len(v)), "total_return": float(np.prod(1 + v) - 1),
                      "ann_return": float(np.prod(1 + v) ** (365.25 / len(v)) - 1), "vol": float(v.std(ddof=1) * math.sqrt(365)),
                      "share_days": float(len(v) / len(d))}
        else:
            out[k] = {"days": 0}
    return out


def rolling_windows(eq, dates, windows=(90, 180, 365)):
    """For each window length: all rolling window returns and within-window max drawdowns."""
    eq = np.asarray(eq, dtype=float)
    n = len(eq)
    out = {}
    for w in windows:
        if n <= w:
            out[str(w)] = None
            continue
        rets = []
        mdds = []
        for i in range(0, n - w):
            seg = eq[i:i + w + 1]
            rets.append(seg[-1] / seg[0] - 1.0)
            mdds.append(max_drawdown(seg))
        rets = np.asarray(rets)
        mdds = np.asarray(mdds)

        def q(a, p):
            return float(np.percentile(a, p))
        out[str(w)] = {
            "windows": int(len(rets)),
            "return_mean": float(rets.mean()), "return_median": float(np.median(rets)),
            "return_p5": q(rets, 5), "return_p25": q(rets, 25), "return_p75": q(rets, 75), "return_p95": q(rets, 95),
            "return_min": float(rets.min()), "return_max": float(rets.max()),
            "prob_negative": float((rets < 0).mean()),
            "mdd_median": float(np.median(mdds)), "mdd_p5": q(mdds, 5), "mdd_worst": float(mdds.min()),
            "mdd_mean": float(mdds.mean()),
        }
    return out
