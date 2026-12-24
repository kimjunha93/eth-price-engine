"""V7(E1) early-exit / 50% split take-profit backtest on ETHUSDT daily (v6exp data_usdt file).

Data  : v6exp/data_usdt/ethusdt_binance_1d.json (2018-08-01 .. 2026-12-08, 3052 days)
Output: research/eth-v7-peak-exit/exit_backtest_results.json
        research/eth-v7-peak-exit/exit_backtest_table.md

Timing: rule seen at CLOSE of day t (features of day t only) -> fill at OPEN of t+1.
Full early exit blocks re-entry until the V7 state turns off and back on (block_reentry=True);
with immediate re-entry the exit and next-morning buyback cancel out, so that is only a
sensitivity row.  Split sells 50% at the first trigger; the remaining 50% runs to V7(E1).
"""
import json, math, pathlib
import v7lib as L

OUT = pathlib.Path(__file__).resolve().parent
days, bars = L.load_bars()
F = L.features(days, bars)
ST = L.state_series(days, F)
IDX = {d: i for i, d in enumerate(days)}


def pf(d, k=1):
    i = IDX[d] - k
    return F[days[i]] if i >= 0 else None


def rsi(d): return F[d]["rsi14"]
def rsi_prev(d):
    p = pf(d); return p["rsi14"] if p else None
def close_prev(d):
    p = pf(d); return p["c"] if p else None
def rsi_peak(d):
    rp = rsi_prev(d); return rp is not None and F[d]["rsi14"] < rp
def hi20(d): return (F[d]["hi_sma20"] or 0) * 100
def cl20(d): return (F[d]["cl_sma20"] or 0) * 100
def r30(d): return (F[d]["ret30"] or 0) * 100
def down(d):
    cp = close_prev(d); return cp is not None and F[d]["c"] < cp
def below(i): return i["below200_entry"]
def touch200(d):
    f = F[d]; return f["sma200"] is not None and f["h"] >= f["sma200"]


def combo_heat(d):
    return ((rsi(d) >= 70 and rsi_peak(d)) or (hi20(d) >= 25 and down(d))
            or (r30(d) >= 50 and down(d)))


def cl20_or_r30(d):
    return (cl20(d) >= 15 and down(d)) or (r30(d) >= 50 and down(d))


