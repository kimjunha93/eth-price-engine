#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""V7 deep audit — tests 11..15 (cross-exchange, walk-forward, hypotheses 13-15)."""
import math
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import core  # noqa
import audit_lib as al  # noqa

START, END = core.COMMON_START, core.END_DATE


# ------------------------------------------------------------------ 11. cross-exchange
def test11():
    b = al.mk()
    u = core.load_daily(os.path.join(al.BASE, "data", "upbit_daily.csv"))
    n = core.load_daily(os.path.join(al.BASE, "data", "binance_daily.csv"))
    mkts = {"bithumb": b, "upbit": u, "binance": n}
    dates = al.common_dates(b, core.COINS, START, END)
    out = {"window": [dates[0], dates[-1]],
           "note": "빗썸 일봉은 00:00 KST 마감, 업비트·바이낸스 일봉은 09:00 KST 마감(바이낸스는 UTC 00:00 기준 라벨). 같은 날짜 라벨을 같은 날로 맞춰 비교했고, 9시간 위상차 영향은 shift 검정으로 별도 확인.",
           "common_window": {}, "per_coin_full_overlap": {}, "signal_agreement": {}, "return_corr": {}, "price_corr": {}}

    # (a) common window 10-coin basket on each exchange
    sleeve_eq = {}
    for name, m in mkts.items():
        sl = {}
        per = {}
        for c in core.COINS:
            if c not in m:
                continue
            d = m[c]
            if START not in d["idx"] or END not in d["idx"]:
                continue
            r = al.run_sleeve(m, c, START, END)
            sl[c] = r
            mm = core.summary_metrics(r["eq"], r["dates"], r["trades"], 1 - r["pos"].astype(float))
            per[c] = {k: mm[k] for k in ("cagr", "mdd", "sharpe", "calmar", "trades", "win_rate", "payoff", "avg_cash")}
        out["common_window"][name] = {
            "n_coins": len(sl),
            "all10": {k: v for k, v in al.basket_metrics(sl, list(sl.keys()))[0].items()
                      if k in ("cagr", "total_return", "mdd", "sharpe", "sortino", "calmar", "trades", "win_rate", "payoff", "avg_cash")},
            "majors3": {k: v for k, v in al.basket_metrics(sl, core.MAJORS)[0].items()
                        if k in ("cagr", "total_return", "mdd", "sharpe", "calmar", "trades", "win_rate", "payoff")},
            "per_coin": per,
        }
        sleeve_eq[name] = {c: sl[c]["eq"] for c in sl}

    # (b) per-coin full overlap of all three exchanges
    for c in core.COINS:
        per = {}
        firsts = {}
        for name, m in mkts.items():
            if c not in m:
                continue
            d = m[c]
            s0 = d["dates"][0]
            firsts[name] = s0
        s0 = max(firsts.values()) if len(firsts) == 3 else None
        if not s0:
            continue
        for name, m in mkts.items():
            d = m[c]
            if s0 not in d["idx"]:
                continue
            r = al.run_sleeve(m, c, s0, END)
            mm = core.summary_metrics(r["eq"], r["dates"], r["trades"], 1 - r["pos"].astype(float))
            per[name] = {"start": s0, "cagr": mm["cagr"], "mdd": mm["mdd"], "sharpe": mm["sharpe"],
                         "trades": mm["trades"], "win_rate": mm["win_rate"], "payoff": mm["payoff"],
                         "total_return": mm["total_return"]}
        out["per_coin_full_overlap"][c] = per

    # (c) signal agreement & return correlation (pairwise)
    def sig_by_date(m, c):
        d = m[c]
        s = core.v7_signal(d["c"])  # at close of that date label
        return {dt: bool(s[i]) for i, dt in enumerate(d["dates"])}

    pairs = [("bithumb", "upbit"), ("bithumb", "binance"), ("upbit", "binance")]
    for a, bb in pairs:
        agree_all = []
        corr_all = []
        pc_all = []
        per = {}
        for c in core.COINS:
            if c not in mkts[a] or c not in mkts[bb]:
                continue
            sa, sb = sig_by_date(mkts[a], c), sig_by_date(mkts[bb], c)
            common = sorted(set(sa) & set(sb))
            common = [x for x in common if x >= START]
            if not common:
                continue
            ag = float(np.mean([sa[x] == sb[x] for x in common]))
            agree_all.append(ag)
            # V7 sleeve daily returns aligned
            ra = al.run_sleeve(mkts[a], c, common[0], common[-1])
            rb = al.run_sleeve(mkts[bb], c, common[0], common[-1])
            da = {dt: ra["eq"][i] for i, dt in enumerate(ra["dates"])}
            db = {dt: rb["eq"][i] for i, dt in enumerate(rb["dates"])}
            dts = [x for x in common if x in da and x in db]
            va = np.array([da[x] for x in dts])
            vb = np.array([db[x] for x in dts])
            ea = va[1:] / va[:-1] - 1
            eb = vb[1:] / vb[:-1] - 1
            corr = float(np.corrcoef(ea, eb)[0, 1]) if ea.std() > 0 and eb.std() > 0 else None
            corr_all.append(corr)
            # price return correlation
            pa = mkts[a][c]
            pb = mkts[bb][c]
            ca = {dt: pa["c"][i] for i, dt in enumerate(pa["dates"])}
            cb = {dt: pb["c"][i] for i, dt in enumerate(pb["dates"])}
            dts2 = [x for x in dts if x in ca and x in cb]
            xa = np.array([ca[x] for x in dts2])
            xb = np.array([cb[x] for x in dts2])
            pc = float(np.corrcoef(xa[1:] / xa[:-1] - 1, xb[1:] / xb[:-1] - 1)[0, 1])
            pc_all.append(pc)
            per[c] = {"signal_agree": ag, "v7_return_corr": corr, "price_return_corr": pc}
        out["signal_agreement"][f"{a}_vs_{bb}"] = {"mean": float(np.mean(agree_all)), "per_coin": per}
        out["return_corr"][f"{a}_vs_{bb}"] = float(np.nanmean(corr_all))
        out["price_corr"][f"{a}_vs_{bb}"] = float(np.nanmean(pc_all))

    # (d) phase-shift sensitivity: shift Binance date labels by -1 day and re-run the basket
    for shift_days, tag in ((-1, "binance_shift_minus1d"), (1, "binance_shift_plus1d")):
        sl = {}
        for c in core.COINS:
            d = n[c]
            d2 = dict(d)
            # shift = relabel: new dates = old dates + shift days
            from datetime import date as _date, timedelta
            nd = [(_date.fromisoformat(x) + timedelta(days=shift_days)).isoformat() for x in d["dates"]]
            d2["dates"] = nd
            d2["idx"] = {x: i for i, x in enumerate(nd)}
            if START not in d2["idx"] or END not in d2["idx"]:
                continue
            r = al.run_sleeve(n, c, START, END, bars=None) if False else None
            si, ei = d2["idx"][START], d2["idx"][END] + 1
            tg = core.shift_to_exec(core.v7_signal(d2["c"]))
            rr = core.run_binary(d2, tg, start_idx=si, end_idx=ei)
            sl[c] = rr
        if sl:
            m10, _ = al.basket_metrics(sl, list(sl.keys()))
            out["common_window"][tag] = {"all10": {k: m10[k] for k in ("cagr", "mdd", "sharpe", "trades")}}
    al.save_result("test11_cross_exchange", out)
    return out


