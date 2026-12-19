#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""V7 deep audit — tests 16..20 (regime sizing, 4h composite, coin characteristics, allocation, risk)."""
import math
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import core  # noqa
import audit_lib as al  # noqa

START, END = core.COMMON_START, core.END_DATE


# ------------------------------------------------------------------ 16. regime position sizing
def test16():
    mk_ = al.mk()
    dates = al.common_dates(mk_, core.COINS, START, END)
    btc = mk_["BTC"]
    btc_sma200 = core.sma(btc["c"], 200)
    btc_above = {dt: bool(btc["c"][i] > btc_sma200[i]) for i, dt in enumerate(btc["dates"]) if not np.isnan(btc_sma200[i])}
    btc_slope = {}
    for i, dt in enumerate(btc["dates"]):
        if i >= 220 and not np.isnan(btc_sma200[i]) and not np.isnan(btc_sma200[i - 20]):
            btc_slope[dt] = bool(btc_sma200[i] > btc_sma200[i - 20])
    # regime day shares within window
    shares = {"above200": float(np.mean([btc_above.get(d, False) for d in dates])),
              "above200_and_rising": float(np.mean([btc_above.get(d, False) and btc_slope.get(d, False) for d in dates]))}
    out = {"window": [dates[0], dates[-1]], "btc_regime_day_share": shares, "variants": {}, "baseline": {}}

    def run_weights(wfun):
        eq = {}
        crm = {}
        turnover = 0.0
        for c in core.COINS:
            d = mk_[c]
            si, ei = d["idx"][START], d["idx"][END] + 1
            n = len(d["dates"])
            tg = core.shift_to_exec(core.v7_signal(d["c"]))
            w = np.zeros(n)
            for i in range(si, ei):
                w[i] = wfun(c, d, i, tg)
            r = core.run_weighted_coin(d, w, start_idx=si, end_idx=ei)
            eq[c] = r["eq"]
            crm[c] = r["cash_ratio"]
            turnover += r["turnover"]
        m = {}
        for label, coins in (("all10", core.COINS), ("majors3", core.MAJORS)):
            e = np.mean([eq[c] for c in coins], axis=0)
            cr = np.mean([crm[c] for c in coins], axis=0)
            mm = core.summary_metrics(e, dates, None, cr)
            m[label] = {k: mm[k] for k in ("cagr", "total_return", "mdd", "sharpe", "sortino", "calmar", "avg_cash")}
        m["total_turnover_all10"] = float(turnover)
        return m

    def prev_date(d, i):
        return d["dates"][i - 1]

    # baseline (weight 1 when signal)
    out["baseline"] = run_weights(lambda c, d, i, tg: float(tg[i]))

    def btc_ok(d, i):
        return btc_above.get(prev_date(d, i), False)

    def btc_ok_slope(d, i):
        pd = prev_date(d, i)
        return btc_above.get(pd, False) and btc_slope.get(pd, False)

    def vol20(d, i):
        if i < 25:
            return np.nan
        rr = d["c"][i - 21:i] / d["c"][i - 22:i - 1] - 1
        return float(rr.std(ddof=1) * math.sqrt(365))

    out["variants"]["btc200_filter"] = run_weights(lambda c, d, i, tg: float(tg[i] and btc_ok(d, i)))
    out["variants"]["btc200_slope_filter"] = run_weights(lambda c, d, i, tg: float(tg[i] and btc_ok_slope(d, i)))
    out["variants"]["btc200_half"] = run_weights(lambda c, d, i, tg: (1.0 if btc_ok(d, i) else 0.5) if tg[i] else 0.0)

    def vt(tv):
        def f(c, d, i, tg):
            if not tg[i]:
                return 0.0
            v = vol20(d, i)
            if np.isnan(v) or v <= 0:
                return 1.0
            return float(min(1.0, tv / v))
        return f
    out["variants"]["vol_target_60"] = run_weights(vt(0.60))
    out["variants"]["vol_target_40"] = run_weights(vt(0.40))
    out["variants"]["btc200_half_vol60"] = run_weights(
        lambda c, d, i, tg: (vt(0.60)(c, d, i, tg) * (1.0 if btc_ok(d, i) else 0.5)))
    out["hypothesis"] = "16) 시장 국면(200일선/변동성)에 따른 투자 비중 자동 조절"
    al.save_result("test16_regime_sizing", out)
    return out


