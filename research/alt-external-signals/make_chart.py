#!/usr/bin/env python3
"""chart_external_signals.png — 4패널 요약 차트."""
import json
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager

ROOT = __import__("pathlib").Path(__file__).resolve().parent
FONT = "/workspace/.fonts/NotoSansKR-Regular.otf"
fp = font_manager.FontProperties(fname=FONT)
fm = font_manager.FontProperties(fname="/workspace/.fonts/NotoSansKR-Bold.otf")
plt.rcParams["axes.unicode_minus"] = False

t = pd.read_csv(ROOT / "results" / "variants_table.csv")
res = json.load(open(ROOT / "results.json"))
bl = res["baseline"]
base_h3 = {k: bl[k]["h3"]["hit15"] for k in ("kimchi", "funding", "metrics")}
base_h1mean = {k: bl[k]["h1"]["mean"] for k in ("kimchi", "funding", "metrics")}
reg = pd.read_csv(ROOT / "results" / "regime_split.csv")

t["hit15_rel"] = t["h3_hit15"] / t["family"].map(base_h3)
t["xs_ex_pct"] = t["h1_xs_excess"] * 100
t["h1_ev_pct"] = t["h1_ev_net"] * 100

color = {"kimchi": "#2563eb", "funding": "#d97706", "metrics": "#16a34a"}
label = {"kimchi": "김프·거래대금", "funding": "펀딩비", "metrics": "OI·롱숏"}

fig, axes = plt.subplots(2, 2, figsize=(17, 12.5), dpi=150)
fig.suptitle("외부 수급 신호 전방향 백테스트 — 김프·펀딩비·OI/롱숏 69개 변형 (일봉, 왕복 18bp 차감)",
             fontproperties=fm, fontsize=16, y=0.985)

# ---------- A: 같은 날 횡단면 초과 vs +15% 적중 배수
ax = axes[0, 0]
for fam in ["kimchi", "funding", "metrics"]:
    s = t[t.family == fam]
    ax.scatter(s["xs_ex_pct"], s["hit15_rel"], s=np.sqrt(s["n"]) * 2.2, alpha=0.65,
               color=color[fam], edgecolor="white", linewidth=0.5, label=label[fam])
ax.axvline(0, color="gray", lw=1, ls="--")
ax.axhline(1, color="gray", lw=1, ls="--")
ax.set_xlabel("1일 같은날 횡단면 초과수익 (%p, 수수료 전)", fontproperties=fp, fontsize=11)
ax.set_ylabel("3일 +15% 적중률 ÷ 기준선 배수", fontproperties=fp, fontsize=11)
ax.set_title("A. 진짜 알파(오른쪽) vs 시장 전체 효과(위쪽)", fontproperties=fm, fontsize=12)
note = ["M02_flat_oi25", "M01_flat_oi15", "K05_prem_chg3_ge5", "K07_prem_chg7_ge10", "K04_prem_chg3_ge3",
        "K06_prem_chg7_ge5", "K27_disc_m1_prem_up2", "K22_upvol_ge20", "F03_fund8h_le_m010", "F14_fund_ge_p010",
        "M04_oi25", "K16_rv_rel_ge3"]
for nm in note:
    r = t[t.name == nm]
    if len(r):
        r = r.iloc[0]
        ax.annotate(r["desc"][:14] if isinstance(r["desc"], str) else nm, (r["xs_ex_pct"], r["hit15_rel"]),
                    fontproperties=fp, fontsize=7.5, xytext=(4, 3), textcoords="offset points")
ax.legend(prop=fp, fontsize=9, loc="upper left")
ax.grid(alpha=0.25)

# ---------- B: 상위 후보 EV (원시 vs 같은날 초과)
ax = axes[0, 1]
top = t.sort_values("xs_ex_pct", ascending=False).head(14).iloc[::-1]
y = np.arange(len(top))
ax.barh(y + 0.2, top["h1_ev_pct"], height=0.38, color="#cbd5e1", label="원시 1일 기대수익(EV, 18bp 차감)")
ax.barh(y - 0.2, top["xs_ex_pct"], height=0.38, color=[color[f] for f in top["family"]],
        label="같은 날 횡단면 초과")