# ------------------------------------------------------------------ 12. walk-forward
def test12():
    mk_ = al.mk()
    smas = [10, 15, 20, 25, 30, 40, 50, 60]
    rsis = [40, 45, 50, 55, 60]
    combos = [(k, r) for k in smas for r in rsis]
    out = {"grid": {"sma": smas, "rsi": rsis}, "portfolio_wf": {}, "coin_wf": {}, "rule_wf": {}}

    # ---------- A. portfolio-level WF on common window (10-coin equal sleeves)
    dates = al.common_dates(mk_, core.COINS, START, END)
    T = len(dates)
    eqs = {}
    for (k, r) in combos:
        sl = {}
        for c in core.COINS:
            d = mk_[c]
            si, ei = d["idx"][START], d["idx"][END] + 1
            tg = core.shift_to_exec(core.v7_signal(d["c"], sma_k=k, rsi_k=14, rsi_th=r))
            sl[c] = core.run_binary(d, tg, start_idx=si, end_idx=ei)
        eqs[f"{k}_{r}"] = np.mean([sl[c]["eq"] for c in core.COINS], axis=0)

    def sharpe_of(eq, i0, i1):
        seg = eq[i0:i1 + 1]
        if len(seg) < 5:
            return None
        rr = seg[1:] / seg[:-1] - 1
        sd = rr.std(ddof=1)
        return float(rr.mean() / sd * math.sqrt(365)) if sd > 0 else None

    def ret_mdd(eq, i0, i1):
        seg = eq[i0:i1 + 1]
        return float(seg[-1] / seg[0] - 1), float(core.max_drawdown(seg))

    years = [2024, 2025, 2026]
    res_by_mode = {}
    for mode in ("expanding", "rolling2y"):
        rows = []
        chain = 1.0
        chain_fixed = 1.0
        for y in years:
            i_start = next(i for i, x in enumerate(dates) if x >= f"{y}-01-01")
            i_end = next((i for i, x in enumerate(dates) if x > f"{y}-12-31"), T) - 1
            # train indices
            if mode == "expanding":
                tr0 = 0
            else:
                tr0 = next((i for i, x in enumerate(dates) if x >= f"{y-2}-01-01"), 0)
            best, best_s = None, -1e9
            for k, r in combos:
                s = sharpe_of(eqs[f"{k}_{r}"], tr0, i_start - 1)
                if s is not None and s > best_s:
                    best_s, best = s, (k, r)
            eqb = eqs[f"{best[0]}_{best[1]}"]
            rt, mdd = ret_mdd(eqb, i_start, i_end)
            rt_f, mdd_f = ret_mdd(eqs["20_50"], i_start, i_end)
            chain *= (1 + rt)
            chain_fixed *= (1 + rt_f)
            rows.append({"year": y, "train_from": dates[tr0], "train_to": dates[i_start - 1], "chosen": list(best),
                         "train_sharpe": best_s, "test_return": rt, "test_mdd": mdd,
                         "fixed_20_50_return": rt_f, "fixed_20_50_mdd": mdd_f,
                         "oracle_best_ret": None})
        span_years = (core._dates_diff_days(f"{years[0]}-01-01", dates[-1])) / 365.25
        res_by_mode[mode] = {"years": rows, "chained_return": chain - 1.0, "chained_cagr": chain ** (1 / span_years) - 1,
                             "fixed_chained_return": chain_fixed - 1.0,
                             "fixed_chained_cagr": chain_fixed ** (1 / span_years) - 1}
    out["portfolio_wf"] = res_by_mode
    # always-chosen param frequency
    freq = {}
    for mode, v in res_by_mode.items():
        for r in v["years"]:
            freq[f"{mode}:{r['chosen'][0]}_{r['chosen'][1]}"] = freq.get(f"{mode}:{r['chosen'][0]}_{r['chosen'][1]}", 0) + 1
    out["chosen_freq"] = freq

    # ---------- B. per-coin WF (BTC, ETH full history)
    for c in ("BTC", "ETH", "XRP", "BCH"):
        d = mk_[c]
        n = len(d["dates"])
        eqc = {}
        for (k, r) in combos:
            tg = core.shift_to_exec(core.v7_signal(d["c"], sma_k=k, rsi_k=14, rsi_th=r))
            rr = core.run_binary(d, tg, start_idx=0)
            eqc[f"{k}_{r}"] = rr["eq"]
        dts = d["dates"]
        first_year = int(dts[0][:4]) + 3
        ylist = list(range(first_year, 2027))
        res = {}
        for mode in ("expanding", "rolling3y"):
            rows = []
            chain = 1.0
            chain_fixed = 1.0
            for y in ylist:
                i_start = next((i for i, x in enumerate(dts) if x >= f"{y}-01-01"), None)
                if i_start is None:
                    break
                i_end = next((i for i, x in enumerate(dts) if x > f"{y}-12-31"), n) - 1
                tr0 = 0 if mode == "expanding" else next((i for i, x in enumerate(dts) if x >= f"{y-3}-01-01"), 0)
                if i_start - tr0 < 200:
                    continue
                best, best_s = None, -1e9
                for k, r in combos:
                    s = sharpe_of(eqc[f"{k}_{r}"], tr0, i_start - 1)
                    if s is not None and s > best_s:
                        best_s, best = s, (k, r)
                rt, mdd = ret_mdd(eqc[f"{best[0]}_{best[1]}"], i_start, i_end)
                rt_f, mdd_f = ret_mdd(eqc["20_50"], i_start, i_end)
                chain *= (1 + rt)
                chain_fixed *= (1 + rt_f)
                rows.append({"year": y, "chosen": list(best), "test_return": rt, "test_mdd": mdd,
                             "fixed_return": rt_f, "fixed_mdd": mdd_f})
            if rows:
                span = core._dates_diff_days(rows[0]["year"] and f"{rows[0]['year']}-01-01" or dts[0], dts[-1]) / 365.25
                res[mode] = {"years": rows, "chained_return": chain - 1.0, "chained_cagr": chain ** (1 / span) - 1,
                             "fixed_chained_return": chain_fixed - 1.0, "fixed_chained_cagr": chain_fixed ** (1 / span) - 1,
                             "n_years": len(rows)}
        out["coin_wf"][c] = res

    # ---------- C. rule-level WF: choose among dynamic rule schemes from test05 using trailing window
    t5 = al.load_result("test05_dynamic_selection")
    if t5 and "scheme_daily_eq" in t5:
        deq = {k: np.asarray(v) for k, v in t5["scheme_daily_eq"].items()}
        for base_name, base_eq in (("fixed10", None), ("majors3", None)):
            pass
        all_names = list(deq)
        rows = []
        chain = 1.0
        chain_fixed = 1.0
        for y in (2025, 2026):
            i_start = next(i for i, x in enumerate(dates) if x >= f"{y}-01-01")
            i_end = next((i for i, x in enumerate(dates) if x > f"{y}-12-31"), T) - 1
            best, best_s = None, -1e9
            for nm in all_names:
                s = sharpe_of(deq[nm], 0, i_start - 1)
                if s is not None and s > best_s:
                    best_s, best = s, nm
            rt, mdd = ret_mdd(deq[best], i_start, i_end)
            # fixed 10 baseline for same year
            sl_fixed = {c: al.run_sleeve(mk_, c, START, END) for c in core.COINS}
            eq_fixed = np.mean([sl_fixed[c]["eq"] for c in core.COINS], axis=0)
            rt_f, mdd_f = ret_mdd(eq_fixed, i_start, i_end)
            chain *= (1 + rt)
            chain_fixed *= (1 + rt_f)
            rows.append({"year": y, "chosen": best, "train_sharpe": best_s, "test_return": rt, "test_mdd": mdd,
                         "fixed10_return": rt_f, "fixed10_mdd": mdd_f})
        span = core._dates_diff_days("2025-01-01", dates[-1]) / 365.25
        out["rule_wf"] = {"years": rows, "chained_return": chain - 1.0, "chained_cagr": chain ** (1 / span) - 1,
                          "fixed_chained_return": chain_fixed - 1.0}

    # ---------- D. recent-period reading (NOT unused sample)
    d = mk_["BTC"]
    out["recent_period_note"] = "2025-01-01~2026-12-18는 이전 연구에서 이미 쓰인 기간 → '미사용(OOS)' 표본 아님."
    out["recent_period_fixed10"] = core.summary_metrics(
        np.mean([al.run_sleeve(mk_, c, "2025-01-01", END)["eq"] for c in core.COINS], axis=0),
        [x for x in dates if x >= "2025-01-01"])
    out["recent_period_majors3"] = core.summary_metrics(
        np.mean([al.run_sleeve(mk_, c, "2025-01-01", END)["eq"] for c in core.MAJORS], axis=0),
        [x for x in dates if x >= "2025-01-01"])
    al.save_result("test12_walkforward", out)
    return out


