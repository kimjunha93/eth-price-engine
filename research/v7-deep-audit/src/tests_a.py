#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""V7 deep audit — tests 1..5 (survivorship, slippage, rebalancing, 120 combos, dynamic selection)."""
import csv
import itertools
import json
import os
import sys
import urllib.request
import urllib.error

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import core  # noqa
import audit_lib as al  # noqa

START, END = core.COMMON_START, core.END_DATE


def _pool_market():
    """Load pool daily csv into the same structure as core.load_daily."""
    path = os.path.join(al.BASE, "data", "bithumb_pool_daily.csv")
    by = {}
    with open(path, encoding="utf-8") as f:
        for r in csv.DictReader(f):
            d = by.setdefault(r["coin"], {"dates": [], "o": [], "h": [], "l": [], "c": [], "v": [], "val": []})
            d["dates"].append(r["date"])
            d["o"].append(float(r["open"]))
            d["h"].append(float(r["high"]))
            d["l"].append(float(r["low"]))
            d["c"].append(float(r["close"]))
            d["v"].append(float(r["volume"]))
            d["val"].append(float(r["value_quote"]))
    out = {}
    for c, d in by.items():
        for k in ("o", "h", "l", "c", "v", "val"):
            d[k] = np.asarray(d[k], dtype=float)
        d["coin"] = c
        d["idx"] = {dt: i for i, dt in enumerate(d["dates"])}
        out[c] = d
    return out


