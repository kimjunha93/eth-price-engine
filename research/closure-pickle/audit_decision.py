# -*- coding: utf-8 -*-
"""F. Frozen FZ2027-1 (sequential allocation) vs FZblend: full metrics, stress, decision stats."""
import json
import numpy as np
import pandas as pd

from indep_engine import (build_features, simulate, metrics, score_table, curves, read_models, episodes,
                          COINS, HERE, CLOSURE, YEAR_DAYS, growth, sharpe)
from models_indep import build_configs
from models_exotic import build_exotic

OUT = HERE / "out"
cur = curves(); models = read_models(); idx = cur.index; names = list(cur.columns)
r_ref = np.vstack([cur.to_numpy(float)[:1] / 1e7 - 1.0, cur.to_numpy(float)[1:] / cur.to_numpy(float)[:-1] - 1.0])
T = len(idx)
F = build_features("bithumb")
cfg = build_configs(F); cfg.update(build_exotic(F)); cfg = {k: cfg[k] for k in names}
ep = episodes(); ep_v7 = float(ep["V7"].sum())
ep_meta = []
for lab in ep.index:
    coin, s0, s1 = lab.split("_")
    ep_meta.append((COINS.index(coin), idx.get_loc(pd.Timestamp(s0)), idx.get_loc(pd.Timestamp(s1))))

z9 = simulate(F, {"FZ": cfg["FZ"], "FZblend": cfg["FZblend"]}, mode="order")   # order mode: FZblend identical (non-slot)
# single-model order-mode runs for stress
def run_order(bp=9, delay=0):
    return simulate(F, {"FZ": cfg["FZ"]}, mode="order", bp=bp, delay=delay, need_pn=True, need_orders=True)

z = run_order()
r_fzo = z["r"][:, 0]; r_fzb = r_ref[:, names.index("FZblend")]
def full_row(rser, label):
    mm = metrics(rser[:, None], [label]).iloc[0].to_dict()
    mm["recent"] = float((1 + rser[idx.year >= 2025]).prod() - 1)
    pn = z["pn"][:, 0, :] if label == "FZorder" else None
    if pn is not None:
        vals = np.array([pn[i:j + 1, k].sum() for k, i, j in ep_meta]); mm["R"] = float(vals.sum() / ep_v7)
    else:
        mm["R"] = float(models.loc["FZblend", "R"])
    return mm

# FZ order full metrics + stress
rows = {}
for tag, bp, delay in [("bp9", 9, 0), ("g25", 25, 0), ("g50", 50, 0), ("delay", 9, 1), ("delay2", 9, 2)]:
    zo = run_order(bp, delay)
    rr = zo["r"][:, 0]
    rows[tag] = dict(G=float(growth(rr[:, None])[0]),
                     D=float(metrics(rr[:, None], ["x"]).D.iloc[0]),
                     S=float(sharpe(rr[:, None])[0]))
zo = run_order()
mm_o = metrics(zo["r"], ["FZorder"]).iloc[0].to_dict()
mm_o["recent"] = float((1 + zo["r"][:, 0][idx.year >= 2025]).prod() - 1)
pn = zo["pn"][:, 0, :]
vals = np.array([pn[i:j + 1, k].sum() for k, i, j in ep_meta]); mm_o["R"] = float(vals.sum() / ep_v7)
mm_o["exposure"] = float(zo["ex"].mean(0)[0]); mm_o["overDays"] = int((zo["over"] > 1 + 1e-9).sum(0)[0])
den = np.r_[1.0, zo["curve"][:-1, 0]]
mm_o["turnover"] = float(((zo["buy"] + zo["sell"])[:, 0, :].sum(1) / den).sum() * 365.25 / T)
mm_o["orders"] = int((((zo["buy"] + zo["sell"])[:, 0, :]) > 1e-12).sum())
mm_o["g25"] = rows["g25"]["G"]; mm_o["g50"] = rows["g50"]["G"]; mm_o["delay"] = rows["delay"]["G"]; mm_o["delay2"] = rows["delay2"]["G"]

fzb_row = models.loc["FZblend"].to_dict()
cmp = pd.DataFrame({"FZorder(frozen,flat)": mm_o,
                    "FZ(prop,study)": models.loc["FZ"].to_dict(),
                    "FZblend": fzb_row}).loc[
    ["G", "D", "S", "Calmar", "duration", "ongoing", "R", "recent", "exposure", "turnover", "orders",
     "g25", "g50", "delay", "delay2", "points", "passes"]].astype(float)
cmp.to_csv(OUT / "decision_FZorder_vs_FZblend.csv")
print(cmp.round(4).to_string())

