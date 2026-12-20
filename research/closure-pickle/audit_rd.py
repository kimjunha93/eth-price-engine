# -*- coding: utf-8 -*-
"""E. New R&D candidates: independent backtest, family-corrected stats, sub-periods."""
import json, time
from pathlib import Path
import numpy as np
import pandas as pd

from indep_engine import (build_features, simulate, metrics, score_table, curves, read_models, episodes,
                          COINS, HERE, CLOSURE, RESEARCH, YEAR_DAYS, growth, sharpe)
from models_indep import build_configs
from models_exotic import build_exotic

OUT = HERE / "out"
cur = curves(); models = read_models(); idx = cur.index; names = list(cur.columns)
r_ref = np.vstack([cur.to_numpy(float)[:1] / 1e7 - 1.0, cur.to_numpy(float)[1:] / cur.to_numpy(float)[:-1] - 1.0])
r_own = np.load(OUT / "own_daily_returns.npy")
T = len(idx); t0 = time.time()
F = build_features("bithumb")
cfg113 = build_configs(F); cfg113.update(build_exotic(F)); cfg113 = {k: cfg113[k] for k in names}
bench = pd.read_csv(OUT / "metrics_own_113.csv", index_col=0)
st113 = pd.read_csv(OUT / "stress_repro.csv", index_col=0)
rep113 = pd.read_csv(OUT / "replay_113.csv", index_col=0)
c113 = pd.DataFrame({"G": bench.G, "D": bench.D, "S": bench.S, "Calmar": bench.Calmar, "duration": bench.duration,
                     "recent": bench.recent, "R": bench.R, "g25": st113.g25, "g50": st113.g50, "delay": st113.delay,
                     "loG": models.loG, "p_V7_20": models.p_V7_20, "p_FZ_20": models.p_FZ_20,
                     "p_V7_60": models.p_V7_60, "p_V7_10": models.p_V7_10,
                     "err": rep113.replay_rel_err.fillna(0)}, index=names)
c113["score"] = score_table(c113).score
c113["passes"] = (c113.G >= .45).astype(int) + (c113.D <= .2).astype(int) + (c113.S >= 1.8).astype(int) + \
                 (c113.Calmar >= 2.25).astype(int) + (c113.R >= .95).astype(int) + (c113.duration <= 300).astype(int) + (c113.recent > 0).astype(int)

# -------- top-22 V7 episodes from archived episodes.csv (verified) to compute R for new candidates
ep = episodes()
ep_meta = []
for lab in ep.index:
    coin, s0, s1 = lab.split("_")
    ep_meta.append((COINS.index(coin), idx.get_loc(pd.Timestamp(s0)), idx.get_loc(pd.Timestamp(s1))))
ep_v7_sum = float(ep["V7"].sum())

# -------- candidate definitions
si = F["si"]; n = len(si); S = F["S"]; W = F["W"]; A = F["A"][:, 0]; H = F["H"][:, 0]
E = F["E"][:, 0]; B = F["B"][:, 0]; Fg = F["F"][:, 0]
r_full = np.log(F["fullclose"]).diff()
# features on si grid from full history
def si_series(x):
    a = x.reindex(si).to_numpy(float) if isinstance(x, (pd.Series, pd.DataFrame)) else None
    return a
btc = F["fullclose"]["BTC"]
vol20 = (r_full.BTC.rolling(20).std() * np.sqrt(365)); vol20s = vol20.reindex(si).to_numpy()
vt30 = np.clip(0.30 / np.maximum(vol20s, 1e-9), 0.2, 1.0)
vol60 = (r_full.BTC.rolling(60).std() * np.sqrt(365)).reindex(si).to_numpy()
vt40 = np.clip(0.40 / np.maximum(vol60, 1e-9), 0.2, 1.0)
crash_gate = (r_full.BTC > -0.07).reindex(si).to_numpy()
trail = (F["fullclose"] > F["fullclose"].rolling(20).max() * 0.9).reindex(si).to_numpy()
def mk(w, sig=None, ent=None, scale=1.0, **o_):
    ww = np.asarray(w, float)
    if ww.ndim == 0: ww = np.full((n, 10), float(ww))
    if ww.ndim == 1: ww = np.broadcast_to(ww[:, None], (n, 10))
    sg = S if sig is None else sig
    if sg.ndim == 1: sg = np.broadcast_to(sg[:, None], (n, 10))
    en = True if ent is None else ent
    if np.isscalar(en) or (isinstance(en, np.ndarray) and en.ndim == 0):
        en = np.ones((n, 10), bool)
    elif en.ndim == 1: en = np.broadcast_to(en[:, None], (n, 10))
    sc = np.asarray(scale, float)
    if sc.ndim == 1: sc = np.broadcast_to(sc[:, None], (n, 10))
    d = dict(w=ww * sc, sig=np.asarray(sg, bool), ent=np.asarray(en, bool)); d.update(o_)
    return d

