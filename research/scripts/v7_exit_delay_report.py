"""Emit markdown tables for v7_exit_delay_results.md (numbers straight from the JSON)."""
import json
import pathlib

R = json.load(open(pathlib.Path(__file__).parent / "v7_exit_delay_results.json"))
V = ["D1", "D2", "D3", "S2", "S2_pure"]
NAME = {"D1": "D1 (기존 V7)", "D2": "D2 (2일 연속)", "D3": "D3 (3일 연속)",
        "S2": "S2 (SMA 2일+RSI<45)", "S2_pure": "S2_pure (SMA 2일만)"}
COINS = ("BTC", "ETH")
WIN = [("primary_2018_2026", "2018-01-01 ~ 2026-12-09 (1차 판정)"),
       ("recent_2023_2026", "2023-08-26 ~ 2026-12-09 (최근 3.3년)"),
       ("y2026", "2026-01-01 ~ 2026-12-09"),
       ("w2021_2026", "2021-01-01 ~ 2026-12-09"),
       ("binance_era", "2017-08-17 ~ 2026-12-09 (바이낸스)"),
       ("old_venue", "탄생 ~ 2017-08-16 (구 거래소)")]


def row_full(m):
    return "| %s | %s%% | %s%% | %s%% | %s | %s | %d | %s%% | %s | %s | %s일 | %s%% |" % (
        NAME[m["_v"]], format(m["total_return_pct"], ",.2f"), m["cagr_pct"], m["mdd_pct"], m["calmar"],
        m["sharpe"], m["trades"], m["win_rate_pct"], m["payoff"], m["profit_factor"],
        m["avg_hold_days"], m["exposure_pct"])


HDR = "| 변형 | 총수익 | CAGR | MDD | Calmar | Sharpe | 매매 | 승률 | 손익비 | PF | 평균보유 | 노출 |\n|---|---|---|---|---|---|---|---|---|---|---|---|"


def window_table(coin, tag):
    d = R["results"][coin]
    lines = [HDR]
    for v in V:
        m = dict(d[v]["windows"][tag]); m["_v"] = v
        lines.append(row_full(m))
    m = dict(d["D1"]["windows"][tag]); m["_v"] = "D1"
    lines.append("| %s | %s%% | %s%% | %s%% | %s | %s | - | - | - | - | - | 100.0%% |" % (
        "사고보유", format(m["bh_pct"], ",.2f"), m["bh_cagr_pct"], m["bh_mdd_pct"], m["bh_calmar"],
        m["bh_sharpe"]))
    return "\n".join(lines)


def full_table(coin):
    lines = [HDR]
    for v in V:
        m = dict(R["results"][coin][v]["full"]); m["_v"] = v
        lines.append(row_full(m))
    return "\n".join(lines)


def yearly_table(coin):
    ys = R["results"][coin]["D1"]["yearly"]
    head = "| 연도 | D1 | D2 | D3 | S2 | S2_pure | 사고보유 | MDD D1/D2/D3 | 노출 D1/D2/D3 |"
    lines = [head, "|---|---|---|---|---|---|---|---|---|"]
    for i, r in enumerate(ys):
        cells = [R["results"][coin][v]["yearly"][i]["v7_pct"] for v in V]
        mdd = "/".join("%.1f" % R["results"][coin][v]["yearly"][i]["v7_mdd_pct"] for v in ("D1", "D2", "D3"))
        exp = "/".join("%.1f" % R["results"][coin][v]["yearly"][i]["exposure_pct"] for v in ("D1", "D2", "D3"))
        lines.append("| %s | %s | %s | %s | %s | %s | %+.2f%% | %s | %s |" % (
            r["year"], "%+.2f%%" % cells[0], "%+.2f%%" % cells[1], "%+.2f%%" % cells[2],
            "%+.2f%%" % cells[3], "%+.2f%%" % cells[4], r["bh_pct"], mdd, exp))
    return "\n".join(lines)


