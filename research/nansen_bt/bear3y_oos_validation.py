#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
bear3y(온체인 입금 숏) 108일 완전 표본 — 사후 가설 2개의 STRICT OOS 검증
================================================================================
- 1차 73일(2025-03-11 ~ 2026-04-05)만 보고 세운 두 가설을,
- 신규 35일(2026-05-23 ~ 2026-12-28)에서 "손대지 않은 채" 그대로 평가한다.
  Hyp A : ex >= $300,000 AND r24_prior_pct > -5.0   (기준 신호 위에 얹는 필터)
  Hyp B : group == "eth_major" AND r24_prior_pct > -5.0
  Baseline : 동결 원규칙 ex > $100,000 AND ex_ratio > 2.0x (전체 신호 = 263건)
- 수익 지표는 모두 1x 격리 숏 · 72h · SL +15% · 왕복수수료 0.20% · 펀딩 포함(net_with_funding_pct).
- 클러스터 통계: 신호일 하루를 독립 표본 1개로 보고, 그날 선택된 거래의 균등평균(EW)에 대해
  one-sample t-test(양측) — bear3y_study.cluster_stats 와 동일.
- 포트폴리오: bear3y_study.portfolio_sim 그대로 — 1x, 당일 ex_ratio 상위 최대 3종목,
  종목당 w=min(50%, 1/n), 복리, 보유 중 동일심볼 재진입 스킵. 기간별로 자산 1.0 리셋.