# ------------------------------------------------------------------ hypothesis helpers
def _base_sig(d):
    return core.v7_signal(d["c"])


def _stateful_targets(sig, exit_flags, n):
    """Generic state machine: in position if entered on sig and no exit flag; sig & exit indexed at close day j."""
    tgt = np.zeros(n, dtype=bool)
    holding = False
    for i in range(1, n):
        j = i - 1
        if not holding:
            if sig[j]:
                holding = True
        else:
            if exit_flags[j]:
                holding = False
        tgt[i] = holding
    return tgt


def _eval_variants(variants):
    """variants: {name: {coin: target_bool_array}} -> metrics for all10 and majors3 + per-coin deltas."""
    mk_ = al.mk()
    dates = al.common_dates(mk_, core.COINS, START, END)
    base_targets = {c: core.shift_to_exec(_base_sig(mk_[c])) for c in core.COINS}
    base_sl = {}
    for c in core.COINS:
        d = mk_[c]
        base_sl[c] = core.run_binary(d, base_targets[c], start_idx=d["idx"][START], end_idx=d["idx"][END] + 1)
    base10, _ = al.basket_metrics(base_sl, core.COINS)
    base3, _ = al.basket_metrics(base_sl, core.MAJORS)
    out = {"baseline": {"all10": {k: base10[k] for k in ("cagr", "mdd", "sharpe", "calmar", "trades", "win_rate", "payoff", "avg_cash")},
                        "majors3": {k: base3[k] for k in ("cagr", "mdd", "sharpe", "calmar", "trades", "win_rate", "payoff", "avg_cash")}},
           "variants": {}}
    for name, targets in variants.items():
        sl = {}
        per = {}
        for c in core.COINS:
            d = mk_[c]
            r = core.run_binary(d, targets[c], start_idx=d["idx"][START], end_idx=d["idx"][END] + 1)
            sl[c] = r
            mm = core.summary_metrics(r["eq"], r["dates"], r["trades"], 1 - r["pos"].astype(float))
            per[c] = {"cagr": mm["cagr"], "mdd": mm["mdd"], "sharpe": mm["sharpe"], "trades": mm["trades"]}
        m10, b10 = al.basket_metrics(sl, core.COINS)
        m3, _ = al.basket_metrics(sl, core.MAJORS)
        n_better = sum(1 for c in core.COINS if (per[c]["cagr"] or -9) > (al.basket_metrics({**base_sl}, [c])[0]["cagr"] if False else -9))
        out["variants"][name] = {
            "all10": {k: m10[k] for k in ("cagr", "total_return", "mdd", "sharpe", "sortino", "calmar", "trades", "win_rate", "payoff", "profit_factor", "avg_cash")},
            "majors3": {k: m3[k] for k in ("cagr", "mdd", "sharpe", "calmar", "trades", "win_rate", "payoff")},
            "per_coin": per,
            "delta_cagr": (m10["cagr"] - base10["cagr"]) if (m10["cagr"] is not None and base10["cagr"] is not None) else None,
            "delta_mdd": (m10["mdd"] - base10["mdd"]) if (m10["mdd"] is not None and base10["mdd"] is not None) else None,
            "delta_sharpe": (m10["sharpe"] - base10["sharpe"]) if (m10["sharpe"] is not None and base10["sharpe"] is not None) else None,
        }
        # improvement flag
        v = out["variants"][name]
        v["improved"] = bool(v["delta_cagr"] is not None and v["delta_cagr"] > 0 and v["delta_sharpe"] is not None and v["delta_sharpe"] > 0
                             and v["delta_mdd"] is not None and v["delta_mdd"] > -0.02)
    return out


