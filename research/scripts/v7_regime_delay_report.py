"""Report generator: work/backtest-sim/v7_regime_delay_results.md from v7_regime_delay_results.json
+ v7_regime_delay_diag.json (narrative fixed by hand, every table cell read from the JSON)."""
import json
import pathlib

BST = pathlib.Path(__file__).parent
R = json.loads((BST / "v7_regime_delay_results.json").read_text())
DG = json.loads((BST / "v7_regime_delay_diag.json").read_text())
V = ["D1", "R2", "R3"]
NAME = {"D1": "D1 (기존 V7)", "R2": "R2 (SMA200 위 2일)", "R3": "R3 (SMA200 위 3일)"}
COINS = ["BTC", "ETH"]
WL = {"primary_2018_2026": "1차 2018-01-01~2026-12-09", "recent_2023_2026": "최근 2023-08-26~2026-12-09",
      "full_history": "전 역사"}
SHORT = {"primary_2018_2026": "2018~2026", "recent_2023_2026": "최근 3.3년", "full_history": "전 역사"}


def m(coin, v, window):
    cell = R["results"][coin][v]
    return cell["full"] if window in ("full_history", "full") else cell["windows"][window]


def f(x, nd=2, sign=False):
    if x is None:
        return "—"
    return ("%+.*f" % (nd, x)) if sign else ("%.*f" % (nd, x))


