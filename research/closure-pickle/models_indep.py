# -*- coding: utf-8 -*-
"""Model definitions for the independent engine (rules written in PLAN/README/COVERAGE).

Configs are expressed as arrays on the si grid: w (si,10), sig (si,10 bool),
ent (si,10 bool), opts.  Exotic optimiser/HMM/ML models are built in audit_main
where needed; this module covers every model whose rule is a closed-form formula.
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd

from indep_engine import COINS, HERE, RESEARCH, CLOSURE, START, END, YEAR_DAYS

EXOTIC = ["RP", "HRP", "Shrink", "MinVar", "MaxDiv", "CVaR", "Corr", "HMM", "ML"]


def _asof_si(series: pd.Series, si: pd.DatetimeIndex, lag_days: int, tol_days: int = 10) -> np.ndarray:
    tgt = si - pd.Timedelta(days=lag_days)
    s = series.dropna()
    pos = s.index.searchsorted(tgt, side="right") - 1
    vals = np.full(len(tgt), np.nan)
    ok = pos >= 0
    u = np.where(ok, pos, 0)
    dt = np.where(ok, (tgt - s.index[u]).days, 10 ** 6)
    good = ok & (dt <= tol_days)
    vals[good] = s.to_numpy(float)[u[good]]
    return vals


def _si_series(x, si):
    """Re-index a full-history pandas object onto si (dates missing -> NaN).
    Boolean sources are returned as bool with missing dates -> False (needed for truncated builds)."""
    y = x.reindex(si)
    if isinstance(x, pd.Series) and str(x.dtype) == "bool":
        return np.nan_to_num(y.astype(float).to_numpy(), nan=0.0).astype(bool)
    if isinstance(x, pd.DataFrame) and str(x.dtypes.iloc[0]) == "bool":
        return np.nan_to_num(y.astype(float).to_numpy(), nan=0.0).astype(bool)
    return y.to_numpy()


def build_configs(F: dict):
    """Return (configs, meta) for all closed-form models (everything except EXOTIC)."""
    si = F["si"]
    idx = F["idx"]
    n = len(si)
    # full-history frames (dates from the raw file, up to END)
    fc = F["fullclose"]                               # close, full dates
    r = np.log(fc).diff()                             # log returns, full dates
    o = F["o"]; c = F["c"]; h = F["h"]; l = F["l"]
    val = F["vol"]; volume = F["volume"]
    S = F["S"]; W = F["W"]; A = F["A"][:, 0]; H = F["H"][:, 0]
    E = F["E"][:, 0]; B = F["B"][:, 0]; Fg = F["F"][:, 0]

    def broadcast(x):
        x = np.asarray(x, float)
        if x.ndim == 0:
            x = np.full((n, 10), float(x))
        elif x.ndim == 1:
            x = np.broadcast_to(x[:, None], (n, 10))
        return x

    def cfg(w=0.1, sig=None, ent=None, scale=None, **o_):
        ww = broadcast(w)
        sg = broadcast(S if sig is None else sig)
        en = broadcast(True if ent is None else ent)
        sc = broadcast(default_scale if scale is None else scale)
        d = dict(w=(ww * sc).astype(float), sig=(sg > 0).astype(bool), ent=(en > 0).astype(bool))
        d.update(o_)
        return d

    default_scale = np.where(A, 1.0, 0.5)
    ma20 = fc.rolling(20).mean(); ma50 = fc.rolling(50).mean(); ma200 = fc.rolling(200).mean()
    sd20 = fc.rolling(20).std()

    # v20: annualised 20-day return stdev on full history (pandas rolling std, ddof=1)
    v20 = r.rolling(20).std() * np.sqrt(365.0)
    mom = fc.pct_change(60, fill_method=None)
    strength = mom / v20

    C = {}

    # ---- core & prior models
    C["V7"] = cfg(0.1, scale=1.0, slot=True)
    C["Equal"] = cfg(0.1, scale=1.0)
    C["D"] = cfg(W, scale=default_scale)
    C["FZ"] = cfg(0.1, scale=1.0, sig=(S & E[:, None]), ent=Fg, slot=True)
    C["T9"] = cfg(W, scale=default_scale, winner=True, band=0.01)
    C["T10"] = cfg(W, scale=default_scale, winner=True, band=0.01, defense=True)
    C["Dgate"] = cfg(W, scale=default_scale, sig=(S & E[:, None]), ent=Fg)
    C["Hybrid"] = cfg(W, scale=default_scale, winner=True, defense=True, band=0.01, sig=(S & E[:, None]), ent=Fg)
    C["BuyHold"] = cfg(0.1, sig=np.ones((n, 10), bool), scale=1.0, hold=True)
    bw = np.zeros((n, 10)); bw[:, 0] = 1.0
    C["BTC_hold"] = cfg(bw, sig=np.ones((n, 10), bool), scale=1.0, hold=True)

    # ---- volatility / sizing variants
    inv_v20 = 1.0 / v20
    ivw = _si_series(inv_v20.div(inv_v20.sum(axis=1), axis=0), si)
    C["InverseVol"] = cfg(ivw)
    rm = r.mean(axis=1)
    hk = (0.5 * rm.rolling(90).mean() / rm.rolling(90).var()).clip(0, 1)
    C["HalfKelly"] = cfg(W, scale=_si_series(hk, si))
    vt = (0.25 / rm.rolling(30).std() / np.sqrt(365.0)).clip(0, 1)
    C["VolTarget"] = cfg(W, scale=_si_series(vt, si))
    C["Cash20"] = cfg(W, scale=0.8)
    C["NoBTCfilter"] = cfg(W, scale=1.0)
    C["RiskOff"] = cfg(W, scale=A.astype(float))
    C["Regime"] = cfg(W, scale=default_scale, defense=True)
    v20b = _si_series(v20.BTC, si)
    C["HighVol"] = cfg(W, scale=np.where(v20b > 0.6, 0.5, 1.0))
    # HMM & ML filled by audit_main (exotic)
    zf = (r.BTC / r.BTC.rolling(60).std().shift(1)).fillna(0.0).to_numpy()
    cus = np.empty(len(zf))
    cs = 0.0
    for i_, x in enumerate(zf):
        cs = min(0.0, cs + x + 0.25)
        cus[i_] = 0.5 if cs < -3 else 1.0
    cp_full = pd.Series(cus, index=fc.index)
    C["ChangePoint"] = cfg(W, scale=_si_series(cp_full, si))

    # ---- momentum / mean-reversion signals
    C["MA"] = cfg(W, sig=(S & _si_series(ma20 > ma50, si)))
    C["TimeMom"] = cfg(W, sig=(_si_series(mom > 0, si)))
    C["Rank"] = cfg(W, sig=(S & _si_series(mom.rank(axis=1) > 5, si)))
    C["AdjMom"] = cfg(W, sig=(S & _si_series(strength.rank(axis=1) > 5, si)))
    ssum = S.sum(axis=1)                        # S is already on the si grid
    C["Breadth"] = cfg(W, scale=(0.5 + 0.5 * (ssum >= 5)) * (0.5 + 0.5 * A))
    C["Strength"] = cfg(W, scale=0.5 + np.clip(_si_series(strength, si), 0, 0.5))
    cond_rev = (fc < ma20 - 2 * sd20) & (fc > ma200)
    C["Revert"] = cfg(W, sig=(S | _si_series(cond_rev, si)))
    p10 = fc.pct_change(10, fill_method=None).shift(1)
    rr = _si_series(r, si)
    C["Reentry"] = cfg(W, sig=(S | (_si_series(p10, si) < -0.15) & (rr > 0.05)))
    vote = S.astype(int) + _si_series(mom > 0, si).astype(int) + _si_series(ma20 > ma50, si).astype(int)
    C["Vote"] = cfg(W, sig=(vote >= 2))

    # ---- allocation / universe variants
    rel = (fc["ETH"] / fc["BTC"]).pct_change(20, fill_method=None) > 0
    relv = _si_series(rel, si)
    rot_a = np.array([0.15, 0.35] + [0.0625] * 8)
    rot_b = np.array([0.5, 0.2] + [0.0375] * 8)
    C["Rotation"] = cfg(np.where(relv[:, None], rot_a[None, :], rot_b[None, :]))
    l2 = np.zeros((n, 10)); l2[:, :2] = 0.5
    C["Large2"] = cfg(l2)
    C["TurnoverTop5"] = cfg(W, sig=(S & _si_series(F["full_val"].rolling(30).mean().rank(axis=1) > 5, si)))
    C["Value"] = cfg(W, sig=(S & _si_series(F["full_val"] > F["full_val"].rolling(20).mean(), si)))
    C["Volume"] = cfg(W, sig=(S & _si_series(F["full_vol"] > F["full_vol"].rolling(20).mean(), si)))

    # ---- entry/exit filters (ATR/Trail computed on full history, then sliced to si)
    fo = F["full_open"]; fh = F["full_high"]; fl = F["full_low"]
    trf = np.maximum.reduce([fh - fl, np.abs(fh - fc.shift(1)), np.abs(fl - fc.shift(1))])
    atr14 = pd.DataFrame(trf, index=fc.index, columns=fc.columns).rolling(14).mean()
    hmax20 = fh.rolling(20).max()
    C["ATR"] = cfg(W, sig=(S & _si_series(fc > hmax20 - 3 * atr14, si)))
    C["Trail"] = cfg(W, sig=(S & _si_series(fc > fc.rolling(20).max() * 0.9, si)))
    crash_gate = _si_series(r.BTC > -0.07, si)
    C["Crash"] = cfg(W, sig=(S & crash_gate[:, None]))
    C["Drawdown"] = cfg(W, scale=default_scale, dd=True)
    C["FastRestore"] = cfg(W, scale=default_scale, dd=True, restore=True)
    C["FZrisk"] = cfg(0.1, scale=0.5 + 0.5 * A, sig=(S & E[:, None]), ent=Fg, slot=True)
    C["FZdraw"] = cfg(0.1, scale=1.0, sig=(S & E[:, None]), ent=Fg, slot=True, dd=True)
    C["FZdaily"] = cfg(0.1, scale=1.0, sig=(S & E[:, None]), ent=Fg)
    C["FZblend"] = cfg(0.5 * W + 0.05, scale=1.0, sig=(S & E[:, None]), ent=Fg)
    adw = np.where(H[:, None], 0.1, W)               # W.where(~H, 0.1)
    C["AttackDefense"] = cfg(adw, scale=0.5 + 0.5 * A, sig=(S & E[:, None]), ent=Fg)
    C["ETFonly"] = cfg(W, scale=default_scale, sig=(S & E[:, None]))
    C["FearOnly"] = cfg(W, scale=default_scale, ent=Fg)

    # ---- flow gate family (ETF series recomputed here from raw file)
    X = pd.read_csv(CLOSURE / "external/panel.csv", parse_dates=["date"]).set_index("date")
    etf_e = pd.read_csv(RESEARCH / "final-synthesis/data/etf_flows_eth.csv", parse_dates=["date"]).set_index("date").sort_index()["total_net_flow_musd"]
    etf_b = pd.read_csv(RESEARCH / "final-synthesis/data/etf_flows_btc.csv", parse_dates=["date"]).set_index("date").sort_index()["total_net_flow_musd"]
    fng = pd.read_csv(RESEARCH / "final-synthesis/data/fng_daily.csv", parse_dates=["date"]).set_index("date").sort_index()["value"]

    def gate_from(series, lag, nwin=25):
        sm = series.rolling(nwin).sum()
        v = _asof_si(sm, si, lag)
        return ~(v <= 0), v

    def fear_entry(lag):
        v = _asof_si(fng, si, lag)
        return ~(v <= 15)

    C["BTCflow"] = cfg(W, scale=default_scale, sig=(S & B[:, None]), ent=Fg)
    C["Both"] = cfg(W, scale=default_scale, sig=(S & (E & B)[:, None]), ent=Fg)
    C["Either"] = cfg(W, scale=default_scale, sig=(S & (E | B)[:, None]), ent=Fg)
    acc = ~(_asof_si(etf_e.rolling(25).sum().diff(5), si, 2) <= 0)
    C["Acceleration"] = cfg(W, scale=default_scale, sig=(S & acc[:, None]), ent=Fg)
    strict = _asof_si(etf_e.rolling(25).sum(), si, 2) > 0
    C["StrictETF"] = cfg(W, scale=default_scale, sig=(S & strict[:, None]), ent=Fg)
    for nwin in [20, 25, 30]:
        for lag in [1, 2, 3]:
            if nwin == 25 and lag == 2:
                continue
            g, _ = gate_from(etf_e, lag, nwin)
            C[f"Flow{nwin}lag{lag}"] = cfg(W, scale=default_scale, sig=(S & g[:, None]), ent=fear_entry(max(1, lag - 1)))
    for capv in [1.0, 1.25, 2.0]:
        C["Cap" + (str(int(capv)) if capv == int(capv) else str(capv))] = cfg(
            W, scale=default_scale, sig=(S & E[:, None]), ent=Fg, winner=True, defense=True, band=0.01, cap=capv)
    for b in [0.0, 0.005, 0.01, 0.02]:
        nm = str(b).rstrip("0").rstrip(".") if b != 0 else "0"
        C[f"Db{nm}"] = cfg(W, scale=default_scale, sig=(S & E[:, None]), ent=Fg, band=b)
        C[f"Hb{nm}"] = cfg(W, scale=default_scale, sig=(S & E[:, None]), ent=Fg, winner=True, defense=True, band=b)
    C["Week"] = cfg(W, scale=default_scale, sig=(S & E[:, None]), ent=Fg, freq=7.0)
    C["Month"] = cfg(W, scale=default_scale, sig=(S & E[:, None]), ent=Fg, freq=30.0)
    C["Event"] = cfg(W, scale=default_scale, sig=(S & E[:, None]), ent=Fg, freq=-1.0)
    C["Minimum"] = cfg(W, scale=default_scale, sig=(S & E[:, None]), ent=Fg, minimum=True)
    C["CostBand"] = cfg(W, scale=default_scale, sig=(S & E[:, None]), ent=Fg, costband=True)
    C["Liquidity"] = cfg(W, scale=default_scale, sig=(S & E[:, None]), ent=Fg, liquid=True)
    C["Ensemble"] = cfg(0.5 * W + 0.05, scale=0.75 + 0.25 * H.astype(float), sig=(S & E[:, None]), ent=Fg, band=0.01)

    # ---- macro filters
    macro = {}
    macro["Dom"] = (-X.dom.diff(20)).to_numpy()
    for lag in (120, 180):
        y = X.bis.dropna().diff()
        C["BIS" + str(lag)] = cfg(W, scale=default_scale, sig=(S & (~(_asof_si(y, si, lag, 210) <= 0))[:, None]))
    for k in ("total", "stable", "GSPC", "world", "DX-Y.NYB", "TNX"):
        y = X[k].dropna()
        macro[k] = (y.diff(20) * (-1 if k in ("TNX", "DX-Y.NYB") else 1))
    macro["sopr"] = X.sopr.rolling(7).mean() - 1
    macro["fund"] = 0.0003 - X.fund.rolling(7).mean()
    macro["PairCap"] = (X.eth / X.btc).diff(20)
    wk = pd.read_csv(CLOSURE / "external/weekly.csv", parse_dates=["date"]).set_index("date")["oi"].dropna()
    macro["OI"] = wk.diff(4)
    for coin in ["BTC", "ETH"]:
        j = json.loads((RESEARCH.parent / f"market-data-v42/{coin}_mvrv_verified.json").read_text())
        mv = pd.Series(j["values"])
        mv.index = pd.to_datetime(mv.index)
        macro[coin + "MVRV"] = mv.sort_index().astype(float) - 1
    for k, y in macro.items():
        if isinstance(y, pd.Series):
            y = y
        else:
            y = pd.Series(y, index=X.index)
        for lag in [2, 4]:
            g = ~(_asof_si(y, si, lag) <= 0)
            C[k + str(lag)] = cfg(W, scale=default_scale, sig=(S & g[:, None]))
    return C


def H_series(F):
    return pd.Series(F["H"][:, 0], index=F["si"])