# ------------------------------------------------------------------ 13. early entry
def test13():
    mk_ = al.mk()
    variants = {k: {} for k in ("rsi45", "sma10_20_rsi45", "ema20_50_rsi45", "close_sma10_rsi45", "sma15_rsi45")}
    for c in core.COINS:
        d = mk_[c]
        cl = d["c"]
        s20 = core.sma(cl, 20)
        s10 = core.sma(cl, 10)
        s15 = core.sma(cl, 15)
        e20 = core.ema(cl, 20)
        e50 = core.ema(cl, 50)
        r14 = core.rsi_wilder(cl, 14)
        with np.errstate(invalid="ignore"):
            variants["rsi45"][c] = core.shift_to_exec((cl > s20) & (r14 > 45))
            variants["sma10_20_rsi45"][c] = core.shift_to_exec((cl > s10) & (s10 > s20) & (r14 > 45))
            variants["ema20_50_rsi45"][c] = core.shift_to_exec((e20 > e50) & (cl > e20) & (r14 > 45))
            variants["close_sma10_rsi45"][c] = core.shift_to_exec((cl > s10) & (r14 > 45))
            variants["sma15_rsi45"][c] = core.shift_to_exec((cl > s15) & (r14 > 45))
    out = _eval_variants(variants)
    out["hypothesis"] = "13) 대세 상승장 초입 조기 진입: RSI/SMA 문턱을 낮추거나 단기선·EMA 교차로 선진입"
    al.save_result("test13_early_entry", out)
    return out