# ------------------------------------------------------------------ 1. survivorship
def test01():
    mk_ = al.mk()
    mb = json.load(open(os.path.join(al.BASE, "data", "markets_bithumb.json"), encoding="utf-8"))
    krw_all = sorted(m["market"].split("-", 1)[1] for m in mb if m["market"].startswith("KRW-"))
    krw = set(krw_all)
    present = {c: c in krw for c in core.COINS}

    # delisted-ticker probes: Bithumb v1 public API
    probe_syms = ["XEM", "ZIL", "OMG", "STORJ", "HSR", "BTH", "INS", "MCO", "DASH", "XMR", "LTC", "REP", "GNT", "ICX"]
    probe = {}
    for t in probe_syms:
        if t in krw:
            probe[t] = "still_listed"
            continue
        url = f"https://api.bithumb.com/v1/candles/days?market=KRW-{t}&count=2"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "v7-deep-audit/1.0"})
            with urllib.request.urlopen(req, timeout=15) as r:
                body = r.read().decode("utf-8", "ignore")
            probe[t] = "code_not_found" if "Code not found" in body else body[:80]
        except Exception as e:  # noqa
            probe[t] = f"error:{e}"

    # ---- substitute: trade-value-based dynamic Top-10 universe (pool of current KRW coins)
    pool = _pool_market()
    stable = {"USDT", "FRAX", "USDC", "DAI"}
    pool_coins = [c for c in pool if c not in stable]
    dates = al.common_dates(mk_, core.COINS, START, END)

    # month starts
    first_days = [i for i in range(1, len(dates)) if dates[i][:7] != dates[i - 1][:7]]

    def month_sleeve_returns(sel_by_month):
        """Chain monthly independent sleeves: sel_by_month maps rebal index -> list of coins."""
        eq_daily = []
        trades_all = []
        cur_sel = None
        cur_month = None
        port = []  # daily portfolio values
        v = 1.0
        # iterate over months
        bounds = [0] + first_days + [len(dates)]
        comp = {}
        for k in range(len(bounds) - 1):
            a, b = bounds[k], bounds[k + 1]
            sel = sel_by_month[k]
            for c in sel:
                comp[c] = comp.get(c, 0) + 1
            curves = []
            for c in sel:
                d = pool[c]
                if dates[a] not in d["idx"] or dates[b - 1] not in d["idx"]:
                    continue
                si, ei = d["idx"][dates[a]], d["idx"][dates[b - 1]] + 1
                if ei - si < (b - a):
                    continue
                tg = core.shift_to_exec(core.v7_signal(d["c"]))
                r = core.run_binary(d, tg, start_idx=si, end_idx=ei)
                curves.append(r["eq"])
                trades_all.extend(r["trades"])
            if not curves:
                eq_daily.extend([v] * (b - a))
                continue
            m = np.mean(curves, axis=0)
            base = v
            for x in m:
                port.append(base * x)
            v = base * m[-1]
        return np.asarray(port), trades_all, comp

    # selection by trailing 30d mean KRW trade value, at last day of previous month
    sel_dyn = {}
    sel_fix = {}
    sel_mom = {}
    for k in range(len(bounds := [0] + first_days + [len(dates)]) - 1):
        a = bounds[k]
        sel_fix[k] = list(core.COINS)
        if k == 0:
            sel_dyn[k] = list(core.COINS)
            sel_mom[k] = list(core.COINS)
            continue
        prev_date = dates[a - 1]
        # eligible: has >= 30 days of data up to prev_date, and full coverage of next month
        sc_val = {}
        sc_mom = {}
        for c in pool_coins:
            d = pool[c]
            j = d["idx"].get(prev_date)
            if j is None or j < 30:
                continue
            if dates[a] not in d["idx"] or dates[bounds[k + 1] - 1] not in d["idx"]:
                continue
            sc_val[c] = float(d["val"][j - 29:j + 1].mean())
            sc_mom[c] = float(d["c"][j] / d["c"][j - 29] - 1.0)
        sel_dyn[k] = sorted(sc_val, key=lambda x: -sc_val[x])[:10]
        sel_mom[k] = sorted(sc_mom, key=lambda x: -sc_mom[x])[:10]

    eq_dyn, tr_dyn, comp_dyn = month_sleeve_returns(sel_dyn)
    eq_fix, tr_fix, _ = month_sleeve_returns(sel_fix)
    eq_mom, tr_mom, comp_mom = month_sleeve_returns(sel_mom)

    def pack(eq, tr):
        if len(eq) != len(dates):
            eq = np.asarray(list(eq) + [eq[-1]] * (len(dates) - len(eq)))[:len(dates)]
        m = core.summary_metrics(eq, dates, tr, None)
        m["trades"] = len(tr)
        return m

    # how much the dynamic universe differs from the fixed 10
    overlaps = []
    for k in sel_dyn:
        overlaps.append(len(set(sel_dyn[k]) & set(core.COINS)) / 10.0)

    out = {
        "current_bithumb_krw_markets": len(krw_all),
        "fixed10_still_listed": present,
        "delisted_probe": probe,
        "delisted_probe_summary": "상폐/미상장 티커 14종 질의 -> 모두 Code not found(404) 응답. 빗썸 공개 API는 현재 상장 마켓만 조회 가능, 상폐 종목 일봉 이력 미제공.",
        "market_cap_history": "거래소 API는 일별 시가총액을 제공하지 않음. CoinGecko 공개 API는 무인증 접근 시 Throttled(한도 초과)로 조회 불가했고, 상폐 코인 전체 목록·상폐 시점 데이터도 제공하지 않음 → 과거 일별 시총 기반 유니버스 재구성 불가.",
        "pool_size": len(pool_coins),
        "pool_coins": pool_coins,
        "substitute_dynamic_top10_by_value": pack(eq_dyn, tr_dyn),
        "substitute_dynamic_top10_by_value_composition_months": comp_dyn,
        "substitute_dynamic_top10_by_momentum30": pack(eq_mom, tr_mom),
        "substitute_dynamic_top10_by_momentum30_composition_months": comp_mom,
        "fixed10_monthly_sleeves": pack(eq_fix, tr_fix),
        "avg_overlap_with_fixed10": float(np.mean(overlaps)),
        "note": "동적 유니버스는 현재 상장 코인 풀에서만 구성 → 상폐 코인 미포함 생존편향은 제거하지 못함(방향: 상방 편향). 고정10과 같은 월별 독립슬리브 방식으로 비교.",
    }
    al.save_result("test01_survivorship", out)
    return out