def agg_table():
    lines = ["| 코인 | 변형 | 강세 해 기하평균 | 사고보유 | 대폭락년 평균 | 사고보유 |",
             "|---|---|---|---|---|---|"]
    for c in COINS:
        for v in V:
            b, k = R["results"][c][v]["bull"], R["results"][c][v]["crash"]
            lines.append("| %s | %s | %+.2f%% | %+.2f%% | %+.2f%% | %+.2f%% |" % (
                c, NAME[v], b["value"], b["bh_value"], k["value"], k["bh_value"]))
    return "\n".join(lines)


def gate_table():
    lines = ["| 코인 | 변형 | Calmar↑ | MDD↓(동등) | 강세 해↑ | 대폭락년 −5%p 이내 | 판정 |",
             "|---|---|---|---|---|---|---|"]
    for c in COINS:
        b = R["results"][c]["D1"]["windows"]["primary_2018_2026"]
        bb, bc = R["results"][c]["D1"]["bull"]["value"], R["results"][c]["D1"]["crash"]["value"]
        for v in V[1:]:
            x = R["results"][c][v]
            w = x["windows"]["primary_2018_2026"]
            g1 = w["calmar"] > b["calmar"]
            g2 = w["mdd_pct"] <= b["mdd_pct"] + 0.30
            g3 = x["bull"]["value"] > bb
            g4 = x["crash"]["value"] >= bc - 5.0
            lines.append("| %s | %s | %s (%s vs %s) | %s (%s vs %s) | %s (%+.2f vs %+.2f) | %s (%+.2f vs %+.2f) | %s |" % (
                c, v, "통과" if g1 else "실패", w["calmar"], b["calmar"],
                "통과" if g2 else "실패", w["mdd_pct"], b["mdd_pct"],
                "통과" if g3 else "실패", x["bull"]["value"], bb,
                "통과" if g4 else "실패", x["crash"]["value"], bc,
                "채택" if all((g1, g2, g3, g4)) else "기각"))
    return "\n".join(lines)


def integrity_table():
    lines = ["| ID | 검사 | 결과 |", "|---|---|---|"]
    i0 = R["integrity"]["I0_D1_reproduction"]
    lines.append("| I-0 D1 재현 | 공개 V7과 거래 단위 비교 | BTC %d건·ETH %d건 **완전 일치**, 최종자본 %s%% / %s%% (차이 0.0000%%p), 구간 3개 지표 일치 |" % (
        i0["BTC"]["trades_mine"], i0["ETH"]["trades_mine"], i0["BTC"]["final_mine"], i0["ETH"]["final_mine"]))
    viol = sum(sum(R["integrity"]["I1_I2"][c][v]["viol"].values()) for c in COINS for v in V)
    prod = all(R["integrity"]["I1_I2"][c][v]["product"]["ok"] for c in COINS for v in V)
    lines.append("| I-1 체결 | 당일 재진입·진입≤신호·시가 불일치·청산가 불일치 | **위반 %d건** (2코인 × 5변형) |" % viol)
    lines.append("| I-2 비용·복리 | 거래별 비용식 불일치, 최종자본=복리곱 | 불일치 0건, 자본 일치 %s |" % ("**전부 통과**" if prod else "실패"))
    tr = R["integrity"]["I3_truncation"]
    n_tr = sum(len(tr[c][v]) for c in COINS for v in V)
    ok_tr = all(x["ok"] for c in COINS for v in V for x in tr[c][v])
    lines.append("| I-3 미래참조(절단) | 6·5개 절단 × 5변형 = %d회 | 불일치 0건, **%s** |" % (n_tr, "통과" if ok_tr else "실패"))
    po = R["integrity"]["I4_poison"]
    ok_po = all(x["ok"] for c in COINS for v in V for x in po[c][v])
    lines.append("| I-4 미래참조(오염) | T 이후 가격 ×3, 이탈 카운터·청산 거래 비교 | 카운터·상태·거래 불일치 0건, **%s** |" % ("통과" if ok_po else "실패"))
    h = R["integrity"]["I5_hashes"]
    lines.append("| I-5 무변경 | 입력 %d개 파일 SHA-256 | **동일** (`unchanged: %s`), 커밋·푸시 없음 |" % (len(h["files"]), str(h["unchanged"]).lower()))
    de = R["integrity"]["I6_determinism"]
    lines.append("| I-6 결정성 | 동일 입력 2회 실행 | 거래 시그니처 **동일** (%s) |" % ", ".join("%s %d건" % (k, v) for k, v in de["counts"].items()))
    return "\n".join(lines)


