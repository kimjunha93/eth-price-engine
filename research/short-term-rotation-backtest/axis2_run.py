"""Axis 2: Top-10 cross-sectional rotation (momentum vs short-term mean reversion).

Daily UTC 00:00 bars built from the same 1h cache (2017-08~2026-12-23), evaluated
2020-01-01 .. 2026-12-23 (8 coins in early 2020; SOL 2020-08-11, AVAX 2020-09-22 join as listed).

Variants (288):
  rebalance period in {1,2,3} days, ALL phases (1 + 2 + 3 schedules = 6)
  lookback L in {1,2} days
  signal: momentum (top N) vs mean-reversion (worst N)
  N in {1,2,3}
  cash filter in {none, btc<SMA20d, all_neg, or(both)}
Signal at close of day t-1 -> rebalance at open of day t (no lookahead).
Cost: 9bp per side (market; 18bp round trip) primary; 4bp per side (8bp) sensitivity.
"""
from __future__ import annotations

import itertools
import time
import numpy as np
import pandas as pd
from scipy import stats

from common import (load_all, build_daily_utc, SYMBOLS, FEE_MKT, FEE_LMT, RES)

START = pd.Timestamp("2020-01-01", tz="UTC")
END = pd.Timestamp("2026-12-23", tz="UTC")      # last complete UTC daily bar
B_H1 = pd.Timestamp("2022-12-31", tz="UTC")
B_ETF = pd.Timestamp("2023-12-31", tz="UTC")


def build_daily_panel():
    grid, idx, data = load_all()
    days = pd.date_range(idx[0].normalize(), END, freq="D", tz="UTC")
    T = len(days)
    S = len(SYMBOLS)
    op = np.full((T, S), np.nan)
    cl = np.full((T, S), np.nan)
    comp = np.zeros((T, S), bool)
    for j, s in enumerate(SYMBOLS):
        d = build_daily_utc(data[s], grid).reindex(days)
        op[:, j] = d["open"].to_numpy(float)
        cl[:, j] = d["close"].to_numpy(float)
        # a day is usable if at least 12 of its 24 hourly bars exist (Binance maintenance hours
        # leave ~15 days with 20-23 bars; the daily close is the last available bar close).
        comp[:, j] = (d["n"].fillna(0).to_numpy(float) >= 12) & np.isfinite(d["close"].to_numpy(float))
    op_ff = pd.DataFrame(op).ffill().to_numpy(float)
    cl_ff = pd.DataFrame(cl).ffill().to_numpy(float)
    return days, op, cl, comp, op_ff, cl_ff


def sma20_btc(days, cl, comp):
    i = SYMBOLS.index("BTC")
    x = cl[:, i]
    s = pd.Series(x).rolling(20, min_periods=20).mean().to_numpy()
    return s


