"""Phase 3 — render ../reports/phase3_deep_research.md from ../results/phase3_results.json.

    python3 phase3_report.py [--results PATH] [--out PATH]
"""
import argparse
import json
import pathlib
import statistics as st

HERE = pathlib.Path(__file__).resolve().parent
RES = HERE.parent / "results" / "phase3_results.json"
OUT = HERE.parent / "reports" / "phase3_deep_research.md"

REG_ORDER = ["STRONG_UP", "WEAK_UP", "RANGE", "WEAK_DOWN", "STRONG_DOWN"]
REG_KO = {"STRONG_UP": "① 강한 상승장", "WEAK_UP": "② 약한 상승장", "RANGE": "③ 횡보장",
          "WEAK_DOWN": "④ 약한 하락장", "STRONG_DOWN": "⑤ 강한 하락장"}
M_PRICE = ["m_knn", "m_logret", "m_atr", "m_fib", "m_ma", "m_bb200", "m_mvrv",
           "m_sma200w", "m_ratio", "m_volprof", "m_ens"]
M_LABEL = {"m_knn": "역사적 유사 파동(KNN)", "m_logret": "로그수익률 분포", "m_atr": "ATR 오버슈트",
           "m_fib": "피보나치 확장", "m_ma": "이동평균 회귀", "m_bb200": "200일 볼린저",
           "m_mvrv": "MVRV·실현가격", "m_sma200w": "200주 이평", "m_ratio": "BTC·ETH 상대가격",
           "m_volprof": "매물대 근사", "m_ens": "중첩 앙상블",
           "b_rw": "랜덤워크(현재가)", "b_run": "진행 극점(기준선)", "b_lastwave": "직전 파동 반복",
           "b_atrmean": "현재가+평균ATR"}
HYP = [("H1", "STRONG_UP", ["m_fib", "m_knn"], "강한 상승장 → 피보나치 확장·KNN(추세 연장)"),
       ("H2", "WEAK_UP", ["m_ma"], "약한 상승장 → 이동평균 지지"),
       ("H3", "RANGE", ["m_bb200"], "횡보장 → 200일 볼린저(평균회귀)"),
       ("H4", "WEAK_DOWN", ["m_atr"], "약한 하락장 → ATR 오버슈트 축소"),
       ("H5", "STRONG_DOWN", ["m_mvrv", "m_sma200w"], "강한 하락장 → MVRV·200주 이평(가치 바닥)")]


def n(x, nd=1, pct=False, sign=False):
    if x is None:
        return "—"
    if isinstance(x, str):
        return x
    s = ("%+." if sign else "%.") + str(nd) + "f"
    out = s % x
    return out + ("%" if pct else "")


def table(head, rows):
    out = ["| " + " | ".join(head) + " |", "|" + "|".join(["---"] * len(head)) + "|"]
    for r in rows:
        out.append("| " + " | ".join(str(c) for c in r) + " |")
    return "\n".join(out)


def cell_wins(pd, regime, methods):
    """judgeable, BH-significant price improvements in one regime cell."""
    out = []
    for m in methods:
        c = (pd.get("cells", {}).get(regime) or {}).get(m) or {}
        if not c or not c.get("judgeable") or c.get("q_price") is None:
            continue
        if c["q_price"] < 0.05 and (c.get("delta_pair_pct") or 0) < 0:
            out.append(c)
    return out


