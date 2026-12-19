#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Shared helpers for the V7 deep audit test scripts."""
import json
import math
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import core  # noqa

BASE = core.BASE
RES = os.path.join(BASE, "results")
os.makedirs(RES, exist_ok=True)

_MK = None


def mk():
    global _MK
    if _MK is None:
        _MK = core.load_daily()
    return _MK


def json_safe(o):
    if isinstance(o, dict):
        return {str(k): json_safe(v) for k, v in o.items() if not str(k).startswith("_")}
    if isinstance(o, (list, tuple)):
        return [json_safe(v) for v in o]
    if isinstance(o, (np.floating, float)):
        v = float(o)
        if math.isnan(v) or math.isinf(v):
            return None
        return v
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.bool_,)):
        return bool(o)
    if isinstance(o, np.ndarray):
        return json_safe(o.tolist())
    return o


def save_result(name, obj):
    p = os.path.join(RES, f"{name}.json")
    with open(p, "w", encoding="utf-8") as f:
        json.dump(json_safe(obj), f, ensure_ascii=False, indent=1)
    print("saved", p, flush=True)


def load_result(name):
    p = os.path.join(RES, f"{name}.json")
    if os.path.exists(p):
        return json.load(open(p, encoding="utf-8"))
    return None


def common_dates(mk_, coins, start, end):
    s = None
    for c in coins:
        ds = set(mk_[c]["dates"])
        s = ds if s is None else (s & ds)
    return sorted(d for d in s if start <= d <= end)


def all_dates(mk_, coins, start, end):
    """Union calendar from a reference coin (BTC, all days after 2016)."""
    ref = "BTC" if "BTC" in mk_ else coins[0]
    return [d for d in mk_[ref]["dates"] if start <= d <= end]


def run_sleeve(mk_, coin, start, end, target=None, fee=core.FEE, slip=core.SLIP, bars=None):
    d = bars if bars is not None else mk_[coin]
    si, ei = d["idx"][start], d["idx"][end] + 1
    tg = target if target is not None else core.shift_to_exec(core.v7_signal(d["c"]))
    return core.run_binary(d, tg, fee=fee, slip=slip, start_idx=si, end_idx=ei)


def basket(sleeves, coins=None):
    """Independent equal-capital sleeves (each starts 1.0 at window start), no rebalancing."""
    coins = coins or list(sleeves.keys())
    eq = np.mean([sleeves[c]["eq"] for c in coins], axis=0)
    dates = sleeves[coins[0]]["dates"]
    pos = np.mean([sleeves[c]["pos"].astype(float) for c in coins], axis=0)
    trades = []
    for c in coins:
        trades.extend(sleeves[c]["trades"])
    return {"eq": eq, "dates": dates, "pos": pos, "cash_ratio": 1.0 - pos, "trades": trades,
            "open_trades": [sleeves[c]["open_trade"] for c in coins if sleeves[c].get("open_trade")]}


def basket_metrics(sleeves, coins=None, labels=None):
    b = basket(sleeves, coins)
    m = core.summary_metrics(b["eq"], b["dates"], b["trades"], b["cash_ratio"])
    m["trades"] = len(b["trades"])
    if labels:
        m["regimes"] = core.regime_performance(b["eq"], b["dates"], labels)
    return m, b


def rebalanced_portfolio(sleeve_eq, dates, freq, fee=core.FEE, slip=core.SLIP):
    """Rebalance capital equally across sleeve equity curves.
    freq: None | 'M' | 'Q'.  Costs charged on rebalance turnover (2*turnover*(fee+slip))."""
    coins = list(sleeve_eq.keys())
    N = len(coins)
    E = np.array([sleeve_eq[c] for c in coins], dtype=float)  # N x T (each starts 1.0)
    R = E[:, 1:] / E[:, :-1] - 1.0
    T = len(dates)
    w = np.ones(N) / N
    eq = np.empty(T)
    eq[0] = 1.0
    cost_total = 0.0
    rebal_days = 0
    for t in range(1, T):
        dt = dates[t]
        prev = dates[t - 1]
        do = False
        if freq == "M" and dt[:7] != prev[:7]:
            do = True
        elif freq == "Q" and (int(dt[5:7]) - 1) // 3 != (int(prev[5:7]) - 1) // 3:
            do = True
        val = eq[t - 1]
        if do:
            turnover = 0.5 * np.abs(w - 1.0 / N).sum()
            cost = 2 * turnover * (fee + slip)
            cost_total += cost
            rebal_days += 1
            val = val * (1 - cost)
            w = np.ones(N) / N
        rp = float(np.dot(w, R[:, t - 1]))
        eq[t] = val * (1 + rp)
        w = w * (1 + R[:, t - 1]) / (1 + rp)
    return {"eq": eq, "dates": dates, "cost_total": cost_total, "rebal_days": rebal_days}


def regime_labels():
    return core.btc_regime_labels(mk()["BTC"])


def fmt_pct(x, nd=1):
    return "n/a" if x is None else f"{x*100:.{nd}f}%"
