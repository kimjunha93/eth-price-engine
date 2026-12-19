#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Part 3 — V7과 외부 데이터 전략 6종 최종 동일 조건 비교.

6종 (모두 같은 Book A 통합계좌 엔진·같은 비용·같은 시차 규칙, 편도 9bp):
  1) V7 Original            — Book A 기본 (10% 고정 슬롯, order 배분)
  2) V7 Risk Control        — research/v7-deep-audit T16 'BTC200 하프 + vol60' 정의 그대로,
                              Book A 통합계좌에 daily_mult 로 적용(신호봉 시점 확정값만)
  3) V7 + ETF               — ETH 현물 ETF 25일 누적 순유입 > 0 글로벌 게이트
                              (REPORT.md 동결 규칙: 진입 허용 + 보유 중 ≤0이면 다음 시가 청산, lag 2일)
  4) V7 + FNG               — FNG > 15 신규 진입 게이트 (REPORT_STABLE_FNG.md 동결 규칙, lag 1일)
  5) V7 + ETF + FNG         — 둘 다 통과 시 진입 (ETF hold 게이트 동일)
  6) V7 Risk Control + ETF  — 2) + 3)

비교 창: 공통 ETF+FNG 가용 2024-09-01~2026-12-18 / OOS 2025-01-01~2026-12-18
        (ETF 미사용 3종은 추가로 2022-03-11~ 공통구간, 2018-02-02~ FNG 전 구간 병기)
점검: 누적·CAGR·MDD·Sharpe·승률·손익비·가동률(노출 보정 수익), 상위 3%·상위 5건 제거,
      15/25bp 비용 스트레스, 짝지은 블록 부트스트랩 + Bonferroni/BH-FDR.

