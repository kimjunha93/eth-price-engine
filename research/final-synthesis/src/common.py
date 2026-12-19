#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""final-synthesis 공통 엔진 — 데이터·지표·비용·평가지표·Book A 통합계좌 시뮬레이터.

이 모듈은 work_research/final-synthesis/ 안에서만 쓰이며, 기존 운영 코드는 건드리지 않는다.
규칙·비용·지표 정의는 선행 연구(v7-pickle-crosscheck, v7-external-filters, momentum-3d,
v7-deep-audit)와 동일하게 맞췄고, 기준선 재현으로 검증한다(verify_baseline.py).

비용(기본): 편도 9bp = 수수료 4bp + 슬리피지 5bp, 곱셈 반영
    BUY  = open × (1.0004)(1.0005) = open × 1.0009002
    SELL = open × (0.9996)(0.9995) = open × 0.9991002
스트레스: 편도 15bp(수수료 4 + 슬리피지 11), 25bp(수수료 4 + 슬리피지 21).

시차(look-ahead 금지) 규칙
  * 빗썸 일봉 라벨 b는 KST [b 00:00, b+1 00:00) 봉. 종가 확정 = KST b+1 00:00 = UTC b 15:00.
  * V7 신호: 봉 b의 종가 시점에 확정된 지표(close_b > SMA20_b, Wilder RSI14_b > 50) → b+1 시가 체결.
  * FNG: Alternative.me 일별 행 라벨 u(UTC 00:00) → 봉 b에는 u ≤ b−1 만 사용(lag 1).
  * 미국 현물 ETF 순유입(Farside): 행 라벨 u(미국 거래일) → 봉 b에는 u ≤ b−2 만 사용(lag 2).
  * BTC200 / vol60(리스크 컨트롤): 신호봉 b 시점에 확정된 값(BTC 종가·SMA200_b, 봉 b까지의
    20개 일간수익률 변동성)만 사용 → b+1 시가 체결.
