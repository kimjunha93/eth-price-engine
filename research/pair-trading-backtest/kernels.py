"""Numba kernels: single-pair grid + basket portfolio simulation.

Conventions
-----------
* Signal at close of bar t -> executed at OPEN of bar t+1 (no lookahead).
* dir d = +1 : long A / short B (entered when z <= -ez)
        d = -1 : short A / long B (entered when z >= +ez)
* gross pair return (total capital 100% basis, 50% long + 50% short leg):
        d=+1 : 0.5*(PA/PA0 - 1) + 0.5*(1 - PB/PB0)
        d=-1 : 0.5*(1 - PA/PA0) + 0.5*(PB/PB0 - 1)
* fee_side : cost per side as fraction of total capital (0.0005 = 5bp -> round-trip 0.10%)
        net = (1+gross)*(1-fee_side)^2 - 1 + funding
* funding : d * (Fpref[x] - Fpref[e]) with Fpref prefix sum of 0.5*(hB - hA) hourly fractions
"""
from __future__ import annotations
import numpy as np
from numba import njit, prange

NMET = 18
# metric index constants
M_N, M_WIN, M_SUMLOG, M_SUMNET, M_SUMSQ, M_SUMGROSS, M_SUMFUND, M_SUMHOURS = 0, 1, 2, 3, 4, 5, 6, 7
M_N1, M_SL1, M_N2, M_SL2, M_N3, M_SL3, M_MDD, M_WORST, M_MAXH, M_NLONG = 8, 9, 10, 11, 12, 13, 14, 15, 16, 17


@njit(cache=False)
def sim_single(z, ok, opA, opB, clA, clB, Fp, smask, start_i, end_i, h1e, h2e,
               ez, xz, div, ploss, ts, fee_side):
    out = np.zeros(NMET)
    i = start_i
    eq = 1.0
    peak = 1.0
    mdd = 0.0
    f1 = (1.0 - fee_side) * (1.0 - fee_side)
    while i < end_i - 1:
        zi = z[i]
        if not (zi == zi) or not smask[i] or not ok[i] or not ok[i + 1]:
            i += 1
            continue
        if zi >= ez:
            d = -1.0
        elif zi <= -ez:
            d = 1.0
        else:
            i += 1
            continue
        e = i + 1
        ea = opA[e]
        eb = opB[e]
        if not (ea == ea) or not (eb == eb) or ea <= 0.0 or eb <= 0.0:
            i += 1
            continue
        # ---- find exit bar h (signal at close of h -> exit at open h+1)
        h = e
        x = -1
        while h < end_i:
            if ts > 0 and (h - e + 1) >= ts:
                x = h + 1
                break
            if ok[h]:
                zh = z[h]
                ex = False
                if zh == zh:
                    if d > 0.0:
                        if zh >= -xz:
                            ex = True
                        elif zh <= -div:
                            ex = True
                    else:
                        if zh <= xz:
                            ex = True
                        elif zh >= div:
                            ex = True
                if not ex:
                    if d > 0.0:
                        g = 0.5 * (clA[h] / ea - 1.0) + 0.5 * (1.0 - clB[h] / eb)
                    else:
                        g = 0.5 * (1.0 - clA[h] / ea) + 0.5 * (clB[h] / eb - 1.0)
                    if g <= -ploss:
                        ex = True
                if ex:
                    x = h + 1
                    break
            h += 1
        forced = False
        if x == -1 or x >= end_i:
            forced = True
            x = end_i - 1
            # last valid bar
            while x > e and not ok[x]:
                x -= 1
            pa = clA[x]
            pb = clB[x]
            xh = x + 1          # hours held end index for funding = x+1
            if xh > end_i:
                xh = end_i
            dur = x - e
            xe = x + 1          # exit execution index used for re-arm
        else:
            while x < end_i and not ok[x]:
                x += 1
            if x >= end_i:
                forced = True
                x = end_i - 1
                while x > e and not ok[x]:
                    x -= 1
                pa = clA[x]
                pb = clB[x]
                xh = x + 1
                if xh > end_i:
                    xh = end_i
                dur = x - e
                xe = x + 1
            else:
                pa = opA[x]
                pb = opB[x]
                xh = x
                dur = x - e
                xe = x
        if d > 0.0:
            gross = 0.5 * (pa / ea - 1.0) + 0.5 * (1.0 - pb / eb)
        else:
            gross = 0.5 * (1.0 - pa / ea) + 0.5 * (pb / eb - 1.0)
        fund = d * (Fp[xh] - Fp[e])
        net = (1.0 + gross) * f1 - 1.0 + fund
        # ---- accumulate
        out[M_N] += 1.0
        if net > 0.0:
            out[M_WIN] += 1.0
        lg = np.log(max(1.0 + net, 1e-12))
        out[M_SUMLOG] += lg
        out[M_SUMNET] += net
        out[M_SUMSQ] += net * net
        out[M_SUMGROSS] += gross
        out[M_SUMFUND] += fund
        out[M_SUMHOURS] += dur
        if dur > out[M_MAXH]:
            out[M_MAXH] = dur
        if net < out[M_WORST]:
            out[M_WORST] = net
        if d > 0.0:
            out[M_NLONG] += 1.0
        if e < h1e:
            out[M_N1] += 1.0
            out[M_SL1] += lg
        elif e < h2e:
            out[M_N2] += 1.0
            out[M_SL2] += lg
        else:
            out[M_N3] += 1.0
            out[M_SL3] += lg
        eq *= (1.0 + net)
        if eq > peak:
            peak = eq
        dd = 1.0 - eq / peak
        if dd > mdd:
            mdd = dd
        if xe <= i:
            xe = i + 1
        i = xe
    out[M_MDD] = mdd
    return out