# ------------------------------------------------------------------ 17. daily + 4h composite
def _build_4h(h):
    """Resample Bithumb 1h to KST-aligned 4h bars (00/04/08/12/16/20); only complete buckets."""
    idx = h["idx"]
    ts, o, hi, lo, cl = [], [], [], [], []
    dates = sorted(set(t[:10] for t in h["ts"]))
    from datetime import date as _d, timedelta
    for D in dates:
        for hh in (0, 4, 8, 12, 16, 20):
            keys = []
            ok = True
            for k in range(4):
                hr = hh + k
                dd = D
                if hr >= 24:
                    dd = (_d.fromisoformat(D) + timedelta(days=1)).isoformat()
                    hr -= 24
                key = f"{dd}T{hr:02d}:00:00"
                if key not in idx:
                    ok = False
                    break
                keys.append(key)
            if not ok:
                continue
            ids = [idx[k] for k in keys]
            ts.append(f"{D}T{hh:02d}:00:00")
            o.append(h["o"][ids[0]])
            hi.append(float(np.max(h["h"][ids])))
            lo.append(float(np.min(h["l"][ids])))
            cl.append(h["c"][ids[-1]])
    return {"ts": ts, "o": np.asarray(o), "h": np.asarray(hi), "l": np.asarray(lo), "c": np.asarray(cl)}


