"""Chart: chart_short_term.png (6 panels)."""
from __future__ import annotations

import json
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D

from common import RES, OUT

plt.rcParams["font.family"] = "DejaVu Sans"
plt.rcParams["axes.unicode_minus"] = False

a1 = pd.read_csv(RES / "axis1_variants.csv")
m2 = pd.read_csv(RES / "axis2_variants_mkt.csv")
ex = pd.read_csv(RES / "axis1_fdr_pass_excess.csv")
band = pd.read_csv(RES / "shortlist_in_band.csv")
val1 = pd.read_csv(RES / "shortlist_axis1_validation.csv")
val2 = pd.read_csv(RES / "shortlist_axis2_validation.csv")
phase = pd.read_csv(RES / "axis2_phase_robustness.csv")
bh = json.load(open(RES / "axis2_benchmarks.json"))

cv = pd.read_csv(RES / "axis2_curves.csv.gz", index_col=0, parse_dates=True)
eq1 = pd.read_csv(RES / "shortlist_axis1_equity.csv.gz", index_col=0, parse_dates=True)

fig, axes = plt.subplots(3, 2, figsize=(21, 18))
fig.subplots_adjust(hspace=0.30, wspace=0.20)

# ---------------------------------------------------------------- A: frequency vs EV
ax = axes[0, 0]
x1 = a1["days_per_trade_main"].clip(0.05, 500)
ax.scatter(x1, a1["EV_mkt"] * 100, s=4, alpha=0.12, color="gray", label="Axis1 (19,776)")
x2 = m2["period"].astype(float)
ax.scatter(x2, m2["EV"] * 100, s=16, alpha=0.55, color="royalblue", label="Axis2 rotation (288)")
ax.axhspan(-100, 100, color="none")
ax.axvspan(1.5, 4.0, color="orange", alpha=0.10)
ax.axhline(0, color="k", lw=0.8)
ax.set_xscale("log")
ax.set_title("A. Frequency (days/trade) vs fee-adjusted EV per trade (market 18bp RT)\n"
             "Axis2: EV per rebalance; orange band = 1.5~4 days", fontsize=11)
ax.set_xlabel("days per trade (log)"); ax.set_ylabel("EV per trade (%)")
ax.set_ylim(-3.5, 1.5)
# annotations
bi = a1.loc[a1["EV_mkt"].idxmax()]
ax.annotate(f"best EV all: {bi['trigger']}\n{bi['EV_mkt']*100:.2f}%/trade, {bi['n_trades']} trades",
            xy=(bi["days_per_trade_main"], bi["EV_mkt"] * 100), xytext=(30, 0.9),
            arrowprops=dict(arrowstyle="->", lw=0.8), fontsize=8)
inb = band[band["axis"] == 1].sort_values("EV_pct", ascending=False).iloc[0]
ax.annotate(f"best Axis1 in band: EV {inb['EV_pct']:.2f}%, CAGR {inb['cagr_2020_2026']*100:.0f}%\n(in band: 0/2068 with EV>0, 2~3d)",
            xy=(inb["days_per_trade"], inb["EV_pct"]), xytext=(5, -2.2),
            arrowprops=dict(arrowstyle="->", lw=0.8), fontsize=8)
ax.legend(loc="lower right", fontsize=8, markerscale=1.5)

# ---------------------------------------------------------------- B: frequency vs CAGR
ax = axes[0, 1]
ax.scatter(x1, a1["cagr_main"].clip(-1, 3) * 100, s=4, alpha=0.12, color="gray")
ax.scatter(x2, m2["cagr_full"].clip(-1, 3) * 100, s=16, alpha=0.55, color="royalblue")
ax.axvspan(1.5, 4.0, color="orange", alpha=0.10)
ax.axhline(0, color="k", lw=0.8)
ax.axhline(bh["EW_universe"]["cagr"] * 100, color="green", ls="--", lw=1,
           label=f"EW Top10 basket B&H {bh['EW_universe']['cagr']*100:.1f}%")
ax.axhline(bh["BTC"]["cagr"] * 100, color="darkorange", ls=":", lw=1,
           label=f"BTC B&H {bh['BTC']['cagr']*100:.1f}%")
