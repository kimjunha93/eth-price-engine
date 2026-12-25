"""누적 수익률 비교 차트: chart_box_vs_v7.png"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager

from common import START, Data

HERE = Path(__file__).resolve().parent
OUT = HERE / "results"
FONT = "/workspace/.fonts/NotoSansKR-Regular.otf"
fp = font_manager.FontProperties(fname=FONT)
plt.rcParams["axes.unicode_minus"] = False


def norm_eq(eq):
    return np.asarray(eq, float) / eq[START - 1]


def dd_of(eq):
    e = norm_eq(eq)
    return 1 - e / np.maximum.accumulate(e)


def main():
    D = Data()
    days = D.days[START:]
    curves = [
        ("V7(E1) 17시", "eq_v7.npy", "#111111", 2.2, "-"),
        ("Buy & Hold", "eq_buy_hold.npy", "#7f7f7f", 1.6, "-"),
        ("빗각 A: 저항 돌파+손절8% (CAGR 65.7% · MDD 53.4%)", "eq_tlA_support_w3_M8_stop8_buf0.npy", "#d62728", 1.8, "-"),
        ("빗각 B: 지지 터치+손절4% (CAGR 59.4% · MDD 42.5%)", "eq_tlB_line_break_w3_M6_stop4_buf10.npy", "#ff7f0e", 1.8, "-"),
        ("그리드 최고: 365일 박스 K10 (CAGR 20.1% · MDD 46.0%)", "eq_wide365_K10_breakout_stop3_lim4.npy", "#1f77b4", 1.8, "-"),
        ("역추세 최고: 돈치안60 하단 터치 손절3% (CAGR 14.9% · MDD 44.2%)", "eq_donch60_tol0_mid_stop3_touch.npy", "#2ca02c", 1.8, "-"),
        ("그리드 물타기형: 14일 박스 K10 손절없음 (CAGR −15.8% · MDD 93.9%)", "eq_roll14_K10_daily_nostop_lim4.npy", "#9467bd", 1.4, "--"),
    ]

    fig, axes = plt.subplots(2, 1, figsize=(15, 10.5), sharex=True, gridspec_kw={"height_ratios": [2.1, 1]})
    ax = axes[0]
    for label, fn, color, lw, ls in curves:
        eq = np.load(OUT / fn)
        e = norm_eq(eq)[START:]
        ax.plot(days, e, label=label, color=color, lw=lw, ls=ls)
    ax.set_yscale("log")
    ax.set_ylabel("누적 자본 (2017-09-10 = 1, 로그)", fontproperties=fp)
    ax.set_title("ETH 전 역사(2017-09-10 ~ 2026-12-23) 전략군별 누적 수익률 비교 — 17시 KST 일봉 · 편도 9bp(그리드 4bp)",
                 fontproperties=fp, fontsize=13)
    ax.grid(alpha=0.3, which="both")
    ax.legend(prop=fp, fontsize=9, loc="upper left", ncol=1, framealpha=0.9)
    # annotate final multiples
    for label, fn, color, lw, ls in curves:
        e = norm_eq(np.load(OUT / fn))[START:]
        ax.annotate(f"×{e[-1]:,.0f}" if e[-1] >= 10 else f"×{e[-1]:.2f}", xy=(days[-1], e[-1]),
                    xytext=(4, 0), textcoords="offset points", color=color, fontsize=8,
                    va="center", fontproperties=fp)

    ax2 = axes[1]
    for label, fn, color, lw, ls in curves:
        eq = np.load(OUT / fn)
        ax2.plot(days, dd_of(eq)[START:] * 100, color=color, lw=1.4, ls=ls)
    ax2.set_ylabel("고점 대비 낙폭 (%)", fontproperties=fp)
    ax2.set_ylim(0, 100)
    ax2.invert_yaxis()
    ax2.grid(alpha=0.3)
    ax2.set_title("드로다운 (일별 종가 평가)", fontproperties=fp, fontsize=11)
    ax2.tick_params(axis="x", labelsize=9)
    plt.tight_layout()
    p = HERE / "chart_box_vs_v7.png"
    plt.savefig(p, dpi=140)
    print("saved", p)


if __name__ == "__main__":
    main()
