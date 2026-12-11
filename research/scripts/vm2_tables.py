"""Emit the markdown tables of the V7-maximization report straight from the result JSONs,
so no number in the report is typed by hand."""
import json
import pathlib

BST = pathlib.Path(__file__).parent
OUT = BST / "vm2_tables"
OUT.mkdir(exist_ok=True)

A1 = json.loads((BST / "vm2_axis1_results.json").read_text())
A1S = json.loads((BST / "vm2_axis1_stats.json").read_text())
A2 = json.loads((BST / "vm2_axis2_results.json").read_text())
A2D = json.loads((BST / "vm2_axis2_diag.json").read_text())
A3 = json.loads((BST / "vm2_axis3_results.json").read_text())
CB = json.loads((BST / "vm2_combo.json").read_text())
INT = json.loads((BST / "vm2_integrity.json").read_text())

SEG = {"full": "전 역사", "2018": "2018~2026", "2023": "2023-08~2026-12 (Binance)", "2023_krw": "2023-08~2026-12 (업비트 원화)"}
NAMES = {"V7": "V7(E1) 기준선", "E3A": "E3A 10/20/40", "E3B": "E3B 10/20/40 (RSI14 고정)",
         "E3C": "E3C 5/20/60", "E2": "E2 10/40", "E3W": "E3W 25/50/25"}


def f(x, n=2):
    return "-" if x is None else ("{:.%df}" % n).format(x)


def axis1():
    L = ["**표 1. 앙상블 변형별 성과**\n"]
    for coin in ("BTC", "ETH"):
        L.append("**%s**\n" % coin)
        L.append("| 구간 | 변형 | 총수익률 | CAGR | MDD | Calmar | 노출 | 연 회전 | 연 비용 | 매매(트립) | 승률 | 트립 평균 |")
        L.append("|---|---|---|---|---|---|---|---|---|---|---|---|")
        for tag in ("full", "2018", "2023", "2023_krw"):
            for k in ("V7", "E3A", "E3B", "E3C", "E2", "E3W"):
                m = A1["coins"][coin][tag][k]
                bold = "**" if k == "V7" else ""
                L.append("| %s | %s%s%s | %s%% | %s%% | %s%% | %s | %s%% | %s | %s%% | %s | %s%% | %s%% |"
                         % (SEG[tag], bold, NAMES[k], bold, f(m["total_return_pct"]),
                            f(m["cagr_pct"]), f(m["mdd_pct"]), f(m["calmar"]),
                            f(m["exposure_pct"], 1), f(m["turnover_per_year"], 1),
                            f(m["cost_drag_pct_per_year"]), m.get("n") or "-",
                            f(m.get("win_rate_pct"), 1), f(m.get("avg_pct"))))
        L.append("")
    return "\n".join(L)


def axis1_single():
    L = ["**표 2. 단일 시간축 진단 (100% 단독 운용)**\n",
         "| 코인 | 구간 | S10(SMA10) | S10r(SMA10·RSI10) | S40(SMA40) | S40r(SMA40·RSI21) | S60(SMA60) | V7(SMA20) |",
         "|---|---|---|---|---|---|---|---|"]
    for coin in ("BTC", "ETH"):
        for tag in ("full", "2018", "2023"):
            r = A1S["single"][coin][tag]
            L.append("| %s | %s | %s | %s | %s | %s | %s | %s |" % (
                coin, SEG[tag],
                *["%s%% / %s" % (f(r[k]["cagr_pct"]), f(r[k]["calmar"])) for k in
                  ("S10", "S10r", "S40", "S40r", "S60", "V7")]))
    L.append("\n*셀 = CAGR / Calmar*")
    return "\n".join(L)


def axis1_boot():
    L = ["**표 3. 블록 부트스트랩 (ΔCAGR 신뢰도)**\n",
         "| 코인 | 구간 | E3A−V7 ΔCAGR | 5% 하한 | 중앙값 | 95% 상한 | P(ΔCAGR>0) | MDD 개선확률 |",
         "|---|---|---|---|---|---|---|---|"]
    for coin in ("BTC", "ETH"):
        for tag in ("full", "2018", "2023"):
            b = A1S["bootstrap"][coin][tag]["E3A_vs_V7"]
            L.append("| %s | %s | %+.2f%%p | %+.2f%%p | %+.2f%%p | %+.2f%%p | %s%% | %s%% |" % (
                coin, SEG[tag], b["d_cagr_obs_pct"], b["d_cagr_p5"], b["d_cagr_med"],
                b["d_cagr_p95"], f(b["p_cagr_gt0"], 1), f(b["p_mdd_better"], 1)))
    return "\n".join(L)


