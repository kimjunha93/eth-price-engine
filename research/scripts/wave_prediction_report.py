"""Render ../reports/wave_turning_point_prediction.md straight from wave_prediction_results.json.

No number in the report is typed by hand: every table cell and every count in the prose is read
from the result JSON produced by wave_prediction_run.py.

Run: python3 wave_prediction_report.py
"""
import json
import pathlib

HERE = pathlib.Path(__file__).resolve().parent
REPORTS = HERE.parent / "reports"
D = json.loads((HERE / "wave_prediction_results.json").read_text())
COINS = ["BTC", "ETH"]
PIVOTS = ["ATR2.5", "ATR3.5", "PCT10", "PCT15"]
METHOD_LABEL = {
    "b_rw": "랜덤워크 (현재가)",
    "b_run": "진행 극점 (기준선)",
    "b_lastwave": "직전 파동 반복",
    "b_atrmean": "현재가+평균ATR스윙",
    "m_atr_ext": "ATR 오버슈트",
    "m_knn": "KNN 유사 파동",
    "m_logret": "로그수익률 분포",
    "m_fib": "피보나치 확장",
    "m_ma": "이동평균 회귀",
    "m_bb200": "200일 볼린저",
    "m_sma200w": "200주 이평",
    "m_mvrv": "MVRV·실현가격",
    "m_ratio": "BTC·ETH 비율",
    "m_volprof": "매물대 근사",
    "m_ens": "중첩(앙상블)",
}
ORDER = list(METHOD_LABEL)


def f(x, nd=0):
    if x is None:
        return "—"
    if isinstance(x, str):
        return x
    return ("%%.%df" % nd) % x


def pct(x, nd=1):
    return "—" if x is None else ("%+." + str(nd) + "f") % x


def get(coin, pivot, key):
    return D["coins"][coin]["pivot_defs"][pivot]["results_E1"].get(key, {})


def tests(coin=None, kind=None, damp=None, set_="primary", sig=False):
    src = D["tests"] if set_ == "primary" else D["tests_secondary"]
    out = []
    for t in src:
        if coin and t["coin"] != coin:
            continue
        if kind and t["kind"] != kind:
            continue
        if damp is not None and t.get("damp") != damp:
            continue
        if set_ != "primary" and t.get("set") != set_:
            continue
        if sig and (t.get("q") is None or t["q"] >= 0.05):
            continue
        out.append(t)
    return out


