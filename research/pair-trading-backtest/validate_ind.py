"""Stage 4b: individual-pair shortlist validation (pure-Python replay with trade lists).

For the top combos by avg_net / CAGR / t / etf / q, replay trades exactly, then:
  - fee scenarios (0.04% limit / 0.10% base / 0.20% full-notional 2x lev)
  - circular 5-day block bootstrap (5,000 reps) of daily returns
  - yearly returns, worst trade, duration stats, BTC correlation
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

OUT = Path("/workspace/research/pair-trading-backtest")
RES = OUT / "results"

TS = [72.0, 168.0, 336.0, 0.0]
TS_LAB = ["72h", "168h", "336h", "none"]
FILTERS = ["all", "corr30", "corr60", "adf30", "adf60"]
MODELS = ["ratio", "beta"]
WINDOWS = [72, 120, 240, 480, 720]


def replay_pair(d, p, s, fi, ez, xz, div, ploss, ts):
    """Exact replica of kernels.sim_single returning trade list. Returns dict of arrays."""
    pairs = d["pairs"]; ia, ib = pairs[p]
    N = int(d["N"]); start = int(d["eval_start"][p])
    z = d["z_all"][p, s].astype(np.float64)
    mask = d["masks"][p, fi]
    ok = d["valid"][ia] & d["valid"][ib]
    opA = d["opens"][ia]; opB = d["opens"][ib]; clA = d["closes"][ia]; clB = d["closes"][ib]
    Fp = d["Fpref"][p]
    i = start
    tr = []
    while i < N - 1:
        zi = z[i]
        if not np.isfinite(zi) or not mask[i] or not ok[i] or not ok[i + 1]:
            i += 1; continue
        if zi >= ez: dd = -1.0
        elif zi <= -ez: dd = 1.0
        else:
            i += 1; continue
        e = i + 1; ea = opA[e]; eb = opB[e]
        if not np.isfinite(ea) or not np.isfinite(eb) or ea <= 0 or eb <= 0:
            i += 1; continue
        h = e; x = -1
        while h < N:
            if ts > 0 and (h - e + 1) >= ts:
                x = h + 1; break
            if ok[h]:
                zh = z[h]; ex = False
                if np.isfinite(zh):
                    if dd > 0:
                        ex = (zh >= -xz) or (zh <= -div)
                    else:
                        ex = (zh <= xz) or (zh >= div)
                if not ex:
                    g = (0.5 * (clA[h] / ea - 1) + 0.5 * (1 - clB[h] / eb)) if dd > 0 else \
                        (0.5 * (1 - clA[h] / ea) + 0.5 * (clB[h] / eb - 1))
                    if g <= -ploss: ex = True
                if ex:
                    x = h + 1; break
            h += 1
        if x == -1 or x >= N:
            x = N - 1
            while x > e and not ok[x]: x -= 1
            pa, pb = clA[x], clB[x]; xh = min(x + 1, N); xe = x + 1
        else:
            while x < N and not ok[x]: x += 1
            if x >= N:
                x = N - 1
                while x > e and not ok[x]: x -= 1
                pa, pb = clA[x], clB[x]; xh = min(x + 1, N); xe = x + 1
            else:
                pa, pb = opA[x], opB[x]; xh = x; xe = x
        g = (0.5 * (pa / ea - 1) + 0.5 * (1 - pb / eb)) if dd > 0 else \
            (0.5 * (1 - pa / ea) + 0.5 * (pb / eb - 1))
        fund = dd * (Fp[xh] - Fp[e])
        dur = xh - e
        tr.append((e, xe, dd, g, fund, dur))
        i = max(xe, i + 1)
    return np.array(tr, dtype=np.float64) if tr else np.zeros((0, 6))


def metrics(tr, fee_side, lev=1.0):
    if len(tr) == 0:
        return {}
    g = tr[:, 3]; fund = tr[:, 4]
    net = (1.0 + lev * g) * (1 - fee_side) ** 2 - 1.0 + lev * fund
    log = np.log(np.maximum(1 + net, 1e-12))
    return net, log


def block_bootstrap_daily(tr, net, p_start_bar, N, block=5, B=5000, seed=7):
    """Daily return series from trade exit bars -> circular 5-day block bootstrap."""
    D0 = (p_start_bar) // 24
    D1 = N // 24
    nd = D1 - D0
    day_ret = np.zeros(nd)
    dx = (tr[:, 1].astype(np.int64) // 24) - D0
    dx = np.clip(dx, 0, nd - 1)
    for d_, n_ in zip(dx, net):
        day_ret[d_] = (1 + day_ret[d_]) * (1 + n_) - 1.0
    day_ret = np.clip(day_ret, -0.999, None)
    T = nd
    log1p = np.log1p(day_ret)
    obs = float(np.exp(log1p.sum() * 365.25 / T) - 1.0)
    rng = np.random.default_rng(seed)
    nb = int(np.ceil(T / block))
    starts = rng.integers(0, T, size=(B, nb))
    offs = np.arange(block)
    idx = (starts[:, :, None] + offs[None, None, :]) % T
    idx = idx.reshape(B, -1)[:, :T]
    cagr = np.exp(log1p[idx].sum(axis=1) * 365.25 / T) - 1.0
    return dict(obs=obs, p=float(np.mean(cagr <= 0)), lo=float(np.percentile(cagr, 2.5)),
                hi=float(np.percentile(cagr, 97.5)))


def main():
    g = pd.read_pickle(RES / "grid_all.pkl")
    d = np.load(RES / "prep.npz")
    N = int(d["N"]); h1e = int(d["B_H1END"]); h2e = int(d["B_H2END"])
    grid_ms = d["grid"]
    btc_close = d["closes"][0]

    g30 = g[g.n >= 30].copy()
    sel = set()
    for col, asc in [("avg_net", False), ("cagr", False), ("t_stat", False), ("cagr_etf", False),
                     ("q_val", True)]:
        sel.update(g30.sort_values(col, ascending=asc).head(6).index.tolist())
    # add best H1&H2&ETF all positive
    allpos = g30[(g30.cagr_h1 > 0) & (g30.cagr_h2 > 0) & (g30.cagr_etf > 0)]
    sel.update(allpos.sort_values("cagr", ascending=False).head(8).index.tolist())
    print("individual shortlist:", len(sel))

    rows = []
    for k in sorted(sel):
        r = g.loc[k]
        p = int(r.p_idx)
        s = int(r.s)
        fi = FILTERS.index(r["filter"])
        ts = float(r["ts"])
        tr = replay_pair(d, p, s, fi, float(r.ez), float(r.xz), float(r["div"]), float(r.ploss), ts)
        net, log = metrics(tr, 0.0005, 1.0)
        net_lim, log_lim = metrics(tr, 0.0002, 1.0)
        net_200, log_200 = metrics(tr, 0.001, 2.0)
        start_bar = int(d["eval_start"][p])
        yrs_total = (N - start_bar) / 24 / 365.25
        yrs_h1 = max(h1e - start_bar, 1) / 24 / 365.25
        yrs_h2 = (h2e - h1e) / 24 / 365.25
        yrs_etf = (N - h2e) / 24 / 365.25
        e_bar = tr[:, 0].astype(np.int64)
        xe_bar = tr[:, 1].astype(np.int64)
        m1 = e_bar < h1e; m2 = (e_bar >= h1e) & (e_bar < h2e); m3 = e_bar >= h2e
        cg = lambda lg, msk, y: float(np.exp(lg[msk].sum() / y) - 1.0) if msk.sum() > 0 else 0.0
        # closed-trade MDD
        eq = np.cumprod(1 + net); pk = np.maximum.accumulate(eq)
        mdd = float((1 - eq / pk).max())
        bs = block_bootstrap_daily(tr, net, start_bar, N)
        # btc daily corr
        de_idx = np.arange(start_bar + ((23 - start_bar) % 24), N, 24)
        nd_e = len(de_idx)
        btc = btc_close[de_idx]
        btc_r = np.diff(btc) / btc[:-1]
        dr = np.zeros(nd_e)
        day_of = np.clip((xe_bar - de_idx[0]) // 24, 0, nd_e - 1)
        for d_, n_ in zip(day_of, net):
            dr[d_] = (1 + dr[d_]) * (1 + n_) - 1.0
        corr_btc = float(np.corrcoef(btc_r, dr[1:])[0, 1])
        yr = {}
        yy = pd.to_datetime(grid_ms[e_bar], unit="ms", utc=True).year.to_numpy()
        for y in range(2020, 2027):
            ms = yy == y
            yr[f"y{y}"] = float(np.exp(log[ms].sum()) - 1.0) if ms.sum() else np.nan
        rows.append(dict(
            pair=r["pair"], model=r["model"], W=int(r["W"]), ez=float(r.ez), xz=float(r.xz),
            div=float(r["div"]), ploss=float(r.ploss), ts_lab=TS_LAB[TS.index(ts)] if ts in TS else str(ts),
            filter=r["filter"], n=len(tr), win_rate=float((net > 0).mean()), avg_net=float(net.mean()),
            avg_gross=float(tr[:, 3].mean()), avg_fund=float(tr[:, 4].mean()), avg_hours=float(tr[:, 5].mean()),
            max_hours=float(tr[:, 5].max()), worst=float(net.min()), best=float(net.max()),
            cagr=cg(log, np.ones(len(tr), bool), yrs_total), mdd=mdd,
            cagr_h1=cg(log, m1, yrs_h1), cagr_h2=cg(log, m2, yrs_h2), cagr_etf=cg(log, m3, yrs_etf),
            cagr_limit=float(np.exp(log_lim.sum() / yrs_total) - 1), cagr_full200=float(np.exp(log_200.sum() / yrs_total) - 1),
            mdd_full200=float((1 - np.cumprod(1 + net_200) / np.maximum.accumulate(np.cumprod(1 + net_200))).max()),
            bs_p=bs["p"], bs_lo=bs["lo"], bs_hi=bs["hi"], corr_btc=corr_btc,
            trades_per_year=len(tr) / yrs_total, days_per_trade=yrs_total * 365.25 / max(len(tr), 1),
            **yr))
    v = pd.DataFrame(rows)
    v.to_csv(RES / "individual_shortlist_validation.csv", index=False)
    pd.set_option("display.width", 400)
    cols = ["pair", "model", "W", "ez", "xz", "div", "ploss", "ts_lab", "filter", "n", "win_rate", "avg_net",
            "avg_hours", "worst", "cagr", "mdd", "cagr_h1", "cagr_h2", "cagr_etf", "cagr_limit", "cagr_full200",
            "bs_p", "bs_lo", "bs_hi", "corr_btc"]
    print(v.sort_values("cagr", ascending=False)[cols].round(4).to_string(index=False))


if __name__ == "__main__":
    main()
