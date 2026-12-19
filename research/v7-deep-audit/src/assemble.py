#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Assemble results_summary.json (20 tests) and ledger CSVs."""
import csv
import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import core  # noqa
import audit_lib as al  # noqa

START, END = core.COMMON_START, core.END_DATE


def load_all():
    names = sorted(f for f in os.listdir(al.RES) if f.endswith(".json") and not f.startswith("results_summary"))
    return {n[:-5]: json.load(open(os.path.join(al.RES, n), encoding="utf-8")) for n in names}


def coverage_table(mk_):
    out = {}
    for c in core.COINS:
        d = mk_[c]
        dates = d["dates"]
        span = core._dates_diff_days(dates[0], dates[-1]) + 1
        out[c] = {"first": dates[0], "last": dates[-1], "bars": len(dates), "span_days": span,
                  "missing_days": span - len(dates),
                  "first_value_krw": float(d["val"][0]), "median_value_krw": float(np.median(d["val"]))}
    return out


def baseline_tables(mk_):
    out = {"full_history_per_coin": {}, "common_window_per_coin": {}, "common_window_portfolios": {}}
    sl_common = {}
    for c in core.COINS:
        d = mk_[c]
        tg = core.shift_to_exec(core.v7_signal(d["c"]))
        r = core.run_binary(d, tg, start_idx=0)
        m = core.summary_metrics(r["eq"], r["dates"], r["trades"], 1 - r["pos"].astype(float))
        bh = d["c"]
        out["full_history_per_coin"][c] = {
            k: m[k] for k in ("start", "end", "days", "total_return", "cagr", "mdd", "sharpe", "sortino", "calmar",
                              "trades", "win_rate", "payoff", "profit_factor", "expectancy", "avg_hold_days",
                              "avg_hold_win", "avg_hold_loss", "max_consec_losses", "dd_duration_days", "avg_cash")}
        out["full_history_per_coin"][c]["bh_total_return"] = float(bh[-1] / bh[0] - 1)
        out["full_history_per_coin"][c]["bh_mdd"] = float(core.max_drawdown(bh))
        out["full_history_per_coin"][c]["bh_cagr"] = core.cagr(bh[-1] / bh[0], d["dates"][0], d["dates"][-1])
        sl = al.run_sleeve(mk_, c, START, END)
        sl_common[c] = sl
        mm = core.summary_metrics(sl["eq"], sl["dates"], sl["trades"], 1 - sl["pos"].astype(float))
        out["common_window_per_coin"][c] = {
            k: mm[k] for k in ("total_return", "cagr", "mdd", "sharpe", "sortino", "calmar", "trades", "win_rate",
                               "payoff", "profit_factor", "expectancy", "max_consec_losses", "avg_cash")}
    for label, coins in (("all10", core.COINS), ("majors3", core.MAJORS), ("alts7", core.ALTS)):
        m, b = al.basket_metrics(sl_common, coins)
        out["common_window_portfolios"][label] = {k: m[k] for k in ("start", "end", "total_return", "cagr", "mdd",
                                                                      "sharpe", "sortino", "calmar", "trades", "win_rate",
                                                                      "payoff", "profit_factor", "expectancy",
                                                                      "max_consec_losses", "dd_duration_days", "avg_cash")}
    return out, sl_common


