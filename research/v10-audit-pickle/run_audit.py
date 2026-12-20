#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Dgate·Hybrid(V10-audit) 독립 정량 감사 실행 스크립트 (Pickle, 2026-12-20).

실행:
    python3 run_audit.py            # 저장소 루트 기준 research/v10-audit-pickle/out 생성
    python3 run_audit.py --root /path/to/eth-price-engine --out /path/to/out

이 스크립트는 ChatGPT `research/v10-audit/check.py` 를 import 하지 않는다.
`audit_engine.py` 의 독립 구현으로 A~D 검증·지표·부트스트랩·민감도·플라시보를 모두 재계산한다.
"""
from __future__ import annotations

import argparse
import json
import math
import time
from pathlib import Path

import numpy as np
import pandas as pd

import audit_engine as E

MODELS = E.MODELS
SYMBOLS = E.SYMBOLS


# ===================================================================== helpers
def jnum(x, nd=4):
    if x is None:
        return None
    x = float(x)
    if math.isnan(x) or math.isinf(x):
        return None
    return round(x, nd)


def write_json(obj, path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)

    def conv(o):
        if isinstance(o, dict):
            return {str(k): conv(v) for k, v in o.items()}
        if isinstance(o, (list, tuple)):
            return [conv(v) for v in o]
        if isinstance(o, (np.bool_,)):
            return bool(o)
        if isinstance(o, (np.integer,)):
            return int(o)
        if isinstance(o, (np.floating, float)):
            v = float(o)
            return None if (math.isnan(v) or math.isinf(v)) else v
        if isinstance(o, np.ndarray):
            return conv(o.tolist())
        return o

    with open(path, "w", encoding="utf-8") as f:
        json.dump(conv(obj), f, ensure_ascii=False, indent=1)


def compute_metrics(d, f, res, bigwin_retention=None) -> dict:
    r = E.daily_returns(res)
    dates = res.dates
    p = E.perf_stats(r, dates)
    yr = E.yearly_returns(r, dates)
    rec_m = dates >= pd.Timestamp("2025-01-01")
    rec = E.perf_stats(r[rec_m], dates[rec_m]) if rec_m.any() else {}
    etf_m = dates >= pd.Timestamp("2024-09-01")
    etf = E.perf_stats(r[etf_m], dates[etf_m]) if etf_m.any() else {}
    yrs = len(r) / E.YEAR_DAYS
    orders_w = res.orders[res.orders["date"] >= E.START] if len(res.orders) else res.orders
    trades_w = res.trades[res.trades["exit_date"] >= E.START] if len(res.trades) else res.trades
    n_entries = int(np.sum((np.concatenate(([0.0], res.pos_val[:-1].sum(axis=1))) == 0) &
                           (res.pos_val.sum(axis=1) > 0)))
    # 0→양수 전환은 종목별로
    pos = res.pos_val > 1e-12
    prev = np.vstack([np.zeros((1, E.NCOIN), dtype=bool), pos[:-1]])
    n_coin_entries = int(np.sum(pos & ~prev))
    n_coin_exits = int(np.sum(~pos & prev))
    out = {
        "cagr_pct": jnum(p["cagr_pct"], 3),
        "mdd_pct": jnum(p["mdd_pct"], 3),
        "sharpe": jnum(p["sharpe"], 4),
        "sortino": jnum(p["sortino"], 4),
        "calmar": jnum(p["calmar"], 4),
        "total_return_pct": jnum(p["total_return_pct"], 2),
        "underwater_days": int(p["underwater_days"]),
        "longest_recovery_days": int(p["longest_recovery_days"]),
        "ongoing_days": int(p["ongoing_days"]),
        "peak_date": p["peak_date"],
        "trough_date": p["trough_date"],
        "recover_date": p["recover_date"],
        "yearly_return_pct": {k: jnum(v, 2) for k, v in yr.items()},
        "recent_2025_cum_pct": jnum(rec.get("total_return_pct"), 2),
        "recent_2025_cagr_pct": jnum(rec.get("cagr_pct"), 3),
        "recent_2025_mdd_pct": jnum(rec.get("mdd_pct"), 3),
        "recent_2025_sharpe": jnum(rec.get("sharpe"), 4),
        "etf_window_2024_09_cagr_pct": jnum(etf.get("cagr_pct"), 3),
        "etf_window_2024_09_mdd_pct": jnum(etf.get("mdd_pct"), 3),
        "etf_window_2024_09_sharpe": jnum(etf.get("sharpe"), 4),
        "avg_exposure_pct": jnum(res.exposure.mean() * 100, 2),
        "avg_cash_pct": jnum((1.0 - res.exposure.mean()) * 100, 2),
        "max_exposure_pct": jnum(res.exposure.max() * 100, 2),
        "days_invested_pct": jnum(np.mean(res.exposure > 1e-9) * 100, 2),
        "turnover_per_year_x": jnum(res.turnover.sum() / yrs, 2),
        "avg_daily_turnover_pct": jnum(res.turnover.mean() * 100, 3),
        "n_orders": int(len(orders_w)),
        "n_roundtrips": int(len(trades_w)),
        "n_coin_entries": n_coin_entries,
        "n_coin_exits": n_coin_exits,
        "avg_positions": jnum(res.npos.mean(), 2),
        "min_cash": jnum(res.min_cash, 8),
        "cash_cap_binding_days": int(res.cash_cap_binding_days),
        "max_target_sum": jnum(float(res.daily_target_sum.max()), 4) if res.daily_target_sum is not None and res.daily_target_sum.max() > 0 else None,
        "days_target_over_1": int(np.sum(res.daily_target_sum > 1.0 + 1e-12)) if res.daily_target_sum is not None and res.daily_target_sum.max() > 0 else 0,
    }
    if bigwin_retention is not None:
        out["bigwin_retention_pct"] = jnum(bigwin_retention, 2)
    return out


def regime_stats(r, dates, regime):
    """regime: bool/str array per return-day (ex-ante: 전일 BTC 60일 수익률)."""
    out = {}
    for name in ["bull", "bear", "sideways"]:
        m = regime == name
        if m.sum() == 0:
            continue
        rr = r[m]
        x = np.cumprod(1 + rr)
        peak = np.maximum.accumulate(np.concatenate(([1.0], x)))
        dd = np.concatenate(([1.0], x)) / peak - 1.0
        sd = np.std(rr, ddof=1) if len(rr) > 1 else np.nan
        out[name] = {
            "days": int(m.sum()),
            "ann_return_pct": jnum(float(np.mean(rr) * 365 * 100), 2),
            "cum_linked_pct": jnum(float((x[-1] - 1) * 100), 2),
            "sharpe": jnum(float(np.mean(rr) / sd * math.sqrt(365)) if sd and sd > 0 else float("nan"), 3),
            "mdd_linked_pct": jnum(float(dd.min() * 100), 2),
            "hit_rate_pct": jnum(float(np.mean(rr > 0) * 100), 2),
        }
    return out


def build_regime(d, f):
    dates = d["dates"]
    btc = d["close"][:, 0]
    i0 = d["start_i"]
    G = len(dates)
    reg = np.array([""] * (G), dtype=object)
    for i in range(i0, G):
        if i - 60 < 0 or np.isnan(btc[i - 60]) or np.isnan(btc[i]):
            reg[i] = "sideways"
            continue
        ret60 = btc[i] / btc[i - 60] - 1.0
        reg[i] = "bull" if ret60 > 0.10 else ("bear" if ret60 < -0.10 else "sideways")
    return reg  # 거래일 i의 수익률 r[i]는 봉 i-1 종가→봉 i 종가이므로, 전일 j=i-1의 상태를 써야 함.
    # 아래에서 한 칸 밀어 사용.


# =========================================================== bootstrap utils
def circular_bootstrap_indices(n, size, draws, rng):
    nb = int(math.ceil(n / size))
    base = rng.integers(n, size=(draws, nb, 1)) + np.arange(size)
    return (base % n).reshape(draws, -1)[:, :n]


def chatgpt_bootstrap(X, models, ref_name="D", sizes=(10, 20, 60), reps_total=10000, seed=20261220):
    """check.py 103~117행의 짝지은 원형 블록 부트스트랩을 독립 구현."""
    Y = np.log1p(X)
    ref = models.index(ref_name)
    obs = (Y - Y[:, ref, None]).mean(0)
    n = len(X)

    def sr(x):
        return x.mean(axis=1) / x.std(axis=1, ddof=1) * np.sqrt(365)

    out = {}
    chunk = 100
    n_chunks = reps_total // chunk
    for size in sizes:
        rng = np.random.default_rng(seed)
        ds, dd, mx = [], [], []
        for _ in range(n_chunks):
            ix = circular_bootstrap_indices(n, size, chunk, rng)
            z = Y[ix]
            avg = z.mean(1)
            mx.extend((avg - avg[:, ref, None] - obs).max(1))
            sharp = sr(X[ix])
            ds.extend(sharp - sharp[:, ref, None])
            path = z.cumsum(1)
            dd.extend(np.expm1((path - np.maximum(0, np.maximum.accumulate(path, axis=1))).min(1)))
        ds = np.array(ds)
        dd = np.array(dd)
        mx = np.array(mx)
        rows = {}
        for k, m in enumerate(models):
            rows[m] = {
                "sharpe_delta_ci95": [jnum(np.quantile(ds[:, k], 0.025), 4), jnum(np.quantile(ds[:, k], 0.975), 4)],
                "p_mdd_deeper_than_20pct": jnum(float(np.mean(dd[:, k] < -0.2)), 4),
                "adjusted_p_mean_logret": jnum(float((1 + np.sum(mx >= obs[k])) / (reps_total + 1)), 4),
            }
        out[f"block{size}"] = rows
    return out


def paired_block_bootstrap(ra, rb, block=20, B=4000, seed=20261220):
    """짝지은 원형 블록 부트스트랩: ΔCAGR·ΔSharpe·P(MDD≤-20%) 분포."""
    a = np.log1p(ra)
    b = np.log1p(rb)
    n = len(a)
    rng = np.random.default_rng(seed)
    ix = circular_bootstrap_indices(n, block, B, rng)
    sa = a[ix].sum(1)
    sb = b[ix].sum(1)
    ca = np.exp(sa * E.YEAR_DAYS / n) - 1.0
    cb = np.exp(sb * E.YEAR_DAYS / n) - 1.0
    d_cagr = ca - cb
    xa = ra[ix]
    xb = rb[ix]
    sh_a = xa.mean(1) / xa.std(1, ddof=1) * np.sqrt(365)
    sh_b = xb.mean(1) / xb.std(1, ddof=1) * np.sqrt(365)
    d_sh = sh_a - sh_b
    pa = 1.0 + np.expm1(np.log1p(ra)[ix].cumsum(1))
    pb = 1.0 + np.expm1(np.log1p(rb)[ix].cumsum(1))
    dda = pa / np.maximum.accumulate(pa, axis=1) - 1.0
    ddb = pb / np.maximum.accumulate(pb, axis=1) - 1.0
    obs_ca = math.exp(a.sum() * E.YEAR_DAYS / n) - 1.0
    obs_cb = math.exp(b.sum() * E.YEAR_DAYS / n) - 1.0
    return {
        "obs_delta_cagr_pp": jnum((obs_ca - obs_cb) * 100, 3),
        "delta_cagr_ci95_pp": [jnum(np.quantile(d_cagr, 0.025) * 100, 3), jnum(np.quantile(d_cagr, 0.975) * 100, 3)],
        "p1_delta_cagr_le_0": jnum(float(np.mean(d_cagr <= 0)), 4),
        "obs_delta_sharpe": jnum(float((ra.mean() / ra.std(ddof=1) - rb.mean() / rb.std(ddof=1)) * math.sqrt(365)), 4),
        "delta_sharpe_ci95": [jnum(np.quantile(d_sh, 0.025), 4), jnum(np.quantile(d_sh, 0.975), 4)],
        "p1_delta_sharpe_le_0": jnum(float(np.mean(d_sh <= 0)), 4),
        "p_mdd_a_le_minus20": jnum(float(np.mean(dda.min(1) <= -0.2)), 4),
        "p_mdd_b_le_minus20": jnum(float(np.mean(ddb.min(1) <= -0.2)), 4),
        "block": block,
        "B": B,
        "seed": seed,
    }


def hac_alpha_beta(y, x, lags=5):
    """y = alpha + beta*x + e, Newey-West(HAC) t값."""
    X = np.column_stack([np.ones(len(x)), x])
    beta, *_ = np.linalg.lstsq(X, y, rcond=None)
    e = y - X @ beta
    XtX_inv = np.linalg.inv(X.T @ X)
    n = len(y)
    S = (X * e[:, None]).T @ (X * e[:, None])
    for l in range(1, lags + 1):
        w = 1.0 - l / (lags + 1.0)
        G = (X[l:] * e[l:, None]).T @ (X[:-l] * e[:-l, None])
        S += w * (G + G.T)
    V = XtX_inv @ S @ XtX_inv
    se = np.sqrt(np.diag(V))
    t = beta / se
    return {
        "alpha_daily_bp": jnum(beta[0] * 1e4, 3),
        "alpha_annualized_simple_pct": jnum(beta[0] * 365 * 100, 3),
        "beta": jnum(beta[1], 4),
        "t_alpha": jnum(t[0], 3),
        "t_beta": jnum(t[1], 3),
        "r2": jnum(1 - np.var(e) / np.var(y), 4),
    }


def max_t_gate_family(base_model, results_list, returns_list, block=20, B=2000, seed=20261220):
    """여러 게이트 변형(base 대비 평균 로그수익 개선)에 대한 중심화 최대통계량 보정 p.
    results_list[i] = 변형 이름, returns_list[i] = base 대비? 아니다 변형의 일별 수익률."""
    # baseline returns given separately as baseline_r
    raise NotImplementedError


# ===================================================================== main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=None)
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    t0 = time.time()
    root = Path(args.root) if args.root else E.repo_root()
    out_dir = Path(args.out) if args.out else root / "research/v10-audit-pickle/out"
    out_dir.mkdir(parents=True, exist_ok=True)
    led_dir = out_dir / "ledgers"
    led_dir.mkdir(parents=True, exist_ok=True)

    d = E.load_data(root)
    f = E.build_features(d)
    dates = d["dates"]
    i0 = d["start_i"]
    win_dates = dates[i0:]
    reg = build_regime(d, f)
    # 수익률 r[0]은 2022-09-30(전일) 상태 기준; r[i]는 봉 i의 상태(전일 종가 i-1)로 게이트. 한 칸 밀기.
    reg_shift = np.concatenate(([reg[i0 - 1]], reg[i0:-1]))

    # ---------------------------------------------------------- 1) 시뮬레이션
    res_rep = {m: E.simulate(d, f, m) for m in MODELS}
    res_flat = {m: E.simulate(d, f, m, start_i=i0) for m in MODELS}
    r_rep = {m: E.daily_returns(res_rep[m]) for m in MODELS}
    r_flat = {m: E.daily_returns(res_flat[m]) for m in MODELS}

    # big-win 정의 (ChatGPT check.py 81~92행 그대로)
    S = f["sig"]
    op = d["open_f"]
    G = len(dates)
    events = []
    for k in range(E.NCOIN):
        i = i0
        while i < G:
            if not S[i - 1, k]:
                i += 1
                continue
            h = i
            while i < G and S[i - 1, k]:
                i += 1
            if i < G:
                events.append((op[i, k] / op[h, k] - 1.0, k, h, i))
    top = sorted(events, reverse=True)[: int(math.ceil(0.03 * len(events)))]

    def bigwin_gain(res):
        return float(sum(res.contrib[h - i0 : i - i0 + 1, k].sum() for _, k, h, i in top))

    gains_rep = {m: bigwin_gain(res_rep[m]) for m in MODELS}
    gains_flat = {m: bigwin_gain(res_flat[m]) for m in MODELS}
    ret_rep = {m: 100.0 * gains_rep[m] / gains_rep["V7"] for m in MODELS}
    ret_flat = {m: 100.0 * gains_flat[m] / gains_flat["V7"] for m in MODELS}

    # ---------------------------------------------------------- 2) 기본 지표
    metrics_rep = {m: compute_metrics(d, f, res_rep[m], ret_rep[m]) for m in MODELS}
    metrics_flat = {m: compute_metrics(d, f, res_flat[m], ret_flat[m]) for m in MODELS}
    for m in MODELS:
        metrics_rep[m]["regime"] = regime_stats(r_rep[m], win_dates, reg_shift)
        metrics_flat[m]["regime"] = regime_stats(r_flat[m], win_dates, reg_shift)

    # ChatGPT results.txt 대조 (핵심 수치)
    chatgpt_table = {
        "V7": {"cagr_pct": 47.403, "mdd_pct": -33.969, "sharpe": 1.395, "calmar": 1.395, "underwater": 456, "cum_pct": 413.414, "recent_pct": -7.60, "exposure_pct": 42.17, "retention_pct": 100.0, "cagr25": 39.60, "cagr50": 28.26, "delay1_cagr": 33.10, "annual": [148.74, 136.64, -3.80, -3.95]},
        "Equal": {"cagr_pct": 46.157, "mdd_pct": -32.951, "sharpe": 1.424, "calmar": 1.401, "underwater": 456, "cum_pct": 395.368, "recent_pct": -5.68, "exposure_pct": 40.68, "retention_pct": 95.11, "cagr25": 37.82, "cagr50": 25.73, "delay1_cagr": 30.57, "annual": [133.01, 137.21, -2.56, -3.20]},
        "D": {"cagr_pct": 46.049, "mdd_pct": -24.806, "sharpe": 1.603, "calmar": 1.856, "underwater": 456, "cum_pct": 393.822, "recent_pct": 1.40, "exposure_pct": 38.05, "retention_pct": 83.55, "cagr25": 38.11, "cagr50": 26.56, "delay1_cagr": 32.52, "annual": [108.61, 136.25, 1.95, -0.54]},
        "FZ": {"cagr_pct": 58.734, "mdd_pct": -22.517, "sharpe": 1.676, "calmar": 2.608, "underwater": 368, "cum_pct": 601.593, "recent_pct": 23.72, "exposure_pct": 36.90, "retention_pct": 98.38, "cagr25": 51.98, "cagr50": 42.00, "delay1_cagr": 39.57, "annual": [148.74, 141.52, 6.86, 15.78]},
        "T9": {"cagr_pct": 51.040, "mdd_pct": -26.239, "sharpe": 1.625, "calmar": 1.945, "underwater": 456, "cum_pct": 468.988, "recent_pct": -2.86, "exposure_pct": 40.70, "retention_pct": 94.09, "cagr25": 43.75, "cagr50": 33.03, "delay1_cagr": 37.48, "annual": [129.84, 157.24, -2.57, -0.30]},
        "T10": {"cagr_pct": 50.452, "mdd_pct": -23.391, "sharpe": 1.639, "calmar": 2.157, "underwater": 456, "cum_pct": 459.710, "recent_pct": 1.83, "exposure_pct": 37.53, "retention_pct": 92.55, "cagr25": 43.50, "cagr50": 33.25, "delay1_cagr": 37.28, "annual": [117.19, 155.29, 1.41, 0.41]},
        "Regime": {"cagr_pct": 46.148, "mdd_pct": -22.354, "sharpe": 1.632, "calmar": 2.064, "underwater": 456, "cum_pct": 395.245, "recent_pct": 5.46, "exposure_pct": 35.77, "retention_pct": 82.70, "cagr25": 38.72, "cagr50": 27.86, "delay1_cagr": 33.35, "annual": [101.67, 134.90, 5.28, 0.17]},
        "Band": {"cagr_pct": 46.545, "mdd_pct": -25.164, "sharpe": 1.613, "calmar": 1.850, "underwater": 456, "cum_pct": 400.938, "recent_pct": 1.14, "exposure_pct": 38.15, "retention_pct": 84.66, "cagr25": 39.00, "cagr50": 27.92, "delay1_cagr": 33.52, "annual": [112.62, 136.06, 1.95, -0.80]},
        "Breadth": {"cagr_pct": 45.374, "mdd_pct": -20.844, "sharpe": 1.624, "calmar": 2.177, "underwater": 456, "cum_pct": 384.271, "recent_pct": 8.52, "exposure_pct": 34.06, "retention_pct": 81.33, "cagr25": 37.92, "cagr50": 27.04, "delay1_cagr": 30.15, "annual": [85.69, 140.21, 8.48, 0.04]},
        "Dgate": {"cagr_pct": 52.346, "mdd_pct": -19.759, "sharpe": 1.795, "calmar": 2.649, "underwater": 456, "cum_pct": 490.024, "recent_pct": 21.87, "exposure_pct": 34.76, "retention_pct": 82.52, "cagr25": 45.09, "cagr50": 34.42, "delay1_cagr": 36.43, "annual": [108.61, 134.88, 11.80, 9.01]},
        "Hybrid": {"cagr_pct": 54.517, "mdd_pct": -19.428, "sharpe": 1.762, "calmar": 2.806, "underwater": 456, "cum_pct": 526.299, "recent_pct": 17.02, "exposure_pct": 34.89, "retention_pct": 90.61, "cagr25": 48.14, "cagr50": 38.56, "delay1_cagr": 39.15, "annual": [117.19, 148.58, 8.83, 7.53]},
    }
    # ChatGPT 와의 차이표
    comp_rows = []
    for m in MODELS:
        c = chatgpt_table[m]
        mm = metrics_rep[m]
        yr = mm["yearly_return_pct"]
        ann = [yr.get(str(y)) for y in (2023, 2024, 2025, 2026)]
        row = {
            "model": m,
            "cagr_gpt": c["cagr_pct"], "cagr_audit": mm["cagr_pct"], "d_cagr": jnum(mm["cagr_pct"] - c["cagr_pct"], 4),
            "mdd_gpt": c["mdd_pct"], "mdd_audit": mm["mdd_pct"], "d_mdd": jnum(mm["mdd_pct"] - c["mdd_pct"], 4),
            "sharpe_gpt": c["sharpe"], "sharpe_audit": mm["sharpe"], "d_sharpe": jnum(mm["sharpe"] - c["sharpe"], 4),
            "calmar_gpt": c["calmar"], "calmar_audit": mm["calmar"], "d_calmar": jnum(mm["calmar"] - c["calmar"], 4),
            "uw_gpt": c["underwater"], "uw_audit": mm["underwater_days"],
            "cum_gpt": c["cum_pct"], "cum_audit": mm["total_return_pct"], "d_cum": jnum(mm["total_return_pct"] - c["cum_pct"], 3),
            "recent_gpt": c["recent_pct"], "recent_audit": mm["recent_2025_cum_pct"], "d_recent": jnum(mm["recent_2025_cum_pct"] - c["recent_pct"], 3),
            "exp_gpt": c["exposure_pct"], "exp_audit": mm["avg_exposure_pct"], "d_exp": jnum(mm["avg_exposure_pct"] - c["exposure_pct"], 3),
            "retention_gpt": c["retention_pct"], "retention_audit": mm["bigwin_retention_pct"], "d_retention": jnum(mm["bigwin_retention_pct"] - c["retention_pct"], 3) if mm["bigwin_retention_pct"] is not None else None,
            "annual_gpt": c["annual"],
            "annual_audit": ann,
        }
        comp_rows.append(row)
    comp_df = pd.DataFrame(comp_rows)
    comp_df.to_csv(out_dir / "comparison_chatgpt_vs_audit.csv", index=False)

    # ---------------------------------------------------------- 3) 전체 표 CSV
    def table_df(metrics, tag):
        rows = []
        for m in MODELS:
            mm = metrics[m]
            rows.append({
                "model": m,
                "cagr_pct": mm["cagr_pct"], "mdd_pct": mm["mdd_pct"], "sharpe": mm["sharpe"], "sortino": mm["sortino"], "calmar": mm["calmar"],
                "total_return_pct": mm["total_return_pct"],
                "underwater_days": mm["underwater_days"], "longest_recovery_days": mm["longest_recovery_days"], "ongoing_days": mm["ongoing_days"],
                "avg_exposure_pct": mm["avg_exposure_pct"], "avg_cash_pct": mm["avg_cash_pct"], "days_invested_pct": mm["days_invested_pct"],
                "turnover_per_year_x": mm["turnover_per_year_x"], "n_orders": mm["n_orders"], "n_roundtrips": mm["n_roundtrips"], "n_coin_entries": mm["n_coin_entries"],
                "recent_2025_cum_pct": mm["recent_2025_cum_pct"], "recent_2025_mdd_pct": mm["recent_2025_mdd_pct"], "recent_2025_sharpe": mm["recent_2025_sharpe"],
                "etf_window_cagr_pct": mm["etf_window_2024_09_cagr_pct"], "etf_window_mdd_pct": mm["etf_window_2024_09_mdd_pct"], "etf_window_sharpe": mm["etf_window_2024_09_sharpe"],
                "bigwin_retention_pct": mm.get("bigwin_retention_pct"),
                "y2022": mm["yearly_return_pct"].get("2022"), "y2023": mm["yearly_return_pct"].get("2023"), "y2024": mm["yearly_return_pct"].get("2024"),
                "y2025": mm["yearly_return_pct"].get("2025"), "y2026": mm["yearly_return_pct"].get("2026"),
                "max_target_sum": mm["max_target_sum"], "days_target_over_1": mm["days_target_over_1"], "cash_cap_binding_days": mm["cash_cap_binding_days"],
            })
        return pd.DataFrame(rows)

    tab_rep = table_df(metrics_rep, "repro")
    tab_flat = table_df(metrics_flat, "flat")
    tab_rep.to_csv(out_dir / "metrics_repro.csv", index=False)
    tab_flat.to_csv(out_dir / "metrics_identical_start.csv", index=False)

    # ---------------------------------------------------------- 4) 대형 수익 구간
    top_rows = []
    ep_day_mask = np.zeros((len(win_dates), E.NCOIN), dtype=bool)
    for rank, (gross, k, h, i) in enumerate(top, 1):
        ep_day_mask[h - i0 : i - i0 + 1, k] = True
        top_rows.append({
            "rank": rank, "coin": SYMBOLS[k], "entry_date": dates[h].strftime("%Y-%m-%d"), "exit_date": dates[i].strftime("%Y-%m-%d"),
            "days": int(i - h), "gross_return_pct": jnum(gross * 100, 2),
            "v7_contrib_pct_of_equity": jnum(float(res_rep["V7"].contrib[h - i0 : i - i0 + 1, k].sum() * 100), 3),
        })
    top_df = pd.DataFrame(top_rows)
    top_df.to_csv(out_dir / "bigwin_top22_episodes.csv", index=False)

    bigwin_rows = []
    for m in MODELS:
        res = res_rep[m]
        # 에피소드 날짜·종목에 대해 실제 보유 여부(종목별 pos_val > 0)
        held = res.pos_val > 1e-9
        cov = float(held[ep_day_mask].mean()) if ep_day_mask.any() else float("nan")
        # 에피소드 해당 종목 일별 기여 합 (V7 대비)
        v7_coin_sum = float(res_rep["V7"].contrib[ep_day_mask].sum())
        m_coin_sum = float(res.contrib[ep_day_mask].sum())
        ep_days = ep_day_mask.any(axis=1)
        ep_exposure = float((res.pos_val[ep_days].sum(axis=1) / res.equity[ep_days]).mean()) if ep_days.any() else float("nan")
        v7_ep_exposure = float((res_rep["V7"].pos_val[ep_days].sum(axis=1) / res_rep["V7"].equity[ep_days]).mean())
        # 에피소드 종목에 한정한 평균 비중 (그 종목을 들고 있었을 때의 비중 포함)
        epcoin_exp = float((res.pos_val[ep_day_mask] / res.equity[ep_days].repeat(1, axis=0)[ep_day_mask]
                            if False else res.pos_val[ep_day_mask] / np.broadcast_to(res.equity[:, None], res.pos_val.shape)[ep_day_mask]).mean())
        v7_epcoin_exp = float((res_rep["V7"].pos_val[ep_day_mask] / np.broadcast_to(res_rep["V7"].equity[:, None], res_rep["V7"].pos_val.shape)[ep_day_mask]).mean())
        bigwin_rows.append({
            "model": m,
            "gain_pct_of_equity": jnum(gains_rep[m] * 100, 3),
            "retention_vs_V7_pct": jnum(ret_rep[m], 2),
            "episode_day_held_coverage_pct": jnum(cov * 100, 2),
            "episode_day_exposure_pct": jnum(ep_exposure * 100, 2),
            "v7_episode_day_exposure_pct": jnum(v7_ep_exposure * 100, 2),
            "exposure_ratio_vs_V7": jnum(ep_exposure / v7_ep_exposure, 4),
            "exposure_adjusted_retention_pct": jnum(ret_rep[m] / (ep_exposure / v7_ep_exposure), 2) if ep_exposure > 0 else None,
            "episode_coin_weight_pct": jnum(epcoin_exp * 100, 3),
            "v7_episode_coin_weight_pct": jnum(v7_epcoin_exp * 100, 3),
            "episode_coin_weight_ratio_vs_V7": jnum(epcoin_exp / v7_epcoin_exp, 4) if v7_epcoin_exp > 0 else None,
            "contrib_on_episode_days_pct": jnum(m_coin_sum * 100, 3),
        })
    bigwin_df = pd.DataFrame(bigwin_rows)
    bigwin_df.to_csv(out_dir / "bigwin_retention.csv", index=False)

    # ---------------------------------------------------------- 5) 게이트 기여도
    gate_variants = [
        ("D", "D (기준)", dict()),
        ("D", "D + ETF", dict(gate_etf=True, gate_fng=False)),
        ("D", "D + FNG", dict(gate_etf=False, gate_fng=True)),
        ("D", "D + ETF + FNG (=Dgate)", dict(gate_etf=True, gate_fng=True)),
        ("T10", "T10 (기준)", dict()),
        ("T10", "T10 + ETF", dict(gate_etf=True, gate_fng=False)),
        ("T10", "T10 + FNG", dict(gate_etf=False, gate_fng=True)),
        ("T10", "T10 + ETF + FNG (=Hybrid)", dict(gate_etf=True, gate_fng=True)),
        ("V7", "V7(flat) 기준", dict()),
        ("V7", "V7(flat) + ETF", dict(gate_etf=True, gate_fng=False)),
        ("V7", "V7(flat) + FNG", dict(gate_etf=False, gate_fng=True)),
        ("V7", "V7(flat) + ETF + FNG (=FZ flat)", dict(gate_etf=True, gate_fng=True)),
    ]
    gate_rows = []
    gate_returns = {}
    for base, name, kw in gate_variants:
        rr = E.simulate(d, f, base, start_i=i0, **kw)
        rv = E.daily_returns(rr)
        gate_returns[name] = rv
        p = E.perf_stats(rv, rr.dates)
        m25 = rr.dates >= pd.Timestamp("2025-01-01")
        m24 = rr.dates >= pd.Timestamp("2024-09-01")
        p25 = E.perf_stats(rv[m25], rr.dates[m25])
        p24 = E.perf_stats(rv[m24], rr.dates[m24])
        gate_rows.append({
            "base": base, "variant": name,
            "cagr_pct": jnum(p["cagr_pct"], 3), "mdd_pct": jnum(p["mdd_pct"], 3), "sharpe": jnum(p["sharpe"], 4), "calmar": jnum(p["calmar"], 4),
            "avg_exposure_pct": jnum(rr.exposure.mean() * 100, 2), "turnover_per_year_x": jnum(rr.turnover.sum() / (len(rv) / E.YEAR_DAYS), 2),
            "recent_2025_cum_pct": jnum(p25["total_return_pct"], 2), "recent_2025_mdd_pct": jnum(p25["mdd_pct"], 3), "recent_2025_sharpe": jnum(p25["sharpe"], 4),
            "etf_window_2024_09_cagr_pct": jnum(p24["cagr_pct"], 3), "etf_window_2024_09_mdd_pct": jnum(p24["mdd_pct"], 3), "etf_window_2024_09_sharpe": jnum(p24["sharpe"], 4),
        })
    gate_df = pd.DataFrame(gate_rows)
    gate_df.to_csv(out_dir / "gate_contribution.csv", index=False)

    # ---------------------------------------------------------- 6) ChatGPT 한계 8가지 검증용 수치
    # (1)(2) big-win retention: 위에서 재현. (3) 회복기간: drawdown_stats 재현.
    # (4) Dgate 지연 CAGR: 아래 stress. (5) p값: 위 bootstrap.
    # (7) 초기 포지션: repro vs flat 차이 (V7/FZ) 및 2022-10-01 보유 상태.
    init_pos = {}
    for m in ["V7", "FZ"]:
        init_pos[m] = {
            "first_day_exposure_pct": jnum(res_rep[m].exposure[0] * 100, 2),
            "first_day_npos": int(res_rep[m].npos[0]),
            "flat_cagr_diff_pp": jnum(metrics_flat[m]["cagr_pct"] - metrics_rep[m]["cagr_pct"], 4),
            "flat_mdd_diff_pp": jnum(metrics_flat[m]["mdd_pct"] - metrics_rep[m]["mdd_pct"], 4),
            "flat_sharpe_diff": jnum(metrics_flat[m]["sharpe"] - metrics_rep[m]["sharpe"], 4),
        }

    # (8) ETF 가용 기간
    etf_avail_idx = np.where(f["etf_avail"])[0]
    etf_first = dates[etf_avail_idx[0]].strftime("%Y-%m-%d")
    etf_days_in_window = int(np.sum(f["etf_avail"][i0:]))
    etf_blocked_frac = float(np.mean(~f["etf_pass"][i0:][f["etf_avail"][i0:]]))
    fng_blocked_frac = float(np.mean(~f["fng_pass"][i0:]))
    etf_info = {
        "etf_first_observation": d["etf"]["date"].min().strftime("%Y-%m-%d"),
        "etf_last_observation": d["etf"]["date"].max().strftime("%Y-%m-%d"),
        "etf_rows": int(len(d["etf"])),
        "etf_first_25obs_date": d["etf"]["date"].iloc[24].strftime("%Y-%m-%d"),
        "etf_gate_first_usable_date_lag2": etf_first,
        "etf_available_days_in_window": etf_days_in_window,
        "window_days": int(len(win_dates)),
        "etf_available_share_pct": jnum(etf_days_in_window / len(win_dates) * 100, 2),
        "etf_blocked_share_when_available_pct": jnum(etf_blocked_frac * 100, 2),
        "etf_blocked_share_over_2024_09_plus_pct": jnum(float(np.mean(~f["etf_pass"][i0:][(win_dates >= pd.Timestamp("2024-09-01"))])) * 100, 2),
        "fng_first_observation": d["fng"]["date"].min().strftime("%Y-%m-%d"),
        "fng_last_observation": d["fng"]["date"].max().strftime("%Y-%m-%d"),
        "fng_rows": int(len(d["fng"])),
        "fng_blocked_share_window_pct": jnum(fng_blocked_frac * 100, 2),
        "fng_zero_issuer_etf_rows": int((d["etf"]["n_issuers_nonnull"] == 0).sum()),
        "etf_rows_with_fewer_than_10_issuers": int((d["etf"]["n_issuers_nonnull"] < 10).sum()),
    }

    # ---------------------------------------------------------- 7) 비용·지연·파라미터 민감도
    stress_rows = []
    for bp in [9, 15, 25, 50]:
        for m in MODELS:
            rr = E.simulate(d, f, m, bp=bp)
            rv = E.daily_returns(rr)
            p = E.perf_stats(rv, rr.dates)
            stress_rows.append({"type": "cost_bp", "level": bp, "model": m, "cagr_pct": jnum(p["cagr_pct"], 3), "mdd_pct": jnum(p["mdd_pct"], 3), "sharpe": jnum(p["sharpe"], 4), "calmar": jnum(p["calmar"], 4)})
    for delay in [0, 1, 2]:
        for m in MODELS:
            rr = E.simulate(d, f, m, delay=delay)
            rv = E.daily_returns(rr)
            p = E.perf_stats(rv, rr.dates)
            m25 = rr.dates >= pd.Timestamp("2025-01-01")
            p25 = E.perf_stats(rv[m25], rr.dates[m25])
            stress_rows.append({"type": "delay_days", "level": delay, "model": m, "cagr_pct": jnum(p["cagr_pct"], 3), "mdd_pct": jnum(p["mdd_pct"], 3), "sharpe": jnum(p["sharpe"], 4), "calmar": jnum(p["calmar"], 4), "recent_2025_cum_pct": jnum(p25["total_return_pct"], 2)})
    for m in ["FZ", "Dgate", "Hybrid"]:
        for lag in [1, 2, 3]:
            rr = E.simulate(d, f, m, etf_lag=lag)
            rv = E.daily_returns(rr)
            p = E.perf_stats(rv, rr.dates)
            m25 = rr.dates >= pd.Timestamp("2025-01-01")
            p25 = E.perf_stats(rv[m25], rr.dates[m25])
            stress_rows.append({"type": "etf_lag", "level": lag, "model": m, "cagr_pct": jnum(p["cagr_pct"], 3), "mdd_pct": jnum(p["mdd_pct"], 3), "sharpe": jnum(p["sharpe"], 4), "calmar": jnum(p["calmar"], 4), "recent_2025_cum_pct": jnum(p25["total_return_pct"], 2), "recent_2025_sharpe": jnum(p25["sharpe"], 4)})
    for cap in [1, 1.25, 1.5, 2]:
        for m in ["T9", "T10", "Hybrid"]:
            rr = E.simulate(d, f, m, cap=cap)
            rv = E.daily_returns(rr)
            p = E.perf_stats(rv, rr.dates)
            stress_rows.append({"type": "cap", "level": cap, "model": m, "cagr_pct": jnum(p["cagr_pct"], 3), "mdd_pct": jnum(p["mdd_pct"], 3), "sharpe": jnum(p["sharpe"], 4), "calmar": jnum(p["calmar"], 4)})
    stress_df = pd.DataFrame(stress_rows)
    stress_df.to_csv(out_dir / "stress_sensitivity.csv", index=False)

    # ETF 창/FNG 문턱 격자 (Dgate, Hybrid)
    grid_rows = []
    grid_rets = {}
    for base, gate_both in [("D", "D"), ("T10", "T10")]:
        for win in [15, 20, 25, 30, 40]:
            for thr in [10, 15, 20, 25]:
                rr = E.simulate(d, f, base, etf_n=win, fng_thr=thr, gate_etf=True, gate_fng=True)
                rv = E.daily_returns(rr)
                grid_rets[f"{gate_both}_w{win}_t{thr}"] = rv
                p = E.perf_stats(rv, rr.dates)
                grid_rows.append({"base": gate_both, "etf_window": win, "fng_threshold": thr,
                                  "cagr_pct": jnum(p["cagr_pct"], 3), "mdd_pct": jnum(p["mdd_pct"], 3), "sharpe": jnum(p["sharpe"], 4), "calmar": jnum(p["calmar"], 4)})
    grid_df = pd.DataFrame(grid_rows)
    grid_df.to_csv(out_dir / "gate_grid_sensitivity.csv", index=False)

    # ---------------------------------------------------------- 8) 부트스트랩
    X = np.column_stack([r_rep[m] for m in MODELS])
    boot_chatgpt = chatgpt_bootstrap(X, MODELS, "D")
    boot_rows = []
    for blk, rows in boot_chatgpt.items():
        for m, v in rows.items():
            boot_rows.append({"block": blk, "model": m, "sharpe_delta_lo": v["sharpe_delta_ci95"][0], "sharpe_delta_hi": v["sharpe_delta_ci95"][1],
                              "p_mdd_deeper_20": v["p_mdd_deeper_than_20pct"], "adjusted_p_mean_logret": v["adjusted_p_mean_logret"]})
    pd.DataFrame(boot_rows).to_csv(out_dir / "bootstrap_chatgpt_replication.csv", index=False)

    pairs = [("Dgate", "D"), ("Hybrid", "T10"), ("Hybrid", "D"), ("Hybrid", "FZ"), ("Dgate", "FZ"), ("FZ", "D"), ("FZ", "V7"), ("T9", "D"), ("T10", "D"), ("Dgate", "T10"), ("Hybrid", "V7"), ("Dgate", "V7"), ("D", "V7")]
    pair_rows = []
    for a, b in pairs:
        pb = paired_block_bootstrap(r_rep[a], r_rep[b], block=20, B=4000, seed=20261220)
        pb["model_a"], pb["model_b"] = a, b
        pair_rows.append(pb)
    pair_df = pd.DataFrame(pair_rows)[["model_a", "model_b", "obs_delta_cagr_pp", "delta_cagr_ci95_pp", "p1_delta_cagr_le_0", "obs_delta_sharpe", "delta_sharpe_ci95", "p1_delta_sharpe_le_0", "p_mdd_a_le_minus20", "p_mdd_b_le_minus20"]]
    pair_df.to_csv(out_dir / "bootstrap_pairs.csv", index=False)

    # 게이트 격자(40종)에 대한 max-T 다중검정: 각 기준(D 또는 T10) 대비 평균 로그수익 개선
    mt_rows = []
    rng = np.random.default_rng(20261220)
    block = 20
    B_mt = 2000
    n = len(win_dates)
    chunk_mt = 100
    for base in ["D", "T10"]:
        keys = [f"{base}_w{w}_t{t}" for w in [15, 20, 25, 30, 40] for t in [10, 15, 20, 25]]
        Yg = np.log1p(np.column_stack([grid_rets[k] for k in keys]))
        Yb = np.log1p(r_rep[base])
        obs = (Yg - Yb[:, None]).mean(0)
        mx_all = []
        for _ in range(B_mt // chunk_mt):
            ix_mt = circular_bootstrap_indices(n, block, chunk_mt, rng)
            z = Yg[ix_mt] - Yb[ix_mt][:, :, None]
            avg = z.mean(1) - obs
            mx_all.append(avg.max(1))
        mx = np.concatenate(mx_all)
        for k, key in enumerate(keys):
            p_adj = (1 + np.sum(mx >= obs[k])) / (B_mt + 1)
            mt_rows.append({"base": base, "variant": key, "obs_mean_logret_diff_bp": jnum(obs[k] * 1e4, 3),
                            "max_t_adjusted_p": jnum(p_adj, 4), "bonferroni_alpha_0_05_over_40": 0.00125})
    pd.DataFrame(mt_rows).to_csv(out_dir / "multiple_testing_gate_grid.csv", index=False)

    # ---------------------------------------------------------- 9) 노출 vs 선별력
    exposure_rows = []
    avg_exp_D = float(res_rep["D"].exposure.mean())
    for m in MODELS:
        ix = float(res_rep[m].exposure.mean()) / avg_exp_D
        rs = r_rep["D"] * ix
        p = E.perf_stats(rs, win_dates)
        exposure_rows.append({
            "model": m, "avg_exposure_pct": jnum(res_rep[m].exposure.mean() * 100, 2),
            "exposure_ratio_to_D": jnum(ix, 4),
            "scaled_D_cagr_pct": jnum(p["cagr_pct"], 3), "scaled_D_mdd_pct": jnum(p["mdd_pct"], 3), "scaled_D_sharpe": jnum(p["sharpe"], 4), "scaled_D_calmar": jnum(p["calmar"], 4),
            "model_cagr_pct": metrics_rep[m]["cagr_pct"], "model_mdd_pct": metrics_rep[m]["mdd_pct"], "model_sharpe": metrics_rep[m]["sharpe"], "model_calmar": metrics_rep[m]["calmar"],
        })
    exp_df = pd.DataFrame(exposure_rows)
    exp_df.to_csv(out_dir / "exposure_scaled_D.csv", index=False)

    reg_rows = []
    for m, base in [("Dgate", "D"), ("Hybrid", "T10"), ("Hybrid", "D"), ("Dgate", "T10"), ("FZ", "V7"), ("T10", "D"), ("Hybrid", "V7"), ("D", "V7")]:
        h = hac_alpha_beta(r_rep[m], r_rep[base], lags=5)
        h["model"], h["base"] = m, base
        reg_rows.append(h)
    reg_df = pd.DataFrame(reg_rows)[["model", "base", "alpha_daily_bp", "alpha_annualized_simple_pct", "beta", "t_alpha", "t_beta", "r2"]]
    reg_df.to_csv(out_dir / "regression_vs_base.csv", index=False)

    # 무작위 게이트 플라시보: 실제 게이트 시리즈를 원형 이동(같은 차단 비율·자기상관 유지, 시장 정렬 파괴)
    def shifted_gates(shift_etf, shift_fng):
        ep = f["etf_pass"].copy()
        fp = f["fng_pass"].copy()
        ea = np.where(f["etf_avail"])[0]
        if len(ea):
            seg = ep[ea[0] : i0 + n].copy()
            ep[ea[0] : i0 + n] = np.roll(seg, shift_etf % len(seg))
        seg_f = fp[i0 : i0 + n].copy()
        fp[i0 : i0 + n] = np.roll(seg_f, shift_fng % n)
        return ep, fp

    rng_pl = np.random.default_rng(20261221)
    n_pl = 300
    placebo = {}
    for base, label in [("D", "Dgate_base_D"), ("T10", "Hybrid_base_T10")]:
        cagrs, sharps, mdds, cals, exps = [], [], [], [], []
        for _ in range(n_pl):
            ep, fp = shifted_gates(int(rng_pl.integers(0, max(1, n // 2))), int(rng_pl.integers(0, n)))
            rr = E.simulate(d, f, base, gate_etf=True, gate_fng=True, etf_pass_arr=ep, fng_pass_arr=fp)
            rv = E.daily_returns(rr)
            p = E.perf_stats(rv, rr.dates)
            cagrs.append(p["cagr_pct"]); sharps.append(p["sharpe"]); mdds.append(p["mdd_pct"]); cals.append(p["calmar"]); exps.append(rr.exposure.mean() * 100)
        cagrs, sharps, mdds, cals, exps = map(np.array, (cagrs, sharps, mdds, cals, exps))
        actual = metrics_rep["Dgate" if base == "D" else "Hybrid"]
        act_exp = actual["avg_exposure_pct"]
        msub = np.abs(exps - act_exp) <= 3.0
        use_matched = bool(msub.sum() >= 20)
        def qsub(arr, q):
            return jnum(np.quantile(arr[msub], q), 4) if use_matched else None
        placebo[label] = {
            "draws": n_pl,
            "null_avg_exposure_pct": jnum(exps.mean(), 2), "actual_avg_exposure_pct": act_exp,
            "exposure_matched_subset_n": int(msub.sum()) if use_matched else None,
            "placebo_note": "원형 이동 플라시보는 평균 노출이 28%대로 실제(35%)보다 낮다(실제 게이트는 원래 노출이 낮은 국면에 차단이 몰림). 노출을 맞춘 대조는 Bernoulli 무작위 노출 축소 표를 사용. Sharpe는 스케일 불변이라 이동 플라시보에서도 비교 가능.",
            "cagr_pct": {"actual": actual["cagr_pct"], "null_mean": jnum(cagrs.mean(), 3), "null_p95": jnum(np.quantile(cagrs, 0.95), 3), "actual_percentile": jnum(float((cagrs < actual["cagr_pct"]).mean() * 100), 1),
                         "matched_mean": jnum(cagrs[msub].mean(), 3) if use_matched else None, "matched_p95": qsub(cagrs, 0.95), "matched_pct_actual_above": jnum(float((cagrs[msub] < actual["cagr_pct"]).mean() * 100), 1) if use_matched else None},
            "sharpe": {"actual": actual["sharpe"], "null_mean": jnum(sharps.mean(), 4), "null_p95": jnum(np.quantile(sharps, 0.95), 4), "actual_percentile": jnum(float((sharps < actual["sharpe"]).mean() * 100), 1),
                       "matched_mean": jnum(sharps[msub].mean(), 4) if use_matched else None, "matched_p95": qsub(sharps, 0.95), "matched_pct_actual_above": jnum(float((sharps[msub] < actual["sharpe"]).mean() * 100), 1) if use_matched else None},
            "mdd_pct": {"actual": actual["mdd_pct"], "null_mean": jnum(mdds.mean(), 3), "null_p95": jnum(np.quantile(mdds, 0.95), 3), "actual_percentile": jnum(float((mdds < actual["mdd_pct"]).mean() * 100), 1),
                        "matched_mean": jnum(mdds[msub].mean(), 3) if use_matched else None, "matched_p05": jnum(np.quantile(mdds[msub], 0.05), 3) if use_matched else None},
            "calmar": {"actual": actual["calmar"], "null_mean": jnum(cals.mean(), 4), "null_p95": jnum(np.quantile(cals, 0.95), 4), "actual_percentile": jnum(float((cals < actual["calmar"]).mean() * 100), 1),
                       "matched_mean": jnum(cals[msub].mean(), 4) if use_matched else None, "matched_p95": qsub(cals, 0.95)},
        }
    # 무작위 노출 축소 대조: D 일일 수익률에 Bernoulli(p) 마스크 (평균 노출 비율과 같은 p)
    rng_be = np.random.default_rng(20261222)
    bern = {}
    for m in ["Dgate", "Hybrid", "FZ", "T10", "Breadth"]:
        p_hold = float(res_rep[m].exposure.mean() / avg_exp_D)
        cagrs, sharps, mdds = [], [], []
        for _ in range(1000):
            mask = rng_be.random(n) < p_hold
            rv = r_rep["D"] * mask
            p = E.perf_stats(rv, win_dates)
            cagrs.append(p["cagr_pct"]); sharps.append(p["sharpe"]); mdds.append(p["mdd_pct"])
        cagrs, sharps, mdds = map(np.array, (cagrs, sharps, mdds))
        bern[m] = {"p_hold": jnum(p_hold, 4), "draws": 1000,
                   "cagr_mean": jnum(cagrs.mean(), 3), "cagr_p95": jnum(np.quantile(cagrs, 0.95), 3), "cagr_actual": metrics_rep[m]["cagr_pct"],
                   "sharpe_mean": jnum(sharps.mean(), 4), "sharpe_p95": jnum(np.quantile(sharps, 0.95), 4), "sharpe_actual": metrics_rep[m]["sharpe"],
                   "mdd_mean": jnum(mdds.mean(), 3), "mdd_p05": jnum(np.quantile(mdds, 0.05), 3), "mdd_actual": metrics_rep[m]["mdd_pct"]}

    # ---------------------------------------------------------- 10) 워크포워드 (확장 창, 사후 선택)
    def sr_models(x):
        return x.mean(axis=1) / x.std(axis=1, ddof=1) * np.sqrt(365)

    wf_rows = []
    for year in [2024, 2025, 2026]:
        train = win_dates.year < year
        k = int(np.argmax(sr_models(X[train].T)))
        rv = r_rep[MODELS[k]][win_dates.year == year]
        p = E.perf_stats(rv, win_dates[win_dates.year == year])
        wf_rows.append({"year": year, "selected": MODELS[k], "cum_pct": jnum(p["total_return_pct"], 2), "cagr_pct": jnum(p["cagr_pct"], 3), "mdd_pct": jnum(p["mdd_pct"], 3), "sharpe": jnum(p["sharpe"], 4)})
    wf_df = pd.DataFrame(wf_rows)
    wf_df.to_csv(out_dir / "walkforward_expanding.csv", index=False)

    # ---------------------------------------------------------- 11) 벤치마크
    btc = d["close"][:, 0]
    btc_ret = np.zeros(len(win_dates))
    btc_ret[0] = btc[i0] / btc[i0 - 1] - 1.0
    btc_ret[1:] = btc[i0 + 1 :] / btc[i0:-1] - 1.0
    p_btc = E.perf_stats(btc_ret, win_dates)
    # 동일가중 10종목 매수보유(일별 리밸런싱, 비용 0)
    ew = d["close"][i0:] / np.vstack([d["close"][i0 - 1 : i0], d["close"][i0:-1]])
    ew = np.where(np.isnan(ew), 1.0, ew)
    ew_ret = ew.mean(axis=1) - 1.0
    p_ew = E.perf_stats(ew_ret, win_dates)
    benchmarks = {"BTC_buyhold": {k: jnum(v, 3) if isinstance(v, (float, np.floating)) else v for k, v in p_btc.items()},
                  "EqualWeight_10_buyhold": {k: jnum(v, 3) if isinstance(v, (float, np.floating)) else v for k, v in p_ew.items()}}

    # ---------------------------------------------------------- 11b) 깨끗한 동일 시작 모드 부가 검증
    # (a) 7개 기준표 충족 여부 (ChatGPT README 의 기준표)
    def criteria(mm):
        c = {
            "CAGR>=45": mm["cagr_pct"] >= 45.0,
            "MDD>=-20": mm["mdd_pct"] >= -20.0,
            "Sharpe>=1.8": mm["sharpe"] >= 1.8,
            "Calmar>=2.25": mm["calmar"] >= 2.25,
            "underwater<=300": mm["underwater_days"] <= 300,
            "bigwin_retention>=95": (mm.get("bigwin_retention_pct") or 0) >= 95.0,
            "recent_2025>0": (mm.get("recent_2025_cum_pct") or 0) > 0,
        }
        return {"pass": c, "n_pass": int(sum(c.values())), "n_criteria": len(c), "all_pass": bool(all(c.values()))}

    criteria_repro = {m: criteria(metrics_rep[m]) for m in MODELS}
    criteria_flat = {m: criteria(metrics_flat[m]) for m in MODELS}
    pd.DataFrame([{"model": m, **{k: v for k, v in criteria_repro[m]["pass"].items()}, "n_pass": criteria_repro[m]["n_pass"]} for m in MODELS]).to_csv(out_dir / "criteria_7_repro.csv", index=False)

    # (b) 미래참조(전방 누출) 수치 검증: 2024-12-31 에서 데이터를 자른 뒤 다시 계산해
    #     같은 날짜까지의 일별 수익률이 완전히 같은지 확인.
    k_cut = int(np.where(dates == pd.Timestamp("2024-12-31"))[0][0])
    d2 = dict(d)
    d2["dates"] = dates[: k_cut + 1]
    for key in ["open", "close", "open_f", "close_f"]:
        d2[key] = d[key][: k_cut + 1]
    d2["end_i"] = k_cut
    f2 = E.build_features(d2)
    prefix = {}
    for m in ["V7", "FZ", "D", "T10", "Dgate", "Hybrid"]:
        r2 = E.daily_returns(E.simulate(d2, f2, m, start_i=i0))
        r_full = r_flat[m]
        k = len(r2)
        prefix[m] = {"n_days_compared": int(k), "max_abs_diff": jnum(float(np.max(np.abs(r2 - r_full[:k]))), 12), "identical": bool(np.max(np.abs(r2 - r_full[:k])) < 1e-12)}

    # (c) 대형 수익 구간(top 3% 22개 V7 신호 에피소드) 신호를 통째로 차단하고 재실행
    f_blk = dict(f)
    S_blk = f["sig"].copy()
    for _, k, h, i in top:
        S_blk[h - 1 : i - 1, k] = False
    f_blk["sig"] = S_blk
    ep_block_rows = []
    for m in MODELS:
        rr = E.simulate(d, f_blk, m)
        rv = E.daily_returns(rr)
        p = E.perf_stats(rv, rr.dates)
        ep_block_rows.append({"model": m, "cagr_pct_base": metrics_rep[m]["cagr_pct"], "cagr_pct_excl_top22": jnum(p["cagr_pct"], 3),
                              "delta_cagr_pp": jnum(p["cagr_pct"] - metrics_rep[m]["cagr_pct"], 3), "mdd_pct_base": metrics_rep[m]["mdd_pct"],
                              "mdd_pct_excl_top22": jnum(p["mdd_pct"], 3), "sharpe_base": metrics_rep[m]["sharpe"], "sharpe_excl_top22": jnum(p["sharpe"], 4)})
    pd.DataFrame(ep_block_rows).to_csv(out_dir / "episode_block_top22.csv", index=False)

    v9v10_evidence = {
        "searched": [
            "git ls-remote / all local refs / git log --all of kimjunha93/eth-price-engine (main, research/portfolio-audit-20261220, research/v6-flow, chatgpt/phase3-integrity-fix, codex/*)",
            "git grep -nE 'V9|V10|Dgate|Hybrid' across every ref, all .md/.py/.json/.txt files",
            "local workspace /workspace/** (work_research, work_v7_deep, v6exp, v50work, work, scratch, tmp-work, scripts, memory, handoffs)",
            "memory/history/*.jsonl (2026-12-15 ~ 2026-12-20) user/assistant text",
        ],
        "found_original_v9_v10_rules": False,
        "note": "저장소·로컬·git 이력 어디에도 V9·V10 원본 규칙/코드가 없다. check.py 의 T9·T10 은 README 스스로 '가정'이라 밝힌 재구성이며, '이전 V10의 51.29%, −23.87%는 재현 확정할 수 없다'고 적고 있다. 찾은 관련 문서는 V8-D(V8_PORTFOLIO_CROSSCHECK_20261220.md, v8d-independent/), FZ2027-1(FREEZE_2027.md, final-synthesis/), v10-audit/README.md 뿐이다.",
        "assumed_T9": "D + 목표 1.5배 상한(cap) + |목표−현재|<1%p 면 거래 생략(band), 항상 적용",
        "assumed_T10": "D + BTC 비강세(H=false: BTC<SMA200 또는 BTC<SMA50 이하)일 때 목표 ×0.75, 강세(H=true)일 때만 1.5배 cap·1%p band 적용",
        "consequence": "Hybrid는 '정확한 V10 원본 + 신규 필터'가 아니라 '가정으로 재구성한 T10 + ETF/FNG 필터'다. V9·V10 원본과 재구성의 일치 여부는 검증 불가.",
    }
    score_rubric_evidence = {
        "searched": [
            "all repo refs: no file containing 82/85/85/86 score rubric or evaluation criteria mapping",
            "local workspace work_research/** and memory/** (topics, episodes, history)",
            "today's transcript: only the user request lists V7 82 / V8-D 85 / V9 85 / V10 86; the only scoring prompt in history (2026-12-20 00:27) is a 5-item × 20-point framework for V7/FZ2027-1, with no numeric rubric or results",
        ],
        "rubric_recoverable": False,
        "action": "지시대로 임의 점수를 부여하지 않는다. ChatGPT README 도 '점수 환산표는 확인되지 않아 새 점수는 부여하지 않았다'고 기록한다.",
    }

    # ---------------------------------------------------------- 12) 원장 저장
    for m in MODELS:
        res = res_rep[m]
        df = pd.DataFrame({
            "date": res.dates.strftime("%Y-%m-%d"),
            "equity": np.round(res.equity, 8),
            "cash": np.round(res.cash, 8),
            "invested": np.round(res.invested, 8),
            "exposure": np.round(res.exposure, 8),
            "turnover": np.round(res.turnover, 8),
            "npos": res.npos,
        })
        df.to_csv(led_dir / f"equity_{m}.csv", index=False)
    for m in ["V7", "FZ"]:
        tt = res_rep[m].trades
        tt[tt["exit_date"] >= E.START].to_csv(led_dir / f"roundtrips_{m}.csv", index=False)
    for m in ["D", "T9", "T10", "Dgate", "Hybrid", "FZ"]:
        oo = res_rep[m].orders
        oo[oo["date"] >= E.START].to_csv(led_dir / f"orders_{m}.csv", index=False)
    # 종목별 일별 기여도 (핵심 5종)
    for m in ["V7", "FZ", "D", "T10", "Dgate", "Hybrid"]:
        c = res_rep[m].contrib
        pd.DataFrame(c, index=res_rep[m].dates.strftime("%Y-%m-%d"), columns=SYMBOLS).round(8).to_csv(led_dir / f"contrib_{m}.csv")

    # ---------------------------------------------------------- 13) 결과 JSON
    results = {
        "meta": {
            "generated_at": pd.Timestamp.now().strftime("%Y-%m-%d %H:%M:%S"),
            "window": [E.START, E.END],
            "window_days": int(len(win_dates)),
            "universe": SYMBOLS,
            "models": MODELS,
            "data_sha1": d["sha"],
            "note": "ChatGPT check.py 미import 독립 구현. repro 모드=V7/FZ만 2013-12-27부터 런 후 절단(재현용), flat 모드=11종 모두 2022-10-01 현금 1.0 동일 시작(감사용).",
        },
        "data_checks": data_checks(d, f),
        "chatgpt_vs_audit": comp_rows,
        "metrics_repro": metrics_rep,
        "metrics_identical_start": metrics_flat,
        "bigwin": {"n_episodes": len(events), "n_top": len(top), "top_episodes": top_rows, "retention": bigwin_rows},
        "gate_contribution": gate_rows,
        "limit_checks": {"init_positions": init_pos, "etf_info": etf_info},
        "stress_sensitivity": stress_rows,
        "gate_grid_sensitivity": grid_rows,
        "bootstrap_chatgpt": boot_chatgpt,
        "bootstrap_pairs": pair_rows,
        "multiple_testing_gate_grid": mt_rows,
        "exposure_scaled_D": exposure_rows,
        "regression_vs_base": reg_rows,
        "placebo_shifted_gates": placebo,
        "bernoulli_random_exposure": bern,
        "walkforward_expanding": wf_rows,
        "benchmarks": benchmarks,
        "criteria_7_repro": criteria_repro,
        "criteria_7_flat": criteria_flat,
        "prefix_invariance": prefix,
        "episode_block_top22": ep_block_rows,
        "v9v10_evidence": v9v10_evidence,
        "score_rubric_evidence": score_rubric_evidence,
        "runtime_sec": round(time.time() - t0, 1),
    }
    write_json(results, out_dir / "results.json")
    print("done in", round(time.time() - t0, 1), "s ->", out_dir)


def data_checks(d, f):
    """A. 데이터·회계 점검 요약."""
    raw = d["close_df"]
    dates = d["dates"]
    i0 = d["start_i"]
    op = d["open_df"]
    cl = d["close_df"]
    # 결측·중복·달력
    dup = int(pd.read_csv(E.repo_root() / "research/v7-deep-audit/data/bithumb_daily.csv").duplicated(["coin", "date"]).sum()) if E.repo_root().exists() else None
    # OHLC 정합
    r = pd.read_csv(E.repo_root() / "research/v7-deep-audit/data/bithumb_daily.csv", parse_dates=["date"])
    bad = int(((r.high < r[["open", "close"]].max(axis=1)) | (r.low > r[["open", "close"]].min(axis=1)) | (r.open <= 0) | (r.close <= 0)).sum())
    gaps = dates.to_series().diff()
    gaps_big = [(str(dates[i].date()), str(gaps.iloc[i].days)) for i in range(len(dates)) if gaps.iloc[i] > pd.Timedelta(days=1)]
    inwin_gap = int((gaps[i0:] > pd.Timedelta(days=1)).sum())
    etf = d["etf"]
    fng = d["fng"]
    etf_gaps = etf["date"].diff()
    fng_gaps = fng["date"].diff()
    # 게이트 lag 실제 검증: 각 봉 b에서 사용된 ETF 관측일/ FNG 관측일의 최대값
    e_obs = etf["date"].to_numpy(dtype="datetime64[D]")
    f_obs = fng["date"].to_numpy(dtype="datetime64[D]")
    day = dates.to_numpy(dtype="datetime64[D]")
    etf_lag_min = None
    idx = np.searchsorted(e_obs, day - np.timedelta64(2, "D"), side="right") - 1
    ok = idx >= 0
    if ok.any():
        etf_lag_min = int(np.min((day[ok] - e_obs[idx[ok]]).astype(int)))
    fidx = np.searchsorted(f_obs, day - np.timedelta64(1, "D"), side="right") - 1
    fok = fidx >= 0
    fng_lag_min = int(np.min((day[fok] - f_obs[fidx[fok]]).astype(int))) if fok.any() else None
    # 파생: slope와 사용 요약
    return {
        "hashes_ok": all(v["ok"] for v in d["sha"].values()),
        "bithumb_rows": int(len(r)),
        "bithumb_duplicates": dup,
        "bithumb_ohlc_violations": bad,
        "bithumb_gaps_gt_1day": gaps_big,
        "bithumb_gaps_in_window": inwin_gap,
        "window_nan_close": int(cl.iloc[i0:].isna().sum().sum()),
        "window_nan_open": int(op.iloc[i0:].isna().sum().sum()),
        "window_flat_ohlc": int(((op.iloc[i0:] <= 0) | (cl.iloc[i0:] <= 0)).sum().sum()),
        "coins_listed_by_window_start": {c: str(cl[c].first_valid_index().date()) for c in E.SYMBOLS},
        "etf_rows": int(len(etf)),
        "etf_duplicate_dates": int(etf["date"].duplicated().sum()),
        "etf_nan": int(etf.isna().sum().sum()),
        "etf_weekend_rows": int((etf["date"].dt.dayofweek >= 5).sum()),
        "etf_missing_calendar_days_between": int((etf["date"].max() - etf["date"].min()).days + 1 - len(etf)),
        "etf_zero_flow_zero_issuer_rows": int(((etf["n_issuers_nonnull"] == 0)).sum()),
        "etf_issuers_lt10_rows": int((etf["n_issuers_nonnull"] < 10).sum()),
        "etf_issuers_values": etf["n_issuers_nonnull"].value_counts().to_dict(),
        "etf_min_date": str(etf["date"].min().date()),
        "etf_max_date": str(etf["date"].max().date()),
        "fng_rows": int(len(fng)),
        "fng_duplicate_dates": int(fng["date"].duplicated().sum()),
        "fng_nan": int(fng.isna().sum().sum()),
        "fng_gaps_gt_1day": [(str(fng["date"].iloc[i].date()), int(fng_gaps.iloc[i].days)) for i in range(len(fng)) if fng_gaps.iloc[i] > pd.Timedelta(days=1)],
        "fng_timestamp_utc_hour_values": sorted(pd.to_datetime(fng["timestamp"], unit="s", utc=True).dt.hour.unique().tolist()),
        "fng_date_equals_utc_date_share": float((pd.to_datetime(fng["timestamp"], unit="s", utc=True).dt.tz_convert(None).dt.normalize() == fng["date"]).mean()),
        "etf_gate_observed_lag_min_days": etf_lag_min,
        "fng_gate_observed_lag_min_days": fng_lag_min,
        "first_etf25_valid_obs_date": str(etf["date"].iloc[24].date()),
        "first_etf_gate_usable_bar": str(dates[np.where(f["etf_avail"])[0][0]].date()),
    }


if __name__ == "__main__":
    main()
