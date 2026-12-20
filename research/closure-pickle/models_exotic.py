# -*- coding: utf-8 -*-
"""Independent re-implementation of the 9 optimiser / state-space models in the 113.

Rules (from README/COVERAGE):
  RP       risk parity   min 0.5 a'C a - sum log a          (sample cov, x1000)
  MinVar   minimum variance  min a'C a, sum=1, 0<=a<=1      (sample cov)
  Shrink   minimum variance on Ledoit-Wolf shrunk cov
  MaxDiv   maximum diversification max (a.vol)/sqrt(a'C a)   (shrunk cov)
  HRP      hierarchical risk parity: single linkage on sqrt((1-corr)/2), bisection by inv-variance
  CVaR     min CVaR95 linear programme over the 90-day window
  Corr     weights norm(1/(sd * sum of positive correlations))
  HMM      2-state fixed-transition Gaussian filter on BTC vol-scaled return; scale 0.5+0.5*P(low)
  ML       monthly L2 logistic regression on 5-day-ahead BTC sign; scale 1.0 / 0.5
Weights are re-estimated at the first signal date of each calendar month on the trailing 90 log returns
(+ the current date), from 2022-09-27 onward.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.cluster.hierarchy import linkage, leaves_list
from scipy.optimize import minimize, linprog
from scipy.spatial.distance import squareform
from sklearn.covariance import LedoitWolf
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from indep_engine import YEAR_DAYS


def _norm(x):
    x = np.maximum(x, 0.0)
    return x / x.sum()


def _solve_minvar(C, kind):
    sd = np.sqrt(np.diag(C))
    if kind == "MaxDiv":
        vol = sd

        def fun(a):
            return -(a @ vol) / np.sqrt(a @ C @ a)

        r = minimize(fun, np.ones(10) / 10, method="SLSQP",
                     constraints=[dict(type="eq", fun=lambda a: a.sum() - 1)],
                     bounds=[(0, 1)] * 10, options={"ftol": 1e-9})
    else:
        def fun(a):
            return a @ C @ a

        r = minimize(fun, np.ones(10) / 10, method="SLSQP",
                     constraints=[dict(type="eq", fun=lambda a: a.sum() - 1)],
                     bounds=[(0, 1)] * 10, options={"ftol": 1e-9})
    if not r.success:
        raise ArithmeticError((kind, r.message))
    return _norm(r.x)


def _hrp(x):
    cov = np.cov(x.T)
    sd = np.sqrt(cov.diagonal())
    cor = cov / np.outer(sd, sd)
    dist = squareform(np.sqrt(np.maximum(0, (1 - cor) / 2)), checks=False)
    order = leaves_list(linkage(dist, method="single"))

    def divide(ids):
        if len(ids) < 2:
            return np.eye(10)[ids[0]]
        l, r = np.array_split(ids, 2)

        def variance(a):
            v = _norm(1 / sd[a] ** 2)
            return v @ cov[np.ix_(a, a)] @ v

        alpha = variance(r) / (variance(l) + variance(r))
        return alpha * divide(l) + (1 - alpha) * divide(r)

    return divide(order)


def monthly_weights(r_full: pd.DataFrame, start: str = "2022-10-01"):
    """Returns dict name -> DataFrame(index=dates in window, columns=coins)."""
    start_ts = pd.Timestamp(start)
    coins = list(r_full.columns)
    alloc = []
    last = None
    month = None
    for i, t in enumerate(r_full.index):
        if t < start_ts - pd.Timedelta(days=4):
            continue
        if t.month != month:
            x = r_full.iloc[i - 89:i + 1].to_numpy(float)
            cov = np.cov(x.T)
            shr = LedoitWolf().fit(x).covariance_
            sd = np.sqrt(cov.diagonal())
            cor = cov / np.outer(sd, sd)
            C = cov * 1000.0
            Cs = shr * 1000.0
            # risk parity
            rp = minimize(lambda a: 0.5 * a @ C @ a - np.log(a).sum(), np.ones(10),
                          jac=lambda a: C @ a - 1 / a, bounds=[(1e-7, None)] * 10, method="L-BFGS-B")
            if not rp.success:
                raise ArithmeticError(("RP", rp.message))
            # CVaR LP
            n = len(x)
            lp = linprog(np.r_[np.zeros(10), 1.0, np.ones(n) / (0.05 * n)],
                         A_ub=np.c_[-x, -np.ones(n), -np.eye(n)], b_ub=np.zeros(n),
                         A_eq=[np.r_[np.ones(10), np.zeros(n + 1)]], b_eq=[1.0],
                         bounds=[(0, 1)] * 10 + [(None, None)] + [(0, None)] * n, method="highs")
            if not lp.success:
                raise ArithmeticError(("CVaR", lp.message))
            last = dict(
                RP=_norm(rp.x),
                HRP=_hrp(x),
                Shrink=_solve_minvar(Cs, "Min"),
                MinVar=_solve_minvar(C, "Min"),
                MaxDiv=_solve_minvar(Cs, "MaxDiv"),
                CVaR=lp.x[:10],
                Corr=_norm(1.0 / (sd * np.clip(cor, 0, None).sum(1))),
            )
            month = t.month
        alloc.append((t, last))
    dates = [t for t, _ in alloc]
    out = {k: pd.DataFrame([v[k] for _, v in alloc], index=dates, columns=coins) for k in last}
    return out


def hmm_scale(r_full: pd.DataFrame, si: pd.DatetimeIndex) -> np.ndarray:
    """HMM two-state forward filter with fixed transitions, emissions N(0, s^2), s=[0.65,1.6]."""
    z = r_full.BTC / r_full.BTC.rolling(60).std().shift(1)
    p = np.array([0.5, 0.5])
    trans = np.array([[0.96, 0.04], [0.1, 0.9]])
    post = []
    s = np.array([0.65, 1.6])
    for u in z.to_numpy(float):
        if np.isfinite(u):
            p = (p @ trans) * np.exp(-0.5 * (u / s) ** 2) / s
            p = p / p.sum()
        post.append(p[0])
    ps = pd.Series(post, index=r_full.index)
    return 0.5 + 0.5 * ps.reindex(si).to_numpy()


def ml_scale(r_full: pd.DataFrame, si: pd.DatetimeIndex, start: str = "2022-10-01") -> np.ndarray:
    """Monthly logistic model on 5-day-ahead BTC direction; scale 1.0 if prob>0.5 else 0.5."""
    xx = pd.concat([r_full.BTC.rolling(k).sum() for k in (5, 20, 60)] +
                   [r_full.BTC.rolling(20).std(), r_full.mean(axis=1).rolling(10).sum()], axis=1)
    xx.columns = range(xx.shape[1])
    yy = (r_full.BTC.shift(-5).rolling(5).sum() > 0).astype(int)
    ml = np.ones(len(r_full)) * 0.5
    month = None
    start_ts = pd.Timestamp(start)
    for i, t in enumerate(r_full.index):
        if t < start_ts - pd.Timedelta(days=4):
            continue
        if t.month != month:
            j = np.arange(max(60, i - 730), i - 10)
            j = j[xx.iloc[j].notna().all(axis=1).to_numpy()]
            if len(j) > 80:
                clf = make_pipeline(StandardScaler(), LogisticRegression(C=0.1)).fit(xx.iloc[j], yy.iloc[j])
                pred = clf.predict_proba(xx.iloc[i:i + 31])[:, 1]
                ml[i:i + len(pred)] = pred
            month = t.month
    ms = pd.Series(ml, index=r_full.index)
    return ms.reindex(si).to_numpy()


def build_exotic(F: dict):
    """Return configs dict for the 9 exotic models on the si grid."""
    si = F["si"]; n = len(si)
    fc = F["fullclose"]
    r_full = np.log(fc).diff()
    S = F["S"]; W = F["W"]; A = F["A"][:, 0]; Hh = F["H"][:, 0]
    default_scale = np.where(A, 1.0, 0.5)

    def mk(w2d, scale):
        sc = np.asarray(scale, float)
        ww = w2d * (sc[:, None] if sc.ndim == 1 else sc)
        return dict(w=ww, sig=S.copy(), ent=np.ones((n, 10), bool))

    mw = monthly_weights(r_full)
    out = {}
    for k, df in mw.items():
        arr = df.reindex(si).to_numpy(float)          # reindex on si; NaN? monthly blocks cover from 2022-09-27
        out[k] = mk(arr, default_scale)
    out["HMM"] = mk(W, hmm_scale(r_full, si))
    out["ML"] = mk(W, np.where(ml_scale(r_full, si) > 0.5, 1.0, 0.5))
    return out