def write_ledgers(mk_, sl_common):
    led = os.path.join(al.BASE, "ledger")
    os.makedirs(led, exist_ok=True)
    dates = sl_common["BTC"]["dates"]
    # 1) trades (common window, all 10 sleeves)
    rows = []
    for c in core.COINS:
        for t in sl_common[c]["trades"]:
            rows.append({"coin": c, "entry_date": t["entry_date"], "exit_date": t["exit_date"],
                         "entry_price": t["entry_price"], "entry_fill": t["entry_fill"],
                         "exit_price": t["exit_price"], "exit_fill": t["exit_fill"], "ret": t["ret"],
                         "hold_days": t["hold_days"], "status": t["status"]})
        ot = sl_common[c].get("open_trade")
        if ot:
            rows.append({"coin": c, "entry_date": ot["entry_date"], "exit_date": ot["exit_date"],
                         "entry_price": ot["entry_price"], "entry_fill": ot["entry_fill"],
                         "exit_price": ot["exit_price"], "exit_fill": "", "ret": ot["ret"],
                         "hold_days": ot["hold_days"], "status": ot["status"]})
    rows.sort(key=lambda r: (r["entry_date"], r["coin"]))
    with open(os.path.join(led, "trades_top10_v7.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    # 2) daily equity (common window)
    eq10 = np.mean([sl_common[c]["eq"] for c in core.COINS], axis=0)
    eq3 = np.mean([sl_common[c]["eq"] for c in core.MAJORS], axis=0)
    eq7 = np.mean([sl_common[c]["eq"] for c in core.ALTS], axis=0)
    pos = np.mean([sl_common[c]["pos"].astype(float) for c in core.COINS], axis=0)
    with open(os.path.join(led, "daily_equity_top10_v7.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["date", "eq_all10", "eq_majors3", "eq_alts7", "cash_ratio_all10"] +
                   [f"eq_{c}" for c in core.COINS] + [f"pos_{c}" for c in core.COINS])
        for i, dt in enumerate(dates):
            w.writerow([dt, round(float(eq10[i]), 6), round(float(eq3[i]), 6), round(float(eq7[i]), 6),
                        round(float(1 - pos[i]), 4)] +
                       [round(float(sl_common[c]["eq"][i]), 6) for c in core.COINS] +
                       [int(sl_common[c]["pos"][i]) for c in core.COINS])
    # 3) full-history per-coin sleeve equity + trades
    fh_eq = {}
    fh_trades = []
    for c in core.COINS:
        d = mk_[c]
        tg = core.shift_to_exec(core.v7_signal(d["c"]))
        r = core.run_binary(d, tg, start_idx=0)
        fh_eq[c] = dict(zip(r["dates"], r["eq"]))
        for t in r["trades"]:
            tt = dict(t)
            tt["coin"] = c
            fh_trades.append(tt)
    alld = sorted(set(dt for c in core.COINS for dt in fh_eq[c]))
    with open(os.path.join(led, "daily_equity_v7_fullhistory.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["date"] + [f"eq_{c}" for c in core.COINS])
        for dt in alld:
            w.writerow([dt] + [round(float(fh_eq[c][dt]), 6) if dt in fh_eq[c] else "" for c in core.COINS])
    with open(os.path.join(led, "trades_v7_fullhistory.csv"), "w", newline="", encoding="utf-8") as f:
        cols = ["coin", "entry_date", "exit_date", "entry_price", "entry_fill", "exit_price", "exit_fill", "ret",
                "hold_days", "status"]
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        for t in sorted(fh_trades, key=lambda x: (x["entry_date"], x["coin"])):
            w.writerow({k: t.get(k) for k in cols})
    print("ledgers written:", os.listdir(led), flush=True)


def targets_check(summary):
    """Goal attainment: CAGR>=40%, MDD<=25%, Sharpe>=1.5, payoff>=3 (common window)."""
    base = summary["baseline"]["common_window_portfolios"]
    cands = {
        "V7 10종목 독립슬리브(기준)": base["all10"],
        "V7 메이저3(BTC·ETH·SOL)": base["majors3"],
        "V7 10종목 고정 1/N 통합계좌(테스트19)": summary["tests"]["test19_allocation"]["all10"]["fixed_1overN"],
        "V7 메이저3 고정 1/N 통합계좌(테스트19)": summary["tests"]["test19_allocation"]["majors3"]["fixed_1overN"],
        "V7 10종목 + BTC200 필터(테스트16)": summary["tests"]["test16_regime_sizing"]["variants"]["btc200_filter"]["all10"],
        "V7 10종목 + BTC200 하프(테스트16)": summary["tests"]["test16_regime_sizing"]["variants"]["btc200_half"]["all10"],
        "V7 10종목 + BTC200 하프 + vol60(테스트16)": summary["tests"]["test16_regime_sizing"]["variants"]["btc200_half_vol60"]["all10"],
        "V7 10종목 + vol_target40(테스트16)": summary["tests"]["test16_regime_sizing"]["variants"]["vol_target_40"]["all10"],
        "V7 10종목 월간 리밸런싱(테스트3)": summary["tests"]["test03_rebalancing"]["all10"]["monthly"],
        "V7 10종목 120조합 최고(ETH·SOL·DOGE, 테스트4)": {
            "cagr": summary["tests"]["test04_combos120"]["best"]["cagr"], "mdd": summary["tests"]["test04_combos120"]["best"]["mdd"],
            "sharpe": summary["tests"]["test04_combos120"]["best"]["sharpe"], "payoff": None},
        "V7 동적선정 value_90 Top3(테스트5)": summary["tests"]["test05_dynamic_selection"]["schemes"]["value_90"],
        "V7 일봉+4h AND(테스트17)": summary["tests"]["test17_daily_plus_4h"]["variants"]["daily_AND_4h"]["all10"],
    }
    out = {}
    for name, m in cands.items():
        cagr = m.get("cagr"); mdd = m.get("mdd"); sh = m.get("sharpe"); po = m.get("payoff")
        out[name] = {"cagr": cagr, "mdd": mdd, "sharpe": sh, "payoff": po,
                     "pass_cagr40": None if cagr is None else bool(cagr >= 0.40),
                     "pass_mdd25": None if mdd is None else bool(mdd >= -0.25),
                     "pass_sharpe15": None if sh is None else bool(sh >= 1.5),
                     "pass_payoff3": None if po is None else bool(po >= 3.0),
                     "n_pass": int(sum(bool(x) for x in [cagr is not None and cagr >= 0.40,
                                                          mdd is not None and mdd >= -0.25,
                                                          sh is not None and sh >= 1.5,
                                                          po is not None and po >= 3.0]))}
    return out


def main():
    mk_ = al.mk()
    res = load_all()
    baseline, sl_common = baseline_tables(mk_)
    write_ledgers(mk_, sl_common)
    summary = {
        "meta": {
            "title": "V7 엔진 20대 심층 백테스트 및 교차검증",
            "end_date": core.END_DATE,
            "common_window": [START, END],
            "fee_one_way": core.FEE, "slippage_one_way": core.SLIP,
            "signal": "prev close > SMA20 AND Wilder RSI14 > 50 -> LONG, else CASH",
            "execution": "next day 00:00 KST open (Bithumb daily bar open)",
            "data_sources": {
                "bithumb_daily": "https://api.bithumb.com/v1/candles/days (KRW, 00:00 KST close)",
                "bithumb_1h": "https://api.bithumb.com/v1/candles/minutes/60 (KRW)",
                "upbit_daily": "https://api.upbit.com/v1/candles/days (KRW, 09:00 KST close)",
                "binance_daily": "https://data-api.binance.vision/api/v3/klines (USDT, 09:00 KST close; api.binance.com 451 차단)",
                "markets": "bithumb/upbit market/all (현재 상장 목록)",
            },
            "generated_at": "2026-12-19 KST",
        },
        "coverage": coverage_table(mk_),
        "baseline": baseline,
        "tests": res,
        "data_limits": [
            "상폐 코인 과거 일봉: 빗썸 공개 API는 현재 상장 마켓만 제공(상폐 티커 14종 질의 모두 Code not found). 업비트도 동일 구조 → 상폐 종목 데이터 확보 불가.",
            "과거 일별 시가총액: 거래소 API 미제공, CoinGecko 공개 API는 무인증 시 Throttled. → 시총 유니버스 재구성 불가, KRW 거래대금으로 대체.",
            "BTC 2014-05-17~07-01(46일), 2015-07-01~08-14(45일), ETH 2016-10-08~10-11(4일) 빗썸 일봉 원천 결측 → 보간하지 않음.",
            "업비트·바이낸스 일봉은 09:00 KST 마감, 빗썸은 00:00 KST 마감 → 같은 라벨 비교 시 9시간 위상차. 테스트11에서 1시간봉으로 빗썸 09:00 마감 일봉을 재구성해 위상 정렬 비교 별도 수행.",
            "2026-12-17까지의 데이터는 이전 연구에서 이미 사용됨 → 어떤 구간도 진정한 미사용(OOS) 표본이 아님. 워크포워드는 준-OOS(시간 분할)임.",
        ],
    }
    summary["targets_check"] = targets_check(summary)
    out = os.path.join(al.BASE, "results_summary.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(al.json_safe(summary), f, ensure_ascii=False, indent=1)
    print("wrote", out, os.path.getsize(out), flush=True)


if __name__ == "__main__":
    main()
