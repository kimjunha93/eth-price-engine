"""Axis 1: short-term (1h) capitulation dip-buy on the Top-10 1h basket.

Grid:
  triggers (103):
    - drop-only:  W in {1,4,12}h x drop in {3,5,7,10}%                = 12
    - indicator-only: RSI14 <= {20,25,30}, BBz20 <= {-2.0,-2.5},
                      vol >= {2x,3x} x prior-20h avg                   = 7
    - drop + RSI (x3 thresholds)                                        = 36
    - drop + BBz (x2)                                                   = 24
    - drop + Vol (x2)                                                   = 24
  regimes (4): all / BTC > 200d SMA (KST 00 daily) / V7 cash state /
               BTC 24h return > -3%
  max concurrent positions P in {1,2,3}  (one concurrent position per coin)
  exits (16): TP/SL in {(1.5,-1.5),(2,-2),(3,-2),(4,-3)} x timestop {6,12,24,48}h
              1h bar path; when TP and SL are touched in the same bar -> SL first
Total: 103 x 4 x 3 x 16 = 19,776 variants.

Signal on bar t close -> entry at open of bar t+1. Market fee 9bp/side (18bp round trip)
primary; 4bp/side (8bp) derived analytically.
"""
from __future__ import annotations

import sys
import time
import itertools
import numpy as np
import pandas as pd

from common import (load_all, build_regimes, SYMBOLS, TP_SL, TS, HMAX, FEE_MKT, FEE_LMT,
                    cluster_day_t_p, max_drawdown, RES)

C9, C4 = FEE_MKT, FEE_LMT
K8FROM18 = ((1 + C9) / (1 - C9)) * ((1 - C4) / (1 + C4))   # (1+r8) = (1+r18) * K8FROM18

# ---------------------------------------------------------------- triggers
def build_triggers():
    trig = []
    drops = list(itertools.product([1, 4, 12], [3, 5, 7, 10]))
    for W, D in drops:
        trig.append({"name": f"drop{W}h_-{D}pct", "family": "drop", "atoms": [("ret", W, D)]})
    for r in (20, 25, 30):
        trig.append({"name": f"rsi14<={r}", "family": "rsi", "atoms": [("rsi", r)]})
    for z in (2.0, 2.5):
        trig.append({"name": f"bbz<={-z}", "family": "bb", "atoms": [("bbz", z)]})
    for v in (2, 3):
        trig.append({"name": f"vol>={v}x", "family": "vol", "atoms": [("vol", v)]})
    for W, D in drops:
        for r in (20, 25, 30):
            trig.append({"name": f"drop{W}h_-{D}pct+rsi<={r}", "family": "drop_rsi",
                         "atoms": [("ret", W, D), ("rsi", r)]})
    for W, D in drops:
        for z in (2.0, 2.5):
            trig.append({"name": f"drop{W}h_-{D}pct+bbz<={-z}", "family": "drop_bb",
                         "atoms": [("ret", W, D), ("bbz", z)]})
    for W, D in drops:
        for v in (2, 3):
            trig.append({"name": f"drop{W}h_-{D}pct+vol>={v}x", "family": "drop_vol",
                         "atoms": [("ret", W, D), ("vol", v)]})
    return trig


def atom_mask(f: dict, atom) -> np.ndarray:
    kind = atom[0]
    if kind == "ret":
        W, D = atom[1], atom[2]
        return f[f"ret{W}"] <= -D / 100.0
    if kind == "rsi":
        return f["rsi14"] <= atom[1]
    if kind == "bbz":
        return f["bbz"] <= -atom[1]
    if kind == "vol":
        return f["vratio"] >= atom[1]
    raise ValueError(atom)


def trigger_mask(f: dict, atoms) -> np.ndarray:
    m = f["valid"].copy()
    for a in atoms:
        m &= atom_mask(f, a)
    return m