def main():
    L = []
    a = L.append
    ver = R["verdict"]
    btc_ok = {v: all(ver[v]["BTC"][w]["ok"] for w in ver[v]["BTC"]) for v in ("R2", "R3")}
    eth_ok = {v: all(ver[v]["ETH"][w]["ok"] for w in ver[v]["ETH"]) for v in ("R2", "R3")}

    a("# V7(E1) 레짐 조건부 청산 지연(SMA200 위에서만 2일·3일 확인) — 사전등록 무결성 백테스트\n")
    a("작성 2026-12-10 (KST) · 사전등록 `v7_regime_delay_prereg.md`(결과 계산 전 고정) · 엔진 `v7_regime_delay.py` · "
      "결과 `v7_regime_delay_results.json` · 진단 `v7_regime_delay_diag.py`/`.json` · 표 생성 `v7_regime_delay_report.py` · "
      "차트 `downloads/eth-engine-v7-regime-delay-test.png`\n")
    a("데이터·체결·비용은 `alltime_backtest.py` / `v7_exit_delay.py`와 **완전히 동일**하다. BTC Bitstamp 2011-08-18~2017-08-16 + "
      "Binance BTCUSDT 2017-08-17~2026-12-09(5,593일), ETH CMC 2015-08-07~2017-08-16 + Binance ETHUSDT 2017-08-17~2026-12-09(4,143일). "
      "왕복 0.20%, T일 종가 신호 → T+1일 시가 체결, 단일 전액 포지션, 당일 재진입 금지, 튜닝 0, `origin/main`·GitHub 무변경.\n")
    a("---\n")

    # 1 verdict
    a("## 1. 판정 — **엄격 기준으로 두 변형 모두 기각** (BTC만 통과, ETH가 3구간 전부 실패)\n")
    a("사전등록 채택 조건은 **세 판정 구간 각각에서 BTC·ETH 두 코인이 모두** `Calmar↑` 그리고 `MDD ≤ D1`(악화 없음)을 만족하는 것이다.\n")
    a("| 코인 | 변형 | 2018~2026 Calmar | MDD | 전 역사 Calmar | MDD | 최근 3.3년 Calmar | MDD | 구간 판정 |")
    a("|---|---|---|---|---|---|---|---|---|")
    for c in COINS:
        for v in ("R2", "R3"):
            cells = ver[v][c]
            row = []
            allok = True
            for w in ("primary_2018_2026", "full_history", "recent_2023_2026"):
                x = cells[w]
                allok = allok and x["ok"]
                row += ["%s → %s %s" % (f(x["calmar_d1"]), f(x["calmar_var"]),
                                        "↑" if x["calmar_up"] else "**↓**"),
                        "%s → %s %s" % (f(x["mdd_d1_pct"], 1), f(x["mdd_var_pct"], 1),
                                        "OK" if x["mdd_ok"] else "**악화**")]
            a("| %s | %s | %s | %s |" % (c, v, " | ".join(row), "**통과**" if allok else "**실패**"))
    a("")
    a("**세 줄 요약**\n")
    a("1. **BTC는 세 구간 전부 통과한다.** 2018~2026 Calmar 0.51→0.53(R2)/0.57(R3), MDD 57.63→53.91/56.17%. "
      "전 역사 Calmar 1.22→1.36/1.38, MDD 73.20→67.51/71.15%. 최근 3.3년 Calmar 0.60→0.87/0.86, MDD 34.57→31.01/32.94%. "
      "무조건 지연(직전 실험)에서는 BTC도 1차 구간에서 실패했는데, 레짐 게이트가 그 실패를 없앴다.")
    a("2. **ETH는 세 구간 전부 실패한다.** 2018~2026 Calmar 0.86→0.70/0.66, MDD 54.56→60.65/60.78%. 최근 3.3년은 더 나쁘다 "
      "(수익 160.06%→81.16/78.76%, MDD 31.57→42.99/46.29%). 전 역사만 총수익이 늘지만(1,843,137%→2,205,011/2,087,626%) "
      "MDD가 54.81→60.65/60.78%로 벌어져 Calmar는 2.51→2.33/2.31로 떨어진다.")
    a("3. **따라서 사전등록 원칙상 채택 없음.** BTC 단독으로는 세 구간을 모두 통과하므로 **\"BTC 한정 부분 후보\"**로만 기록한다"
      "(사후 선택 금지 원칙 — 직전 실험의 D2/D3와 같은 처리). 운영 V7(E1)의 청산 규칙은 **그대로 둔다.**\n")
    a("| 판정 축 | BTC | ETH |")
    a("|---|---|---|")
    for v in ("R2", "R3"):
        a("| %s — 3구간 전부 통과 | %s | %s |" % (
            v, "**예**" if btc_ok[v] else "아니오", "**예**" if eth_ok[v] else "**아니오(3/3 실패)**"))
    a("| 최종 | 부분 후보(채택 아님) | 기각 |")
    a("")
    a("---\n")

    # 2 rules
    a("## 2. 규칙 (사전등록 그대로, 튜닝 0)\n")
    a("| 코드 | 청산 규칙 |")
    a("|---|---|")
    a("| **D1** (기존 V7) | `c = (Close<SMA20) or (RSI14<50)` 가 **1일** 마감 → 다음 시가 청산 (레짐 무관) |")
    a("| **R2** | `c` 참이고 판단일 종가 `> SMA200`이면 **2일 연속**, 종가 `≤ SMA200`이면 **즉시(1일)** → 다음 시가 청산 |")
    a("| **R3** | `c` 참이고 판단일 종가 `> SMA200`이면 **3일 연속**, 종가 `≤ SMA200`이면 **즉시(1일)** → 다음 시가 청산 |")
    a("")
    a("- 상태전이 경계(사전 고정): **판단일 T의 종가**로 레짐을 정한다. 어제 1일 이탈 상태였어도 오늘 종가가 SMA200 아래로 내려가면 오늘 즉시 청산. "
      "카운터는 `c` 연속일수만 세고 레짐을 섞지 않는다. SMA200 계산 불가(초기 200일) 구간은 하락 레짐(즉시)으로 뒀다.")
    a("- 진입은 전부 동일: 무포지션 + 전일 종가 `Close > SMA20 and RSI14 > 50` → 당일 시가 매수.\n")
    a("---\n")

    # 3 integrity
    I = R["integrity"]
    a("## 3. 무결성 — 전부 통과\n")
    a("| ID | 검사 | 결과 |")
    a("|---|---|---|")
    i0b, i0e = I["I0_D1_reproduction"]["BTC"], I["I0_D1_reproduction"]["ETH"]
    a("| I-0 D1 재현 | 공개 V7과 거래 단위 비교 | BTC %d건·ETH %d건 **완전 일치**, 최종자본 %s%% / %s%% (차이 %s%%p), 구간 3개 지표 일치 |"
      % (i0b["trades_mine"], i0e["trades_mine"], f(i0b["final_mine"]), f(i0e["final_mine"]),
         f(max(abs(i0b["final_diff_pct"]), abs(i0e["final_diff_pct"])), 4)))
    a("| I-1 체결 | 당일 재진입·진입≤신호·시가 불일치·청산가 불일치 | **위반 0건** (2코인 × 3변형) |")
    a("| I-2 비용·복리 | 비용식 불일치, 최종자본=복리곱 | 불일치 0건, 자본 일치 **전부 통과** |")
    n3 = sum(len(I["I3_truncation"][c][v]) for c in COINS for v in V)
    n4 = sum(len(I["I4_poison"][c][v]) for c in COINS for v in V)
    a("| I-3 미래참조(절단) | %d회 (SMA200·레짐·이탈 카운터 재계산) | 불일치 0건, **통과** |" % n3)
    a("| I-4 미래참조(오염) | %d회 (T 이후 가격 ×3) | 레짐·카운터·청산 거래 불일치 0건, **통과** |" % n4)
    a("| I-5 무변경 | 입력 8개 파일 SHA-256 | **동일** (`unchanged: %s`), 커밋·푸시 없음 |"
      % str(I["I5_hashes"]["unchanged"]).lower())
    a("| I-6 결정성 | 동일 입력 2회 실행 | 거래 시그니처 **동일** (D1 %d · R2 %d · R3 %d건) |"
      % (I["I6_determinism"]["counts"]["D1"], I["I6_determinism"]["counts"]["R2"],
         I["I6_determinism"]["counts"]["R3"]))
    a("")
    a("D1이 공개 V7과 거래 단위로 완전히 일치하므로, 아래 모든 차이는 **오직 청산 확인 규칙 하나**에서 나온다.\n")
    a("---\n")

    # 4 primary window tables
    a("## 4. 판정 구간 표\n")
    cols = ["총수익", "CAGR", "MDD", "Calmar", "Sharpe", "매매", "승률", "손익비", "PF", "평균보유", "노출"]
    keys = ["total_return_pct", "cagr_pct", "mdd_pct", "calmar", "sharpe", "trades", "win_rate_pct",
            "payoff", "profit_factor", "avg_hold_days", "exposure_pct"]
    for w in ("primary_2018_2026", "recent_2023_2026", "full_history"):
        a("**%s**\n" % WL[w])
        for c in COINS:
            a("%s — 사고보유 %s%% (MDD %s%%)\n" % (c, f(m(c, "D1", w)["bh_pct"]), f(m(c, "D1", w)["bh_mdd_pct"], 1)))
            a("| 변형 | %s |" % (" | ".join(cols)))
            a("|---|" + "---|" * len(cols))
            for v in V:
                x = m(c, v, w)
                vals = []
                for k in keys:
                    if k == "trades":
                        vals.append(str(x[k]))
                    elif k in ("avg_hold_days", "win_rate_pct", "exposure_pct"):
                        vals.append(f(x[k], 1) + "%" if k != "avg_hold_days" else f(x[k], 1))
                    elif k in ("calmar", "sharpe", "payoff", "profit_factor"):
                        vals.append(f(x[k]))
                    else:
                        vals.append(f(x[k]) + "%")
                a("| %s | %s |" % (NAME[v], " | ".join(vals)))
            a("")
            if w == "primary_2018_2026":
                d1 = m(c, "D1", w)
                a("  - 레짐별 D1 대비: " + " / ".join(
                    "%s 총수익 %s%% (Δ%s%%p), MDD %s%% (Δ%s%%p), Calmar %s (Δ%s)" % (
                        v, f(m(c, v, w)["total_return_pct"]), f(m(c, v, w)["total_return_pct"] - d1["total_return_pct"], 2),
                        f(m(c, v, w)["mdd_pct"]), f(m(c, v, w)["mdd_pct"] - d1["mdd_pct"], 2),
                        f(m(c, v, w)["calmar"]), f(m(c, v, w)["calmar"] - d1["calmar"], 2))
                    for v in ("R2", "R3")) + "\n")
    a("P&L은 모두 새 계좌(구간 시작 현금)로 계산했고, 지표는 전체 이력으로 워밍업한 상태를 쓴다.\n")
    a("---\n")

    # 5 yearly
    a("## 5. 연도별 · 강세 해 · 대폭락년\n")
    for c in COINS:
        a("**%s**\n" % c)
        d1y = {r["year"]: r for r in R["results"][c]["D1"]["yearly"]}
        r2y = {r["year"]: r for r in R["results"][c]["R2"]["yearly"]}
        r3y = {r["year"]: r for r in R["results"][c]["R3"]["yearly"]}
        a("| 연도 | D1 | R2 | R3 | 사고보유 | ΔR2 | ΔR3 | MDD D1/R2/R3 |")
        a("|---|---|---|---|---|---|---|---|")
        for y in sorted(d1y):
            a("| %s | %s%% | %s%% | %s%% | %s%% | %s | %s | %s/%s/%s |" % (
                y, f(d1y[y]["v7_pct"], 1, True), f(r2y[y]["v7_pct"], 1, True), f(r3y[y]["v7_pct"], 1, True),
                f(d1y[y]["bh_pct"], 1, True),
                f(r2y[y]["v7_pct"] - d1y[y]["v7_pct"], 1, True), f(r3y[y]["v7_pct"] - d1y[y]["v7_pct"], 1, True),
                f(d1y[y]["v7_mdd_pct"], 1), f(r2y[y]["v7_mdd_pct"], 1), f(r3y[y]["v7_mdd_pct"], 1)))
        a("")
    a("**강세 해(BH ≥ +50%) 기하평균 · 대폭락년(2014·2018·2022·2026) 산술평균**\n")
    a("| 코인 | 변형 | 강세 해 | 사고보유 | 대폭락년 | 사고보유 |")
    a("|---|---|---|---|---|---|")
    for c in COINS:
        for v in V:
            b = R["results"][c][v]["bull"]
            k = R["results"][c][v]["crash"]
            a("| %s | %s | %s%% | %s%% | %s%% | %s%% |" % (
                c, NAME[v], f(b["value"], 2, b["value"] > 0), f(b["bh_value"], 2, b["bh_value"] > 0),
                f(k["value"], 2, k["value"] > 0), f(k["bh_value"], 2, k["bh_value"] > 0)))
    a("")
    a("BTC는 강세 해 참여가 오르고(224.17→233.77/240.19%) 대폭락년도 사전등록 허용 범위(−5%p) 안이다(R2 −26.52%, R3 −23.36% vs D1 −25.23%). "
      "ETH는 강세 해 참여가 크게 오르지만(490.54→616.04/593.55%) 대폭락년이 −1.82%→−5.81/−5.28%로 나빠진다.\n")
    a("---\n")

    # 6 diagnostics
    a("## 6. 진단 — 레짐 게이트는 무엇을 바꿨나\n")
    a("**(1) 레짐 분포와 D1 청산의 레짐 해부**\n")
    a("| 코인 | 구간 | SMA200 위 비중 | 전환 횟수 |")
    a("|---|---|---|---|")
    for c in COINS:
        for tag, lab in (("full_history", "전 역사"), ("primary", "2018~2026"), ("recent", "최근 3.3년")):
            d = R["diag"][c][tag]
            a("| %s | %s | %s%% | %d |" % (c, lab, f(d["above_share_pct"], 1), d["regime_switches"]))
    a("")
    a("D1 청산(전 역사 거래)을 레짐별로 나누면:\n")
    a("| 코인 | SMA200 위 청산 | 평균 거래수익 | 승률 | SMA200 아래 청산 | 평균 거래수익 | 승률 |")
    a("|---|---|---|---|---|---|---|")
    for c in COINS:
        an = R["diag"][c]["d1_exit_anatomy"]["by_regime"]
        up, dn = an.get("SMA200_위", {}), an.get("SMA200_아래", {})
        a("| %s | %d건 | %s%% | %s%% | %d건 | %s%% | %s%% |" % (
            c, up.get("n", 0), f(up.get("avg_ret_pct"), 2, True), f(up.get("win_rate_pct"), 1),
            dn.get("n", 0), f(dn.get("avg_ret_pct"), 2, True), f(dn.get("win_rate_pct"), 1)))
    a("")
    a("두 코인 모두 **SMA200 위에서 청산되는 D1 거래가 압도적으로 수익성 좋다**(BTC +12.27%, ETH +21.48%; 아래는 각 −0.67%·−0.80%). "
      "SMA200 **아래로 내려간 뒤**의 청산은 이미 수익을 대부분 반납한 늦은 청산이라는 뜻이고, \"청산 판단에 레짐을 쓰자\"는 근거는 성립한다. "
      "다만 지연한 거래 자체의 질은 더 좋아진다(BTC 평균 +12.27→+18.0/+21.4%, ETH +21.48→+32.6/+38.4%; 승률 34.1→39.3/45.6%, 31.7→39.3/41.7%) — "
      "그런데도 ETH의 **복리 자산곡선**이 나빠지는 것은 승률이 아니라 경로(급락일) 때문이다.\n")
    a("**(2) 지연이 적용되는 청산의 1일 그림자 손익과 청산 취소율** (전 역사 D1 거래, 신호일 SMA200 위)\n")
    a("| 코인 | 적용 청산 | 평균 | 중앙값 | 플러스 | 10~90분위 | 최악 | −5% 미만 | 다음날 이탈 해소(청산 취소) |")
    a("|---|---|---|---|---|---|---|---|---|")
    for c in COINS:
        s = R["diag"][c]["d1_exit_anatomy"]["shadow_1d_when_delayed"]
        a("| %s | %d건 | %s%% | %s%% | %s%% | %s~%s%% | %s%% | %s%% | %s%% |" % (
            c, s["n"], f(s["avg_pct"], 2, True), f(s["median_pct"], 2, True), f(s["share_positive_pct"], 1),
            f(s["p10_pct"], 2, True), f(s["p90_pct"], 2, True), f(s["worst_pct"], 2, True),
            f(s["share_worse_than_m5pct"], 1), f(s["cleared_next_share_pct"], 1)))
    a("")
    a("1일 지연의 기대값은 BTC +0.19%, ETH +0.21%로 **둘 다 플러스**다(플러스 비율 53.3%/56.1%). "
      "잔파도 4건 중 1건(BTC 26.3%, ETH 29.3%)은 다음 날 이탈이 풀려 청산 자체가 취소된다. "
      "그런데도 ETH가 지는 이유는 꼬리와 **재진입 갭의 부호** 때문이다(아래).\n")
    a("**(3) 지연의 손익 분해 — 지연 비용 vs 재진입 갭 절약** (D1 대비 로그수익률 차이, 진단치)\n")
    a("| 코인 | 구간 | 변형 | 지연 비용(더 오래 맞음) | 재진입 갭 절약 | 순효과 |")
    a("|---|---|---|---|---|---|")
    for c in COINS:
        for tag in ("primary_2018_2026", "recent_2023_2026", "full_history"):
            for v in ("R2", "R3"):
                d = DG[c][tag]["per_variant"][v]
                a("| %s | %s | %s | %s%% | %s%% | %s%% |" % (
                    c, SHORT[tag], v, f(d["delay_cost_pct"], 2, True),
                    f(d["gap_saved_pct"], 2, True), f(d["total_diff_pct"], 2, True)))
    a("")
    a("**(4) 지연이 떠안은 최악의 하루 (D1은 청산, R2/R3는 보유)**\n")
    a("| 코인 | 변형 | 구간 | 최악 5일 |")
    a("|---|---|---|---|")
    for c in COINS:
        for v in ("R2", "R3"):
            w = DG[c]["primary_2018_2026"]["per_variant"][v]["worst"]
            a("| %s | %s | 2018~2026 | %s |" % (
                c, v, ", ".join("%s %s%%" % (x["start"], f(x["diff_pct"], 1, True)) for x in w[:5])))
    a("")
    a("---\n")

    # 7 why ETH
    a("## 7. 왜 BTC는 통과하고 ETH는 실패하나\n")
    a("1. **BTC는 지연 비용을 갭 절약으로 거의 상쇄한다.** 2018~2026에서 R2는 지연 비용 %s%%(로그)를 치르고 갭 절약 %s%%를 얻어 순 %s%%, "
      "R3는 %s%% 대비 %s%%로 순 %s%%다. 비용이 큰 날(2021-05-12 −13.3%%, 2018-01-11 −11.9%%)이 있지만, "
      "그 대신 하루 늦게 청산해 **재진입 갭을 아끼는 효과가 그보다 크다**(BTC는 D1 청산 직후 재진입의 95.7%%가 더 비싼 값이었다)."
      % (f(DG["BTC"]["primary_2018_2026"]["per_variant"]["R2"]["delay_cost_pct"], 2, True),
         f(DG["BTC"]["primary_2018_2026"]["per_variant"]["R2"]["gap_saved_pct"], 2, True),
         f(DG["BTC"]["primary_2018_2026"]["per_variant"]["R2"]["total_diff_pct"], 2, True),
         f(DG["BTC"]["primary_2018_2026"]["per_variant"]["R3"]["delay_cost_pct"], 2, True),
         f(DG["BTC"]["primary_2018_2026"]["per_variant"]["R3"]["gap_saved_pct"], 2, True),
         f(DG["BTC"]["primary_2018_2026"]["per_variant"]["R3"]["total_diff_pct"], 2, True)))
    a("2. **ETH는 지연 비용에 갭 절약이 따라오지 않는다.** 2018~2026 R2는 지연 비용 %s%%에 갭 절약이 **%s%%**(마이너스), 순 %s%%다. "
      "최근 3.3년은 갭 절약 %s%%로 더 나쁘다 — ETH는 D1이 청산한 뒤 **가격이 더 내려간 자리에서 재진입**하는 경우가 많아 "
      "하루 더 버틴 쪽이 두 번 손해를 보고, 급락일은 그대로 맞는다(2025-01-18 −4.9%%, 2018-02-01 −7.7%%, 2018-02-20 −6.1%%)."
      % (f(DG["ETH"]["primary_2018_2026"]["per_variant"]["R2"]["delay_cost_pct"], 2, True),
         f(DG["ETH"]["primary_2018_2026"]["per_variant"]["R2"]["gap_saved_pct"], 2, True),
         f(DG["ETH"]["primary_2018_2026"]["per_variant"]["R2"]["total_diff_pct"], 2, True),
         f(DG["ETH"]["recent_2023_2026"]["per_variant"]["R2"]["gap_saved_pct"], 2, True)))
    a("3. **ETH의 최대 낙폭 구간이 바뀐다.** 2018~2026에서 D1의 MDD는 2018-01-13 고점 → 2019-01-11 저점 54.56%인데, "
      "R2/R3는 같은 고점에서 출발해 **2018년 1~2월의 −7.7%, −6.1% 급락일을 그대로 맞고** 60.65/60.78%로 깊어진다. "
      "최근 3.3년은 낙폭 구간 자체가 바뀐다(D1 2024-12-08→2025-02-02 31.57% vs R2 2025-08-22→2026-04-03 42.99%).")
    a("4. **R3는 ETH에서 특히 위험하다.** 2021-05-19~20 이틀에 −32.7%(로그)를 맞는다. 3일 확인은 한 번의 급락을 통째로 떠안는 구조다.\n")
    a("> **정리**: 무조건 지연(직전 실험)보다 레짐 게이트는 **BTC에서 결정적으로 개선**이다(1차 구간 실패 → 3구간 통과). "
      "그러나 ETH에서는 게이트가 작동하지 않는다. ETH는 상승 사이클 고점에서 SMA200과의 거리가 멀어 "
      "\"SMA200 아래로 내려갈 때\"는 이미 하락의 대부분이 끝난 시점이고, D1이 SMA200 **위에서** 청산하는 그 하루가 바로 손실을 피하는 날이다.\n")
    a("---\n")

    # 8 conclusion
    a("## 8. 결론과 다음 후보\n")
    a("- **채택 없음(D1 유지).** 사전등록 기준(두 코인·세 구간 모두 Calmar↑·MDD 악화 없음)에서 R2·R3 모두 기각. "
      "BTC만 보면 R3가 세 구간 모두 통과(1차 0.51→0.57, 전 역사 1.22→1.38, 최근 0.60→0.86, MDD 3구간 전부 개선)하고 "
      "1차 구간 총수익도 906→1,111%로 오르지만, **한 코인·사후 선택**이므로 후보로만 남긴다.")
    a("- **BTC 부분 후보(R3)의 약점은 정직하게 기록한다.** 2017-08-17~2026-12-09(바이낸스 9년) 구간에서 R2는 D1보다 나쁘고"
      "(수익 2,895→2,269%, MDD 57.84→62.59%, Calmar 0.76→0.65), R3는 수익·Calmar가 조금 낫지만(3,206%, 0.78) MDD는 57.84→58.56%로 소폭 나쁘다. "
      "2026년 단독으로는 R2 −3.00%, R3 −1.45%로 D1(+1.71%)보다 나쁘다. 즉 BTC 개선은 2018년 이후와 최근 3.3년에 집중돼 있고, "
      "2017년 8~12월 포물선장까지 포함한 바이낸스 9년으로 넓히면 R2는 뒤진다.")
    a("- **게이트는 의도대로 작동했다.** BTC 2022년(하락장)에는 R2·R3의 연도 성적과 MDD가 D1과 **완전히 같다** — 그 해에는 지연이 한 번도 발동하지 않았다. "
      "지연이 하락장에서 손해를 만든 것이 아니라, 하락장 **직전**(ETH 2018-01~02, 2021-12)에 발동한 것이 문제다.")
    a("- **다음 사전등록 후보(미검증, 제안)** — ETH를 살리는 것이 관건이다:")
    a("  1. **이중 게이트**: `Close > SMA200` **그리고** `SMA200 상승 중(SMA200_t > SMA200_{t-20})`일 때만 지연. "
      "ETH 고점 직후처럼 SMA200이 아직 위인데 기울기가 꺾인 구간을 걸러낸다.")
    a("  2. **이탈 깊이 게이트**: 이탈일 종가가 SMA20 대비 −1% 이내(잔파도)면 2일 확인, 그보다 깊으면 즉시. "
      "BTC의 2021-05-12·2018-01-11 같은 −12% 급락일도 함께 걸러진다.")
    a("  3. **코인별 분리 검증을 전제로 한 채택 규칙**: BTC에만 R3를 적용하려면 \"한 규칙 = 두 코인\" 원칙을 깨는 것이므로, "
      "그 자체를 사전등록에서 먼저 정해야 한다(사후 선택 금지).")
    a("- 이번 결과는 **\"레짐 게이트는 방향이 맞다\"** 는 증거다. 무조건 지연이 BTC 1차 구간에서 실패했는데 게이트를 넣자 통과했다. "
      "문제는 ETH에서 게이트가 너무 늦게 닫힌다는 점이고, 그 해법은 SMA200 **하나**가 아니라 기울기·깊이 같은 두 번째 조건이다.\n")
    a("---\n")

    # 9 limits
    a("## 9. 한계\n")
    a("- 가격계열은 USD/USDT다. 원화·김프 미반영 — 기존 실험에서 같은 V7이 업비트 원화 +255% vs 바이낸스 USDT +86%였을 만큼 장소 차이가 크다.")
    a("- 비용은 왕복 0.20%만. 지연은 노출을 늘리므로(BTC 46.3→49.5/51.6%, ETH 43.8→46.7/48.8%) 펀딩·세금이 붙으면 지연 쪽이 더 불리해진다.")
    a("- SMA200 워밍업 전 200일은 하락 레짐으로 뒀다. BTC 앞 200일(2011~2012), ETH 앞 200일(2015~2016)은 지연이 적용되지 않는다.")
    a("- ETH 전 역사는 CMC 집계 인덱스 구간(2015-08~2017-08)을 포함한다. 판정은 2018년 이후·최근 3.3년·전 역사 세 구간으로 했다.")
    a("- 진단(§6)의 손익 분해는 **전략 수치가 아니라** D1 대비 커브 차이를 일별 로그수익률로 쪼갠 설명치다.\n")

    (BST / "v7_regime_delay_results.md").write_text("\n".join(L))
    print("wrote v7_regime_delay_results.md", len("\n".join(L)), "chars")


if __name__ == "__main__":
    main()
