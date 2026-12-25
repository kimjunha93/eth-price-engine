"""Stage 4: validation of shortlisted individual-pair combos and portfolio templates.

- reruns portfolio templates with fee scenarios (0.10% base / 0.04% limit / 0.20% full-notional 2x lev)
- circular block bootstrap (5-day blocks, 5,000 reps) of daily returns
- yearly returns, BTC-beta check, benchmark comparison
- pure-Python replay of individual-pair shortlist combos with trade lists + bootstrap
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

from kernels import run_portfolio_one, NMET_P

OUT = Path("/workspace/research/pair-trading-backtest")
RES = OUT / "results"

EZ = [1.5, 2.0, 2.5, 3.0]
XZ = [0.0, 0.5]
DIV = [4.0, 4.5]
PL = [0.05, 0.08]
TS = [72.0, 168.0, 336.0, 0.0]
TS_LAB = ["72h", "168h", "336h", "none"]
FILTERS = ["all", "corr30", "corr60", "adf30", "adf60"]
MODELS = ["ratio", "beta"]
WINDOWS = [72, 120, 240, 480, 720]


def block_bootstrap(eq_daily, block=5, B=5000, seed=42):
    r = np.empty(len(eq_daily))
    r[0] = eq_daily[0] - 1.0
    r[1:] = eq_daily[1:] / eq_daily[:-1] - 1.0
    r = np.clip(r, -0.999, None)
    T = len(r)
    log1p = np.log1p(r)
    obs = float(np.exp(log1p.sum() * 365.25 / T) - 1.0)
    rng = np.random.default_rng(seed)
    nb = int(np.ceil(T / block))
    starts = rng.integers(0, T, size=(B, nb))
    offs = np.arange(block)
    idx = (starts[:, :, None] + offs[None, None, :]) % T
    idx = idx.reshape(B, -1)[:, :T]
    tot = log1p[idx].sum(axis=1)
    cagr = np.exp(tot * 365.25 / T) - 1.0
    return dict(obs_cagr=obs, p_le0=float(np.mean(cagr <= 0)), ci_lo=float(np.percentile(cagr, 2.5)),
                ci_hi=float(np.percentile(cagr, 97.5)), median=float(np.median(cagr)), block=block, B=B)


class PortData:
    def __init__(self):
        d = np.load(RES / "prep.npz", allow_pickle=False)
        self.d = d
        self.N = int(d["N"])
        self.h1e = int(d["B_H1END"]); self.h2e = int(d["B_H2END"])
        self.pairs = d["pairs"]; self.eval_start = d["eval_start"]
        self.meta = json.loads((RES / "prep_meta.json").read_text())
        self.pair_names = self.meta["pairs"]
        valid = d["valid"]; opens = d["opens"]; closes = d["closes"]
        npairs = len(self.pairs)
        self.okmat = np.zeros((npairs, self.N), bool)
        self.oknext = np.zeros((npairs, self.N), bool)
        self.opA = np.zeros((npairs, self.N)); self.opB = np.zeros((npairs, self.N))
        self.clA = np.zeros((npairs, self.N)); self.clB = np.zeros((npairs, self.N))
        for p, (ia, ib) in enumerate(self.pairs):
            self.okmat[p] = valid[ia] & valid[ib]
            self.opA[p] = opens[ia]; self.opB[p] = opens[ib]
            self.clA[p] = closes[ia]; self.clB[p] = closes[ib]
        self.oknext[:, :-1] = self.okmat[:, 1:]
        self.Fpmat = np.ascontiguousarray(d["Fpref"][:, :self.N + 1].astype(np.float64))
        self.masks = d["masks"]
        self.start_i = int(d["B_EVAL0"])
        self.end_i = self.N
        self.day_end = (np.arange(self.N) % 24 == 23)
        self.n_days = int(self.day_end[self.start_i:self.end_i].sum())
        self.d_h1 = 1096; self.d_h2 = 1461
        self.yrs_total = (pd.Timestamp("2026-12-24") - pd.Timestamp("2020-01-01")).days / 365.25
        self.yrs1 = 1096 / 365.25; self.yrs2 = 365 / 365.25; self.yrs3 = (2549 - 1461) / 365.25
        self._ev_cache = {}
        self._z_cache = {}

    def zmat(self, s):
        if s not in self._z_cache:
            self._z_cache[s] = np.ascontiguousarray(self.d["z_all"][:, s, :].astype(np.float64))
        return self._z_cache[s]

    def events(self, s, ez, fi):
        key = (s, ez, fi)
        if key in self._ev_cache:
            return self._ev_cache[key]
        zmat = self.zmat(s)
        zm = np.abs(zmat)
        t_parts = []; p_parts = []; a_parts = []
        for p in range(45):
            cand = (zm[p] >= ez) & self.masks[p, fi] & self.okmat[p] & self.oknext[p]
            cand[:self.eval_start[p]] = False
            cand[self.end_i - 1] = False
            tt = np.flatnonzero(cand)
            if len(tt):
                t_parts.append(tt.astype(np.int32))
                p_parts.append(np.full(len(tt), p, np.int32))
                a_parts.append(zm[p, tt].astype(np.float32))
        if t_parts:
            ev_t = np.concatenate(t_parts); ev_p = np.concatenate(p_parts); ev_a = np.concatenate(a_parts)
            order = np.lexsort((-ev_a, ev_t))
            ev_pair = np.ascontiguousarray(ev_p[order])
            ev_off = np.zeros(self.N + 1, np.int64)
            ev_off[1:] = np.cumsum(np.bincount(ev_t, minlength=self.N))
        else:
            ev_pair = np.zeros(1, np.int32); ev_off = np.zeros(self.N + 1, np.int64)
        self._ev_cache[key] = (ev_pair, ev_off)
        return ev_pair, ev_off

    def run(self, model, W, ez, xz, div, ploss, ts, filt, K, fee_side=0.0005, lev=1.0, nofund=False):
        s = MODELS.index(model) * 5 + WINDOWS.index(W)
        fi = FILTERS.index(filt)
        ev_pair, ev_off = self.events(s, ez, fi)
        Fp = np.zeros_like(self.Fpmat) if nofund else self.Fpmat
        out, eqd = run_portfolio_one(self.zmat(s), self.okmat, self.opA, self.opB, self.clA, self.clB, Fp,
                                     ev_pair, ev_off, self.N, self.start_i, self.end_i, self.h1e, self.h2e,
                                     float(xz), float(div), float(ploss), float(ts), int(K), float(fee_side),
                                     float(lev), self.day_end, self.n_days, self.d_h1, self.d_h2,
                                     self.yrs_total, self.yrs1, self.yrs2, self.yrs3)
        return np.asarray(out), np.asarray(eqd)


PN = ["n", "wins", "sum_net", "sumsq", "sum_gross", "sum_fund", "sum_hours", "final_eq",
      "cagr", "mdd", "cagr_h1", "cagr_h2", "cagr_etf", "n1", "n2", "n3",
      "avg_open", "max_open", "days_with", "worst", "maxh", "sharpe", "d_t", "eq1", "eq2", "totloss"]


def yearly_from_eqd(eqd, day_index):
    """Return dict year->return using day_index (pd.DatetimeIndex of day ends)."""
    ser = pd.Series(eqd, index=day_index)
    out = {}
    for y in range(2020, 2027):
        sub = ser[ser.index.year == y]
        if len(sub) == 0:
            continue
        prev = ser[ser.index < sub.index[0]]
        start = float(prev.iloc[-1]) if len(prev) else 1.0
        out[str(y)] = float(sub.iloc[-1] / start - 1.0)
    return out


def main():
    pd_ = PortData()
    day_index = pd.date_range("2020-01-02", periods=pd_.n_days, freq="D", tz="UTC")
    # sanity: last day index should be 2026-12-23
    assert str(day_index[-1].date()) == "2026-12-24", day_index[-1]

    p = pd.read_pickle(RES / "portfolio_all.pkl")
    p["win_rate"] = p["wins"] / p["n"].replace(0, np.nan)
    p["avg_net"] = p["sum_net"] / p["n"].replace(0, np.nan)
    p["avg_gross"] = p["sum_gross"] / p["n"].replace(0, np.nan)
    p["avg_fund"] = p["sum_fund"] / p["n"].replace(0, np.nan)
    p["avg_hours"] = p["sum_hours"] / p["n"].replace(0, np.nan)
    p["p_daily"] = np.where(p["cagr"] > 0, stats.t.sf(p["d_t"].fillna(0), df=2548), 1.0)
    p["p_daily"] = p["p_daily"].clip(1e-300, 1)

    def bh(pv):
        pv = np.asarray(pv, float); q = np.full_like(pv, np.nan); m = np.isfinite(pv); v = pv[m]; n = len(v)
        o = np.argsort(v); r = v[o] * n / np.arange(1, n + 1)
        r = np.minimum.accumulate(r[::-1])[::-1]; r = np.minimum(r, 1.0)
        out = np.empty(n); out[o] = r; q[m] = out
        return q

    p["q_daily"] = bh(p["p_daily"].to_numpy())
    p["min_period_cagr"] = p[["cagr_h1", "cagr_h2", "cagr_etf"]].min(axis=1)
    p.to_pickle(RES / "portfolio_all.pkl")

    # ---------- shortlist
    sel = set()
    for col, asc in [("cagr", False), ("d_t", False), ("cagr_etf", False), ("min_period_cagr", False)]:
        for i in p.sort_values(col, ascending=asc).head(8).index:
            sel.add(int(i))
    short = p.loc[sorted(sel)].copy()
    print("shortlist size", len(short))

    boot_rows = []
    curve_store = {}
    scen = {"base": dict(fee_side=0.0005, lev=1.0), "limit": dict(fee_side=0.0002, lev=1.0),
            "full200": dict(fee_side=0.001, lev=2.0)}

    # BTC daily returns for beta check
    d = pd_.d
    btc_close = d["closes"][0]
    btc_daily_index = np.arange(pd_.start_i, pd_.N, 24)
    btc_d = pd.Series(btc_close[btc_daily_index]).pct_change().dropna().to_numpy()
    n_b = min(len(btc_d), pd_.n_days - 1)

    for idx, row in short.iterrows():
        args = (row["model"], int(row["W"]), float(row["ez"]), float(row["xz"]), float(row["div"]),
                float(row["ploss"]), float(row["ts"]), row["filter"], int(row["K"]))
        res = {}
        for sn, kw in scen.items():
            out, eqd = pd_.run(*args, **kw)
            res[sn] = out
            if sn == "base":
                eqd_base = eqd
        out_nf, eqd_nf = pd_.run(*args, nofund=True)
        bs = block_bootstrap(eqd_base)
        eqd = eqd_base
        r_d = np.empty(len(eqd)); r_d[0] = eqd[0] - 1.0; r_d[1:] = eqd[1:] / eqd[:-1] - 1.0
        beta_btc = float(np.polyfit(btc_d[:n_b], r_d[1:n_b + 1], 1)[0])
        corr_btc = float(np.corrcoef(btc_d[:n_b], r_d[1:n_b + 1])[0, 1])
        yr = yearly_from_eqd(eqd, day_index)
        b = out_nf_base = res["base"]
        boot_rows.append(dict(
            idx=int(idx), model=row["model"], W=int(row["W"]), ez=float(row["ez"]), xz=float(row["xz"]),
            div=float(row["div"]), ploss=float(row["ploss"]), ts_lab=TS_LAB[int(np.where(np.array(TS) == row["ts"])[0][0])],
            filter=row["filter"], K=int(row["K"]),
            n=int(b[0]), win_rate=float(b[1] / max(b[0], 1)), avg_net=float(b[2] / max(b[0], 1)),
            avg_gross=float(b[4] / max(b[0], 1)), avg_fund=float(b[5] / max(b[0], 1)),
            avg_hours=float(b[6] / max(b[0], 1)), maxh=float(b[20]), worst=float(b[19]),
            cagr=float(b[8]), mdd=float(b[9]), cagr_h1=float(b[10]), cagr_h2=float(b[11]), cagr_etf=float(b[12]),
            sharpe=float(b[21]), d_t=float(b[22]), avg_open=float(b[16]),
            cagr_limit=float(res["limit"][8]), cagr_full200=float(res["full200"][8]),
            mdd_full200=float(res["full200"][9]),
            cagr_nofund=float(out_nf[8]),
            bs_p=bs["p_le0"], bs_lo=bs["ci_lo"], bs_hi=bs["ci_hi"], bs_med=bs["median"],
            beta_btc=beta_btc, corr_btc=corr_btc,
            **{f"y{y}": yr.get(str(y), np.nan) for y in range(2020, 2027)}))
        curve_store[int(idx)] = eqd_base
        print(f"idx {idx:5d} {row['model']:5s} W{int(row['W']):3d} ez{row['ez']:.1f} xz{row['xz']:.1f} div{row['div']:.1f} "
              f"pl{row['ploss']:.2f} {TS_LAB[int(np.where(np.array(TS) == row['ts'])[0][0])]:4s} {row['filter']:6s} K{int(row['K'])} "
              f"| CAGR {b[8]:+.1%} MDD {b[9]:.0%} H1 {b[10]:+.0%} H2 {b[11]:+.0%} ETF {b[12]:+.0%} | "
              f"limit {res['limit'][8]:+.1%} full200 {res['full200'][8]:+.1%} | bs p {bs['p_le0']:.3f} [{bs['ci_lo']:+.0%},{bs['ci_hi']:+.0%}] "
              f"| corrBTC {corr_btc:+.2f}")

    bsdf = pd.DataFrame(boot_rows)
    bsdf.to_csv(RES / "portfolio_shortlist_validation.csv", index=False)
    np.savez(RES / "portfolio_shortlist_curves.npz", **{f"eq_{k}": v for k, v in curve_store.items()},
             day_index=day_index.values.astype("datetime64[D]"))

    # ---------- benchmark: EW top10 buy&hold & BTC
    closes = d["closes"]; valid = d["valid"]
    idx24 = np.arange(pd_.start_i, pd_.N, 24)
    ew = np.zeros(len(idx24)); cnt = np.zeros(len(idx24))
    for k in range(10):
        c = closes[k, idx24]
        ok = np.isfinite(c)
        r = np.zeros(len(idx24))
        with np.errstate(invalid="ignore", divide="ignore"):
            rr = np.zeros(len(idx24)); rr[1:] = c[1:] / c[:-1] - 1.0
        rr[~np.isfinite(rr)] = 0.0
        ew = np.where(ok, ew + rr, ew); cnt += ok
    ew = ew / np.maximum(cnt, 1)
    ew_eq = np.cumprod(1 + ew)
    btc_eq = btc_close[idx24] / btc_close[idx24][0]
    bench = dict(ew_cagr=float(ew_eq[-1] ** (365.25 / len(ew)) - 1), ew_mdd=float(1 - (ew_eq / np.maximum.accumulate(ew_eq)).min() if False else (1 - ew_eq / np.maximum.accumulate(ew_eq)).max()),
                 btc_cagr=float(btc_eq[-1] ** (365.25 / len(btc_eq)) - 1), btc_mdd=float((1 - btc_eq / np.maximum.accumulate(btc_eq)).max()))
    (RES / "benchmarks.json").write_text(json.dumps(bench, indent=1))
    print("benchmarks", bench)
    print("saved validation")


if __name__ == "__main__":
    main()