"""
import csv
import math
import os
import datetime as dt
from collections import defaultdict

import numpy as np

SRC_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(SRC_DIR)                      # work_research/final-synthesis
DATA_DIR = os.path.join(ROOT, "data")
OUT_DIR = os.path.join(ROOT, "out")
LEDGER_DIR = os.path.join(OUT_DIR, "ledgers")

SYMBOLS = ["BTC", "ETH", "XRP", "SOL", "DOGE", "ADA", "AVAX", "LINK", "TRX", "BCH"]
MAJORS = ["BTC", "ETH", "SOL"]

END = "2026-12-18"
FULL_START = "2013-12-27"
FULL2016_START = "2016-01-01"
FNG_FULL_START = "2018-02-02"
COMMON10_START = "2022-03-11"
ETF_FNG_START = "2024-09-01"
OOS_START = "2025-01-01"
YEAR_DAYS = 365.25
START_EQUITY = 10_000_000.0

FEE = 0.0004
SLIP = 0.0005
COST_LEVELS = {"9bp": 0.0005, "15bp": 0.0011, "25bp": 0.0021}   # 슬리피지 부분(수수료 4bp 고정)


def buy_mult(fee=FEE, slip=SLIP):
    return (1.0 + fee) * (1.0 + slip)


def sell_mult(fee=FEE, slip=SLIP):
    return (1.0 - fee) * (1.0 - slip)


# ======================================================================= 데이터
def load_bars(path=None):
    """bithumb_daily.csv → 전역 달력 + 종목별 OHLCV 배열."""
    path = path or os.path.join(DATA_DIR, "bithumb_daily.csv")
    raw = {}
    with open(path, encoding="utf-8") as f:
        for r in csv.DictReader(f):
            s = r["symbol"]
            d = raw.setdefault(s, {"date": [], "open": [], "high": [], "low": [],
                                   "close": [], "value": []})
            d["date"].append(r["date"])
            for k in ("open", "high", "low", "close"):
                d[k].append(float(r[k]))
            d["value"].append(float(r["value_krw"]))
    dates = sorted({x for s in raw for x in raw[s]["date"]})
    gidx = {d: i for i, d in enumerate(dates)}
    G = len(dates)
    by_symbol = {}
    for s in SYMBOLS:
        d = raw[s]
        assert d["date"] == sorted(d["date"]), f"{s} dates not sorted"
        b = {k: np.asarray(d[k], dtype=float) for k in ("open", "high", "low", "close", "value")}
        b["date"] = d["date"]
        b["g"] = np.asarray([gidx[x] for x in d["date"]], dtype=int)
        own_at_g = np.full(G, -1, dtype=int)
        for i, g in enumerate(b["g"]):
            own_at_g[g] = i
        b["own_at_g"] = own_at_g
        close_ff = np.full(G, np.nan)
        open_ff = np.full(G, np.nan)
        last = np.nan
        for g in range(G):
            i = own_at_g[g]
            if i >= 0:
                last = b["close"][i]
                open_ff[g] = b["open"][i]
                close_ff[g] = last
            else:
                open_ff[g] = last
                close_ff[g] = last
        b["close_ff_g"] = close_ff
        b["open_ff_g"] = open_ff
        by_symbol[s] = b
    return {"dates": dates, "gidx": gidx, "by_symbol": by_symbol, "G": G}


# =================================================================== 지표(추세)
def sma(values, n):
    a = np.asarray(values, dtype=float)
    out = np.full(len(a), np.nan)
    if len(a) < n:
        return out
    c = np.cumsum(a)
    out[n - 1:] = (c[n - 1:] - np.concatenate(([0.0], c[:-n]))) / n
    return out


def rsi_wilder(values, n=14):
    """Wilder RSI, 첫 n변화 단순평균 시드 → Wilder 평활 (V7 정의)."""
    a = np.asarray(values, dtype=float)
    out = np.full(len(a), np.nan)
    if len(a) <= n:
        return out
    deltas = np.diff(a)
    gain = np.where(deltas > 0, deltas, 0.0)
    loss = np.where(deltas < 0, -deltas, 0.0)
    avg_g = gain[:n].mean()
    avg_l = loss[:n].mean()

    def val(g, l):
        if l == 0 and g == 0:
            return 50.0
        if l == 0:
            return 100.0
        return 100.0 - 100.0 / (1.0 + g / l)

    out[n] = val(avg_g, avg_l)
    for i in range(n + 1, len(a)):
        avg_g = (avg_g * (n - 1) + gain[i - 1]) / n
        avg_l = (avg_l * (n - 1) + loss[i - 1]) / n
        out[i] = val(avg_g, avg_l)
    return out


def signal_v7(close, sma_n=20, rsi_n=14, rsi_th=50.0):
    """V7(E1): 봉 종가 시점 조건 — close > SMA20 AND Wilder RSI14 > 50. NaN 구간은 False."""
    s = sma(close, sma_n)
    r = rsi_wilder(close, rsi_n)
    with np.errstate(invalid="ignore"):
        sig = (close > s) & (r > rsi_th)
    sig[np.isnan(s) | np.isnan(r)] = False
    return sig


def signal_momentum(open_, close, sma_n=20, th=0.05):
    """Momentum 3D: close > SMA20 AND close/prev_close−1 ≥ +5% AND close > open (양봉)."""
    s = sma(close, sma_n)
    ret = np.full(len(close), np.nan)
    ret[1:] = close[1:] / close[:-1] - 1.0
    with np.errstate(invalid="ignore"):
        sig = (close > s) & (ret >= th) & (close > open_)
    sig[np.isnan(s) | np.isnan(ret)] = False
    return sig


def prepare_v7_signals(bars):
    return {s: signal_v7(bars["by_symbol"][s]["close"]) for s in SYMBOLS}


# =============================================================== 평가지표(공통)
def max_drawdown(eq):
    eq = np.asarray(eq, dtype=float)
    peak = np.maximum.accumulate(eq)
    dd = eq / peak - 1.0
    return float(dd.min()) if len(dd) else 0.0


def sharpe(equity, first_from=None, year_days=365.0):
    eq = np.asarray(equity, dtype=float)
    if first_from is not None:
        eq = np.concatenate(([first_from], eq))
    if len(eq) < 3:
        return 0.0
    r = eq[1:] / eq[:-1] - 1.0
    sd = np.std(r, ddof=1)
    if sd == 0:
        return 0.0
    return float(np.mean(r) / sd * math.sqrt(year_days))


def trade_stats(trades):
    rets = np.asarray([t["ret"] for t in trades], dtype=float)
    if len(rets) == 0:
        return {"n": 0, "win_rate": None, "payoff": None, "avg_win": None, "avg_loss": None, "avg_ret": None}
    wins = rets[rets > 0]
    losses = rets[rets <= 0]
    wr = float(len(wins) / len(rets))
    aw = float(wins.mean()) if len(wins) else 0.0
    al = float(losses.mean()) if len(losses) else 0.0
    payoff = float(aw / abs(al)) if len(losses) and al != 0 else float("inf")
    return {"n": int(len(rets)), "win_rate": wr, "payoff": payoff,
            "avg_win": aw, "avg_loss": al, "avg_ret": float(rets.mean())}


def max_consecutive_losses(trades):
    best = cur = 0
    for t in trades:
        if t["ret"] <= 0:
            cur += 1
            best = max(best, cur)
        else:
            cur = 0
    return best


def drawdown_durations(dates, eq, start=None, end=END):
    i1 = dates.index(end)
    if start is None:
        i0 = 0
        ds = [dates[0]] + dates[0:i1 + 1]
        vs = eq[0:i1 + 1]
        # 첫 점을 기준점으로 (초기 자본)
        vs = np.concatenate(([eq[0]], eq[0:i1 + 1]))
    else:
        i0 = dates.index(start)
        ds = [dates[i0 - 1]] + dates[i0:i1 + 1]
        vs = np.concatenate(([eq[i0 - 1]], eq[i0:i1 + 1]))

    def dd(a, b):
        return (dt.date.fromisoformat(b) - dt.date.fromisoformat(a)).days

    peak_v = vs[0]
    peak_d = ds[0]
    in_dd = False
    best_dur, best_span = 0, None
    for v, d in zip(vs[1:], ds[1:]):
        if v >= peak_v:
            if in_dd:
                dur = dd(peak_d, d)
                if dur > best_dur:
                    best_dur, best_span = dur, (peak_d, d)
            peak_v, peak_d = v, d
            in_dd = False
        else:
            in_dd = True
    ongoing = dd(peak_d, ds[-1]) if in_dd else 0
    return {"longest_recovery_days": int(best_dur), "longest_span": best_span,
            "ongoing_days": int(ongoing), "ongoing_from": peak_d if in_dd else None,
            "underwater_at_end": bool(in_dd)}


def slice_metrics(dates, eq, inv, trades, start=None, end=END, initial=START_EQUITY,
                  expo=None, expo_close=None):
    """전 역사 연속 곡선을 [start, end]로 잘라 지표 계산 (구간 직전날 종가 = 기초)."""
    i1 = dates.index(end)
    if start is None:
        i0 = 0
        e0 = initial
        d0 = dates[0]
    else:
        i0 = dates.index(start)
        e0 = float(eq[i0 - 1])
        d0 = dates[i0]
    sub = eq[i0:i1 + 1]
    days = (dt.date.fromisoformat(end) - dt.date.fromisoformat(d0)).days
    total = float(sub[-1] / e0 - 1.0)
    cagr = float((sub[-1] / e0) ** (YEAR_DAYS / days) - 1.0) if days > 0 and sub[-1] > 0 else -1.0
    curve = np.concatenate(([e0], sub))
    mdd = max_drawdown(curve)
    sh = sharpe(sub, first_from=e0)
    tr = [t for t in trades if d0 <= t["exit"] <= end]
    ts = trade_stats(tr)
    expo_close_calc = inv[i0:i1 + 1] / eq[i0:i1 + 1]
    if expo is None:
        expo_use = expo_close_calc
    else:
        expo_use = np.asarray(expo[i0:i1 + 1], dtype=float)
    avg_util = float(np.mean(expo_use))
    avg_util_close = float(np.mean(expo_close_calc))
    r = curve[1:] / curve[:-1] - 1.0
    out = {
        "start": d0, "end": end, "days": int(days),
        "total_return": total, "cagr": cagr, "mdd": float(mdd), "sharpe": float(sh),
        "n_trades": ts["n"], "win_rate": ts["win_rate"], "payoff": ts["payoff"],
        "avg_win": ts["avg_win"], "avg_loss": ts["avg_loss"], "avg_trade_ret": ts["avg_ret"],
        "avg_utilization": avg_util,                 # 시가 거래 후 보유 평가액 / 총평가액
        "avg_utilization_close": avg_util_close,     # 종가 기준 보유 평가액 / 총평가액
        "days_in_market_pct": float(np.mean(expo_use > 0)),
        "final_equity": float(sub[-1]),
        "max_consec_losses": max_consecutive_losses(tr),
        # 노출 보정 수익(참고): 연율 환산 평균 일수익 ÷ 평균 가동률 (단순 지표)
        "ret_per_util_simple": float(np.mean(r) / avg_util * YEAR_DAYS) if avg_util > 0 else None,
        "cagr_per_util": float(cagr / avg_util) if avg_util > 0 else None,
    }
    out.update(drawdown_durations(dates, eq, start=start, end=end))
    return out


def fmt_metrics(m):
    """JSON/표에 넣기 좋은 반올림 (보고서 표기용)."""
    def r(x, nd):
        return None if x is None else round(float(x), nd)
    return {
        "start": m["start"], "end": m["end"], "days": m["days"],
        "total_return_pct": r(m["total_return"] * 100, 2),
        "cagr_pct": r(m["cagr"] * 100, 2),
        "mdd_pct": r(m["mdd"] * 100, 2),
        "sharpe": r(m["sharpe"], 3),
        "n_trades": m["n_trades"],
        "win_rate_pct": r((m["win_rate"] or 0) * 100, 2) if m["win_rate"] is not None else None,
        "payoff": r(m["payoff"], 3) if m["payoff"] is not None else None,
        "avg_trade_ret_pct": r((m["avg_trade_ret"] or 0) * 100, 3) if m["avg_trade_ret"] is not None else None,
        "avg_utilization_pct": r(m["avg_utilization"] * 100, 2),
        "avg_utilization_close_pct": r(m["avg_utilization_close"] * 100, 2),
        "days_in_market_pct": r(m["days_in_market_pct"] * 100, 2),
        "ret_per_util_simple_pct": r((m["ret_per_util_simple"] or 0) * 100, 2) if m["ret_per_util_simple"] is not None else None,
        "cagr_per_util": r(m["cagr_per_util"] * 100, 2) if m["cagr_per_util"] is not None else None,
        "max_consec_losses": m["max_consec_losses"],
        "longest_recovery_days": m["longest_recovery_days"],
        "ongoing_days": m["ongoing_days"],
    }


# ================================================================ Book A 통합계좌
def simulate_book_a(bars, sigs=None, weight=0.10, mode="order", fee=FEE, slip=SLIP,
                    entry_ok=None, hold_ok=None, mult_sig=None, daily_mult=False,
                    blocked_spans=None, symbols=None):
    """V7 Book A 통합계좌 + 훅.

    규칙(기준선 = 훅 없음; books.run_book_a 와 동일해야 함):
      * 신호: 봉 i 종가 시점 V7 LONG → 다음 봉(i+1, 실행일) 시가 매수.
      * 보유 중 신호가 CASH로 바뀌면 다음 봉 시가에 전량 청산.
      * 각 종목 목표 비중 = equity × 10% (고정 슬롯, 보유 중 리밸런싱 없음),
        현금 부족 시 목록 순서(order)로 배정·부분 배정.
    훅(배열은 종목별 '자기 봉' 인덱스 i = 신호봉 기준):
      entry_ok[s][i]  : False면 신호봉 i의 신규 진입을 건너뜀(신호 유지 시 다음 봉 재시도).
      hold_ok[s][i]   : 보유 중 신호봉 i에서 False면 다음 봉 시가에 필터 청산.
      mult_sig[s][i]  : 목표 비중 배수(10% × mult). daily_mult=False면 진입 시에만 적용.
      daily_mult=True : 보유 중에도 신호봉 i의 mult가 직전 적용값과 다르면 다음 봉 시가에
                        목표금액(weight × mult × 시가 총평가)으로 조정(부분 매도/추가 매수).
                        mult=1이면 조정이 없어 기준선과 정확히 같다.
      blocked_spans[s]: [(j0, j1)] 신호 배열을 False로 덮음(상위 거래 제거용, j = 신호봉).
    """
    symbols = list(SYMBOLS if symbols is None else symbols)
    if sigs is None:
        sigs = prepare_v7_signals(bars)
    B = buy_mult(fee, slip)
    S = sell_mult(fee, slip)
    dates = bars["dates"]
    G = bars["G"]
    bs = bars["by_symbol"]

    # blocked_spans → 신호 사본
    if blocked_spans:
        sig_use = {}
        for s in symbols:
            a = np.array(sigs[s], dtype=bool, copy=True)
            for (j0, j1) in blocked_spans.get(s, []):
                a[max(0, int(j0)):max(0, int(j1))] = False
            sig_use[s] = a
    else:
        sig_use = {s: sigs[s] for s in symbols}

    cash = START_EQUITY
    qty = {s: 0.0 for s in symbols}
    cost_total = {s: 0.0 for s in symbols}     # 에피소드 누적 매수금
    proc_total = {s: 0.0 for s in symbols}     # 에피소드 누적 매도대금(부분매도 포함)
    ent_date = {s: None for s in symbols}
    ent_own = {s: None for s in symbols}
    cur_mult = {s: None for s in symbols}
    n_adjust = {s: 0 for s in symbols}
    trades = []
    eq = np.zeros(G)
    inv = np.zeros(G)
    expo = np.zeros(G)
    npos = np.zeros(G, dtype=int)

    def close_episode(s, d, own_i, reason):
        nonlocal cash
        proceeds = proc_total[s]
        trades.append({
            "symbol": s, "entry": ent_date[s], "exit": d,
            "entry_own_i": int(ent_own[s]), "exit_own_i": int(own_i),
            "cost": float(cost_total[s]), "proceeds": float(proceeds),
            "ret": float(proceeds / cost_total[s] - 1.0), "reason": reason,
            "n_adjust": int(n_adjust[s]),
        })
        qty[s] = 0.0
        cost_total[s] = 0.0
        proc_total[s] = 0.0
        ent_date[s] = None
        ent_own[s] = None
        cur_mult[s] = None
        n_adjust[s] = 0

    for g, d in enumerate(dates):
        # ---------------- 1) 시가: 청산 (신호 CASH 또는 필터)
        for s in symbols:
            b = bs[s]
            i = b["own_at_g"][g]
            if i < 0 or qty[s] <= 0:
                continue
            ps = bool(sig_use[s][i - 1]) if i >= 1 else False
            reason = None
            if not ps:
                reason = "signal"
            elif hold_ok is not None and s in hold_ok and not bool(hold_ok[s][i - 1]):
                reason = "filter"
            if reason is not None:
                px = b["open"][i]
                proceeds = qty[s] * px * S
                cash += proceeds
                proc_total[s] += proceeds
                close_episode(s, d, i, reason)

        # ---------------- 1b) 시가: 리스크 컨트롤 daily_mult 조정 (신호 LONG 유지 중)
        if daily_mult and mult_sig is not None:
            eq_open = cash + sum(qty[s] * bs[s]["open"][bs[s]["own_at_g"][g]]
                                 for s in symbols if qty[s] > 0 and bs[s]["own_at_g"][g] >= 0)
            targets = {}
            for s in symbols:
                i = bs[s]["own_at_g"][g]
                if i < 1 or qty[s] <= 0:
                    continue
                if not bool(sig_use[s][i - 1]):
                    continue
                m_new = float(mult_sig[s][i - 1])
                if cur_mult[s] is None or abs(m_new - cur_mult[s]) > 1e-12:
                    targets[s] = weight * m_new * eq_open
            # 매도 먼저 → 현금 확보 후 매수
            for s, tv in targets.items():
                i = bs[s]["own_at_g"][g]
                px = bs[s]["open"][i]
                cur_val = qty[s] * px
                if cur_val > tv + 1e-9 * eq_open:
                    sell_val = cur_val - tv
                    q_sell = min(qty[s], sell_val / px)
                    proceeds = q_sell * px * S
                    cash += proceeds
                    proc_total[s] += proceeds
                    qty[s] -= q_sell
                    n_adjust[s] += 1
                    cur_mult[s] = float(mult_sig[s][i - 1])
            for s, tv in targets.items():
                if s not in targets:
                    continue
                i = bs[s]["own_at_g"][g]
                px = bs[s]["open"][i]
                cur_val = qty[s] * px
                if tv > cur_val + 1e-9 * eq_open and cash > 0:
                    buy_val = min(tv - cur_val, cash)
                    qty[s] += buy_val / (px * B)
                    cost_total[s] += buy_val
                    cash -= buy_val
                    n_adjust[s] += 1
                cur_mult[s] = float(mult_sig[s][i - 1])

        # ---------------- 2) 시가: 신규 진입
        cands = []
        for s in symbols:
            b = bs[s]
            i = b["own_at_g"][g]
            if i < 1 or qty[s] > 0:
                continue
            if not bool(sig_use[s][i - 1]):
                continue
            if entry_ok is not None and s in entry_ok and not bool(entry_ok[s][i - 1]):
                continue
            cands.append(s)
        if cands:
            eq_open = cash + sum(qty[s] * bs[s]["open_ff_g"][g] for s in symbols if qty[s] > 0)
            tgt = {}
            for s in cands:
                i = bs[s]["own_at_g"][g]
                m = 1.0 if mult_sig is None or s not in mult_sig else float(mult_sig[s][i - 1])
                tgt[s] = weight * m * eq_open
            need = sum(tgt.values())
            if cash >= need:
                alloc = dict(tgt)
            elif mode == "order":
                alloc, rem = {}, cash
                for s in cands:
                    a = min(tgt[s], rem)
                    alloc[s] = a
                    rem -= a
            elif mode == "reverse":
                alloc, rem = {}, cash
                for s in reversed(cands):
                    a = min(tgt[s], rem)
                    alloc[s] = a
                    rem -= a
            elif mode == "pro_rata":
                sc = cash / need if need > 0 else 0.0
                alloc = {s: tgt[s] * sc for s in cands}
            else:
                raise ValueError(mode)
            for s in cands:
                a = alloc.get(s, 0.0)
                if a <= 0:
                    continue
                i = bs[s]["own_at_g"][g]
                px = bs[s]["open"][i]
                qty[s] += a / (px * B)
                cost_total[s] += a
                if ent_date[s] is None:
                    ent_date[s] = d
                    ent_own[s] = int(i)
                    cur_mult[s] = (float(mult_sig[s][i - 1]) if (mult_sig is not None and s in mult_sig) else 1.0)
                cash -= a

        # ---------------- 3) 시가 거래 후 가동률 / 종가 평가
        inv_open_g = sum(qty[s] * bs[s]["open_ff_g"][g] for s in symbols if qty[s] > 0)
        eq_open_g = cash + inv_open_g
        expo[g] = inv_open_g / eq_open_g if eq_open_g > 0 else 0.0
        invested = sum(qty[s] * bs[s]["close_ff_g"][g] for s in symbols if qty[s] > 0)
        inv[g] = invested
        eq[g] = cash + invested
        npos[g] = sum(1 for s in symbols if qty[s] > 0)

    return {"eq": eq, "inv": inv, "expo": expo, "npos": npos, "dates": dates,
            "trades": trades, "final_cash": cash}


# ======================================================== 리스크 컨트롤(T16 정의)
def risk_control_mult(bars, vol_target=0.60, half=0.5):
    """research/v7-deep-audit T16 'BTC200 하프 + vol60' 정의 그대로.

    신호봉 i(종가 확정 시점) 기준:
      * half factor: BTC 종가(i) > BTC SMA200(i) 이면 1.0, 아니면 0.5  (SMA 미정의 → 0.5)
      * vol factor : 봉 i까지 확정된 일간수익률의 표본표준편차 × √365 → min(1, 0.60/vol).
                     T16 코드의 실행일 k=i+1 기준 `rr = c[k−21:k]/c[k−22:k−1]−1` 은 월 21개 수익률
                     (종료일 i−20 … i)이므로 여기서도 21개(`c[i−20:i+1]/c[i−21:i]−1`)를 쓴다.
                     vol 미정의(i < 24)·0 이하 → 1.0.
      * mult = half factor × vol factor.
    """
    bs = bars["by_symbol"]
    btc = bs["BTC"]
    btc_sma = sma(btc["close"], 200)
    above = {}
    for i, d in enumerate(btc["date"]):
        if not np.isnan(btc_sma[i]):
            above[d] = bool(btc["close"][i] > btc_sma[i])
    out = {}
    for s in SYMBOLS:
        c = bs[s]["close"]
        n = len(c)
        m = np.ones(n)
        for i in range(n):
            hf = 1.0 if above.get(bs[s]["date"][i], False) else half
            vf = 1.0
            if i >= 24:
                rr = c[i - 20:i + 1] / c[i - 21:i] - 1.0
                vol = float(rr.std(ddof=1) * math.sqrt(365.0))
                if vol > 0 and not math.isnan(vol):
                    vf = min(1.0, vol_target / vol)
            m[i] = hf * vf
        out[s] = m
    return out


# ======================================================= 외부 데이터(시차 규칙)
def _iso_ord(s):
    return dt.date.fromisoformat(str(s)[:10]).toordinal()


class ETFFlow:
    """Farside 현물 ETF 일별 순유입 (미국 거래일 라벨). 봉 b에는 u ≤ b−lag 만 사용(lag=2)."""

    def __init__(self, name, data_dir=None):
        data_dir = data_dir or DATA_DIR
        self.dates = []
        self.flow = []
        with open(os.path.join(data_dir, f"etf_flows_{name}.csv"), encoding="utf-8") as f:
            for r in csv.DictReader(f):
                self.dates.append(r["date"][:10])
                self.flow.append(float(r["total_net_flow_musd"]))
        order = np.argsort([_iso_ord(d) for d in self.dates])
        self.dates = [self.dates[i] for i in order]
        self.flow = np.asarray([self.flow[i] for i in order], dtype=float)
        self.ords = np.asarray([_iso_ord(d) for d in self.dates], dtype=np.int64)

    def trailing(self, bar_ords, n_obs, lag=2):
        """최근 n_obs 관측치 합(관측일 u ≤ b−lag). 반환 (값, 가용여부, as-of 날짜)."""
        bar_ords = np.asarray(bar_ords, dtype=np.int64)
        cutoff = bar_ords - lag
        idx = np.searchsorted(self.ords, cutoff, side="right") - 1
        vals = np.full(len(bar_ords), np.nan)
        avail = idx >= (n_obs - 1)
        for k in np.where(avail)[0]:
            i = idx[k]
            vals[k] = self.flow[i - n_obs + 1:i + 1].sum()
        asof = np.full(len(bar_ords), "", dtype=object)
        ok = idx >= 0
        asof[ok] = np.asarray(self.dates, dtype=object)[idx[ok]]
        return vals, avail, asof


class FNG:
    """Alternative.me 공포·탐욕 지수 일별(UTC 00:00 라벨). 봉 b에는 u ≤ b−lag(lag=1)."""

    def __init__(self, data_dir=None):
        data_dir = data_dir or DATA_DIR
        rows = []
        with open(os.path.join(data_dir, "fng_daily.csv"), encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                rows.append((r["date"][:10], float(r["value"])))
        rows.sort(key=lambda x: _iso_ord(x[0]))
        self.dates = [x[0] for x in rows]
        self.vals = np.asarray([x[1] for x in rows], dtype=float)
        self.ords = np.asarray([_iso_ord(d) for d in self.dates], dtype=np.int64)

    def asof(self, bar_ords, lag=1):
        bar_ords = np.asarray(bar_ords, dtype=np.int64)
        cutoff = bar_ords - lag
        idx = np.searchsorted(self.ords, cutoff, side="right") - 1
        val = np.full(len(bar_ords), np.nan)
        ok = idx >= 0
        val[ok] = self.vals[idx[ok]]
        asof = np.full(len(bar_ords), "", dtype=object)
        asof[ok] = np.asarray(self.dates, dtype=object)[idx[ok]]
        return val, ~np.isnan(val), asof


def bar_ords(dates):
    return np.asarray([_iso_ord(d) for d in dates], dtype=np.int64)


def to_symbol_array(bars, union_arr):
    """전역 날짜 배열(G) → 종목별 자기 봉 배열."""
    out = {}
    for s in SYMBOLS:
        b = bars["by_symbol"][s]
        out[s] = union_arr[b["g"]]
    return out


def build_external_gates(bars, etf_n=25, etf_lag=2, fng_lag=1, fng_thr=15.0):
    """전역 날짜 기준 게이트 배열.

    반환 dict:
      etf_pos_g   : ETF n일 누적 순유입 > 0 (가용 구간만; 미가용 구간은 True=통과)
      etf_avail_g : ETF 값 가용 여부
      fng_gt_g    : FNG > 15 (가용 구간만; 미가용 True=통과)
      fng_avail_g : FNG 가용 여부
    """
    dates = bars["dates"]
    ords = bar_ords(dates)
    eth = ETFFlow("eth")
    vals, avail, asof = eth.trailing(ords, etf_n, lag=etf_lag)
    etf_pass = np.where(avail, vals > 0, True)
    fngv, favail, fasof = FNG().asof(ords, lag=fng_lag)
    fng_pass = np.where(favail, fngv > fng_thr, True)
    return {"etf_flow": vals, "etf_avail": avail, "etf_pass": etf_pass, "etf_asof": asof,
            "fng_val": fngv, "fng_avail": favail, "fng_pass": fng_pass, "fng_asof": fasof,
            "ords": ords}


def first_date(mask, dates):
    idx = np.where(mask)[0]
    return dates[int(idx[0])] if len(idx) else None


def safe_json(o):
    if isinstance(o, dict):
        return {str(k): safe_json(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [safe_json(v) for v in o]
    if isinstance(o, (np.bool_,)):
        return bool(o)
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.floating, float)):
        v = float(o)
        if math.isnan(v) or math.isinf(v):
            return None
        return v
    if isinstance(o, np.ndarray):
        return safe_json(o.tolist())
    return o


def save_json(obj, path):
    import json
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(safe_json(obj), f, ensure_ascii=False, indent=1)


# ==================================================== 블록 부트스트랩(공통)
def block_bootstrap_diff(ra, rb, start_idx, end_idx, block=20, B=2000, seed=20261219, days=None):
    """짝지은 이동블록 부트스트랩: rb(기준선) 대비 ra(대안)의 ΔCAGR·ΔSharpe 분포.

    ra, rb: 전역 일별 단순수익률 배열(길이 G, 일별 자산곡선에서 계산; start_idx 이전은 무시).
    반환: ΔCAGR(연율, 365.25 기준 일수 사용)·ΔSharpe의 평균, 95% CI, 양측/단측 p.
    """
    a = np.asarray(ra, dtype=float)[start_idx:end_idx + 1].copy()
    b = np.asarray(rb, dtype=float)[start_idx:end_idx + 1].copy()
    a = np.nan_to_num(a, nan=0.0)
    b = np.nan_to_num(b, nan=0.0)
    n = len(a)
    days_use = float(days) if days is not None else float(n)
    # 일별 로그수익률 사용(합산 가능)
    la = np.log1p(np.clip(a, -0.999999, None))
    lb = np.log1p(np.clip(b, -0.999999, None))
    rng = np.random.default_rng(seed)
    nblocks = int(math.ceil(n / block))
    da_cagr = np.empty(B)
    db_cagr = np.empty(B)
    da_sh = np.empty(B)
    db_sh = np.empty(B)

    def stats_from_log(lr):
        tot = lr.sum()
        cagr = math.exp(tot * YEAR_DAYS / days_use) - 1.0
        r = np.expm1(lr)
        sd = r.std(ddof=1)
        sh = r.mean() / sd * math.sqrt(365.0) if sd > 0 else 0.0
        return cagr, sh

    obs_a_cagr, obs_a_sh = stats_from_log(la)
    obs_b_cagr, obs_b_sh = stats_from_log(lb)
    for k in range(B):
        starts = rng.integers(0, max(1, n - block + 1), size=nblocks)
        idx = np.concatenate([np.arange(s, s + block) for s in starts])[:n]
        sa = la[idx].sum()
        sb = lb[idx].sum()
        da_cagr[k] = math.exp(sa * YEAR_DAYS / days_use) - 1.0
        db_cagr[k] = math.exp(sb * YEAR_DAYS / days_use) - 1.0
        ra_ = np.expm1(la[idx]); rb_ = np.expm1(lb[idx])
        sda = ra_.std(ddof=1); sdb = rb_.std(ddof=1)
        da_sh[k] = (ra_.mean() / sda * math.sqrt(365.0)) if sda > 0 else 0.0
        db_sh[k] = (rb_.mean() / sdb * math.sqrt(365.0)) if sdb > 0 else 0.0
    d_cagr = da_cagr - db_cagr
    d_sh = da_sh - db_sh
    p1_cagr = float((d_cagr <= 0).mean())          # 단측: ΔCAGR ≤ 0 (개선 없음)
    p2_cagr = float(min(1.0, 2.0 * min(p1_cagr, (d_cagr >= 0).mean())))
    p1_sh = float((d_sh <= 0).mean())
    p2_sh = float(min(1.0, 2.0 * min(p1_sh, (d_sh >= 0).mean())))
    return {
        "obs_delta_cagr": float(obs_a_cagr - obs_b_cagr),
        "obs_delta_sharpe": float(obs_a_sh - obs_b_sh),
        "delta_cagr_mean": float(d_cagr.mean()),
        "delta_cagr_ci95": [float(np.percentile(d_cagr, 2.5)), float(np.percentile(d_cagr, 97.5))],
        "delta_sharpe_mean": float(d_sh.mean()),
        "delta_sharpe_ci95": [float(np.percentile(d_sh, 2.5)), float(np.percentile(d_sh, 97.5))],
        "p1_cagr": p1_cagr, "p2_cagr": p2_cagr, "p1_sharpe": p1_sh, "p2_sharpe": p2_sh,
        "block": block, "B": B, "seed": seed, "n_days": n,
    }


def bh_fdr(pvals, alpha=0.05):
    """Benjamini–Hochberg FDR. 반환: (기각 여부 배열, 문턱 k)."""
    p = np.asarray(pvals, dtype=float)
    m = len(p)
    order = np.argsort(p)
    thresh = alpha * (np.arange(1, m + 1)) / m
    passed = p[order] <= thresh
    kmax = np.where(passed)[0].max() + 1 if passed.any() else 0
    rej = np.zeros(m, dtype=bool)
    if kmax > 0:
        rej[order[:kmax]] = True
    return rej, int(kmax)
