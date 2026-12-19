#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Part 2 — 대형 랠리 연구의 통계적 보완 3종 (빗썸 일봉 10종목 전 역사).

선행 연구(work_research/rally-origins)의 라벨·지표 정의를 그대로 재현해 검증하고,
다음 3가지를 추가한다.

  ① 상승(+30%/25일)과 하락(−30%/25일) 사건에 동일한 25일 쿨다운을 적용해 공정 비교
  ② 직전 10일 −10% 이하 하락을 충족한 표본끼리만 조건부 비교 (정의 자체의 영향 제거)
  ③ 급락 자체의 효과(ret1·ret3·ret5)와 개별 지표(BB 하단, RSI6≤20, 5일 연속 음봉)의
     추가 예측력 분리 (같은 급락 폭 통제 후 추가 lift·OR가 있는지)

산출: out/part2_results.json, out/part2_tables.md, out/ledgers/part2_events.csv
"""
import os
import sys
import math

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C

SYMS = ["BTC", "ETH", "XRP", "BCH", "TRX", "ADA", "LINK", "DOGE", "SOL", "AVAX"]


# ------------------------------------------------------------------ feature build
def _streak(cond):
    grp = (cond != cond.shift()).cumsum()
    return cond.groupby(grp).cumsum().astype(float)


def _rsi_ema(close, n):
    d = close.diff()
    up = d.clip(lower=0).ewm(alpha=1.0 / n, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1.0 / n, adjust=False).mean()
    rs = up / dn.replace(0, np.nan)
    return 100.0 - 100.0 / (1.0 + rs)


def _cluster_pick(q, cooldown):
    vals = q.values
    sel = np.zeros(len(vals), dtype=bool)
    last = -10**9
    for i in range(len(vals)):
        if vals[i] and (i - last) > cooldown:
            sel[i] = True
            last = i
    return pd.Series(sel, index=q.index)


def build_panel():
    df = pd.read_csv(os.path.join(C.DATA_DIR, "bithumb_daily.csv"), parse_dates=["date"])
    df = df.sort_values(["symbol", "date"]).reset_index(drop=True)
    frames = []
    for s in SYMS:
        g = df[df.symbol == s].set_index("date").sort_index()
        o, h, l, c = g["open"], g["high"], g["low"], g["close"]
        vl = g["value_krw"].astype(float)
        F = pd.DataFrame(index=g.index)
        F["symbol"] = s
        F["close"] = c
        ret = c.pct_change()
        for n in (1, 3, 5, 10, 20):
            F[f"ret{n}"] = c.pct_change(n)
        F["down_streak"] = _streak(ret < 0)
        F["up_streak"] = _streak(ret > 0)
        F["rsi6"] = _rsi_ema(c, 6)
        F["rsi14"] = _rsi_ema(c, 14)
        ma5 = c.rolling(5, min_periods=5).mean()
        ma10 = c.rolling(10, min_periods=10).mean()
        ma20 = c.rolling(20, min_periods=20).mean()
        F["dist_ma5"] = c / ma5 - 1.0
        F["dist_ma10"] = c / ma10 - 1.0
        F["dist_ma20"] = c / ma20 - 1.0
        sd20 = c.rolling(20).std()
        F["bb_below"] = ((c - (ma20 - 2 * sd20)) / (4 * sd20)).fillna(0.5)   # %b
        tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
        F["atr14_pct"] = tr.rolling(14, min_periods=14).mean() / c
        F["range_pct"] = (h - l) / c
        F["rv20"] = ret.rolling(20, min_periods=20).std() * 100.0
        F["dd30"] = c / c.rolling(30, min_periods=10).max() - 1.0
        # forward labels (미래는 라벨에만)
        fmax = pd.concat([c.shift(-k) for k in range(1, 26)], axis=1).max(axis=1)
        fmin = pd.concat([c.shift(-k) for k in range(1, 26)], axis=1).min(axis=1)
        F["fmax25"] = fmax / c - 1.0
        F["fmin25"] = fmin / c - 1.0
        F["fwd25"] = c.shift(-25) / c - 1.0
        F["has_fwd"] = fmax.notna()
        # rally start R1 (원 정의): fmax25 ≥ +30% & ret10 ≤ +10%, 군집 최초일, 25일 쿨다운
        q1 = (F.fmax25 >= 0.30) & (F.ret10 <= 0.10) & F.has_fwd
        F["R1"] = _cluster_pick(q1, 25)
        F["R1_all_days"] = q1  # 쿨다운 없는 원시 조건(참고)
        # crash: fmin25 ≤ −30% (원 정의, 쿨다운 없음)
        qc = (F.fmin25 <= -0.30) & F.has_fwd
        F["C0"] = qc
        # ① 동일 25일 쿨다운 적용
        F["C1"] = _cluster_pick(qc, 25)
        # (참고) 대칭 정의: 직전 10일 ≤ −10% 도 함께 요구한 폭락 출발
        F["C1_sym"] = _cluster_pick(qc & (F.ret10 <= -0.10), 25)
        F["age"] = np.arange(len(F))
        frames.append(F.reset_index().rename(columns={"index": "date"}))
    P = pd.concat(frames, ignore_index=True)
    return P


def add_market(P):
    # 시장(가용 종목 동일가중) 당일 수익률·상승비율
    g = P.groupby("date")
    m = pd.DataFrame({
        "mkt_ret1": g["ret1"].mean(),
        "mkt_up_frac": g["ret1"].apply(lambda x: float((x > 0).mean()) if x.notna().any() else np.nan),
        "mkt_ret5": g["ret5"].mean(),
    })
    P = P.merge(m, left_on="date", right_index=True, how="left")
    return P


# ------------------------------------------------------------------ metrics
def auc_score(y, score):
    """Mann–Whitney AUC (동점 평균 순위)."""
    y = np.asarray(y, dtype=bool)
    s = np.asarray(score, dtype=float)
    ok = ~np.isnan(s)
    y = y[ok]; s = s[ok]
    n1 = int(y.sum()); n0 = len(y) - n1
    if n1 == 0 or n0 == 0:
        return float("nan")
    order = np.argsort(s, kind="mergesort")
    ranks = np.empty(len(s), dtype=float)
    sv = s[order]
    i = 0
    while i < len(sv):
        j = i
        while j + 1 < len(sv) and sv[j + 1] == sv[i]:
            j += 1
        ranks[order[i:j + 1]] = (i + j) / 2.0 + 1.0
        i = j + 1
    return float((ranks[y].sum() - n1 * (n1 + 1) / 2.0) / (n1 * n0))


def norm_sf(x):
    return 0.5 * math.erfc(x / math.sqrt(2.0))


def logistic_fit(X, y, ridge=1e-8, max_iter=100, tol=1e-9):
    """Newton–Raphson logistic regression. X: (n,p) (intercept 포함해 넘김)."""
    X = np.asarray(X, dtype=float)
    y = np.asarray(y, dtype=float)
    p = X.shape[1]
    beta = np.zeros(p)
    beta[0] = math.log(max(y.mean(), 1e-6) / max(1 - y.mean(), 1e-6))
    for _ in range(max_iter):
        eta = np.clip(X @ beta, -30, 30)
        mu = 1.0 / (1.0 + np.exp(-eta))
        W = np.maximum(mu * (1 - mu), 1e-9)
        grad = X.T @ (y - mu) - ridge * beta
        H = (X * W[:, None]).T @ X + ridge * np.eye(p)
        try:
            step = np.linalg.solve(H, grad)
        except np.linalg.LinAlgError:
            break
        beta = beta + step
        if np.max(np.abs(step)) < tol:
            break
    eta = np.clip(X @ beta, -30, 30)
    mu = 1.0 / (1.0 + np.exp(-eta))
    ll = float(np.sum(y * np.log(np.maximum(mu, 1e-12)) + (1 - y) * np.log(np.maximum(1 - mu, 1e-12))))
    W = np.maximum(mu * (1 - mu), 1e-9)
    H = (X * W[:, None]).T @ X + ridge * np.eye(p)
    cov = np.linalg.pinv(H)
    se = np.sqrt(np.maximum(np.diag(cov), 0))
    return {"beta": beta, "se": se, "ll": ll, "mu": mu}


def fit_report(Xbase, y, col, name):
    """기본 모델 + 지표 1개 추가 → γ, OR, z, p, LR 테스트, AUC."""
    n = Xbase.shape[0]
    X1 = np.column_stack([Xbase, col])
    f0 = logistic_fit(Xbase, y)
    f1 = logistic_fit(X1, y)
    g = float(f1["beta"][-1]); se = float(f1["se"][-1])
    z = g / se if se > 0 else float("nan")
    lr = max(0.0, 2.0 * (f1["ll"] - f0["ll"]))
    p_lr = math.erfc(math.sqrt(lr / 2.0)) if lr > 0 else 1.0
    auc0 = auc_score(y, f0["mu"]); auc1 = auc_score(y, f1["mu"])
    return {"indicator": name, "coef": g, "se": se, "OR": math.exp(g), "z": z,
            "p_wald": (2.0 * norm_sf(abs(z))) if not math.isnan(z) else float("nan"),
            "LR_chi2": lr, "p_LR": p_lr,
            "auc_base": auc0, "auc_plus": auc1, "delta_auc": auc1 - auc0}


def mh_or(strata, y, ind):
    """Mantel–Haenszel pooled OR (층화: strata 코드)."""
    num = 0.0; den = 0.0
    for s in pd.unique(strata):
        m = (strata == s)
        a = float(np.sum(m & ind & y)); b = float(np.sum(m & ind & ~y))
        c_ = float(np.sum(m & ~ind & y)); d_ = float(np.sum(m & ~ind & ~y))
        n = a + b + c_ + d_
        if n > 0:
            num += a * d_ / n; den += b * c_ / n
    return num / den if den > 0 else float("nan")


# ------------------------------------------------------------------ main
def main():
    P = build_panel()
    P = add_market(P)
    U = P[P.has_fwd & (P.age >= 30)].reset_index(drop=True)
    out = {"data": {"rows": int(len(P)), "universe_rows": int(len(U)),
                    "first": str(P.date.min().date()), "last": str(P.date.max().date())}}

    # ---- 재현 확인 (선행 rally-origins: universe 30,019 / R1 330 / 기준확률 1.10%)
    nU = len(U); nR1 = int(U.R1.sum())
    out["reproduction_check"] = {"universe_rows": nU, "R1_count": nR1,
                                  "R1_base_rate_pct": round(nR1 / nU * 100, 3),
                                  "expected": {"universe_rows": 30019, "R1_count": 330, "R1_base_rate_pct": 1.10}}
    print("재현 확인:", out["reproduction_check"])

    yR1 = U.R1.values.astype(bool)

    # ======================================================= ① 동일 25일 쿨다운
    nC1 = int(U.C1.sum()); nC0 = int(U.C0.sum()); nC1s = int(U.C1_sym.sum())
    base = {"R1": nR1 / nU, "C0_raw": nC0 / nU, "C1_cooldown25": nC1 / nU, "C1_sym_cooldown": nC1s / nU}
    out["test1_cooldown"] = {
        "counts": {"R1": nR1, "R1_all_days_raw": int(U.R1_all_days.sum()),
                   "C0_raw": nC0, "C1_cooldown25": nC1, "C1_sym_cooldown25": nC1s},
        "base_rate_pct": {k: round(v * 100, 3) for k, v in base.items()},
        "yearly_counts": {},
        "rules": {},
    }
    yr = U.date.dt.year
    ydf = pd.DataFrame({"year": yr, "R1": U.R1.values, "C1": U.C1.values, "C0": U.C0.values})
    yc = ydf.groupby("year").sum()
    out["test1_cooldown"]["yearly_counts"] = {str(int(k)): {"R1": int(r.R1), "C1": int(r.C1), "C0": int(r.C0)} for k, r in yc.iterrows()}

    rules = {
        "ret1<=-5%": U.ret1.values <= -0.05,
        "ret1<=-8%": U.ret1.values <= -0.08,
        "dist_ma10<=-10%": U.dist_ma10.values <= -0.10,
        "dist_ma20<=-25%": U.dist_ma20.values <= -0.25,
        "down_streak>=3": U.down_streak.values >= 3,
        "down_streak>=5": U.down_streak.values >= 5,
        "RSI6<=25": U.rsi6.values <= 25,
        "RSI6<=20": U.rsi6.values <= 20,
        "dd30<=-30%": U.dd30.values <= -0.30,
        "ATR14>=8%": U.atr14_pct.values >= 0.08,
        "market_day<=-2%": U.mkt_ret1.values <= -0.02,
        "BB_lower(bb_below<0)": U.bb_below.values < 0,
        "WASHOUT_CORE=ret1<=-5%&RSI6<=25": (U.ret1.values <= -0.05) & (U.rsi6.values <= 25),
        "CORE=WASHOUT&dd30<=-25%": (U.ret1.values <= -0.05) & (U.rsi6.values <= 25) & (U.dd30.values <= -0.25),
    }
    rule_stats = {}
    for name, m in rules.items():
        m = np.nan_to_num(m.astype(bool))
        n = int(m.sum())
        r = {"n_trigger": n, "pct_days": round(n / nU * 100, 2)}
        for lab, col, bs in (("R1", U.R1.values, base["R1"]),
                             ("C1", U.C1.values, base["C1_cooldown25"]),
                             ("C0", U.C0.values, base["C0_raw"])):
            hits = int((m & col).sum())
            rate = hits / n if n > 0 else float("nan")
            r[lab] = {"hits": hits, "rate_pct": round(rate * 100, 2), "lift": round(rate / bs, 2) if bs > 0 else None}
        r["lift_ratio_R1_over_C1"] = round(r["R1"]["lift"] / r["C1"]["lift"], 2) if r["C1"]["lift"] else None
        rule_stats[name] = r
    out["test1_cooldown"]["rules"] = rule_stats
    print("\n[① 동일 25일 쿨다운]")
    print("  base%:", out["test1_cooldown"]["base_rate_pct"])
    for k, v in rule_stats.items():
        print(f"  {k:34s} n={v['n_trigger']:5d} R1 rate {v['R1']['rate_pct']:5.2f}% lift {v['R1']['lift']:5.2f} | C1 rate {v['C1']['rate_pct']:5.2f}% lift {v['C1']['lift']:5.2f} | C0 lift {v['C0']['lift']:5.2f} | R1/C1 lift {v['lift_ratio_R1_over_C1']}")

    # ======================================================= ② 직전 10일 ≤ −10% 조건부
    S = U[U.ret10.values <= -0.10].reset_index(drop=True)
    nS = len(S); yR1S = S.R1.values.astype(bool)
    out["test2_conditional_ret10"] = {
        "subset_definition": "universe & ret10 ≤ −10% (직전 10일 수익률)",
        "n_subset": int(nS), "share_of_universe_pct": round(nS / nU * 100, 2),
        "R1_count": int(yR1S.sum()), "R1_base_rate_pct": round(yR1S.mean() * 100, 3),
        "full_universe_base_rate_pct": round(base["R1"] * 100, 3),
        "rules": {}, "auc": {}, "medians": {},
    }
    for name, m in rules.items():
        mS = np.nan_to_num(m[(U.ret10.values <= -0.10)].astype(bool))
        n = int(mS.sum())
        hits = int((mS & yR1S).sum())
        rate = hits / n if n > 0 else float("nan")
        out["test2_conditional_ret10"]["rules"][name] = {
            "n_trigger": n, "hits": hits,
            "rate_pct": round(rate * 100, 2) if n > 0 else None,
            "lift": round(rate / yR1S.mean(), 2) if n > 0 and yR1S.mean() > 0 else None,
            "lift_full": rule_stats[name]["R1"]["lift"],
        }
    print("\n[② ret10 ≤ −10% 조건부] n =", nS, " R1 =", int(yR1S.sum()), " base% =", out["test2_conditional_ret10"]["R1_base_rate_pct"])
    for k, v in out["test2_conditional_ret10"]["rules"].items():
        print(f"  {k:34s} n={v['n_trigger']:5d} rate {v['rate_pct']} lift {v['lift']} (full lift {v['lift_full']})")

    auc_cols = ["ret1", "ret3", "ret5", "ret10", "down_streak", "rsi6", "rsi14", "atr14_pct",
                "dd30", "dist_ma5", "dist_ma10", "dist_ma20", "range_pct", "bb_below", "rv20",
                "mkt_ret1", "mkt_up_frac"]
    for col in auc_cols:
        a_full = auc_score(yR1, U[col].values)
        a_sub = auc_score(yR1S, S[col].values)
        out["test2_conditional_ret10"]["auc"][col] = {"auc_full": None if math.isnan(a_full) else round(a_full, 3),
                                                        "auc_subset": None if math.isnan(a_sub) else round(a_sub, 3)}
    print("  AUC(부분집합):", {k: v["auc_subset"] for k, v in out["test2_conditional_ret10"]["auc"].items()})
    for col in ("ret1", "ret3", "ret5", "down_streak", "rsi6", "atr14_pct", "dd30", "dist_ma5", "dist_ma20", "bb_below"):
        r1 = S.loc[yR1S, col].dropna()
        r0 = S.loc[~yR1S, col].dropna()
        out["test2_conditional_ret10"]["medians"][col] = {
            "R1_median": round(float(r1.median()), 4) if len(r1) else None,
            "nonR1_median": round(float(r0.median()), 4) if len(r0) else None,
        }

    # ======================================================= ③ 급락 폭 통제 후 지표 추가 예측력
    ind = {
        "BB_lower": (U.bb_below.values < 0),
        "RSI6<=20": (U.rsi6.values <= 20),
        "down5": (U.down_streak.values >= 5),
    }
    ind = {k: np.nan_to_num(v.astype(bool)) for k, v in ind.items()}
    out["test3_crash_vs_indicators"] = {"unconditional": {}, "by_ret1_bucket": [], "conditional_logit": {}, "mh_or": {}}
    for k, v in ind.items():
        n = int(v.sum()); hits = int((v & yR1).sum())
        out["test3_crash_vs_indicators"]["unconditional"][k] = {
            "n_trigger": n, "hits": hits, "rate_pct": round(hits / n * 100, 2),
            "lift": round((hits / n) / yR1.mean(), 2) if n else None}

    # (a) ret1 구간별 조건부 비교 (급락 폭 통제)
    edges = [-np.inf, -0.05, -0.03, -0.015, -0.005, 0.0, np.inf]
    labels = ["≤−5%", "−5~−3%", "−3~−1.5%", "−1.5~−0.5%", "−0.5~0%", ">0"]
    U["ret1_bucket"] = pd.cut(U.ret1, bins=edges, labels=labels)
    S["ret1_bucket"] = pd.cut(S.ret1, bins=edges, labels=labels)
    for b in labels:
        m = (U.ret1_bucket == b).values
        row = {"bucket": b, "n": int(m.sum()), "R1_rate_all_pct": round(float(yR1[m].mean() * 100), 2) if m.sum() else None}
        for k, v in ind.items():
            wi = m & v; wo = m & ~v
            row[k] = {"n_with": int(wi.sum()), "rate_with_pct": round(float(yR1[wi].mean() * 100), 2) if wi.sum() else None,
                      "n_without": int(wo.sum()), "rate_without_pct": round(float(yR1[wo].mean() * 100), 2) if wo.sum() else None}
        out["test3_crash_vs_indicators"]["by_ret1_bucket"].append(row)

    # (b) Mantel–Haenszel OR: ret1 10분위 층화
    qbins = pd.qcut(U.ret1.rank(method="first"), 10, labels=False).values
    for k, v in ind.items():
        out["test3_crash_vs_indicators"]["mh_or"][k] = {
            "by_ret1_decile": round(mh_or(qbins, yR1, v), 3),
            "by_ret3_decile": round(mh_or(pd.qcut(U.ret3.rank(method="first"), 10, labels=False, duplicates="drop").values, yR1, v), 3),
            "by_ret5_decile": round(mh_or(pd.qcut(U.ret5.rank(method="first"), 10, labels=False, duplicates="drop").values, yR1, v), 3),
            "raw_OR": round(float((v & yR1).sum() * (~v & ~yR1).sum()) /
                            max(1e-9, (v & ~yR1).sum() * (~v & yR1).sum()), 3) if (~v).sum() and (~v & ~yR1).sum() else None,
        }

    # (c) 로지스틱 회귀 — 급락 폭 통제 후 지표 계수
    def z(a):
        a = np.asarray(a, dtype=float)
        return (a - np.nanmean(a)) / np.nanstd(a)

    n = len(U)
    ones = np.ones(n)
    ret1z, ret3z, ret5z = z(U.ret1.values), z(U.ret3.values), z(U.ret5.values)
    X_M1 = np.column_stack([ones, ret1z])
    X_M2 = np.column_stack([ones, ret1z, ret3z, ret5z])
    # 비모수 통제: ret1/ret3/ret5 각각 10분위 더미
    dummies = []
    for col in ("ret1", "ret3", "ret5"):
        b = pd.qcut(U[col].rank(method="first"), 10, labels=False).values
        for k in range(1, 10):
            dummies.append((b == k).astype(float))
    X_M3 = np.column_stack([ones] + dummies)
    models = {"M1_ret1": X_M1, "M2_ret1_ret3_ret5": X_M2, "M3_decile_dummies_ret1_ret3_ret5": X_M3}
    out["test3_crash_vs_indicators"]["conditional_logit"] = {}
    for mname, Xb in models.items():
        f0 = logistic_fit(Xb, yR1.astype(float))
        out["test3_crash_vs_indicators"]["conditional_logit"][mname] = {
            "base_ll": round(f0["ll"], 2), "base_auc": round(auc_score(yR1, f0["mu"]), 3),
            "indicators": {k: fit_report(Xb, yR1.astype(float), v.astype(float), k)
                           for k, v in ind.items()},
        }
    print("\n[③ 급락 폭 통제 후 지표]")
    print("  unconditional:", out["test3_crash_vs_indicators"]["unconditional"])
    print("  MH OR:", out["test3_crash_vs_indicators"]["mh_or"])
    for mn, mv in out["test3_crash_vs_indicators"]["conditional_logit"].items():
        print("  ", mn, "base_AUC", mv["base_auc"])
        for k, v in mv["indicators"].items():
            print(f"     {k:10s} OR {v['OR']:.3f} z {v['z']:.2f} p_wald {v['p_wald']:.3g} LR p {v['p_LR']:.3g} ΔAUC {v['delta_auc']:+.4f}")

    # ---- 이벤트 원장 CSV
    os.makedirs(C.LEDGER_DIR, exist_ok=True)
    ev = U.loc[(U.R1.values) | (U.C1.values) | (U.C0.values), ["date", "symbol", "close", "ret1", "ret10",
                                                                "fmax25", "fmin25", "R1", "C1", "C0"]].copy()
    ev["date"] = ev["date"].dt.strftime("%Y-%m-%d")
    ev.to_csv(os.path.join(C.LEDGER_DIR, "part2_rally_crash_events.csv"), index=False)

    # ---- 표
    write_tables(out)
    C.save_json(out, os.path.join(C.OUT_DIR, "part2_results.json"))
    print("\nsaved out/part2_results.json, out/part2_tables.md")
    return out


def write_tables(out):
    L = []
    L.append("# Part 2 — 대형 랠리 연구 통계적 보완 3종 (표)\n")
    t1 = out["test1_cooldown"]
    L.append("## T2-0. 재현 확인\n")
    rc = out["reproduction_check"]
    L.append(f"- 분석 유니버스(향후 25일 존재 & 상장 후 30일 경과): **{rc['universe_rows']:,}행** (선행 연구 30,019행)")
    L.append(f"- R1(랠리 출발점, 25일 쿨다운): **{rc['R1_count']}개** = 기준확률 {rc['R1_base_rate_pct']}% (선행 연구 330개, 1.10%)\n")
    L.append("## T2-1. ① 동일 25일 쿨다운 공정 비교\n")
    L.append("| 사건 정의 | 사건 수 | 기준확률 |")
    L.append("|---|---:|---:|")
    L.append(f"| R1: +30%/25일 랠리 출발 (25일 쿨다운) | {t1['counts']['R1']} | {t1['base_rate_pct']['R1']:.2f}% |")
    L.append(f"| (참고) R1 원시 조건일 (쿨다운 없음) | {t1['counts']['R1_all_days_raw']} | — |")
    L.append(f"| C0: −30%/25일 폭락 도달일 (쿨다운 없음, 원 정의) | {t1['counts']['C0_raw']} | {t1['base_rate_pct']['C0_raw']:.2f}% |")
    L.append(f"| **C1: −30%/25일 폭락 출발 (R1과 동일한 25일 쿨다운)** | **{t1['counts']['C1_cooldown25']}** | **{t1['base_rate_pct']['C1_cooldown25']:.2f}%** |")
    L.append(f"| (참고) C1_sym: 위 + 직전 10일 ≤ −10% 조건 | {t1['counts']['C1_sym_cooldown25']} | {t1['base_rate_pct']['C1_sym_cooldown']:.2f}% |\n")
    L.append("### 연도별 사건 수\n")
    L.append("| 연도 | R1 | C1(쿨다운) | C0(원시) |")
    L.append("|---|---:|---:|---:|")
    for y, v in t1["yearly_counts"].items():
        L.append(f"| {y} | {v['R1']} | {v['C1']} | {v['C0']} |")
    L.append("\n### 규칙별 lift — R1(쿨다운) vs C1(쿨다운) vs C0(원시)\n")
    L.append("| 규칙 | 발동일 | R1 적중률 | R1 lift | C1 적중률 | C1 lift | C0 lift | R1/C1 lift 비 |")
    L.append("|---|---:|---:|---:|---:|---:|---:|---:|")
    for k, v in t1["rules"].items():
        L.append(f"| {k} | {v['n_trigger']} | {v['R1']['rate_pct']:.2f}% | {v['R1']['lift']:.2f} | {v['C1']['rate_pct']:.2f}% | {v['C1']['lift']:.2f} | {v['C0']['lift']:.2f} | {v['lift_ratio_R1_over_C1']:.2f} |")
    t2 = out["test2_conditional_ret10"]
    L.append("\n## T2-2. ② 직전 10일 ≤ −10% 하락 표본 안에서의 조건부 비교\n")
    L.append(f"- 부분집합: {t2['subset_definition']} → **{t2['n_subset']:,}행** (유니버스의 {t2['share_of_universe_pct']}%), R1 **{t2['R1_count']}개** = 기준확률 **{t2['R1_base_rate_pct']}%** (전체 {t2['full_universe_base_rate_pct']}%)\n")
    L.append("| 규칙 | 발동일(부분집합) | 적중 | 적중률 | lift(부분집합) | lift(전체 유니버스) |")
    L.append("|---|---:|---:|---:|---:|---:|")
    for k, v in t2["rules"].items():
        L.append(f"| {k} | {v['n_trigger']} | {v['hits']} | {v['rate_pct']:.2f}% | {v['lift']} | {v['lift_full']} |")
    L.append("\n### 지표별 R1 판별 AUC — 전체 유니버스 vs 부분집합\n")
    L.append("| 지표 | AUC(전체) | AUC(부분집합 ret10≤−10%) |")
    L.append("|---|---:|---:|")
    for k, v in t2["auc"].items():
        L.append(f"| {k} | {v['auc_full']} | {v['auc_subset']} |")
    L.append("\n### 부분집합 내 R1 vs 비R1 중앙값\n")
    L.append("| 지표 | R1 중앙값 | 비R1 중앙값 |")
    L.append("|---|---:|---:|")
    for k, v in t2["medians"].items():
        L.append(f"| {k} | {v['R1_median']} | {v['nonR1_median']} |")
    t3 = out["test3_crash_vs_indicators"]
    L.append("\n## T2-3. ③ 급락 폭(ret1·ret3·ret5) 통제 후 지표의 추가 예측력\n")
    L.append("### 무조건부 lift\n")
    L.append("| 지표 | 발동일 | 적중 | 적중률 | lift |")
    L.append("|---|---:|---:|---:|---:|")
    for k, v in t3["unconditional"].items():
        L.append(f"| {k} | {v['n_trigger']} | {v['hits']} | {v['rate_pct']:.2f}% | {v['lift']:.2f} |")
    L.append("\n### ret1 구간별 조건부 R1 적중률 (%)\n")
    L.append("| ret1 구간 | n | 전체 R1률 | BB하단: 있음 / 없음 | RSI6≤20: 있음 / 없음 | down5: 있음 / 없음 |")
    L.append("|---|---:|---:|---|---|---|")
    for row in t3["by_ret1_bucket"]:
        def cell(k):
            x = row[k]
            if x["n_with"] == 0 or x["n_without"] == 0:
                return "—"
            return f"{x['rate_with_pct']:.2f}% / {x['rate_without_pct']:.2f}%"
        L.append(f"| {row['bucket']} | {row['n']} | {row['R1_rate_all_pct']}% | {cell('BB_lower')} | {cell('RSI6<=20')} | {cell('down5')} |")
    L.append("\n### Mantel–Haenszel OR (급락 폭 분위 10개 층화)\n")
    L.append("| 지표 | 원시 OR | ret1 층화 OR | ret3 층화 OR | ret5 층화 OR |")
    L.append("|---|---:|---:|---:|---:|")
    for k, v in t3["mh_or"].items():
        L.append(f"| {k} | {v['raw_OR']} | {v['by_ret1_decile']} | {v['by_ret3_decile']} | {v['by_ret5_decile']} |")
    L.append("\n### 로지스틱 회귀 — 급락 폭 통제 모델에 지표 1개 추가\n")
    L.append("| 통제 모델 | 지표 | OR | z | p(Wald) | LR χ² | p(LR) | AUC(기본) | AUC(+지표) | ΔAUC |")
    L.append("|---|---|---:|---:|---:|---:|---:|---:|---:|---:|")
    for mn, mv in t3["conditional_logit"].items():
        for k, v in mv["indicators"].items():
            L.append(f"| {mn} | {k} | {v['OR']:.3f} | {v['z']:.2f} | {v['p_wald']:.3g} | {v['LR_chi2']:.2f} | {v['p_LR']:.3g} | {v['auc_base']:.4f} | {v['auc_plus']:.4f} | {v['delta_auc']:+.4f} |")
    with open(os.path.join(C.OUT_DIR, "part2_tables.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")


if __name__ == "__main__":
    main()