ax.set_xscale("log")
ax.set_title("B. Frequency (days/trade) vs CAGR 2020-2026 (clipped ±100~300%)\n"
             "Axis1 = cagr_main(2020~2026); Axis2 = 2020~2026", fontsize=11)
ax.set_xlabel("days per trade (log)"); ax.set_ylabel("CAGR 2020-2026 (%)")
ax.set_ylim(-105, 300)
ax.legend(loc="upper right", fontsize=8)

# ---------------------------------------------------------------- C: H1 vs H2
ax = axes[1, 0]
h1a = a1["cagr_h1"].clip(-1, 2.6) * 100; h2a = a1["cagr_h2"].clip(-1, 2.6) * 100
ax.scatter(h1a, h2a, s=4, alpha=0.12, color="gray")
ax.scatter(m2["cagr_h1"].clip(-1, 2.6) * 100, m2["cagr_h2"].clip(-1, 2.6) * 100,
           s=16, alpha=0.5, color="royalblue")
fdr = a1[(a1["q_global"] < 0.05) & (a1["EV_mkt"] > 0)]
ax.scatter(fdr["cagr_h1"].clip(-1, 2.6) * 100, fdr["cagr_h2"].clip(-1, 2.6) * 100,
           s=14, color="limegreen", alpha=0.8, label=f"Axis1 FDR+EV>0 ({len(fdr)})")
q2 = m2[m2["q_global"] < 0.05]
ax.scatter(q2["cagr_h1"].clip(-1, 2.6) * 100, q2["cagr_h2"].clip(-1, 2.6) * 100,
           s=22, facecolors="none", edgecolors="blue", label=f"Axis2 q_abs<0.05 ({len(q2)})")
ax.axhline(0, color="k", lw=0.8); ax.axvline(0, color="k", lw=0.8)
ax.set_title("C. First half (2020-2022) vs second half (2023-2026) CAGR (clipped 260%)", fontsize=11)
ax.set_xlabel("H1 CAGR (%)"); ax.set_ylabel("H2 CAGR (%)")
ax.legend(loc="upper left", fontsize=8)

# ---------------------------------------------------------------- D: equity curves
ax = axes[1, 1]
try:
    ew = pd.Series(1.0, index=cv.index)
    # EW curve from benchmark definition: recompute quickly
    import axis2_run as A2
    days, op, cl, comp, op_ff, cl_ff = A2.build_daily_panel()
    d0 = int(np.flatnonzero(days == A2.START)[0]); dend = int(np.flatnonzero(days == A2.END)[0])
    avail = comp & np.isfinite(cl_ff) & np.isfinite(cl)
    eq = np.ones(dend - d0 + 1)
    for d in range(d0 + 1, dend + 1):
        m = avail[d - 1] & avail[d]
        r = np.nanmean(cl_ff[d, m] / cl_ff[d - 1, m] - 1.0) if m.any() else 0.0
        eq[d - d0] = eq[d - d0 - 1] * (1 + r)
    ew = pd.Series(eq, index=days[d0:dend + 1])
    btc_j = 0  # index of BTC in SYMBOLS
    btc = pd.Series(cl_ff[d0:dend + 1, btc_j] / cl_ff[d0, btc_j], index=days[d0:dend + 1])
    ax.plot(ew.index, ew.values, color="green", lw=1.2, label=f"EW Top10 B&H (CAGR {bh['EW_universe']['cagr']*100:.0f}%)")
    ax.plot(btc.index, btc.values, color="darkorange", lw=1.2, label=f"BTC B&H ({bh['BTC']['cagr']*100:.0f}%)")
except Exception as e:  # noqa
    print("bench curve fail", e)
for k, col in [("P3_ph2_L1_mom_N1_btc_sma20", "navy"), ("P3_ph2_L1_mom_N2_btc_sma20", "royalblue"),
               ("P3_ph0_L1_mom_N1_btc_sma20", "deepskyblue")]:
    s = cv[k]; s = s / s.iloc[0]
    ax.plot(s.index, s.values, color=col, lw=1.3, label=f"Axis2 {k}")
