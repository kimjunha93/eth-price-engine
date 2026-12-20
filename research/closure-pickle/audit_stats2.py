# -*- coding: utf-8 -*-
"""C. Paired bootstrap, DSR/CSCV/folds, score sensitivity, bootstrap of score, secondary venue/lag."""
import json, time
from itertools import combinations
import numpy as np
import pandas as pd
from scipy.stats import norm as gaussian, skew, kurtosis

from indep_engine import (build_features, simulate, metrics, curves, read_models, COINS, HERE, CLOSURE,
                          RESEARCH, YEAR_DAYS, growth, sharpe, score_table, episodes)
from models_indep import build_configs
from models_exotic import build_exotic

OUT = HERE / "out"
cur = curves(); models = read_models(); idx = cur.index; names = list(cur.columns)
r_ref = np.vstack([cur.to_numpy(float)[:1] / 1e7 - 1.0, cur.to_numpy(float)[1:] / cur.to_numpy(float)[:-1] - 1.0])
r_own = np.load(OUT / "own_daily_returns.npy")
T = len(idx)
t0 = time.time()

F = build_features("bithumb")
cfg = build_configs(F); cfg.update(build_exotic(F)); cfg = {k: cfg[k] for k in names}
# frozen FZ2027-1 original allocation (sequential order) daily returns
z_ord = simulate(F, {"FZ": cfg["FZ"]}, mode="order")
r_fz_order = z_ord["r"][:, 0]
print("FZ order-mode G:", growth(r_fz_order[:, None])[0], "vs identical_order FZ:", pd.read_csv(CLOSURE / "results/identical_order.csv", index_col=0).loc["FZ", "G"])

# ---------------------------------------------------------------- 1. paired circular block bootstrap (own)
def paired_boot(rA, rB, block=20, B=10000, seed=20261220):
    """Same-index circular block resampling of two series (A - B)."""
    rng = np.random.default_rng(seed)
    n = len(rA); nb = int(np.ceil(n / block))
    yA = np.log1p(rA); yB = np.log1p(rB)
    dG = np.empty(B); dS = np.empty(B); dMDD = np.empty(B); gA = np.empty(B); gB = np.empty(B)
    chunk = 200
    done = 0
    while done < B:
        m = min(chunk, B - done)
        starts = rng.integers(n, size=(m, nb))
        ids = ((starts[:, :, None] + np.arange(block)) % n).reshape(m, -1)[:, :n]
        a = rA[ids]; b = rB[ids]
        ga = np.expm1(yA[ids].mean(1) * 365.25); gb = np.expm1(yB[ids].mean(1) * 365.25)
        sa = np.sqrt(365) * a.mean(1) / a.std(1, ddof=1); sb = np.sqrt(365) * b.mean(1) / b.std(1, ddof=1)
        pa = np.log1p(a).cumsum(1); pb = np.log1p(b).cumsum(1)
        dda = np.expm1((pa - np.maximum(0, np.maximum.accumulate(pa, 1))).min(1))
        ddb = np.expm1((pb - np.maximum(0, np.maximum.accumulate(pb, 1))).min(1))
        dG[done:done + m] = ga - gb; dS[done:done + m] = sa - sb; dMDD[done:done + m] = dda - ddb
        gA[done:done + m] = ga; gB[done:done + m] = gb
        done += m
    return dict(dG=dG, dS=dS, dMDD=dMDD, gA=gA, gB=gB)

def summarize(d, tag):
    q = lambda x: np.quantile(x, [.025, .5, .975]).tolist()
    return dict(comparison=tag, dG_mean=float(d["dG"].mean()), dG_lo=float(q(d["dG"])[0]), dG_hi=float(q(d["dG"])[2]),
                p_dG_le0=float((d["dG"] <= 0).mean()),
                dS_mean=float(d["dS"].mean()), dS_lo=float(q(d["dS"])[0]), dS_hi=float(q(d["dS"])[2]),
                p_dS_le0=float((d["dS"] <= 0).mean()),
                dMDD_mean=float(d["dMDD"].mean()), dMDD_lo=float(q(d["dMDD"])[0]), dMDD_hi=float(q(d["dMDD"])[2]),
                p_dMDD_ge0=float((d["dMDD"] >= 0).mean()),
                p_A_dd_gt20=float((d["gA"] < 0).mean()))

rows = []
pairs = [("FZblend", "FZ"), ("FZblend", "Ensemble"), ("FZblend", "BTCflow"), ("FZblend", "Both"),
         ("FZ", "V7"), ("FZblend", "V7"), ("Ensemble", "FZ"), ("BTCflow", "FZ")]
for a, b in pairs:
    rr = paired_boot(r_own[:, names.index(a)], r_own[:, names.index(b)], 20, 10000, 20261220)
    rows.append(summarize(rr, f"{a} - {b} | b20 own"))
    if (a, b) == ("FZblend", "FZ"):
        for blk in (10, 60):
            rows.append(summarize(paired_boot(r_own[:, names.index(a)], r_own[:, names.index(b)], blk, 10000, 20261220),
                                  f"{a} - {b} | b{blk} own"))