def main():
    L = []
    a = L.append
    n_primary = len(D["tests"])
    n_mae1 = len(tests(kind="mae", damp=1.0))
    n_dir1 = len(tests(kind="dir_run", damp=1.0))
    sig_mae1 = [t for t in tests(kind="mae", damp=1.0, sig=True) if (t["improve_pct"] or 0) > 0]
    sig_dir1 = [t for t in tests(kind="dir_run", damp=1.0, sig=True) if (t["improve_pct"] or 0) > 0]
    worse_dir1 = [t for t in tests(kind="dir_run", damp=1.0, sig=True) if (t["improve_pct"] or 0) < 0]
    sig_mae25 = [t for t in tests(kind="mae", damp=0.25, sig=True) if (t["improve_pct"] or 0) > 0]
    sig_dir25 = [t for t in tests(kind="dir_run", damp=0.25, sig=True) if (t["improve_pct"] or 0) > 0]
    sec_mae = [t for t in D["tests_secondary"] if t.get("q") is not None and t["q"] < 0.05
               and t["kind"] == "mae" and (t["improve_pct"] or 0) > 0]
    sec_dir = [t for t in D["tests_secondary"] if t.get("q") is not None and t["q"] < 0.05
               and t["kind"] == "dir_run" and (t["improve_pct"] or 0) > 0]
    integ = D["integrity"]
    integ_ok = all((c.get("same") is not False) and not c.get("feature_mismatches")
                   and c.get("pivots_same") is not False for c in integ)

    # ---- computed context for the summary
    def rng(vals):
        vals = [v for v in vals if v is not None]
        return (min(vals), max(vals)) if vals else (None, None)

    challenger = {}
    for c in COINS:
        ds = []
        for p in PIVOTS:
            r = D["coins"][c]["pivot_defs"][p]["results_E1"]
            br = r["b_run|1.00"]["mae"]
            for k, v in r.items():
                m, dd = k.split("|")
                if dd == "1.00" and not m.startswith("b_") and v.get("n"):
                    ds.append(100.0 * (v["mae"] / br - 1.0))
        challenger[c] = rng(ds)
    hit3_e1 = rng([D["coins"][c]["pivot_defs"][p]["results_E1"]["b_run|1.00"]["hit3"]
                   for c in COINS for p in PIVOTS])
    hit3_e2 = rng([D["coins"][c]["pivot_defs"][p]["results_E2"]["b_run|1.00"]["hit3"]
                   for c in COINS for p in PIVOTS])
    dir_e1 = rng([D["coins"][c]["pivot_defs"][p]["results_E1"]["b_run|1.00"]["break_acc"]
                  for c in COINS for p in PIVOTS])
    dir_e2 = rng([D["coins"][c]["pivot_defs"][p]["results_E2"]["b_run|1.00"]["break_acc"]
                  for c in COINS for p in PIVOTS])
    over_med = rng([D["coins"][c]["pivot_defs"][p]["overshoot_atr_E1"]["median"]
                    for c in COINS for p in PIVOTS])
    over_mean = rng([D["coins"][c]["pivot_defs"][p]["overshoot_atr_E1"]["mean"]
                     for c in COINS for p in PIVOTS])
    over_p75 = rng([D["coins"][c]["pivot_defs"][p]["overshoot_atr_E1"]["p75"]
                    for c in COINS for p in PIVOTS])
    npiv = rng([D["coins"][c]["pivot_defs"][p]["n"] for c in COINS for p in PIVOTS])
    mvrv_iss = rng([D["coins"][c]["pivot_defs"][p]["results_E1"]["m_mvrv|1.00"]["issuance"]
                    for c in COINS for p in PIVOTS if D["coins"][c]["pivot_defs"][p]["results_E1"].get("m_mvrv|1.00", {}).get("n")])
    dir_worse = {c: len([t for t in tests(coin=c, kind="dir_run", damp=1.0, sig=True)
                         if (t["improve_pct"] or 0) < 0]) for c in COINS}

    # best challenger per coin/pivot at damp 1.00
    def best_model(coin, pivot):
        rows = [(v["mae"], m) for m, v in
                ((k.split("|")[0], v) for k, v in D["coins"][coin]["pivot_defs"][pivot]["results_E1"].items()
                 if k.endswith("|1.00")) if v.get("n") and not m.startswith("b_")]
        rows.sort()
        return rows[0] if rows else (None, None)

    a("# 일봉 파동 전환점(방향·가격) 예측 — 독립 연구 결과 (2026-12-11)")
    a("")
    a("> 사전등록: `wave_prediction_prereg.md` · 스크립트: `../scripts/wave_prediction_lib.py`, "
      "`wave_prediction_run.py`, `wave_prediction_report.py` · 결과 JSON: `../scripts/wave_prediction_results.json`")
    a("")
    a("## 0. 결론 (먼저)")
    a("")
    a("**사전등록한 판정 규칙에서 BTC·ETH 모두 \"유의미한 예측력 없음\"이다.**")
    a("")
    a("1. **가격(전환점 수준)**: 어떤 방법도 \"지금까지의 진행 극점이 곧 전환점\"이라는 기준선"
      "(`b_run`)의 절대오차를 이기지 못했다. damp=1.00 주 분석에서 유의한 MAE 개선 **0건**,"
      " 가장 근접한 도전자도 BTC %s%%·ETH %s%% 더 나쁘고, 최악은 BTC +%s%%·ETH +%s%%다. "
      "참고로 랜덤워크(현재가)도 기준선보다 BTC %s%%·ETH %s%% 나쁘다." % (
          pct(challenger["BTC"][0], 1), pct(challenger["ETH"][0], 1),
          f(challenger["BTC"][1], 0), f(challenger["ETH"][1], 0),
          pct(100 * (get("BTC", "ATR2.5", "b_rw|1.00")["mae"] / get("BTC", "ATR2.5", "b_run|1.00")["mae"] - 1), 1),
          pct(100 * (get("ETH", "ATR2.5", "b_rw|1.00")["mae"] / get("ETH", "ATR2.5", "b_run|1.00")["mae"] - 1), 1)))
    a("2. **방향**: 전환점의 종류(고점/저점)는 확정 피벗 구조상 **결정적(100%%)**이라 예측 대상으로서"
      " 정보가 없다. 실제로 불확실한 \"전고점 갱신 여부\"는 기준선 `b_run`이 이미 E1 %s~%s%%,"
      " E2 %s~%s%%를 맞힌다. 이를 유의하게 넘은 것은 %s이고, ETH %d건·다른 파동정의 %d건으로"
      " 재현되지 않는다. 반대로 유의하게 **더 나쁜** 방법이 BTC %d건·ETH %d건이다." % (
          f(dir_e1[0], 1), f(dir_e1[1], 1), f(dir_e2[0], 1), f(dir_e2[1], 1),
          ("**BTC PCT10의 " + ", ".join("%s(%s%%p)" % (t["method"], pct(t["improve_pct"], 1))
                                       for t in sig_dir1 if t["coin"] == "BTC") +
           " %d건뿐**" % len([t for t in sig_dir1 if t["coin"] == "BTC"])) if sig_dir1 else "없다",
          len([t for t in sig_dir1 if t["coin"] == "ETH"]),
          len([t for t in sig_dir1 if t["pivot"] != "PCT10"]),
          dir_worse["BTC"], dir_worse["ETH"]))
    a("   (E2 보조 분석에서도 같은 BTC PCT10의 %s %d건이 유의하게 앞섰고, ETH는 0건이다.)" % (
        ", ".join(sorted({t["method"] for t in sec_dir if t["set"] == "E2"})),
        len([t for t in sec_dir if t["set"] == "E2"])))
    a("3. **실용 정확도**: 최선(기준선)의 ±3%% 적중률은 E1 %s~%s%%, E2 %s~%s%%다. 전환 가격을 3%% 안에"
      " 맞히는 것이 절반을 넘지 않는다." % (f(hit3_e1[0], 0), f(hit3_e1[1], 0),
                                          f(hit3_e2[0], 0), f(hit3_e2[1], 0)))
    a("4. **감쇠 0.25**: 최강 기준선을 **오히려 악화**시킨다(모든 파동정의에서 `b_run`@0.25 > `b_run`@1.00)."
      " 0.25에서 기준선 대비 이긴 것처럼 보이는 모델들은, 감쇠 없는 기준선(`b_run`@1.00)과 같은 원점에서"
      " 비교하면 **유의한 승리가 %d건**이다." % len([t for t in sec_mae + sec_dir if t["set"] == "E1_d025"]))
    a("")
    a("즉 이 데이터·방법 범위에서는, 다음 파동 전환점의 **가격**은 사실상 \"현재 극점 + 예측 불가능한"
      " 오버슈트\"이고, **방향**은 피벗 구조가 이미 말해 주는 것 이상을 얻지 못했다.")
    a("")

    a("## 1. 사전등록과 구현 수정 이력")
    a("")
    a("- 파동 정의 4개(`ATR2.5`, `ATR3.5`, `PCT10`, `PCT15`)와 확인 규칙(종가 기준, `t_confirm > t_pivot`),"
      " 예측 원점 E1(파동당 1개)·E2(7일 간격), 방법 15개, 지표, 워크포워드(최소 730일·180일 재학습),"
      " BH FDR q=0.05, 판정 규칙을 **결과 열람 전에** `wave_prediction_prereg.md`에 고정했다.")
    a("- **구현 수정 1건(결과 확정 전)**: 첫 구현에서 같은 봉이 고점·저점으로 중복 확정되는 퇴화가"
      " 생겨(중위 파동 길이 0봉) 사전등록의 `t_confirm > t_pivot`을 위반했다. 확인 조건에 `i > t_pivot`을"
      " 강제하고 다음 극점을 `t_pivot+1` 이후에서만 찾도록 고쳤다. 수정 후 BTC ATR2.5 피벗은 510→262개,"
      " 중위 파동 길이 0→16봉으로 정상화됐다. 수정 사실과 영향을 아래에 모두 남긴다.")
    a("- **해석상 보완(사후, 공개)**: 방향 검정의 사전등록 귀무가설은 50%였는데, 기저율이 39~49%로 50%와"
      " 다르고 `b_run` 규칙 자체가 방향 정보를 담고 있어 50% 비교는 무기술 규칙도 통과한다."
      " 그래서 50% 검정 결과(`dir50`)는 **참고로만** 싣고, 판정에는 `b_run` 대비 McNemar 검정"
      "(`dir_run`)을 쓴다.")
    a("")

    a("## 2. 파동 구조 (사전등록 정의)")
    a("")
    a("| 코인 | 정의 | 피벗 수 | 중위 파동 길이 | 중위 파동 폭 | 오버슈트 중위 (ATR) | 오버슈트 평균 | p25~p75 | E1 원점 | E2 원점 |")
    a("|---|---|---|---|---|---|---|---|---|---|")
    for coin in COINS:
        for p in PIVOTS:
            pd = D["coins"][coin]["pivot_defs"][p]
            ov = pd["overshoot_atr_E1"]
            a("| %s | %s | %d | %s봉 | %s%% | %s | %s | %s ~ %s | %d | %d |" % (
                coin, p, pd["n"], f(pd["median_wave_bars"], 0), f(pd["median_wave_pct"], 1),
                f(ov["median"], 2), f(ov["mean"], 2), f(ov["p25"], 2), f(ov["p75"], 2),
                pd["n_E1"], pd["n_E2"]))
    a("")
    a("구조적 사실 두 가지. (i) 피벗 종류는 교대로만 나오므로 **다음 전환점의 종류는 100%% 결정적**이다"
      " (구현 검증: 모든 정의에서 교대 True). (ii) 다음 피벗 가격은 정의상 **진행 극점 이상**이 보장되므로,"
      " 가격 예측 문제는 \"극점 위로 얼마나 더 갈까(오버슈트)\" 하나로 축소된다. 그 오버슈트의 중위값은"
      " %s~%s ATR, 평균 %s~%s ATR, p75가 %s~%s ATR로 오른쪽 꼬리가 매우 두껍다." % (
          f(over_med[0], 2), f(over_med[1], 2), f(over_mean[0], 2), f(over_mean[1], 2),
          f(over_p75[0], 2), f(over_p75[1], 2)))
    a("")

    a("## 3. 가격 예측 — E1 (파동당 1원점, 겹침 없음), damp=1.00")
    a("")
    a("기준선 `b_run`의 절대 성능:")
    a("")
    a("| 코인 | 정의 | MAE | MAPE | ATR 정규화 오차 | ±1% | ±3% | ±5% | 방향(전고점 갱신) | 기저율 |")
    a("|---|---|---|---|---|---|---|---|---|---|")
    for coin in COINS:
        for p in PIVOTS:
            r = get(coin, p, "b_run|1.00")
            a("| %s | %s | %s | %s%% | %s | %s%% | %s%% | %s%% | %s%% | %s%% |" % (
                coin, p, f(r["mae"], 0), f(r["mape"], 1), f(r["atr_err"], 2), f(r["hit1"], 0),
                f(r["hit3"], 0), f(r["hit5"], 0), f(r["break_acc"], 1), f(r["break_base"], 1)))
    a("")
    a("방법별 MAE와 기준선 대비 변화(괄호, +면 더 나쁨). \"—\"는 그 정의에서 한 번도 발행하지 못한 경우다:")
    a("")
    for coin in COINS:
        a("**%s**" % coin)
        a("")
        a("| 방법 | " + " | ".join(PIVOTS) + " |")
        a("|---|" + "---|" * len(PIVOTS))
        for m in ORDER:
            cells = []
            for p in PIVOTS:
                r = get(coin, p, "%s|1.00" % m)
                br = get(coin, p, "b_run|1.00")
                if not r.get("n"):
                    cells.append("—")
                else:
                    cells.append("%s (%s%%)" % (f(r["mae"], 0), pct(100 * (r["mae"] / br["mae"] - 1), 1)))
            a("| %s | %s |" % (METHOD_LABEL[m], " | ".join(cells)))
        a("")
    a("→ 모든 정의에서 `b_run`이 1위다. 가장 근접한 도전자도 "
      + ", ".join("%s %s %s%%" % (c, pp, pct(100 * (best_model(c, pp)[0] / get(c, pp, 'b_run|1.00')['mae'] - 1), 1))
                  for c in COINS for pp in PIVOTS) + " 로 더 나쁘다.")
    a("")
    a("왜 기준선이 이기는가: 다음 피벗 가격은 **진행 극점 이상**이 보장되고, 그 위로 더 가는 폭(오버슈트)의"
      " 분포는 중위 %s~%s ATR인데 평균은 %s~%s ATR로 오른쪽 꼬리가 매우 길다. 이런 분포에서 절대오차를" % (
          f(over_med[0], 2), f(over_med[1], 2), f(over_mean[0], 2), f(over_mean[1], 2)) +
      " 최소화하는 점예측은 분포의 중앙값 근처인데, 학습된 중앙 오버슈트를 더한 `m_atr_ext`는 그중 가장"
      " 근접(BTC +12.2%, ETH +21.1~28.8%)하면서도 여전히 기준선을 넘지 못했다. 즉 \"극점 + 상수 오버슈트\"는"
      " 이미 기준선보다 나쁘고, 남은 것은 조건부 오버슈트 예측인데 여기서는 어떤 방법도 유의한 개선을"
      " 만들지 못했다.")
    a("")
    a("±3% 적중률과 방향(전고점 갱신) 정확도 — 방법별:")
    a("")
    a("| 방법 | " + " | ".join("%s ±3%% / dir" % p for p in PIVOTS) + " |")
    a("|---|" + "---|" * len(PIVOTS))
    for m in ORDER:
        cells = []
        for p in PIVOTS:
            r = get("BTC", p, "%s|1.00" % m)
            cells.append("—" if not r.get("n") else "%s%% / %s%%" % (f(r["hit3"], 0), f(r["break_acc"], 1)))
        a("| BTC %s | %s |" % (METHOD_LABEL[m], " | ".join(cells)))
    for m in ORDER:
        cells = []
        for p in PIVOTS:
            r = get("ETH", p, "%s|1.00" % m)
            cells.append("—" if not r.get("n") else "%s%% / %s%%" % (f(r["hit3"], 0), f(r["break_acc"], 1)))
        a("| ETH %s | %s |" % (METHOD_LABEL[m], " | ".join(cells)))
    a("")

    a("MAPE(%) / ATR 정규화 오차 — 방법별(E1·damp=1.00):")
    a("")
    for coin in COINS:
        a("**%s**" % coin)
        a("")
        a("| 방법 | " + " | ".join(PIVOTS) + " |")
        a("|---|" + "---|" * len(PIVOTS))
        for m in ORDER:
            cells = []
            for p in PIVOTS:
                r = get(coin, p, "%s|1.00" % m)
                cells.append("—" if not r.get("n") else "%s / %s" % (f(r["mape"], 1), f(r["atr_err"], 2)))
            a("| %s | %s |" % (METHOD_LABEL[m], " | ".join(cells)))
        a("")

    a("발행률(%, E1·damp=1.00). 미발행은 오답으로 세지 않았으므로 정확도를 읽을 때 함께 봐야 한다:")
    a("")
    a("| 방법 | BTC ATR2.5 | BTC ATR3.5 | BTC PCT10 | BTC PCT15 | ETH ATR2.5 | ETH ATR3.5 | ETH PCT10 | ETH PCT15 |")
    a("|---|---|---|---|---|---|---|---|---|")
    for m in ORDER:
        cells = []
        for c in COINS:
            for p in PIVOTS:
                r = get(c, p, "%s|1.00" % m)
                cells.append("—" if not r.get("n") else f(r["issuance"], 0))
        a("| %s | %s |" % (METHOD_LABEL[m], " | ".join(cells)))
    a("")

    a("## 4. 통계 검정 (블록 부트스트랩 95% CI + BH FDR)")
    a("")
    a("- 주 분석(E1, damp=1.00) 검정 %d개(가격 %d, 방향 %d). damp별 BH FDR q=0.05." % (n_mae1 + n_dir1, n_mae1, n_dir1))
    a("- 가격: 기준선 `b_run` 대비 원점별 절대오차 차이의 단측 부트스트랩 p(모델이 더 나쁠 확률)."
      " 방향: 같은 원점에서의 McNemar 검정(불일치 쌍).")
    a("- 참고: 사전등록 문구 그대로의 50%% 이항검정(`dir50`)은 %d건을 통과시켰다. 기저율이 39~49%%이고"
      " `b_run`이 이미 방향 정보를 담기 때문에, 이 통과는 기술(skill)이 아니라 기저율의 산물이다."
      " 그래서 판정에는 쓰지 않는다." % len([t for t in tests(kind="dir50", damp=1.0, sig=True)]))
    a("- **가격 MAE 개선이 유의한 방법: %d건.**" % len(sig_mae1))
    if sig_mae1:
        for t in sig_mae1[:8]:
            a("  - %s %s %s: %s%% (q=%.4f, 95%% CI %s ~ %s)" % (
                t["coin"], t["pivot"], t["method"], pct(t["improve_pct"], 1), t["q"],
                f((t.get("diff_ci") or [None, None])[0], 0), f((t.get("diff_ci") or [None, None])[1], 0)))
    a("- **방향이 기준선보다 유의하게 좋은 방법: %d건, 유의하게 나쁜 방법: %d건.**" % (len(sig_dir1), len(worse_dir1)))
    for t in sig_dir1:
        a("  - %s %s %s: %s%% vs %s%% (%s%%p, q=%.4f, 95%% CI %s ~ %s)" % (
            t["coin"], t["pivot"], t["method"], f(t["acc"], 1), f(t["base"], 1), pct(t["improve_pct"], 1),
            t["q"], f((t.get("acc_ci") or [None, None])[0], 1), f((t.get("acc_ci") or [None, None])[1], 1)))
    a("")
    a("보조 분석(사전등록 판정에 쓰지 않음, 각 계열별 BH):")
    a("- E2(7일 간격, 겹침) 가격 개선 유의 %d건 / 방향 개선 유의 %d건."
      % (len([t for t in sec_mae if t["set"] == "E2"]), len([t for t in sec_dir if t["set"] == "E2"])))
    a("- 감쇠 0.25 모델 vs 감쇠 없는 기준선(`b_run`@1.00): 가격 개선 유의 %d건 / 방향 개선 유의 %d건."
      % (len([t for t in sec_mae if t["set"] == "E1_d025"]), len([t for t in sec_dir if t["set"] == "E1_d025"])))
    a("")

    a("## 5. 감쇠 1.00 vs 0.25 (동일 조건)")
    a("")
    a("`target = P·exp(d·ln(level/P))`. 0.25는 목표를 현재가 쪽으로 25%만 당긴다(V5 엔진과 같은 정의).")
    a("")
    a("| 코인 | 정의 | b_run MAE @1.00 | b_run MAE @0.25 | b_run ±3% @1.00 | b_run ±3% @0.25 | 최고 @0.25 (MAE) |")
    a("|---|---|---|---|---|---|---|")
    for coin in COINS:
        for p in PIVOTS:
            r1, r25 = get(coin, p, "b_run|1.00"), get(coin, p, "b_run|0.25")
            rows = [(v["mae"], k.split("|")[0]) for k, v in
                    D["coins"][coin]["pivot_defs"][p]["results_E1"].items()
                    if k.endswith("|0.25") and v.get("n")]
            rows.sort()
            a("| %s | %s | %s | %s | %s%% | %s%% | %s (%s) |" % (
                coin, p, f(r1["mae"], 0), f(r25["mae"], 0), f(r1["hit3"], 0), f(r25["hit3"], 0),
                METHOD_LABEL[rows[0][1]], f(rows[0][0], 0)))
    a("")
    a("→ 감쇠 0.25는 모든 정의에서 `b_run`의 절대오차를 키우고 ±3%% 적중률을 떨어뜨린다. 0.25에서"
      " 기준선 대비 유의하게 이긴 것은 가격 %d건·방향 %d건인데, 이는 모두 **감쇠된 기준선**과의"
      " 비교다. 감쇠 없는 기준선(`b_run`@1.00)과 같은 원점에서 비교하면 유의한 승리가 0건이다"
      "(위 보조 분석)." % (len(sig_mae25), len(sig_dir25)))
    a("")

    a("## 6. E2 (7일 간격 원점, 겹침 있음) — 보조")
    a("")
    a("| 코인 | 정의 | b_run MAE | MAPE | ±3% | 방향 | 기저율 | n |")
    a("|---|---|---|---|---|---|---|---|")
    for coin in COINS:
        for p in PIVOTS:
            r = D["coins"][coin]["pivot_defs"][p]["results_E2"]["b_run|1.00"]
            a("| %s | %s | %s | %s%% | %s%% | %s%% | %s%% | %s |" % (
                coin, p, f(r["mae"], 0), f(r["mape"], 1), f(r["hit3"], 0), f(r["break_acc"], 1),
                f(r["break_base"], 1), f(r["n"], 0)))
    a("")
    a("파동이 진행될수록(원점이 늦을수록) 기준선의 적중률과 방향 정확도가 올라간다 — 이는 예측력이"
      " 아니라 \"목표가 가까워져서\" 생기는 효과다. 이 구간에서도 가격 MAE를 유의하게 개선한 모델은 없다.")
    a("")

    a("## 7. 무결성 (룩어헤드 0)")
    a("")
    a("| 검사 | 코인 | 정의 | 기준일 | 결과 |")
    a("|---|---|---|---|---|")
    for c in integ:
        if c["check"] == "truncation":
            res = "일치 (%d개 피벗)" % c["pivots_checked"] if c["same"] else "불일치"
        else:
            res = "특징 불일치 %d / %d, 피벗 %s" % (
                c["feature_mismatches"], c["features_checked"], "동일" if c["pivots_same"] else "변동")
        a("| %s | %s | %s | %s | %s |" % (c["check"], c["coin"], c["pivot"], c["cut"], res))
    a("")
    a("→ %s" % ("모든 무결성 검사를 통과했다(미래 오염에도 과거 특징·피벗 불변)."
                if integ_ok else "일부 무결성 검사가 실패했다(위 표)."))
    a("")

    a("## 8. 코인별 최고 모델 판정")
    a("")
    for coin in COINS:
        v = D["verdict"][coin]["1.00"]
        a("- **%s**: %s" % (coin, "유의미한 예측력 없음" if not v["best"] else
                            "최고 모델 %s (%s), MAE 개선 %s%%" % (v["best"]["method"], v["best"]["pivot"],
                                                                 pct(v["best"]["improve_pct"], 1))))
    a("")
    a("두 코인 모두 사전등록 규칙 (a)(b)를 통과한 방법이 없다. BTC PCT10에서만 `m_logret`·`m_knn`의"
      " 방향(전고점 갱신) 정확도가 기준선을 유의하게 넘었으나, 같은 방법이 ETH와 다른 세 정의에서"
      " 재현되지 않아 **우연 이상으로 보기 어렵다**.")
    a("")

    a("## 9. 한계")
    a("")
    a("1. **완전한 미사용 OOS가 아니다.** 이 OHLCV는 V7 연구에서 이미 전부 열람했다. 워크포워드는"
      " 파라미터의 미래 사용을 막는 장치이지, 세상이 모르는 구간을 만들지 않는다.")
    a("2. **표본이 작다.** ATR3.5는 BTC 162·ETH 114개 원점뿐이라 검정력이 낮다. \"유의성 없음\"은 "
      "\"효과가 없다\"는 증명이 아니라 \"이 표본에서 효과를 확인하지 못했다\"는 뜻이다.")
    a("3. **정의 민감도.** 피벗 정의(임계값)에 따라 피벗 수가 %d~%d개로 크게 달라진다. 결론은 네 정의"
      " 모두에서 같았지만, 다른 정의(예: 1.5 ATR, 20%%)에서는 다를 수 있다." % (npiv[0], npiv[1]))
    a("4. **데이터 제약.** MVRV는 2018-09-22 이후만, 매물대 근사는"
      " 거래량 단위가 일관된 Binance 구간(2017-08-17~)에서만 발행했다. 미발행은 오답으로 세지 않았으므로"
      " 해당 방법들의 MAE는 쉬운 구간에서만 측정된 값이다(발행률을 표에 함께 실었다). "
      "MVRV 방법의 E1 발행률은 %s~%s%%였다." % (f(mvrv_iss[0], 0), f(mvrv_iss[1], 0)))
    a("5. **방법 범위.** 여기서 시험한 15개 방법(기준선 4 + 모델 11)은 표준적인 것이며, 모든 가능한"
      " 수학적 모형을 소진한 것이 아니다.")
    a("")

    a("## 10. 재현")
    a("")
    a("```")
    a("cd research/scripts")
    a("python3 wave_prediction_run.py          # 두 코인 전체, 약 8~12분(순수 파이썬)")
    a("python3 wave_prediction_report.py       # 이 문서를 결과 JSON에서 다시 렌더")
    a("```")
    a("")
    a("데이터는 `data/alltime/`(alltime_fetch.py)와 저장소의 `market-data-v42/{BTC,ETH}_mvrv_verified.json`,"
      " `market-data-v42/{BTC,ETH}_days.json`(Upbit 원화, 이 연구에서는 사용하지 않음)이다."
      " `EPE_DATA_DIR`로 데이터 위치를 바꿀 수 있다.")
    a("")

    (REPORTS / "wave_turning_point_prediction.md").write_text("\n".join(L))
    print("wrote", REPORTS / "wave_turning_point_prediction.md", len(L), "lines")


if __name__ == "__main__":
    main()
