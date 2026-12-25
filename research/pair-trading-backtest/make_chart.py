"""Chart: chart_pair_trading.png (6 panels)."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager

from validate import PortData, block_bootstrap
from validate_ind import replay_pair

OUT = Path("/workspace/research/pair-trading-backtest")
RES = OUT / "results"

fp = font_manager.FontProperties(fname="/workspace/.fonts/NotoSansKR-Regular.otf")
fm = font_manager.FontProperties(fname="/workspace/.fonts/NotoSansKR-Bold.otf")

g = pd.read_pickle(RES / "grid_all.pkl")
p = pd.read_pickle(RES / "portfolio_all.pkl")
vp = pd.read_csv(RES / "portfolio_shortlist_validation.csv")
vi = pd.read_csv(RES / "individual_shortlist_validation.csv")
curves = np.load(RES / "portfolio_shortlist_curves.npz")
day_index = pd.to_datetime(curves["day_index"])
bench = json.loads((RES / "benchmarks.json").read_text())
d = np.load(RES / "prep.npz")
N = int(d["N"]); start = int(d["B_EVAL0"])

# ---- EW basket daily equity (day ends)
de_idx = np.arange(start + 23, N, 24)
ew_ret = np.zeros(len(de_idx)); cnt = np.zeros(len(de_idx))
for k in range(10):
    c = d["closes"][k][de_idx]
    ok = np.isfinite(c)
    r = np.zeros(len(de_idx)); r[1:] = c[1:] / c[:-1] - 1
    r[~np.isfinite(r)] = 0
    ew_ret = np.where(ok, ew_ret + r, ew_ret); cnt += ok
ew_ret = ew_ret / np.maximum(cnt, 1)
ew_eq = np.cumprod(1 + ew_ret)
btc_eq = d["closes"][0][de_idx] / d["closes"][0][de_idx][0]

fig, axes = plt.subplots(3, 2, figsize=(21, 19))
fig.subplots_adjust(hspace=0.32, wspace=0.16)


def F(size=10, bold=False):
    return dict(fontproperties=(fm if bold else fp), fontsize=size)


# ============================================================ A. single-pair frequency vs EV
ax = axes[0, 0]
samp = g.sample(n=40000, random_state=1)
x = samp["days_per_trade"].clip(1, 3000)
y = samp["avg_net"] * 100
ax.scatter(x, y, s=3, alpha=0.10, color="gray", rasterized=True)
ax.axhline(0, color="k", lw=1.0)
ax.axhline(0.10, color="tab:green", lw=1.0, ls="--", label="수수료 0.10% (거래당 10bp)")
ax.set_xscale("log")
ax.set_ylim(-2.5, 2.5)
ax.set_xlabel("거래 빈도: 거래당 일수 (log)", **F(10))
ax.set_ylabel("거래당 평균 순EV (%)", **F(10))
ax.set_title("A. 개별 쌍 288,000조합 — 거래 빈도 vs 거래당 순EV (수수료 0.10% 왕복 반영)\n"
             "점 = (쌍×스프레드모델×윈도우×진입z×청산z×발산스탑×페어손절×타임스탑×필터) 조합 (4만개 표본)",
             **F(11.5, True))
t_a = g.sort_values("avg_net", ascending=False).head(1)
b_t = g[g.n >= 30].sort_values("t_stat", ascending=False).head(1)
for i, r in enumerate([t_a.iloc[0], b_t.iloc[0]]):
    ax.annotate(f"{'최고 EV' if i == 0 else '최고 t'}: {r['pair']} {r['model']} W{r['W']:.0f} ez{r['ez']:.1f} n={int(r['n'])}\n"
                f"EV {r['avg_net']*100:.1f}%/거래, t {r['t_stat']:.1f}, q {r['q_val']:.2f}",
                xy=(max(1, r["days_per_trade"]), min(2.3, r["avg_net"] * 100)),
                xytext=(30, 1.9 - i * 0.6 if i == 0 else -1.9),
                arrowprops=dict(arrowstyle="->", lw=0.8), **F(8))
ax.legend(loc="lower right", prop=fp, fontsize=9)
ax.text(0.02, 0.95, "중앙값 순EV ≈ +0.06bp (사실상 0)\n평균 +5.2bp / 양수 50.1%\nBH-FDR 통과 0 / 288,000 (min q 0.40)",
        transform=ax.transAxes, va="top", **F(9.5))

# ============================================================ B. portfolio frequency vs CAGR
ax = axes[0, 1]
p["days_per_trade"] = 2549 / p["n"].replace(0, np.nan)
x = p["days_per_trade"].clip(0.05, 100)
y = p["cagr"] * 100
pos_etf = p["cagr_etf"] > 0
ax.scatter(x[~pos_etf], y[~pos_etf], s=6, alpha=0.25, color="lightgray", rasterized=True, label="ETF 이후(2024~26) CAGR ≤ 0")
ax.scatter(x[pos_etf], y[pos_etf], s=6, alpha=0.55, color="tab:red", rasterized=True, label="ETF 이후 CAGR > 0 (5.8%)")
ax.axhline(0, color="k", lw=1.0)
ax.axhline(bench["ew_cagr"] * 100, color="green", ls="--", lw=1.2, label=f"EW Top-10 바스켓 B&H {bench['ew_cagr']*100:.1f}%")
ax.axhline(bench["btc_cagr"] * 100, color="darkorange", ls=":", lw=1.2, label=f"BTC B&H {bench['btc_cagr']*100:.1f}%")
ax.axvspan(2, 7, color="orange", alpha=0.12)
ax.set_xscale("log")
ax.set_ylim(-40, 70)
ax.set_xlabel("바구니 거래 빈도: 거래당 일수 (log, K=3·5 동시 포지션 기준)", **F(10))
ax.set_ylabel("CAGR 2020~2026 (%)", **F(10))
ax.set_title("B. 45쌍 감시 바구니 포트폴리오 12,800 시뮬 — 빈도 vs CAGR (수수료 0.10% + 펀딩)\n"
             "주황 띠 = 2~7일/거래(원하는 주기) · K=3/5 슬롯 · 상위 3개 표시",
             **F(11.5, True))
top3 = p.sort_values("cagr", ascending=False).head(2)
for i, (idx, r) in enumerate(top3.iterrows()):
    ax.annotate(f"{r['model']} W{r['W']:.0f} ez{r['ez']:.1f} xz{r['xz']:.1f} K{int(r['K'])}\n"
                f"CAGR {r['cagr']*100:.0f}% MDD {r['mdd']*100:.0f}% ETF {r['cagr_etf']*100:+.0f}%",
                xy=(r["days_per_trade"], r["cagr"] * 100), xytext=(0.06 + 0.03 * i, 57 - 11 * i),
                arrowprops=dict(arrowstyle="->", lw=0.8), **F(8))
ax.legend(loc="lower left", prop=fp, fontsize=8.5)
ax.text(0.985, 0.03, "BH-FDR 통과 0 / 12,800 (min q 0.27)\n3기간 모두 + : 3.2%", transform=ax.transAxes, ha="right", **F(9.5))

# ============================================================ C. H1 vs H2 consistency
ax = axes[1, 0]
h1 = p["cagr_h1"].clip(-1, 2.5) * 100
h2 = p["cagr_h2"].clip(-1, 2.5) * 100
ax.scatter(h1[~pos_etf], h2[~pos_etf], s=6, alpha=0.25, color="lightgray", rasterized=True)
ax.scatter(h1[pos_etf], h2[pos_etf], s=6, alpha=0.5, color="tab:red", rasterized=True)
ax.axhline(0, color="k", lw=0.8); ax.axvline(0, color="k", lw=0.8)
lim = 250
ax.plot([-100, lim], [-100, lim], ls=":", color="gray", lw=0.8)
ax.set_xlim(-100, lim); ax.set_ylim(-100, lim)
ax.set_xlabel("전반기 2020~2022 CAGR (%)", **F(10))
ax.set_ylabel("후반기 2023~2026 CAGR (%)", **F(10))
ax.set_title("C. 전·후반기 일관성 (바구니 12,800 시뮬) — 색: ETF 이후 CAGR > 0 여부\n"
             "전·후반기 모두 + 비율 %.1f%% · 오른쪽 위에 몰린 개체 대부분 회색(ETF 이후 마이너스)" % (
                 ((p.cagr_h1 > 0) & (p.cagr_h2 > 0)).mean() * 100),
             **F(11.5, True))
for idx, r in vp.sort_values("cagr", ascending=False).head(4).iterrows():
    ax.annotate(f"{r['model']} W{r['W']:.0f} ez{r['ez']:.1f} K{int(r['K'])}\nH1 {r['cagr_h1']*100:.0f}% H2 {r['cagr_h2']*100:.0f}% ETF {r['cagr_etf']*100:+.0f}%",
                xy=(min(lim, max(-100, r["cagr_h1"] * 100)), min(lim, max(-100, r["cagr_h2"] * 100))),
                xytext=(5 + 28 * (idx % 3), 200 - 34 * (idx % 3)),
                arrowprops=dict(arrowstyle="->", lw=0.7), **F(8))
ax.text(0.02, 0.03, "ETF 이후 CAGR>0: 5.8% / 3기간 모두 +: 3.2%", transform=ax.transAxes, **F(9.5))

# ============================================================ D. top portfolio equity curves
ax = axes[1, 1]
sel = vp.sort_values("cagr", ascending=False).head(4)["idx"].tolist()
# add best all-3-consistent (ratio 720) if not included
ratio_idx = vp[vp.model == "ratio"].sort_values("cagr", ascending=False).head(1)["idx"].tolist()
show = []
for i in sel + ratio_idx:
    if i not in show:
        show.append(int(i))
colors = ["tab:blue", "tab:orange", "tab:green", "tab:red", "tab:purple"]
labels = []
for i, idx in enumerate(show):
    eq = curves[f"eq_{idx}"]
    r = vp[vp.idx == idx].iloc[0]
    lab = (f"{r['model']} W{r['W']:.0f} ez{r['ez']:.1f} xz{r['xz']:.1f} div{r['div']:.1f} "
           f"pl{r['ploss']:.2f} {r['ts_lab']} K{int(r['K'])} | CAGR {r['cagr']*100:.0f}% MDD {r['mdd']*100:.0f}%")
    ax.plot(day_index, eq, lw=1.3, color=colors[i % 5], label=lab)
    labels.append(lab)
ax.plot(day_index, ew_eq / ew_eq[0], lw=1.2, color="black", ls="--", label=f"EW Top-10 바스켓 B&H (CAGR {bench['ew_cagr']*100:.0f}%, MDD {bench['ew_mdd']*100:.0f}%)")
ax.axvline(pd.Timestamp("2024-01-01", tz="UTC"), color="gray", ls=":", lw=1.2)
ax.text(pd.Timestamp("2024-02-01", tz="UTC"), ax.get_ylim()[1] * 0.6 if False else 40, "ETF 이후 →", **F(9))
ax.set_yscale("log")
ax.set_ylabel("자본 배수 (log, 시작=1)", **F(10))
ax.set_title("D. 상위 바구니 포트폴리오 자본곡선 (K=3/5, 수수료 0.10%+펀딩, 일별 MTM)\n"
             "상위 4개 + 최고 ratio 모델 — 2021년이 대부분을 만든다", **F(11.5, True))
ax.legend(loc="upper left", prop=fp, fontsize=7.5)
ax.grid(alpha=0.25, which="both")

# ============================================================ E. best pair vs basket
ax = axes[2, 0]
# best individual pair: BTC/AVAX beta W720 ez1.5 xz0 div4.5 ploss0.08 none all
best_i = vi.sort_values("cagr", ascending=False).iloc[0]
pair_name = best_i["pair"]; a, b = pair_name.split("/")
from prep import SYMBOLS, PAIRS  # noqa
p_idx = [i for i, pr in enumerate(PAIRS) if (SYMBOLS[pr[0]], SYMBOLS[pr[1]]) == (a, b)][0]
s = (0 if best_i["model"] == "ratio" else 5) + [72, 120, 240, 480, 720].index(int(best_i["W"]))
fi = ["all", "corr30", "corr60", "adf30", "adf60"].index(best_i["filter"])
ts_val = {"72h": 72.0, "168h": 168.0, "336h": 336.0, "none": 0.0}[best_i["ts_lab"]]
tr = replay_pair(d, p_idx, s, fi, float(best_i["ez"]), float(best_i["xz"]), float(best_i["div"]),
                 float(best_i["ploss"]), ts_val)
net = (1 + tr[:, 3]) * (1 - 0.0005) ** 2 - 1 + tr[:, 4]
eq_pair = np.ones(len(day_index)); logret = np.zeros(len(day_index))
dx = np.clip(tr[:, 1].astype(int) // 24 - start // 24, 0, len(day_index) - 1)
for d_, n_ in zip(dx, net):
    eq_pair[d_] *= (1 + n_)
eq_pair = np.cumprod(eq_pair)
ax.plot(day_index, eq_pair, lw=1.5, color="tab:purple",
        label=f"최고 개별 쌍: {pair_name} {best_i['model']} W{int(best_i['W'])} ez{best_i['ez']:.1f} "
              f"(CAGR {best_i['cagr']*100:.0f}%, MDD {best_i['mdd']*100:.0f}%, n={int(best_i['n'])})")
for i, idx in enumerate(show[:2]):
    r = vp[vp.idx == idx].iloc[0]
    ax.plot(day_index, curves[f"eq_{idx}"], lw=1.3, color=colors[i],
            label=f"바구니 K{int(r['K'])}: {r['model']} W{r['W']:.0f} ez{r['ez']:.1f} (CAGR {r['cagr']*100:.0f}%, MDD {r['mdd']*100:.0f}%)")
ax.plot(day_index, ew_eq / ew_eq[0], lw=1.0, color="black", ls="--", label="EW Top-10 바스켓 B&H")
ax.set_yscale("log")
ax.set_ylabel("자본 배수 (log, 시작=1)", **F(10))
ax.set_title("E. 최고 개별 쌍 vs 전체 바구니(45쌍 감시, K=3) vs EW 바스켓 — 자본곡선 비교\n"
             "개별 쌍은 2020-09(BTC/AVAX 상장)부터, 바구니는 2020-01부터", **F(11.5, True))
ax.legend(loc="upper left", prop=fp, fontsize=8)
ax.grid(alpha=0.25, which="both")

# ============================================================ F. yearly bars
ax = axes[2, 1]
yy = np.arange(2020, 2027)
w = 0.27
top_r = vp.sort_values("cagr", ascending=False).iloc[0]
top_y = np.array([top_r.get(f"y{y}", np.nan) for y in yy], float) * 100
# central template from portfolio run: beta 240 ez2.0 xz0 div4.0 pl5 ts168 all K5 (idx from p)
cen = p[(p.model == "beta") & (p.W == 240) & (p.ez == 2.0) & (p.xz == 0.0) & (p["div"] == 4.0) &
        (p.ploss == 0.05) & (p.ts == 168.0) & (p["filter"] == "all") & (p.K == 5)].iloc[0]
# yearly for central: rerun via PortData
pdd = PortData()
out_c, eqd_c = pdd.run("beta", 240, 2.0, 0.0, 4.0, 0.05, 168.0, "all", 5)
ser_c = pd.Series(eqd_c, index=pd.date_range("2020-01-02", periods=pdd.n_days, freq="D", tz="UTC"))
cen_y = []
for y in yy:
    sub = ser_c[ser_c.index.year == y]
    prev = ser_c[ser_c.index < sub.index[0]]
    cen_y.append((sub.iloc[-1] / (prev.iloc[-1] if len(prev) else 1) - 1) * 100)
cen_y = np.array(cen_y)
ew_y = []
for y in yy:
    dates = day_index
    m = dates.year == y
    sub = ew_eq[m]; prev = ew_eq[dates < dates[m][0]]
    ew_y.append((sub[-1] / (prev[-1] if len(prev) else 1) - 1) * 100)
ew_y = np.array(ew_y)
ax.bar(yy - w, top_y, w, color="tab:red", label=f"상위 바구니: {top_r['model']} W{int(top_r['W'])} ez{top_r['ez']:.1f} K{int(top_r['K'])}")
ax.bar(yy, cen_y, w, color="tab:blue", label="사전 지정 중심값: beta W240 ez2.0 xz0 div4.0 pl5% 168h K5")
ax.bar(yy + w, ew_y, w, color="gray", alpha=0.7, label="EW Top-10 바스켓 B&H")
ax.axhline(0, color="k", lw=0.8)
ax.set_yscale("symlog", linthresh=30)
ax.set_ylabel("연도별 수익률 (%, symlog)", **F(10))
ax.set_title("F. 연도별 수익률 — 상위 바구니도 2021 의존 · 중심값은 ETF 이후(2024~26) 부진\n"
             "상위 바구니 2021 +397%, 2025 −19% · 중심값 ETF기간 CAGR −7.5%",
             **F(11.5, True))
ax.legend(loc="upper right", prop=fp, fontsize=8)
for i, v in enumerate(top_y):
    ax.text(yy[i] - w, v + (3 if v >= 0 else -12), f"{v:.0f}", ha="center", **F(7))

fig.suptitle("Top-10 코인 짝꿍 페어 트레이딩 전 역사 백테스트 (2020-01 ~ 2026-12-23, 45쌍 × 288,000 조합 + 바구니 12,800 시뮬)",
             **F(15, True), y=0.995)
fig.savefig(OUT / "chart_pair_trading.png", dpi=115, bbox_inches="tight")
print("saved chart", (OUT / "chart_pair_trading.png").stat().st_size)
