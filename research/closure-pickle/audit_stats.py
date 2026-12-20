# -*- coding: utf-8 -*-
"""B. Data integrity, lag checks, look-ahead tests, bootstrap replication, paired stats."""
import json, time
from pathlib import Path
import numpy as np
import pandas as pd

from indep_engine import (build_features, simulate, metrics, curves, read_models, COINS, HERE, CLOSURE,
                          RESEARCH, YEAR_DAYS, growth, sharpe)
from models_indep import build_configs
from models_exotic import build_exotic

OUT = HERE / "out"
OUT.mkdir(exist_ok=True)
t0 = time.time()
cur = curves(); models = read_models(); idx = cur.index; names = list(cur.columns)
r_ref = np.vstack([cur.to_numpy(float)[:1] / 1e7 - 1.0, cur.to_numpy(float)[1:] / cur.to_numpy(float)[:-1] - 1.0])
r_own = np.load(OUT / "own_daily_returns.npy")
print("own vs archived curve returns: max", np.abs(r_own - r_ref).max())

# ------------------------------------------------------------------ 1. data integrity
raw = pd.read_csv(RESEARCH / "v7-deep-audit/data/bithumb_daily.csv", parse_dates=["date"])
rawb = raw[(raw.date >= idx[0]) & (raw.date <= idx[-1])]
diag = {}
diag["window_rows"] = int(len(idx))
diag["window_days"] = int((idx[-1] - idx[0]).days + 1)
diag["window_calendar_gap_free"] = bool((pd.Series(idx).diff().dropna() == pd.Timedelta(days=1)).all())
diag["window_duplicates"] = int(rawb.duplicated(["date", "coin"]).sum())
diag["window_rows_per_coin"] = rawb.groupby("coin").size().to_dict()
diag["window_nan_close"] = int(rawb.close.isna().sum())
diag["window_ohlc_violations"] = int(((rawb.low > rawb[["open", "close"]].min(1)) |
                                      (rawb.high < rawb[["open", "close"]].max(1)) | (rawb.low <= 0)).sum())
diag["window_value_nan"] = int(rawb.value_quote.isna().sum())
full_dates = pd.DatetimeIndex(sorted(raw.date.unique()))
gaps = pd.Series(full_dates).diff().dropna()
diag["full_history_gaps_gt1d"] = [(str(full_dates[i]), int(gaps.iloc[i].days)) for i in np.flatnonzero(gaps > pd.Timedelta(days=1))]
diag["full_history_first_last"] = [str(full_dates[0].date()), str(full_dates[-1].date())]
# per-coin first date
diag["first_date_by_coin"] = raw.groupby("coin").date.min().dt.date.astype(str).to_dict()
etf = pd.read_csv(RESEARCH / "final-synthesis/data/etf_flows_eth.csv", parse_dates=["date"]).sort_values("date")
fng = pd.read_csv(RESEARCH / "final-synthesis/data/fng_daily.csv", parse_dates=["date"]).sort_values("date")
diag["etf_rows"] = len(etf); diag["etf_range"] = [str(etf.date.iloc[0].date()), str(etf.date.iloc[-1].date())]
diag["etf_dupes"] = int(etf.date.duplicated().sum()); diag["etf_nan"] = int(etf.total_net_flow_musd.isna().sum())
egap = etf.date.diff().dropna().dt.days
diag["etf_max_gap_days"] = int(egap.max()); diag["etf_gaps_gt10d"] = int((egap > 10).sum())
diag["fng_rows"] = len(fng); diag["fng_range"] = [str(fng.date.iloc[0].date()), str(fng.date.iloc[-1].date())]
diag["fng_dupes"] = int(fng.date.duplicated().sum()); diag["fng_nan"] = int(fng.value.isna().sum())
fgap = fng.date.diff().dropna().dt.days
diag["fng_max_gap_days"] = int(fgap.max())
diag["fng_gaps_gt1d_window"] = [(str(fng.date.iloc[i].date()), int(fgap.iloc[i - 1])) for i in np.flatnonzero((fgap > 1).to_numpy())
                                if fng.date.iloc[i] >= idx[0]]
# first grounded gate-active dates
F = build_features("bithumb")
si = F["si"]
e25 = pd.Series(F["e25"], index=si)
avail = e25.notna()
diag["etf25_first_available_si_date"] = str(avail[avail].index[0].date())
diag["etf25_first_available_idx_date"] = str(si[list(si).index(avail[avail].index[0]) + 3].date()) if False else str(avail[avail].index[0].date())
# signal date is si row j; execution at si row j+1; study curve row = j-2 -> date si[j].  so first signal date = avail date.
diag["etf25_unavailable_days_in_window"] = int((~avail & (si >= idx[0])).sum())
diag["etf25_blocked_days"] = int(((~avail) == False)[si >= idx[0]].sum())
# empirical observation age used by gates at each signal date
etf_idx = pd.DatetimeIndex(etf.date)
fng_idx = pd.DatetimeIndex(fng.date)
etf_dates_used = etf_idx[np.searchsorted(etf_idx, si - pd.Timedelta(days=2), side="right") - 1]
fng_dates_used = fng_idx[np.searchsorted(fng_idx, si - pd.Timedelta(days=1), side="right") - 1]
etf_age = (si - etf_dates_used).days
fng_age = (si - fng_dates_used).days
mask_avail = e25.notna().to_numpy()
diag["etf_obs_age_days_after_avail"] = dict(min=int(etf_age[mask_avail].min()), med=float(np.median(etf_age[mask_avail])),
                                             max=int(etf_age[mask_avail].max()))
