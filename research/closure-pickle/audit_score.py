# -*- coding: utf-8 -*-
"""D. Score (90.48) validity, sensitivity (weights / thresholds / time bootstrap), sub-period ranks."""
import json, time
from pathlib import Path
import numpy as np
import pandas as pd

from indep_engine import (curves, read_models, HERE, CLOSURE, YEAR_DAYS, metrics, growth, sharpe)
from models_indep import EXOTIC

OUT = HERE / "out"
cur = curves(); models = read_models(); idx = cur.index; names = list(cur.columns)
r_ref = np.vstack([cur.to_numpy(float)[:1] / 1e7 - 1.0, cur.to_numpy(float)[1:] / cur.to_numpy(float)[:-1] - 1.0])
T = len(idx); t0 = time.time()

# --- rebuild independent benchmark table (all independently recomputed values)
mo = pd.read_csv(OUT / "metrics_own_113.csv", index_col=0)
st = pd.read_csv(OUT / "stress_repro.csv", index_col=0)
rep = pd.read_csv(OUT / "replay_113.csv", index_col=0)
bench = pd.DataFrame(index=names)
bench["G"] = mo.G; bench["D"] = mo.D; bench["S"] = mo.S; bench["Calmar"] = mo.Calmar
bench["duration"] = mo.duration; bench["recent"] = mo.recent; bench["R"] = mo.R
bench["g25"] = st.g25; bench["g50"] = st.g50; bench["delay"] = st.delay
bench["err"] = rep.replay_rel_err.fillna(0)
bench["loG"] = models.loG  # bootstrap verified in audit_stats
bench["p_V7_20"] = models.p_V7_20
bench["p_V7_10"] = models.p_V7_10; bench["p_V7_60"] = models.p_V7_60

# item values (fraction of the item maximum, 0..1)
def item_frac(b, Gcap=0.60, Dcap=0.20, Scap=1.8, Calcap=3.0, recentCap=0.25, recov=300.0, Rcap=0.95):
    c = lambda v: np.clip(np.nan_to_num(np.asarray(v, float)), 0, 1)
    it = pd.DataFrame(index=b.index)
    it["growth"] = c(b.G / Gcap)
    it["dd"] = np.where(b.D > 0, c(Dcap / b.D.replace(0, np.nan)), np.where(b.G > 0, 1.0, 0.0))
    it["sharpe"] = c(b.S / Scap)
    it["calmar"] = c(b.Calmar / Calcap)
    it["recent"] = c(b.recent / recentCap)
    it["recovery"] = c(recov / b.duration.clip(lower=1))
    it["retention"] = c(b.R / Rcap)
    cost = np.zeros(len(b))
    for k in ["g25", "g50", "delay"]:
        cost = cost + c(np.where(b.G > 0, b[k] / b.G.replace(0, np.nan), np.nan))
    it["cost"] = cost / 3.0
    it["stats"] = (2 * (b.loG > 0).astype(float) + 3 * (b.p_V7_20 < 0.05).astype(float)) / 5.0
    it["replay"] = (b.err < 1e-8).astype(float)
    return it

w_base = pd.Series({"growth": 20, "dd": 20, "sharpe": 15, "calmar": 10, "recent": 10,
                    "recovery": 5, "retention": 5, "cost": 5, "stats": 5, "replay": 2})
base_items = item_frac(bench)
base_score = base_items @ w_base
print("base score check vs archived:", (base_score - models.points).abs().max())
print(base_score.sort_values(ascending=False).head(12).round(3).to_string())

# --- single-criterion ranks (is FZblend #1 on any single metric?)
single = pd.DataFrame({
    "G": bench.G.rank(ascending=False), "D(shallower)": bench.D.rank(ascending=True),
    "S": bench.S.rank(ascending=False), "Calmar": bench.Calmar.rank(ascending=False),
    "recent": bench.recent.rank(ascending=False), "recovery": bench.duration.rank(ascending=True),
    "R": bench.R.rank(ascending=False), "g25": bench.g25.rank(ascending=False),
    "g50": bench.g50.rank(ascending=False), "delay": bench.delay.rank(ascending=False),
    "score": base_score.rank(ascending=False)})
print("FZblend single-metric ranks:\n", single.loc["FZblend"].to_string())

# --- sensitivity 1: leave-one-criterion-out
loo = []
for c_ in w_base.index:
    w = w_base.drop(c_); s = base_items[w.index] @ w
    s_norm = s / w.sum() * 100
    loo.append(dict(dropped=c_, FZblend_score=s.loc["FZblend"], FZblend_rank=int((s > s.loc["FZblend"]).sum() + 1),
                    top=s.idxmax(), top_score=s.max()))
loo = pd.DataFrame(loo)
loo.to_csv(OUT / "score_sensitivity_loo.csv", index=False)
print("\nleave-one-out:\n", loo.round(3).to_string())

# --- sensitivity 2: equal weights
w_eq = pd.Series(100 / 10, index=w_base.index)
s_eq = base_items @ w_eq
print("\nequal-weight score top5:\n", s_eq.sort_values(ascending=False).head(5).round(2).to_string(),
      "\n  FZblend rank:", int((s_eq > s_eq.loc['FZblend']).sum() + 1))