def test17():
    mk_ = al.mk()
    dates = al.common_dates(mk_, core.COINS, START, END)
    out = {"window": [dates[0], dates[-1]],
           "note": "빗썸 1시간봉을 KST 00/04/08/12/16/20 정렬 4시간봉으로 리샘플(4시간 모두 있는 봉만 사용, 결측 봉은 제외=보간 없음). 4h V7=4h 종가>SMA20 & RSI14>50. 체결은 다음 4h 봉 시가, 비용 동일(4bp+5bp).",
           "coverage": {}, "variants": {}}
    hourly = {c: core.load_hourly(c) for c in core.COINS}
    bars4 = {c: _build_4h(hourly[c]) for c in core.COINS}
    for c in core.COINS:
        out["coverage"][c] = {"n_4h_bars": len(bars4[c]["ts"]), "first": bars4[c]["ts"][0] if bars4[c]["ts"] else None,
                              "last": bars4[c]["ts"][-1] if bars4[c]["ts"] else None}
    # daily signals
    dsig = {c: core.v7_signal(mk_[c]["c"]) for c in core.COINS}  # at close of day D
    didx = {c: mk_[c]["idx"] for c in core.COINS}

    variants = ("4h_only", "daily_AND_4h", "daily_gate_4h_entry")
    res = {v: {} for v in variants}
    for c in core.COINS:
        b4 = bars4[c]
        n4 = len(b4["ts"])
        s4 = core.v7_signal(b4["c"])
        s20 = core.sma(b4["c"], 20)
        r14 = core.rsi_wilder(b4["c"], 14)
        with np.errstate(invalid="ignore"):
            sig4 = (b4["c"] > s20) & (r14 > 50)
        # daily state in force during bar (D,h) = sig of daily bar D-1
        dstate = np.zeros(n4, dtype=bool)
        for t in range(n4):
            D = b4["ts"][t][:10]
            j = didx[c].get(D)
            if j is not None and j - 1 >= 0:
                dstate[t] = bool(dsig[c][j - 1])
        # index range in 4h bars for the window: start at first bar with ts >= START
        t0 = next(t for t in range(n4) if b4["ts"][t][:10] >= START)
        t1 = next((t for t in range(n4) if b4["ts"][t][:10] > END), n4)
        # targets decided at previous bar close, executed at this bar open
        prev_s4 = np.zeros(n4, dtype=bool)
        prev_s4[1:] = sig4[:-1]
        prev_dstate = np.zeros(n4, dtype=bool)
        prev_dstate[1:] = dstate[:-1]

        def run_target(tg):
            # binary on 4h grid
            sub = {"o": b4["o"], "c": b4["c"], "dates": b4["ts"], "coin": c}
            return core.run_binary(sub, tg, start_idx=t0, end_idx=t1)

        r = {}
        r["4h_only"] = run_target(prev_s4)
        r["daily_AND_4h"] = run_target(prev_s4 & prev_dstate)
        # state machine: flat -> enter if dstate & sig4 ; holding -> exit if not dstate
        tg = np.zeros(n4, dtype=bool)
        hold = False
        for t in range(t0, t1):
            if t > t0:
                j = t - 1
                if not hold:
                    if prev_dstate[t] and prev_s4[t]:
                        hold = True
                else:
                    if not prev_dstate[t]:
                        hold = False
            tg[t] = hold
        r["daily_gate_4h_entry"] = run_target(tg)
        # downsample to daily: equity after the last 4h bar whose START date == D (the 20:00 bucket closes at D+1 00:00)
        for v in variants:
            eqd = {}
            lastval = 1.0
            arr = r[v]["eq"]
            for t in range(t0, t1):
                eqd[b4["ts"][t][:10]] = float(arr[t - t0])
            res[v][c] = eqd

    for v in variants:
        eq_al = {}
        for c in core.COINS:
            eqd = res[v][c]
            arr = []
            last = 1.0
            for D in dates:
                if D in eqd:
                    last = eqd[D]
                arr.append(last)
            eq_al[c] = np.asarray(arr)
        e10 = np.mean([eq_al[c] for c in core.COINS], axis=0)
        e3 = np.mean([eq_al[c] for c in core.MAJORS], axis=0)
        m10 = core.summary_metrics(e10, dates)
        m3 = core.summary_metrics(e3, dates)
        out["variants"][v] = {"all10": {k: m10[k] for k in ("cagr", "total_return", "mdd", "sharpe", "sortino", "calmar")},
                              "majors3": {k: m3[k] for k in ("cagr", "mdd", "sharpe", "calmar")}}
        out["variants"][v]["per_coin_cagr"] = {c: core.summary_metrics(eq_al[c], dates)["cagr"] for c in core.COINS}

    # baseline daily V7 for reference
    sl = {c: al.run_sleeve(mk_, c, START, END) for c in core.COINS}
    b10, _ = al.basket_metrics(sl, core.COINS)
    b3, _ = al.basket_metrics(sl, core.MAJORS)
    out["baseline_daily"] = {"all10": {k: b10[k] for k in ("cagr", "total_return", "mdd", "sharpe", "sortino", "calmar")},
                             "majors3": {k: b3[k] for k in ("cagr", "mdd", "sharpe", "calmar")}}
    # trade counts (approx from 4h runs)
    al.save_result("test17_daily_plus_4h", out)
    return out