# axis1 top FDR candidate
key1 = "drop4h_-7pct+rsi<=20 | btc_sma200 | P3 | TP3%/SL-2%/T12h"
s = eq1[key1]; s = s.loc["2020-01-01":]; s = s / s.iloc[0]
ax.plot(s.index, s.values, color="crimson", lw=1.4, label="Axis1 FDR: drop4h-7%+RSI<=20 | BTC>SMA200 | P3 | TP3/SL2/T12")
key2 = "drop4h_-7pct+bbz<=-2.0 | all | P2 | TP4%/SL-3%/T6h"
s = eq1[key2]; s = s.loc["2020-01-01":]; s = s / s.iloc[0]
ax.plot(s.index, s.values, color="gray", lw=1.2, ls="--", label="Axis1 in-band best: drop4h-7%+BBz-2.0 | all | P2 | TP4/SL3/T6")
ax.set_yscale("log")
ax.set_title("D. Cumulative equity 2020-01-01~2026-12-23 (log scale, start=1)", fontsize=11)
ax.set_ylabel("equity (×)")
ax.legend(loc="upper left", fontsize=7.2)
ax.grid(True, which="both", alpha=0.25)

# ---------------------------------------------------------------- E: axis2 phase sensitivity
ax = axes[2, 0]
groups = [(3, 1, 1, "btc_sma20"), (3, 1, 2, "btc_sma20"), (3, 2, 1, "btc_sma20"), (2, 2, 1, "btc_sma20"), (2, 1, 1, "btc_sma20")]
labels = [f"P{p}·L{l}·N{n}·{f}" for p, l, n, f in groups]
width = 0.22
for j, ph in enumerate([0, 1, 2]):
    vals = []
    for p, l, n, f in groups:
        s = phase[(phase.period == p) & (phase.L == l) & (phase.N == n) & (phase.filt == f) & (phase.direction == "mom") & (phase.phase == ph)]
        vals.append(s["cagr_full"].iloc[0] * 100 if len(s) else np.nan)
    ax.bar(np.arange(len(groups)) + (j - 1) * width, vals, width=width, label=f"phase {ph}")
ax.set_xticks(np.arange(len(groups)))
ax.set_xticklabels(labels, rotation=15, fontsize=8)
ax.axhline(bh["EW_universe"]["cagr"] * 100, color="green", ls="--", lw=1, label="EW basket")
ax.set_title("E. Axis2 momentum: rebalance phase changes CAGR (same rule, 3 possible phases)\n"
             "phase is arbitrary -> shows how much of the top result is phase luck", fontsize=11)
ax.set_ylabel("CAGR 2020-2026 (%)")
ax.legend(fontsize=8)

# ---------------------------------------------------------------- F: FDR-pass axis1 EV vs excess
ax = axes[2, 1]
ax.scatter(ex["EV_mkt"] * 100, ex["excess_mean"] * 100, s=26, alpha=0.75, color="limegreen", edgecolor="k", lw=0.4)
ax.axhline(0, color="k", lw=0.8)
ax.axvline(0, color="k", lw=0.8)
ax.set_title("F. Axis1 FDR-pass (q<0.05) & EV>0 variants: EV per trade vs excess vs EW basket\n"
             f"excess>0: {(ex['excess_mean']>0).sum()}/{len(ex)}, p_excess<0.05: {(ex['p_excess']<0.05).sum()}/{len(ex)}", fontsize=11)
ax.set_xlabel("EV per trade after 18bp fee (%)")
ax.set_ylabel("excess vs EW basket, same holding window (%/trade)")
med = ex["excess_mean"].median() * 100
ax.axhline(med, color="red", ls=":", lw=1)
ax.annotate(f"median excess {med:.2f}%/trade\n(EW basket mean +{ex['EW_bench_mean'].median()*100:.2f}%/trade)",
            xy=(ex["EV_mkt"].max() * 100, med), xytext=(0.45, -0.75), fontsize=8,
            arrowprops=dict(arrowstyle="->", lw=0.7))
ax.grid(alpha=0.25)

fig.suptitle("2~3 day short-term rotation / dip-buy full-history backtest (2026-12-25)  ·  20,064 primary variants", fontsize=14)
fig.savefig(OUT / "chart_short_term.png", dpi=110, bbox_inches="tight")
print("saved", OUT / "chart_short_term.png")
