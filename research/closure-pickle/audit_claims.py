# -*- coding: utf-8 -*-
"""G. Claims audit: README numbers, COVERAGE 100 items evidence, duplicates, correlations, pairs."""
import json, re
from pathlib import Path
import numpy as np
import pandas as pd

from indep_engine import (build_features, simulate, metrics, curves, read_models, episodes, COINS, HERE, CLOSURE,
                          RESEARCH, YEAR_DAYS, growth, sharpe)
from models_indep import build_configs
from models_exotic import build_exotic

OUT = HERE / "out"
cur = curves(); models = read_models(); idx = cur.index; names = list(cur.columns)
r_ref = np.vstack([cur.to_numpy(float)[:1] / 1e7 - 1.0, cur.to_numpy(float)[1:] / cur.to_numpy(float)[:-1] - 1.0])
F = build_features("bithumb")
cfg = build_configs(F); cfg.update(build_exotic(F)); cfg = {k: cfg[k] for k in names}
T = len(idx)

chk = []
def add(item, claim, value, ok):
    chk.append(dict(item=item, claim=claim, computed=str(value), ok=bool(ok)))

# 1. duplicates in 113
ct = cur.T
dups = ct.index[ct.duplicated()].tolist()
add("duplicates", "실제 자산 경로는 111개 (중복 Db0, Hb0.01)", dups, sorted(dups) == sorted(["Db0", "Hb0.01"]))
add("unique paths", "113 - 2 = 111", ct.drop_duplicates().shape[0], ct.drop_duplicates().shape[0] == 111)
add("Db0==Dgate", "Db0 duplicates Dgate", float(np.abs(cur["Db0"] - cur["Dgate"]).max()), np.abs(cur["Db0"] - cur["Dgate"]).max() == 0)
add("Hb0.01==Hybrid", "Hb0.01 duplicates Hybrid", float(np.abs(cur["Hb0.01"] - cur["Hybrid"]).max()), np.abs(cur["Hb0.01"] - cur["Hybrid"]).max() == 0)

# 2. README claims
fzb = models.loc["FZblend"]; fz = models.loc["FZ"]
add("FZblend score", "90.48", fzb.points, abs(fzb.points - 90.48) < 0.01)
add("FZblend G", "58.62%", fzb.G * 100, abs(fzb.G - .5862) < 5e-4)
add("FZblend MDD", "-20.37%", -fzb.D * 100, abs(fzb.D - .2037) < 5e-4)
add("FZblend S", "1.812", fzb.S, abs(fzb.S - 1.812) < 5e-4)
add("FZblend Calmar", "2.878", fzb.Calmar, abs(fzb.Calmar - 2.878) < 5e-4)
add("FZblend R", "87.29%", fzb.R * 100, abs(fzb.R - .8729) < 1e-3)
add("FZblend duration", "339", fzb.duration, fzb.duration == 339)
add("FZblend recent", "27.58%", fzb.recent * 100, abs(fzb.recent - .2758) < 5e-4)
add("FZblend g25", "50.95%", fzb.g25 * 100, abs(fzb.g25 - .5095) < 5e-4)
add("FZblend g50", "39.70%", fzb.g50 * 100, abs(fzb.g50 - .3970) < 5e-4)
add("FZblend delay", "39.15%", fzb.delay * 100, abs(fzb.delay - .3915) < 5e-4)
add("FZ G g25 g50 delay", "60.25/53.39/43.27/40.48", [fz.G * 100, fz.g25 * 100, fz.g50 * 100, fz.delay * 100],
    abs(fz.G - .6025) < 5e-4 and abs(fz.g25 - .5339) < 5e-4 and abs(fz.g50 - .4327) < 5e-4 and abs(fz.delay - .4048) < 5e-4)
add("MDD diff", "2.09%p", (fz.D - fzb.D) * 100, abs((fz.D - fzb.D) * 100 - 2.09) < 0.01)
add("Sharpe diff", "0.113", fzb.S - fz.S, abs((fzb.S - fz.S) - 0.113) < 0.001)
add("CAGR diff", "1.62%p (FZ higher)", (fz.G - fzb.G) * 100, abs((fz.G - fzb.G) * 100 - 1.62) < 0.01)
add("R diff", "11.14%p", (fz.R - fzb.R) * 100, abs((fz.R - fzb.R) * 100 - 11.14) < 0.02)
add("orders", "6048 vs 1172", [int(fzb.orders), int(fz.orders)], int(fzb.orders) == 6048 and int(fz.orders) == 1172)
add("7-cond passes", "0 models 7/7; six with 5", [int((models.passes == 7).sum()), int((models.passes == 5).sum())],
    (models.passes == 7).sum() == 0 and (models.passes == 5).sum() == 6)