출력: research/nansen_bt/bear3y_oos_validation.json / .md
"""
import json
import os
import statistics
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import bear3y_study as bs  # noqa: E402

OUT_JSON = os.path.join(HERE, "bear3y_oos_validation.json")
OUT_MD = os.path.join(HERE, "bear3y_oos_validation.md")

RET = "net_with_funding_pct"


def attach_bars(trades):
    miss = []
    for t in trades:
        bars = None
        for base in (bs.LEV_1H_DIR, bs.OKX1H_DIR):
            p = os.path.join(base, f"{t['sym']}_{t['date']}.json")
            if os.path.exists(p):
                d = json.load(open(p, encoding="utf-8"))
                if d.get("bars"):
                    bars = d["bars"]
                    break
        t["_bars"] = bars or []
        if not bars:
            miss.append((t["sym"], t["date"]))
    return miss


def rule_stats(sub, all_dates_count=None):
    out = {"n_dates_scanned": all_dates_count}
    n = len(sub)
    out["n"] = n
    out["k"] = len({t["date"] for t in sub})
    if n == 0:
        return out
    rets = [t[RET] for t in sub]
    sl = [t["hit_sl"] for t in sub]
    out["trade_level"] = bs.trade_stats(rets, sl)
    # date-cluster EW basket
    by_date = {}
    for t in sub:
        by_date.setdefault(t["date"], []).append(t[RET])
    ew = {d: statistics.mean(v) for d, v in by_date.items()}
    out["cluster_ew"] = bs.cluster_stats(list(ew.values()))
    out["cluster_cap3"] = bs.cluster_stats(
        list(bs.date_baskets(sub, RET)[2].values()))
    # portfolio
    pf = bs.portfolio_sim(sub, RET)
    out["portfolio"] = {k: v for k, v in pf.items() if k != "group_log"}
    out["portfolio"]["group_log"] = pf.get("group_log", [])
    return out


def main():
    res = json.load(open(os.path.join(HERE, "bear3y_results.json"), encoding="utf-8"))
    cov = res["coverage"]
    selected = cov["selected_dates"]
    assert cov["complete_dates_total"] == len(selected), "not all dates complete"
    trades = res["trades"]
    miss = attach_bars(trades)
    assert not miss, f"missing bars: {miss[:5]}"
    for t in trades:
        t["signal"] = True  # 모든 trades 는 기준 신호(ex>100k & ratio>2) 충족

    periods = {
        "2025": [d for d in selected if d.startswith("2025")],
        "2026_Jan_Apr": [d for d in selected if "2026-01-01" <= d <= "2026-04-30"],
        "2026_May_Dec_OOS": [d for d in selected if "2026-05-01" <= d <= "2026-12-31"],
        "ALL_108d": list(selected),
    }
    pset = {k: set(v) for k, v in periods.items()}
    assert (len(periods["2025"]), len(periods["2026_Jan_Apr"]),
            len(periods["2026_May_Dec_OOS"]), len(periods["ALL_108d"])) == (53, 20, 35, 108)

    def hyp_a(t):
        r = t.get("r24_prior_pct")
        return (t.get("ex") or 0) >= 300_000 and r is not None and r > -5.0

    def hyp_b(t):
        r = t.get("r24_prior_pct")
        return t.get("group") == "eth_major" and r is not None and r > -5.0

    rules = {
        "Baseline": lambda t: True,
        "HypA_ex300k_r24gtm5": hyp_a,
        "HypB_ethMajor_r24gtm5": hyp_b,
    }

    out = {
        "generated_from": "research/nansen_bt/bear3y_results.json (108 complete dates)",
        "metric": "1x short · 72h · SL +15% · fee 0.20% · funding included (net_with_funding_pct)",
        "periods": {k: {"n_dates": len(v), "first": v[0], "last": v[-1]} for k, v in periods.items()},
        "counts": {"trades_total": len(trades), "r24_none": sum(1 for t in trades if t.get("r24_prior_pct") is None)},
        "rules": {},
    }

    for rname, fn in rules.items():
        out["rules"][rname] = {}
        for pname, pset_dates in pset.items():
            sub = [t for t in trades if t["date"] in pset_dates and fn(t)]
            st = rule_stats(sub, len(periods[pname]))
            out["rules"][rname][pname] = st

    # ---- 보강: overlap / outlier 민감도 / 73일 in-sample 합산
    extra = {}
    for name, fn in (("HypA_ex300k_r24gtm5", hyp_a), ("HypB_ethMajor_r24gtm5", hyp_b)):
        sub = [t for t in trades if t["date"] in pset["2026_May_Dec_OOS"] and fn(t)]
        if sub:
            s_sorted = sorted(sub, key=lambda t: t[RET])
            trimmed = s_sorted[:-1]  # 최고 수익 1건 제거
            by = {}
            for t in trimmed:
                by.setdefault(t["date"], []).append(t[RET])
            extra[name] = {
                "oos_best_trade": {"sym": s_sorted[-1]["sym"], "date": s_sorted[-1]["date"], "ret": s_sorted[-1][RET]},
                "oos_mean_excl_best": round(statistics.mean(t[RET] for t in trimmed), 3),
                "oos_cluster_excl_best_cluster": bs.cluster_stats([statistics.mean(v) for v in by.values()]),
            }
        is73 = [t for t in trades if t["date"] <= "2026-04-05" and fn(t)]
        by = {}
        for t in is73:
            by.setdefault(t["date"], []).append(t[RET])
        extra[name]["IS_73d"] = {
            "n": len(is73), "k": len(by),
            "trade_level": bs.trade_stats([t[RET] for t in is73], [t["hit_sl"] for t in is73]),
            "cluster_ew": bs.cluster_stats([statistics.mean(v) for v in by.values()]),
        }
    extra["overlap"] = {
        "A_n": sum(1 for t in trades if hyp_a(t)),
        "B_n": sum(1 for t in trades if hyp_b(t)),
        "A_and_B": sum(1 for t in trades if hyp_a(t) and hyp_b(t)),
        "A_only": sum(1 for t in trades if hyp_a(t) and not hyp_b(t)),
        "B_only": sum(1 for t in trades if hyp_b(t) and not hyp_a(t)),
    }
    out["extra"] = extra

    # ---- UNI 개별 점검 (전 108일)
    uni = [t for t in trades if t["sym"] == "UNI"]
    by_date = {}
    for t in uni:
        by_date.setdefault(t["date"], []).append(t[RET])
    uni_out = {
        "n": len(uni),
        "k": len(by_date),
        "trade_level": bs.trade_stats([t[RET] for t in uni], [t["hit_sl"] for t in uni]) if uni else {"n": 0},
        "cluster_ew": bs.cluster_stats([statistics.mean(v) for v in by_date.values()]) if by_date else {"k": 0},
        "by_period": {},
        "trades": [{k: t[k] for k in ("date", "ex", "ex_ratio", "r24_prior_pct", "net_with_funding_pct",
                                       "funding_pct", "hit_sl", "reason", "exit_h")} for t in uni],
    }
    for pname, pset_dates in pset.items():
        sub = [t for t in uni if t["date"] in pset_dates]
        uni_out["by_period"][pname] = {
            "n": len(sub), "k": len({t["date"] for t in sub}),
            "stats": bs.trade_stats([t[RET] for t in sub], [t["hit_sl"] for t in sub]) if sub else {"n": 0},
        }
    out["UNI"] = uni_out

    with open(OUT_JSON, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)

    # ---------------- 별도 마크다운 보고서
    md = ["# 🧪 bear3y 사후 가설 2개 — STRICT OOS 검증 (신규 35일, 2026-05-23~2026-12-28)", ""]
    md += bs.render_oos_section(out, heading="## 검증 결과 (Baseline · Hyp A · Hyp B · UNI)")
    md += [
        "## 보강 — 해석 · 한계", "",
        "- Hyp A·B 가설은 1차 73일을 보고 고른 사후 조합이다(멀티플 테스팅). 이를 막기 위해 신규 35일은 손대지 않고 평가했고, 판정은 OOS 를 우선한다.",
        "- 표본 수가 작다(OOS: A k=24 · B k=18). OOS 단독 양측 p 는 A 0.087 · B 0.066 으로 5% 미달 — 108일 합산 p 는 A 0.036 · B 0.030.",
        "- OOS 기간 35일 중 2일(2026-07-05 · 2026-07-17)은 Nansen 호출 없이 기존 6개월 검증 파일(같은 엔드포인트·같은 3일 창)에서 재사용한 flow 다. 나머지 33일은 신규 수집.",
        "- Baseline 은 원규칙을 발견한 2026 H2 와 2026 5~12월이 겹쳐 이 구간이 in-sample 이다. 반면 A·B 는 1차 73일에서만 나온 가설이므로 35일이 STRICT OOS.",
        "",
    ]
    # ---- 최종 판정 (수치는 out 에서 생성)
    def _pct(rn, pn, key):
        return out["rules"][rn][pn][key]

    ba = out["rules"]["Baseline"]
    ha = out["rules"]["HypA_ex300k_r24gtm5"]
    hb = out["rules"]["HypB_ethMajor_r24gtm5"]
    ea = out["extra"]["HypA_ex300k_r24gtm5"]
    eb = out["extra"]["HypB_ethMajor_r24gtm5"]
    md += [
        "## 최종 판정 — 냉정하게", "",
        "### 1) 동결 원규칙 Baseline — **NO-GO(폐기)**", "",
        f"- 108일 전체 n={ba['ALL_108d']['n']} · k={ba['ALL_108d']['k']} — 일바스켓 평균 {ba['ALL_108d']['cluster_ew']['mean_pct']:+.3f}% (t={ba['ALL_108d']['cluster_ew']['t_stat']}, **p={ba['ALL_108d']['cluster_ew']['p_value']}**) 로 0과 구분 안 됨.",
        f"- 2025년: 포트폴리오 누적 **{ba['2025']['portfolio']['cumulative_return_pct']:+.2f}%**, 실현 MDD **{ba['2025']['portfolio']['mdd_realized_pct']}%**(1H MTM {ba['2025']['portfolio']['mdd_hourly_close_pct']}%) — 한 해 건너뛰고 반토막. 사전 기준(실현 MDD ≤ 30% · 1H MTM ≤ 40%) 실패.",
        f"- 2026 5~12월 +{ba['2026_May_Dec_OOS']['portfolio']['cumulative_return_pct']:.2f}% 는 강하지만, 원규칙을 발견한 2026 H2 6개월 검증과 같은 기간(in-sample)이라 그대로 믿을 수 없다. → **원규칙 그대로 실전 확대는 부적합.**",
        "",
        "### 2) Hyp A `ex ≥ $300,000 & r24 > −5%` — **조건부 통과(소액 모의만)**", "",
        f"- **STRICT OOS 35일**: n={ha['2026_May_Dec_OOS']['n']} · k={ha['2026_May_Dec_OOS']['k']} · 승률 {ha['2026_May_Dec_OOS']['trade_level']['win_rate_pct']}% · 평균 **{ha['2026_May_Dec_OOS']['trade_level']['mean_pct']:+.2f}%** · 중앙 {ha['2026_May_Dec_OOS']['trade_level']['median_pct']:+.2f}% · SL {ha['2026_May_Dec_OOS']['trade_level']['sl_hit_rate_pct']}% · 일바스켓 {ha['2026_May_Dec_OOS']['cluster_ew']['mean_pct']:+.3f}% (t={ha['2026_May_Dec_OOS']['cluster_ew']['t_stat']}, **p={ha['2026_May_Dec_OOS']['cluster_ew']['p_value']}**) · 포트 누적 **{ha['2026_May_Dec_OOS']['portfolio']['cumulative_return_pct']:+.2f}%** · MDD {ha['2026_May_Dec_OOS']['portfolio']['mdd_realized_pct']}% / 1H {ha['2026_May_Dec_OOS']['portfolio']['mdd_hourly_close_pct']}% · Sharpe {ha['2026_May_Dec_OOS']['portfolio']['sharpe_ann_cluster']} · Calmar {ha['2026_May_Dec_OOS']['portfolio']['calmar_cum_over_mdd_realized']}",
        f"- 1차 73일(in-sample): n={ea['IS_73d']['n']} · k={ea['IS_73d']['k']} · 평균 {ea['IS_73d']['trade_level']['mean_pct']:+.2f}% · 일바스켓 {ea['IS_73d']['cluster_ew']['mean_pct']:+.3f}% (p={ea['IS_73d']['cluster_ew']['p_value']}) → **OOS가 IS보다 오히려 강했다**(+{ea['IS_73d']['trade_level']['mean_pct']:.2f}% → +{ha['2026_May_Dec_OOS']['trade_level']['mean_pct']:.2f}%).",
        f"- 최고 수익 1건({ea['oos_best_trade']['sym']} {ea['oos_best_trade']['date']} +{ea['oos_best_trade']['ret']:.2f}%) 제거해도 OOS 평균 {ea['oos_mean_excl_best']:+.2f}% · 일바스켓 {ea['oos_cluster_excl_best_cluster']['mean_pct']:+.3f}% (t={ea['oos_cluster_excl_best_cluster']['t_stat']}, p={ea['oos_cluster_excl_best_cluster']['p_value']}) → 소수 이상치 아님.",
        f"- 108일 합산: n={ha['ALL_108d']['n']} · k={ha['ALL_108d']['k']} · 평균 {ha['ALL_108d']['trade_level']['mean_pct']:+.2f}% · 일바스켓 {ha['ALL_108d']['cluster_ew']['mean_pct']:+.3f}% (t={ha['ALL_108d']['cluster_ew']['t_stat']}, **p={ha['ALL_108d']['cluster_ew']['p_value']}**) · 누적 {ha['ALL_108d']['portfolio']['cumulative_return_pct']:+.2f}% · MDD {ha['ALL_108d']['portfolio']['mdd_realized_pct']}% / 1H {ha['ALL_108d']['portfolio']['mdd_hourly_close_pct']}%",
        "- 단: OOS 단독 양측 p=0.087 로 5% 유의는 아직 아님(k=24). 버킷을 훑어 고른 사후 가설(멀티플 테스팅)이고, 35일·51건은 작은 표본이다. → **방향은 통했다. 그러나 '증명'이 아니라 '유망' → 소액 모의(포워드)로만, 추가 신호일 20~30일 쌓기 전 증액 금지.**",
        "",
        "### 3) Hyp B `eth_major & r24 > −5%` — **조건부 통과(우선순위 A보다 낮음)**", "",
        f"- **STRICT OOS 35일**: n={hb['2026_May_Dec_OOS']['n']} · k={hb['2026_May_Dec_OOS']['k']} · 승률 {hb['2026_May_Dec_OOS']['trade_level']['win_rate_pct']}% · 평균 **{hb['2026_May_Dec_OOS']['trade_level']['mean_pct']:+.2f}%** · 중앙 {hb['2026_May_Dec_OOS']['trade_level']['median_pct']:+.2f}% · SL {hb['2026_May_Dec_OOS']['trade_level']['sl_hit_rate_pct']}% · 일바스켓 {hb['2026_May_Dec_OOS']['cluster_ew']['mean_pct']:+.3f}% (t={hb['2026_May_Dec_OOS']['cluster_ew']['t_stat']}, **p={hb['2026_May_Dec_OOS']['cluster_ew']['p_value']}**) · 포트 누적 **{hb['2026_May_Dec_OOS']['portfolio']['cumulative_return_pct']:+.2f}%** · MDD {hb['2026_May_Dec_OOS']['portfolio']['mdd_realized_pct']}% / 1H {hb['2026_May_Dec_OOS']['portfolio']['mdd_hourly_close_pct']}% · Sharpe {hb['2026_May_Dec_OOS']['portfolio']['sharpe_ann_cluster']} · Calmar {hb['2026_May_Dec_OOS']['portfolio']['calmar_cum_over_mdd_realized']}",
        f"- 1차 73일(in-sample): n={eb['IS_73d']['n']} · k={eb['IS_73d']['k']} · 평균 {eb['IS_73d']['trade_level']['mean_pct']:+.2f}% · 일바스켓 {eb['IS_73d']['cluster_ew']['mean_pct']:+.3f}% (p={eb['IS_73d']['cluster_ew']['p_value']}) · 108일 합산 n={hb['ALL_108d']['n']} · k={hb['ALL_108d']['k']} · 평균 {hb['ALL_108d']['trade_level']['mean_pct']:+.2f}% · 일바스켓 {hb['ALL_108d']['cluster_ew']['mean_pct']:+.3f}% (p={hb['ALL_108d']['cluster_ew']['p_value']})",
        f"- OOS에서 승률 74.2% · SL 0건은 강점이나, 표본이 A보다 작고(k=18) 평균·t 모두 A보다 약하다. 게다가 B 75건 중 64건이 A에도 해당(A만 51건 · B만 11건) — **독립적인 새 정보라기보다 A의 부분집합 성격**. → **A를 대표 규칙으로 두고, B를 따로 쓸 필요는 없다.**",
        "",
        "### 4) UNI", "",
        f"- 108일 **{out['UNI']['n']}건 · {out['UNI']['k']}일 전부 익절(승률 100%)**, 평균 {out['UNI']['trade_level']['mean_pct']:+.2f}%, 중앙 {out['UNI']['trade_level']['median_pct']:+.2f}%, SL 0건, 합계 +{out['UNI']['trade_level']['sum_pct']:.2f}%. 다만 9건(다른 종목과 독립 표본으로는 k=9)이라 통계적 근거로는 약하다 — 예쁜 우연일 수 있다.",
        "",
        "### 한 줄 결론", "",
        "**동결 원규칙(Baseline)은 108일 전체에서도 NO-GO. 사후 필터 Hyp A는 신규 35일 OOS에서도 통했지만(p=0.087, 108일 합산 p=0.036) 아직 유의·표본이 부족해 소액 모의까지만. Hyp B는 A와 대부분 겹쳐 독립 가치가 작다.**",
        "",
    ]
    with open(OUT_MD, "w", encoding="utf-8") as f:
        f.write("\n".join(md))

    # ---------------- 콘솔 요약
    def pf_line(s):
        if not s.get("n"):
            return "n=0"
        cl = s["cluster_ew"]
        tl = s["trade_level"]
        p = s["portfolio"]
        return (f"n={s['n']:3d} k={s['k']:2d} win={tl['win_rate_pct']:5.1f}% mean={tl['mean_pct']:+6.2f}% "
                f"med={tl['median_pct']:+6.2f}% SL={tl['sl_hit_rate_pct']:5.1f}% | "
                f"clmean={cl.get('mean_pct'):+.3f}% t={cl.get('t_stat')} p={cl.get('p_value')} | "
                f"cum={p.get('cumulative_return_pct'):+.2f}% mddR={p.get('mdd_realized_pct')}% "
                f"mddH={p.get('mdd_hourly_close_pct')}% sharpe={p.get('sharpe_ann_cluster')} "
                f"calmar={p.get('calmar_cum_over_mdd_realized')}")

    for rname in rules:
        print("==", rname)
        for pname in periods:
            print(f"  {pname:18s}", pf_line(out["rules"][rname][pname]))
    print("== UNI", out["UNI"]["n"], "trades,", out["UNI"]["k"], "dates")
    print(json.dumps(out["UNI"]["trade_level"], ensure_ascii=False))
    for t in uni_out["trades"]:
        print("  ", t)
    return out


if __name__ == "__main__":
    main()