# ------------------------------------------------------------------ 14. exit hysteresis
def test14():
    mk_ = al.mk()
    names = ("confirm2", "buffer1", "buffer2", "buffer3", "rsi45_exit")
    variants = {k: {} for k in names}
    for c in core.COINS:
        d = mk_[c]
        cl = d["c"]
        n = len(cl)
        s20 = core.sma(cl, 20)
        r14 = core.rsi_wilder(cl, 14)
        with np.errstate(invalid="ignore"):
            sig = (cl > s20) & (r14 > 50)
            off = ~sig
            # confirm2: exit when off for 2 consecutive days
            ex2 = np.zeros(n, dtype=bool)
            ex2[1:] = off[1:] & off[:-1]
            variants["confirm2"][c] = _stateful_targets(sig, ex2, n)
            for b, nm in ((0.01, "buffer1"), (0.02, "buffer2"), (0.03, "buffer3")):
                exitf = np.zeros(n, dtype=bool)
                exitf = np.where(np.isnan(s20), False, cl < s20 * (1 - b))
                variants[nm][c] = _stateful_targets(sig, exitf, n)
            exitf45 = np.where(np.isnan(s20), False, (cl < s20) & (r14 < 45))
            variants["rsi45_exit"][c] = _stateful_targets(sig, exitf45, n)
    out = _eval_variants(variants)
    out["hypothesis"] = "14) 상승 추세 중 일시적 조정 청산 방지: 2일 연속 이탈 확인 / SMA 아래 버퍼 1~3% / RSI 45 하회 시에만 청산"
    al.save_result("test14_exit_hysteresis", out)
    return out