diag["fng_obs_age_days_in_window"] = dict(min=int(fng_age[si >= idx[0]].min()), med=float(np.median(fng_age[si >= idx[0]])),
                                          max=int(fng_age[si >= idx[0]].max()))
diag["etf_gate_blocked_days_in_window"] = int(((e25 <= 0) & (si >= idx[0])).sum())
diag["fng_gate_blocked_days_in_window"] = int(((F["fg"] <= 15) & (si >= idx[0])).sum())
diag["fng_last_used_for_signal_2026-12-17"] = float(F["fg"][list(si).index(pd.Timestamp("2026-12-17"))])
# how many weekday rows in ETF are zero flow (US holidays)
zero_rows = etf[(etf.total_net_flow_musd == 0)]
diag["etf_zero_rows"] = int(len(zero_rows)); diag["etf_zero_examples"] = [str(d.date()) for d in zero_rows.date.head(5)]
# upbit
up = pd.read_csv(RESEARCH / "v7-deep-audit/data/upbit_daily.csv", parse_dates=["date"])
upw = up[(up.date >= idx[0]) & (up.date <= idx[-1])].groupby("coin").size().to_dict()
diag["upbit_window_rows_per_coin"] = upw
print(json.dumps(diag, ensure_ascii=False, indent=1, default=str)[:4000])
(HERE / "out/data_integrity.json").write_text(json.dumps(diag, ensure_ascii=False, indent=1, default=str))

# ------------------------------------------------------------------ 2. look-ahead: truncation tests
cfg = build_configs(F); cfg.update(build_exotic(F)); cfg = {k: cfg[k] for k in names}
test_models = ["V7", "FZ", "FZblend", "D", "Dgate", "Hybrid", "Ensemble", "BTCflow", "Both", "FZdaily", "T10", "HRP"]
la = {}
for cut in ["2024-06-30", "2025-06-30"]:
    cutd = pd.Timestamp(cut)
    Fc = build_features("bithumb", cutoff=cutd)
    # NaN -> 0 after the cutoff, only returns up to cutoff are compared
    for key in ["S", "A", "H", "E", "B", "F"]:
        a = Fc[key]
        Fc[key] = np.nan_to_num(np.asarray(a, float), nan=0.0).astype(bool)
    Fc["W"] = np.nan_to_num(np.asarray(Fc["W"], float), nan=0.0)
    cf = build_configs(Fc)
    sel = [m_ for m_ in test_models if m_ in cf]
    zc = simulate(Fc, {k: cf[k] for k in sel})
    mask = idx <= cutd
    dif = np.abs(zc["r"][mask] - r_own[:mask.sum()][:, [names.index(k) for k in sel]]).max(0)
    la[cut] = dict(zip(sel, dif.tolist()))
la["max_diff"] = float(max(max(v.values()) for k, v in la.items() if isinstance(v, dict)))
print("look-ahead truncation max diff:", {k: (max(v.values()) if isinstance(v, dict) else v) for k, v in la.items()})

# targeted perturbation: change a single FNG/ETF value, see first affected trading day
def build_custom_gates(F0, etf_override=None, fng_override=None):
    """Recompute E/F gates on si with an override of one raw row."""
    ee = pd.read_csv(RESEARCH / "final-synthesis/data/etf_flows_eth.csv", parse_dates=["date"]).set_index("date").sort_index()["total_net_flow_musd"].copy()
    fg = pd.read_csv(RESEARCH / "final-synthesis/data/fng_daily.csv", parse_dates=["date"]).set_index("date").sort_index()["value"].copy()
    if etf_override:
        ee.loc[pd.Timestamp(etf_override[0])] = etf_override[1]
    if fng_override:
        a_, b_, val_ = fng_override
        fg.loc[pd.Timestamp(a_):pd.Timestamp(b_)] = val_
    def asof(s, lag):
        tgt = si - pd.Timedelta(days=lag); x = s.dropna()
        pos = x.index.searchsorted(tgt, side="right") - 1
        vals = np.full(len(tgt), np.nan); ok = pos >= 0
        u = np.where(ok, pos, 0); dt = np.where(ok, (tgt - x.index[u]).days, 10 ** 6)
        good = ok & (dt <= 10); vals[good] = x.to_numpy(float)[u[good]]
        return vals
    E = ~(asof(ee.rolling(25).sum(), 2) <= 0)
    Fn = ~(asof(fg, 1) <= 15)
    return np.broadcast_to(E[:, None], (len(si), 10)), np.broadcast_to(Fn[:, None], (len(si), 10))