# ---------------------------------------------------------------- exits
def exit_outcomes(f: dict, t_idx: np.ndarray):
    """Vectorised exit simulation for events at signal bars t_idx (same symbol).

    Returns dict (pair_idx, T) -> (ret_gross, exit_time)
    Entry: open of bar e=t+1. Exit hit checked on bars e..e+T-1.
    Same-bar TP & SL -> SL first. Fill: SL stop-market min(open, -sl), TP limit max(open, tp).
    exit_time = hour index of the moment the position is closed (= bar_index+1).
    """
    n = len(t_idx)
    e = t_idx.astype(np.int64) + 1
    p0 = f["open"][e]
    k = np.arange(HMAX, dtype=np.int64)[None, :]
    ix = e[:, None] + k
    H = f["high"][ix] / p0[:, None] - 1.0
    L = f["low"][ix] / p0[:, None] - 1.0
    O = f["open"][ix] / p0[:, None] - 1.0
    C = f["close"][ix] / p0[:, None] - 1.0
    ar = np.arange(n)
    out = {}
    for pi, (tp, sl) in enumerate(TP_SL):
        sl_hit = L <= -sl
        tp_hit = H >= tp
        sl_any = sl_hit.any(axis=1)
        tp_any = tp_hit.any(axis=1)
        sl_idx = sl_hit.argmax(axis=1)
        tp_idx = tp_hit.argmax(axis=1)
        sl_fill = np.minimum(O[ar, sl_idx], -sl)
        tp_fill = np.maximum(O[ar, tp_idx], tp)
        for T in TS:
            in_sl = sl_any & (sl_idx < T)
            in_tp = tp_any & (tp_idx < T)
            use_sl = in_sl & (~in_tp | (sl_idx <= tp_idx))
            use_tp = in_tp & (~use_sl)
            ret = C[:, T - 1].copy()
            ret[use_sl] = sl_fill[use_sl]
            ret[use_tp] = tp_fill[use_tp]
            off = np.full(n, T, dtype=np.int64)
            off[use_sl] = sl_idx[use_sl] + 1
            off[use_tp] = tp_idx[use_tp] + 1
            out[(pi, T)] = (ret, (e + off).astype(np.int32))
    return out


EXIT_KEYS = [(pi, T) for pi in range(len(TP_SL)) for T in TS]
def exit_name(pi, T):
    tp, sl = TP_SL[pi]
    return f"TP{int(tp*1000)/10:g}%/SL-{int(sl*1000)/10:g}%/T{T}h"


# ---------------------------------------------------------------- simulation
def simulate(entry_t, sym, exit_time, r_net, P):
    """Chronological slot simulation.

    entry_t: signal bar t; entry at open of bar t+1 (= time t+1).
    Slot freed at exit_time. One concurrent position per coin.
    Size = equity_at_entry / P. Equity compounds on realized P&L.
    Returns trade arrays + realized-equity MDD + final equity.
    """
    n = len(entry_t)
    eq = 1.0
    peak = 1.0
    mdd = 0.0
    active = []          # sorted by exit_time: [exit_time, alloc, r, sym]
    tr_ret = []
    tr_entry = []
    tr_exit = []
    tr_alloc = []
    tr_sym = []
    for i in range(n):
        te = entry_t[i] + 1
        while active and active[0][0] <= te:
            a = active.pop(0)
            eq += a[1] * a[2]
            if eq > peak:
                peak = eq
            else:
                dd = 1.0 - eq / peak
                if dd > mdd:
                    mdd = dd
        s = sym[i]
        busy = False
        for a in active:
            if a[3] == s:
                busy = True
                break
        if busy or len(active) >= P:
            continue
        alloc = eq / P
        xh = int(exit_time[i])
        r = float(r_net[i])
        item = [xh, alloc, r, s]
        pos = len(active)
        while pos > 0 and active[pos - 1][0] > xh:
            pos -= 1
        active.insert(pos, item)
        tr_ret.append(r)
        tr_entry.append(te)
        tr_exit.append(xh)
        tr_alloc.append(alloc)
        tr_sym.append(int(s))
    while active:
        a = active.pop(0)
        eq += a[1] * a[2]
        if eq > peak:
            peak = eq
        else:
            dd = 1.0 - eq / peak
            if dd > mdd:
                mdd = dd
    out = dict(eq=eq, mdd_realized=mdd, n=len(tr_ret),
               ret=np.asarray(tr_ret), entry=np.asarray(tr_entry, np.int64),
               exit=np.asarray(tr_exit, np.int64), alloc=np.asarray(tr_alloc),
               sym=np.asarray(tr_sym, np.int16))
    return out


def boundary_equity(sim, B, data, close_ff_stack, c=C9):
    """MTM equity at time index B (hour grid): realized trades with exit<=B
    plus open trades marked at close_ff[B-1]."""
    if sim["n"] == 0:
        return 1.0
    ex, en, al, r, sy = sim["exit"], sim["entry"], sim["alloc"], sim["ret"], sim["sym"]
    realized = np.sum(al[ex <= B] * r[ex <= B])
    mask = (en < B) & (ex > B)
    if not mask.any():
        return 1.0 + realized
    mtm = 0.0
    for k in np.where(mask)[0]:
        s = SYMBOLS[sy[k]]
        e_bar = en[k]              # entry bar index == entry time
        p0_eff = data[s]["open"][e_bar] * (1.0 + c)
        p_now = data[s]["close_ff"][B - 1]
        mtm += al[k] * (p_now / p0_eff - 1.0)
    return 1.0 + realized + mtm