# --- sensitivity 3: random Dirichlet weights
rng = np.random.default_rng(20261220)
rnd = {}
for conc in [0.5, 1.0, 2.0, 5.0]:
    alpha = (w_base.values * conc)
    W = rng.dirichlet(alpha, size=20000)                 # each row sums to 1 -> score*100
    sc = (base_items.values @ W.T) * 100.0               # (113, 20000)
    fz = sc[names.index("FZblend")]
    top = names[int(np.argmax(sc, axis=0)[0])] if False else None
    argm = np.argmax(sc, axis=0)
    rnd[f"conc{conc}"] = dict(P_FZblend_top=float(np.mean(argm == names.index("FZblend"))),
                              top_model_freq=pd.Series(np.array(names)[argm]).value_counts().head(4).to_dict(),
                              FZblend_score_med=float(np.median(fz)), FZblend_score_q05=float(np.quantile(fz, .05)),
                              FZblend_score_q95=float(np.quantile(fz, .95)), P_FZblend_ge90=float(np.mean(fz >= 90)))
print("\nDirichlet weight perturbation:")
for k, v in rnd.items():
    print(" ", k, {kk: (round(vv, 3) if isinstance(vv, float) else vv) for kk, vv in v.items()})

# --- sensitivity 4: threshold perturbations (one at a time +-10/20%)
rows = []
def eval_cfg(tag, **kw):
    it = item_frac(bench, **kw)
    s = it @ w_base
    return dict(perturbation=tag, FZblend_score=float(s.loc["FZblend"]),
                FZblend_rank=int((s > s.loc["FZblend"]).sum() + 1), top=str(s.idxmax()), top_score=float(s.max()),
                n_models_ge90=int((s >= 90).sum()))
rows.append(eval_cfg("baseline"))
for pname in ["Gcap", "Dcap", "Scap", "Calcap", "recentCap", "recov", "Rcap"]:
    base_val = {"Gcap": 0.60, "Dcap": 0.20, "Scap": 1.8, "Calcap": 3.0, "recentCap": 0.25, "recov": 300.0, "Rcap": 0.95}[pname]
    for k in [0.8, 0.9, 1.1, 1.2]:
        kw = {pname: base_val * k}
        rows.append(eval_cfg(f"{pname} x{k:.1f}", **kw))
rows.append(eval_cfg("all caps x0.9", Gcap=.54, Dcap=.18, Scap=1.62, Calcap=2.7, recentCap=.225, recov=270, Rcap=.855))
rows.append(eval_cfg("all caps x1.1", Gcap=.66, Dcap=.22, Scap=1.98, Calcap=3.3, recentCap=.275, recov=330, Rcap=1.045))
sens = pd.DataFrame(rows)
sens.to_csv(OUT / "score_sensitivity_thresholds.csv", index=False)
print("\nthreshold perturbations (FZblend rank / score / #>=90 / top):")
print(sens[["perturbation", "FZblend_score", "FZblend_rank", "top", "n_models_ge90"]].round(2).to_string())
print("  how often FZblend top:", int((sens.top == "FZblend").sum()), "/", len(sens),
      "| how often score>=90:", int((sens.FZblend_score >= 90).sum()), "/", len(sens),
      "| how often #>=90 > 1:", int((sens.n_models_ge90 > 1).sum()), "/", len(sens))

# --- sensitivity 5: bootstrap over time of the score (top 16 models), block 20, B=2000
top16 = list(base_score.sort_values(ascending=False).head(16).index)
ti = [names.index(k) for k in top16]
nrec = int((idx >= "2025-01-01").sum())
frozen_R = bench.loc[top16, "R"].values
frozen_cost_pts = (base_items.loc[top16, ["g25", "g50", "delay"]] if False else None)
ratio_cost = np.stack([bench.loc[top16, k].values / bench.loc[top16, "G"].values for k in ["g25", "g50", "delay"]], 1)
loG_pos = (bench.loc[top16, "loG"] > 0).values
p_v7_sig = (bench.loc[top16, "p_V7_20"] < 0.05).values
B_draw = 2000; block = 20
rng = np.random.default_rng(7)
yy = np.log1p(r_ref[:, ti]).astype(np.float64)
nb = int(np.ceil(T / block))
ss = np.zeros((B_draw, len(top16)))
done = 0; chunk = 100
all_scores = []
while done < B_draw:
    m = min(chunk, B_draw - done)
    starts = rng.integers(T, size=(m, nb))
    ids = ((starts[:, :, None] + np.arange(block)) % T).reshape(m, -1)[:, :T]
    y = yy[ids]                                            # (m, T, K)
    r_ = np.expm1(y)
    G = np.expm1(y.mean(1) * 365.25)                       # (m,K)
    S = np.sqrt(365) * r_.mean(1) / r_.std(1, ddof=1)
    csum = y.cumsum(1)
    runmax = np.maximum(0.0, np.maximum.accumulate(csum, 1))
    # drawdown series -> D and duration
    ddv = csum - runmax                                    # <=0 log dd
    D = -np.expm1(ddv.min(1))                              # (m,K)
    # duration: longest run since last time dd>=0 (log)
    atpeak = (ddv >= -1e-12)
    pos = np.where(atpeak, np.arange(T)[None, :, None], 0)
    lastpeak = np.maximum.accumulate(pos, axis=1)
    dur = (np.arange(T)[None, :, None] - lastpeak).max(1)  # (m,K)
    dur = np.maximum(dur, 1)
    rec = np.expm1(y[:, -nrec:].sum(1))                    # recent approx (last nrec sampled days)
    cl = lambda v: np.clip(np.nan_to_num(v), 0, 1)
    growth = 20 * cl(G / 0.60)
    ddpts = np.where(D > 0, 20 * cl(0.20 / np.maximum(D, 1e-9)), np.where(G > 0, 20.0, 0.0))
    shp = 15 * cl(S / 1.8)
    cal = 10 * cl((G / np.maximum(D, 1e-9)) / 3.0)
    recp = 10 * cl(rec / 0.25)
    recov = 5 * cl(300.0 / dur)
    ret = 5 * cl(frozen_R[None, :] / 0.95)
    costp = (5.0 / 3.0) * np.sum(cl(ratio_cost[None, :, :]), 2)
    statp = 2 * (loG_pos[None, :] > 0) + 3 * (p_v7_sig[None, :] > 0)
    scores = growth + ddpts + shp + cal + recp + recov + ret + costp + statp + 2.0
    all_scores.append(scores)
    done += m
