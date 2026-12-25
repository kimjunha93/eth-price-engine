"""Chart: 24 close hours full-history CAGR + first/second half rank flip."""
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager
import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
RES = HERE / "results"

fp = "/workspace/.fonts/NotoSansKR-Regular.otf"
font_manager.fontManager.addfont(fp)
plt.rcParams["font.family"] = font_manager.FontProperties(fname=fp).get_name()
plt.rcParams["axes.unicode_minus"] = False

an = json.load(open(RES / "analysis.json"))
comb = pd.DataFrame(an["combined_btc_eth"]).T.astype(float)
comb.index = comb.index.astype(int)
btc = pd.DataFrame(json.load(open(RES / "scorecard.json"))["BTCUSDT"]["hours"]).T
eth = pd.DataFrame(json.load(open(RES / "scorecard.json"))["ETHUSDT"]["hours"]).T
btc.index = btc.index.astype(int); eth.index = eth.index.astype(int)

fig, axes = plt.subplots(1, 2, figsize=(15, 6), dpi=130)
ax = axes[0]
h = np.arange(24)
ax.plot(h, btc.sort_index()["cagr_pct"].astype(float), "o-", label="BTC", lw=1.8)
ax.plot(h, eth.sort_index()["cagr_pct"].astype(float), "s-", label="ETH", lw=1.8)
ax.plot(h, comb.sort_index()["cagr_pct"], "^-", label="BTC+ETH 50:50", lw=2.2, color="black")
for x, lab in [(0, "00시(현행)"), (9, "09시(UTC)")]:
    ax.axvline(x, color="gray", ls="--", lw=1)
    ax.annotate(lab, (x, ax.get_ylim()[1]), fontsize=8, rotation=90, va="top", ha="right", color="gray")
ax.set_xticks(h)
ax.set_xticklabels([f"{i}" for i in h], fontsize=8)
ax.set_xlabel("일봉 마감 시각 (KST 시)")
ax.set_ylabel("CAGR (%) — 2017-09 ~ 2026-12 전 역사")
ax.set_title("V7(E1) 24개 마감 시각별 CAGR (전 역사 9.15년)")
ax.grid(alpha=0.3)
ax.legend(fontsize=8)

ax = axes[1]
for sym, col in [("BTCUSDT", "tab:blue"), ("ETHUSDT", "tab:orange"), ("COMBINED", "black")]:
    c = an["consistency"][sym]
    # rebuild ranks from per-year returns: H1 = 2017-2021, H2 = 2022-2026 (total return per hour)
    py = c["per_year"]
    df = pd.DataFrame(py).T.drop(columns=["_days"]); df.columns = [f"{int(x[1:]):02d}" for x in df.columns]; df = df.astype(float)
    y1 = [y for y in df.index if int(y) <= 2021]; y2 = [y for y in df.index if int(y) >= 2022]
    # compound: sum of log(1+r)
    s1 = np.log1p(df.loc[y1] / 100).sum(); s2 = np.log1p(df.loc[y2] / 100).sum()
    r1 = s1.rank(ascending=False); r2 = s2.rank(ascending=False)
    ax.plot([int(i) for i in r1.index], r1.values, "o--", color=col, alpha=0.45, lw=1.2, label=f"{sym} 전반기(2017-21)")
    ax.plot([int(i) for i in r2.index], r2.values, "o-", color=col, lw=2.0, label=f"{sym} 후반기(2022-26)")
ax.set_xticks(h); ax.set_xticklabels([f"{i}" for i in h], fontsize=8)
ax.invert_yaxis()
ax.set_xlabel("일봉 마감 시각 (KST 시)")
ax.set_ylabel("CAGR 순위 (1=최고)")
ax.set_title("전반기 vs 후반기 순위 — 순위가 뒤집힘")
ax.grid(alpha=0.3)
ax.legend(fontsize=7, ncol=2)

plt.tight_layout()
out = RES / "chart_24h_close_hour.png"
plt.savefig(out, bbox_inches="tight")
print("saved", out)