def rotation_run(panel, period, phase, L, direction, N, filt, fee):
    days, op, cl, comp, op_ff, cl_ff, btc_sma20 = panel
    d0 = int(np.flatnonzero(days == START)[0])
    dend = int(np.flatnonzero(days == END)[0])
    T, S = cl.shape
    btc_j = SYMBOLS.index("BTC")
    # lookback return & universe availability
    retL = np.full((T, S), np.nan)
    retL[L:] = cl_ff[L:] / cl_ff[:-L] - 1.0
    avail = np.zeros((T, S), bool)
    avail[L:] = comp[L:] & comp[:-L] & np.isfinite(op[L:])
    # allocation state
    shares = np.zeros(S)
    cash = 1.0
    eq_daily = np.full(T, np.nan)
    prev_after = 1.0
    prev_d = None
    prev_univ = None
    rets, benches, turns, legs = [], [], [], []
    # initial mark: cash = 1 until first rebalance
    for d in range(d0, dend + 1):
        eq_daily[d] = cash + np.sum(shares * np.nan_to_num(cl_ff[d], nan=0.0))
        # rebalance at open of day d (signal from d-1), first possible at d0+1
        if d > d0 and (d - d0) % period == phase and d - 1 >= L + 1:
            opens = op_ff[d]
            opens_z = np.nan_to_num(opens, nan=0.0)
            eq_open = cash + np.sum(shares * opens_z)
            w_drift = shares * opens_z / eq_open if eq_open > 0 else np.zeros(S)
            sd = d - 1
            univ = avail[sd].copy()
            w_new = np.zeros(S)
            in_cash = False
            if univ.sum() >= 1:
                # cash filter
                if filt in ("btc_sma20", "or"):
                    sm = btc_sma20[sd]
                    if not np.isfinite(sm) or cl[sd, btc_j] < sm:
                        in_cash = True
                if filt in ("all_neg", "or"):
                    if np.all(retL[sd, univ] < 0):
                        in_cash = True
                if not in_cash:
                    r = retL[sd].copy()
                    r[~univ] = np.nan
                    idxs = np.argsort(r)
                    idxs = idxs[np.isfinite(r[idxs])]
                    if direction == "mom":
                        sel = idxs[-N:][::-1] if len(idxs) >= N else idxs
                    else:  # rev: worst (most negative) N
                        sel = idxs[:N]
                    sel = sel[:N]
                    w_new[sel] = 1.0 / len(sel)
            turnover = float(np.sum(np.abs(w_new - w_drift)))
            n_legs = int(np.sum(np.abs(w_new - w_drift) > 1e-9))
            eq_after = eq_open * (1.0 - fee * turnover)
            ok_open = np.isfinite(opens) & (opens > 0)
            opens_safe = np.where(ok_open, opens, 1.0)
            shares = np.where(ok_open, eq_after * w_new / opens_safe, 0.0)
            cash = eq_after - float(np.sum(shares * opens_z))
            # per-rebalance return from previous rebalance (after cost) to this one (after cost)
            r_k = eq_after / prev_after - 1.0
            # benchmark: equal-weight universe open-to-open over the same window (no filter, no fee)
            if prev_d is not None:
                pu = prev_univ
                bm_k = float(np.mean(op_ff[d, pu] / op_ff[prev_d, pu] - 1.0))
                rets.append(r_k); benches.append(bm_k); turns.append(turnover); legs.append(n_legs)
            prev_after = eq_after
            prev_d = d
            prev_univ = univ
            if prev_after <= 0:  # bankrupt
                break
        eq_daily[d] = cash + np.sum(shares * np.nan_to_num(cl_ff[d], nan=0.0))
    # final liquidation at last close (pay exit fee on held notional)
    eq_end = eq_daily[dend] * (1.0 - fee)
    if prev_after > 0 and prev_d is not None:
        bm_last = float(np.mean(cl_ff[dend, prev_univ] / op_ff[prev_d, prev_univ] - 1.0))
        rets.append(eq_end / prev_after - 1.0); benches.append(bm_last)
        turns.append(1.0); legs.append(0)
    rets = np.asarray(rets); benches = np.asarray(benches)
    exc = rets - benches
    eq = pd.Series(eq_daily[d0:dend + 1].copy(), index=days[d0:dend + 1])
    eq.iloc[0] = 1.0
    eq = eq.ffill()
    years = (pd.Timestamp("2026-12-24", tz="UTC") - START).days / 365.25
    def cg(a, b):
        return (b / a) ** (1.0 / years) - 1.0 if a > 0 and b > 0 else np.nan
    h1_end = eq.loc[:B_H1].iloc[-1]
    etf_start = eq.loc[:B_ETF].iloc[-1]
    y_h1 = (B_H1 + pd.Timedelta(days=1) - START).days / 365.25
    y_h2 = (pd.Timestamp("2026-12-24", tz="UTC") - (B_H1 + pd.Timedelta(days=1))).days / 365.25
    y_etf = (pd.Timestamp("2026-12-24", tz="UTC") - (B_ETF + pd.Timedelta(days=1))).days / 365.25
    def cg2(mult, y):
        return mult ** (1.0 / y) - 1.0 if mult > 0 else np.nan
    dr = eq.pct_change().dropna()
    sharpe = float(dr.mean() / dr.std(ddof=1) * np.sqrt(365)) if dr.std() > 0 else np.nan
    peak = eq.cummax()
    mdd = float((1 - eq / peak).max())
    # tests
    def onesided_t(x):
        x = x[np.isfinite(x)]
        n = len(x)
        if n < 3 or x.std(ddof=1) == 0:
            return np.nan, np.nan
        t = x.mean() / (x.std(ddof=1) / np.sqrt(n))
        return float(t), float(stats.t.sf(t, df=n - 1))
    t_abs, p_abs = onesided_t(rets)
    t_xs, p_xs = onesided_t(exc)
    n_coin_trades = int(np.sum(legs))
    n_reb = len(rets)
    return dict(
        n_rebal=n_reb, days_per_trade=period,
        rebal_per_month=30.44 / period,
        chg_legs_per_month=n_coin_trades / (years * 12),
        avg_turnover=float(np.mean(turns)) if turns else np.nan,
        win=float(np.mean(rets > 0)), EV=float(np.mean(rets)), med=float(np.median(rets)),
        avg_win=float(rets[rets > 0].mean()) if (rets > 0).any() else np.nan,
        avg_loss=float(rets[rets < 0].mean()) if (rets < 0).any() else np.nan,
        EV_excess=float(np.mean(exc)),
        cagr_full=float(eq.iloc[-1] ** (1 / years) - 1.0),
        cagr_h1=float(cg2(h1_end, y_h1)), cagr_h2=float(cg2(eq.iloc[-1] / h1_end, y_h2)),
        cagr_etf=float(cg2(eq.iloc[-1] / etf_start, y_etf)),
        mdd=mdd, sharpe=sharpe,
        t_abs=t_abs, p_abs=p_abs, t_xs=t_xs, p_xs=p_xs,
        eq_daily=eq,
    )


