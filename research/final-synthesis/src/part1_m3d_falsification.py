#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Part 1 — Momentum 3D 마지막 반증 4종.

공통구간 2022-03-11~2026-12-18 / OOS 2025-01-01~2026-12-18 / 전 기간 2016-01-01~2026-12-18.
비용 기본 편도 9bp, 민감도 15·25bp. 모든 신호는 ≤t 봉만 사용, 체결은 ≥t+1 봉.

  ① V7 80% + Momentum 3D 20% 독립 자금 운용 vs V7 100%
  ② 동일 자금 가동률(노출) 기준 비교 — M3D와 동일 노출로 축소한 V7, V7 노출로 확대한 M3D,
     노출 보정 수익(일수익/가동률), V7 수익률에 대한 M3D의 노출보정 알파(OLS)
  ③ 상대강도 상위 종목 집중 배분 — 동시 신호(≥2종목) 시 최근 N일 상대강도 상위 K(1~3)만
     (A) 같은 10% 슬롯으로 상위 K만 진입 (B) 상위 K에 1/K씩 집중 (C) 동시신호 코호트 예산(c×10%)을
     상위 K에 균등 배분
  ④ 3일 이후 상승 추세 유지 시 보유 연장 — t+3 종가 > SMA20이면 유지, 종가가 SMA20 이하로
     깨질 때 청산 (종가 청산 / 다음날 시가 청산 / SMA10 민감도)