RULES = {
    # ---- full 100% early exit, always on ----
    "A1_rsi75_peak": dict(exit_fn=lambda i: rsi(i["day"]) >= 75 and rsi_peak(i["day"])),
    "A2_rsi70_peak": dict(exit_fn=lambda i: rsi(i["day"]) >= 70 and rsi_peak(i["day"])),
    "A3_rsi80_peak": dict(exit_fn=lambda i: rsi(i["day"]) >= 80 and rsi_peak(i["day"])),
    "A4_rsi_cross_under70": dict(exit_fn=lambda i: rsi(i["day"]) < 70 and max(
        rsi_prev(i["day"]) or 0, (pf(i["day"], 2) or {}).get("rsi14") or 0) >= 75),
    "A5_hi20_25_down": dict(exit_fn=lambda i: hi20(i["day"]) >= 25 and down(i["day"])),
    "A6_cl20_15_down": dict(exit_fn=lambda i: cl20(i["day"]) >= 15 and down(i["day"])),
    "A7_cl20_20_down": dict(exit_fn=lambda i: cl20(i["day"]) >= 20 and down(i["day"])),
    "A8_r30_50_down": dict(exit_fn=lambda i: r30(i["day"]) >= 50 and down(i["day"])),
    "A9_r30_60_down": dict(exit_fn=lambda i: r30(i["day"]) >= 60 and down(i["day"])),
    "A10_bb_touch_return": dict(exit_fn=lambda i: (F[i["day"]]["hi_bb_up"] or -1) > 0
                                and F[i["day"]]["cl_bb_up"] < 0),
    "A11_bb_close_return": dict(exit_fn=lambda i: ((pf(i["day"]) or {}).get("cl_bb_up") or -1) > 0
                                and F[i["day"]]["cl_bb_up"] < 0),
    "A12_combo_heat": dict(exit_fn=lambda i: combo_heat(i["day"])),
    "A13_cl20_or_r30_down": dict(exit_fn=lambda i: cl20_or_r30(i["day"])),
    # ---- full exit, only when the trade entered below SMA200 ----
    "C1_below200_touch_down": dict(exit_fn=lambda i: below(i) and touch200(i["day"]) and down(i["day"])),
    "C2_below200_touch": dict(exit_fn=lambda i: below(i) and touch200(i["day"])),
    "C3_below200_rsi70_peak": dict(exit_fn=lambda i: below(i) and rsi(i["day"]) >= 70 and rsi_peak(i["day"])),
    "C4_below200_hi20_25_down": dict(exit_fn=lambda i: below(i) and hi20(i["day"]) >= 25 and down(i["day"])),
    "C5_below200_cl20_15_down": dict(exit_fn=lambda i: below(i) and cl20(i["day"]) >= 15 and down(i["day"])),
    "C6_below200_r30_50_down": dict(exit_fn=lambda i: below(i) and r30(i["day"]) >= 50 and down(i["day"])),
    # ---- 50% split, always on ----
    "S1_rsi75_peak_split": dict(split_fn=lambda i: rsi(i["day"]) >= 75 and rsi_peak(i["day"])),
    "S2_rsi70_peak_split": dict(split_fn=lambda i: rsi(i["day"]) >= 70 and rsi_peak(i["day"])),
    "S3_hi20_25_split": dict(split_fn=lambda i: hi20(i["day"]) >= 25),
    "S4_r30_50_down_split": dict(split_fn=lambda i: r30(i["day"]) >= 50 and down(i["day"])),
    "S5_combo_heat_split": dict(split_fn=lambda i: combo_heat(i["day"])),
    "S6_cl20_15_down_split": dict(split_fn=lambda i: cl20(i["day"]) >= 15 and down(i["day"])),
    "S7_cl20_20_down_split": dict(split_fn=lambda i: cl20(i["day"]) >= 20 and down(i["day"])),
    "S8_cl20_or_r30_down_split": dict(split_fn=lambda i: cl20_or_r30(i["day"])),
    # ---- 50% split, only when entered below SMA200 ----
    "S9_below200_touch_split": dict(split_fn=lambda i: below(i) and touch200(i["day"])),
    "S10_below200_touch_down_split": dict(split_fn=lambda i: below(i) and touch200(i["day"]) and down(i["day"])),
    "S11_below200_rsi70_peak_split": dict(split_fn=lambda i: below(i) and rsi(i["day"]) >= 70 and rsi_peak(i["day"])),
    "S12_below200_cl20_15_down_split": dict(split_fn=lambda i: below(i) and cl20(i["day"]) >= 15 and down(i["day"])),
    "S13_below200_r30_50_down_split": dict(split_fn=lambda i: below(i) and r30(i["day"]) >= 50 and down(i["day"])),
}

PERIODS = {
    "full": ("2018-08-01", "2026-12-08"),
    "first_half": ("2018-08-01", "2021-12-31"),
    "second_half": ("2022-01-01", "2026-12-08"),
}


def run(rule, period="full"):
    s0, s1 = PERIODS[period]
    dd = [d for d in days if s0 <= d <= s1]
    r = L.run_v7(dd, bars, ST, F, **rule)
    m = L.metrics(r["curve"], dd, r["trades"], bars)
    m["exits"] = {}
    for t in r["trades"]:
        k = t["reason"].split("_")[0]
        m["exits"][k] = m["exits"].get(k, 0) + 1
    m["splits"] = sum(1 for t in r["trades"] if t["kind"] == "split_exit")
    return m, r