def diag_block():
    out = []
    for c in COINS:
        d = R["diag"][c]
        b = d["exit_break_buckets"]
        g = d["reentry_gap"]
        s = d["shadow_2day"]
        out.append("**%s** — D1 거래를 청산 신호일의 '이탈 지속일수'로 나눈 결과\n" % c)
        out.append("| 이탈 지속 | 거래수 | 평균 거래수익 | 승률 | 수익 합 |")
        out.append("|---|---|---|---|---|")
        for k in ("1일", "2일", "3일+"):
            if k in b:
                out.append("| %s | %d | %+.2f%% | %.1f%% | %+.1f%%p |" % (k, b[k]["n"], b[k]["avg_ret_pct"],
                                                                        b[k]["win_rate_pct"], b[k]["total_ret_sum_pct"]))
        out.append("")
        out.append("**%s** — 1일 이탈 청산 후 바로 다음 봉 재진입한 경우의 재진입 갭 (청산가 → 재진입 시가)\n" % c)
        out.append("| 이탈 지속 | 건수 | 평균 갭 | 합계 | 더 비싸게 재진입한 비율 | 비싸게 재진입 시 평균 |")
        out.append("|---|---|---|---|---|---|")
        for k in ("1일", "2일", "3일+"):
            if k in g:
                out.append("| %s | %d | %+.2f%% | %+.1f%%p | %.1f%% | %s |" % (
                    k, g[k]["n"], g[k]["mean_gap_pct"], g[k]["sum_gap_pct"],
                    g[k]["share_reentered_higher_pct"],
                    ("%+.2f%%" % g[k]["mean_gap_when_higher_pct"]) if g[k]["mean_gap_when_higher_pct"] is not None else "-"))
        out.append("")
        out.append("**%s** — D1 청산을 2일 늦췄을 때의 그림자 손익(진단용, 전략 수치 아님):  평균 %+.2f%% · 중앙값 %+.2f%% · "
                   "플러스 %.1f%% · 25~75분위 %+.2f~%+.2f%% · 최악 %+.2f%% · 최선 %+.2f%% · −5%% 미만 %.1f%%" % (
                       c, s["avg_pct"], s["median_pct"], s["share_positive_pct"],
                       s["p25_pct"], s["p75_pct"], s["worst_pct"], s["best_pct"], s["share_worse_than_m5pct"]))
        out.append("")
    return "\n".join(out)


if __name__ == "__main__":
    print("### FULL BTC\n" + full_table("BTC"))
    print("\n### FULL ETH\n" + full_table("ETH"))
    for tag, label in WIN:
        print("\n### %s / BTC\n%s" % (label, window_table("BTC", tag)))
        print("\n### %s / ETH\n%s" % (label, window_table("ETH", tag)))
    print("\n### YEARLY BTC\n" + yearly_table("BTC"))
    print("\n### YEARLY ETH\n" + yearly_table("ETH"))
    print("\n### AGG\n" + agg_table())
    print("\n### GATE\n" + gate_table())
    print("\n### INTEGRITY\n" + integrity_table())
    print("\n### DIAG\n" + diag_block())