산출: out/part1_results.json, out/part1_tables.md, out/ledgers/part1_*.csv
"""
import os
import sys
import math
from collections import defaultdict

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C

WINDOWS = {"common10": C.COMMON10_START, "oos": C.OOS_START, "full2016": C.FULL2016_START}
WIN_ORDER = ["common10", "oos", "full2016"]
WIN_LABEL = {"common10": "공통 2022-03-11~", "oos": "OOS 2025-01-01~", "full2016": "전 기간 2016-01-01~"}


# ============================================================ Momentum 3D 시뮬레이터
def simulate_m3d(bars, sig_mom, rs_ret, weight=0.10, max_slots=10, H=3, exit_mode="close",
                 reentry="ignore", fee=C.FEE, slip=C.SLIP, selection=None, ext=None,
                 collect_trades=True):
    """Momentum 3D 통합계좌 복리 시뮬레이터 (momentum-3d engine.simulate_momentum 확장판).

    selection: None | {"kind": "same10"|"concentrate"|"cohort", "N": 10/20/30, "K": 1/2/3}
      동시 신호가 2종목 이상일 때만 발동(단일 신호일은 기준선 10% 슬롯).
      same10      : 상위 K종목만 기준 10% 슬롯으로 진입(나머지 신호 포기)
      concentrate : 상위 K종목에 각각 1/K 비중(전액 배분, 현금 한도)
      cohort      : 동시신호 예산 min(1, c×10%)을 상위 K종목에 균등 배분
    ext: None | {"sma": "sma20"|"sma10", "exit": "close"|"nextopen"}
      기준 만기(t+H 종가)에 close > SMA이면 보유 연장, 이후 close ≤ SMA가 되는 봉에서 청산.
    """
    B = C.buy_mult(fee, slip)
    S = C.sell_mult(fee, slip)
    dates = bars["dates"]
    G = bars["G"]
    bs = bars["by_symbol"]
    order_rank = {s: i for i, s in enumerate(C.SYMBOLS)}
    sma20 = {s: C.sma(bs[s]["close"], 20) for s in C.SYMBOLS}
    sma10 = {s: C.sma(bs[s]["close"], 10) for s in C.SYMBOLS}
    sma_map = {"sma20": sma20, "sma10": sma10}

    cash = C.START_EQUITY
    positions = {}
    trades = []
    pending = defaultdict(list)

    eq = np.zeros(G)
    inv = np.zeros(G)
    expo = np.zeros(G)
    npos = np.zeros(G, dtype=int)

    def sched_exit(s, sig_i):
        b = bs[s]
        last = len(b["date"]) - 1
        if exit_mode == "close":
            e = sig_i + H
            forced = e > last
            e = min(e, last)
            return "close", int(e), int(b["g"][e]), bool(forced)
        e = sig_i + H + 1
        if e > last:
            return "close", int(last), int(b["g"][last]), True
        return "open", int(e), int(b["g"][e]), False

    def sell_trade(s, p, px, g, d, exit_own_i, forced=False):
        nonlocal cash
        proceeds = p["qty"] * px * S
        cash += proceeds
        if collect_trades:
            trades.append({
                "symbol": s, "entry": p["entry"], "exit": d,
                "entry_own_i": int(p["entry_own_i"]), "exit_own_i": int(exit_own_i),
                "entry_px": float(p["entry_px"]), "exit_px": float(px),
                "cost": float(p["cost"]), "proceeds": float(proceeds),
                "ret": float(proceeds / p["cost"] - 1.0),
                "bars_held": int(exit_own_i - p["entry_own_i"] + 1),
                "forced": bool(forced), "extended": bool(p.get("extended", False)),
            })
        del positions[s]

    for g, d in enumerate(dates):
        # ---- 1) 시가 청산 (open 만기 / ext 다음날 시가 청산)
        for s in list(positions.keys()):
            p = positions[s]
            if p["exit_kind"] == "open" and p["exit_g"] == g:
                b = bs[s]
                px = b["open"][p["exit_own_i"]]
                sell_trade(s, p, px, g, d, p["exit_own_i"], p.get("forced", False))

        # ---- 2) 시가 진입 (전날 닫힌 봉 신호)
        cands = pending.pop(g, [])
        if cands:
            cands = [c for c in cands if c[0] not in positions]
        if cands:
            eq_open = cash + sum(p["qty"] * bs[s]["open_ff_g"][g] for s, p in positions.items())
            chosen = []
            if selection is None or len(cands) == 1:
                cands.sort(key=lambda c: order_rank[c[0]])
                if selection is None and len(cands) > 1:
                    pass
                n_free = max_slots - len(positions)
                for c in cands[:max(0, n_free)]:
                    chosen.append((c, weight))
            else:
                N = selection["N"]
                K = selection["K"]
                kind = selection["kind"]
                # 상대강도: 신호봉 i 직전 N일 수익률
                def rs_key(c):
                    s, ent_i, sig_i = c[0], c[1], c[2]
                    v = rs_ret[N][s][sig_i]
                    return -(v if not (v is None or (isinstance(v, float) and math.isnan(v))) else -9e9)
                cands_sorted = sorted(cands, key=lambda c: (rs_key(c), order_rank[c[0]]))
                top = cands_sorted[:min(K, len(cands_sorted))]
                if kind == "same10":
                    w_use = weight
                    n_free = max_slots - len(positions)
                    for c in top[:max(0, n_free)]:
                        chosen.append((c, w_use))
                elif kind == "concentrate":
                    w_use = 1.0 / max(1, len(top)) if K > 1 else 1.0
                    if K == 1:
                        w_use = 1.0
                    else:
                        w_use = 1.0 / K
                    for c in top:
                        chosen.append((c, w_use))
                elif kind == "cohort":
                    total = min(1.0, len(cands) * weight)
                    w_use = total / max(1, len(top))
                    for c in top:
                        chosen.append((c, w_use))
                else:
                    raise ValueError(kind)
            for (s, ent_i, sig_i), w_use in chosen:
                alloc = min(w_use * eq_open, cash)
                if alloc <= 0:
                    continue
                b = bs[s]
                px = b["open"][ent_i]
                qty = alloc / (px * B)
                kindE, ex_i, ex_g, forced = sched_exit(s, sig_i)
                positions[s] = {
                    "qty": qty, "entry": d, "entry_own_i": ent_i, "sig_own_i": sig_i,
                    "entry_px": float(px), "cost": float(alloc),
                    "exit_kind": kindE, "exit_own_i": ex_i, "exit_g": ex_g, "forced": forced,
                    "extended": False, "ext": ext,
                }
                cash -= alloc

        # ---- 시가 거래 후 가동률
        inv_open_g = sum(p["qty"] * bs[s]["open_ff_g"][g] for s, p in positions.items())
        eq_open_g = cash + inv_open_g
        expo[g] = inv_open_g / eq_open_g if eq_open_g > 0 else 0.0

        # ---- 3) 종가 청산 (close 만기, ext 조건, 데이터 끝 강제)
        for s in list(positions.keys()):
            p = positions[s]
            b = bs[s]
            j = b["own_at_g"][g]
            if j < 0:
                continue
            if p.get("ext") is not None:
                # ext: 기준 만기(t+H)부터 매 봉 종가 확인 — close > SMA 면 유지, close ≤ SMA 면 청산
                base_j = p["sig_own_i"] + H
                if j >= base_j:
                    sm = sma_map[p["ext"]["sma"]][s]
                    sv = sm[j]
                    if not (sv == sv):  # NaN
                        continue
                    if b["close"][j] <= sv:
                        if p["ext"]["exit"] == "close":
                            px = b["close"][j]
                            sell_trade(s, p, px, g, d, j, False)
                        else:  # nextopen
                            if j + 1 <= len(b["date"]) - 1:
                                p["exit_kind"] = "open"
                                p["exit_own_i"] = int(j + 1)
                                p["exit_g"] = int(b["g"][j + 1])
                            else:
                                sell_trade(s, p, b["close"][j], g, d, j, True)
                    else:
                        p["extended"] = True
                continue
            if p["exit_kind"] == "close" and p["exit_g"] == g:
                px = b["close"][p["exit_own_i"]]
                sell_trade(s, p, px, g, d, p["exit_own_i"], p["forced"])
                continue

        # ---- 4) 종가 평가
        invested = sum(p["qty"] * bs[s]["close_ff_g"][g] for s, p in positions.items())
        inv[g] = invested
        eq[g] = cash + invested
        npos[g] = len(positions)

        # ---- 5) 봉 i 종가 신호 → 다음 봉 시가 대기
        for s in C.SYMBOLS:
            b = bs[s]
            i = b["own_at_g"][g]
            if i < 0 or not sig_mom[s][i]:
                continue
            p = positions.get(s)
            if p is not None:
                continue
            if i + 1 >= len(b["date"]):
                continue
            ent_i = i + 1
            pending[int(b["g"][ent_i])].append((s, int(ent_i), int(i)))

    # ---- 데이터 끝 강제 청산
    last_g = G - 1
    d_last = dates[last_g]
    for s in list(positions.keys()):
        p = positions[s]
        b = bs[s]
        j = b["own_at_g"][last_g]
        if j < 0:
            j = len(b["date"]) - 1
        px = b["close"][j]
        sell_trade(s, p, px, last_g, d_last, j, True)
    inv[last_g] = 0.0
    eq[last_g] = cash
    npos[last_g] = 0

    return {"eq": eq, "inv": inv, "expo": expo, "npos": npos, "dates": dates,
            "trades": trades, "final_cash": cash}


def win_metrics(res, start):
    return C.slice_metrics(res["dates"], res["eq"], res["inv"], res["trades"], start, expo=res["expo"])


def fmt(m):
    return C.fmt_metrics(m)


# ------------------------------------------------------------------ ② 노출 보정 헬퍼
def curve_returns(eq, dates, start, end=C.END):
    i1 = dates.index(end)
    if start is None:
        i0 = 0
        e0 = C.START_EQUITY
    else:
        i0 = dates.index(start)
        e0 = float(eq[i0 - 1])
    sub = eq[i0:i1 + 1]
    curve = np.concatenate(([e0], sub))
    r = curve[1:] / curve[:-1] - 1.0
    return r, e0


def scaled_metrics(r, e0, k, days):
    rs = r * k
    curve = e0 * np.cumprod(1.0 + rs)
    curve = np.concatenate(([e0], curve))
    total = curve[-1] / e0 - 1.0
    cagr = (curve[-1] / e0) ** (C.YEAR_DAYS / days) - 1.0
    mdd = C.max_drawdown(curve)
    sd = np.std(rs, ddof=1)
    sh = float(np.mean(rs) / sd * math.sqrt(365.0)) if sd > 0 else 0.0
    return {"cagr": cagr, "mdd": mdd, "sharpe": sh, "total_return": total}


def ols_alpha(y, x):
    """y = α + β x + ε (일별 단순수익률). α 연율(×365.25), β, t(α), R²."""
    n = len(y)
    X = np.column_stack([np.ones(n), x])
    beta, *_ = np.linalg.lstsq(X, y, rcond=None)
    resid = y - X @ beta
    dof = n - 2
    s2 = float(resid @ resid) / dof if dof > 0 else float("nan")
    XtX_inv = np.linalg.inv(X.T @ X)
    se = np.sqrt(np.diag(XtX_inv) * s2)
    tstat = beta[1] / se[1] if se[1] > 0 else float("nan")
    ss_tot = float(np.sum((y - y.mean()) ** 2))
    r2 = 1.0 - float(resid @ resid) / ss_tot if ss_tot > 0 else 0.0
    return {"alpha_daily": float(beta[0]), "alpha_annual": float(beta[0] * 365.25),
            "t_alpha": tstat, "beta": float(beta[1]), "r2": float(r2), "n": int(n)}


# ====================================================================== main
def main():
    bars = C.load_bars()
    sigs = C.prepare_v7_signals(bars)
    sig_mom = {s: C.signal_momentum(bars["by_symbol"][s]["open"], bars["by_symbol"][s]["close"])
               for s in C.SYMBOLS}
    rs_ret = {}
    for N in (10, 20, 30):
        d = {}
        for s in C.SYMBOLS:
            c = bars["by_symbol"][s]["close"]
            a = np.full(len(c), np.nan)
            a[N:] = c[N:] / c[:-N] - 1.0
            d[s] = a
        rs_ret[N] = d

    out = {"windows": WINDOWS, "cost_bp": 9,
           "definitions": {
               "v7": "Book A 통합계좌: 10% 고정 슬롯, order 배분, 신호 바뀌면(다음 봉 시가) 청산, 편도 9bp",
               "m3d": "Momentum 3D: close>SMA20 & 전일대비 ≥+5% & 양봉 → t+1 시가 매수 → t+3 종가 매도 (1/10 슬롯, 재신호 무시, 편도 9bp)",
           }}

    # ---------- 기준 두 전략
    v7 = C.simulate_book_a(bars, sigs)
    m3d = simulate_m3d(bars, sig_mom, rs_ret)
    out["baseline"] = {"v7": {}, "m3d": {}}
    for w in WIN_ORDER:
        out["baseline"]["v7"][w] = fmt(win_metrics(v7, WINDOWS[w]))
        out["baseline"]["m3d"][w] = fmt(win_metrics(m3d, WINDOWS[w]))
    print("V7  :", {w: (out["baseline"]["v7"][w]["cagr_pct"], out["baseline"]["v7"][w]["mdd_pct"], out["baseline"]["v7"][w]["sharpe"]) for w in WIN_ORDER})
    print("M3D :", {w: (out["baseline"]["m3d"][w]["cagr_pct"], out["baseline"]["m3d"][w]["mdd_pct"], out["baseline"]["m3d"][w]["sharpe"]) for w in WIN_ORDER})

    # ================================================= ① V7 80% + M3D 20% 독립 자금
    print("\n[① 80/20 독립 자금]")
    comb = {}
    for wmix in (0.8, 0.9, 0.7, 0.5):
        eq_c = wmix * v7["eq"] + (1 - wmix) * m3d["eq"]
        inv_c = wmix * v7["inv"] + (1 - wmix) * m3d["inv"]
        # 시가 가동률: 자산가중
        expo_c = (wmix * v7["eq"] * v7["expo"] + (1 - wmix) * m3d["eq"] * m3d["expo"]) / np.maximum(eq_c, 1e-9)
        comb[f"{int(round(wmix*100))}_{int(round((1-wmix)*100))}"] = {
            "eq": eq_c, "inv": inv_c, "expo": expo_c, "dates": v7["dates"], "trades": []}
    out["test1_split"] = {"variants": {}}
    for key in ("80_20", "90_10", "70_30", "50_50"):
        rc = comb[key]
        d = {"label": {"80_20": "V7 80% + M3D 20%", "90_10": "V7 90% + M3D 10%",
                       "70_30": "V7 70% + M3D 30%", "50_50": "V7 50% + M3D 50%"}[key],
             "windows": {}}
        for w in WIN_ORDER:
            m = C.slice_metrics(rc["dates"], rc["eq"], rc["inv"], [], WINDOWS[w], expo=rc["expo"])
            mm = fmt(m)
            mm["n_trades"] = None
            mm["win_rate_pct"] = None
            mm["payoff"] = None
            b7 = out["baseline"]["v7"][w]
            mm["delta_cagr_pp"] = round(mm["cagr_pct"] - b7["cagr_pct"], 2)
            mm["delta_mdd_pp"] = round(mm["mdd_pct"] - b7["mdd_pct"], 2)
            mm["delta_sharpe"] = round(mm["sharpe"] - b7["sharpe"], 3)
            d["windows"][w] = mm
        out["test1_split"]["variants"][key] = d
        print(f"  {d['label']:22s}", {w: (d["windows"][w]["cagr_pct"], d["windows"][w]["mdd_pct"], d["windows"][w]["sharpe"]) for w in WIN_ORDER})

    # ================================================= ② 동일 자금 가동률 기준
    print("\n[② 동일 가동률 기준]")
    out["test2_exposure"] = {}
    for w in WIN_ORDER:
        st = WINDOWS[w]
        mv = win_metrics(v7, st)
        mm = win_metrics(m3d, st)
        uv, um = mv["avg_utilization"], mm["avg_utilization"]
        rv, e0v = curve_returns(v7["eq"], v7["dates"], st)
        rm, e0m = curve_returns(m3d["eq"], m3d["dates"], st)
        days = mv["days"]
        k_v7_to_m3d = um / uv if uv > 0 else 0.0
        k_m3d_to_v7 = uv / um if um > 0 else 0.0
        v7_scaled = scaled_metrics(rv, e0v, k_v7_to_m3d, days)   # V7을 M3D 노출로 축소
        m3d_scaled = scaled_metrics(rm, e0m, k_m3d_to_v7, days)  # M3D를 V7 노출로 확대
        alpha = ols_alpha(rm, rv)
        # 노출 회귀: M3D 일수익 = a + b × V7 익스포저(가동률)
        expo_v = v7["expo"][v7["dates"].index(st):v7["dates"].index(C.END) + 1] if st else v7["expo"]
        alpha_expo = ols_alpha(rm, expo_v)
        out["test2_exposure"][w] = {
            "util_v7_pct": round(uv * 100, 2), "util_m3d_pct": round(um * 100, 2),
            "v7": fmt(mv), "m3d": fmt(mm),
            "scale_factor_v7_to_m3d_exposure": round(k_v7_to_m3d, 4),
            "v7_scaled_to_m3d_exposure": {k: round(v * 100, 2) if k != "sharpe" else round(v, 3) for k, v in v7_scaled.items()},
            "scale_factor_m3d_to_v7_exposure": round(k_m3d_to_v7, 4),
            "m3d_scaled_to_v7_exposure": {k: round(v * 100, 2) if k != "sharpe" else round(v, 3) for k, v in m3d_scaled.items()},
            "alpha_regression_m3d_on_v7": {k: round(float(v), 6) for k, v in alpha.items()},
            "alpha_on_v7_exposure": {k: round(float(v), 6) for k, v in alpha_expo.items()},
            "ret_per_util_simple_v7_pct": round(mv["ret_per_util_simple"] * 100, 2),
            "ret_per_util_simple_m3d_pct": round(mm["ret_per_util_simple"] * 100, 2),
            "cagr_per_util_v7": round(mv["cagr_per_util"] * 100, 2),
            "cagr_per_util_m3d": round(mm["cagr_per_util"] * 100, 2),
        }
        print(f"  {w:9s} util V7 {uv*100:5.2f}% M3D {um*100:5.2f}% | V7@M3D노출 CAGR {v7_scaled['cagr']*100:6.2f}% MDD {v7_scaled['mdd']*100:6.1f}% Sharpe {v7_scaled['sharpe']:.2f} "
              f"| M3D@V7노출 CAGR {m3d_scaled['cagr']*100:6.2f}% | alpha_ann {alpha['alpha_annual']*100:6.2f}% t {alpha['t_alpha']:.2f} beta {alpha['beta']:.2f}")

    # ================================================= ③ 상대강도 상위 집중 배분
    print("\n[③ 상대강도 집중 배분]")
    out["test3_rs_concentration"] = {"simultaneous_counts": {}, "variants": []}
    # 동시 신호 분포 (진입일 기준)
    ent_days = defaultdict(list)
    for s in C.SYMBOLS:
        b = bars["by_symbol"][s]
        sm = sig_mom[s]
        for i in range(len(sm)):
            if sm[i] and i + 1 < len(b["date"]):
                ent_days[b["date"][i + 1]].append(s)
    cnt = defaultdict(int)
    for dte, lst in ent_days.items():
        if dte >= C.FULL2016_START:
            cnt[len(lst)] += 1
    out["test3_rs_concentration"]["simultaneous_counts"] = {
        "n_entry_days_from_2016": int(sum(cnt.values())),
        "dist": {str(k): int(v) for k, v in sorted(cnt.items())},
        "days_with_ge2": int(sum(v for k, v in cnt.items() if k >= 2)),
    }
    print("   동시신호 일수 분포:", dict(sorted(cnt.items())), "총", sum(cnt.values()))

    variants = [("same10", 20, 1), ("same10", 20, 2), ("same10", 20, 3),
                ("concentrate", 20, 1), ("concentrate", 20, 2), ("concentrate", 20, 3),
                ("cohort", 20, 1), ("cohort", 20, 2), ("cohort", 20, 3),
                ("cohort", 10, 1), ("cohort", 30, 1), ("cohort", 10, 2), ("cohort", 30, 2),
                ("concentrate", 10, 2), ("concentrate", 30, 2),
                ("concentrate", 10, 3), ("concentrate", 30, 3),
                ("same10", 10, 2), ("same10", 30, 2)]
    rs_cache = {}
    for kind, N, K in variants:
        key = (kind, N, K)
        r = simulate_m3d(bars, sig_mom, rs_ret, selection={"kind": kind, "N": N, "K": K})
        rs_cache[key] = r
        rec = {"kind": kind, "N": N, "K": K, "windows": {}}
        for w in WIN_ORDER:
            mm = fmt(win_metrics(r, WINDOWS[w]))
            bm = out["baseline"]["m3d"][w]
            mm["delta_cagr_vs_m3d_pp"] = round(mm["cagr_pct"] - bm["cagr_pct"], 2)
            mm["delta_vs_v7_pp"] = round(mm["cagr_pct"] - out["baseline"]["v7"][w]["cagr_pct"], 2)
            rec["windows"][w] = mm
        out["test3_rs_concentration"]["variants"].append(rec)
        print(f"  {kind:12s} N={N:2d} K={K} :", {w: (rec['windows'][w]['cagr_pct'], rec['windows'][w]['mdd_pct'], rec['windows'][w]['sharpe'], rec['windows'][w]['avg_utilization_pct']) for w in WIN_ORDER})

    # ================================================= ④ 보유 연장 (SMA)
    print("\n[④ 3일 이후 추세 유지 시 보유 연장]")
    out["test4_hold_extension"] = {"variants": {}}
    ext_variants = {
        "sma20_close": {"sma": "sma20", "exit": "close"},
        "sma20_nextopen": {"sma": "sma20", "exit": "nextopen"},
        "sma10_close": {"sma": "sma10", "exit": "close"},
    }
    for name, cfg in ext_variants.items():
        r = simulate_m3d(bars, sig_mom, rs_ret, ext=cfg)
        rec = {"config": cfg, "windows": {}}
        for w in WIN_ORDER:
            mm = fmt(win_metrics(r, WINDOWS[w]))
            bm = out["baseline"]["m3d"][w]
            mm["delta_cagr_vs_m3d_pp"] = round(mm["cagr_pct"] - bm["cagr_pct"], 2)
            mm["delta_mdd_vs_m3d_pp"] = round(mm["mdd_pct"] - bm["mdd_pct"], 2)
            mm["delta_sharpe_vs_m3d"] = round(mm["sharpe"] - bm["sharpe"], 3)
            rec["windows"][w] = mm
        out["test4_hold_extension"]["variants"][name] = rec
        # 확장 통계: extended 거래 수
        ext_tr = [t for t in r["trades"] if t.get("extended")]
        rec["n_extended_trades_all"] = len(ext_tr)
        rec["avg_bars_held_all"] = round(float(np.mean([t["bars_held"] for t in r["trades"]])), 2) if r["trades"] else None
        print(f"  {name:15s}:", {w: (rec['windows'][w]['cagr_pct'], rec['windows'][w]['mdd_pct'], rec['windows'][w]['sharpe'], rec['windows'][w]['n_trades']) for w in WIN_ORDER}, "ext trades:", len(ext_tr))

    # ================================================= 비용 스트레스 (M3D 기준선·연장·집중 대표)
    print("\n[비용 스트레스 15/25bp]")
    stress = {}
    for lvl, sl in (("15bp", 0.0011), ("25bp", 0.0021)):
        r = simulate_m3d(bars, sig_mom, rs_ret, slip=sl)
        stress[f"m3d_{lvl}"] = {w: fmt(win_metrics(r, WINDOWS[w])) for w in WIN_ORDER}
        r = simulate_m3d(bars, sig_mom, rs_ret, slip=sl, ext={"sma": "sma20", "exit": "close"})
        stress[f"m3d_ext_sma20_close_{lvl}"] = {w: fmt(win_metrics(r, WINDOWS[w])) for w in WIN_ORDER}
        r = simulate_m3d(bars, sig_mom, rs_ret, slip=sl, selection={"kind": "cohort", "N": 20, "K": 1})
        stress[f"m3d_cohort_N20_K1_{lvl}"] = {w: fmt(win_metrics(r, WINDOWS[w])) for w in WIN_ORDER}
    out["stress_costs"] = stress
    for k, v in stress.items():
        print("  ", k, {w: (v[w]["cagr_pct"], v[w]["sharpe"]) for w in WIN_ORDER})

    # ================================================= 원장·자산곡선 저장
    os.makedirs(C.LEDGER_DIR, exist_ok=True)
    # M3D 기준선 거래 원장
    def write_trades(path, trades):
        cols = ["symbol", "entry", "exit", "entry_own_i", "exit_own_i", "entry_px", "exit_px",
                "cost", "proceeds", "ret", "bars_held", "forced", "extended"]
        with open(path, "w", encoding="utf-8") as f:
            f.write(",".join(cols) + "\n")
            for t in trades:
                f.write(",".join(str(t.get(c, "")) for c in cols) + "\n")

    write_trades(os.path.join(C.LEDGER_DIR, "part1_m3d_baseline_trades.csv"), m3d["trades"])
    write_trades(os.path.join(C.LEDGER_DIR, "part1_m3d_ext_sma20_close_trades.csv"),
                 simulate_m3d(bars, sig_mom, rs_ret, ext={"sma": "sma20", "exit": "close"})["trades"])
    # 일별 자산곡선 (정규화 = eq / START_EQUITY)
    cols = {"date": v7["dates"]}
    cols["v7"] = v7["eq"] / C.START_EQUITY
    cols["m3d"] = m3d["eq"] / C.START_EQUITY
    cols["combo_80_20"] = comb["80_20"]["eq"] / C.START_EQUITY
    cols["v7_expo"] = v7["expo"]
    cols["m3d_expo"] = m3d["expo"]
    with open(os.path.join(C.LEDGER_DIR, "part1_equity_curves.csv"), "w", encoding="utf-8") as f:
        keys = list(cols.keys())
        f.write(",".join(keys) + "\n")
        for i in range(len(v7["dates"])):
            f.write(",".join(str(cols[k][i]) if k == "date" else f"{float(cols[k][i]):.8f}" for k in keys) + "\n")

    # ================================================= 표(마크다운)
    write_tables(out)
    C.save_json(out, os.path.join(C.OUT_DIR, "part1_results.json"))
    print("\nsaved out/part1_results.json, out/part1_tables.md")
    return out


def write_tables(out):
    L = []
    L.append("# Part 1 — Momentum 3D 마지막 반증 4종 (표)\n")
    b7 = out["baseline"]["v7"]
    bm = out["baseline"]["m3d"]
    L.append("## T1-0. 기준선 (편도 9bp)\n")
    L.append("| 구간 | 전략 | 누적 | CAGR | MDD | Sharpe | 거래 | 승률 | 손익비 | 가동률 |")
    L.append("|---|---|---:|---:|---:|---:|---:|---:|---:|---:|")
    for w in WIN_ORDER:
        for lab, b in (("V7 원본(Book A)", b7), ("Momentum 3D", bm)):
            x = b[w]
            L.append(f"| {WIN_LABEL[w]} | {lab} | {x['total_return_pct']:.2f}% | {x['cagr_pct']:.2f}% | {x['mdd_pct']:.2f}% | {x['sharpe']:.2f} | {x['n_trades']} | {x['win_rate_pct']:.2f}% | {x['payoff']:.2f} | {x['avg_utilization_pct']:.2f}% |")
    L.append("\n## T1-1. ① 독립 자금 배분 (V7 + M3D)\n")
    L.append("| 배분 | 구간 | 누적 | CAGR | MDD | Sharpe | 가동률 | ΔCAGR vs V7 100% | ΔMDD | ΔSharpe |")
    L.append("|---|---|---:|---:|---:|---:|---:|---:|---:|---:|")
    for key, d in out["test1_split"]["variants"].items():
        for w in WIN_ORDER:
            x = d["windows"][w]
            L.append(f"| {d['label']} | {WIN_LABEL[w]} | {x['total_return_pct']:.2f}% | {x['cagr_pct']:.2f}% | {x['mdd_pct']:.2f}% | {x['sharpe']:.2f} | {x['avg_utilization_pct']:.2f}% | {x['delta_cagr_pp']:+.2f}%p | {x['delta_mdd_pp']:+.2f}%p | {x['delta_sharpe']:+.3f} |")
    L.append("\n## T1-2. ② 동일 자금 가동률 기준\n")
    L.append("| 구간 | 가동률 V7 | 가동률 M3D | V7@M3D노출 CAGR | MDD | Sharpe | M3D@V7노출 CAGR | MDD | Sharpe | M3D 원 CAGR | V7 원 CAGR | M3D α(연) | t | β |")
    L.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for w in WIN_ORDER:
        e = out["test2_exposure"][w]
        vs = e["v7_scaled_to_m3d_exposure"]; ms = e["m3d_scaled_to_v7_exposure"]; a = e["alpha_regression_m3d_on_v7"]
        L.append(f"| {WIN_LABEL[w]} | {e['util_v7_pct']:.2f}% | {e['util_m3d_pct']:.2f}% | {vs['cagr']:.2f}% | {vs['mdd']:.2f}% | {vs['sharpe']:.2f} | {ms['cagr']:.2f}% | {ms['mdd']:.2f}% | {ms['sharpe']:.2f} | {e['m3d']['cagr_pct']:.2f}% | {e['v7']['cagr_pct']:.2f}% | {a['alpha_annual']*100:.2f}% | {a['t_alpha']:.2f} | {a['beta']:.2f} |")
    L.append("\n가동률당 단순 연율 수익(평균 일수익 ÷ 평균 가동률 × 365):")
    L.append("| 구간 | V7 | M3D | CAGR/가동률 V7 | CAGR/가동률 M3D |")
    L.append("|---|---:|---:|---:|---:|")
    for w in WIN_ORDER:
        e = out["test2_exposure"][w]
        L.append(f"| {WIN_LABEL[w]} | {e['ret_per_util_simple_v7_pct']:.2f}% | {e['ret_per_util_simple_m3d_pct']:.2f}% | {e['cagr_per_util_v7']:.2f}% | {e['cagr_per_util_m3d']:.2f}% |")
    L.append("\n## T1-3. ③ 상대강도 상위 집중 배분 (M3D 기준선 대비)\n")
    L.append("동시 신호 일수(2016~): " + str(out["test3_rs_concentration"]["simultaneous_counts"]["dist"]) + f" — 동시 2종목 이상 {out['test3_rs_concentration']['simultaneous_counts']['days_with_ge2']}일 / {out['test3_rs_concentration']['simultaneous_counts']['n_entry_days_from_2016']}일\n")
    L.append("| 종류 | N | K | 공통 CAGR | 공통 MDD | 공통 Sharpe | OOS CAGR | OOS MDD | OOS Sharpe | 전기간 CAGR | 전기간 Sharpe | 가동률(공통) | ΔCAGR vs M3D(공통) |")
    L.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for v in out["test3_rs_concentration"]["variants"]:
        c = v["windows"]["common10"]; o = v["windows"]["oos"]; f = v["windows"]["full2016"]
        L.append(f"| {v['kind']} | {v['N']} | {v['K']} | {c['cagr_pct']:.2f}% | {c['mdd_pct']:.2f}% | {c['sharpe']:.2f} | {o['cagr_pct']:.2f}% | {o['mdd_pct']:.2f}% | {o['sharpe']:.2f} | {f['cagr_pct']:.2f}% | {f['sharpe']:.2f} | {c['avg_utilization_pct']:.2f}% | {c['delta_cagr_vs_m3d_pp']:+.2f}%p |")
    L.append("\n## T1-4. ④ 보유 연장 (t+3 종가 > SMA이면 유지, 깨질 때 청산)\n")
    L.append("| 규칙 | 구간 | 누적 | CAGR | MDD | Sharpe | 거래 | 승률 | 손익비 | 가동률 | ΔCAGR vs M3D |")
    L.append("|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for name, rec in out["test4_hold_extension"]["variants"].items():
        for w in WIN_ORDER:
            x = rec["windows"][w]
            L.append(f"| {name} | {WIN_LABEL[w]} | {x['total_return_pct']:.2f}% | {x['cagr_pct']:.2f}% | {x['mdd_pct']:.2f}% | {x['sharpe']:.2f} | {x['n_trades']} | {x['win_rate_pct']:.2f}% | {x['payoff']:.2f} | {x['avg_utilization_pct']:.2f}% | {x['delta_cagr_vs_m3d_pp']:+.2f}%p |")
    L.append("\n## T1-5. 비용 스트레스 (편도 15·25bp)\n")
    L.append("| 변형 | 구간 | CAGR | MDD | Sharpe | ΔCAGR vs 9bp M3D |")
    L.append("|---|---|---:|---:|---:|---:|")
    for k, v in out["stress_costs"].items():
        for w in WIN_ORDER:
            x = v[w]
            base = bm[w] if "ext" not in k and "cohort" not in k else (out["test4_hold_extension"]["variants"]["sma20_close"]["windows"][w] if "ext" in k else out["baseline"]["m3d"][w])
            L.append(f"| {k} | {WIN_LABEL[w]} | {x['cagr_pct']:.2f}% | {x['mdd_pct']:.2f}% | {x['sharpe']:.2f} | {x['cagr_pct']-base['cagr_pct']:+.2f}%p |")
    with open(os.path.join(C.OUT_DIR, "part1_tables.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")


if __name__ == "__main__":
    main()