# ------------------------------------------------------------ sensitivity grid
def sens():
    rows = []
    def add(fam, label, rule):
        ms = {p: run(rule, p)[0] for p in PERIODS}
        b = {p: run({}, p)[0] for p in PERIODS}
        rows.append(dict(family=fam, label=label,
                         full=ms["full"]["total_return_pct"], full_d=round(ms["full"]["total_return_pct"] - b["full"]["total_return_pct"], 1),
                         calmar=ms["full"]["calmar"], mdd=ms["full"]["mdd_pct"],
                         h1=ms["first_half"]["total_return_pct"], h1_d=round(ms["first_half"]["total_return_pct"] - b["first_half"]["total_return_pct"], 1),
                         h2=ms["second_half"]["total_return_pct"], h2_d=round(ms["second_half"]["total_return_pct"] - b["second_half"]["total_return_pct"], 1)))
    for th in (10, 12, 15, 18, 20):
        add("cl20>=T & down (full)", "cl20>=%d & down" % th,
            dict(exit_fn=lambda i, th=th: cl20(i["day"]) >= th and down(i["day"])))
    for th in (20, 25, 30):
        add("hi20>=T & down (full)", "hi20>=%d & down" % th,
            dict(exit_fn=lambda i, th=th: hi20(i["day"]) >= th and down(i["day"])))
    for th in (40, 50, 60):
        add("r30>=T & down (full)", "r30>=%d & down" % th,
            dict(exit_fn=lambda i, th=th: r30(i["day"]) >= th and down(i["day"])))
    for th in (65, 70, 75):
        add("rsi>=T & peak (full)", "rsi>=%d & peak" % th,
            dict(exit_fn=lambda i, th=th: rsi(i["day"]) >= th and rsi_peak(i["day"])))
    for th in (10, 12, 15, 18, 20):
        add("cl20>=T & down (50% split)", "cl20>=%d & down split" % th,
            dict(split_fn=lambda i, th=th: cl20(i["day"]) >= th and down(i["day"])))
    for th in (40, 50, 60):
        add("r30>=T & down (50% split)", "r30>=%d & down split" % th,
            dict(split_fn=lambda i, th=th: r30(i["day"]) >= th and down(i["day"])))
    # immediate re-entry sensitivity
    for nm, rule in (("cl20>=15 & down (재진입 즉시)", dict(exit_fn=lambda i: cl20(i["day"]) >= 15 and down(i["day"]), block_reentry=False)),
                     ("r30>=50 & down (재진입 즉시)", dict(exit_fn=lambda i: r30(i["day"]) >= 50 and down(i["day"]), block_reentry=False)),
                     ("rsi>=70 & peak (재진입 즉시)", dict(exit_fn=lambda i: rsi(i["day"]) >= 70 and rsi_peak(i["day"]), block_reentry=False))):
        add("block_reentry=False", nm, rule)
    return rows


# ----------------------------------------------- leave-best-trade-out robustness
def log_robustness(rule):
    m, r = run(rule, "full")
    base_r = L.run_v7(days, bars, ST, F)
    base = L.metrics(base_r["curve"], days, base_r["trades"], bars)
    bt = {t["entry_day"]: t for t in base_r["trades"]}
    rt = {t["entry_day"]: t for t in r["trades"]}
    cons = []
    for k in set(bt) & set(rt):
        a, b = bt[k]["ret_pct"], rt[k]["ret_pct"]
        if abs(a - b) > 1e-9 or bt[k]["exit_day"] != rt[k]["exit_day"]:
            cons.append((math.log((1 + b / 100) / (1 + a / 100)), k))
    cons.sort(reverse=True)
    tot_log = sum(c for c, _ in cons)
    out = dict(changed=len(cons), n_better=sum(1 for c, _ in cons if c > 0), n_worse=sum(1 for c, _ in cons if c < 0),
               sum_log=round(tot_log, 3), ratio=round(m["final"] / base["final"], 3),
               top=[(round(c, 2), k) for c, k in cons[:3]], bottom=[(round(c, 2), k) for c, k in cons[-3:]])
    if cons:
        out["ex_best_ratio"] = round(math.exp(tot_log - cons[0][0]), 3)
        out["ex_top2_ratio"] = round(math.exp(tot_log - cons[0][0] - (cons[1][0] if len(cons) > 1 else 0)), 3)
    return out