# pass criteria detail
cr = pd.DataFrame(index=["FZorder", "FZprop", "FZblend"])
for nm, row in zip(cr.index, [mm_o, models.loc["FZ"].to_dict(), fzb_row]):
    cr.loc[nm, ["G>=45%", "D<=20%", "S>=1.8", "Calmar>=2.25", "R>=95%", "duration<=300", "recent>0"]] = [
        row["G"] >= .45, row["D"] <= .2, row["S"] >= 1.8, row["Calmar"] >= 2.25, row["R"] >= .95,
        row["duration"] <= 300, row["recent"] > 0]
print("\n7-condition checklist:\n", cr.to_string())

# family-corrected p vs FZorder: extend family with FZorder as benchmark (113 + FZorder)
fam_names = names + ["FZorder"]
fam_r = np.hstack([r_ref, r_fzo[:, None]])
y = np.log1p(fam_r); Tn, M = y.shape
b = 20; rng = np.random.default_rng(20261220)
cs_ = np.vstack([np.zeros(M), np.vstack([y, y[:b]]).cumsum(0)])
sums = cs_[b:b + Tn] - cs_[:Tn]; blocks, rem = divmod(Tn, b)
means = []
for _ in range(100):
    starts = rng.integers(Tn, size=(100, blocks + 1)); n_ = starts[:, -1]
    means.append((sums[starts[:, :blocks]].sum(1) + cs_[n_ + rem] - cs_[n_]) / Tn)
means = np.vstack(means)
k = fam_names.index("FZorder"); d = y.mean(0) - y[:, k].mean(); d[k] = 0
delta = means - means[:, k, None]; mx = (delta - d).max(1)
p_fzo = (1 + (mx[:, None] >= d).sum(0)) / 10001
print("\np vs FZorder (family-corrected): FZblend=", p_fzo[names.index("FZblend")], "FZprop=", p_fzo[names.index("FZ")],
      "min over 113=", p_fzo[:113].min(), fam_names[int(np.argmin(p_fzo[:113]))])

# verify without3 reproduction (diagnostics definition) for FZblend and FZ
without3 = {}
for mdl in ["FZ", "FZblend"]:
    zz = run_order() if mdl == "FZ" else simulate(F, {mdl: cfg[mdl]}, need_pn=True, need_orders=True)
    name0 = list(zz["r"].shape)[1] and mdl
    b_, s_ = zz["buy"][:, 0], zz["sell"][:, 0]; o_ = F["o"]; c_ = F["c"]
    spans = []
    for h in range(10):
        qty = np.cumsum((b_[:, h] - s_[:, h]) / o_[3:, h])
        st = qty * c_[3:, h] > 1e-9
        tg = np.diff(np.r_[0, st.astype(int)])
        for lo, hi in zip(np.flatnonzero(tg == 1), np.flatnonzero(tg == -1)):
            spend = b_[lo:hi + 1, h].sum() * 1.0009002
            pnl = s_[lo:hi + 1, h].sum() * 0.9991002 - spend
            spans.append((pnl / spend, h, lo, hi))
    u = cfg[mdl]["sig"].copy()
    for ret, h, lo, hi in sorted(spans, reverse=True)[:3]:
        u[lo + 2:hi + 2, h] = 0
    cf = dict(cfg[mdl]); cf["sig"] = u
    z3 = simulate(F, {mdl: cf}, mode="prop")
    without3[mdl] = float(growth(z3["r"])[0])
    print("without3", mdl, "own", without3[mdl], "archived", pd.read_csv(CLOSURE / "results/without3.csv", index_col=0).loc[mdl, "G"])

# years columns check
yr = pd.DataFrame({y_: (1 + r_ref[idx.year == y_]).prod(0) - 1 for y_ in range(2022, 2027)}, index=names)
print("years max diff:", max(abs(yr[y_].values - models[str(y_)]).max() for y_ in range(2022, 2027)))
# 5-pass models
print("5-pass models:", models.index[models.passes == 5].tolist())
print("pareto count:", int(models.pareto.sum()), "models:", models.index[models.pareto].tolist())
print("min duration:", models.duration.min(), models.duration.idxmin(), "| models dur<=300:", int((models.duration <= 300).sum()),
      "| R>=.95:", int((models.R >= .95).sum()), "| both:", int(((models.R >= .95) & (models.duration <= 300)).sum()))
# store summary json
(HERE / "out/decision_summary.json").write_text(json.dumps(dict(
    fzorder=mm_o, fzprop=models.loc["FZ"].to_dict(), fzblend=fzb_row,
    p_vs_FZorder=float(p_fzo[names.index("FZblend")]), p_vs_FZorder_FZprop=float(p_fzo[names.index("FZ")]),
    min_p_vs_FZorder=float(p_fzo[:113].min()), without3=without3), indent=1, default=str))