# ------------------------------------------------------------------ 2. slippage sensitivity
def test02():
    mk_ = al.mk()
    dates = al.common_dates(mk_, core.COINS, START, END)
    out = {}
    for slip in [0.0005, 0.001, 0.002, 0.003, 0.005]:
        sl = {c: al.run_sleeve(mk_, c, START, END, slip=slip) for c in core.COINS}
        m10, _ = al.basket_metrics(sl, core.COINS)
        m3, _ = al.basket_metrics(sl, core.MAJORS)
        per = {}
        for c in core.COINS:
            s = al.run_sleeve(mk_, c, START, END, slip=slip)
            mm = core.summary_metrics(s["eq"], s["dates"], s["trades"], 1 - s["pos"].astype(float))
            per[c] = {"cagr": mm["cagr"], "mdd": mm["mdd"], "sharpe": mm["sharpe"]}
        out[str(int(slip * 10000)) + "bp"] = {
            "slip": slip, "fee": core.FEE,
            "all10": {k: m10[k] for k in ("cagr", "total_return", "mdd", "sharpe", "sortino", "calmar", "trades", "avg_cash")},
            "majors3": {k: m3[k] for k in ("cagr", "total_return", "mdd", "sharpe", "sortino", "calmar", "trades", "avg_cash")},
            "per_coin": per,
        }
    al.save_result("test02_slippage", out)
    return out


# ------------------------------------------------------------------ 3. rebalancing
def test03():
    mk_ = al.mk()
    dates = al.common_dates(mk_, core.COINS, START, END)
    sl = {c: al.run_sleeve(mk_, c, START, END) for c in core.COINS}
    out = {}
    for label, coins in [("all10", core.COINS), ("majors3", core.MAJORS)]:
        eqd = {c: sl[c]["eq"] for c in coins}
        res = {}
        # none (independent sleeves, no rebalancing)
        eq_none = np.mean([eqd[c] for c in coins], axis=0)
        res["none"] = core.summary_metrics(eq_none, dates, None, None)
        for freq, name in [("M", "monthly"), ("Q", "quarterly")]:
            r = al.rebalanced_portfolio(eqd, dates, freq)
            m = core.summary_metrics(r["eq"], dates, None, None)
            m["rebal_days"] = r["rebal_days"]
            m["rebalance_cost_total"] = r["cost_total"]
            res[name] = m
        out[label] = res
    al.save_result("test03_rebalancing", out)
    return out