# ------------------------------------------------------------------ 18. coin characteristics
def test18():
    mk_ = al.mk()
    dates = al.common_dates(mk_, core.COINS, START, END)
    sl = {c: al.run_sleeve(mk_, c, START, END) for c in core.COINS}
    out = {"window": [dates[0], dates[-1]], "per_coin": {}}
    for c in core.COINS:
        d = mk_[c]
        si, ei = d["idx"][START], d["idx"][END] + 1
        cl = d["c"][si:ei]
        HI, LO, CC = d["h"][si:ei], d["l"][si:ei], d["c"][si:ei]
        val = d["val"][si:ei]
        ret = cl[1:] / cl[:-1] - 1
        adx = core.adx(HI, LO, CC, 14)
        adx_a = adx[~np.isnan(adx)]
        sma20 = core.sma(CC, 20)
        above = cl > sma20
        # variance ratio VR(5): Var(5d)/ (5 Var(1d)) - trend persistence
        r5 = cl[5:] / cl[:-5] - 1
        vr5 = float(np.var(r5) / (5 * np.var(ret))) if np.var(ret) > 0 else None
        # lag1 autocorrelation of daily returns
        ac1 = float(np.corrcoef(ret[1:], ret[:-1])[0, 1])
        # trend persistence: fraction of days where 20d return sign persists to next 20d
        r20 = cl[20:] / cl[:-20] - 1
        same_sign = float(np.mean(np.sign(r20[20:]) == np.sign(r20[:-20])))
        bh_ret = cl[-1] / cl[0] - 1
        bh_mdd = core.max_drawdown(cl)
        m = core.summary_metrics(sl[c]["eq"], sl[c]["dates"], sl[c]["trades"], 1 - sl[c]["pos"].astype(float))
        # pareto
        trs = sl[c]["trades"]
        logs = sorted([math.log(1 + t["ret"]) for t in trs if 1 + t["ret"] > 0], reverse=True)
        totlog = sum(logs)
        top10 = sum(logs[:max(1, int(len(trs) * 0.10))]) / totlog if totlog else None
        out["per_coin"][c] = {
            "median_daily_value_krw": float(np.median(val)),
            "log10_median_value": float(np.log10(max(1.0, np.median(val)))),
            "vol_annual": float(ret.std(ddof=1) * math.sqrt(365)),
            "mean_adx14": float(adx_a.mean()) if len(adx_a) else None,
            "frac_days_adx_gt25": float((adx_a > 25).mean()) if len(adx_a) else None,
            "variance_ratio_5d": vr5, "autocorr_lag1": ac1, "r20_sign_persistence": same_sign,
            "frac_days_above_sma20": float(np.mean(above[~np.isnan(sma20)])),
            "bh_return": float(bh_ret), "bh_mdd": float(bh_mdd),
            "v7_cagr": m["cagr"], "v7_mdd": m["mdd"], "v7_sharpe": m["sharpe"], "v7_calmar": m["calmar"],
            "v7_trades": m["trades"], "win_rate": m["win_rate"], "payoff": m["payoff"],
            "profit_factor": m["profit_factor"], "expectancy": m["expectancy"],
            "avg_hold_days": m["avg_hold_days"], "avg_hold_win": m["avg_hold_win"], "avg_hold_loss": m["avg_hold_loss"],
            "top10pct_log_share": top10,
            "max_consec_losses": m["max_consec_losses"],
        }
    # cross-coin correlations between characteristics and V7 performance
    keys = ["log10_median_value", "vol_annual", "mean_adx14", "variance_ratio_5d", "r20_sign_persistence",
            "frac_days_above_sma20", "bh_return"]
    corr = {}
    for k in keys:
        xs = np.array([out["per_coin"][c][k] for c in core.COINS], dtype=float)
        for tgt in ("v7_cagr", "v7_sharpe", "v7_mdd"):
            ys = np.array([out["per_coin"][c][tgt] for c in core.COINS], dtype=float)
            corr[f"{k}__{tgt}"] = float(np.corrcoef(xs, ys)[0, 1])
    out["cross_coin_corr"] = corr
    al.save_result("test18_coin_characteristics", out)
    return out