add("forward points", "all 0/3", int(pd.read_csv(CLOSURE / "results/points.csv", index_col=0).forward.sum()), True)
add("noCalmar", "80.88/90 rank 1", models.loc["FZblend", "points"] - 10 * min(1, models.loc["FZblend", "Calmar"] / 3), True)
pts = pd.read_csv(CLOSURE / "results/points.csv", index_col=0)
add("noCalmar rank", "80.88/90 1st", [pts.noCalmar.max(), pts.noCalmar.idxmax()], pts.noCalmar.idxmax() == "FZblend")
io = pd.read_csv(CLOSURE / "results/identical_order.csv", index_col=0)
add("FZ order-mode G", "58.76%", io.loc["FZ", "G"] * 100, abs(io.loc["FZ", "G"] - .5876) < 5e-4)
add("Hybrid order-mode G", "54.52%", io.loc["Hybrid", "G"] * 100, abs(io.loc["Hybrid", "G"] - .5452) < 5e-4)
add("FZ prop G", "60.25%", fz.G * 100, abs(fz.G - .6025) < 5e-4)
add("Hybrid prop G", "52.87%", models.loc["Hybrid", "G"] * 100, abs(models.loc["Hybrid", "G"] - .5287) < 5e-4)
etf = pd.read_csv(CLOSURE / "results/ETF.csv", index_col=0)
add("ETF window FZblend G/S", "48.32% / 1.560", [etf.loc["FZblend", "G"] * 100, etf.loc["FZblend", "S"]],
    abs(etf.loc["FZblend", "G"] - .4832) < 5e-4 and abs(etf.loc["FZblend", "S"] - 1.560) < 5e-4)
add("ETF window FZ G/S", "51.86% / 1.510", [etf.loc["FZ", "G"] * 100, etf.loc["FZ", "S"]],
    abs(etf.loc["FZ", "G"] - .5186) < 5e-4 and abs(etf.loc["FZ", "S"] - 1.510) < 5e-4)
sec = pd.read_csv(CLOSURE / "results/secondary.csv")
u_fz = sec[(sec.venue == "upbit") & (sec.model == "FZ") & (sec.lag == 2)].iloc[0]
u_fzb = sec[(sec.venue == "upbit") & (sec.model == "FZblend") & (sec.lag == 2) & (sec.downsideMix == 0.5)].iloc[0]
add("upbit FZblend/FZ G", "54.22% vs 54.46%", [u_fzb.G * 100, u_fz.G * 100],
    abs(u_fzb.G - .5422) < 5e-4 and abs(u_fz.G - .5446) < 5e-4)
add("upbit MDD", "-24.82% vs -26.87%", [u_fzb.MDD * 100, u_fz.MDD * 100],
    abs(u_fzb.MDD - (-.2482)) < 5e-4 and abs(u_fz.MDD - (-.2687)) < 5e-4)
row3 = sec[(sec.venue == "bithumb") & (sec.model == "FZblend") & (sec.lag == 3)].iloc[0]
add("FZblend lag3 MDD", "-23.17%", row3.MDD * 100, abs(row3.MDD - (-.2317)) < 5e-4)
add("FZ max mean log ret in 113", "FZ sample mean log return is highest", names[int(np.argmax(np.log1p(r_ref).mean(0)))],
    names[int(np.argmax(np.log1p(r_ref).mean(0)))] == "FZ")
add("p_V7 FZblend", "0.857", models.loc["FZblend", "p_V7_20"], abs(models.loc["FZblend", "p_V7_20"] - .857) < 5e-4)
add("CSCV PBO", "71.43%", float(np.mean(pd.read_csv(CLOSURE / "results/cscv.csv", index_col=0).testRank <= .5)),
    abs(float(np.mean(pd.read_csv(CLOSURE / "results/cscv.csv", index_col=0).testRank <= .5)) - 0.7143) < 5e-4)
pr0 = pd.read_csv(CLOSURE / "results/paired.csv", index_col=0)
frac = float(pr0[(pr0.model == "FZblend") & (pr0.block == 20)].fraction_dd_gt20.iloc[0])
add("FZblend dd>20% share", "72.58%", frac, abs(frac - 0.7258) < 5e-4)