scores_all = np.vstack(all_scores)
pd.DataFrame(scores_all, columns=top16).to_csv(OUT / "score_bootstrap_top16.csv", index=False)
sb = {}
fzk = top16.index("FZblend")
for k, m_ in enumerate(top16):
    sb[m_] = dict(score_q025=float(np.quantile(scores_all[:, k], .025)), score_q50=float(np.median(scores_all[:, k])),
                  score_q975=float(np.quantile(scores_all[:, k], .975)), P_ge90=float(np.mean(scores_all[:, k] >= 90)),
                  P_top1=float(np.mean(np.argmax(scores_all, 1) == k)))
bs = pd.DataFrame(sb).T.sort_values("score_q50", ascending=False)
bs.to_csv(OUT / "score_bootstrap_summary.csv")
print("\nbootstrap score (block20 B=2000, top16; R/stats frozen):\n", bs.round(3).to_string())
print("  P(FZblend #1 among 16):", sb["FZblend"]["P_top1"], "| P(FZblend>=90):", sb["FZblend"]["P_ge90"])

# --- sensitivity 6: sub-period re-scoring (no stress, all 113): pre-ETF vs ETF-window vs 2025+
def sub_metrics(mask, tag):
    mm = metrics(r_ref[mask], names)
    mm["recent"] = (1 + r_ref[mask][(idx[mask] >= "2025-01-01")]).prod(0) - 1 if (idx[mask] >= "2025-01-01").any() else mm["total"]
    it = item_frac(pd.DataFrame({"G": mm.G, "D": mm.D, "S": mm.S, "Calmar": mm.Calmar, "recent": mm.recent,
                                 "duration": mm.duration, "R": models.R, "g25": models.g25, "g50": models.g50,
                                 "delay": models.delay, "loG": models.loG, "p_V7_20": models.p_V7_20,
                                 "err": pd.Series(0, index=names)}))
    # renormalize excluding cost & stats & replay which used full-period inputs? keep simple: use only core 7 items
    core_w = w_base[["growth", "dd", "sharpe", "calmar", "recent", "recovery", "retention"]]
    s = it[core_w.index] @ core_w
    s = s / core_w.sum() * 100
    return pd.DataFrame({"G": mm.G, "D": mm.D, "S": mm.S, "core_score_100": s,
                         "rank_G": mm.G.rank(ascending=False), "rank_S": mm.S.rank(ascending=False)}).assign(rank_score=lambda d: d.core_score_100.rank(ascending=False))

sub = {}
for tag, mk in [("preETF_2022-10_to_2024-08", idx < "2024-09-01"),
                ("ETF_2024-09_to_2026-12", idx >= "2024-09-01"),
                ("recent_2025+", idx >= "2025-01-01")]:
    sm = sub_metrics(mk, tag); sub[tag] = sm
    top5 = sm.sort_values("core_score_100", ascending=False).head(8)
    print(f"\n{tag}: rows={int(mk.sum())} FZblend: G={sm.loc['FZblend','G']:.4f} S={sm.loc['FZblend','S']:.3f} "
          f"score={sm.loc['FZblend','core_score_100']:.1f} rank={int(sm.loc['FZblend','rank_score'])}")
    print(top5[["G", "D", "S", "core_score_100"]].round(3).to_string())
    print("   FZ:", sm.loc["FZ", ["G", "D", "S", "core_score_100"]].round(3).to_dict())
    sm.to_csv(OUT / f"subperiod_{tag}.csv")
(HERE / "out/score_sensitivity.json").write_text(json.dumps(dict(dirichlet=rnd, loo=loo.to_dict("records")), indent=1, default=str))
print("elapsed", round(time.time() - t0, 1))
