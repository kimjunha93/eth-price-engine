#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""기준선 재현 검증 — 선행 연구 수치와 대조.

기대값(선행 보고서):
  V7 Book A 통합계좌(10% 고정, order 배분, 편도 9bp):
    full     2013-12-27~ CAGR 66.13% / MDD −33.97% / Sharpe 1.648 / 거래 1,333 / 승률 28.4% / 손익비 8.71
    common10 2022-03-11~ CAGR 41.17% / MDD −33.97% / Sharpe 1.256 / 거래 817 / 승률 27.1% / 손익비 5.99
    OOS      2025-01-01~ CAGR −3.95% / MDD −33.97% / Sharpe −0.033 / 거래 338 / 승률 25.7% / 손익비 2.78
  V7 + ETF(ETH flow25>0 global exit) : common10 49.89 / OOS 9.99 / OOS MDD −20.28
  V7 + ETF(ETH flow30>0 global exit) : OOS 11.93
  V7 + FNG(FNG>15 entry, lag1)       : fng_full 68.39 / common10 45.28 / OOS +2.14 / OOS MDD −25.6
  T16 리스크 컨트롤(독립 슬리브, daily weight): base 37.45 / half+vol60 30.05 / −24.4 / 1.33 (common10)
"""
import os
import sys
import math

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C


def main():
    bars = C.load_bars()
    sig = C.prepare_v7_signals(bars)
    base = C.simulate_book_a(bars, sig)
    print("== V7 Book A 기준선 재현 ==")
    ok = True
    for lab, st, exp in (("full", None, (66.13, -33.97, 1.648, 1333)),
                         ("common10", C.COMMON10_START, (41.17, -33.97, 1.256, 817)),
                         ("oos", C.OOS_START, (-3.95, -33.97, -0.033, 338))):
        m = C.slice_metrics(base["dates"], base["eq"], base["inv"], base["trades"], st, expo=base["expo"])
        got = (round(m["cagr"] * 100, 2), round(m["mdd"] * 100, 2), round(m["sharpe"], 3), m["n_trades"])
        flag = "OK" if (abs(got[0] - exp[0]) <= 0.05 and abs(got[1] - exp[1]) <= 0.05 and abs(got[2] - exp[2]) <= 0.01 and got[3] == exp[3]) else "MISMATCH"
        if flag != "OK":
            ok = False
        print(f"  {lab:9s} got {got} expected {exp}  [{flag}]  win {m['win_rate']*100:.2f}% payoff {m['payoff']:.2f} util {m['avg_utilization']*100:.2f}%")

    # ---- 외부 게이트
    g25 = C.build_external_gates(bars, etf_n=25, etf_lag=2, fng_lag=1, fng_thr=15.0)
    print("\n== 시차/가용 확인 ==")
    print("  ETF n=25 avail first:", C.first_date(g25["etf_avail"], bars["dates"]),
          " FNG avail first:", C.first_date(g25["fng_avail"], bars["dates"]))
    g30 = C.build_external_gates(bars, etf_n=30, etf_lag=2, fng_lag=1, fng_thr=15.0)
    print("  ETF n=30 avail first:", C.first_date(g30["etf_avail"], bars["dates"]))

    def sym(a):
        return C.to_symbol_array(bars, a)

    def run(entry=None, hold=None, mult=None, daily=False, fee=C.FEE, slip=C.SLIP):
        return C.simulate_book_a(bars, sig, entry_ok=entry, hold_ok=hold, mult_sig=mult,
                                 daily_mult=daily, fee=fee, slip=slip)

    def show(r, st, label, exp_cagr=None):
        m = C.slice_metrics(r["dates"], r["eq"], r["inv"], r["trades"], st, expo=r["expo"])
        print(f"  {label:34s} CAGR {m['cagr']*100:7.2f}%  MDD {m['mdd']*100:6.2f}%  Sharpe {m['sharpe']:6.3f}  n {m['n_trades']:4d}"
              + ("" if exp_cagr is None else f"  (expected {exp_cagr})"))
        return m

    print("\n== V7 + ETF 게이트 ==")
    e25 = sym(g25["etf_pass"])
    r = run(entry=e25, hold=e25)
    m = show(r, C.OOS_START, "ETH flow25 exit  OOS", 9.99)
    m2 = show(r, C.COMMON10_START, "ETH flow25 exit  common10", 49.89)
    print("    OOS MDD", round(m["mdd"] * 100, 2), "(expected −20.28)")
    r = run(entry=e25)
    show(r, C.OOS_START, "ETH flow25 entry OOS", 7.97)
    r = run(entry=e25, hold=e25)
    r30 = run(entry=sym(g30["etf_pass"]), hold=sym(g30["etf_pass"]))
    show(r30, C.OOS_START, "ETH flow30 exit  OOS", 11.93)

    print("\n== V7 + FNG 게이트 ==")
    f = sym(g25["fng_pass"])
    rf = run(entry=f)
    show(rf, C.FNG_FULL_START, "FNG>15 entry fng_full", 68.39)
    show(rf, C.COMMON10_START, "FNG>15 entry common10", 45.28)
    m = show(rf, C.OOS_START, "FNG>15 entry OOS", 2.14)
    print("    OOS MDD", round(m["mdd"] * 100, 2), "(expected −25.6)")

    print("\n== T16 리스크 컨트롤(Book A 통합계좌 daily_mult 적응) ==")
    mult = C.risk_control_mult(bars)
    rrc = run(mult=mult, daily=True)
    show(rrc, C.COMMON10_START, "RC(BTC200하프+vol60) common10")
    show(rrc, C.OOS_START, "RC(BTC200하프+vol60) OOS")
    show(rrc, None, "RC(BTC200하프+vol60) full")

    print("\n== T16 원 정의 재현 (독립 슬리브 10%, daily weight) ==")
    # research/v7-deep-audit T16: BTC200 하프 + vol60, common10 2022-03-11~2026-12-18
    #   base 37.45 / −35.4 / 1.18 ; half+vol60 30.05 / −24.4 / 1.33 (10종목 독립 슬리브)
    res_t16 = t16_independent_sleeve(bars, mult)
    for lab, bmode, exp in (("base", False, (37.45, -35.4, 1.18)),
                            ("half+vol60", True, (30.05, -24.4, 1.33))):
        c_, m_, s_ = res_t16[lab]
        flag = "OK" if (abs(c_ - exp[0]) <= 0.1 and abs(m_ - exp[1]) <= 0.2 and abs(s_ - exp[2]) <= 0.02) else "MISMATCH"
        if flag != "OK":
            ok = False
        print(f"  {lab:11s} got ({c_:.2f}, {m_:.1f}, {s_:.3f}) expected {exp}  [{flag}]")
    print("\nALL OK" if ok else "\nSOME MISMATCH")


def t16_independent_sleeve(bars, mult):
    """T16 원 정의(독립 10% 슬리브, 신호봉별 daily weight) 재현 — 통합계좌와 별개의 검증용."""
    sig = C.prepare_v7_signals(bars)
    dates = bars["dates"]
    i0 = dates.index(C.COMMON10_START)
    out = {}
    for lab, use_mult in (("base", False), ("half+vol60", True)):
        eqs = []
        for s in C.SYMBOLS:
            b = bars["by_symbol"][s]
            i1 = b["date"].index(C.END)
            eqv = []
            cash, qty = 1.0, 0.0
            # per-symbol window indices
            ks = [k for k in range(len(b["date"])) if C.COMMON10_START <= b["date"][k] <= C.END]
            for k in ks:
                w = float(sig[s][k - 1]) if k >= 1 else 0.0
                if use_mult and w > 0:
                    w = w * float(mult[s][k - 1])
                px_open = b["open"][k]
                v_open = cash + qty * px_open
                tv = w * v_open
                delta = tv - qty * px_open
                if delta > 1e-12:
                    qty += delta / (px_open * C.buy_mult()); cash -= delta
                elif delta < -1e-12:
                    qs = min(qty, -delta / px_open)
                    cash += qs * px_open * C.sell_mult(); qty -= qs
                eqv.append(cash + qty * b["close"][k])
            eqs.append(np.asarray(eqv))
        e = np.mean(eqs, axis=0)
        curve = np.concatenate(([1.0], e))
        n_days = (C.dt.date.fromisoformat(C.END) - C.dt.date.fromisoformat(C.COMMON10_START)).days
        cagr = (e[-1] / 1.0) ** (C.YEAR_DAYS / n_days) - 1.0
        mdd = C.max_drawdown(curve)
        r = curve[1:] / curve[:-1] - 1.0
        sh = float(r.mean() / r.std(ddof=1) * math.sqrt(365.0))
        out[lab] = (cagr * 100, mdd * 100, sh)
    return out


if __name__ == "__main__":
    main()