# ------------------------------------------------------------------ 4. 120 combinations
def test04():
    mk_ = al.mk()
    dates = al.common_dates(mk_, core.COINS, START, END)
    sl = {c: al.run_sleeve(mk_, c, START, END) for c in core.COINS}
    eqs = {c: sl[c]["eq"] for c in core.COINS}
    half = len(dates) // 2

    rows = []
    for combo in itertools.combinations(core.COINS, 3):
        eq = np.mean([eqs[c] for c in combo], axis=0)
        m = core.summary_metrics(eq, dates)
        m1 = core.summary_metrics(eq[:half], dates[:half])
        m2 = core.summary_metrics(eq[half:], dates[half:], eq0=eq[half] / 1.0 * 1.0)  # start at eq value
        rows.append({"combo": list(combo), "cagr": m["cagr"], "mdd": m["mdd"], "sharpe": m["sharpe"],
                     "calmar": m["calmar"], "total_return": m["total_return"],
                     "h1_cagr": m1["cagr"], "h2_cagr": None})
    # second half properly: cagr of eq[half]/eq[half-1]
    for r in rows:
        combo = r["combo"]
        eq = np.mean([eqs[c] for c in combo], axis=0)
        m2 = core.summary_metrics(eq[half:], dates[half:], eq0=eq[half])
        r["h2_cagr"] = m2["cagr"]
        r["h2_mdd"] = m2["mdd"]

    def dist(key, reverse=True):
        vals = sorted([r[key] for r in rows if r[key] is not None], reverse=reverse)
        return {"min": vals[-1], "p5": float(np.percentile(vals, 5)), "p25": float(np.percentile(vals, 25)),
                "median": float(np.median(vals)), "p75": float(np.percentile(vals, 75)),
                "p95": float(np.percentile(vals, 95)), "max": vals[0],
                "mean": float(np.mean(vals)), "std": float(np.std(vals))}

    ranks = {r["combo"][0] + "+" + r["combo"][1] + "+" + r["combo"][2]: None for r in rows}
    by_cagr = sorted(rows, key=lambda r: -(r["cagr"] or -9))
    for i, r in enumerate(by_cagr):
        ranks["+".join(r["combo"])] = i + 1

    # rank correlation between halves (Spearman by hand)
    def rankdata(x):
        order = sorted(range(len(x)), key=lambda i: x[i])
        rk = [0.0] * len(x)
        for pos, i in enumerate(order):
            rk[i] = pos + 1
        return np.asarray(rk)
    a = np.asarray([r["h1_cagr"] for r in rows])
    b = np.asarray([r["h2_cagr"] for r in rows])
    ra, rb = rankdata(a), rankdata(b)
    spearman = float(np.corrcoef(ra, rb)[0, 1])

    top10 = [{"combo": r["combo"], "cagr": r["cagr"], "mdd": r["mdd"], "sharpe": r["sharpe"], "calmar": r["calmar"]}
             for r in by_cagr[:10]]
    bottom5 = [{"combo": r["combo"], "cagr": r["cagr"], "mdd": r["mdd"], "sharpe": r["sharpe"]}
               for r in by_cagr[-5:]]
    best = by_cagr[0]
    out = {
        "n_combos": len(rows),
        "window": [dates[0], dates[-1]],
        "distribution": {k: dist(k) for k in ("cagr", "mdd", "sharpe", "calmar")},
        "top10": top10, "bottom5": bottom5,
        "best": best,
        "rank_best": 1,
        "majors_rank": ranks.get("BTC+ETH+SOL"),
        "rank_of_equal_weight_all10": None,
        "top10_h2_median_cagr": float(np.median([r["h2_cagr"] for r in by_cagr[:10]])),
        "all_h2_median_cagr": float(np.median([r["h2_cagr"] for r in rows])),
        "spearman_h1_vs_h2": spearman,
        "best_h2_rank": int(1 + sum(1 for r in rows if (r["h2_cagr"] or -9) > (best["h2_cagr"] or -9))),
        "best_combo_h2_cagr": best["h2_cagr"],
        "frac_combos_beat_majors_cagr": float(np.mean([r["cagr"] > None if False else (r["cagr"] or 0) > (rows[0]["cagr"] or 0) * 0 + 0 for r in rows])) if False else None,
        "rows": rows,
    }
    # fraction beating all-10 equal sleeves (37.5%) and majors
    m10 = np.mean([eqs[c] for c in core.COINS], axis=0)
    m10_cagr = core.summary_metrics(m10, dates)["cagr"]
    out["all10_cagr"] = m10_cagr
    out["frac_combos_beat_all10_cagr"] = float(np.mean([(r["cagr"] or -1) > m10_cagr for r in rows]))
    out["majors_combo_cagr"] = next(r["cagr"] for r in rows if set(r["combo"]) == set(core.MAJORS))
    out["frac_combos_beat_majors_cagr"] = float(np.mean([(r["cagr"] or -1) > out["majors_combo_cagr"] for r in rows]))
    al.save_result("test04_combos120", out)
    return out


