"""과최적화 검증: 구간 분리, ETF 구간, 블록 부트스트랩(30일), White's Reality Check,
이웃 파라미터 안정성, 최고 기여 거래 제거 민감도, 지표 개수별 과최적화 비율.
"""
from __future__ import annotations

import json
import pickle
import time
from pathlib import Path

import numpy as np
import pandas as pd

import common as C
import modes as M
import sweep as S

HERE = Path(__file__).resolve().parent
RES = HERE / "results"

BLOCK = 30
SEED = 20261225

# V7(E1) 기준선 (17시 마감) — core.py / fast engine 일치 확인 완료
BASE = dict(full_cagr=67.922, full_mdd=61.44, full_calmar=1.105, full_sharpe=1.2245, trades=144,
            win_rate=31.94, final=123.0013, exposure=44.02,
            is_cagr=120.30, is_mdd=61.44, is_calmar=1.958, is_sharpe=1.517,
            oos_cagr=32.788, oos_mdd=35.648, oos_calmar=0.920, oos_sharpe=0.913,
            etf_cagr=43.66, etf_mdd=35.648, etf_calmar=1.225, etf_sharpe=1.102)

_G = {}


def _setup():
    if "_D" not in _G:
        D = C.Data()
        modes = M.build_all_modes(D)
        _G["_D"] = D
        _G["_modes"] = modes
        _G["_atr"] = {10: C.atr(D.h, D.l, D.c, 10), 12: C.atr(D.h, D.l, D.c, 12),
                      14: C.atr(D.h, D.l, D.c, 14), 16: C.atr(D.h, D.l, D.c, 16)}


def strategy_pos(u):
    _setup()
    D = _G["_D"]
    modes = _G["_modes"]
    if u["tier"] == "C":
        E = modes[u["entry_idx"][0]]["E"].copy()
        for i in u["entry_idx"][1:]:
            E &= modes[i]["E"]
        atr_key, mult = u["trail"]
        n_atr = 14 if atr_key == "atr14" else 10
        pos, trades = C.run_trailing(E, _G["_atr"][n_atr], mult, D)
        return pos, C.daily_returns(pos, D), trades
    E = modes[u["entry_idx"][0]]["E"].copy()
    for i in u["entry_idx"][1:]:
        E &= modes[i]["E"]
    X = modes[u["exit_idx"][0]]["X"].copy()
    for i in u["exit_idx"][1:]:
        X |= modes[i]["X"]
    pos = C.pos_from_signals(E, X, D.start)
    return pos, C.daily_returns(pos, D), C.trades_from_pos(pos)


# --------------------------------------------------------------- bootstrap weights
def circular_block_weights(n, B, L=BLOCK, seed=SEED):
    rng = np.random.default_rng(seed)
    nb = int(np.ceil(n / L))
    starts = rng.integers(0, n, size=(B, nb))
    idx = (starts[:, :, None] + np.arange(L)[None, None, :]) % n
    idx = idx.reshape(B, -1)[:, :n]
    W = np.zeros((B, n), np.float32)
    for b in range(B):
        W[b] = np.bincount(idx[b], minlength=n)
    W /= n
    return W


def sharpe_from_moments(m1, m2):
    var = m2 - m1 * m1
    sd = np.sqrt(np.maximum(var, 0))
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(sd > 0, m1 / sd * np.sqrt(365), 0.0)


# ------------------------------------------------------------------ RC over family
def _chunk_worker(args):
    idxs, chunk = args
    _setup()
    D = _G["_D"]
    n = D.n - D.start
    R = np.zeros((n, len(idxs)), np.float32)
    for j, k in enumerate(idxs):
        _, r, _ = strategy_pos(_G["unique"][k])
        R[:, j] = r[D.start:].astype(np.float32)
    return chunk, R