# ------------------------------------------------------------------ 19. allocation schemes
def test19():
    mk_ = al.mk()
    dates = al.common_dates(mk_, core.COINS, START, END)
    T = len(dates)
    tg = {}
    for c in core.COINS:
        d = mk_[c]
        arr = core.shift_to_exec(core.v7_signal(d["c"]))
        tg[c] = np.array([bool(arr[d["idx"][dt]]) for dt in dates])

    def run_mode(coins, mode):
        N = len(coins)

        def wf(c, i, dt):
            act = [x for x in coins if tg[x][i]]
            if not act or c not in act:
                return 0.0
            if mode == "dyn_equal":
                return 1.0 / len(act)
            if mode == "fixed_1overN":
                return 1.0 / N
            if mode == "event_equal":
                return 1.0 / len(act)
            if mode == "half_signal":  # 0.5 * dyn
                return 0.5 / len(act)
            return 0.0

        if mode == "event_equal":
            r = core.run_portfolio_event(mk_, coins, wf, dates)
        else:
            r = core.run_portfolio(mk_, coins, wf, dates)
        m = core.summary_metrics(r["eq"], dates, None, r["cash_ratio"])
        return {"cagr": m["cagr"], "total_return": m["total_return"], "mdd": m["mdd"], "sharpe": m["sharpe"],
                "sortino": m["sortino"], "calmar": m["calmar"], "vol": m["vol_annual"], "avg_cash": m["avg_cash"],
                "turnover": r["turnover"], "cost_drag": r.get("cost", None), "events": r.get("events")}

    out = {"window": [dates[0], dates[-1]], "all10": {}, "majors3": {}}
    for group, coins in (("all10", core.COINS), ("majors3", core.MAJORS)):
        sl = {c: al.run_sleeve(mk_, c, START, END) for c in coins}
        bm, _ = al.basket_metrics(sl, coins)
        out[group]["A_independent_sleeves"] = {"cagr": bm["cagr"], "total_return": bm["total_return"], "mdd": bm["mdd"],
                                               "sharpe": bm["sharpe"], "sortino": bm["sortino"], "calmar": bm["calmar"],
                                               "avg_cash": bm["avg_cash"], "trades": bm["trades"]}
        for mode in ("dyn_equal", "event_equal", "fixed_1overN"):
            out[group][f"{mode}"] = run_mode(coins, mode)
    # signal-days distribution: how many coins active simultaneously
    act_counts = np.array([sum(1 for c in core.COINS if tg[c][i]) for i in range(T)])
    out["active_count_distribution"] = {str(k): float((act_counts == k).mean()) for k in range(11)}
    out["avg_active"] = float(act_counts.mean())
    out["note"] = ("A=독립 슬리브 10개(각 1/10 자본, 리밸런싱 없음) / dyn_equal=통합계좌, 신호 뜬 종목에 전액을 균등 배분(매일 리밸런싱) / "
                   "event_equal=통합계좌, 활성 종목 집합이 바뀔 때만 균등 재배분(변동 없으면 보유 유지) / fixed_1overN=통합계좌, 매일 활성 종목에 1/N씩 고정 배분(나머지 현금).")
    al.save_result("test19_allocation", out)
    return out