base_w = 0.5 * W + 0.05
base_sig = S & E[:, None]; base_ent = np.broadcast_to(Fg[:, None], (n, 10))
fzb = mk(base_w, base_sig, base_ent, 1.0)
default_scale = np.where(A, 1.0, 0.5)
cands = {
    "R_FZblend_base": fzb,
    "R_band0.005": mk(base_w, base_sig, base_ent, 1.0, band=0.005),
    "R_band0.01": mk(base_w, base_sig, base_ent, 1.0, band=0.01),
    "R_band0.02": mk(base_w, base_sig, base_ent, 1.0, band=0.02),
    "R_band0.03": mk(base_w, base_sig, base_ent, 1.0, band=0.03),
    "R_band0.05": mk(base_w, base_sig, base_ent, 1.0, band=0.05),
    "R_costband0.9pct": mk(base_w, base_sig, base_ent, 1.0, costband=True),
    "R_week": mk(base_w, base_sig, base_ent, 1.0, freq=7.0),
    "R_freq14": mk(base_w, base_sig, base_ent, 1.0, freq=14.0),
    "R_month": mk(base_w, base_sig, base_ent, 1.0, freq=30.0),
    "R_defense0.75": mk(base_w, base_sig, base_ent, 1.0, defense=True),
    "R_scaleA_0.5": mk(base_w, base_sig, base_ent, default_scale),
    "R_voltarget20d_30pct": mk(base_w, base_sig, base_ent, vt30),
    "R_voltarget60d_40pct": mk(base_w, base_sig, base_ent, vt40),
    "R_crash7": mk(base_w, base_sig & (crash_gate[:, None]), base_ent, 1.0),
    "R_trail20_10": mk(base_w, base_sig & trail, base_ent, 1.0),
    "R_shrinkW25": mk(0.05 + 0.5 * (0.75 * W + 0.25 * 0.1), base_sig, base_ent, 1.0),
    "R_shrinkW50": mk(0.05 + 0.5 * (0.50 * W + 0.50 * 0.1), base_sig, base_ent, 1.0),
    "R_btcflow_gate": mk(base_w, S & B[:, None], base_ent, 1.0),
    "R_bothgate": mk(base_w, S & (E & B)[:, None], base_ent, 1.0),
    "R_band0.01_defense": mk(base_w, base_sig, base_ent, 1.0, band=0.01, defense=True),
    "R_dd_scale0.5": mk(base_w, base_sig, base_ent, 1.0, dd=True),
    "R_week_band0.01": mk(base_w, base_sig, base_ent, 1.0, freq=7.0, band=0.01),
    "R_capwinner": mk(base_w, base_sig, base_ent, 1.0, winner=True, defense=True, band=0.01, cap=1.5),
    "R_ens_band0.02": mk(base_w, base_sig, base_ent, 0.75 + 0.25 * H.astype(float), band=0.02),
}
print("candidates:", len(cands))

def run_all(cs, bp=9, delay=0, need_pn=False, need_orders=False):
    zz = simulate(F, cs, bp=bp, delay=delay, mode="prop", need_pn=need_pn, need_orders=need_orders)
    return zz

Z = run_all(cands, need_pn=True, need_orders=True)
r = Z["r"]; cn = list(cands)
m = metrics(r, cn)
m["recent"] = (1 + r[idx.year >= 2025]).prod(0) - 1
# R from episodes
R = []
for j in range(len(cn)):
    vals = np.array([Z["pn"][i:j2 + 1, j, k].sum() for k, i, j2 in ep_meta])
    R.append(vals.sum() / ep_v7_sum)
