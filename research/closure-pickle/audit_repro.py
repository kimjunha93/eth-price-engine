# -*- coding: utf-8 -*-
"""A. Full 113-model reproduction, ledger replay, metric/score recomputation, stress, order-start."""
import json, time
from pathlib import Path
import numpy as np
import pandas as pd

from indep_engine import (build_features, simulate, metrics, score_table, curves, read_models,
                          verify_input_hashes, episodes, COINS, HERE, CLOSURE, RESEARCH, YEAR_DAYS, growth, sharpe)
from models_indep import build_configs, EXOTIC
from models_exotic import build_exotic

OUT = HERE / "out"
OUT.mkdir(exist_ok=True)
t0 = time.time()

# ---------- 0. hashes & data integrity
h = verify_input_hashes()
h.to_csv(OUT / "input_hashes.csv", index=False)
print("hashes ok", h.ok.all())

F = build_features("bithumb")
cur = curves()
models = read_models()
idx = F["idx"]; T = len(idx)
assert list(cur.index) == list(idx)

cfg = build_configs(F)
cfg.update(build_exotic(F))
names = list(cur.columns)
assert set(names) == set(cfg), (set(names) ^ set(cfg))
cfg = {k: cfg[k] for k in names}
print("models:", len(names), "exotic included:", all(k in cfg for k in EXOTIC))

# ---------- 1. simulate all 113 (prop), record orders + pn
z = simulate(F, cfg, bp=9, delay=0, mode="prop", need_pn=True, need_orders=True)
r = z["r"]
r_ref = np.vstack([cur.to_numpy(float)[:1] / 1e7 - 1.0,
                   cur.to_numpy(float)[1:] / cur.to_numpy(float)[:-1] - 1.0])
curve_err = np.abs(z["curve"] - cur.to_numpy(float) / 1e7).max(0)
ret_err = np.abs(r - r_ref).max(0)
simcmp = pd.DataFrame({"curve_err": curve_err, "ret_err": ret_err}, index=names)
simcmp.to_csv(OUT / "repro_113_sim_vs_curve.csv")
print("113 sim: max curve err", curve_err.max(), "max ret err", ret_err.max())

# ---------- 2. replay archived orders.npz for all 113
o_arr = np.load(CLOSURE / "results/orders.npz", allow_pickle=False)
oday, omod, ocoin, ogross = o_arr["day"], o_arr["model"], o_arr["coin"], o_arr["gross"]
print("archived orders:", len(ogross), "min/max day:", oday.min(), oday.max())
B9, L9 = 1.0004 * 1.0005, 0.9996 * 0.9995
assert abs(B9 - 1.0009002) < 1e-12 and abs(L9 - 0.9991002) < 1e-12
op = F["o"][3:]; cl = F["c"][3:]
cash = np.ones(len(names)); qty = np.zeros((len(names), 10))
eq = np.zeros((T, len(names)))
mincash = np.ones(len(names))
# group orders by day for speed
order_by_day = {}
for d_, m_, k_, g_ in zip(oday.tolist(), omod.tolist(), ocoin.tolist(), ogross.tolist()):
    order_by_day.setdefault(d_, []).append((m_, k_, g_))
turn = np.zeros(len(names)); cnt = np.zeros(len(names), int)
for i in range(T):
    prev_eq = eq[i - 1] if i > 0 else np.ones(len(names))
    for m_, k_, g_ in order_by_day.get(i, []):
        w = g_ / 1e7
        if w > 0:
            cash[m_] -= w * B9
        else:
            cash[m_] += (-w) * L9
        qty[m_, k_] += w / op[i, k_]
        turn[m_] += abs(w) / prev_eq[m_]
        cnt[m_] += 1
    mv = (qty * cl[i]).sum(1)
    eq[i] = cash + mv
    mincash = np.minimum(mincash, cash)
replay_err = np.abs(eq / (cur.to_numpy(float) / 1e7) - 1).max(0)
led = pd.DataFrame({"replay_rel_err": replay_err, "min_cash": mincash,
                    "orders_from_npz": cnt, "turnover_recalc": turn * 365.25 / T,
                    "orders_models_csv": models["orders"].values,
                    "turnover_models_csv": models["turnover"].values}, index=names)
led["order_count_match"] = led.orders_from_npz == led.orders_models_csv
led["turnover_diff"] = led.turnover_recalc - led.turnover_models_csv
led.to_csv(OUT / "replay_113.csv")
print("replay: max rel err", replay_err.max(), "min cash", mincash.min(),
      "orders total", int(cnt.sum()), "count match all:", bool(led.order_count_match.all()),
      "turnover diff max", led.turnover_diff.abs().max())

# ---------- 3. metrics from archived curve.csv, compared with models.csv
m = metrics(r_ref, names)
m["err"] = 0.0
m["recent"] = (1 + r_ref[idx.year >= 2025]).prod(0) - 1
# R from episodes.csv (archived) and recomputed from our own pn
ep = episodes()
R_arch = ep.sum(0) / ep.iloc[:, 0].sum()
# own episodes from our simulation pn
Ssig = cfg["V7"]["sig"][2:-1].astype(bool)          # same slice as study.tail
events = []
for k in range(10):
    arr = np.diff(np.r_[0, Ssig[:, k] * 1])
    for i_, j_ in zip(np.flatnonzero(arr == 1), np.flatnonzero(arr == -1)):
        events.append((op[j_, k] / op[i_, k] - 1.0, k, i_, j_))