def main():
    out = {"periods": {}, "rules": {}, "sensitivity": sens(), "robustness": {}}
    for per in PERIODS:
        b, _ = run({}, per)
        out["periods"][per] = {"baseline": b, "rules": {}}
        for name, rule in RULES.items():
            m, _ = run(rule, per)
            out["periods"][per]["rules"][name] = m
    for name, rule in RULES.items():
        out["robustness"][name] = log_robustness(rule)
    (OUT / "exit_backtest_results.json").write_text(json.dumps(out, indent=1, ensure_ascii=False))

    b = out["periods"]["full"]["baseline"]
    b1 = out["periods"]["first_half"]["baseline"]
    b2 = out["periods"]["second_half"]["baseline"]

    def row(tag, m, m1, m2):
        return ("| %s | %.1f | %+.1f | %.2f | %.2f | %+.2f | %.1f | %.1f | %.2f | %.1f | %+.1f | %.1f | %+.1f | %s |" % (
            tag, m["total_return_pct"], m["total_return_pct"] - b["total_return_pct"], m["cagr_pct"], m["mdd_pct"],
            (m["calmar"] or 0) - (b["calmar"] or 0), m["win_rate_pct"], m["mean_trade_pct"], m["calmar"] or 0,
            m["total_return_pct"] * 0 + m["win_rate_pct"], m1["total_return_pct"] - b1["total_return_pct"],
            m1["total_return_pct"], m1["mdd_pct"] - b1["mdd_pct"], m2["total_return_pct"] - b2["total_return_pct"],
            m2["total_return_pct"] * 0 + m2["total_return_pct"], str(m["exits"])))

    lines = []
    lines.append("# ETH V7(E1) 조기 청산·50% 분할 익절 백테스트\n")
    lines.append("데이터 `v6exp/data_usdt/ethusdt_binance_1d.json` (%d일, %s~%s) · 비용 편도 0.10%%(왕복 0.20%%) · 신호 T일 종가 → T+1일 시가 체결 · 전체 V7 거래 %d건 · 200일선 워밍업 전 7건 포함\n"
                 % (len(days), days[0], days[-1], b["trades"]))
    lines.append("기준선 V7(E1): 총 %+.1f%%, CAGR %.2f%%, MDD %.2f%%, Calmar %.2f, 승률 %.1f%%, 거래당 평균 %+.2f%%, 거래 %d건\n"
                 % (b["total_return_pct"], b["cagr_pct"], b["mdd_pct"], b["calmar"], b["win_rate_pct"], b["mean_trade_pct"], b["trades"]))
    lines.append("전반부(2018-08~2021-12): 총 %+.1f%%, MDD %.2f%% · 후반부(2022-01~2026-12): 총 %+.1f%%, MDD %.2f%% (파일이 2018-08-01부터 시작해 2017년 구간은 없음)\n"
                 % (b1["total_return_pct"], b1["mdd_pct"], b2["total_return_pct"], b2["mdd_pct"]))
    lines.append("| 규칙 | 전체 총수익% | Δ전체 | CAGR% | MDD% | ΔCalmar | 승률% | 거래당평균% | Calmar | 전반부 총수익% | Δ전반부 | 후반부 총수익% | Δ후반부 | 청산 |")
    lines.append("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    lines.append("| **V7(E1) 기준선** | %.1f | - | %.2f | %.2f | - | %.1f | %.2f | %.2f | %.1f | - | %.1f | - | %s |" % (
        b["total_return_pct"], b["cagr_pct"], b["mdd_pct"], b["win_rate_pct"], b["mean_trade_pct"], b["calmar"],
        b1["total_return_pct"], b2["total_return_pct"], str(b["exits"]) + (" · split %d" % b["splits"] if b["splits"] else "")))
    for name in RULES:
        m = out["periods"]["full"]["rules"][name]
        m1 = out["periods"]["first_half"]["rules"][name]
        m2 = out["periods"]["second_half"]["rules"][name]
        lines.append("| %s | %.1f | %+.1f | %.2f | %.2f | %+.2f | %.1f | %.2f | %.2f | %.1f | %+.1f | %.1f | %+.1f | %s |" % (
            name, m["total_return_pct"], m["total_return_pct"] - b["total_return_pct"], m["cagr_pct"], m["mdd_pct"],
            (m["calmar"] or 0) - (b["calmar"] or 0), m["win_rate_pct"], m["mean_trade_pct"], m["calmar"] or 0,
            m1["total_return_pct"], m1["total_return_pct"] - b1["total_return_pct"],
            m2["total_return_pct"], m2["total_return_pct"] - b2["total_return_pct"], str(m["exits"]) + (" · split %d" % m["splits"] if m["splits"] else "")))
    lines.append("\n## 민감도 (임계값·재진입 규칙)\n")
    lines.append("| 계열 | 변형 | 전체 총수익% | Δ전체 | Calmar | MDD% | 전반부% | Δ전반부 | 후반부% | Δ후반부 |")
    lines.append("|---|---|---|---|---|---|---|---|---|---|")
    for s in out["sensitivity"]:
        lines.append("| %s | %s | %.1f | %+.1f | %.2f | %.2f | %.1f | %+.1f | %.1f | %+.1f |" % (
            s["family"], s["label"], s["full"], s["full_d"], s["calmar"], s["mdd"], s["h1"], s["h1_d"], s["h2"], s["h2_d"]))
    lines.append("\n## 거래별 기여(log) 및 최고 기여 거래 제외 강건성 (전체 구간)\n")
    lines.append("| 규칙 | 바뀐 거래 | 개선/악화 | log 합 | 배수 | 최고1건 제외 | 최고2건 제외 | 상위 기여 | 하위 기여 |")
    lines.append("|---|---|---|---|---|---|---|---|---|")
    for name, rb in out["robustness"].items():
        if rb["changed"] == 0:
            lines.append("| %s | 0 | - | - | - | - | - | - | - |" % name)
            continue
        lines.append("| %s | %d | %d/%d | %+.3f | %.3f | %s | %s | %s | %s |" % (
            name, rb["changed"], rb["n_better"], rb["n_worse"], rb["sum_log"], rb["ratio"],
            rb.get("ex_best_ratio"), rb.get("ex_top2_ratio"), rb["top"], rb["bottom"]))
    (OUT / "exit_backtest_table.md").write_text("\n".join(lines) + "\n")

    # console
    print("baseline full %.1f%% calmar %.2f mdd %.2f | h1 %.1f | h2 %.1f" % (
        b["total_return_pct"], b["calmar"], b["mdd_pct"], b1["total_return_pct"], b2["total_return_pct"]))
    print("%-32s %9s %8s %6s %6s %6s | %8s %8s | %7s %7s" % ("rule", "full%", "dFull", "CAGR", "MDD", "Calm", "h1%", "dh1", "h2%", "dh2"))
    for name in RULES:
        m = out["periods"]["full"]["rules"][name]; m1 = out["periods"]["first_half"]["rules"][name]; m2 = out["periods"]["second_half"]["rules"][name]
        print("%-32s %9.1f %+8.1f %6.2f %6.2f %6.2f | %8.1f %+8.1f | %7.1f %+7.1f" % (
            name, m["total_return_pct"], m["total_return_pct"] - b["total_return_pct"], m["cagr_pct"], m["mdd_pct"],
            m["calmar"], m1["total_return_pct"], m1["total_return_pct"] - b1["total_return_pct"],
            m2["total_return_pct"], m2["total_return_pct"] - b2["total_return_pct"]))


if __name__ == "__main__":
    main()