def axis2_fixed():
    L = ["**표 4. 고정 레버리지**\n",
         "| 코인 | 구간 | 0.75x CAGR/MDD/Calmar | 1.0x (기준) | 1.25x | 1.5x | 2.0x |",
         "|---|---|---|---|---|---|---|"]
    for coin in ("BTC", "ETH"):
        for tag in ("full", "2018", "2023"):
            r = A2["coins"][coin]["fixed"][tag]
            L.append("| %s | %s | %s | %s | %s | %s | %s |" % (
                coin, SEG[tag], *["%s / %s / %s" % (f(r["lev_%.2f" % l]["cagr_pct"]),
                                                    f(r["lev_%.2f" % l]["mdd_pct"]),
                                                    f(r["lev_%.2f" % l]["calmar"]))
                                  for l in (0.75, 1.0, 1.25, 1.5, 2.0)]))
    L.append("\n| 코인 | 업비트 원화 2023~2026 | 0.75x | 1.0x | 1.25x | 1.5x | 2.0x |")
    L.append("|---|---|---|---|---|---|---|")
    for coin in ("BTC", "ETH"):
        r = A2["coins"][coin]["krw"]["fixed"]
        L.append("| %s | 총수익%% / MDD%% / Calmar | %s | %s | %s | %s | %s |" % (
            coin, *["%.2f / %.2f / %.2f" % (r["lev_%.2f" % l]["total_return_pct"],
                                            r["lev_%.2f" % l]["mdd_pct"],
                                            r["lev_%.2f" % l]["calmar"])
                    for l in (0.75, 1.0, 1.25, 1.5, 2.0)]))
    return "\n".join(L)


def axis2_vt():
    L = ["**표 5. 변동성 타겟팅 (목표변동성 / 비중상한)**\n"]
    for coin in ("BTC", "ETH"):
        L.append("**%s**\n" % coin)
        L.append("| 구간 | 40/cap1.0 | 40/1.25 | 40/1.5 | 50/1.0 | 50/1.25 | 50/1.5 | 60/1.0 | 60/1.25 | 60/1.5 |")
        L.append("|---|---|---|---|---|---|---|---|---|---|")
        keys = ["vt_40_cap1.00", "vt_40_cap1.25", "vt_40_cap1.50", "vt_50_cap1.00",
                "vt_50_cap1.25", "vt_50_cap1.50", "vt_60_cap1.00", "vt_60_cap1.25", "vt_60_cap1.50"]
        for tag in ("full", "2018", "2023"):
            r = A2["coins"][coin]["vt"][tag]
            L.append("| %s | %s |" % (SEG[tag], " | ".join(
                "%s / %s / %s" % (f(r[k]["cagr_pct"]), f(r[k]["mdd_pct"]), f(r[k]["calmar"])) for k in keys)))
        r = A2["coins"][coin]["krw"]["vt"]
        L.append("| 업비트 원화 | %s |" % " | ".join(
            "%.1f / %.1f / %.2f" % (r[k]["total_return_pct"], r[k]["mdd_pct"], r[k]["calmar"]) for k in keys))
        L.append("")
    L.append("*셀 = CAGR / MDD / Calmar (업비트 행은 총수익 / MDD / Calmar)*")
    return "\n".join(L)


def axis2_dd():
    L = ["**표 6. 최대 낙폭 에피소드와 조달비용 민감도**\n",
         "| 케이스 | 최대 DD | 고점 | 저점 | 회복 | 50% 아래 일수 |",
         "|---|---|---|---|---|---|"]
    for coin in ("BTC", "ETH"):
        for k, v in A2D[coin]["drawdowns"].items():
            w = v["worst"]
            L.append("| %s %s | %s%% | %s | %s | %s | %s (%s%%) |" % (
                coin, k, f(w["dd_pct"]), w["peak_day"], w["trough_day"],
                w["recover_day"] or "미회복", v["days_below_50pct"], f(v["pct_days_below_50pct"], 1)))
    L.append("\n*조달비용 민감도 (전 역사)*\n")
    L.append("| 코인 | 조달비용 | 1.25x CAGR/Calmar | 1.5x | 2.0x |")
    L.append("|---|---|---|---|---|")
    for coin in ("BTC", "ETH"):
        for rate, rec in A2D[coin]["funding"].items():
            cells = []
            for name in ("lev_1.25", "lev_1.50", "lev_2.00"):
                v = rec["%s_%s" % (name, rate)]
                cells.append("%s / %s" % (f(v["cagr_pct"]), f(v["calmar"])))
            L.append("| %s | 연 %s | %s | %s | %s |" % (coin, rate, *cells))
    return "\n".join(L)