def benchmark_bh(panel):
    """Equal-weight universe (daily rebalanced, close-to-close) and BTC buy&hold, same window, no fees.

    Close-to-close is used (not open-to-open) so the listing-day first open print
    (e.g. AVAX 2020-09-22 open 0.85) never enters the benchmark.
    """
    days, op, cl, comp, op_ff, cl_ff, btc_sma20 = panel
    d0 = int(np.flatnonzero(days == START)[0]); dend = int(np.flatnonzero(days == END)[0])
    T, S = cl.shape
    avail = comp & np.isfinite(cl_ff) & np.isfinite(cl)
    out = {}
    btc_only = np.zeros((T, S), bool)
    btc_only[:, SYMBOLS.index("BTC")] = True
    for name, sel in (("EW_universe", avail), ("BTC", btc_only & avail)):
        eq = np.ones(dend + 1)
        for d in range(d0 + 1, dend + 1):
            m = sel[d - 1] & sel[d]
            r = np.nanmean(cl_ff[d, m] / cl_ff[d - 1, m] - 1.0) if m.any() else 0.0
            eq[d] = eq[d - 1] * (1 + r)
        s = pd.Series(eq[d0:], index=days[d0:])
        years = (pd.Timestamp("2026-12-24", tz="UTC") - START).days / 365.25
        out[name] = dict(cagr=float(s.iloc[-1] ** (1 / years) - 1), mdd=float((1 - s / s.cummax()).max()),
                         h1=float((s.loc[:B_H1].iloc[-1]) ** (365.25 / (B_H1 + pd.Timedelta(days=1) - START).days) - 1),
                         h2=float((s.iloc[-1] / s.loc[:B_H1].iloc[-1]) ** (365.25 / (pd.Timestamp("2026-12-24", tz="UTC") - (B_H1 + pd.Timedelta(days=1))).days) - 1),
                         etf=float((s.iloc[-1] / s.loc[:B_ETF].iloc[-1]) ** (365.25 / (pd.Timestamp("2026-12-24", tz="UTC") - (B_ETF + pd.Timedelta(days=1))).days) - 1),
                         mult=float(s.iloc[-1]))
    return out


def main():
    t0 = time.time()
    days, op, cl, comp, op_ff, cl_ff = build_daily_panel()
    panel = (days, op, cl, comp, op_ff, cl_ff, sma20_btc(days, cl, comp))
    print("panel built", round(time.time() - t0, 1), "days", len(days))
    rows = []
    curves = {}
    combos = []
    for period in [1, 2, 3]:
        for phase in range(period):
            for L in [1, 2]:
                for direction in ["mom", "rev"]:
                    for N in [1, 2, 3]:
                        for filt in ["none", "btc_sma20", "all_neg", "or"]:
                            combos.append((period, phase, L, direction, N, filt))
    print("variants", len(combos))
    for fee_tag, fee in (("mkt", FEE_MKT), ("lmt", FEE_LMT)):
        for (period, phase, L, direction, N, filt) in combos:
            r = rotation_run(panel, period, phase, L, direction, N, filt, fee)
            r.pop("eq_daily") if fee_tag == "lmt" else None
            if fee_tag == "mkt":
                key = f"P{period}_ph{phase}_L{L}_{direction}_N{N}_{filt}"
                curves[key] = r["eq_daily"]
                r.pop("eq_daily")
            r.update(dict(period=period, phase=phase, L=L, direction=direction, N=N, filt=filt, fee=fee_tag))
            rows.append(r)
        print(fee_tag, "done", round(time.time() - t0, 1))
    df = pd.DataFrame(rows)
    df.to_csv(RES / "axis2_variants.csv", index=False)
    # save equity curves for a few key series (best mkt variants) later; store all curves compressed
    cv = pd.DataFrame(curves)
    cv.to_csv(RES / "axis2_curves.csv.gz", compression="gzip")
    bh = benchmark_bh(panel)
    pd.Series({k: v for k, v in bh.items()}).to_json(RES / "axis2_benchmarks.json")
    print("benches", bh)
    print("DONE", len(df), round(time.time() - t0, 1))


if __name__ == "__main__":
    main()