def reality_check(uniques, r_bench, tier_a_mask, B=2000, L=BLOCK, seed=SEED, chunk=1000, procs=4):
    """White's Reality Check (centered max-statistic bootstrap) on
       (a) 연환산 평균 일별수익률 차이, (b) 평균 로그수익률 차이(=CAGR 차이의 근사).
    + 전략별 블록부트스트랩 p값(비중심 백분위: 부트샘플에서 벤치마크를 못 이긴 비율).
    """
    from multiprocessing import Pool
    _setup()
    D = _G["_D"]
    n = D.n - D.start
    rb = r_bench[D.start:].astype(np.float32)
    rb_log = np.log1p(rb.astype(np.float64)).astype(np.float32)
    W = circular_block_weights(n, B, L, seed)
    tasks = [(list(range(i, min(i + chunk, len(uniques)))), i) for i in range(0, len(uniques), chunk)]
    max_all_mean = np.full(B, -np.inf, np.float32)
    max_all_log = np.full(B, -np.inf, np.float32)
    max_a_mean = np.full(B, -np.inf, np.float32)
    max_a_log = np.full(B, -np.inf, np.float32)
    V_all_mean = -np.inf; V_all_log = -np.inf
    V_a_mean = -np.inf; V_a_log = -np.inf
    M = len(uniques)
    p_mean = np.zeros(M, np.float32); p_sh = np.zeros(M, np.float32)
    dsharpe = np.zeros(M, np.float32); dmean = np.zeros(M, np.float32); dlog = np.zeros(M, np.float32)

    b1 = W @ rb; b2 = W @ (rb * rb)
    sh_b = sharpe_from_moments(b1, b2)
    sh_obs_b = float(rb.mean() / rb.std(ddof=0) * np.sqrt(365))

    t0 = time.time()
    with Pool(procs) as pool:
        for chunk_i, R in pool.imap(_chunk_worker, tasks):
            i0 = chunk_i; c = R.shape[1]; i1 = i0 + c
            # --- 평균 수익률 차이 (일별 단위)
            d = R - rb[:, None]
            colmean = d.mean(0)
            V_all_mean = max(V_all_mean, float(colmean.max()))
            dmean[i0:i1] = colmean * 365 * 100
            Dc = d - colmean[None, :]
            S1 = W @ Dc
            max_all_mean = np.maximum(max_all_mean, S1.max(axis=1))
            p_mean[i0:i1] = (W @ d <= 0).mean(axis=0)  # 비중심 백분위 p
            # --- 로그수익률 차이
            Rlog = np.log1p(R.astype(np.float64)).astype(np.float32)
            dlog_m = Rlog - rb_log[:, None]
            cml = dlog_m.mean(0)
            V_all_log = max(V_all_log, float(cml.max()))
            dlog[i0:i1] = cml * 365 * 100
            Sc = W @ (dlog_m - cml[None, :])
            max_all_log = np.maximum(max_all_log, Sc.max(axis=1))
            # --- Sharpe 차이 (후보별 p)
            m1 = W @ R; m2 = W @ (R * R)
            sh = sharpe_from_moments(m1, m2)
            sh_obs = sharpe_from_moments(R.mean(0), (R * R).mean(0))
            dsh_obs = sh_obs - sh_obs_b
            dsharpe[i0:i1] = dsh_obs
            p_sh[i0:i1] = (sh <= sh_b[:, None]).mean(axis=0)
            am = tier_a_mask[i0:i1]
            if am.any():
                V_a_mean = max(V_a_mean, float(colmean[am].max()))
                max_a_mean = np.maximum(max_a_mean, S1[:, am].max(axis=1))
                V_a_log = max(V_a_log, float(cml[am].max()))
                max_a_log = np.maximum(max_a_log, Sc[:, am].max(axis=1))
            if (i0 // chunk) % 15 == 0:
                print(f"  RC chunk {i0}/{M} {time.time() - t0:.0f}s", flush=True)

    out = dict(
        rc_mean_p=float((max_all_mean >= V_all_mean).mean()),
        rc_log_p=float((max_all_log >= V_all_log).mean()),
        V_obs_mean_daily=float(V_all_mean), V_obs_log_daily=float(V_all_log),
        rc_mean_p_tierA=float((max_a_mean >= V_a_mean).mean()),
        rc_log_p_tierA=float((max_a_log >= V_a_log).mean()),
        V_obs_mean_daily_tierA=float(V_a_mean), V_obs_log_daily_tierA=float(V_a_log),
        boot_max_mean_qtl=[float(x) for x in np.percentile(max_all_mean, [50, 95, 99])],
        boot_max_log_qtl=[float(x) for x in np.percentile(max_all_log, [50, 95, 99])],
    )
    return out, dict(p_mean=p_mean, p_sharpe=p_sh, dsharpe=dsharpe, dmean=dmean, dlog=dlog)


def bh_q(p):
    p = np.asarray(p, float)
    m = len(p)
    order = np.argsort(p)
    q = np.empty(m)
    ranked = p[order] * m / np.arange(1, m + 1)
    q_sorted = np.minimum.accumulate(ranked[::-1])[::-1]
    q[order] = np.clip(q_sorted, 0, 1)
    return q


# ---------------------------------------------------- single candidate bootstrap
def candidate_bootstrap(W, ra, rb, B=None):
    """W: (B×n) 정규화 가중치. ra, rb: 평가 구간(3337일) 일별 수익률."""
    d = ra - rb
    mean_b = W @ d
    p_mean = float((mean_b <= 0).mean())
    ci_mean = np.percentile(mean_b, [2.5, 97.5]) * 365 * 100
    sh = sharpe_from_moments(W @ ra, W @ (ra * ra))
    shb = sharpe_from_moments(W @ rb, W @ (rb * rb))
    dsh = sh - shb
    p_sh = float((dsh <= 0).mean())
    ci_sh = np.percentile(dsh, [2.5, 97.5])
    sharpe_obs = float(ra.mean() / ra.std(ddof=1) * np.sqrt(365))
    sharpe_b_obs = float(rb.mean() / rb.std(ddof=1) * np.sqrt(365))
    return dict(boot_p_mean=p_mean, boot_ci_mean_pct_yr=[float(x) for x in ci_mean],
                boot_p_sharpe=p_sh, boot_ci_sharpe=[float(x) for x in ci_sh],
                sharpe_obs=sharpe_obs, sharpe_bench=sharpe_b_obs,
                dsharpe_obs=sharpe_obs - sharpe_b_obs,
                mean_diff_pct_yr=float(d.mean() * 365 * 100))


# ------------------------------ trade removal & neighbor parameter stability
def trade_removal(r, trades, D, topn=2):
    r = r.copy()
    n = D.n
    cum = np.concatenate([[1.0], np.cumprod(1.0 + r[D.start:])])
    rows = []
    for en, ex in trades:
        e = min(ex, n - 1)
        ret = cum[e - D.start + 1] / cum[en - D.start] - 1
        rows.append((ret, en, ex))
    rows.sort(reverse=True)
    out = {}
    for k in (1, 2):
        rr = r.copy()
        for ret, en, ex in rows[:k]:
            e = min(ex, n - 1)
            rr[en:e + 1] = 0.0
        m = C.metrics_from_returns(rr[D.start:], D.slice_years["full"])
        mi = C.metrics_from_returns(rr[D.slices["is"][0]:D.slices["is"][1]], D.slice_years["is"])
        mo = C.metrics_from_returns(rr[D.slices["oos"][0]:D.slices["oos"][1]], D.slice_years["oos"])
        out[f"remove_top{k}"] = dict(cagr=float(m["cagr"] * 100), mdd=float(m["mdd"] * 100),
                                     sharpe=float(m["sharpe"]), calmar=float(m["calmar"]),
                                     is_cagr=float(mi["cagr"] * 100), oos_cagr=float(mo["cagr"] * 100),
                                     is_sharpe=float(mi["sharpe"]), oos_sharpe=float(mo["sharpe"]))
    out["top_trades"] = [dict(ret_pct=float(x[0] * 100), entry=int(x[1]), exit=int(x[2])) for x in rows[:3]]
    return out


def neighbor_stability(u, D, modes):
    def eval_modes(ent_modes, exi_modes, trail):
        E = ent_modes[0]["E"].copy()
        for m in ent_modes[1:]:
            E = E & m["E"]
        if trail is not None:
            atr_key, mult = trail
            n_atr = 14 if atr_key == "atr14" else 10
            pos, trades = C.run_trailing(E, _G["_atr"][n_atr], mult, D)
            r = C.daily_returns(pos, D)
        else:
            X = exi_modes[0]["X"].copy()
            for m in exi_modes[1:]:
                X = X | m["X"]
            pos = C.pos_from_signals(E, X, D.start)
            r = C.daily_returns(pos, D)
        res = {}
        for key in ("full", "is", "oos", "etf"):
            a, b = D.slices[key]
            m = C.metrics_from_returns(r[a:b], D.slice_years[key])
            res[key] = (float(m["cagr"] * 100), float(m["sharpe"]), float(m["mdd"] * 100), float(m["calmar"]))
        return res

    base_ent = [modes[i] for i in u["entry_idx"]]
    base_modes = {i: modes[i] for i in u["entry_idx"]}
    if u["tier"] != "C":
        for i in u["exit_idx"]:
            base_modes.setdefault(i, modes[i])

    neighbors = []
    for idx, md in base_modes.items():
        fam = md["family"]
        for knob, vals in M.KNOBS[fam].items():
            for v in vals:
                newfam = M.FAMILIES[fam](D, {knob: v})
                cand = [x for x in newfam if x["id"] == md["id"]]
                if not cand:
                    continue
                newmd = cand[0]
                ent = [newmd if i == idx else modes[i] for i in u["entry_idx"]]
                exi = [newmd if i == idx else modes[i] for i in u["exit_idx"]] if u["tier"] != "C" else None
                trail = tuple(u["trail"]) if u["tier"] == "C" else None
                res = eval_modes(ent, exi, trail)
                neighbors.append(dict(kind="param", mode=md["id"], knob=knob, value=float(v),
                                      full_cagr=res["full"][0], full_sharpe=res["full"][1],
                                      is_cagr=res["is"][0], oos_cagr=res["oos"][0],
                                      is_sharpe=res["is"][1], oos_sharpe=res["oos"][1]))
    if u["tier"] == "C":
        atr_key, mult = u["trail"]
        for new_mult in (mult - 0.5, mult + 0.5, mult - 1.0, mult + 1.0):
            if new_mult < 1.0:
                continue
            res = eval_modes(base_ent, None, (atr_key, new_mult))
            neighbors.append(dict(kind="trail_mult", mode="ATRTrail", knob="mult", value=float(new_mult),
                                  full_cagr=res["full"][0], full_sharpe=res["full"][1],
                                  is_cagr=res["is"][0], oos_cagr=res["oos"][0],
                                  is_sharpe=res["is"][1], oos_sharpe=res["oos"][1]))

    dfn = pd.DataFrame(neighbors)
    if len(dfn) == 0:
        return dict(n_neighbors=0), dfn
    summ = dict(
        n_neighbors=int(len(dfn)),
        med_full_cagr=float(dfn.full_cagr.median()), min_full_cagr=float(dfn.full_cagr.min()),
        max_full_cagr=float(dfn.full_cagr.max()),
        share_full_cagr_beat=float((dfn.full_cagr > BASE["full_cagr"]).mean() * 100),
        share_full_sharpe_beat=float((dfn.full_sharpe > BASE["full_sharpe"]).mean() * 100),
        share_both_cagr_beat=float(((dfn.is_cagr > BASE["is_cagr"]) & (dfn.oos_cagr > BASE["oos_cagr"])).mean() * 100),
        share_both_sharpe_beat=float(((dfn.is_sharpe > BASE["is_sharpe"]) & (dfn.oos_sharpe > BASE["oos_sharpe"])).mean() * 100),
        med_oos_cagr=float(dfn.oos_cagr.median()), med_oos_sharpe=float(dfn.oos_sharpe.median()),
    )
    return summ, dfn


# --------------------------------------------------------------------- main flow
def main():
    _setup()
    D = _G["_D"]
    modes = _G["_modes"]
    df = pd.read_csv(RES / "sweep_results.csv.gz", low_memory=False)
    with open(RES / "sweep_meta.pkl", "rb") as f:
        meta = pickle.load(f)
    uniques = meta["unique"]
    assert len(uniques) == len(df)
    _G["unique"] = uniques
    tier_a_mask = (df["tier"] == "A").to_numpy()

    s20 = C.sma(D.c, 20); r14 = C.rsi(D.c, 14)
    v7pos = C.pos_from_signals((D.c > s20) & (r14 > 50), (D.c < s20) | (r14 < 50), D.start)
    r_v7 = C.daily_returns(v7pos, D)

    t0 = time.time()
    print("== White's Reality Check (full family, B=2000, block 30d) ==", flush=True)
    rc_summary, rc = reality_check(uniques, r_v7, tier_a_mask, B=2000, chunk=1000, procs=4)
    print(json.dumps(rc_summary, indent=1), f"({time.time() - t0:.0f}s)", flush=True)

    # 부트스트랩 p -> BH-FDR, Bonferroni
    df["boot_p_mean"] = rc["p_mean"]
    df["boot_p_sharpe"] = rc["p_sharpe"]
    df["dsharpe_vs_v7"] = rc["dsharpe"]
    df["dmean_vs_v7_pct_yr"] = rc["dmean"]
    df["q_mean"] = bh_q(rc["p_mean"])
    df["q_sharpe"] = bh_q(rc["p_sharpe"])
    m_tests = len(df)
    for key, pcol, qcol in [("mean", "boot_p_mean", "q_mean"), ("sharpe", "boot_p_sharpe", "q_sharpe")]:
        print(f"[{key}] p<0.05: {(df[pcol] < 0.05).sum()}  q<0.05: {(df[qcol] < 0.05).sum()}  "
              f"q<0.10: {(df[qcol] < 0.10).sum()}  Bonferroni thr {0.05 / m_tests:.2e}, "
              f"p<bonf: {(df[pcol] < 0.05 / m_tests).sum()}", flush=True)

    # ---- flags
    df["beat_full_cagr"] = df.full_cagr > BASE["full_cagr"]
    df["beat_full_sharpe"] = df.full_sharpe > BASE["full_sharpe"]
    df["beat_full_calmar"] = df.full_calmar > BASE["full_calmar"]
    df["beat_is_cagr"] = df.is_cagr > BASE["is_cagr"]
    df["beat_oos_cagr"] = df.oos_cagr > BASE["oos_cagr"]
    df["beat_is_sharpe"] = df.is_sharpe > BASE["is_sharpe"]
    df["beat_oos_sharpe"] = df.oos_sharpe > BASE["oos_sharpe"]
    df["beat_both_cagr"] = df.beat_is_cagr & df.beat_oos_cagr
    df["beat_both_sharpe"] = df.beat_is_sharpe & df.beat_oos_sharpe
    df["beat_both_full_cagr"] = df.beat_both_cagr & df.beat_full_cagr
    df["beat_etf_cagr"] = df.etf_cagr > BASE["etf_cagr"]
    df["beat_etf_sharpe"] = df.etf_sharpe > BASE["etf_sharpe"]

    # ---- by k summary (Tier A, unique) + raw-combo equivalent
    byk_rows = []
    A = df[df.tier == "A"]
    for k, g in A.groupby("k"):
        n = len(g)
        fw = g[g.beat_full_cagr]
        fw_s = g[g.beat_full_sharpe]
        byk_rows.append(dict(
            k=int(k), n_unique=int(n),
            med_cagr=float(g.full_cagr.median()), med_sharpe=float(g.full_sharpe.median()),
            med_mdd=float(g.full_mdd.median()), med_trades=float(g.trades.median()),
            pct_beat_full_cagr=float(g.beat_full_cagr.mean() * 100),
            pct_beat_full_sharpe=float(g.beat_full_sharpe.mean() * 100),
            pct_beat_is_cagr=float(g.beat_is_cagr.mean() * 100),
            pct_beat_oos_cagr=float(g.beat_oos_cagr.mean() * 100),
            pct_beat_both_cagr=float(g.beat_both_cagr.mean() * 100),
            pct_beat_both_sharpe=float(g.beat_both_sharpe.mean() * 100),
            n_full_cagr_winner=len(fw),
            winner_survive_oos_pct=float(fw.beat_oos_cagr.mean() * 100) if len(fw) else np.nan,
            winner_survive_both_pct=float(fw.beat_both_cagr.mean() * 100) if len(fw) else np.nan,
            n_full_sharpe_winner=len(fw_s),
            sharpe_winner_survive_oos_pct=float(fw_s.beat_oos_sharpe.mean() * 100) if len(fw_s) else np.nan,
            pct_q_mean_lt05=float((g.q_mean < 0.05).mean() * 100),
            pct_q_sharpe_lt05=float((g.q_sharpe < 0.05).mean() * 100),
            best_cagr=float(g.full_cagr.max()), best_sharpe=float(g.full_sharpe.max()),
            best_calmar=float(g.full_calmar.max()),
            med_oos_sharpe=float(g.oos_sharpe.median()),
        ))
    byk = pd.DataFrame(byk_rows)
    print(byk.to_string())

    # ---- raw combos by k (중복 제거 전): raw 전략 -> 대표 unique index 매핑
    raw = S.build_combos(modes)
    raw_k = np.array([s["k"] for s in raw])
    raw_tier = np.array([s["tier"] for s in raw])
    seen2 = {}
    raw_to_uid = np.empty(len(raw), dtype=int)
    for i, s in enumerate(raw):
        if s["tier"] == "C":
            key = ("C", s["entry_idx"], s["trail"])
        else:
            E = modes[s["entry_idx"][0]]["E"]
            if len(s["entry_idx"]) > 1:
                E = E.copy()
                for j in s["entry_idx"][1:]:
                    E = E & modes[j]["E"]
            X = modes[s["exit_idx"][0]]["X"]
            if len(s["exit_idx"]) > 1:
                X = X.copy()
                for j in s["exit_idx"][1:]:
                    X = X | modes[j]["X"]
            key = S.combo_hash(E, X)
        if key in seen2:
            raw_to_uid[i] = seen2[key]
        else:
            uid = len(seen2)
            seen2[key] = uid
            raw_to_uid[i] = uid
    assert len(seen2) == len(df)
    raw_rows = []
    for k in range(1, 5):
        sel = (raw_tier == "A") & (raw_k == k)
        uids = raw_to_uid[sel]
        g = df.iloc[uids]
        raw_rows.append(dict(k=k, n_raw=int(sel.sum()),
                             pct_beat_full_cagr=float(g.beat_full_cagr.mean() * 100),
                             pct_beat_full_sharpe=float(g.beat_full_sharpe.mean() * 100),
                             pct_beat_both_cagr=float(g.beat_both_cagr.mean() * 100),
                             med_cagr=float(g.full_cagr.median())))
    raw_byk = pd.DataFrame(raw_rows)
    print(raw_byk.to_string())

    # ---- IS-best selection protocol by k: 전반기 1등을 후반기에 적용
    sel_rows = []
    for k in range(1, 5):
        g = A[A.k == k].sort_values("is_cagr", ascending=False)
        top = g.iloc[0]
        sel_rows.append(dict(k=k, id=top.entry_ids, is_cagr=top.is_cagr, oos_cagr=top.oos_cagr,
                             oos_sharpe=top.oos_sharpe, full_cagr=top.full_cagr,
                             beats_v7_oos=bool(top.oos_cagr > BASE["oos_cagr"])))
    sel_df = pd.DataFrame(sel_rows)
    print(sel_df.to_string())

    # ---- candidates for deeper validation
    cand = set()
    cand |= set(df.sort_values("full_cagr", ascending=False).head(20).index)
    cand |= set(df.sort_values("full_sharpe", ascending=False).head(20).index)
    cand |= set(df.sort_values("full_calmar", ascending=False).head(20).index)
    cand |= set(df[df.beat_both_full_cagr].sort_values("full_calmar", ascending=False).head(30).index)
    cand |= set(df[df.beat_both_sharpe & df.beat_full_cagr].sort_values("full_calmar", ascending=False).head(20).index)
    cand = sorted(cand)
    print("candidates:", len(cand))

    # bootstrap W (B=5000) 재사용
    B2 = 5000
    n_eval = D.n - D.start
    W5000 = circular_block_weights(n_eval, B2, BLOCK, SEED + 1).astype(np.float32)
    rb = r_v7[D.start:].astype(np.float64)
    rb32 = rb.astype(np.float32)
    b2 = (W5000 @ rb32).astype(np.float64)
    # candidate bootstrap via float32 matvec (5000 x 3337)
    def cand_boot_fast(ra32):
        d = ra32 - rb32
        mean_b = (W5000 @ d).astype(np.float64)
        p_mean = float((mean_b <= 0).mean())
        sh = sharpe_from_moments(W5000 @ ra32, W5000 @ (ra32 * ra32))
        shb = sharpe_from_moments(W5000 @ rb32, W5000 @ (rb32 * rb32))
        dsh = sh - shb
        p_sh = float((dsh <= 0).mean())
        return dict(boot_p_mean=p_mean, boot_ci_mean_pct_yr=(np.percentile(mean_b, [2.5, 97.5]) * 365 * 100).tolist(),
                    boot_p_sharpe=p_sh, boot_ci_sharpe=np.percentile(dsh, [2.5, 97.5]).tolist())

    val_rows = []
    neighbor_all = []
    trade_detail = {}
    for i in cand:
        row = df.iloc[i]
        u = uniques[i]
        pos, r, trades = strategy_pos(u)
        ra = r[D.start:].astype(np.float32)
        b = cand_boot_fast(ra)
        tr = trade_removal(r, trades, D, topn=2)
        nb_summary, nb_df = neighbor_stability(u, D, modes)
        if len(nb_df):
            nb_df.insert(0, "uid", i); nb_df.insert(1, "entry_ids", row.entry_ids)
            neighbor_all.append(nb_df)
        d = dict(uid=i, tier=row.tier, k=int(row.k), entry_ids=row.entry_ids, exit_ids=row.exit_ids, trail=row.trail,
                 full_cagr=row.full_cagr, full_mdd=row.full_mdd, full_calmar=row.full_calmar, full_sharpe=row.full_sharpe,
                 is_cagr=row.is_cagr, is_sharpe=row.is_sharpe, oos_cagr=row.oos_cagr, oos_sharpe=row.oos_sharpe,
                 etf_cagr=row.etf_cagr, etf_sharpe=row.etf_sharpe, trades=int(row.trades), win_rate=row.win_rate,
                 exposure=row.exposure, q_mean=row.q_mean, q_sharpe=row.q_sharpe,
                 beat_full_cagr=bool(row.beat_full_cagr), beat_both_cagr=bool(row.beat_both_cagr),
                 beat_both_sharpe=bool(row.beat_both_sharpe), beat_etf_cagr=bool(row.beat_etf_cagr),
                 **b,
                 remove1_cagr=tr["remove_top1"]["cagr"], remove1_sharpe=tr["remove_top1"]["sharpe"],
                 remove1_oos_cagr=tr["remove_top1"]["oos_cagr"],
                 remove2_cagr=tr["remove_top2"]["cagr"], remove2_sharpe=tr["remove_top2"]["sharpe"],
                 remove2_oos_cagr=tr["remove_top2"]["oos_cagr"],
                 top1_trade_ret_pct=tr["top_trades"][0]["ret_pct"],
                 top2_trade_ret_pct=tr["top_trades"][1]["ret_pct"] if len(tr["top_trades"]) > 1 else np.nan,
                 )
        d.update({f"nb_{k2}": v for k2, v in nb_summary.items()})
        val_rows.append(d)
        trade_detail[str(i)] = tr["top_trades"]

    val = pd.DataFrame(val_rows).sort_values("full_cagr", ascending=False)
    nb_all = pd.concat(neighbor_all, ignore_index=True) if neighbor_all else pd.DataFrame()

    # ---- save
    df.to_csv(RES / "sweep_results_with_stats.csv.gz", index=False, compression="gzip")
    byk.to_csv(RES / "table_by_k.csv", index=False)
    raw_byk.to_csv(RES / "table_by_k_raw.csv", index=False)
    sel_df.to_csv(RES / "table_is_selection.csv", index=False)
    val.to_csv(RES / "table_candidates_validated.csv", index=False)
    nb_all.to_csv(RES / "table_neighbors.csv", index=False)

    # ---- top5 by full CAGR (brief item ③)
    top5 = df.sort_values("full_cagr", ascending=False).head(5)
    print("\nTOP5 by full CAGR:")
    print(top5[["tier", "k", "entry_ids", "full_cagr", "full_mdd", "full_calmar", "full_sharpe", "trades", "win_rate",
                "is_cagr", "oos_cagr", "etf_cagr"]].to_string())

    summary = dict(
        baseline=BASE,
        n_raw=len(raw), n_unique=len(df),
        by_tier=df.groupby(["tier", "k"]).size().reset_index(name="n").to_dict("records"),
        rc=rc_summary,
        n_tests=m_tests,
        bonferroni_thr=0.05 / m_tests,
        n_p_mean_lt05=int((df.boot_p_mean < 0.05).sum()),
        n_q_mean_lt05=int((df.q_mean < 0.05).sum()),
        n_q_mean_lt10=int((df.q_mean < 0.10).sum()),
        n_p_sh_lt05=int((df.boot_p_sharpe < 0.05).sum()),
        n_q_sh_lt05=int((df.q_sharpe < 0.05).sum()),
        n_q_sh_lt10=int((df.q_sharpe < 0.10).sum()),
        n_beat_full_cagr=int(df.beat_full_cagr.sum()),
        n_beat_full_sharpe=int(df.beat_full_sharpe.sum()),
        n_beat_both_cagr=int(df.beat_both_cagr.sum()),
        n_beat_both_sharpe=int(df.beat_both_sharpe.sum()),
        n_beat_both_full_cagr=int(df.beat_both_full_cagr.sum()),
        n_beat_etf_cagr=int(df.beat_etf_cagr.sum()),
    )
    with open(RES / "validation_summary.json", "w") as f:
        json.dump(summary, f, indent=1, ensure_ascii=False, default=str)
    with open(RES / "candidate_trades.json", "w") as f:
        json.dump(trade_detail, f, indent=1)
    print("\nsaved validation outputs", f"({time.time() - t0:.0f}s)")


if __name__ == "__main__":
    main()