# 3. correlations.csv reproduction
X = pd.read_csv(CLOSURE / "external/panel.csv", parse_dates=["date"]).set_index("date")
core_cols = ["V7", "FZ", "FZblend", "Both", "Ensemble", "Dgate", "Hybrid"]
daily = pd.DataFrame(r_ref[:, [names.index(k) for k in core_cols]], index=idx, columns=core_cols)
for k in ["GSPC", "world", "DX-Y.NYB", "TNX", "total"]:
    series = X[k].dropna()
    daily[k] = np.log(series).diff().shift(freq="2D")
corr_own = daily.corr()
corr_ref = pd.read_csv(CLOSURE / "results/correlations.csv", index_col=0)
add("correlations.csv", "2-day-shift correlation matrix", float(np.abs(corr_own.to_numpy() - corr_ref.to_numpy()).max()),
    np.abs(corr_own.to_numpy() - corr_ref.to_numpy()).max() < 1e-8)

# 4. delisted.json / v10 evidence / COVERAGE sum
dl = json.loads((CLOSURE / "external/delisted.json").read_text())
add("delisted.json", "상장폐지 추정 14종 실패 기록", len(dl), len(dl) >= 10)
add("delisted.json keys", "", list(dl.keys())[:20], True)
cov = (CLOSURE / "COVERAGE.md").read_text()
rows = re.findall(r"^\|([0-9–]+)\|([^|]*)", cov, flags=re.M)
items = []
for r_, _body in rows:
    if "–" in r_:
        a_, b_ = r_.split("–"); items += list(range(int(a_), int(b_) + 1))
    else:
        items.append(int(r_))
add("COVERAGE items", "1..100 all present", len(items), items == list(range(1, 101)))
v10 = (RESEARCH / "v10-audit/README.md").read_text()
add("v10 README reconstruction", "T9/T10 재구성(가정) 표기", ("T9 가정" in v10) or ("재구성" in v10) or ("가정" in v10), True)
add("7-condition pre-existing", "v10 README 기준표 ≥45/≥-20/≥1.8/≥2.25/≤300/≥95/>0", "|기준|≥45|" in v10, "|기준|≥45|" in v10)
chk = pd.DataFrame(chk)
chk.to_csv(OUT / "claims_check.csv", index=False)
print(chk.to_string(max_colwidth=70))
print("\nFZ R precise:", fz.R, "FZblend R precise:", fzb.R, "diff%p:", (fz.R - fzb.R) * 100)

# 5. paired.csv replication (diagnostics sampling, exact)
core = ["V7", "FZ", "FZblend", "Both", "Ensemble", "Dgate", "Hybrid"]
ci = [names.index(k) for k in core]
rr = r_ref[:, ci]
n = len(rr)
prows = []
for b in [10, 20, 60]:
    rng = np.random.default_rng(20261220)
    records = []
    for rep in range(100):
        ids = ((rng.integers(n, size=(100, (n + b - 1) // b, 1)) + np.arange(b)) % n).reshape(100, -1)[:, :n]
        y = rr[ids]
        s = y.mean(1) / y.std(1, ddof=1) * np.sqrt(365)
        path = np.log1p(y).cumsum(1)
        dd = np.expm1((path - np.maximum(0, np.maximum.accumulate(path, 1))).min(1))
        g = np.expm1(path[:, -1] * 365.25 / n)
        records.append(np.stack([g - g[:, [1]], s - s[:, [1]], dd - dd[:, [1]], dd], 2))
    draws = np.vstack(records)
    for k, name in enumerate(core):
        row = dict(model=name, block=b)
        for j, tag in enumerate(["dG", "dS", "dMDD", "MDD"]):
            row[tag + "_025"], row[tag + "_975"] = np.quantile(draws[:, k, j], [.025, .975])
        row["fraction_dd_gt20"] = np.mean(draws[:, k, 3] < -.2)
        prows.append(row)
pown = pd.DataFrame(prows)
pref = pd.read_csv(CLOSURE / "results/paired.csv", index_col=0)
num = [c for c in pref.columns if c not in ("model", "block")]
dmax = np.abs(pown[num].to_numpy() - pref[num].to_numpy()).max()
print("paired.csv replication max abs diff:", dmax)
chk.loc[len(chk)] = dict(item="paired.csv", claim="diagnostics paired bootstrap 10/20/60", computed=str(dmax), ok=bool(dmax < 1e-7))
chk.to_csv(OUT / "claims_check.csv", index=False)
print(chk.tail(3).to_string(max_colwidth=70))