@njit(parallel=True, cache=False)
def run_series(z, ok, opA, opB, clA, clB, Fp, masks, start_i, end_i, h1e, h2e, fee_side,
               ezs, xzs, divs, pls, tss):
    """All 640 rule combos for one (pair, model, window) z-series.
    combo index = ((((ez_i*2 + xz_i)*2 + div_i)*2 + pl_i)*4 + ts_i)*5 + f_i
    """
    n_ez = len(ezs); n_xz = len(xzs); n_div = len(divs); n_pl = len(pls); n_ts = len(tss); n_f = masks.shape[0]
    nc = n_ez * n_xz * n_div * n_pl * n_ts * n_f
    out = np.zeros((nc, NMET))
    for c in prange(nc):
        fi = c % n_f
        r1 = c // n_f
        ti = r1 % n_ts
        r2 = r1 // n_ts
        pi = r2 % n_pl
        r3 = r2 // n_pl
        di = r3 % n_div
        r4 = r3 // n_div
        xi = r4 % n_xz
        r5 = r4 // n_xz
        ei = r5 % n_ez
        out[c] = sim_single(z, ok, opA, opB, clA, clB, Fp, masks[fi], start_i, end_i, h1e, h2e,
                            ezs[ei], xzs[xi], divs[di], pls[pi], tss[ti], fee_side)
    return out


# ====================================================================== portfolio
NMET_P = 26
P_N, P_WIN, P_SUMNET, P_SUMSQ, P_SUMGROSS, P_SUMFUND, P_SUMHOURS, P_FINALEQ = 0, 1, 2, 3, 4, 5, 6, 7
P_CAGR, P_MDD, P_CAGR1, P_CAGR2, P_CAGR3, P_N1, P_N2, P_N3 = 8, 9, 10, 11, 12, 13, 14, 15
P_AVGOPEN, P_MAXOPEN, P_DAYS_WITH, P_WORST, P_MAXH, P_SHARPE, P_DT, P_EQ1, P_EQ2 = 16, 17, 18, 19, 20, 21, 22, 23, 24
P_TOTLOSS = 25