# ------------------------------------------------------------------ 20. risk of ruin / VaR / CVaR
def test20():
    mk_ = al.mk()
    dates = al.common_dates(mk_, core.COINS, START, END)
    sl = {c: al.run_sleeve(mk_, c, START, END) for c in core.COINS}
    out = {"window": [dates[0], dates[-1]], "portfolios": {}}

    def var_cvar(x, p):
        x = np.asarray(x, dtype=float)
        q = float(np.percentile(x, p))
        tail = x[x <= q]
        return {"var": q, "cvar": float(tail.mean()) if len(tail) else None, "n_tail": int(len(tail))}

    for label, coins in (("all10", core.COINS), ("majors3", core.MAJORS)):
        b = al.basket(sl, coins)
        eq = b["eq"]
        m = core.summary_metrics(eq, dates, b["trades"], b["cash_ratio"])
        r = eq[1:] / eq[:-1] - 1
        # 7d, 30d returns
        r7 = eq[7:] / eq[:-7] - 1
        r30 = eq[30:] / eq[:-30] - 1
        # worst drawdowns list
        peak = np.maximum.accumulate(eq)
        dd = eq / peak - 1
        # find max dd episodes
        o = {
            "cagr": m["cagr"], "mdd": m["mdd"], "sharpe": m["sharpe"], "calmar": m["calmar"],
            "max_consec_losses_all_trades_chr": None,
            "max_dd_duration_days": m["dd_duration_days"],
            "current_dd": float(dd[-1]),
            "var_cvar_daily": {"95": var_cvar(r, 5), "99": var_cvar(r, 1)},
            "var_cvar_7d": {"95": var_cvar(r7, 5), "99": var_cvar(r7, 1)},
            "var_cvar_30d": {"95": var_cvar(r30, 5), "99": var_cvar(r30, 1)},
            "worst_daily": float(r.min()), "worst_7d": float(r7.min()), "worst_30d": float(r30.min()),
            "worst_day_date": dates[1:][int(np.argmin(r))],
        }
        # consecutive losing trades in exit-date order (all coins)
        ts = sorted(b["trades"], key=lambda t: (t["exit_date"], t["coin"]))
        cur = mx = 0
        for t in ts:
            if t["ret"] <= 0:
                cur += 1
                mx = max(mx, cur)
            else:
                cur = 0
        o["max_consec_losses_all_trades_chr"] = mx
        # per-coin consecutive losses
        o["max_consec_losses_per_coin"] = {}
        for c in coins:
            mm = core.trade_stats(sl[c]["trades"])
            o["max_consec_losses_per_coin"][c] = mm.get("max_consec_losses")
        # daily losing streaks
        dn = (r < 0).astype(int)
        cur = mx = 0
        for x in dn:
            cur = cur + 1 if x else 0
            mx = max(mx, cur)
        o["max_consec_losing_days"] = mx
        # drawdown episodes >= 10%
        episodes = []
        in_dd = False
        start_i = 0
        trough_i = 0
        for i in range(len(eq)):
            if dd[i] < 0 and not in_dd:
                in_dd = True
                start_i = i - 1 if i > 0 else 0
                trough_i = i
            elif in_dd:
                if dd[i] < dd[trough_i]:
                    trough_i = i
                if dd[i] >= 0:
                    episodes.append({"peak_date": dates[start_i], "trough_date": dates[trough_i],
                                     "peak_date_recovery": dates[i], "depth": float(dd[trough_i]),
                                     "days_to_recover": core._dates_diff_days(dates[start_i], dates[i])})
                    in_dd = False
        if in_dd:
            episodes.append({"peak_date": dates[start_i], "trough_date": dates[trough_i], "peak_date_recovery": None,
                             "depth": float(dd[trough_i]), "days_to_recover": None})
        episodes.sort(key=lambda e: e["depth"])
        o["worst_drawdown_episodes"] = episodes[:5]
        o["n_drawdowns_gt20pct"] = sum(1 for e in episodes if e["depth"] <= -0.2)
        o["n_drawdowns_gt30pct"] = sum(1 for e in episodes if e["depth"] <= -0.3)
        o["time_in_drawdown_share"] = float((dd < -0.001).mean())
        # historical 6M/1Y loss probability from rolling windows
        rw = core.rolling_windows(eq, dates, (180, 365))
        o["historical_6m_loss_prob"] = rw["180"]["prob_negative"]
        o["historical_1y_loss_prob"] = rw["365"]["prob_negative"]
        o["historical_6m_worst"] = rw["180"]["return_min"]
        o["historical_1y_worst"] = rw["365"]["return_min"]
        out["portfolios"][label] = o
    # bootstrap-based risk (from test06 results if present)
    t6 = al.load_result("test06_bootstrap")
    if t6:
        out["bootstrap_risk"] = {k: {"prob_mdd_le_25": t6[k]["prob"]["mdd_le_25"], "prob_mdd_le_35": t6[k]["prob"]["mdd_le_35"],
                                     "6m_loss_prob": t6[k]["6m"]["loss_prob_window"], "6m_loss_gt20": t6[k]["6m"]["loss_gt20_prob"],
                                     "6m_loss_gt30": t6[k]["6m"]["loss_gt30_prob"], "1y_loss_prob": t6[k]["1y"]["loss_prob_window"],
                                     "1y_loss_gt20": t6[k]["1y"]["loss_gt20_prob"], "1y_loss_gt30": t6[k]["1y"]["loss_gt30_prob"],
                                     "cagr_p5": t6[k]["cagr"]["p5"], "cagr_p25": t6[k]["cagr"]["p25"],
                                     "mdd_p5": t6[k]["mdd"]["p5"], "mdd_p25": t6[k]["mdd"]["p25"]}
                                for k in ("all10", "majors3")}
        out["risk_of_ruin_note"] = ("RoR/계좌 손실 위험은 10만 회 블록부트스트랩 분포 기준: MDD≤-25%/≤-35% 확률, 6개월/1년 손실 확률 및 -20%/-30% 이하 손실 확률, "
                                    "CAGR p5/p25, MDD p5/p25. 파산확률(계좌 0)은 롱온리+현금 구조상 거래비용으로만 발생 가능해 실질 0에 가깝다.")
    al.save_result("test20_risk", out)
    return out


if __name__ == "__main__":
    which = sys.argv[1:] or ["16", "17", "18", "19", "20"]
    for w in which:
        print("=== test", w, flush=True)
        {"16": test16, "17": test17, "18": test18, "19": test19, "20": test20}[w]()
