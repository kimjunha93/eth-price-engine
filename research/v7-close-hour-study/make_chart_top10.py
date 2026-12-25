"""Chart: Top-10 2024~2026 (ETF era) 24 close-hour CAGR — combined + 10 symbols, rank heatmap."""
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager
import numpy as np

HERE = Path(__file__).resolve().parent
RES = HERE / "results"

fp = "/workspace/.fonts/NotoSansKR-Regular.otf"
import os
if os.path.exists(fp):
    font_manager.fontManager.addfont(fp)
    plt.rcParams["font.family"] = font_manager.FontProperties(fname=fp).get_name()
plt.rcParams["axes.unicode_minus"] = False

j = json.load(open(RES / "top10_2024_etf_era.json"))
SY = j["meta"]["universe"]
NAMES = j["meta"]["names"]
comb = j["combined"]["periods"]["full"]

fig, axes = plt.subplots(1, 2, figsize=(16, 6.2), dpi=130)
ax = axes[0]
h = np.arange(24)
for s in SY:
    cg = [j["symbols"][s]["periods"]["full"][str(H)]["cagr_pct"] for H in range(24)]
    ax.plot(h, cg, "-", color="gray", alpha=0.35, lw=1.0)
    ax.annotate(NAMES[s], (24, cg[-1]), fontsize=7, color="gray", va="center")
ax.plot(h, [comb[str(H)]["cagr_pct"] for H in range(24)], "o-", color="black", lw=2.4, label="10종목 1/10 결합")
ax.axhline(0, color="gray", lw=0.8)
for x, lab in [(0, "00시(현행)"), (14, "14시 1위"), (15, "15시 4위"), (9, "09시")]:
    ax.axvline(x, color="tab:red" if x in (14, 15) else "steelblue", ls="--", lw=1, alpha=0.7)
ax.set_xticks(h); ax.set_xticklabels([f"{i}" for i in h], fontsize=8)
ax.set_xlabel("일봉 마감 시각 (KST 시)")
ax.set_ylabel("CAGR (%) — 2024-01-01 ~ 2026-12-23")
ax.set_title("V7(E1) 24개 마감 시각 CAGR — 10종목 1/10 결합(검정) + 종목별(회색)")
ax.grid(alpha=0.3)

ax = axes[1]
mat = np.array([[j["symbols"][s]["periods"]["full"][str(H)]["rank"] for H in range(24)] for s in SY])
im = ax.imshow(mat, aspect="auto", cmap="RdYlGn_r", vmin=1, vmax=24)
ax.set_yticks(range(len(SY))); ax.set_yticklabels([NAMES[s] for s in SY], fontsize=9)
ax.set_xticks(h); ax.set_xticklabels([str(x) for x in h], fontsize=8)
for i in range(len(SY)):
    for H in range(24):
        r = int(mat[i, H])
        if r <= 3 or r >= 22:
            ax.text(H, i, str(r), ha="center", va="center", fontsize=6.2,
                    color="black" if r <= 3 else "white")
ax.set_xlabel("일봉 마감 시각 (KST 시)")
ax.set_title("종목별 24시간대 CAGR 순위 (1=최고, 초록=상위·빨강=하위)")
plt.colorbar(im, ax=ax, fraction=0.03, pad=0.02, label="순위")

plt.tight_layout()
out = RES / "chart_top10_2024_etf_era.png"
plt.savefig(out, bbox_inches="tight")
print("saved", out)