@njit(cache=False)
def sim_portfolio(zmat, okmat, opA, opB, clA, clB, Fpmat,
                  ev_pair, ev_off, N, start_i, end_i, h1e, h2e,
                  xz, div, ploss, ts, K, fee_side, lev,
                  day_end, n_days, d_h1, d_h2,
                  yrs_total, yrs1, yrs2, yrs3):
    """Basket portfolio simulation for one rule template and slot count K.

    Arrays are (npairs, N). ev_pair/ev_off: CSR entry events sorted by (t, |z| desc).
    day_end: bool length N (last bar of each UTC day); nd counts day-end bars from start_i.
    """
    npairs = zmat.shape[0]
    pos_p = np.full(K, -1, np.int32)
    pos_d = np.zeros(K, np.float64)
    pos_e = np.zeros(K, np.int64)
    pos_ea = np.zeros(K); pos_eb = np.zeros(K); pos_size = np.zeros(K)
    pend_exit = np.zeros(K, np.bool_)
    pend_ent_p = np.full(K, -1, np.int32)
    pend_ent_d = np.zeros(K)
    out = np.zeros(NMET_P)
    eq_daily = np.zeros(n_days)
    cash = 1.0
    n_open = 0
    n_pend_e = 0
    f1 = (1.0 - fee_side) * (1.0 - fee_side)
    n_trades = 0
    sum_net = 0.0; sumsq = 0.0; sum_gross = 0.0; sum_fund = 0.0; sum_hours = 0.0
    worst = 0.0; maxh = 0.0; wins = 0.0
    open_sum = 0.0; max_open = 0.0; days_with = 0.0
    nd = 0
    eq_prev = 1.0
    sum_r = 0.0; sum_r2 = 0.0; ndr = 0
    eq_at_1 = 1.0; eq_at_2 = 1.0

    for t in range(start_i, end_i):
        # ---------- A. execute pending exits at open[t]
        for k in range(K):
            if pos_p[k] >= 0 and pend_exit[k]:
                p = pos_p[k]
                d = pos_d[k]
                ea = pos_ea[k]; eb = pos_eb[k]
                pa = opA[p, t]; pb = opB[p, t]
                if (pa == pa) and (pb == pb):
                    if d > 0.0:
                        gross = 0.5 * (pa / ea - 1.0) + 0.5 * (1.0 - pb / eb)
                    else:
                        gross = 0.5 * (1.0 - pa / ea) + 0.5 * (pb / eb - 1.0)
                    fund = lev * d * (Fpmat[p, t] - Fpmat[p, pos_e[k]])
                    net = (1.0 + lev * gross) * f1 - 1.0 + fund
                    val = pos_size[k] * (1.0 + net)
                    cash += val
                    n_trades += 1
                    if net > 0.0:
                        wins += 1.0
                    sum_net += net; sumsq += net * net; sum_gross += gross; sum_fund += fund
                    dur = t - pos_e[k]
                    sum_hours += dur
                    if dur > maxh:
                        maxh = dur
                    if net < worst:
                        worst = net
                    if pos_e[k] < h1e:
                        out[P_N1] += 1.0
                    elif pos_e[k] < h2e:
                        out[P_N2] += 1.0
                    else:
                        out[P_N3] += 1.0
                    pos_p[k] = -1
                    pend_exit[k] = False
                    n_open -= 1
        # ---------- B. execute pending entries at open[t]
        for k in range(n_pend_e):
            p = pend_ent_p[k]
            d = pend_ent_d[k]
            pa = opA[p, t]; pb = opB[p, t]
            if not (pa == pa) or not (pb == pb):
                continue
            slot = -1
            for kk in range(K):
                if pos_p[kk] < 0:
                    slot = kk
                    break
            if slot < 0:
                break
            eq_now = cash
            for kk in range(K):
                if pos_p[kk] >= 0:
                    pp = pos_p[kk]; dd = pos_d[kk]
                    cpa = clA[pp, t - 1]; cpb = clB[pp, t - 1]
                    if (cpa == cpa) and (cpb == cpb):
                        if dd > 0.0:
                            gg = 0.5 * (cpa / pos_ea[kk] - 1.0) + 0.5 * (1.0 - cpb / pos_eb[kk])
                        else:
                            gg = 0.5 * (1.0 - cpa / pos_ea[kk]) + 0.5 * (cpb / pos_eb[kk] - 1.0)
                        eq_now += pos_size[kk] * (1.0 - fee_side) * (1.0 + lev * gg)
                    else:
                        eq_now += pos_size[kk] * (1.0 - fee_side)
            size = eq_now / K
            if size <= 0.0:
                continue
            pos_p[slot] = p; pos_d[slot] = d; pos_e[slot] = t
            pos_ea[slot] = pa; pos_eb[slot] = pb; pos_size[slot] = size
            cash -= size
            pend_exit[slot] = False
            n_open += 1
        n_pend_e = 0
        # ---------- C. mark-to-market at close[t]
        eq = cash
        for k in range(K):
            if pos_p[k] >= 0:
                p = pos_p[k]; dd = pos_d[k]
                cpa = clA[p, t]; cpb = clB[p, t]
                if (cpa == cpa) and (cpb == cpb):
                    if dd > 0.0:
                        gg = 0.5 * (cpa / pos_ea[k] - 1.0) + 0.5 * (1.0 - cpb / pos_eb[k])
                    else:
                        gg = 0.5 * (1.0 - cpa / pos_ea[k]) + 0.5 * (cpb / pos_eb[k] - 1.0)
                else:
                    gg = 0.0
                eq += pos_size[k] * (1.0 - fee_side) * (1.0 + lev * gg)
        last_bar = (t == end_i - 1)
        if last_bar:
            # force liquidation at final close so the final daily equity is after costs/funding
            for k in range(K):
                if pos_p[k] >= 0:
                    p = pos_p[k]; dd = pos_d[k]
                    cpa = clA[p, t]; cpb = clB[p, t]
                    if dd > 0.0:
                        gg = 0.5 * (cpa / pos_ea[k] - 1.0) + 0.5 * (1.0 - cpb / pos_eb[k])
                    else:
                        gg = 0.5 * (1.0 - cpa / pos_ea[k]) + 0.5 * (cpb / pos_eb[k] - 1.0)
                    fund = lev * dd * (Fpmat[p, end_i] - Fpmat[p, pos_e[k]])
                    net = (1.0 + lev * gg) * f1 - 1.0 + fund
                    cash += pos_size[k] * (1.0 + net)
                    n_trades += 1
                    if net > 0.0:
                        wins += 1.0
                    sum_net += net; sumsq += net * net; sum_gross += gg; sum_fund += fund
                    dur = t - pos_e[k]; sum_hours += dur
                    if dur > maxh: maxh = dur
                    if net < worst: worst = net
                    if pos_e[k] < h1e: out[P_N1] += 1.0
                    elif pos_e[k] < h2e: out[P_N2] += 1.0
                    else: out[P_N3] += 1.0
                    pos_p[k] = -1
                    n_open -= 1
            eq = cash
        if day_end[t]:
            eq_daily[nd] = eq
            if nd > 0:
                r = eq / eq_prev - 1.0
                if r < -0.999:
                    r = -0.999
                sum_r += r; sum_r2 += r * r; ndr += 1
            eq_prev = eq
            nd += 1
            if nd == d_h1:
                eq_at_1 = eq
            if nd == d_h2:
                eq_at_2 = eq
        if last_bar:
            break
        open_sum += n_open
        if n_open > max_open:
            max_open = n_open
        # ---------- D. evaluate exits at close[t] (execute at open[t+1])
        for k in range(K):
            if pos_p[k] >= 0 and not pend_exit[k]:
                p = pos_p[k]; dd = pos_d[k]
                exit_now = False
                if ts > 0 and (t - pos_e[k] + 1) >= ts:
                    exit_now = True
                if not exit_now and okmat[p, t]:
                    zh = zmat[p, t]
                    if zh == zh:
                        if dd > 0.0:
                            if zh >= -xz:
                                exit_now = True
                            elif zh <= -div:
                                exit_now = True
                        else:
                            if zh <= xz:
                                exit_now = True
                            elif zh >= div:
                                exit_now = True
                    if not exit_now:
                        if dd > 0.0:
                            g = 0.5 * (clA[p, t] / pos_ea[k] - 1.0) + 0.5 * (1.0 - clB[p, t] / pos_eb[k])
                        else:
                            g = 0.5 * (1.0 - clA[p, t] / pos_ea[k]) + 0.5 * (clB[p, t] / pos_eb[k] - 1.0)
                        if g <= -ploss:
                            exit_now = True
                if exit_now:
                    pend_exit[k] = True
        # ---------- E. entry events at bar t (fill slots; execute at open[t+1])
        a = ev_off[t]; b = ev_off[t + 1]
        if b > a and t + 1 < end_i:
            free = 0
            for k in range(K):
                if pos_p[k] < 0 or pend_exit[k]:
                    free += 1
            q = a
            while q < b and free > 0 and n_pend_e < K:
                p = ev_pair[q]
                q += 1
                held = False
                for k in range(K):
                    if pos_p[k] == p:
                        held = True
                        break
                if held:
                    continue
                zz = zmat[p, t]
                if not (zz == zz) or not okmat[p, t] or not okmat[p, t + 1]:
                    continue
                pend_ent_p[n_pend_e] = p
                pend_ent_d[n_pend_e] = -1.0 if zz > 0.0 else 1.0
                n_pend_e += 1
                free -= 1
            if n_pend_e > 0:
                days_with += 1

    # ---- summary metrics
    out[P_N] = n_trades
    out[P_WIN] = wins
    out[P_SUMNET] = sum_net
    out[P_SUMSQ] = sumsq
    out[P_SUMGROSS] = sum_gross
    out[P_SUMFUND] = sum_fund
    out[P_SUMHOURS] = sum_hours
    feq = eq_daily[n_days - 1]
    out[P_FINALEQ] = feq
    out[P_EQ1] = eq_at_1
    out[P_EQ2] = eq_at_2
    out[P_CAGR] = (feq ** (1.0 / yrs_total) - 1.0) if feq > 0 else -1.0
    out[P_CAGR1] = (eq_at_1 ** (1.0 / yrs1) - 1.0) if eq_at_1 > 0 else -1.0
    out[P_CAGR2] = ((eq_at_2 / eq_at_1) ** (1.0 / yrs2) - 1.0) if eq_at_2 > 0 else -1.0
    out[P_CAGR3] = ((feq / eq_at_2) ** (1.0 / yrs3) - 1.0) if feq > 0 else -1.0
    pk = eq_daily[0]
    md = 0.0
    for q in range(n_days):
        v = eq_daily[q]
        if v > pk:
            pk = v
        dd = 1.0 - v / pk
        if dd > md:
            md = dd
    out[P_MDD] = md
    out[P_AVGOPEN] = open_sum / (end_i - start_i)
    out[P_MAXOPEN] = max_open
    out[P_DAYS_WITH] = days_with
    out[P_WORST] = worst
    out[P_MAXH] = maxh
    if ndr > 2:
        mr = sum_r / ndr
        vr = sum_r2 / ndr - mr * mr
        if vr > 0:
            out[P_SHARPE] = mr / np.sqrt(vr) * np.sqrt(365.25)
            out[P_DT] = mr / np.sqrt(vr / ndr)
    return out, eq_daily