def axis3():
    L = ["**표 7. 대기자금 회전**\n",
         "| 코인 | 구간 | 규칙 | 총수익률 | CAGR | MDD | Calmar | 노출 | ETF 가동률 | 무비용 CAGR | 비용이 깎은 %p |",
         "|---|---|---|---|---|---|---|---|---|---|---|"]
    order = ["base", "A", "B", "D", "ALL", "TLT0", "F", "RF3"]
    label = {"base": "기준(현금 0%)", "A": "A QQQ/GLD/TLT", "B": "B QQQ/GLD", "D": "D TLT만",
             "ALL": "참고 모두보유", "TLT0": "참고 TLT상시", "F": "참고 SMA200", "RF3": "참고 현금 3%"}
    for coin in ("BTC", "ETH"):
        for tag in ("full", "2018", "2023"):
            for k in order:
                m = A3["coins"][coin][tag][k]
                L.append("| %s | %s | %s | %s%% | %s%% | %s%% | %s | %s%% | %s%% | %s%% | %s |" % (
                    coin, SEG[tag], label[k], f(m["total_return_pct"]), f(m["cagr_pct"]),
                    f(m["mdd_pct"]), f(m["calmar"]), f(m["exposure_pct"], 1),
                    f(m["etf_active_pct"], 1), f(m.get("cagr_no_cost")), f(m.get("cost_drag_cagr_pp"))))
    L.append("\n*BTC 50% + ETH 50% 서브계좌 (각자 CASH인 몫을 ETF로 회전)*\n")
    L.append("| 50/50 포트폴리오 | 규칙 C | 규칙 C 기준(현금 0%) |")
    L.append("|---|---|---|")
    for tag in ("full", "2018", "2023"):
        c, b = A3["portfolio_50_50"][tag]["C"], A3["portfolio_50_50"][tag]["Cbase"]
        L.append("| %s | %s%% / %s%% / %s / %s | %s%% / %s%% / %s / %s |" % (
            SEG[tag], f(c["total_return_pct"]), f(c["cagr_pct"]), f(c["mdd_pct"]), f(c["calmar"]),
            f(b["total_return_pct"]), f(b["cagr_pct"]), f(b["mdd_pct"]), f(b["calmar"])))
    L.append("\n*셀 = 총수익 / CAGR / MDD / Calmar*")
    return "\n".join(L)


def combo():
    L = ["**표 8. 50/50 BTC·ETH 계좌**\n",
         "| 구간 | P0 V7 둘 다 | P1 E3A 둘 다 | P2 E3A(BTC)+V7(ETH) | P3 P2+변동성타겟(BTC) |",
         "|---|---|---|---|---|"]
    for tag in ("full", "2018", "2023"):
        r = CB[tag]
        L.append("| %s | %s | %s | %s | %s |" % (
            SEG[tag], *["%s%% / %s / %s" % (f(r[k]["cagr_pct"]), f(r[k]["mdd_pct"]),
                                            f(r[k]["calmar"]))
                        for k in ("P0_V7_both", "P1_E3A_both", "P2_E3A_BTC_V7_ETH",
                                  "P3_E3Avt_BTC_V7_ETH")]))
    L.append("\n*셀 = CAGR / MDD / Calmar*")
    return "\n".join(L)


def integrity():
    L = ["| ID | 검사 | 결과 |", "|---|---|---|"]
    L.append("| I-0 | 공개 장부 기준선 재현 (가중엔진 → 기존 엔진) | %s |" % ", ".join(
        "%s %s (상대오차 %s)" % (c, "{:,.2f}".format(v["engine"]), v["rel_diff"])
        for c, v in INT["I0"].items()))
    L.append("| I-1 | 절단 (T에서 자르고 재계산) | %d건, 최대 상대차 %s |" % (
        len(INT["I1"]), max(x["max_rel_diff"] for x in INT["I1"])))
    L.append("| I-2 | 오염 (T 이후 봉 ×3) | %d건, 최대 상대차 %s |" % (
        len(INT["I2"]), max(x["max_rel_diff"] for x in INT["I2"])))
    L.append("| I-3 | ETF 미래참조 (세션 ≤T만으로 상태 재계산) | %d건, 최대 상대차 %s |" % (
        len(INT["I3"]), max(x["max_rel_diff"] for x in INT["I3"])))
    L.append("| I-4 | 비용식 (\\|Δw\\|×0.10%% 재계산 대조) | %s |" % ", ".join(
        "%s %s→%s" % (x["coin"], x["engine_turnover"], x["recomputed"]) for x in INT["I4"]))
    L.append("| 전체 | | **%s** |" % ("통과" if INT["all_pass"] else "실패"))
    return "\n".join(L)


files = {"axis1": axis1(), "axis1_single": axis1_single(), "axis1_boot": axis1_boot(),
         "axis2_fixed": axis2_fixed(), "axis2_vt": axis2_vt(), "axis2_dd": axis2_dd(),
         "axis3": axis3(), "combo": combo(), "integrity": integrity()}
for k, v in files.items():
    (OUT / (k + ".md")).write_text(v + "\n")
    print(k, len(v))