def main(trigger_slice=None, out_suffix=""):
    t0 = time.time()
    grid, idx, data = load_all()
    reg = build_regimes(data, grid)
    N = len(grid)
    # ok48[t]: bars t+1 .. t+48 all present (so the 48h exit window is fully observed)
    ok48 = {}
    L = N - HMAX   # valid t: 0 .. N-HMAX-1 (t+48 <= N-1)
    for s in SYMBOLS:
        v = data[s]["valid"].astype(np.int64)
        cs = np.concatenate([[0], np.cumsum(v)])
        ok = np.zeros(N, bool)
        # valid count in [t+1, t+48] == 48
        ok[:L] = (cs[HMAX + 1:N + 1] - cs[1:L + 1] == HMAX)
        ok48[s] = ok
    regimes = [("all", None), ("btc_sma200", reg["above200"]), ("v7_cash", reg["v7_cash"]),
               ("btc24>-3%", reg["btc24_ok"])]

    # time boundaries (hour index = hours since grid[0]); equity at instant B uses bars < B
    def hidx(ts):
        return int((pd.Timestamp(ts, tz="UTC") - idx[0]) / pd.Timedelta(hours=1))
    B = {"2020": hidx("2020-01-01 00:00"), "2023": hidx("2023-01-01 00:00"),
         "2024": hidx("2024-01-01 00:00"), "end": N}
    years_full = (idx[-1] + pd.Timedelta(hours=1) - idx[0]) / pd.Timedelta(days=365.25)
    years_main = (pd.Timestamp("2026-12-24", tz="UTC") - pd.Timestamp("2020-01-01", tz="UTC")) / pd.Timedelta(days=365.25)
    years_h1 = (pd.Timestamp("2023-01-01", tz="UTC") - pd.Timestamp("2020-01-01", tz="UTC")) / pd.Timedelta(days=365.25)
    years_h2 = (pd.Timestamp("2026-12-24", tz="UTC") - pd.Timestamp("2023-01-01", tz="UTC")) / pd.Timedelta(days=365.25)
    years_etf = (pd.Timestamp("2026-12-24", tz="UTC") - pd.Timestamp("2024-01-01", tz="UTC")) / pd.Timedelta(days=365.25)
    days_full = years_full * 365.25
    grid0 = int(grid[0])

    trigs = build_triggers()
    if trigger_slice is not None:
        a, b = trigger_slice
        trigs = trigs[a:b]
    rows = []
    for ti, trg in enumerate(trigs):
        t1 = time.time()
        # events per symbol
        sym_parts, t_parts, order_sym = [], [], []
        ex_parts = {k: ([], []) for k in EXIT_KEYS}
        for si, s in enumerate(SYMBOLS):
            f = data[s]
            m = trigger_mask(f, trg["atoms"]) & ok48[s]
            t_ev = np.flatnonzero(m).astype(np.int64)
            if len(t_ev) == 0:
                continue
            eo = exit_outcomes(f, t_ev)
            sym_parts.append(np.full(len(t_ev), si, np.int16))
            t_parts.append(t_ev)
            for k in EXIT_KEYS:
                ex_parts[k][0].append(eo[k][0])
                ex_parts[k][1].append(eo[k][1])
        if not t_parts:
            print(f"[{ti}] {trg['name']}: 0 events"); continue
        t_all = np.concatenate(t_parts)
        sym_all = np.concatenate(sym_parts)
        order = np.lexsort((sym_all, t_all))
        t_all = t_all[order]; sym_all = sym_all[order]
        ret_g = {}; ex_h = {}
        for k in EXIT_KEYS:
            ret_g[k] = np.concatenate(ex_parts[k][0])[order]
            ex_h[k] = np.concatenate(ex_parts[k][1])[order]
        n_ev = len(t_all)
        for rname, rmask in regimes:
            if rmask is None:
                sel = slice(None)
                n_reg = n_ev
            else:
                keep = rmask[t_all]
                sel = np.flatnonzero(keep)
                n_reg = len(sel)
            if n_reg == 0:
                continue
            tv = t_all[sel]; sv = sym_all[sel]
            for k in EXIT_KEYS:
                pi, T = k
                rg = ret_g[k][sel]; xh = ex_h[k][sel]
                for c, tag in ((C9, "mkt"), (C4, "lmt")):
                    r_net = (1.0 + rg) * (1.0 - c) / (1.0 + c) - 1.0
                    # primary uses C9; for C4 we only need EV/win — simulate anyway for equity? no: fee shift tiny,
                    # so derive lmt metrics from mkt run. -> only run sim for C9.
                    if tag == "lmt":
                        continue
                    for P in (1, 2, 3):
                        sim = simulate(tv, sv, xh, r_net, P)
                        ntr = sim["n"]
                        if ntr == 0:
                            continue
                        r18 = sim["ret"]
                        r8 = (1.0 + r18) * K8FROM18 - 1.0
                        # cluster-t on entry UTC day
                        day_abs = (grid0 + sim["entry"] * 3_600_000) // 86_400_000
                        df = pd.DataFrame({"d": day_abs, "r": r18})
                        daily = df.groupby("d")["r"].mean().to_numpy()
                        from scipy import stats as _st
                        nd = len(daily)
                        if nd >= 3 and daily.std(ddof=1) > 0:
                            tt = daily.mean() / (daily.std(ddof=1) / np.sqrt(nd))
                            pv = float(_st.t.sf(tt, df=nd - 1))
                        else:
                            tt, pv = np.nan, np.nan
                        eq_end = sim["eq"]
                        e20 = boundary_equity(sim, B["2020"], data, None)
                        e23 = boundary_equity(sim, B["2023"], data, None)
                        e24 = boundary_equity(sim, B["2024"], data, None)
                        def cg(mult, yrs):
                            return mult ** (1.0 / yrs) - 1.0 if mult > 0 else np.nan
                        wins = r18 > 0
                        avg_w = r18[wins].mean() if wins.any() else np.nan
                        avg_l = r18[~wins].mean() if (~wins).any() else np.nan
                        pf = (r18[wins].sum() / -r18[~wins].sum()) if (~wins).any() and r18[~wins].sum() < 0 else np.nan
                        n_main = int(np.sum(sim["entry"] >= B["2020"]))
                        rows.append({
                            "trigger": trg["name"], "family": trg["family"], "regime": rname,
                            "P": P, "tp": TP_SL[pi][0], "sl": TP_SL[pi][1], "T": T,
                            "exit": exit_name(pi, T),
                            "n_events": n_reg, "n_trades": ntr,
                            "n_trades_main": n_main,
                            "days_per_trade": days_full / ntr,
                            "days_per_trade_main": (years_main * 365.25) / n_main if n_main > 0 else np.nan,
                            "trades_per_month": ntr / (days_full / 30.44),
                            "win_mkt": float(wins.mean()), "win_lmt": float((r8 > 0).mean()),
                            "EV_mkt": float(r18.mean()), "EV_lmt": float(r8.mean()),
                            "med_mkt": float(np.median(r18)),
                            "avg_win": float(avg_w), "avg_loss": float(avg_l), "pf": float(pf),
                            "total_mult_full": float(eq_end),
                            "cagr_full": float(cg(eq_end, years_full)),
                            "cagr_main": float(cg(eq_end / e20, years_main)),
                            "eq_2020": float(e20), "eq_2023": float(e23), "eq_2024": float(e24),
                            "cagr_h1": float(cg(e23 / e20, years_h1)),
                            "cagr_h2": float(cg(eq_end / e23, years_h2)),
                            "cagr_etf": float(cg(eq_end / e24, years_etf)),
                            "mdd_realized": float(sim["mdd_realized"]),
                            "t_cluster": float(tt), "p_cluster": pv, "n_clusters": nd,
                        })
        print(f"[{ti:3d}] {trg['name']:32s} events={n_ev:6d}  {time.time()-t1:5.1f}s  total={time.time()-t0:6.1f}s", flush=True)
        # partial save per trigger
        if (ti + 1) % 10 == 0 or ti == len(trigs) - 1:
            pd.DataFrame(rows).to_csv(RES / f"axis1_partial{out_suffix}.csv", index=False)
    df_out = pd.DataFrame(rows)
    df_out.to_csv(RES / f"axis1_partial{out_suffix}.csv", index=False)
    print("DONE", len(df_out), "rows", round(time.time() - t0, 1), "s")
    return df_out


if __name__ == "__main__":
    a = int(sys.argv[1]) if len(sys.argv) > 1 else None
    b = int(sys.argv[2]) if len(sys.argv) > 2 else None
    sfx = sys.argv[3] if len(sys.argv) > 3 else ""
    main((a, b) if a is not None else None, sfx)