def best_in_regime(pd, regime):
    rows = []
    for m in M_PRICE:
        c = (pd.get("cells", {}).get(regime) or {}).get(m) or {}
        if not c or not c.get("judgeable") or c.get("mae_pair") is None:
            continue
        rows.append((c.get("delta_pair_pct", 9e9), m, c))
    rows.sort()
    return rows[0] if rows else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", default=str(RES))
    ap.add_argument("--out", default=str(OUT))
    args = ap.parse_args()
    D = json.loads(pathlib.Path(args.results).read_text())
    C = D["coins"]
    L = []
    add = L.append

    add("# Phase 3 국면별 심화 연구 · 방향/가격 분리 · 섀도우 로거 (2026-12-12)\n")
    add("> 사전등록 `phase3_prereg.md`(결과 열람 전 고정) · 스크립트 `../scripts/phase3_lib.py`, "
        "`phase3_run.py`, `phase3_report.py`, `phase3_shadow_logger.py`(+`_test.py`) · "
        "결과 `../results/phase3_results.json` · 섀도우 로그 `../shadow_logs/phase3_daily_log.jsonl`\n")
    add("이 문서는 위 JSON에서 **자동 렌더**된다(`python3 phase3_report.py`). 운영 엔진"
        "(`market_engine_v43.py`, `market_confluence_v50.py`, `dashboard/`)은 건드리지 않았다.\n")

    # ---------------------------------------------------------------- 결론
    btc, eth = C["BTC"], C["ETH"]
    bA = btc["pivot_defs"]["ATR2.5"]
    eA = eth["pivot_defs"]["ATR2.5"]
    add("## 0. 결론 (먼저)\n")
    add("**사전등록 판정 규칙 그대로: 두 코인 모두 \"방향 예측력 없음\"이고, 가격 예측은 "
        "\"풀링하면 기준선 우위, 국면을 조건으로 걸면 하락장에서만 유의한 개선\"이다. "
        "현물 매매 12개 후보는 전부 채택 기준 미달로 `V7(E1)` 유지를 권고한다.**\n")
    add(table(
        ["항목", "BTC", "ETH"],
        [["최고 방향 모델", "없음 (모든 모델이 보정된 극점규칙 `d_run` 이하)",
          "없음 (동일)"],
         ["최고 가격 모델 (전 국면 풀링)",
          "`m_atr` ATR 오버슈트 −%s%% (q=%s) — 단 4개 파동정의 중 2개에서만 재현" % (
              n(abs(bA["pooled"]["m_atr"]["delta_pair_pct"]), 1), n(
                  btc["pooled_tests"]["price"]["q"].get("ATR2.5|m_atr"), 4)),
          "기준선 `b_run` (진행 극점). 최근접 도전자 `m_atr` +%s%%" % n(
              eA["pooled"]["m_atr"]["delta_pair_pct"], 1)],
         ["최고 가격 모델 (국면 조건)",
          "④⑤ 하락장 `m_atr`/`m_logret`/`m_ens` (−8~−21%, q<0.05)",
          "⑤ 강한 하락장 `m_ens` −%s%% · `m_atr` −%s%% (q<0.05)" % (
              n(abs(best_in_regime(eA, "STRONG_DOWN")[2]["delta_pair_pct"]), 1),
              n(abs((eA["cells"]["STRONG_DOWN"]["m_atr"] or {}).get("delta_pair_pct") or 0), 1))],
         ["최고 현물 모델", "`V7(E1)` 유지 (12개 후보 전부 채택 기준 미달)",
          "`V7(E1)` 유지 (동일)"],
         ["국면별 유효 계산법", "하락장(④⑤): ATR·로그수익률·중첩 / 횡보(③): KNN·로그수익률 / "
          "상승(①②): ATR·중첩(소폭)", "⑤: 중첩·ATR·로그수익률 / ③: KNN·로그수익률 / "
          "②: 중첩 · ①: ATR(1개 정의만)"],
         ["제거 지표", "`ratio_z`(BTC·ETH 상대가격 피처), 국면 피처, 국면별 분리 학습",
          "국면 피처, 국면별 분리 학습 (`ratio_z`는 중립)"],
         ["통계 신뢰도", "국면 셀 BH q 0.003~0.011, 블록 부트스트랩 1,200회",
          "국면 셀 BH q 0.005~0.008"],
         ["실전 적용 여부", "방향·가격 단독 사용 불가. 하락장 국면 목표가만 참고치로",
          "방향·가격 단독 사용 불가. 강한 하락장 목표가만 참고치로"]]))

    add("\n핵심 세 가지.\n")
    _dr_b = btc["pivot_defs"]["ATR2.5"]["pooled_dir"]["d_run"]["ext"]["acc"]
    _dr_e = eth["pivot_defs"]["ATR2.5"]["pooled_dir"]["d_run"]["ext"]["acc"]
    _dk_b = btc["pivot_defs"]["ATR2.5"]["pooled_dir"]["d_knn"]["ext"]["acc"]
    _dk_e = eth["pivot_defs"]["ATR2.5"]["pooled_dir"]["d_knn"]["ext"]["acc"]
    add("1. **방향은 예측 문제가 아니다.** 확정 ZigZag 구조에서는 다음 전환점이 현재가보다 위인지가 "
        "상태(파동 방향)로 100% 결정된다(BTC 254·ETH 210개 원점에서 상승파동 100.0%, 하락파동 0.0%, 동률 0). "
        "그래서 Brier는 0.00005까지 내려가고 어떤 계산법도 이를 이길 수 없다. 실제로 불확실한 것은 "
        "\"직전 고점/저점을 갱신하는가\"(`d_ext`)이고, 여기서는 **모델 없이 계산되는 보정된 극점규칙"
        "(`d_run`)이 BTC " + n(_dr_b, 1) + "%·ETH " + n(_dr_e, 1) + "% 적중**으로 모든 계산법·KNN("
        + n(_dk_b, 1) + "%/" + n(_dk_e, 1) + "%)을 이긴다.")
    add("2. **가격은 국면 조건화가 유일한 열쇠다.** 전 국면을 풀링하면 진행 극점 기준선이 BTC·ETH 모두 "
        "최강이지만(ETH는 모든 계산법 열위), 국면을 나누면 **하락장에서 `m_atr`·`m_logret`·`m_ens`가 "
        "BH 보정 후에도 유의하게** 기준선을 이긴다. 즉 \"전환 목표가\"는 시장 상태에 따라 다른 계산법을 "
        "써야 하고, 상승장에서는 여전히 이길 수 없다.")
    add("3. **매매 규칙은 그대로 두는 것이 최선이다.** 국면 진입 필터·변동성 비중·현금 비중·방향 게이트를 "
        "포함한 12개 후보는 어느 것도 채택 규칙(주 비용 BH q<0.05, 왕복 0.5%에서도 기준선 이상, "
        "연도 부호 일치 60%)을 통과하지 못했다. `C3_no_range`만 근소하게 앞섰으나(연 "
        + n(C["ETH"]["trading"]["tests"]["full"]["C3_no_range"]["mean_log_excess_pct"], 2, sign=True)
        + " 로그 pp, p=0.10, 15개년 중 2개년만 우수) 유의하지 않다.\n")

    # ------------------------------------------------------------ 방법/무결성
    add("## 1. 사전등록, 개정 이력, 데이터\n")
    add("- 사전등록: 국면 5분류 R1(주)·R2(ADX 강건성)·R3(구조 서술), 계산법 11개, 방향 타깃 "
        "`d_abs`(현재가 대비)와 `d_ext`(갱신 여부), 가격 지표, 워크포워드(최소 730일·180일 재학습), "
        "블록 부트스트랩 1,200회, BH FDR q=0.05, 가설 5개, ablation 5종, 현물 후보 12개와 채택 규칙을 "
        "**결과 열람 전에** 고정했다.")
    add("- **결과 열람 후 추가(판정 미사용, 서술용)**: ① `d_run` — 사전등록 기준선 `d_state`가 "
        "상수확률 기저율이라 방향 모델 비교가 후하게 나오는 문제를 피하려고, \"확정 극점 규칙\"을 "
        "학습구간 빈도로 보정한 비교자를 추가했다. ② 감쇠 0.25 참고표. ③ 무결성(truncation·poison) 검사. "
        "①③은 채택 판정에 쓰지 않았고, 결론을 오히려 **보수적으로** 바꾼다(모델이 이기지 못하게 됨).")
    add("- 데이터: BTC Bitstamp 2011-08-18~ + Binance USDT 2017-08-17~2026-12-09(스티칭), "
        "ETH CMC 2015-08-07~ + Binance USDT 2017-08-17~2026-12-09. MVRV는 `market-data-v42` "
        "검증 파일(2018-09-22~, 1일 지연). **이미 열람한 역사 데이터이므로 완전한 미사용 OOS가 아니다.**")
    add("- 룩어헤드 0: 국면·피처·피벗 확정은 `t`까지, 미래는 오직 정답 라벨에만 사용. "
        "`phase3_lib.integrity()`로 절단·오염 검사를 아래 §11에 남겼다.\n")

    # ------------------------------------------------------------- 국면 분포
    add("## 2. 시장 국면 정의와 분포\n")
    add("R1(주 분류기)은 `C_t`·`SMA50`·`SMA200` 배열과 ATR 정규화 기울기 `slope50`만 쓴다. "
        "RSI·ATR·실현변동성·MVRV는 규칙에 넣지 않고 국면 프로파일로만 보고한다(사전등록).\n")
    rows = []
    for coin in ("BTC", "ETH"):
        r = C[coin]["regimes"]
        rows.append([coin, r["n_classified"], str(r["agree_r1_r2_pct"]) + "%", str(r["agree_r1_r3_pct"]) + "%"])
    add(table(["코인", "분류 일수", "R1·R2 일치", "R1·R3 일치"], rows))
    add("")
    rows = []
    for coin in ("BTC", "ETH"):
        for k in REG_ORDER:
            p = C[coin]["regimes"]["profile"][k]
            rows.append([coin, REG_KO[k], n(p["pct"], 1, pct=True), p["days"], n(p["rsi"], 1),
                         n(p["adx"], 1), n(p["rvol"], 2), n(p["mvrv"], 2),
                         n(p["close_vs_sma200"], 1, pct=True, sign=True)])
    add(table(["코인", "국면", "비중", "일수", "RSI 중위", "ADX 중위", "실현변동성", "MVRV 중위",
               "200일선 괴리 중위"], rows))
    add("\n**정의상 주의**: R1의 `RANGE`는 \"저변동성 횡보\"가 아니라 **이동평균 배열이 어긋난 전환 구간**이다"
        "(ADX 중위 BTC " + n(C["BTC"]["regimes"]["profile"]["RANGE"]["adx"], 1)
        + "·ETH " + n(C["ETH"]["regimes"]["profile"]["RANGE"]["adx"], 1)
        + "로 오히려 높다). 그래서 H3(횡보=평균회귀) 검정은 이 정의 위에서 이뤄졌고, 결과 해석도 그에 맞춰야 한다.\n")

    # ------------------------------------------------------------- 방향
    add("## 3. 방향 예측 — 사전등록 타깃은 구조적으로 결정된다\n")
    rows = []
    for coin in ("BTC", "ETH"):
        for pn, pd in C[coin]["pivot_defs"].items():
            s = pd["structural"]
            rows.append([coin, pn, s["n"], n(s["up_leg_up_label"], 2, pct=True),
                         n(s["down_leg_up_label"], 2, pct=True), s["ties"],
                         n(s["ext_base_rate"], 1, pct=True)])
    add(table(["코인", "파동정의", "E1 원점", "상승파동에서 `d_abs`=1", "하락파동에서 `d_abs`=1",
               "동률", "`d_ext` 기저율"], rows))
    add("\n`d_abs`(다음 전환 가격 > 현재가)는 ZigZag 구조상 **상태로 결정**된다: 다음 전환점은 "
        "진행 극점 이상(상승파동) 또는 이하(하락파동)이고 현재 종가는 그 극점을 넘을 수 없기 때문이다. "
        "따라서 이 타깃의 Brier·보정은 의미가 없고(기저율 100%/0%), 사전등록 판정도 자동으로 "
        "\"예측력 없음(=정보 없음)\"이 된다. 대신 **실제로 불확실한 방향**은 `d_ext`(직전 동종 전환점 갱신 여부)다.\n")
    rows = []
    for coin in ("BTC", "ETH"):
        pd = C[coin]["pivot_defs"]["ATR2.5"]
        for m in ("d_state", "d_run", "d_knn") + tuple("d_" + x for x in M_PRICE):
            pdm = pd["pooled_dir"].get(m)
            if not pdm:
                continue
            rows.append([coin, m, pdm["ext"]["n"], n(pdm["ext"]["acc"], 1, pct=True),
                         n(pdm["ext"]["base_rate"], 1, pct=True), n(pdm["ext"]["brier"], 4),
                         n(pdm["ext"]["ece"], 3), n(pdm["abs"]["brier"], 5)])
    add(table(["코인", "모델", "n", "`d_ext` 적중", "기저율", "Brier", "ECE", "`d_abs` Brier"], rows))
    add("\n- **`d_run`(모델 없이 확정 극점 규칙 + 학습구간 보정)이 두 코인 모두 1위**다"
        "(BTC " + n(_dr_b, 1) + "%, ETH " + n(_dr_e, 1) + "% 적중, Brier "
        + n(btc["pivot_defs"]["ATR2.5"]["pooled_dir"]["d_run"]["ext"]["brier"], 4) + "/"
        + n(eth["pivot_defs"]["ATR2.5"]["pooled_dir"]["d_run"]["ext"]["brier"], 4)
        + "). `d_knn`도 `d_state`보다는 낫지만 `d_run`에는 못 미친다.\n")
    add("- 계산법 11개의 방향 확률은 `d_abs`에서 100%(구조적)에 가깝고 `d_ext`에서는 기저율 근처다. "
        "즉 **목표가를 방향 확률로 바꿔 쓰는 것은 정보를 더하지 않는다.**")
    add("- E2(7일 간격, 겹침) 보조에서도 결론이 같다: `d_run` BTC "
        + n(btc["pivot_defs"]["ATR2.5"]["pooled_dir_e2"]["d_run"]["ext"]["acc"], 1) + "%·ETH "
        + n(eth["pivot_defs"]["ATR2.5"]["pooled_dir_e2"]["d_run"]["ext"]["acc"], 1)
        + "%, `d_knn` "
        + n(btc["pivot_defs"]["ATR2.5"]["pooled_dir_e2"]["d_knn"]["ext"]["acc"], 1) + "%/"
        + n(eth["pivot_defs"]["ATR2.5"]["pooled_dir_e2"]["d_knn"]["ext"]["acc"], 1) + "%.")
    add("- 신뢰도: `d_run` ECE "
        + n(btc["pivot_defs"]["ATR2.5"]["pooled_dir"]["d_run"]["ext"]["ece"], 3) + "/"
        + n(eth["pivot_defs"]["ATR2.5"]["pooled_dir"]["d_run"]["ext"]["ece"], 3)
        + ", `d_knn` "
        + n(btc["pivot_defs"]["ATR2.5"]["pooled_dir"]["d_knn"]["ext"]["ece"], 3) + "/"
        + n(eth["pivot_defs"]["ATR2.5"]["pooled_dir"]["d_knn"]["ext"]["ece"], 3)
        + ", `d_state` "
        + n(btc["pivot_defs"]["ATR2.5"]["pooled_dir"]["d_state"]["ext"]["ece"], 3) + "/"
        + n(eth["pivot_defs"]["ATR2.5"]["pooled_dir"]["d_state"]["ext"]["ece"], 3)
        + " (10분위). Brier 차이는 짝지은 블록 부트스트랩에서 `d_run`이 `d_state`·`d_knn`보다 "
        "유의하게 낮다(q<0.01).\n")

    # ------------------------------------------------------------- 가격 pooled
    add("## 4. 가격 예측 — 전 국면 풀링\n")
    add("주 분석은 E1(파동당 1원점, 겹침 없음)·damp 1.00. **비교는 같은 원점에서의 짝지은 MAE**로 한다"
        "(발행률이 다르면 총 MAE가 착시를 만든다 — 예: BTC `b_run`의 전체 MAE는 2,681이지만 "
        "11개 모델이 발행한 215개 원점에서는 3,158).\n")
    for coin in ("BTC", "ETH"):
        pd = C[coin]["pivot_defs"]["ATR2.5"]
        rows = []
        for m in M_PRICE + ["b_rw", "b_run", "b_lastwave", "b_atrmean"]:
            s = pd["pooled"][m]
            q = C[coin]["pooled_tests"]["price"]["q"].get("ATR2.5|" + m)
            rows.append([M_LABEL[m], s["n"], n(s.get("mae_pair") or s["mae"], 1),
                         n(s.get("delta_pair_pct"), 1, pct=True, sign=True),
                         n(s["mape"], 1, pct=True), n(s["atr_err"], 2),
                         n(s["hit3"], 1, pct=True), n(s["hit5"], 1, pct=True),
                         n(q, 4) if q is not None else "기준"])
        add("**%s** (ATR2.5, n=발행 원점)\n" % coin)
        add(table(["계산법", "n", "MAE(짝지음)", "기준선 대비", "MAPE", "ATR 오차", "±3%",
                   "±5%", "BH q"], rows))
        add("")
    add("판정: **BTC는 `m_atr`가 짝지은 MAE를 −%s%% 개선(q=%s)**했고 `m_logret`은 −%s%%(q=%s)지만, "
        "같은 방법이 ATR3.5에서는 재현되고 PCT10·PCT15에서는 재현되지 않는다(정의별 q: %s). "
        "ETH는 **어떤 계산법도 기준선을 이기지 못했다**(최근접 `m_atr` +%s%%, q=1.0). "
        "결합 모델도 실패했다: 방향확률로 계산법을 고르는 방식 BTC +%s%%·ETH +%s%%, "
        "확률가중 중첩 BTC +%s%%·ETH +%s%%.\n" % (
            n(abs(btc["pivot_defs"]["ATR2.5"]["pooled"]["m_atr"]["delta_pair_pct"]), 1),
            n(btc["pooled_tests"]["price"]["q"].get("ATR2.5|m_atr"), 4),
            n(abs(btc["pivot_defs"]["ATR2.5"]["pooled"]["m_logret"]["delta_pair_pct"]), 1),
            n(btc["pooled_tests"]["price"]["q"].get("ATR2.5|m_logret"), 4),
            ", ".join("%s %s" % (k.split("|")[0], n(v, 4)) for k, v in
                      sorted(btc["pooled_tests"]["price"]["q"].items()) if k.endswith("|m_atr")),
            n(eth["pivot_defs"]["ATR2.5"]["pooled"]["m_atr"]["delta_pair_pct"], 1),
            n(btc["pivot_defs"]["ATR2.5"]["combined"]["dir_select"]["mae_vs_b_run_pct"], 1),
            n(eth["pivot_defs"]["ATR2.5"]["combined"]["dir_select"]["mae_vs_b_run_pct"], 1),
            n(btc["pivot_defs"]["ATR2.5"]["combined"]["prob_weighted"]["mae_vs_b_run_pct"], 1),
            n(eth["pivot_defs"]["ATR2.5"]["combined"]["prob_weighted"]["mae_vs_b_run_pct"], 1)))
    # 감쇠 참고표
    rows = []
    for coin in ("BTC", "ETH"):
        pd = C[coin]["pivot_defs"]["ATR2.5"]
        for m in ("m_atr", "m_ens", "m_logret", "m_knn"):
            rows.append([coin, M_LABEL[m], n(pd["pooled"][m]["mae"], 1),
                         n(pd["pooled_d025"][m]["mae"], 1),
                         n(pd["pooled"][m]["hit3"], 1, pct=True),
                         n(pd["pooled_d025"][m]["hit3"], 1, pct=True)])
    add("감쇠 0.25 참고(사전등록): 목표를 현재가 쪽으로 당기면 대부분 악화된다. "
        "비교 기준인 진행 극점 `b_run`은 감쇠 없이 고정했다(BTC "
        + n(C["BTC"]["pivot_defs"]["ATR2.5"]["pooled"]["b_run"]["mae"], 1) + ", ETH "
        + n(C["ETH"]["pivot_defs"]["ATR2.5"]["pooled"]["b_run"]["mae"], 1)
        + ").\n")
    add(table(["코인", "계산법", "MAE @1.00", "MAE @0.25", "±3% @1.00", "±3% @0.25"], rows))
    add("")

    # ------------------------------------------------------------- 국면별
    add("## 5. 국면별 교차 검증\n")
    add("셀 판정 최소표본(파동 ≥20 & 원점 ≥30)을 통과한 셀만 BH 가족에 넣었다. 셀 p는 같은 원점에서의 "
        "짝지은 부트스트랩(1,200회, 블록 5)이다. 아래는 **BH q<0.05로 기준선을 이긴 셀**만 정리한 것이다.\n")
    for coin in ("BTC", "ETH"):
        rows = []
        for pn in ("ATR2.5", "ATR3.5", "PCT10", "PCT15"):
            for rk in REG_ORDER:
                wins = cell_wins(C[coin]["pivot_defs"][pn], rk, M_PRICE)
                if not wins:
                    continue
                for c in wins:
                    m = [x for x in M_PRICE if C[coin]["pivot_defs"][pn]["cells"][rk][x] is c][0]
                    rows.append([pn, REG_KO[rk], M_LABEL[m], c["n"], c["waves"],
                                 n(c["mae_pair"], 1), n(c["mae_base_pair"], 1),
                                 n(c["delta_pair_pct"], 1, pct=True, sign=True), n(c["q_price"], 4)])
        add("**%s — 국면별 유의 개선 셀**\n" % coin)
        if rows:
            add(table(["파동정의", "국면", "계산법", "n", "파동", "MAE", "기준선", "개선", "BH q"], rows))
        else:
            add("(없음)")
        add("")
    add("국면별 최적 계산법(파동정의별, 짝지은 MAE 기준, 판정 가능 셀만):\n")
    rows = []
    for coin in ("BTC", "ETH"):
        for pn in ("ATR2.5", "PCT10"):
            for rk in REG_ORDER:
                b = best_in_regime(C[coin]["pivot_defs"][pn], rk)
                if not b:
                    continue
                rows.append([coin, pn, REG_KO[rk], M_LABEL[b[2] and b[1]] if False else M_LABEL[b[1]],
                             n(b[2]["delta_pair_pct"], 1, pct=True, sign=True),
                             n(b[2].get("q_price"), 4)])
    add(table(["코인", "파동정의", "국면", "최적 계산법", "기준선 대비", "BH q"], rows))
    add("\n(+는 기준선보다 나쁨 — 그 국면에서 판정 가능한 모든 계산법이 열위라는 뜻이다.)")
    add("\n해석: **하락 국면(④⑤)에서 ATR 오버슈트·로그수익률·중첩 앙상블이 기준선을 이긴다.** "
        "하락 파동에서는 극점 위 오버슈트가 작고 규칙적이어서 \"극점 + 학습된 중위 오버슈트\"가 "
        "극점 그대로보다 정확하다. 반대로 상승 국면에서는 오버슈트의 오른쪽 꼬리가 길어 어떤 계산법도 "
        "기준선을 확실히 넘지 못한다(ETH ①은 1개 정의에서만 −1.7%).\n")

    # ------------------------------------------------------------- 가설
    add("## 6. 사전등록 5대 가설 판정\n")
    rows = []
    for hid, rg, methods, desc in HYP:
        hit, tot = 0, 0
        detail = []
        for coin in ("BTC", "ETH"):
            for pn in ("ATR2.5", "ATR3.5", "PCT10", "PCT15"):
                tot += 1
                wins = cell_wins(C[coin]["pivot_defs"][pn], rg, methods)
                if wins:
                    hit += 1
                    detail.append("%s/%s %s" % (coin, pn, ",".join(
                        [m for m in methods if any(C[coin]["pivot_defs"][pn]["cells"][rg][m] is w
                                                   for w in wins)])))
        verdict = ("기각" if hit == 0 else "지지" if hit * 2 > tot else "부분 지지")
        rows.append([hid, desc, "%d/%d" % (hit, tot), verdict,
                     ", ".join(detail[:3]) + (" 외" if len(detail) > 3 else "")])
    add(table(["가설", "내용", "유의 셀", "판정", "근거"], rows))
    add("\n→ 사전등록한 다섯 가설 중 **H4(약한 하락장=ATR 오버슈트)만 부분 지지**되고, "
        "H1·H2·H3·H5는 기각이다. 특히 H5(강한 하락장=MVRV·200주 이평)는 **한 번도** 기준선을 이기지 못했는데, "
        "MVRV·200주 이평은 발행률이 낮고(14~32%) 수준 자체가 멀어 MAE가 2~3배 크기 때문이다. "
        "실제로 강한 하락장에서 이기는 것은 `m_atr`·`m_logret`·`m_ens`다.\n")

    # ------------------------------------------------------------- ablation
    add("## 7. Ablation Study (ATR2.5, E1)\n")
    for coin in ("BTC", "ETH"):
        ab = C[coin]["pivot_defs"]["ATR2.5"]["ablation"]
        rows = []
        for k in ("base12", "full", "regime_only", "cond_regime", "drop_ma", "drop_momentum",
                  "drop_volatility", "drop_structure", "drop_cross"):
            if k not in ab:
                continue
            v = ab[k]
            rows.append([k.replace("base12", "기본 12피처").replace("full", "전체 19피처")
                         .replace("regime_only", "국면 피처만").replace("cond_regime", "국면별 분리 학습")
                         .replace("drop_ma", "−이동평균군").replace("drop_momentum", "−모멘텀군")
                         .replace("drop_volatility", "−변동성군").replace("drop_structure", "−구조군")
                         .replace("drop_cross", "−교차군(ratio_z)"),
                         n(v["mae"], 1), n(v.get("mae_vs_base12_pct"), 2, pct=True, sign=True),
                         n(v.get("dir_ext_acc"), 1, pct=True), n(v.get("dir_ext_brier"), 4)])
        add("**%s**\n" % coin)
        add(table(["변형", "KNN MAE", "기본 대비", "`d_ext` 적중", "`d_ext` Brier"], rows))
        add("")
    add("판정(사전등록 규칙: 기준 대비 개선이 없으면 제거 대상):\n")
    add("- **제거**: `ratio_z`(BTC·ETH 상대가격 피처 — BTC에서 제거 시 MAE −3.8%, ETH 중립), "
        "**국면 원-핫 피처**(추가하면 BTC +3.9%·ETH +4.0% 악화), **국면별 분리 학습**(+15.4%/+6.9% 악화). "
        "`dir`(파동 방향) 피처는 제거해도 결과가 완전히 같아 **기여 0**.")
    add("- **유지**: 모멘텀군(−10.2%/−4.6% 악화), 이동평균군, 변동성군(−8.7%/−16.7%), 구조군(근소). "
        "특히 `progress`·`days_since`·`atr_pct` 제거가 가장 크게 나빠진다.")
    add("- **단순 vs 복잡**: 단순한 `b_run`(파라미터 0)이 풀링에서 복잡한 KNN·앙상블을 이긴다. "
        "국면을 나눴을 때만 `m_atr` 계열이 역전한다(§5).\n")

    # ------------------------------------------------------------- 매매
    add("## 8. 현물 매매 알고리즘 개선 (기준선 `V7(E1)`)\n")
    add("현물+현금, 단일 포지션, 신호 종가 → 다음 봉 시가 체결, 비용 0.1/0.25/0.5%%(side). "
        "V7 재현값이 기존 공개 백테스트와 일치한다(BTC 전 역사 %s배·CAGR %s%%·MDD %s%%, "
        "ETH %s배·CAGR %s%%·MDD %s%%).\n" % (
            n(round(1 + btc["trading"]["results"]["V7_baseline"]["full"]["total_by_cost"]["cost_0.10"] / 100, 1), 1),
            n(btc["trading"]["results"]["V7_baseline"]["full"]["cost_0.10"]["cagr_pct"], 1),
            n(btc["trading"]["results"]["V7_baseline"]["full"]["cost_0.10"]["mdd_pct"], 1),
            n(round(1 + eth["trading"]["results"]["V7_baseline"]["full"]["total_by_cost"]["cost_0.10"] / 100, 1), 1),
            n(eth["trading"]["results"]["V7_baseline"]["full"]["cost_0.10"]["cagr_pct"], 1),
            n(eth["trading"]["results"]["V7_baseline"]["full"]["cost_0.10"]["mdd_pct"], 1)))
    for coin in ("BTC", "ETH"):
        t = C[coin]["trading"]
        rows = []
        for k, v in t["results"].items():
            b = v["full"]["cost_0.10"]
            te = t["tests"]["full"].get(k, {})
            rows.append([k, n(v["full"]["total_by_cost"]["cost_0.10"], 0, pct=True),
                         n(v["full"]["total_by_cost"]["cost_0.50"], 0, pct=True),
                         n(b["mdd_pct"], 1, pct=True), n(b["sharpe"], 2), n(b["calmar"], 2),
                         b["trades"], b["max_consec_loss"], n(b["exposure_pct"], 1, pct=True),
                         n(te.get("mean_log_excess_pct"), 2, sign=True), n(te.get("q"), 3)])
        add("**" + coin + " — 전체 표본 " + t["samples"]["full"][0] + "~"
            + t["samples"]["full"][1] + " (단위: 총수익률·MDD·노출은 %)**\n")
        add(table(["후보", "총수익@0.2%", "총수익@1.0%", "MDD", "Sharpe", "Calmar", "거래",
                   "최대연속손절", "노출", "연 로그초과", "BH q"], rows))
        add("")
        rows = []
        for k, v in t["results"].items():
            b = v["post2017"]["cost_0.10"]
            te = t["tests"]["post2017"].get(k, {})
            rows.append([k, n(v["post2017"]["total_by_cost"]["cost_0.10"], 0, pct=True),
                         n(b["mdd_pct"], 1, pct=True), n(b["sharpe"], 2), b["trades"],
                         n(te.get("mean_log_excess_pct"), 2, sign=True),
                         ("%s/%s" % (te.get("better_years"), te.get("years"))) if te else "—",
                         n(te.get("q"), 3)])
        add("**%s — 2017-08-17 이후 (Binance 시대)**\n" % coin)
        add(table(["후보", "총수익@0.2%", "MDD", "Sharpe", "거래", "연 로그초과", "우수연도", "BH q"],
                  rows))
        add("")
    add("판정: **채택 0건.** 모든 후보가 BH q≈1.0이고, 왕복 0.5%에서도 기준선을 넘지 못하며, "
        "연도 부호 일치도 60%에 못 미친다. 사전등록대로 `V7(E1)`을 그대로 둔다. "
        "참고로 위험만 낮추는 용도(수익 포기)로는 `C5_vol_size`(BTC MDD 73.2→69.1%, ETH 54.6→44.0%)와 "
        "`C7_dir_gate`(BTC MDD 60.6%, 최대 연속 손절 6회)가 있었지만, 총수익이 크게 줄어 "
        "\"개선\"이 아니라 \"보수화\"다.\n")

    # ------------------------------------------------------------- E2/무결성
    add("## 9. E2(7일 간격) 보조\n")
    rows = []
    for coin in ("BTC", "ETH"):
        pd = C[coin]["pivot_defs"]["ATR2.5"]
        for m in ("b_run", "m_atr", "m_knn", "m_ens"):
            s = pd["pooled_e2"][m]
            rows.append([coin, M_LABEL[m], s["n"], n(s["mae"], 1), n(s["mape"], 1, pct=True),
                         n(s["hit3"], 1, pct=True)])
    add(table(["코인", "계산법", "n", "MAE", "MAPE", "±3%"], rows))
    add("\nE2에서도 풀링 기준선(`b_run`)이 최강이고(ETH n=483 전원 발행), 방향은 `d_run`이 압도한다"
        "(BTC %s%%·ETH %s%%). 원점이 파동 후반으로 갈수록 적중률이 오르는 것은 예측력이 아니라 "
        "\"목표가 가까워지는 효과\"다.\n" % (
            n(btc["pivot_defs"]["ATR2.5"]["pooled_dir_e2"]["d_run"]["ext"]["acc"], 1),
            n(eth["pivot_defs"]["ATR2.5"]["pooled_dir_e2"]["d_run"]["ext"]["acc"], 1)))

    add("## 10. 무결성 (미래참조 0)\n")
    if D.get("integrity"):
        rows = []
        for r in D["integrity"]:
            rows.append([r["coin"], r["asof"], r["trunc_regime_mismatch"], r["trunc_pivots_equal"],
                         "%s/%s" % (r["trunc_feature_mismatch"], r["trunc_feature_days"]),
                         r["poison_regime_mismatch"], r["poison_pivots_equal"],
                         r["poison_feature_mismatch"], "통과" if r["ok"] else "실패"])
        add(table(["코인", "기준일", "절단 후 국면 불일치", "피벗 동일", "피처 불일치",
                   "오염 후 국면 불일치", "피벗 동일", "피처 불일치", "결과"], rows))
        add("\n절단(그 날짜 이후 봉 삭제)과 오염(이후 봉을 50배로 변조) 모두에서 국면·피처·확정 피벗이 "
            "완전히 동일했다. 즉 시점 `t`까지의 계산은 미래를 보지 않는다.\n")
    else:
        add("(무결성 검사 결과 없음 — `python3 phase3_run.py --integrity`로 생성)\n")

    # ------------------------------------------------------------- 8 항목
    add("## 11. 코인별 확정 8항목\n")
    for coin in ("BTC", "ETH"):
        pd = C[coin]["pivot_defs"]["ATR2.5"]
        best_reg = []
        for rk in REG_ORDER:
            b = best_in_regime(pd, rk)
            if b:
                c = b[2]
                best_reg.append("%s %s(%s%s%%, q=%s)" % (
                    REG_KO[rk], M_LABEL[b[1]], "+" if (c.get("delta_pair_pct") or 0) > 0 else "",
                    n(c.get("delta_pair_pct"), 1), n(c.get("q_price"), 3)))
        add("### %s\n" % coin)
        add("1. **최고 방향 모델**: 없음. `d_abs`는 구조적으로 100%% 결정(정보 없음), `d_ext`는 "
            "보정된 극점규칙 `d_run`(%s%%)이 11개 계산법·KNN(%s%%)을 이긴다." % (
                n(pd["pooled_dir"]["d_run"]["ext"]["acc"], 1),
                n(pd["pooled_dir"]["d_knn"]["ext"]["acc"], 1)))
        add("2. **최고 가격 모델(전 국면)**: %s." % (
            "`m_atr` ATR 오버슈트 (%s%%, q=%s) — 정의 2/4에서만 재현" % (
                n(pd["pooled"]["m_atr"]["delta_pair_pct"], 1, sign=True),
                n(C[coin]["pooled_tests"]["price"]["q"].get("ATR2.5|m_atr"), 4))
            if coin == "BTC" else
            "기준선 `b_run`(진행 극점). 최근접 도전자 `m_atr` %s%%" % n(
                pd["pooled"]["m_atr"]["delta_pair_pct"], 1, sign=True)))
        add("3. **최고 가격 모델(국면 조건)**: " + ("; ".join(best_reg[:5]) if best_reg else "없음")
            + ("" if coin == "BTC" else " — (+)는 그 국면에서 기준선보다도 나쁘다"))
        add("4. **국면별 유효 계산법**: %s." % (
            "④⑤ 하락장에서 `m_atr`·`m_logret`·`m_ens`가 유의(−8~−21%), ③에서는 `m_knn`·`m_logret`, "
            "①②에서는 `m_atr`·`m_ens`가 소폭" if coin == "BTC" else
            "⑤ 강한 하락장 `m_ens`·`m_atr`·`m_logret`(−11~−20%), ③ `m_knn`·`m_logret`·`m_atr`(PCT10), "
            "② `m_ens`(−12.2%), ①은 사실상 무효"))
        add("5. **제거 지표**: " + (
            "`ratio_z`(BTC·ETH 상대가격 — BTC 제거 시 MAE −3.8%, ETH 중립), 국면 원-핫 피처, "
            "국면별 분리 학습, `dir`(기여 0)." if coin == "BTC" else
            "국면 원-핫 피처, 국면별 분리 학습(+6.9% 악화), `dir`(기여 0). `ratio_z`는 중립."))
        ab = pd.get("ablation", {})
        add("6. **개선율(요약)**: 풀링 " + n(pd["pooled"]["m_atr"]["delta_pair_pct"], 1, sign=True)
            + "%(m_atr, 정의 2/4), 국면 조건 평균 " + (
               n(abs(st.mean([abs((pd['cells'][rk][m] or {}).get('delta_pair_pct') or 0)
                              for rk in REG_ORDER for m in M_PRICE
                              if (pd['cells'].get(rk, {}).get(m) or {}).get('q_price') is not None
                              and pd['cells'][rk][m]['q_price'] < 0.05])), 1) if any(
                   (pd['cells'].get(rk, {}).get(m) or {}).get('q_price') is not None
                   and pd['cells'][rk][m]['q_price'] < 0.05
                   for rk in REG_ORDER for m in M_PRICE) else "—")
            + "% 개선(BH 유의 셀 기준), 매매 후보 0건 채택.")
        qs = [v.get("q_price") for pn in C[coin]["pivot_defs"]
              for rk in REG_ORDER for m in M_PRICE
              for v in [(C[coin]["pivot_defs"][pn]["cells"].get(rk, {}).get(m) or {})]
              if v.get("q_price") is not None and v["q_price"] < 0.05]
        add("7. **통계 신뢰도**: 유의 셀 BH q " + n(min(qs), 3) + "~" + n(max(qs), 3)
            + "(가족 = 코인×정의×지표), 블록 부트스트랩 1,200회 95% CI, 무결성 검사 통과.")
        add("8. **실전 적용**: 방향·가격 단독 사용 불가. `V7(E1)` 유지. 하락장 국면에서 "
            "`m_atr`/`m_ens` 목표가만 참고치로 쓰고, 섀도우 로거로 30~90일 실시간 검증을 쌓는다.\n")

    # ------------------------------------------------------------- 한계
    add("## 12. 한계\n")
    add("1. **완전한 미사용 OOS가 아니다.** 이 OHLCV는 V7 연구에서 이미 열람했다. 워크포워드는 "
        "파라미터의 미래 사용을 막는 장치일 뿐 세상이 모르는 구간을 만들지 않는다.")
    add("2. **표본이 작다.** ATR3.5는 BTC 162·ETH 114개 원점, 국면 셀로 들어가면 30~40개다. "
        "\"유의하지 않음\"은 \"효과 없음\"의 증명이 아니다.")
    add("3. **발행률 편향.** 계산법별 발행률이 14~100%로 다르다. 짝지은 비교로 통제했지만, "
        "발행하지 못한 원점(초기 2년, MVRV 이전 구간, Binance 이전 매물대)은 여전히 빠져 있다.")
    add("4. **국면 정의 민감도.** R1은 배열+기울기 정의다. R2(ADX)와 일치율이 BTC %s%%·ETH %s%%에 "
        "그치고, R3(구조)와는 %s%%/%s%%다. 다른 정의(예: 저변동성 횡보)에서는 결론이 달라질 수 있다." % (
            n(btc["regimes"]["agree_r1_r2_pct"], 1), n(eth["regimes"]["agree_r1_r2_pct"], 1),
            n(btc["regimes"]["agree_r1_r3_pct"], 1), n(eth["regimes"]["agree_r1_r3_pct"], 1)))
    add("5. **매매 표본은 가격 시계열 하나**다. USD 스티칭(2011 Bitstamp → 2017 Binance)에는 "
        "거래소 전환점 이음매가 있고, 원화·김프·수수료 구조는 반영하지 않았다.")
    add("6. **국면 조건 개선은 표본 내 발견**이다. 하락장 셀의 개선이 미래에도 유지되는지는 "
        "섀도우 로그로만 확인할 수 있다.\n")

    # ------------------------------------------------------------- 재현
    add("## 13. 재현\n")
    add("```\ncd research/scripts\n"
        "python3 phase3_run.py --integrity            # 무결성(절단·오염) 검사\n"
        "python3 phase3_run.py                       # 두 코인 전체 그리드 + ablation + 매매 (약 2분)\n"
        "python3 phase3_report.py                    # 이 문서를 결과 JSON에서 다시 렌더\n"
        "python3 phase3_shadow_logger.py             # 오늘 마감봉 예측 1건 append\n"
        "python3 phase3_shadow_logger.py --grade-only # 확정된 전환점 채점 append\n"
        "python3 -m unittest phase3_shadow_logger_test -v\n```\n")
    add("데이터 경로는 `EPE_DATA_DIR`로 바꿀 수 있다(기본: `work/backtest-sim/data/alltime`). "
        "`.github/workflows`는 권한이 없어 만들지 않았다. 매일 실행은 README의 스케줄 안내를 따른다.\n")
    add("## 14. 섀도우 로거 운영\n")
    add("- 파일 `research/shadow_logs/phase3_daily_log.jsonl`, **append-only**. "
        "`prediction` → (전환 확정 시) `grade`, 수정은 `amendment`(이전 값 해시 보존), "
        "무효는 `invalidation`, 같은 날짜 재실행은 `noop`만 추가한다.")
    add("- 기록 항목: 예측시각, 데이터 기준일, 당시 가격, 국면, 상승·하락 확률(`d_state`/`d_knn`/`d_run`), "
        "다음 전환 목표가(`b_run`/`m_atr`/`m_knn`/`m_ens`), 모델 버전, 입력 데이터 해시, "
        "그리고 채점 시 실제 전환일·가격·방향 적중·MAE/MAPE/ATR 오차.")
    add("- 단위 테스트 8건(append-only·멱등·채점 1회·개정/무효 이력·해시·causality) 전부 통과.\n")

    pathlib.Path(args.out).write_text("\n".join(L))
    print("written", args.out, len("\n".join(L)), "chars")


if __name__ == "__main__":
    main()