pert = {}
for tag, kw, udate in [("fng 2023-06-15..25=0", dict(fng_override=("2023-06-15", "2023-06-25", 0)), "2023-06-15"),
                       ("etf@2024-11-15", dict(etf_override=("2024-11-15", -9999.0)), "2024-11-15")]:
    E2, F2 = build_custom_gates(F, **kw)
    c2 = {k: dict(v) for k, v in cfg.items()}
    for m_ in ["FZ", "FZblend"]:
        c2[m_] = dict(c2[m_]); c2[m_]["sig"] = cfg[m_]["sig"] & E2; c2[m_]["ent"] = cfg[m_]["ent"] & F2
    z2 = simulate(F, {"FZ": c2["FZ"], "FZblend": c2["FZblend"]})
    base = np.stack([r_own[:, names.index("FZ")], r_own[:, names.index("FZblend")]], 1)
    diff = np.abs(z2["r"] - base).max(1)
    first = idx[np.argmax(diff > 1e-12)] if (diff > 1e-12).any() else None
    pert[tag] = dict(first_changed_return_date=str(first.date()) if first is not None else None,
                     days_shift=(first - pd.Timestamp(udate)).days if first is not None else None,
                     n_changed_days=int((diff > 1e-12).sum()),
                     max_abs_diff=float(diff.max()))
print("perturbation lag test:", pert)
la["perturbation"] = pert
(HERE / "out/lookahead_tests.json").write_text(json.dumps(la, ensure_ascii=False, indent=1, default=str))

# ------------------------------------------------------------------ 3. bootstrap replication (study.boot)
def boot_repro(r, names):
    y = np.log1p(r); Tn, M = y.shape; df = pd.DataFrame(index=names)
    path = {}
    for b in [10, 20, 60]:
        rng = np.random.default_rng(20261220)
        cs = np.vstack([np.zeros(M), np.vstack([y, y[:b]]).cumsum(0)])
        sums = cs[b:b + Tn] - cs[:Tn]; blocks, rem = divmod(Tn, b)
        means = []; draw = []
        for _ in range(100):
            starts = rng.integers(Tn, size=(100, blocks + 1))
            n_ = starts[:, -1]
            means.append((sums[starts[:, :blocks]].sum(1) + cs[n_ + rem] - cs[n_]) / Tn)
            if b == 20:
                ix = ((starts[:, :, None] + np.arange(b)) % Tn).reshape(100, -1)[:, :Tn]
                sub = y[:, [names.index(k) for k in ("V7", "FZ", "Dgate", "Hybrid")]][ix].cumsum(1)
                draw.append(np.expm1((sub - np.maximum(0, np.maximum.accumulate(sub, axis=1))).min(1)))
        if draw:
            path = pd.DataFrame(np.quantile(np.vstack(draw), [.025, .5, .975], axis=0),
                                index=["q025", "q50", "q975"], columns=["V7", "FZ", "Dgate", "Hybrid"])
        means = np.vstack(means)
        if b == 20:
            df["loG"], df["hiG"] = np.quantile(np.expm1(365.25 * means), [.025, .975], axis=0)
        for ref in ["V7", "FZ"]:
            k = names.index(ref); d = y.mean(0) - y[:, k].mean(); d[k] = 0
            delta = means - means[:, k, None]; mx = (delta - d).max(1)
            df[f"p_{ref}_{b}"] = (1 + (mx[:, None] >= d).sum(0)) / 10001
            if b == 20:
                df["lowDiff" + ref], df["highDiff" + ref] = np.quantile(delta * 365.25, [.025, .975], axis=0)
    return df, path

brep, path = boot_repro(r_own, names)
cols = ["p_V7_10", "p_FZ_10", "p_V7_20", "p_FZ_20", "p_V7_60", "p_FZ_60", "loG", "hiG",
        "lowDiffV7", "highDiffV7", "lowDiffFZ", "highDiffFZ"]
cmpb = pd.DataFrame({c: brep[c] for c in cols})
for c in cols:
    cmpb["d_" + c] = brep[c] - models[c]
cmpb.to_csv(OUT / "bootstrap_repro.csv")
print("bootstrap repro max abs diff:", cmpb[[c for c in cmpb.columns if c.startswith("d_")]].abs().max().to_dict())
print("pathDD repro max diff:", np.abs(path.values - pd.read_csv(CLOSURE / "results/pathDD.csv", index_col=0).values).max())
print("min p_V7_20:", models.p_V7_20.min(), "at", models.p_V7_20.idxmin(), "| #<0.05:", int((models.p_V7_20 < 0.05).sum()),
      "| #p_FZ_20<1:", int((models.p_FZ_20 < 1).sum()))
print("passes counts:\n", models.passes.value_counts().sort_index().to_string())
print("elapsed", round(time.time() - t0, 1))
