"""과최적화 요약 차트: (좌) 전반기 vs 후반기 CAGR 산점도, (우) 지표 개수별 과최적화 비율."""
from __future__ import annotations

import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

HERE = __import__("pathlib").Path(__file__).resolve().parent
RES = HERE / "results"

BASE_IS, BASE_OOS, BASE_FULL = 120.30, 32.788, 67.922

df = pd.read_csv(RES / "sweep_results_with_stats.csv.gz", low_memory=False)
A = df[df.tier == "A"].copy()

fig, axes = plt.subplots(1, 2, figsize=(15, 6.2))
ax = axes[0]
rng = np.random.default_rng(0)
colors = {1: "#1f77b4", 2: "#ff7f0e", 3: "#2ca02c", 4: "#d62728"}
for k in [1, 2, 3, 4]:
    g = A[A.k == k]
    if k == 4 and len(g) > 15000:
        g = g.sample(15000, random_state=0)
    ax.scatter(g.is_cagr, g.oos_cagr, s=6, alpha=0.18, color=colors[k], label=f"k={k} (n={int((A.k==k).sum()):,})")
ax.axvline(BASE_IS, color="black", ls="--", lw=1.2)
ax.axhline(BASE_OOS, color="black", ls="--", lw=1.2)
ax.scatter([BASE_IS], [BASE_OOS], marker="*", s=320, color="gold", edgecolor="black", zorder=5, label="V7(E1)")
ax.set_xlim(0, 250)
ax.set_ylim(-10, 70)
ax.set_xlabel("IS CAGR 2017-2021 (%)")
ax.set_ylabel("OOS CAGR 2022-2026 (%)")
ax.set_title("Tier A: IS vs OOS CAGR (dashed = V7(E1))")
ax.legend(loc="upper right", fontsize=9)
ax.grid(alpha=0.3)

ax = axes[1]
byk = pd.read_csv(RES / "table_by_k.csv")
x = np.arange(len(byk))
w = 0.38
ax.bar(x - w / 2, byk.pct_beat_is_cagr, width=w, label="beat V7 in IS (2017-21)", color="#7fb3d5")
ax.bar(x + w / 2, byk.pct_beat_oos_cagr, width=w, label="beat V7 in OOS (2022-26)", color="#e59866")
ax.set_yscale("log")
ax.set_xticks(x); ax.set_xticklabels([f"k={int(k)}\n(n={int(n):,})" for k, n in zip(byk.k, byk.n_unique)])
ax.set_ylabel("% of strategies (log scale)")
ax.set_title("Hit-rate inflation: IS vs OOS (% beating V7)")
for i, r in byk.iterrows():
    ax.text(i, r.pct_beat_is_cagr * 1.15, f"{r.pct_beat_is_cagr:.2f}%", ha="center", fontsize=8)
    ax.text(i, r.pct_beat_oos_cagr * 1.15 if r.pct_beat_oos_cagr > 0 else 0.004, f"{r.pct_beat_oos_cagr:.2f}%", ha="center", fontsize=8)
ax.legend(fontsize=9)
ax.grid(alpha=0.3, axis="y")
plt.tight_layout()
plt.savefig(RES / "chart_overfitting.png", dpi=140)
print("saved", RES / "chart_overfitting.png")