# ------------------------------------------------------------------ 5. dynamic selection
def test05():
    mk_ = al.mk()
    dates = al.common_dates(mk_, core.COINS, START, END)
    T = len(dates)
    # continuous V7 sleeve equity per coin over the window (for returns and trailing performance)
    sl = {c: al.run_sleeve(mk_, c, START, END) for c in core.COINS}
    eq = {c: sl[c]["eq"] for c in core.COINS}
    Rm = np.array([[0.0] + list(eq[c][1:] / eq[c][:-1] - 1.0) for c in core.COINS])  # N x T
    # full-history V7 sleeve equity for trailing strategy performance
    fh_eq = {}
    for c in core.COINS:
        d = mk_[c]
        tg = core.shift_to_exec(core.v7_signal(d["c"]))
        r = core.run_binary(d, tg, start_idx=0)
        fh_eq[c] = r["eq"]

    first_days = [i for i in range(1, T) if dates[i][:7] != dates[i - 1][:7]]

    def score_fns():
        def arr_at(c, dt, arr):
            j = mk_[c]["idx"].get(dt)
            return None if j is None else float(arr[j])

        def mom(c, j_prev, k):
            d = mk_[c]
            if j_prev is None or j_prev < k:
                return None
            return float(d["c"][j_prev] / d["c"][j_prev - k] - 1.0)

        def val(c, j_prev, k):
            d = mk_[c]
            if j_prev is None or j_prev < k:
                return None
            return float(d["val"][j_prev - k + 1:j_prev + 1].mean())

        def v7perf(c, j_prev, k):
            d = mk_[c]
            e = fh_eq[c]
            if j_prev is None or j_prev < k:
                return None
            return float(e[j_prev] / e[j_prev - k] - 1.0)

        def v7sharpe(c, j_prev, k):
            d = mk_[c]
            e = fh_eq[c]
            if j_prev is None or j_prev < k + 2:
                return None
            rr = e[j_prev - k + 1:j_prev + 1] / e[j_prev - k:j_prev] - 1.0
            sd = rr.std(ddof=1)
            return float(rr.mean() / sd * np.sqrt(365)) if sd > 0 else None

        return {
            "mom_30": lambda c, j: mom(c, j, 30),
            "mom_90": lambda c, j: mom(c, j, 90),
            "mom_180": lambda c, j: mom(c, j, 180),
            "value_30": lambda c, j: val(c, j, 30),
            "value_90": lambda c, j: val(c, j, 90),
            "v7perf_90": lambda c, j: v7perf(c, j, 90),
            "v7perf_180": lambda c, j: v7perf(c, j, 180),
            "v7sharpe_90": lambda c, j: v7sharpe(c, j, 90),
            "v7sharpe_180": lambda c, j: v7sharpe(c, j, 180),
        }

    sfs = score_fns()

    def run_dynamic(sf, k=3, cost_bps=True):
        w = np.ones(len(core.COINS)) / len(core.COINS)  # starts equal-weight all 10
        vals = np.empty(T)
        vals[0] = 1.0
        cost_total = 0.0
        switches = 0
        picks = {}
        sel_idx = None
        for i in range(1, T):
            if i in first_days:
                prev_dt = dates[i - 1]
                scores = {}
                for c in core.COINS:
                    j = mk_[c]["idx"].get(prev_dt)
                    s = sf(c, j)
                    if s is not None and np.isfinite(s):
                        scores[c] = s
                chosen = sorted(scores, key=lambda x: -scores[x])[:k]
                neww = np.zeros(len(core.COINS))
                for c in chosen:
                    neww[core.COINS.index(c)] = 1.0 / len(chosen)
                turn = 0.5 * np.abs(neww - w).sum()
                cost = 2 * turn * (core.FEE + core.SLIP) if cost_bps else 0.0
                cost_total += cost
                if set(chosen) != set(sel_idx or []):
                    switches += 1
                sel_idx = chosen
                picks[dates[i][:7]] = chosen
                w = neww
                # apply cost on the transition value
                w_cost_mult = (1 - cost)
            else:
                w_cost_mult = 1.0
            rp = float(np.dot(w, Rm[:, i]))
            vals[i] = vals[i - 1] * w_cost_mult * (1 + rp)
            # drift weights
            w = w * (1 + Rm[:, i]) / (1 + rp)
        # trades: count all trades of sleeves of selected coins while selected? approximate: count all sleeve trades * (k/10)
        m = core.summary_metrics(vals, dates)
        m["cost_total"] = cost_total
        m["switches"] = switches
        m["avg_turnover_events"] = switches
        return m, picks, vals

    out = {"window": [dates[0], dates[-1]], "schemes": {}, "baseline_fixed10": None, "baseline_majors3": None}
    mfix, _ = al.basket_metrics(sl, core.COINS)
    mmaj, _ = al.basket_metrics(sl, core.MAJORS)
    out["baseline_fixed10"] = {k: mfix[k] for k in ("cagr", "mdd", "sharpe", "calmar", "trades", "avg_cash")}
    out["baseline_majors3"] = {k: mmaj[k] for k in ("cagr", "mdd", "sharpe", "calmar", "trades", "avg_cash")}
    out["scheme_daily_eq"] = {}
    for name, sf in sfs.items():
        m, picks, vals = run_dynamic(sf, k=3)
        out["schemes"][name] = m
        out["schemes"][name]["last_pick"] = picks.get(sorted(picks)[-1]) if picks else None
        out["scheme_daily_eq"][name] = [float(x) for x in vals]
    # random-3 benchmark from test04 distribution (median of 120)
    t4 = al.load_result("test04_combos120")
    if t4:
        out["random_3_combo_median_cagr"] = t4["distribution"]["cagr"]["median"]
    al.save_result("test05_dynamic_selection", out)
    return out


if __name__ == "__main__":
    which = sys.argv[1:] or ["1", "2", "3", "4", "5"]
    for w in which:
        fn = {"1": test01, "2": test02, "3": test03, "4": test04, "5": test05}[w]
        print("=== test", w, flush=True)
        fn()