# ------------------------------------------------------------------ 15. re-entry on sharp rebound while in cash
def test15():
    mk_ = al.mk()
    names = ("rebound_3d5", "rebound_3d10", "rebound_1d5", "rsi_cross30", "rebound_3d5_exit_rsi45")
    variants = {k: {} for k in names}
    for c in core.COINS:
        d = mk_[c]
        cl = d["c"]
        n = len(cl)
        s20 = core.sma(cl, 20)
        r14 = core.rsi_wilder(cl, 14)
        with np.errstate(invalid="ignore"):
            sig = (cl > s20) & (r14 > 50)
            r3 = np.full(n, np.nan)
            r3[3:] = cl[3:] / cl[:-3] - 1
            r1 = np.full(n, np.nan)
            r1[1:] = cl[1:] / cl[:-1] - 1
            reb = {
                "rebound_3d5": r3 >= 0.05,
                "rebound_3d10": r3 >= 0.10,
                "rebound_1d5": r1 >= 0.05,
                "rsi_cross30": (r14 > 30) & (np.roll(r14, 1) <= 30),
                "rebound_3d5_exit_rsi45": r3 >= 0.05,
            }
            for nm in names:
                rb = np.where(np.isnan(r3 if nm != "rebound_1d5" else r1), False, reb[nm]) if nm != "rsi_cross30" else np.nan_to_num(reb[nm], nan=0).astype(bool)
                tgt = np.zeros(n, dtype=bool)
                state = 0  # 0 flat, 1 base, 2 rebound
                for i in range(1, n):
                    j = i - 1
                    if state == 0:
                        if sig[j]:
                            state = 1
                        elif rb[j]:
                            state = 2
                    elif state == 1:
                        if not sig[j]:
                            state = 0
                    else:  # rebound position
                        if nm == "rebound_3d5_exit_rsi45":
                            if (not np.isnan(s20[j])) and (cl[j] < s20[j] or r14[j] < 45):
                                state = 0
                        else:
                            if (not np.isnan(s20[j])) and cl[j] < s20[j]:
                                state = 0
                    tgt[i] = state != 0
                variants[nm][c] = tgt
    out = _eval_variants(variants)
    out["hypothesis"] = "15) 현금 보유 중 급반등 재진입: 3일 +5%/+10%, 1일 +5%, RSI 30 상향돌파. 리바운드 진입은 SMA20 이탈(또는 RSI45 하회) 시 청산"
    al.save_result("test15_rebound_reentry", out)
    return out


if __name__ == "__main__":
    which = sys.argv[1:] or ["11", "12", "13", "14", "15"]
    for w in which:
        print("=== test", w, flush=True)
        {"11": test11, "12": test12, "13": test13, "14": test14, "15": test15}[w]()