# frozen FZ2027-1 original allocation comparison
a = r_own[:, names.index("FZblend")]
for a_name, a_ser in [("FZblend", a), ("FZ", r_own[:, names.index("FZ")])]:
    rr = paired_boot(a_ser, r_fz_order, 20, 10000, 20261220)
    rows.append(summarize(rr, f"{a_name} - FZorder(frozen FZ2027-1, flat) | b20 own"))
pb = pd.DataFrame(rows)
pb.to_csv(OUT / "paired_boot_own.csv", index=False)
print(pb[["comparison", "dG_mean", "dG_lo", "dG_hi", "p_dG_le0", "dS_mean", "dS_lo", "dS_hi", "dMDD_mean", "dMDD_lo", "dMDD_hi"]].round(4).to_string())

# ---------------------------------------------------------------- 2. DSR / CSCV / folds
def sr(r): return np.sqrt(365) * r.mean(0) / r.std(0, ddof=1).clip(1e-15)
d = sr(r_own) / np.sqrt(365)
den = np.sqrt(np.maximum(1e-15, 1 - skew(r_own, axis=0) * d + (kurtosis(r_own, axis=0, fisher=False) - 1) * d * d / 4))
def ds(n):
    k = d.std(ddof=1) * (0.422784335 * gaussian.ppf(1 - 1 / n) + 0.577215665 * gaussian.ppf(1 - 1 / (n * np.e)))
    return gaussian.cdf((d - k) * np.sqrt(len(r_own) - 1) / den)
DSR = ds(len(names)); DSRw = ds(len(names) + 1630)
dd_ = pd.DataFrame({"DSR_own": DSR, "DSR_ref": models.DSR, "DSRwide_own": DSRw, "DSRwide_ref": models.DSRwide}, index=names)
print("DSR max diff:", (dd_.DSR_own - dd_.DSR_ref).abs().max(), (dd_.DSRwide_own - dd_.DSRwide_ref).abs().max(),
      "| DSR>0.95 count:", int((models.DSR > .95).sum()), "DSRwide>0.95:", int((models.DSRwide > .95).sum()),
      "| max DSR:", models.DSR.max(), models.DSR.idxmax(), "| FZblend DSR:", models.loc["FZblend", ["DSR", "DSRwide"]].tolist())
# CSCV PBO
ids = np.arange(T); groups = np.array_split(ids, 8); recs = []
for sub in combinations(range(8), 4):
    tr = np.concatenate([groups[k] for k in sub]); te = np.setdiff1d(ids, tr)
    j = sr(r_own[tr]).argmax(); v = sr(r_own[te])
    rank = ((v < v[j]).sum() + 0.5 * (v == v[j]).sum()) / len(names)
    recs.append([str(sub), names[j], v[j], rank])
cscv = pd.DataFrame(recs, columns=["train", "winner", "testSharpe", "testRank"])
pbo = float(np.mean(cscv.testRank <= .5))
cscv_ref = pd.read_csv(CLOSURE / "results/cscv.csv", index_col=0)
print("PBO own:", pbo, "ref:", float(np.mean(cscv_ref.testRank <= .5)), "| winner match:", int((cscv.winner == cscv_ref.winner).sum()), "/70")
# FZblend's own testRank distribution in CSCV
print("  FZblend never chosen as in-sample winner:", int((cscv.winner == "FZblend").sum()))
# folds
fold_rows = []
for tag in ["expanding", "rolling365", "purged20"]:
    for yr in [2024, 2025, 2026]:
        test = ids[idx.year == yr]; train = ids[ids < test[0]]
        if tag == "rolling365": train = train[-365:]
        if tag == "purged20": train = ids[(ids < test[0] - 20) | (ids > test[-1] + 20)]
        j = sr(r_own[train]).argmax()
        fold_rows.append([tag, yr, names[j], sr(r_own[train])[j], sr(r_own[test])[j], np.prod(1 + r_own[test, j]) - 1])
folds = pd.DataFrame(fold_rows, columns=["design", "year", "model", "trainS", "testS", "testTotal"])
folds_ref = pd.read_csv(CLOSURE / "results/folds.csv", index_col=0)
print("folds match models:", (folds.model == folds_ref.model).all(), "| testS diff:", (folds.testS - folds_ref.testS).abs().max())
print(folds.to_string(float_format=lambda x: f"{x:.3f}"))

# ---------------------------------------------------------------- 3. archived conditional tables verification
def recompute(rows_mask, name):
    m = metrics(r_ref[rows_mask], names)
    ref = pd.read_csv(CLOSURE / f"results/{name}.csv", index_col=0)
    return max(abs(m.G - ref.loc[names, "G"]).max(), abs(m.D - ref.loc[names, "D"]).max(), abs(m.S - ref.loc[names, "S"]).max())
