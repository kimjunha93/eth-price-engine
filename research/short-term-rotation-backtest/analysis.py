"""Validation utilities for shortlisted variants:
  - exact replay of an axis-1 variant (same code path as the grid) with daily MTM equity
  - exact daily-MTM MDD
  - EW-basket benchmark excess over each trade's holding window
  - circular block bootstrap of daily returns (5-day blocks, 5,000 reps)
  - axis-2 daily equity bootstrap from saved curves
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy import stats

from common import (load_all, build_regimes, SYMBOLS, TP_SL, TS, HMAX, FEE_MKT, FEE_LMT)
import axis1_run as A1


# ------------------------------------------------------------------ axis 1 replay
def _ok48(data):
    N = len(data["BTC"]["valid"])
    L = N - HMAX
    out = {}
    for s in SYMBOLS:
        v = data[s]["valid"].astype(np.int64)
        cs = np.concatenate([[0], np.cumsum(v)])
        ok = np.zeros(N, bool)
        ok[:L] = (cs[HMAX + 1:N + 1] - cs[1:L + 1] == HMAX)
        out[s] = ok
    return out


class Axis1Replay:
    def __init__(self):
        self.grid, self.idx, self.data = load_all()
        self.reg = build_regimes(self.data, self.grid)
        self.ok48 = _ok48(self.data)
        self.trigs = {t["name"]: t for t in A1.build_triggers()}
        self.regimes = {"all": None, "btc_sma200": self.reg["above200"], "v7_cash": self.reg["v7_cash"],
                        "btc24>-3%": self.reg["btc24_ok"]}
        self.N = len(self.grid)
        self.B = {k: int((pd.Timestamp(ts, tz="UTC") - self.idx[0]) / pd.Timedelta(hours=1))
                  for k, ts in (("2020", "2020-01-01 00:00"), ("2023", "2023-01-01 00:00"),
                                ("2024", "2024-01-01 00:00"), ("end", "2026-12-24 00:00"))}
        # EW basket price path (hourly close_ff normalized) for benchmark over holding window
        n = len(self.idx)
        self.ew_open = np.zeros((n, len(SYMBOLS)))
        self.ew_close = np.zeros((n, len(SYMBOLS)))
        self.coin_valid = np.zeros((n, len(SYMBOLS)), bool)
        for j, s in enumerate(SYMBOLS):
            self.ew_open[:, j] = self.data[s]["open"]
            self.ew_close[:, j] = self.data[s]["close_ff"]
            self.coin_valid[:, j] = self.data[s]["valid"]

    def replay(self, trigger, regime, P, tp, sl, T, fee=FEE_MKT):
        trig = self.trigs[trigger]
        rmask = self.regimes[regime]
        c9 = fee
        sym_parts, t_parts = [], []
        ret_parts, exit_parts = [], []
        pi = [k for k, (a, b) in enumerate(TP_SL) if abs(a - tp) < 1e-9 and abs(b - sl) < 1e-9][0]
        for si, s in enumerate(SYMBOLS):
            f = self.data[s]
            m = A1.trigger_mask(f, trig["atoms"]) & self.ok48[s]
            t_ev = np.flatnonzero(m).astype(np.int64)
            if len(t_ev) == 0:
                continue
            eo = A1.exit_outcomes(f, t_ev)
            rg, xh = eo[(pi, T)]
            sym_parts.append(np.full(len(t_ev), si, np.int16))
            t_parts.append(t_ev); ret_parts.append(rg); exit_parts.append(xh)
        t_all = np.concatenate(t_parts); sym_all = np.concatenate(sym_parts)
        rg_all = np.concatenate(ret_parts); xh_all = np.concatenate(exit_parts)
        order = np.lexsort((sym_all, t_all))
        t_all = t_all[order]; sym_all = sym_all[order]; rg_all = rg_all[order]; xh_all = xh_all[order]
        if rmask is not None:
            keep = np.flatnonzero(rmask[t_all])
            t_all = t_all[keep]; sym_all = sym_all[keep]; rg_all = rg_all[keep]; xh_all = xh_all[keep]
        ret_net = (1.0 + rg_all) * (1.0 - c9) / (1.0 + c9) - 1.0
        sim = A1.simulate(t_all, sym_all, xh_all, ret_net, P)
        return sim

    def trade_details(self, sim, tp, sl, T):
        """Attach symbol, entry price, exit price and entry/exit hour info to accepted trades."""
        t = pd.DataFrame({
            "sym": [SYMBOLS[i] for i in sim["sym"]],
            "entry": sim["entry"], "exit": sim["exit"], "alloc": sim["alloc"], "ret": sim["ret"],
        })
        return t

    def ew_benchmark_per_trade(self, sim):
        """Equal-weight Top-10 basket return over the same holding window (open of entry bar ->
        close of exit-1 bar), averaged across coins with valid data in the window."""
        if sim["n"] == 0:
            return np.zeros(0)
        en, ex, sy = sim["entry"], sim["exit"], sim["sym"]
        n = sim["n"]
        out = np.empty(n)
        # loop over trades; vector over coins (10)
        for k in range(n):
            e = en[k]; x = ex[k]           # entry bar index; exit bar index = x-1
            op = self.ew_open[e]
            cl = self.ew_close[x - 1]
            valid = np.isfinite(op) & (op > 0) & np.isfinite(cl)
            # not all coins' bars are valid across the window; require current coin window valid
            r = cl[valid] / op[valid] - 1.0
            out[k] = r.mean() if len(r) else np.nan
        return out

    def daily_equity(self, sim, c=FEE_MKT):
        """Daily UTC close mark-to-market equity of the continuous run (full history)."""
        if sim["n"] == 0:
            return None
        ex, en, al, r, sy = sim["exit"], sim["entry"], sim["alloc"], sim["ret"], sim["sym"]
        order = np.argsort(ex, kind="stable")
        ex_s, en_s, al_s, r_s, sy_s = ex[order], en[order], al[order], r[order], sy[order]
        # day boundaries: UTC day end hour index
        day0 = self.idx[0].normalize()
        ndays = (pd.Timestamp("2026-12-24", tz="UTC") - day0).days
        day_bounds = np.array([int((day0 + pd.Timedelta(days=d) - self.idx[0]) / pd.Timedelta(hours=1))
                               for d in range(ndays + 1)])
        eq = np.full(ndays, np.nan)
        ptr = 0
        realized = 0.0
        active = []   # indices into sorted arrays, trades open at current boundary
        en_order = np.argsort(en_s, kind="stable")
        add_ptr = 0
        n = len(ex_s)
        for di, B in enumerate(day_bounds[1:]):
            while ptr < n and ex_s[ptr] <= B:
                realized += al_s[ptr] * r_s[ptr]
                ptr += 1
            while add_ptr < n and en_s[en_order[add_ptr]] < B:
                k = en_order[add_ptr]
                if ex_s[k] > B:
                    active.append(k)
                add_ptr += 1
            active = [k for k in active if ex_s[k] > B]
            mtm = 0.0
            for k in active:
                s = SYMBOLS[sy_s[k]]
                e = en_s[k]
                p0_eff = self.data[s]["open"][e] * (1.0 + c)
                p_now = self.data[s]["close_ff"][B - 1]
                mtm += al_s[k] * (p_now / p0_eff - 1.0)
            eq[di] = 1.0 + realized + mtm
        idx = pd.date_range(day0 + pd.Timedelta(days=1), periods=ndays, freq="D", tz="UTC")
        return pd.Series(eq, index=idx)

    def boundary_stats(self, sim, eq_daily):
        """Return core metrics recomputed from the daily MTM curve."""
        def _ts(x):
            x = pd.Timestamp(x)
            return x.tz_localize("UTC") if x.tzinfo is None else x.tz_convert("UTC")
        def at(ts):  # last close <= ts
            return float(eq_daily.loc[:_ts(ts)].iloc[-1])
        e20 = at("2020-01-01"); e23 = at("2023-01-01"); e24 = at("2024-01-01"); eend = float(eq_daily.iloc[-1])
        def yrs(a, b):
            return (_ts(b) - _ts(a)).days / 365.25
        out = dict(e20=e20, e23=e23, e24=e24, eend=eend,
                   cagr_full=eend ** (1 / yrs(eq_daily.index[0], "2026-12-24")) - 1,
                   cagr_main=(eend / e20) ** (1 / yrs("2020-01-01", "2026-12-24")) - 1,
                   cagr_h1=(e23 / e20) ** (1 / yrs("2020-01-01", "2023-01-01")) - 1,
                   cagr_h2=(eend / e23) ** (1 / yrs("2023-01-01", "2026-12-24")) - 1,
                   cagr_etf=(eend / e24) ** (1 / yrs("2024-01-01", "2026-12-24")) - 1,
                   mdd=float((1 - eq_daily / eq_daily.cummax()).max()))
        return out


# ------------------------------------------------------------------ bootstrap
def block_bootstrap_cagr(eq_daily: pd.Series, block=5, B=5000, seed=42):
    """Circular block bootstrap of daily simple returns. Returns dict with p(CAGR<=0), CI, obs CAGR."""
    r = eq_daily.pct_change().fillna(0.0).to_numpy()
    r = np.clip(r, -0.999, None)
    T = len(r)
    log1p = np.log1p(r)
    obs_cagr = float(np.exp(log1p.sum() * 365.25 / T) - 1.0)
    rng = np.random.default_rng(seed)
    nblocks = int(np.ceil(T / block))
    starts = rng.integers(0, T, size=(B, nblocks))
    offs = np.arange(block)
    idx = (starts[:, :, None] + offs[None, None, :]) % T
    idx = idx.reshape(B, -1)[:, :T]
    totals = log1p[idx].sum(axis=1)
    cagrs = np.exp(totals * 365.25 / T) - 1.0
    return dict(obs_cagr=obs_cagr, p_le0=float(np.mean(cagrs <= 0)),
                ci_lo=float(np.percentile(cagrs, 2.5)), ci_hi=float(np.percentile(cagrs, 97.5)),
                median=float(np.median(cagrs)), block=block, B=B)


def cluster_day_test(entry_hour: np.ndarray, x: np.ndarray, grid0_ms: int):
    """One-sided cluster t-test (daily entry clusters) of mean(x) > 0."""
    day = (grid0_ms + entry_hour.astype(np.int64) * 3_600_000) // 86_400_000
    df = pd.DataFrame({"d": day, "x": x})
    daily = df.groupby("d")["x"].mean().to_numpy()
    n = len(daily)
    if n < 3 or daily.std(ddof=1) == 0:
        return np.nan, np.nan, n
    t = daily.mean() / (daily.std(ddof=1) / np.sqrt(n))
    return float(t), float(stats.t.sf(t, df=n - 1)), n