@njit(parallel=True, cache=False)
def run_portfolio_batch(zmat, okmat, opA, opB, clA, clB, Fpmat, ev_pair, ev_off,
                        N, start_i, end_i, h1e, h2e, xzs, divs, pls, tss, Ks, fee_side, lev,
                        day_end, n_days, d_h1, d_h2, yrs_total, yrs1, yrs2, yrs3):
    """64 sims: idx = ((((xi*2 + di)*2 + pi)*4 + ti)*2 + ki) over xz, div, ploss, ts, K."""
    n_xz = len(xzs); n_div = len(divs); n_pl = len(pls); n_ts = len(tss); n_k = len(Ks)
    nsims = n_xz * n_div * n_pl * n_ts * n_k
    out = np.zeros((nsims, NMET_P))
    for c in prange(nsims):
        ki = c % n_k
        r1 = c // n_k
        ti = r1 % n_ts
        r2 = r1 // n_ts
        pi = r2 % n_pl
        r3 = r2 // n_pl
        di = r3 % n_div
        r4 = r3 // n_div
        xi = r4 % n_xz
        res = sim_portfolio(zmat, okmat, opA, opB, clA, clB, Fpmat, ev_pair, ev_off,
                            N, start_i, end_i, h1e, h2e,
                            xzs[xi], divs[di], pls[pi], tss[ti], Ks[ki], fee_side, lev,
                            day_end, n_days, d_h1, d_h2, yrs_total, yrs1, yrs2, yrs3)
        out[c] = res[0]
    return out


@njit(cache=False)
def run_portfolio_one(zmat, okmat, opA, opB, clA, clB, Fpmat, ev_pair, ev_off,
                      N, start_i, end_i, h1e, h2e, xz, div, ploss, ts, K, fee_side, lev,
                      day_end, n_days, d_h1, d_h2, yrs_total, yrs1, yrs2, yrs3):
    return sim_portfolio(zmat, okmat, opA, opB, clA, clB, Fpmat, ev_pair, ev_off,
                         N, start_i, end_i, h1e, h2e, xz, div, ploss, ts, K, fee_side, lev,
                         day_end, n_days, d_h1, d_h2, yrs_total, yrs1, yrs2, yrs3)