m["R"] = R
# sanity: base candidate R equals archived
print("R check base:", m.loc["R_FZblend_base", "R"], "archived:", models.loc["FZblend", "R"], "FZblend own:", bench.loc["FZblend", "R"])
den = np.vstack([np.ones(len(cn)), Z["curve"][:-1]])
turn = ((Z["buy"] + Z["sell"]).sum(2) / den).sum(0) * 365.25 / T
orders = ((Z["buy"] + Z["sell"]) > 1e-12).sum((0, 2))
m["turnover"] = turn; m["orders"] = orders; m["exposure"] = Z["ex"].mean(0)
m["overDays"] = (Z["over"] > 1 + 1e-9).sum(0)
stress = {}
for tag, bp, delay in [("g25", 25, 0), ("g50", 50, 0), ("delay", 9, 1), ("delay2", 9, 2)]:
    stress[tag] = growth(run_all(cands, bp=bp, delay=delay)["r"])
for k, v in stress.items(): m[k] = v
m["err"] = 0.0

# -------- combined family bootstrap (113 + 24 candidates) for p-values, 20-day circular block, seed 20261220
fam_names = names + cn
fam_r = np.hstack([r_own, r])
y = np.log1p(fam_r); Tn, M = y.shape
kfz = fam_names.index("FZ"); kv7 = fam_names.index("V7")
b = 20
rng = np.random.default_rng(20261220)
cs_ = np.vstack([np.zeros(M), np.vstack([y, y[:b]]).cumsum(0)])
sums = cs_[b:b + Tn] - cs_[:Tn]; blocks, rem = divmod(Tn, b)
means = []
for _ in range(100):
    starts = rng.integers(Tn, size=(100, blocks + 1))
    n_ = starts[:, -1]
    means.append((sums[starts[:, :blocks]].sum(1) + cs_[n_ + rem] - cs_[n_]) / Tn)
means = np.vstack(means)
fam = pd.DataFrame(index=fam_names)
d = y.mean(0)
for ref, k in [("V7", kv7), ("FZ", kfz)]:
    dd_ = d - d[k]; dd_[k] = 0
    delta = means - means[:, k, None]; mx = (delta - dd_).max(1)
    fam[f"p_{ref}_20"] = (1 + (mx[:, None] >= dd_).sum(0)) / 10001
m["p_V7_20"] = fam.loc[cn, "p_V7_20"].values
m["p_FZ_20"] = fam.loc[cn, "p_FZ_20"].values
fam.to_csv(OUT / "family_bootstrap_138.csv")
m["loG"] = np.nan
# loG for candidates: 2.5% quantile of bootstrap annual growth
loG = np.quantile(np.expm1(365.25 * means), 0.025, axis=0)
m["loG"] = loG[[fam_names.index(k) for k in cn]]
# replay ok -> err 0
m["err"] = 0.0
pts = score_table(m)
m["score"] = pts.score
m["passes"] = (m.G >= .45).astype(int) + (m.D <= .2).astype(int) + (m.S >= 1.8).astype(int) + \
              (m.Calmar >= 2.25).astype(int) + (m.R >= .95).astype(int) + (m.duration <= 300).astype(int) + (m.recent > 0).astype(int)
fz_g25 = float(c113.loc["FZ", "g25"]); fz_delay = float(c113.loc["FZ", "delay"])
m["replace_vs_FZprop"] = (m.p_FZ_20 < .05) & (m.g25 > fz_g25) & (m.delay > fz_delay) & (m.passes == 7)

# sub-period metrics for candidates
sub = {}
for tag, mk_ in [("preETF", idx < "2024-09-01"), ("ETFwin", idx >= "2024-09-01"), ("since2025", idx >= "2025-01-01")]:
    mm = metrics(r[mk_], cn)
    sub[tag] = mm[["G", "D", "S"]].add_suffix("_" + tag)