ax.set_yticks(y)
ax.set_yticklabels([d[:18] for d in top["desc"].fillna(top["name"])], fontproperties=fp, fontsize=8)
ax.axvline(0, color="black", lw=0.8)
ax.set_xlabel("%", fontproperties=fp, fontsize=10)
ax.set_title("B. 같은 날 횡단면 초과 상위 14개 — 원시 EV 대비", fontproperties=fm, fontsize=12)
ax.legend(prop=fp, fontsize=8, loc="lower right")
ax.grid(alpha=0.25, axis="x")

# ---------- C: 전반기 vs 후반기
ax = axes[1, 0]
for fam in ["kimchi", "funding", "metrics"]:
    s = t[t.family == fam]
    ax.scatter(s["h1_mean_first"] * 100, s["h1_mean_second"] * 100, s=np.sqrt(s["n"]) * 2.0, alpha=0.65,
               color=color[fam], edgecolor="white", linewidth=0.5, label=label[fam])
lim = 8
ax.plot([-lim, lim], [-lim, lim], color="gray", lw=1, ls="--")
ax.axhline(0, color="gray", lw=0.8); ax.axvline(0, color="gray", lw=0.8)
ax.set_xlim(-lim, lim); ax.set_ylim(-lim, lim)
ax.set_xlabel("전반기 1일 평균 수익률 (%)", fontproperties=fp, fontsize=11)
ax.set_ylabel("후반기 1일 평균 수익률 (%)", fontproperties=fp, fontsize=11)
ax.set_title("C. 전반기 vs 후반기 일관성 (오른쪽 위 = 양쪽 다 플러스)", fontproperties=fm, fontsize=12)
for nm in ["M02_flat_oi25", "K05_prem_chg3_ge5", "K27_disc_m1_prem_up2", "K07_prem_chg7_ge10"]:
    r = t[t.name == nm]
    if len(r):
        r = r.iloc[0]
        ax.annotate(r["desc"][:12], (r["h1_mean_first"] * 100, r["h1_mean_second"] * 100),
                    fontproperties=fp, fontsize=8, xytext=(4, 3), textcoords="offset points")
ax.legend(prop=fp, fontsize=9, loc="lower right")
ax.grid(alpha=0.25)

# ---------- D: FNG 장세별
ax = axes[1, 1]
pick = ["K05_prem_chg3_ge5", "M02_flat_oi25", "M01_flat_oi15", "F01_fund8h_le_m003"]
buckets = ["≤20 공포", "21-40", "41-60", "61-80", "≥81 탐욕"]
x = np.arange(len(buckets))
w = 0.2
for i, nm in enumerate(pick):
    s = reg[(reg.name == nm) & (reg.dim == "fng_bucket")].set_index("level").reindex(buckets)
    ax.bar(x + (i - 1.5) * w, s["mean1"] * 100, width=w, label=t[t.name == nm]["desc"].iloc[0][:16],
           color=["#2563eb", "#16a34a", "#86efac", "#d97706"][i])
ax.axhline(0, color="black", lw=0.8)
ax.set_xticks(x); ax.set_xticklabels(buckets, fontproperties=fp, fontsize=10)
ax.set_ylabel("1일 평균 수익률 (%)", fontproperties=fp, fontsize=10)
ax.set_title("D. 공포탐욕지수(FNG) 장세별 1일 평균 수익률", fontproperties=fm, fontsize=12)
ax.legend(prop=fp, fontsize=8)
ax.grid(alpha=0.25, axis="y")

fig.text(0.01, 0.005,
         "자료: 업비트 KRW × 바이낸스 USDT 일봉(2017-09~2026-12, 193종목) · 바이낸스 USDT-M 펀딩비(2020~2026, 196종목) · "
         "OI/롱숏 metrics(2024~2026, 40종목). 신호 = T일 종가, 수익 = T+1/2/3 종가. 기준선 = 같은 필터 전체 코인-일.",
         fontproperties=fp, fontsize=8.5, color="#555")
fig.tight_layout(rect=[0, 0.02, 1, 0.96])
out = ROOT / "chart_external_signals.png"
fig.savefig(out, bbox_inches="tight")
print("saved", out)