산출: out/part3_results.json, out/part3_tables.md, out/ledgers/part3_*.csv
"""
import os
import sys
import math
from collections import defaultdict

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C

STRATS = ["V7 Original", "V7 Risk Control", "V7 + ETF", "V7 + FNG", "V7 + ETF + FNG", "V7 Risk Control + ETF"]
MAIN_WINDOWS = {"common_etf": C.ETF_FNG_START, "oos": C.OOS_START}
ALL_WINDOWS = {"common_etf": C.ETF_FNG_START, "oos": C.OOS_START, "common10": C.COMMON10_START,
               "fng_full": C.FNG_FULL_START, "full": None}
WIN_LABEL = {"common_etf": "ETF+FNG 공통 2024-09-01~", "oos": "OOS 2025-01-01~",
             "common10": "공통 2022-03-11~", "fng_full": "FNG 전 구간 2018-02-02~", "full": "전 역사 2013-12-27~"}


def and_dict(a, b):
    return {s: (a[s] & b[s]) for s in a}


def make_specs(bars, gates25, gates30, mult_rc):
    etf25 = C.to_symbol_array(bars, gates25["etf_pass"])
    etf30 = C.to_symbol_array(bars, gates30["etf_pass"])
    fng = C.to_symbol_array(bars, gates25["fng_pass"])
    both = and_dict(etf25, fng)
    specs = {
        "V7 Original": dict(),
        "V7 Risk Control": dict(mult_sig=mult_rc, daily_mult=True),
        "V7 + ETF": dict(entry_ok=etf25, hold_ok=etf25),
        "V7 + FNG": dict(entry_ok=fng),
        "V7 + ETF + FNG": dict(entry_ok=both, hold_ok=etf25),
        "V7 Risk Control + ETF": dict(mult_sig=mult_rc, daily_mult=True, entry_ok=etf25, hold_ok=etf25),
    }
    sens = {
        "V7 + ETF(25d, entry만)": dict(entry_ok=etf25),
        "V7 + ETF(30d, exit)": dict(entry_ok=etf30, hold_ok=etf30),
        "V7 + ETF(30d, entry만)": dict(entry_ok=etf30),
        "V7 Risk Control(진입 시 배수만)": dict(mult_sig=mult_rc, daily_mult=False),
        "V7 + ETF(30d,exit) + FNG": dict(entry_ok=and_dict(etf30, fng), hold_ok=etf30),
        "V7 + ETF(25d,entry만) + FNG": dict(entry_ok=both),
        "V7 RC + ETF(25d, entry만)": dict(mult_sig=mult_rc, daily_mult=True, entry_ok=etf25),
        "V7 RC + ETF(30d, exit)": dict(mult_sig=mult_rc, daily_mult=True, entry_ok=etf30, hold_ok=etf30),
    }
    return specs, sens


def run_spec(bars, sig, spec, slip=C.SLIP, fee=C.FEE, blocked_spans=None):
    kw = dict(spec)
    return C.simulate_book_a(bars, sig, fee=fee, slip=slip, blocked_spans=blocked_spans, **kw)


def window_metrics(res, start):
    return C.slice_metrics(res["dates"], res["eq"], res["inv"], res["trades"], start, expo=res["expo"])


def block_top_trades(res, window_start, window_end=C.END):
    """창 안에서 청산된 거래 중 수익률 상위 k를 차단할 스팬 목록 만들기."""
    tr = [t for t in res["trades"] if window_start <= t["exit"] <= window_end]
    tr_sorted = sorted(tr, key=lambda t: -t["ret"])
    n = len(tr_sorted)
    out = {}
    for tag, k in (("top5", min(5, n)), ("top3pct", int(round(0.03 * n)))):
        picks = tr_sorted[:k]
        spans = defaultdict(list)
        for t in picks:
            j0 = max(0, int(t["entry_own_i"]) - 1)
            j1 = max(j0, int(t["exit_own_i"]) - 1)
            spans[t["symbol"]].append((j0, j1))
        out[tag] = {"k": k, "n_window_trades": n, "picks": picks,
                    "avg_ret_picked": float(np.mean([t["ret"] for t in picks])) if picks else None,
                    "spans": dict(spans)}
    return out


def daily_returns_full(eq):
    r = np.zeros(len(eq))
    r[1:] = eq[1:] / eq[:-1] - 1.0
    return r


def main():
    bars = C.load_bars()
    sig = C.prepare_v7_signals(bars)
    mult_rc = C.risk_control_mult(bars)
    g25 = C.build_external_gates(bars, etf_n=25, etf_lag=2, fng_lag=1, fng_thr=15.0)
    g30 = C.build_external_gates(bars, etf_n=30, etf_lag=2, fng_lag=1, fng_thr=15.0)
    dates = bars["dates"]
    i_end = dates.index(C.END)
    idx = {d: i for i, d in enumerate(dates)}

    print("gates: etf25 avail", C.first_date(g25["etf_avail"], dates), "etf30 avail",
          C.first_date(g30["etf_avail"], dates), "fng avail", C.first_date(g25["fng_avail"], dates))
    # ETF/FNG 게이트가 실제로 차단한 날 비중 (가용 구간)
    for w, st in MAIN_WINDOWS.items():
        i0 = idx[st]
        print(f"  [{w}] days {i_end-i0+1}: etf block {(~g25['etf_pass'][i0:i_end+1]).mean()*100:.1f}% fng block {(~g25['fng_pass'][i0:i_end+1]).mean()*100:.1f}%")

    specs, sens = make_specs(bars, g25, g30, mult_rc)

    out = {"meta": {"fee_bp": 4, "slippage_bp": 5, "one_way_bp": 9,
                    "etf_rule": "ETH 현물 ETF 25일 누적 순유입 > 0 (글로벌, Farside, lag 2일, 진입+보유 게이트/exit 모드)",
                    "fng_rule": "FNG > 15 신규 진입 게이트 (Alternative.me, lag 1일, entry)",
                    "rc_rule": "T16 BTC200 하프 + vol60: ×0.5 if BTC≤SMA200(신호봉) ; ×min(1, 0.60/vol20(신호봉까지 20개 일간수익률 연변동성))",
                    "windows": {k: (v or C.FULL_START) for k, v in ALL_WINDOWS.items()},
                    "end": C.END}}

    # ====================================================== 1) 기본 6종 (9bp)
    res = {}
    for name in STRATS:
        res[name] = run_spec(bars, sig, specs[name])
    out["main"] = {}
    for w, st in ALL_WINDOWS.items():
        out["main"][w] = {}
        for name in STRATS:
            m = window_metrics(res[name], st)
            mm = C.fmt_metrics(m)
            mm["avg_holding_count"] = None
            out["main"][w][name] = mm
    # 기준선 대비 델타 (주 창)
    out["deltas"] = {}
    for w in MAIN_WINDOWS:
        b = out["main"][w]["V7 Original"]
        out["deltas"][w] = {}
        for name in STRATS[1:]:
            x = out["main"][w][name]
            out["deltas"][w][name] = {
                "d_cagr_pp": round(x["cagr_pct"] - b["cagr_pct"], 2),
                "d_mdd_pp": round(x["mdd_pct"] - b["mdd_pct"], 2),
                "d_sharpe": round(x["sharpe"] - b["sharpe"], 3),
                "d_util_pp": round(x["avg_utilization_pct"] - b["avg_utilization_pct"], 2),
                "d_trades": x["n_trades"] - b["n_trades"],
            }
    print("\n=== 기본 6종 (9bp) — 주 창 ===")
    for w in MAIN_WINDOWS:
        print(f"[{w}]")
        for name in STRATS:
            x = out["main"][w][name]
            print(f"  {name:24s} tot {x['total_return_pct']:9.2f}% CAGR {x['cagr_pct']:7.2f}% MDD {x['mdd_pct']:7.2f}% Sharpe {x['sharpe']:6.3f} n {x['n_trades']:4d} win {x['win_rate_pct']:5.2f}% payoff {x['payoff']:5.2f} util {x['avg_utilization_pct']:5.2f}% ret/util {x['ret_per_util_simple_pct']:6.2f}%")
    print("\n=== ETF 미사용 3종 — 추가 창 ===")
    for w in ("common10", "fng_full", "full"):
        for name in ("V7 Original", "V7 Risk Control", "V7 + FNG"):
            x = out["main"][w][name]
            print(f"  [{w:8s}] {name:24s} CAGR {x['cagr_pct']:7.2f}% MDD {x['mdd_pct']:7.2f}% Sharpe {x['sharpe']:6.3f} util {x['avg_utilization_pct']:5.2f}%")

    # ====================================================== 2) 비용 스트레스
    print("\n=== 비용 스트레스 15/25bp ===")
    out["stress"] = {}
    for lvl, slip in (("15bp", 0.0011), ("25bp", 0.0021)):
        out["stress"][lvl] = {}
        for name in STRATS:
            r = run_spec(bars, sig, specs[name], slip=slip)
            rec = {}
            for w in MAIN_WINDOWS:
                mm = C.fmt_metrics(window_metrics(r, MAIN_WINDOWS[w]))
                rec[w] = mm
            # ETF 미사용 3종 추가 창
            for w in ("common10", "fng_full"):
                rec[w] = C.fmt_metrics(window_metrics(r, ALL_WINDOWS[w]))
            out["stress"][lvl][name] = rec
        print(f"  [{lvl}] " + " ; ".join(f"{n}: common_etf {out['stress'][lvl][n]['common_etf']['cagr_pct']:.2f}% / oos {out['stress'][lvl][n]['oos']['cagr_pct']:.2f}%" for n in STRATS))

    # ====================================================== 3) 상위 3%·상위 5건 거래 제거
    print("\n=== 상위 거래 제거 (주 창별) ===")
    out["outliers"] = {}
    for w in MAIN_WINDOWS:
        out["outliers"][w] = {}
        st = MAIN_WINDOWS[w]
        for name in STRATS:
            r0 = res[name]
            base_m = out["main"][w][name]
            bt = block_top_trades(r0, st)
            rec = {"base_n_trades": bt["top5"]["n_window_trades"], "base": base_m, "removed": {}}
            for tag in ("top5", "top3pct"):
                spans = bt[tag]["spans"]
                rr = run_spec(bars, sig, specs[name], blocked_spans=spans)
                mm = C.fmt_metrics(window_metrics(rr, st))
                mm["k_removed"] = bt[tag]["k"]
                mm["picked_avg_ret_pct"] = round(bt[tag]["avg_ret_picked"] * 100, 2) if bt[tag]["avg_ret_picked"] is not None else None
                mm["delta_cagr_pp"] = round(mm["cagr_pct"] - base_m["cagr_pct"], 2)
                rec["removed"][tag] = mm
            out["outliers"][w][name] = rec
        print(f"[{w}]")
        for name in STRATS:
            x = out["outliers"][w][name]
            print(f"  {name:24s} base CAGR {x['base']['cagr_pct']:7.2f}% | top5 제거 {x['removed']['top5']['cagr_pct']:7.2f}% ({x['removed']['top5']['delta_cagr_pp']:+.2f}) | top3%({x['removed']['top3pct']['k_removed']}건) 제거 {x['removed']['top3pct']['cagr_pct']:7.2f}% ({x['removed']['top3pct']['delta_cagr_pp']:+.2f})")

    # ====================================================== 4) 민감도(ETF 창·모드 등)
    out["sensitivity"] = {}
    for name, sp in sens.items():
        r = run_spec(bars, sig, sp)
        rec = {}
        for w in ("common_etf", "oos", "common10"):
            rec[w] = C.fmt_metrics(window_metrics(r, ALL_WINDOWS[w]))
        out["sensitivity"][name] = rec
    print("\n=== 민감도 변형 ===")
    for name, rec in out["sensitivity"].items():
        print(f"  {name:32s} common_etf {rec['common_etf']['cagr_pct']:7.2f}% / oos {rec['oos']['cagr_pct']:7.2f}% (MDD {rec['oos']['mdd_pct']:6.2f}%) / common10 {rec['common10']['cagr_pct']:6.2f}%")

    # ====================================================== 5) 부트스트랩 + 다중검정
    print("\n=== 짝지은 블록 부트스트랩 & 다중검정 ===")
    r_base = daily_returns_full(res["V7 Original"]["eq"])
    out["bootstrap"] = {}
    pvals_cagr = []
    pvals_sh = []
    for w in MAIN_WINDOWS:
        st = MAIN_WINDOWS[w]
        i0 = idx[st]
        days = out["main"][w]["V7 Original"]["days"]
        out["bootstrap"][w] = {}
        for name in STRATS[1:]:
            ra = daily_returns_full(res[name]["eq"])
            bs = C.block_bootstrap_diff(ra, r_base, i0, i_end, block=20, B=2000, seed=20261219, days=days)
            bs = {k: (round(v, 6) if isinstance(v, float) else ([round(x, 6) for x in v] if isinstance(v, list) else v)) for k, v in bs.items()}
            out["bootstrap"][w][name] = bs
            pvals_cagr.append((name, w, bs["p1_cagr"], bs["p2_cagr"]))
            pvals_sh.append((name, w, bs["p1_sharpe"], bs["p2_sharpe"]))
            print(f"  [{w}] {name:24s} ΔCAGR {bs['obs_delta_cagr']*100:+6.2f}%p CI[{bs['delta_cagr_ci95'][0]*100:+.2f},{bs['delta_cagr_ci95'][1]*100:+.2f}] p1 {bs['p1_cagr']:.4f} p2 {bs['p2_cagr']:.4f} | ΔSharpe {bs['obs_delta_sharpe']:+.3f} p1 {bs['p1_sharpe']:.4f}")

    # 다중검정 — 검정 가족 정의
    def mt_report(plist, label):
        m = len(plist)
        p = np.array([x[2] for x in plist], dtype=float)
        rej_bh, kmax = C.bh_fdr(p, alpha=0.05)
        thr_bonf = 0.05 / m
        rows = []
        for i, (name, w, p1, p2) in enumerate(plist):
            rows.append({"strategy": name, "window": w, "p1": round(float(p1), 6),
                         "bonferroni_pass": bool(p1 <= thr_bonf), "bh_fdr_pass": bool(rej_bh[i]),
                         "bh_threshold": round(0.05 * (int(np.sum(p <= p1)) + 0) / m, 6)})
        return {"family": label, "m": m, "bonferroni_alpha": thr_bonf, "bh_kmax": kmax, "rows": rows}

    mt_cagr = mt_report(pvals_cagr, "final: 5 alternatives × 2 windows, ΔCAGR one-sided (p1)")
    mt_sh = mt_report(pvals_sh, "final: 5 alternatives × 2 windows, ΔSharpe one-sided (p1)")
    out["multiple_testing"] = {
        "family_cagr": mt_cagr, "family_sharpe": mt_sh,
        "combined_20": mt_report(pvals_cagr + pvals_sh, "final: 20 tests (ΔCAGR + ΔSharpe × 5 alts × 2 windows)"),
        "broader_search_context": {
            "note": "선행 연구에서 시험한 누적 변형 수(중복 포함): 거시 114 + ETF 160 + 파생 700 + 확장격자 496 + 스테이블/FNG 160 = 1,630. 이 가족 기준 Bonferroni 문턱 ≈ 0.05/1630 = 3.1e-5. 이번 최종 비교(5 alts×2창=10)를 더해도 ≈ 3.0e-5.",
            "m_broad": 1630, "bonferroni_alpha_broad": 0.05 / 1630,
        },
    }
    print("  다중검정(ΔCAGR, m=10): Bonferroni α =", round(mt_cagr["bonferroni_alpha"], 5), "BH k_max =", mt_cagr["bh_kmax"])
    for r in mt_cagr["rows"]:
        print("    ", r["strategy"], r["window"], "p1", r["p1"], "bonf", r["bonferroni_pass"], "BH", r["bh_fdr_pass"])
    print("  다중검정(ΔSharpe, m=10): Bonferroni α =", round(mt_sh["bonferroni_alpha"], 5), "BH k_max =", mt_sh["bh_kmax"])
    print("  결합 20검정 BH k_max =", out["multiple_testing"]["combined_20"]["bh_kmax"])

    # ====================================================== 6) 연도별 수익률(주 창 관심)
    out["yearly"] = {}
    for name in STRATS:
        eq = res[name]["eq"]
        rec = {}
        for yr in range(2022, 2027):
            st = f"{yr}-01-01"
            en = f"{yr}-12-31" if yr < 2026 else C.END
            if st not in idx:
                continue
            i0 = idx[st]; i1 = min(idx[en], len(eq) - 1)
            e0 = eq[i0 - 1]
            rec[str(yr)] = round((eq[i1] / e0 - 1) * 100, 2)
        out["yearly"][name] = rec

    # ====================================================== 7) 원장·자산곡선 CSV
    os.makedirs(C.LEDGER_DIR, exist_ok=True)
    for name in STRATS:
        r = res[name]
        fn_t = os.path.join(C.LEDGER_DIR, f"part3_trades_{slug(name)}.csv")
        cols = ["symbol", "entry", "exit", "entry_own_i", "exit_own_i", "cost", "proceeds", "ret", "reason", "n_adjust"]
        with open(fn_t, "w", encoding="utf-8") as f:
            f.write(",".join(cols) + "\n")
            for t in r["trades"]:
                f.write(",".join(str(t.get(c, "")) for c in cols) + "\n")
        fn_e = os.path.join(C.LEDGER_DIR, f"part3_equity_{slug(name)}.csv")
        with open(fn_e, "w", encoding="utf-8") as f:
            f.write("date,equity,equity_norm,expo,npos\n")
            for g, d in enumerate(r["dates"]):
                f.write(f"{d},{r['eq'][g]:.2f},{r['eq'][g]/C.START_EQUITY:.8f},{r['expo'][g]:.6f},{r['npos'][g]}\n")
    # 6종 요약 자산곡선 한 파일(정규화)도 저장
    with open(os.path.join(C.LEDGER_DIR, "part3_equity_all6_normalized.csv"), "w", encoding="utf-8") as f:
        f.write("date," + ",".join(slug(n) for n in STRATS) + "\n")
        for g, d in enumerate(dates):
            f.write(d + "," + ",".join(f"{res[n]['eq'][g]/C.START_EQUITY:.8f}" for n in STRATS) + "\n")

    write_tables(out)
    C.save_json(out, os.path.join(C.OUT_DIR, "part3_results.json"))
    print("\nsaved out/part3_results.json, out/part3_tables.md")
    return out


def slug(name):
    return (name.replace(" ", "_").replace("+", "plus").replace("(", "").replace(")", "")
            .replace("((", "").replace("등", "").replace("+", "plus"))


def write_tables(out):
    L = []
    L.append("# Part 3 — V7 + 외부 데이터 전략 6종 최종 동일 조건 비교 (표)\n")
    L.append("비용: 편도 9bp(수수료 4bp + 슬리피지 5bp), Book A 통합계좌(10% 고정 슬롯, order 배분).\n")
    L.append("- ETF 동결 규칙: ETH 현물 ETF 25일 누적 순유입 > 0 (글로벌 게이트, lag 2일, 진입 허용 + 보유 중 ≤ 0이면 다음 시가 청산)")
    L.append("- FNG 동결 규칙: FNG > 15 신규 진입 게이트 (lag 1일)")
    L.append("- Risk Control: T16 'BTC200 하프 + vol60' — ×0.5 if BTC 종가 ≤ SMA200(신호봉) ; ×min(1, 0.60/vol20(신호봉까지 20개 일간수익률)) (신호봉 확정값만, Book A 통합계좌 daily_mult)\n")

    for w in ("common_etf", "oos"):
        L.append(f"## T3-1. {WIN_LABEL[w]} — 6종 비교 (편도 9bp)\n")
        L.append("| 전략 | 누적 | CAGR | MDD | Sharpe | 거래 | 승률 | 손익비 | 가동률 | 노출보정 수익(단순연율) | CAGR/가동률 | ΔCAGR vs V7 |")
        L.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
        for name in STRATS:
            x = out["main"][w][name]
            d = out["deltas"][w].get(name, {})
            L.append(f"| {name} | {x['total_return_pct']:.2f}% | {x['cagr_pct']:.2f}% | {x['mdd_pct']:.2f}% | {x['sharpe']:.3f} | {x['n_trades']} | {x['win_rate_pct']:.2f}% | {x['payoff']:.2f} | {x['avg_utilization_pct']:.2f}% | {x['ret_per_util_simple_pct']:.2f}% | {x['cagr_per_util']:.2f}% | {d.get('d_cagr_pp', 0):+.2f}%p |")
        L.append("")
    L.append("## T3-2. ETF 미사용 3종 — 추가 창\n")
    L.append("| 구간 | 전략 | 누적 | CAGR | MDD | Sharpe | 거래 | 승률 | 손익비 | 가동률 | 노출보정 수익 |")
    L.append("|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for w in ("common10", "fng_full", "full"):
        for name in ("V7 Original", "V7 Risk Control", "V7 + FNG"):
            x = out["main"][w][name]
            L.append(f"| {WIN_LABEL[w]} | {name} | {x['total_return_pct']:.2f}% | {x['cagr_pct']:.2f}% | {x['mdd_pct']:.2f}% | {x['sharpe']:.3f} | {x['n_trades']} | {x['win_rate_pct']:.2f}% | {x['payoff']:.2f} | {x['avg_utilization_pct']:.2f}% | {x['ret_per_util_simple_pct']:.2f}% |")
    L.append("\n## T3-3. 비용 스트레스 (편도 15bp · 25bp)\n")
    L.append("| 비용 | 전략 | 공통(2024-09~) CAGR | MDD | Sharpe | OOS CAGR | OOS MDD | OOS Sharpe |")
    L.append("|---|---|---:|---:|---:|---:|---:|---:|")
    for lvl in ("15bp", "25bp"):
        for name in STRATS:
            c = out["stress"][lvl][name]["common_etf"]; o = out["stress"][lvl][name]["oos"]
            L.append(f"| {lvl} | {name} | {c['cagr_pct']:.2f}% | {c['mdd_pct']:.2f}% | {c['sharpe']:.3f} | {o['cagr_pct']:.2f}% | {o['mdd_pct']:.2f}% | {o['sharpe']:.3f} |")
        for name in ("V7 Original", "V7 Risk Control", "V7 + FNG"):
            c = out["stress"][lvl][name]["common10"]; f = out["stress"][lvl][name]["fng_full"]
            L.append(f"| {lvl} | {name} | (공통10 {c['cagr_pct']:.2f}% / FNG전구간 {f['cagr_pct']:.2f}%) | | | | | |")
    L.append("\n## T3-4. 상위 3% · 상위 5건 거래 제거 (진입 차단 후 재계산)\n")
    for w in ("common_etf", "oos"):
        L.append(f"### {WIN_LABEL[w]}\n")
        L.append("| 전략 | 기준 거래 | 기준 CAGR | 상위 5건 제거 CAGR (Δ) | 상위 3% 제거 건수 | 상위 3% 제거 CAGR (Δ) |")
        L.append("|---|---:|---:|---:|---:|---:|")
        for name in STRATS:
            x = out["outliers"][w][name]
            a = x["removed"]["top5"]; b = x["removed"]["top3pct"]
            L.append(f"| {name} | {x['base_n_trades']} | {x['base']['cagr_pct']:.2f}% | {a['cagr_pct']:.2f}% ({a['delta_cagr_pp']:+.2f}%p) | {b['k_removed']} | {b['cagr_pct']:.2f}% ({b['delta_cagr_pp']:+.2f}%p) |")
        L.append("")
    L.append("## T3-5. 짝지은 이동블록 부트스트랩 (블록 20일, B=2,000, seed 20261219) — 대안 vs V7 Original\n")
    L.append("| 구간 | 대안 | ΔCAGR 관측 | ΔCAGR 95% CI | p1(ΔCAGR≤0) | p2 | ΔSharpe 관측 | ΔSharpe 95% CI | p1(Sharpe≤0) |")
    L.append("|---|---|---:|---|---:|---:|---:|---|---:|")
    for w in ("common_etf", "oos"):
        for name in STRATS[1:]:
            b = out["bootstrap"][w][name]
            L.append(f"| {WIN_LABEL[w]} | {name} | {b['obs_delta_cagr']*100:+.2f}%p | [{b['delta_cagr_ci95'][0]*100:+.2f}, {b['delta_cagr_ci95'][1]*100:+.2f}] | {b['p1_cagr']:.4f} | {b['p2_cagr']:.4f} | {b['obs_delta_sharpe']:+.3f} | [{b['delta_sharpe_ci95'][0]:+.3f}, {b['delta_sharpe_ci95'][1]:+.3f}] | {b['p1_sharpe']:.4f} |")
    L.append("\n## T3-6. 다중검정 (Bonferroni · BH-FDR)\n")
    mt = out["multiple_testing"]["family_cagr"]
    L.append(f"가족: {mt['family']} — m = {mt['m']}, Bonferroni α = {mt['bonferroni_alpha']:.4f}, BH-FDR 5% 기각 수 k = {mt['bh_kmax']}\n")
    L.append("| 대안 | 구간 | p1 (ΔCAGR) | Bonferroni 통과 | BH-FDR 통과 |")
    L.append("|---|---|---:|---|---|")
    for r in mt["rows"]:
        L.append(f"| {r['strategy']} | {r['window']} | {r['p1']:.4f} | {'✓' if r['bonferroni_pass'] else '✗'} | {'✓' if r['bh_fdr_pass'] else '✗'} |")
    mt2 = out["multiple_testing"]["family_sharpe"]
    L.append(f"\nΔSharpe 가족: m = {mt2['m']}, Bonferroni α = {mt2['bonferroni_alpha']:.4f}, BH-FDR k = {mt2['bh_kmax']}\n")
    L.append("| 대안 | 구간 | p1 (ΔSharpe) | Bonferroni 통과 | BH-FDR 통과 |")
    L.append("|---|---|---:|---|---|")
    for r in mt2["rows"]:
        L.append(f"| {r['strategy']} | {r['window']} | {r['p1']:.4f} | {'✓' if r['bonferroni_pass'] else '✗'} | {'✓' if r['bh_fdr_pass'] else '✗'} |")
    mt20 = out["multiple_testing"]["combined_20"]
    L.append(f"\n결합 20검정(ΔCAGR+ΔSharpe × 5대안 × 2구간): m = {mt20['m']}, Bonferroni α = {mt20['bonferroni_alpha']:.4f}, BH-FDR k = {mt20['bh_kmax']}")
    bctx = out["multiple_testing"]["broader_search_context"]
    L.append(f"\n> 참고(넓은 가족): {bctx['note']}")
    L.append("\n## T3-7. 민감도 — ETF 창(25/30일)·모드(entry/exit)·RC 적용 방식\n")
    L.append("| 변형 | 공통(2024-09~) CAGR | MDD | Sharpe | OOS CAGR | OOS MDD | OOS Sharpe |")
    L.append("|---|---:|---:|---:|---:|---:|---:|")
    for name, rec in out["sensitivity"].items():
        c = rec["common_etf"]; o = rec["oos"]
        L.append(f"| {name} | {c['cagr_pct']:.2f}% | {c['mdd_pct']:.2f}% | {c['sharpe']:.3f} | {o['cagr_pct']:.2f}% | {o['mdd_pct']:.2f}% | {o['sharpe']:.3f} |")
    L.append("\n## T3-8. 연도별 수익률 (전 역사 연속 곡선 기준, %)\n")
    L.append("| 전략 | 2022 | 2023 | 2024 | 2025 | 2026(12-18) |")
    L.append("|---|---:|---:|---:|---:|---:|")
    for name in STRATS:
        y = out["yearly"][name]
        L.append("| " + name + " | " + " | ".join(f"{y.get(k, float('nan')):.2f}" for k in ("2022", "2023", "2024", "2025", "2026")) + " |")
    with open(os.path.join(C.OUT_DIR, "part3_tables.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")


if __name__ == "__main__":
    main()