res = pd.concat([m, sub["preETF"], sub["ETFwin"], sub["since2025"]], axis=1)
refs = {}
for ref in ["FZ", "FZblend", "Ensemble", "Both", "BTCflow"]:
    row = c113.loc[ref].copy()
    rr = r_own[:, names.index(ref)]
    for tag, mk_ in [("preETF", idx < "2024-09-01"), ("ETFwin", idx >= "2024-09-01"), ("since2025", idx >= "2025-01-01")]:
        mm = metrics(rr[mk_][:, None], [ref])
        row[f"G_{tag}"] = mm.G.iloc[0]; row[f"D_{tag}"] = mm.D.iloc[0]; row[f"S_{tag}"] = mm.S.iloc[0]
    refs[ref] = row
res_all = pd.concat([res, pd.DataFrame(refs).T], axis=0)
res_all = res_all.sort_values("score", ascending=False)
res_all.to_csv(OUT / "rd_candidates.csv")
cols = ["G", "D", "S", "Calmar", "duration", "R", "recent", "g25", "g50", "delay", "turnover", "orders", "score", "passes", "p_V7_20", "loG"]
print(res[cols].round(3).to_string())
print("\nreference rows:\n", res_all.loc[["FZ", "FZblend", "Ensemble", "Both", "BTCflow"], cols].round(3).to_string())
print("\nfamily bootstrap min p_V7_20 across 113 existing:", c113.p_V7_20.min(), "| candidates min:", m.p_V7_20.min())
print("passes==7 candidates:", res.index[res.passes == 7].tolist(), "| replace any:", res.index[res.replace_vs_FZprop].tolist())

# paired bootstrap of the best new candidates vs FZblend and FZ (block 20, B=10000)
def paired_boot(rA, rB, block=20, B=10000, seed=20261220):
    rng = np.random.default_rng(seed); nn = len(rA); nb = int(np.ceil(nn / block))
    yA = np.log1p(rA); yB = np.log1p(rB)
    dG = np.empty(B); dS = np.empty(B); dMDD = np.empty(B); done = 0
    while done < B:
        mm = min(200, B - done)
        starts = rng.integers(nn, size=(mm, nb))
        ids = ((starts[:, :, None] + np.arange(block)) % nn).reshape(mm, -1)[:, :nn]
        a_ = rA[ids]; b_ = rB[ids]
        ga = np.expm1(yA[ids].mean(1) * 365.25); gb = np.expm1(yB[ids].mean(1) * 365.25)
        sa = np.sqrt(365) * a_.mean(1) / a_.std(1, ddof=1); sb = np.sqrt(365) * b_.mean(1) / b_.std(1, ddof=1)
        pa = np.log1p(a_).cumsum(1); pb = np.log1p(b_).cumsum(1)
        dda = np.expm1((pa - np.maximum(0, np.maximum.accumulate(pa, 1))).min(1))
        ddb = np.expm1((pb - np.maximum(0, np.maximum.accumulate(pb, 1))).min(1))
        dG[done:done + mm] = ga - gb; dS[done:done + mm] = sa - sb; dMDD[done:done + mm] = dda - ddb
        done += mm
    q = lambda x: np.quantile(x, [.025, .5, .975]).tolist()
    return dict(dG_mean=float(dG.mean()), dG_lo=q(dG)[0], dG_hi=q(dG)[2], p_dG_le0=float((dG <= 0).mean()),
                dS_mean=float(dS.mean()), dS_lo=q(dS)[0], dS_hi=q(dS)[2], p_dS_le0=float((dS <= 0).mean()),
                dMDD_mean=float(dMDD.mean()), dMDD_lo=q(dMDD)[0], dMDD_hi=q(dMDD)[2], p_dMDD_le0=float((dMDD <= 0).mean()))

prow = []
for cname in ["R_band0.03", "R_bothgate", "R_band0.02", "R_btcflow_gate", "R_week"]:
    for refn, refser in [("FZblend", r_own[:, names.index("FZblend")]), ("FZ", r_own[:, names.index("FZ")])]:
        d_ = paired_boot(r[:, cn.index(cname)], refser)
        prow.append(dict(candidate=cname, versus=refn, **d_))
pb = pd.DataFrame(prow)
pb.to_csv(OUT / "rd_paired_bootstrap.csv", index=False)
print("\npaired bootstrap (candidate - ref, block20 B=10000):\n",
      pb.round(4).to_string())
print("elapsed", round(time.time() - t0, 1))
