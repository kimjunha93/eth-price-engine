#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""out/summary.json — 세 파트 핵심 수치 한눈에 보기 (part*_results.json 에서 추출)."""
import os
import sys
import json

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C

STRATS = ["V7 Original", "V7 Risk Control", "V7 + ETF", "V7 + FNG", "V7 + ETF + FNG", "V7 Risk Control + ETF"]


def pick(m):
    keys = ("total_return_pct", "cagr_pct", "mdd_pct", "sharpe", "n_trades", "win_rate_pct", "payoff",
            "avg_utilization_pct", "ret_per_util_simple_pct", "cagr_per_util")
    return {k: m.get(k) for k in keys}


def main():
    p1 = json.load(open(os.path.join(C.OUT_DIR, "part1_results.json"), encoding="utf-8"))
    p2 = json.load(open(os.path.join(C.OUT_DIR, "part2_results.json"), encoding="utf-8"))
    p3 = json.load(open(os.path.join(C.OUT_DIR, "part3_results.json"), encoding="utf-8"))

    s = {"date": "2026-12-19", "end": C.END}

    s["part1_momentum3d"] = {
        "verdict": "기각 유지 (4개 반증 모두 채택 근거가 되지 못함)",
        "baseline": {w: {"v7": pick(p1["baseline"]["v7"][w]), "m3d": pick(p1["baseline"]["m3d"][w])}
                     for w in ("common10", "oos", "full2016")},
        "test1_80_20": {w: pick(p1["test1_split"]["variants"]["80_20"]["windows"][w])
                        for w in ("common10", "oos", "full2016")},
        "test2_exposure": {w: {k: p1["test2_exposure"][w][k] for k in
                               ("util_v7_pct", "util_m3d_pct", "v7_scaled_to_m3d_exposure",
                                "m3d_scaled_to_v7_exposure", "alpha_regression_m3d_on_v7",
                                "ret_per_util_simple_v7_pct", "ret_per_util_simple_m3d_pct")}
                           for w in ("common10", "oos", "full2016")},
        "test3_rs_best_oos": sorted(
            [{"kind": v["kind"], "N": v["N"], "K": v["K"], **pick(v["windows"]["oos"]), "common10_cagr": v["windows"]["common10"]["cagr_pct"]}
             for v in p1["test3_rs_concentration"]["variants"]], key=lambda x: -(x["cagr_pct"] or -999))[:3],
        "test4_hold_extension": {name: {w: pick(rec["windows"][w]) for w in ("common10", "oos", "full2016")}
                                 for name, rec in p1["test4_hold_extension"]["variants"].items()},
    }

    t1 = p2["test1_cooldown"]
    t2 = p2["test2_conditional_ret10"]
    t3 = p2["test3_crash_vs_indicators"]
    s["part2_rally_stats"] = {
        "reproduction": p2["reproduction_check"],
        "test1_cooldown": {"counts": t1["counts"], "base_rate_pct": t1["base_rate_pct"],
                           "rules": {k: {"R1_lift": v["R1"]["lift"], "C1_lift": v["C1"]["lift"], "C0_lift": v["C0"]["lift"],
                                         "R1_rate_pct": v["R1"]["rate_pct"], "C1_rate_pct": v["C1"]["rate_pct"],
                                         "lift_ratio_R1_C1": v["lift_ratio_R1_over_C1"]} for k, v in t1["rules"].items()}},
        "test2_conditional": {"n_subset": t2["n_subset"], "R1_count": t2["R1_count"], "base_pct": t2["R1_base_rate_pct"],
                              "rules_lift": {k: {"lift": v["lift"], "lift_full": v["lift_full"]} for k, v in t2["rules"].items()},
                              "auc": t2["auc"]},
        "test3_indicators": {"unconditional": t3["unconditional"], "mh_or": t3["mh_or"],
                             "logit_M2_ret1_ret3_ret5": {k: {"OR": round(v["OR"], 3), "p_wald": v["p_wald"], "p_LR": v["p_LR"],
                                                              "delta_auc": round(v["delta_auc"], 4)}
                                                          for k, v in t3["conditional_logit"]["M2_ret1_ret3_ret5"]["indicators"].items()},
                             "logit_M3_decile_dummies": {k: {"OR": round(v["OR"], 3), "p_wald": v["p_wald"], "p_LR": v["p_LR"],
                                                              "delta_auc": round(v["delta_auc"], 4)}
                                                          for k, v in t3["conditional_logit"]["M3_decile_dummies_ret1_ret3_ret5"]["indicators"].items()}},
    }

    s["part3_six_strategies"] = {
        "common_etf_2024-09-01": {n: pick(p3["main"]["common_etf"][n]) for n in STRATS},
        "oos_2025-01-01": {n: pick(p3["main"]["oos"][n]) for n in STRATS},
        "common10_2022-03-11": {n: pick(p3["main"]["common10"][n]) for n in ("V7 Original", "V7 Risk Control", "V7 + FNG")},
        "fng_full_2018-02-02": {n: pick(p3["main"]["fng_full"][n]) for n in ("V7 Original", "V7 Risk Control", "V7 + FNG")},
        "stress_25bp": {w: {n: {k: p3["stress"]["25bp"][n][w][k] for k in ("cagr_pct", "mdd_pct", "sharpe")} for n in STRATS}
                        for w in ("common_etf", "oos")},
        "outliers_oos_top5_removed": {n: {k: p3["outliers"]["oos"][n]["removed"]["top5"][k] for k in ("cagr_pct", "delta_cagr_pp", "k_removed")} for n in STRATS},
        "outliers_common_top5_removed": {n: {k: p3["outliers"]["common_etf"][n]["removed"]["top5"][k] for k in ("cagr_pct", "delta_cagr_pp", "k_removed")} for n in STRATS},
        "bootstrap": {w: {n: {k: p3["bootstrap"][w][n][k] for k in ("obs_delta_cagr", "delta_cagr_ci95", "p1_cagr", "p2_cagr", "obs_delta_sharpe", "p1_sharpe")}
                           for n in STRATS[1:]} for w in ("common_etf", "oos")},
        "multiple_testing": {"cagr_family": {"m": p3["multiple_testing"]["family_cagr"]["m"],
                                               "bonferroni_alpha": p3["multiple_testing"]["family_cagr"]["bonferroni_alpha"],
                                               "bh_kmax": p3["multiple_testing"]["family_cagr"]["bh_kmax"]},
                             "rows": p3["multiple_testing"]["family_cagr"]["rows"]},
        "freeze": {
            "verdict": "실전 채택 없음(조건부). 2027 전진검증 동결 규칙 = V7 + ETF(ETH 25일 글로벌 exit 게이트) + FNG(>15 entry)",
            "rule_id": "FZ2027-1",
            "see": "FREEZE_2027.md",
        },
    }
    C.save_json(s, os.path.join(C.OUT_DIR, "summary.json"))
    print("saved out/summary.json")


if __name__ == "__main__":
    main()