top = sorted(events, reverse=True)[: int(np.ceil(len(events) * 0.03))]
vals = np.array([z["pn"][i_:j_ + 1, :, k_].sum(0) for _, k_, i_, j_ in top])
R_own = vals.sum(0) / vals[:, 0].sum()
ep_own = pd.DataFrame(vals, index=[f"{COINS[k_]}_{idx[i_].date()}_{idx[j_].date()}" for _, k_, i_, j_ in top],
                      columns=names)
ep_diff = np.abs(ep_own.to_numpy() - ep.to_numpy(float)).max()
print("episodes:", len(events), "top", len(top), "episode value max diff", ep_diff,
      "R diff arch vs own", np.abs(R_arch.values - R_own).max())
m["R"] = R_own
m["exposure"] = z["ex"].mean(0)
m["overDays"] = (z["over"] > 1 + 1e-9).sum(0)
m["total"] = (1 + r_ref).prod(0) - 1
df = m.join(pd.DataFrame({"G_ref": models.G, "D_ref": models.D, "S_ref": models.S, "Calmar_ref": models.Calmar,
                          "duration_ref": models.duration, "total_ref": models.total, "recent_ref": models.recent,
                          "R_ref": models.R, "exposure_ref": models.exposure, "overDays_ref": models.overDays},
                         index=names))
for c_ in ["G", "D", "S", "Calmar", "duration", "total", "recent", "R", "exposure"]:
    df["d_" + c_] = df[c_] - df[c_ + "_ref"]
df["d_overDays"] = df.overDays - df.overDays_ref
df[["d_G", "d_D", "d_S", "d_Calmar", "d_duration", "d_total", "d_recent", "d_R", "d_exposure", "d_overDays"]].describe().to_csv(OUT / "metrics_recompute_diff_summary.csv")
print("metric diffs max abs:\n", df[[c for c in df.columns if c.startswith("d_")]].abs().max().to_string())
print("overDays (target sum >1) by model:", df.loc[df.overDays > 0, ["overDays", "overDays_ref"]].T.to_string() if (df.overDays > 0).any() else "none")
print("max over target:", {names[k]: round(float(z['over'][:, k].max()), 4) for k in range(len(names)) if z['over'][:, k].max() > 1 + 1e-9})

# ---------- 4. stress with independent engine
stress = {}
for tag, bp, delay in [("g25", 25, 0), ("g50", 50, 0), ("delay", 9, 1), ("delay2", 9, 2)]:
    zz = simulate(F, cfg, bp=bp, delay=delay, mode="prop")
    stress[tag] = growth(zz["r"])
st = pd.DataFrame(stress, index=names)
for tag in ["g25", "g50", "delay", "delay2"]:
    st["d_" + tag] = st[tag] - models[tag]
st.to_csv(OUT / "stress_repro.csv")
print("stress max abs diff:", st[[c for c in st.columns if c.startswith("d_")]].abs().max().to_string())

# ---------- 5. identical_order mode (legacy sequential allocation) for the 10 basic models
basic = ["V7", "Equal", "D", "FZ", "T9", "T10", "Dgate", "Hybrid", "BuyHold", "BTC_hold"]
zold = simulate(F, {k: cfg[k] for k in basic}, mode="order")
mo = metrics(zold["r"], basic)
io = pd.read_csv(CLOSURE / "results/identical_order.csv", index_col=0)
cmp_io = pd.DataFrame({"G_own": mo.G, "G_ref": io.G, "dG": mo.G - io.G,
                       "S_own": mo.S, "S_ref": io.S, "dS": mo.S - io.S,
                       "D_own": mo.D, "D_ref": io.D, "dD": mo.D - io.D})
cmp_io.to_csv(OUT / "identical_order_repro.csv")
print("identical_order max |dG|", cmp_io.dG.abs().max(), "|dS|", cmp_io.dS.abs().max())

# ---------- 6. score table from independently recomputed metrics
# need loG, p_V7_20, err for score; loG/p come from bootstrap (audit_stats) — here fill from archived later
score_inputs = pd.DataFrame({"G": m.G, "D": m.D, "S": m.S, "Calmar": m.Calmar, "duration": m.duration,
                             "recent": m.recent, "R": m.R, "g25": st.g25, "g50": st.g50, "delay": st.delay,
                             "loG": models.loG, "p_V7_20": models.p_V7_20, "err": replay_err * 0 + 1e-12}, index=names)
pts = score_table(score_inputs)
pts_ref = pd.read_csv(CLOSURE / "results/points.csv", index_col=0)
pjoin = pd.DataFrame({"score_own": pts.score, "score_ref": pts_ref.score, "d": pts.score - pts_ref.score,
                      "noCalmar_own": pts.noCalmar, "noCalmar_ref": pts_ref.noCalmar})
pjoin.to_csv(OUT / "score_recompute_113.csv")
print("score max abs diff:", pjoin.d.abs().max(), "FZblend:", pjoin.loc["FZblend"].to_dict())
print("rank top10 own:\n", pts.sort_values("score", ascending=False)[["growth", "dd", "sharpe", "calmar", "recent", "recovery", "retention", "cost", "stats", "replay", "score"]].head(10).round(3).to_string())

# save own metrics table for later
m.to_csv(OUT / "metrics_own_113.csv")
np.save(OUT / "own_daily_returns.npy", r)
np.save(OUT / "own_gross_orders.npy", z["buy"] - z["sell"])
rot = ogross[omod == names.index("Rotation")]
print("Rotation smallest |gross| (KRW):", np.sort(np.abs(rot))[:3], "count<=1e-5:", int((np.abs(rot) <= 1e-5).sum()))
print("elapsed", round(time.time() - t0, 1))