print("ETF.csv diff:", recompute((idx >= "2024-09-01"), "ETF"), "| recent.csv:", recompute(idx >= "2025-01-01", "recent"))
F_ = build_features("bithumb")
Hd = pd.Series(F_["H"][2:-1, 0], index=idx)
mask_up = Hd.values.astype(bool)
mask_down = (~F_["A"][2:-1, 0].astype(bool)); mask_mixed = (~mask_down) & (~mask_up)
for nm, mk in [("up", mask_up), ("down", mask_down), ("mixed", mask_mixed)]:
    print(nm, "rows", int(mk.sum()), "diff", recompute(mk, nm))
# cashmatch
exp_min = models.loc[["V7", "D", "FZ", "Dgate", "Hybrid"], "exposure"].min()
cm = metrics(r_ref * np.minimum(1, exp_min / models.exposure.values), names)
cm_ref = pd.read_csv(CLOSURE / "results/cashmatch.csv", index_col=0)
print("cashmatch diff:", abs(cm.G - cm_ref.loc[names, "G"]).max(), "| exposure min:", exp_min)

# ---------------------------------------------------------------- 4. secondary venue / lag / blend
def make_gates(Fx, etf_lag=2, fng_lag=1):
    return Fx

# bithumb lag & blend variants for FZ/FZblend; upbit venue
sec_ref = pd.read_csv(CLOSURE / "results/secondary.csv")
sec_rows = []
def simple_cfg(Fx, kind, blend=0.5, etf_lag=2, fng_lag=1):
    S = Fx["S"]; W = Fx["W"]; A = Fx["A"][:, 0]; E = Fx["E"][:, 0]; Fg = Fx["F"][:, 0]
    n = len(Fx["si"])
    if kind == "V7":
        return dict(w=np.full((n, 10), .1), sig=S.copy(), ent=np.ones((n, 10), bool), scale=1.0, slot=True)
    if kind == "FZ":
        return dict(w=np.full((n, 10), .1), sig=(S & E[:, None]), ent=np.broadcast_to(Fg[:, None], (n, 10)).copy(),
                    scale=1.0, slot=True)
    if kind == "FZblend":
        return dict(w=blend * W + (1 - blend) / 10, sig=(S & E[:, None]), ent=np.broadcast_to(Fg[:, None], (n, 10)).copy(),
                    scale=1.0)

def run_venue(venue, etf_lag):
    Fx = build_features(venue, etf_lag=etf_lag, fng_lag=max(1, etf_lag - 1) if venue != "bithumb" or etf_lag > 2 else 1)
    # for bithumb keep FNG lag 1 as in reference for all lags? reference alt(): lag applies to ETF, sentiment lag fixed 1
    return Fx

def venue_variant(venue, kind, etf_lag=2, blend=0.5):
    Fx = build_features(venue, etf_lag=etf_lag, fng_lag=1)
    c = simple_cfg(Fx, kind, blend)
    z = simulate(Fx, {"m": c})
    r = z["r"][:, 0]
    n = np.r_[1, 1 + r]; n = np.cumprod(np.r_[1, 1 + r])
    return dict(G=float(np.expm1(np.log1p(r).mean() * 365.25)), MDD=float((n / np.maximum.accumulate(n) - 1).min()),
                S=float(np.sqrt(365) * r.mean() / r.std(ddof=1)))

for venue in ["bithumb", "upbit"]:
    for kind in ["V7", "FZ", "FZblend"]:
        lags = [2] if kind == "V7" else [1, 2, 3, 4]
        for lag in lags:
            if kind == "V7" and lag == 2:
                v = venue_variant(venue, "V7", 2, 0.5)
                sec_rows.append(dict(venue=venue, model=kind, lag=lag, blend=.5, **v))
            elif kind != "V7":
                v = venue_variant(venue, kind, lag, 0.5)
                sec_rows.append(dict(venue=venue, model=kind, lag=lag, blend=.5, **v))
        if kind == "FZblend":
            for bl in [0.25, 0.75]:
                v = venue_variant(venue, "FZblend", 2, bl)
                sec_rows.append(dict(venue=venue, model="FZblend", lag=2, blend=bl, **v))
sec_own = pd.DataFrame(sec_rows)
mg = sec_own.merge(sec_ref, on=["venue", "model", "lag", "downsideMix"] if "downsideMix" in sec_ref.columns else None, how="left") if False else None
# compare with ref by keys (ref col 'downsideMix' = blend)
sec_own_r = sec_own.rename(columns={"blend": "downsideMix"})
cmp_sec = sec_own_r.merge(sec_ref, on=["venue", "model", "lag", "downsideMix"], suffixes=("_own", "_ref"))
for c_ in ["G", "MDD", "S"]:
    cmp_sec["d_" + c_] = cmp_sec[c_ + "_own"] - cmp_sec[c_ + "_ref"]
print("secondary rows matched:", len(cmp_sec), "of", len(sec_ref), "| max |dG|", cmp_sec.d_G.abs().max(),
      "| max |dMDD|", cmp_sec.d_MDD.abs().max(), "| max |dS|", cmp_sec.d_S.abs().max())
cmp_sec.to_csv(OUT / "secondary_repro.csv", index=False)

print("elapsed", round(time.time() - t0, 1))
