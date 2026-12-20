# -*- coding: utf-8 -*-
"""Independent cross-check engine for research/closure (Pickle, 2026-12-20).

Written from the written rule specification (PLAN.md, FREEZE_2027.md, README.md,
COVERAGE.md) and raw input snapshots only.  It does NOT import any ChatGPT closure
module: engine.py / sim.py / study.py / verify.py are never imported here.

Conventions (identical to the frozen specification):
  bar b = KST [b 00:00, b+1 00:00); close_b confirmed at b+1 00:00;
  signal on bar b (from data up to b) is executed at open of b+1.
  In this file arrays cover si = [START-3d .. END] (1543 rows, index k=0..1542);
  the study window is idx = si[3:] (1540 rows, 2022-10-01..2026-12-18).
  In the simulation day index is d = i+3 (position in si) and signal row j = d-1-delay.
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent          # research/closure-pickle
RESEARCH = HERE.parent                          # research
CLOSURE = RESEARCH / "closure"
COINS = ["BTC", "ETH", "XRP", "SOL", "DOGE", "ADA", "AVAX", "LINK", "TRX", "BCH"]
START = pd.Timestamp("2022-10-01")
END = pd.Timestamp("2026-12-18")
YEAR_DAYS = 365.25
FEE = 0.0004                                    # 4bp each side


def load_hashes(path=None):
    path = path or (CLOSURE / "inputs.json")
    return json.loads(Path(path).read_text())


def sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def verify_input_hashes() -> pd.DataFrame:
    """Recompute SHA-256 of every input listed in research/closure/inputs.json."""
    hs = load_hashes()
    rows = []
    for rel, want in hs.items():
        p = (CLOSURE / rel).resolve()
        got = sha256_file(p)
        rows.append(dict(file=rel, want=want, got=got, ok=(got == want), bytes=p.stat().st_size))
    return pd.DataFrame(rows)


# --------------------------------------------------------------------------- data
def load_venue(venue: str = "bithumb"):
    """Return wide frames (si grid) open/close/high/low/value_quote/volume + full-history frames."""
    raw = pd.read_csv(RESEARCH / "v7-deep-audit/data" / f"{venue}_daily.csv",
                      usecols=["coin", "date", "open", "high", "low", "close", "volume", "value_quote"])
    raw["date"] = pd.to_datetime(raw["date"])
    assert not raw.duplicated(["date", "coin"]).any(), "duplicate (date,coin)"
    piv = {}
    for col in ["open", "high", "low", "close", "volume", "value_quote"]:
        w = raw.pivot(index="date", columns="coin", values=col)
        piv[col] = w.reindex(columns=COINS).sort_index().loc[:END]
    si = pd.date_range(START - pd.Timedelta(days=3), END)
    idx = si[3:]
    out = {k: v.reindex(si) for k, v in piv.items()}
    out["full"] = piv
    out["si"] = si
    out["idx"] = idx
    return out


def _wilder_ewma_signed_diff(x: np.ndarray) -> np.ndarray:
    """Wilder-smoothed signed price change with seed = mean of first 14 changes.

    x: close prices of one coin over its full quoted history (no NaNs after start).
    Equivalent to Wilder average gain minus Wilder average loss (RSI > 50 test).
    """
    v = x[~np.isnan(x)]
    d = np.diff(v)
    pos = np.flatnonzero(~np.isnan(x))
    res = np.full(len(x), np.nan)
    if len(d) < 14:
        return res
    out = np.full(len(d), np.nan)
    out[13] = d[:14].mean()
    a = out[13]
    for k in range(14, len(d)):
        a = a + (1.0 / 14.0) * (d[k] - a)          # ewm alpha=1/14, adjust=False recursion
        out[k] = a
    res[pos[1:]] = out
    return res


def _wilder_rsi14(x: np.ndarray) -> np.ndarray:
    """Classic Wilder RSI14, seed = simple mean of first 14 changes."""
    v = x[~np.isnan(x)]
    d = np.diff(v)
    pos = np.flatnonzero(~np.isnan(x))
    res = np.full(len(x), np.nan)
    if len(d) < 14:
        return res
    g = np.maximum(d, 0.0)
    l = np.maximum(-d, 0.0)
    ag = g[:14].mean()
    al = l[:14].mean()
    rsi = np.full(len(d), np.nan)
    rsi[13] = 100.0 if al == 0 else 100.0 - 100.0 / (1.0 + ag / al)
    for k in range(14, len(d)):
        ag = (ag * 13 + g[k]) / 14.0
        al = (al * 13 + l[k]) / 14.0
        rsi[k] = 100.0 if al == 0 else 100.0 - 100.0 / (1.0 + ag / al)
    res[pos[1:]] = rsi
    return res


def build_features(venue: str = "bithumb", cutoff: pd.Timestamp | None = None,
                   etf_lag: int = 2, fng_lag: int = 1):
    """Features on the si grid.  `cutoff` lets us truncate inputs for look-ahead tests."""
    d = load_venue(venue)
    full_close = d["full"]["close"]
    if cutoff is not None:
        full_close = full_close.loc[:cutoff]
    dates = full_close.index
    n = len(dates)
    schar = full_close.to_numpy(float)

    S = np.zeros_like(schar, dtype=bool)
    sma_ok = np.zeros_like(schar, dtype=bool)
    ew_ok = np.zeros_like(schar, dtype=bool)
    rsi_ok = np.zeros_like(schar, dtype=bool)
    risk = np.zeros_like(schar, dtype=float)      # floor(0.15, sqrt(365*mean(min(logret,0)^2,20)))
    logc = np.log(schar)
    for k in range(schar.shape[1]):
        x = schar[:, k]
        s20 = pd.Series(x).rolling(20).mean().to_numpy()
        ew = _wilder_ewma_signed_diff(x)          # Wilder-signed-diff > 0 == Wilder RSI14 > 50
        rsi = _wilder_rsi14(x)
        with np.errstate(invalid="ignore"):
            sma_ok[:, k] = x > s20
            ew_ok[:, k] = ew > 0.0
            rsi_ok[:, k] = rsi > 50.0
        S[:, k] = sma_ok[:, k] & ew_ok[:, k]
        lr = np.full(n, np.nan)
        lr[1:] = np.diff(logc[:, k])
        neg2 = pd.Series(np.where(lr < 0, lr, np.where(np.isnan(lr), np.nan, 0.0)) ** 2).rolling(20).mean().to_numpy()
        with np.errstate(invalid="ignore"):
            rr = np.sqrt(365.0 * neg2)
        risk[:, k] = np.maximum(0.15, rr)

    inv = np.where(np.isfinite(risk) & (risk > 0), 1.0 / risk, np.nan)
    with np.errstate(invalid="ignore"):
        W = inv / np.nansum(inv, axis=1, keepdims=True)
    W = np.nan_to_num(W, nan=0.0)

    c = full_close
    btc = c["BTC"]
    sma200 = btc.rolling(200).mean()
    sma50 = btc.rolling(50).mean()
    A = (btc >= sma200).to_numpy()
    A[np.isnan(sma200.to_numpy())] = False
    Hh = (btc > sma50).to_numpy() & A
    Hh[np.isnan(sma50.to_numpy())] = False

    # ---- external gates on the si grid (as-of, strict lag, tolerance 10 calendar days)
    etf_e = pd.read_csv(RESEARCH / "final-synthesis/data/etf_flows_eth.csv", parse_dates=["date"]).set_index("date").sort_index()["total_net_flow_musd"]
    etf_b = pd.read_csv(RESEARCH / "final-synthesis/data/etf_flows_btc.csv", parse_dates=["date"]).set_index("date").sort_index()["total_net_flow_musd"]
    fng = pd.read_csv(RESEARCH / "final-synthesis/data/fng_daily.csv", parse_dates=["date"]).set_index("date").sort_index()["value"]

    def asof(series: pd.Series, lag_days: int, tol_days: int = 10) -> pd.Series:
        if cutoff is not None:
            series = series.loc[:cutoff]
        tgt = d["si"] - pd.Timedelta(days=lag_days)
        s = series.dropna()
        if len(s) == 0:
            return pd.Series(np.full(len(tgt), np.nan), index=d["si"])
        # last observation with date <= target and target - date <= tol
        pos = s.index.searchsorted(tgt, side="right") - 1
        vals = np.full(len(tgt), np.nan)
        ok = pos >= 0
        u = np.where(ok, pos, 0)
        dt = np.where(ok, (tgt - s.index[u]).days, 10 ** 6)
        good = ok & (dt <= tol_days)
        vals[good] = s.to_numpy()[u[good]]
        return pd.Series(vals, index=d["si"])

    etf25 = etf_e.rolling(25).sum()
    etf25_b = etf_b.rolling(25).sum()
    e25 = asof(etf25, etf_lag)
    b25 = asof(etf25_b, etf_lag)
    fg = asof(fng, fng_lag)
    E = ~(e25 <= 0)                                # NaN or >0 passes (ETF exit gate)
    B = ~(b25 <= 0)                                # BTC ETF gate
    F = ~(fg <= 15)                                # FNG entry gate

    si = d["si"]
    out = dict(
        venue=venue, si=si, idx=d["idx"],
        o=d["open"].to_numpy(float), c=d["close"].to_numpy(float),
        h=d["high"].to_numpy(float), l=d["low"].to_numpy(float),
        vol=d["value_quote"].to_numpy(float), volume=d["volume"].to_numpy(float),
        full_open=(d["full"]["open"] if cutoff is None else d["full"]["open"].loc[:cutoff]),
        full_high=(d["full"]["high"] if cutoff is None else d["full"]["high"].loc[:cutoff]),
        full_low=(d["full"]["low"] if cutoff is None else d["full"]["low"].loc[:cutoff]),
        full_val=(d["full"]["value_quote"] if cutoff is None else d["full"]["value_quote"].loc[:cutoff]),
        full_vol=(d["full"]["volume"] if cutoff is None else d["full"]["volume"].loc[:cutoff]),
        S_full=S, W_full=W, A_full=A, H_full=Hh, rsi_ok=rsi_ok, ew_ok=ew_ok, sma_ok=sma_ok,
        E_full=E.to_numpy(bool), B_full=B.to_numpy(bool), F_full=F.to_numpy(bool),
        e25=e25.to_numpy(float), fg=fg.to_numpy(float),
        fullclose=full_close, si_len=len(si),
    )
    # slice feature arrays from full-history dates onto si grid
    def on_si(arr, is_series=False):
        if is_series:
            return arr.reindex(si).to_numpy()
        f = pd.DataFrame(arr, index=dates)
        return f.reindex(si).to_numpy()

    for name in ["S", "W", "A", "H"]:
        src = {"S": S, "W": W, "A": A[:, None] * np.ones((1, 10), bool), "H": Hh[:, None] * np.ones((1, 10), bool)}[name]
        out[name] = on_si(src)
    out["E"] = np.broadcast_to(E.to_numpy(bool)[:, None], (len(si), 10)).copy()
    out["B"] = np.broadcast_to(B.to_numpy(bool)[:, None], (len(si), 10)).copy()
    out["F"] = np.broadcast_to(F.to_numpy(bool)[:, None], (len(si), 10)).copy()
    return out


# ------------------------------------------------------------------- simulation
def simulate(F: dict, configs: dict, bp: float = 9.0, delay: int = 0,
             mode: str = "prop", need_pn: bool = False, need_orders: bool = False):
    """Generic long-only daily simulator on the si grid.

    configs[name] = dict(w=array(si,10), sig=array(si,10,bool), ent=array(si,10,bool), opts...)
      sig  : exit/hold permission (S & E for gated models)
      ent  : entry permission (F for gated models; True otherwise)
      opts : slot, hold, winner, defense, dd, restore, liquid, minimum, costband,
             cap (default 1.5), band (default 0), freq (default 1)
    mode 'prop'  : target-sum > 1 normalized for non-slot; insufficient cash -> proportional buys
    mode 'order' : legacy ordering BTC->... sequential allocation (old=True in the reference)
    """
    o, c = F["o"], F["c"]
    T = len(F["idx"])
    names = list(configs)
    M = len(names)
    B = 1.0004 * (1.0 + (bp - 4.0) * 0.0001)
    L = 0.9996 * (1.0 - (bp - 4.0) * 0.0001)
    curve = np.ones((T, M))
    ex = np.zeros((T, M))
    over = np.zeros((T, M))
    buys = np.zeros((T, M, 10))
    sells = np.zeros((T, M, 10))
    pn = np.zeros((T, M, 10)) if need_pn else None
    q = np.zeros((M, 10))
    cash = np.ones((M, 1))
    peak = np.ones((M, 1))
    prev = np.ones((M, 1))

    def mk(opt, default):
        return np.array([float(configs[n].get(opt, default)) for n in names])[:, None]

    slot = mk("slot", 0)
    hold = mk("hold", 0)
    winner = mk("winner", 0).astype(bool)
    defend = mk("defense", 0).astype(bool)
    dd_on = mk("dd", 0).astype(bool)
    restore = mk("restore", 0).astype(bool)
    liquid = mk("liquid", 0).astype(bool)
    minimum = mk("minimum", 0).astype(bool)
    costband = mk("costband", 0).astype(bool)
    cap = mk("cap", 1.5)
    band = mk("band", 0.0)
    freq = mk("freq", 1)

    w = np.stack([configs[n]["w"] for n in names], axis=1)     # (si, M, 10)
    s_ = np.stack([configs[n]["sig"] for n in names], axis=1).astype(bool)
    f_ = np.stack([configs[n]["ent"] for n in names], axis=1).astype(bool)
    H = F["H"]
    for i in range(T):
        day = i + 3
        j = day - 1 - delay
        if j < 0:
            curve[i] = 1.0
            continue
        held = q * o[day]                        # (M,10)
        v = cash + held.sum(1, keepdims=True)
        p = held / v
        sig = s_[j] & (f_[j] | (q > 0))
        defense = defend & (~H[j])[None, :]
        risk = dd_on & ((prev / peak) < 0.9) & ~(restore & H[j][None, :])
        t = w[j] * sig * np.where(defense, 0.75, 1.0) * np.where(risk, 0.5, 1.0)
        t = np.where(winner & ~defense, np.minimum(cap * t, np.maximum(t, p)), t)
        keep = (np.abs(t - p) < np.where(costband, 2.0 * bp / 1e4 * 5.0, band)) & ~defense
        keep = keep | (freq < 0) | ((i % np.maximum(freq, 1)) != 0)
        t = np.where(keep & sig & (q > 0), p, t)
        t = np.where((hold > 0) & (i > 0), p, t)
        t = np.where((slot > 0) & (q > 0) & sig, p, t)
        over[i] = t.sum(1)
        if mode != "order":
            t = np.where(slot > 0, t, t / np.maximum(1.0, t.sum(1, keepdims=True)))
        sale = np.maximum(held - v * t, 0.0)
        sale = np.where((slot > 0) & sig, 0.0, sale)
        buy = np.maximum(v * t - held, 0.0)
        bud = v - sale.sum(1, keepdims=True) * (1.0 - L)
        buy = np.where(slot > 0, np.where((q == 0) & sig, t * bud / B, 0.0), buy)
        if liquid.any():
            lim = F["vol"][j][None, :] * 0.001 / 1e7
            sale = np.where(liquid > 0, np.minimum(sale, lim), sale)
            buy = np.where(liquid > 0, np.minimum(buy, lim), buy)
        sale = np.where((minimum > 0) & (sale < 0.0005), 0.0, sale)
        buy = np.where((minimum > 0) & (buy < 0.0005), 0.0, buy)
        sale = np.where(sale < 1e-14, 0.0, sale)
        buy = np.where(buy < 1e-14, 0.0, buy)
        cash = cash + sale.sum(1, keepdims=True) * L
        if mode == "order":
            cap_cash = np.maximum(0.0, cash / B)
            cum = np.cumsum(buy, axis=1)
            buy = np.minimum(buy, np.maximum(0.0, cap_cash - cum + buy))
        else:
            tot = buy.sum(1, keepdims=True)
            scale = np.minimum(1.0, np.maximum(cash, 0.0) / B / np.maximum(tot, 1e-30))
            buy = buy * scale
        cash = cash - buy.sum(1, keepdims=True) * B
        q = (held - sale + buy) / o[day]
        endv = q * c[day]
        nav = cash + endv.sum(1, keepdims=True)
        if need_pn:
            pn[i] = (endv - held * c[day - 1] / o[day] + sale * L - buy * B) / prev
        curve[i] = nav.ravel()
        ex[i] = (endv.sum(1, keepdims=True) / nav).ravel()
        if need_orders:
            buys[i] = buy
            sells[i] = sale
        peak = np.maximum(peak, nav)
        prev = nav
        assert cash.min() > -1e-10 and q.min() >= 0 and nav.min() > 0
    r = curve / np.vstack([np.ones(M), curve[:-1]]) - 1.0
    if need_pn:
        assert np.abs(pn.sum(2) - r).max() < 1e-9
    out = dict(r=r, curve=curve, ex=ex, over=over)
    if need_orders:
        out["buy"] = buys
        out["sell"] = sells
    if need_pn:
        out["pn"] = pn
    return out


# ----------------------------------------------------------- metrics and score
def growth(r):
    return np.expm1(np.log1p(r).mean(0) * YEAR_DAYS)


def sharpe(r):
    return np.sqrt(365.0) * r.mean(0) / r.std(0, ddof=1).clip(1e-15)


def metrics(r, names=None):
    r = np.atleast_2d(r)
    if r.shape[0] == 1 and r.ndim == 1:
        r = r[:, None]
    T = len(r)
    nav = np.vstack([np.ones(r.shape[1]), (1.0 + r).cumprod(0)])
    dd = nav / np.maximum.accumulate(nav, axis=0) - 1.0
    D = -dd.min(0)
    G = growth(r)
    S = sharpe(r)
    cal = G / np.clip(D, 1e-15, None)
    i = np.arange(T + 1)[:, None]
    since = i - np.maximum.accumulate(i * (dd >= -1e-12), axis=0)
    res = pd.DataFrame(dict(G=G, D=D, S=S, Calmar=cal, duration=since.max(0), ongoing=since[-1],
                            total=nav[-1] - 1.0,
                            Sortino=r.mean(0) * np.sqrt(365) / np.sqrt((np.clip(r, None, 0) ** 2).mean(0)).clip(1e-15),
                            worst=r.min(0)), index=names)
    return res


def score_table(m: pd.DataFrame) -> pd.DataFrame:
    """Score from PLAN.md '신규 공통 채점' item 1..10."""
    clip = lambda v: np.clip(np.nan_to_num(v, nan=0.0, posinf=0.0, neginf=0.0), 0.0, 1.0)
    x = m
    pts = pd.DataFrame(index=x.index)
    pts["growth"] = 20 * clip(x.G / 0.60)
    pts["dd"] = np.where(x.D > 0, 20 * clip(0.20 / x.D.replace(0, np.nan)), np.where(x.G > 0, 20.0, 0.0))
    pts["sharpe"] = 15 * clip(x.S / 1.8)
    pts["calmar"] = 10 * clip(x.Calmar / 3.0)
    pts["recent"] = 10 * clip(x.recent / 0.25)
    pts["recovery"] = 5 * clip(300.0 / x.duration.clip(lower=1))
    pts["retention"] = 5 * clip(x.R / 0.95)
    cost = np.zeros(len(x))
    for k in ["g25", "g50", "delay"]:
        ratio = np.where(x.G > 0, x[k] / x.G.replace(0, np.nan), np.nan)
        cost = cost + clip(ratio)
    pts["cost"] = 5.0 / 3.0 * cost
    pts["stats"] = 2 * (x.loG > 0).astype(float) + 3 * (x.p_V7_20 < 0.05).astype(float)
    pts["replay"] = 2 * (x.err < 1e-8).astype(float)
    pts["forward"] = 0.0
    pts["score"] = pts.sum(axis=1)
    pts["noCalmar"] = pts.score - pts.calmar
    return pts


# ---------------------------------------------------------------- re-use of helpers
def read_models():
    return pd.read_csv(CLOSURE / "results/models.csv", index_col=0)


def curves():
    return pd.read_csv(CLOSURE / "results/curve.csv", index_col=0, parse_dates=True)


def returns_from_curve(cur):
    a = cur.to_numpy(float)
    return np.vstack([a[:1] / 1e7 - 1.0, a[1:] / a[:-1] - 1.0])


def episodes():
    return pd.read_csv(CLOSURE / "results/episodes.csv", index_col=0)
