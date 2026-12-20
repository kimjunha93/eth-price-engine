#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Dgate / Hybrid(V10-audit) 독립 정량 감사 엔진 (Pickle, 2026-12-20).

ChatGPT `research/v10-audit/check.py` 를 import 하지 않고, README/FREEZE 문서에 적힌
규칙만 보고 독립적으로 다시 구현한 백테스트 엔진 + 평가지표 모음.

- 입력 데이터 3개의 Git blob 해시를 직접 확인한다.
- 공통 구간: 2022-10-01 ~ 2026-12-18 (빗썸 KRW 일봉 10종목)
- 신호: 봉 b 종가 > SMA20 AND Wilder RSI14 > 50 → 봉 b+1 시가 체결
- 비용: 편도 9bp (수수료 4bp × 슬리피지 5bp, 곱셈), 스트레스 15/25/50bp
- 모델 11종: V7(Book A), Equal, D(V8-D), FZ(FZ2027-1), T9, T10, Regime, Band,
  Breadth, Dgate, Hybrid
- 두 가지 시작 모드:
  1) 'chatgpt'  : check.py 와 같은 재현 모드 (V7·FZ 만 2013-12-27 상장 이력부터 돌려 공통
                  구간만 자름, 나머지는 2022-10-01 현금 시작)
  2) 'flat'     : 감사용 동일 조건 모드 (11종 모두 2022-10-01 현금 1.0 으로 동일 시작)
"""
from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

SYMBOLS = ["BTC", "ETH", "XRP", "SOL", "DOGE", "ADA", "AVAX", "LINK", "TRX", "BCH"]
NCOIN = len(SYMBOLS)
START = "2022-10-01"
END = "2026-12-18"
YEAR_DAYS = 365.25

# Git blob sha1 (ChatGPT README / check.py 가 검증하는 값)
BLOBS = {
    "v7-deep-audit/data/bithumb_daily": "25c3689888d6b92d495c45bba762368061ce7353",
    "final-synthesis/data/etf_flows_eth": "1c895fcdda9800b9f2f4defcb659688fd42c7e82",
    "final-synthesis/data/fng_daily": "39087355df72c47bd1e32798b35bbcb5253cff29",
}

MODELS = ["V7", "Equal", "D", "FZ", "T9", "T10", "Regime", "Band", "Breadth", "Dgate", "Hybrid"]


# ------------------------------------------------------------------ data
def _blob_sha1(path: Path) -> str:
    b = path.read_bytes()
    return hashlib.sha1(b"blob " + str(len(b)).encode() + b"\0" + b).hexdigest()


def repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def load_data(root: Path | None = None):
    root = Path(root) if root else repo_root()
    base = root / "research"
    sha_report = {}
    for rel, want in BLOBS.items():
        p = base / (rel + ".csv")
        got = _blob_sha1(p)
        sha_report[rel] = {"expected": want, "actual": got, "ok": got == want}

    raw = pd.read_csv(base / "v7-deep-audit/data/bithumb_daily.csv", parse_dates=["date"])
    dates = pd.DatetimeIndex(sorted(raw["date"].unique()))
    op = raw.pivot(index="date", columns="coin", values="open").reindex(index=dates, columns=SYMBOLS)
    cl = raw.pivot(index="date", columns="coin", values="close").reindex(index=dates, columns=SYMBOLS)
    # 공통 구간 무결성: 결측 없음, 달력일 연속
    i0 = dates.get_loc(pd.Timestamp(START))
    assert (dates[i0:].to_series().diff().dropna() == pd.Timedelta(days=1)).all(), "공통 구간 날짜 단절"
    assert not cl.iloc[i0:].isna().any().any(), "공통 구간 종가 결측"
    assert not op.iloc[i0:].isna().any().any(), "공통 구간 시가 결측"

    etf = pd.read_csv(base / "final-synthesis/data/etf_flows_eth.csv", parse_dates=["date"])
    fng = pd.read_csv(base / "final-synthesis/data/fng_daily.csv", parse_dates=["date"])

    d = {
        "dates": dates,
        "open": op.to_numpy(float),
        "close": cl.to_numpy(float),
        "open_f": op.ffill().fillna(1.0).to_numpy(float),
        "close_f": cl.ffill().fillna(1.0).to_numpy(float),
        "open_df": op,
        "close_df": cl,
        "start_i": i0,
        "end_i": len(dates) - 1,
        "etf": etf,
        "fng": fng,
        "sha": sha_report,
    }
    return d


# ------------------------------------------------------------ indicators
def sma(x: np.ndarray, n: int) -> np.ndarray:
    out = np.full(len(x), np.nan)
    for i in range(n - 1, len(x)):
        out[i] = x[i - n + 1 : i + 1].mean()
    return out


def wilder_rsi(x: np.ndarray, n: int = 14) -> np.ndarray:
    """V7 정의: 첫 14변화 단순평균 시드 → Wilder 평활. 미정의 구간 NaN."""
    out = np.full(len(x), np.nan)
    if len(x) <= n:
        return out
    d = np.diff(x)
    gain = np.where(d > 0, d, 0.0)
    loss = np.where(d < 0, -d, 0.0)
    ag = gain[:n].mean()
    al = loss[:n].mean()
    out[n] = 100.0 if al == 0 else 100.0 - 100.0 / (1.0 + ag / al)
    for i in range(n + 1, len(x)):
        ag = (ag * (n - 1) + gain[i - 1]) / n
        al = (al * (n - 1) + loss[i - 1]) / n
        out[i] = 100.0 if al == 0 else 100.0 - 100.0 / (1.0 + ag / al)
    return out


def build_features(d) -> dict:
    dates, cl = d["dates"], d["close"]
    G = len(dates)
    sig = np.zeros((G, NCOIN), dtype=bool)
    for k in range(NCOIN):
        col = cl[:, k]
        valid = np.where(~np.isnan(col))[0]
        a0 = valid[0]  # 상장 첫 봉
        s20v = sma(col[a0:], 20)
        r14v = wilder_rsi(col[a0:], 14)
        s20 = np.full(G, np.nan)
        r14 = np.full(G, np.nan)
        s20[a0:] = s20v
        r14[a0:] = r14v
        with np.errstate(invalid="ignore"):
            sig[:, k] = (col > s20) & (r14 > 50.0)
        sig[np.isnan(s20) | np.isnan(r14), k] = False

    # V8-D: 최근 20개 로그수익률 하방 RMS × √365, 최소 0.15, 역수 정규화(10종목 전체)
    lr = np.log(cl).copy()
    lr[1:] = np.diff(np.log(cl), axis=0)
    lr[0] = np.nan
    down = np.maximum(-lr, 0.0) - 0.0  # 회계: clip(upper=0) of log return → -min(lr,0) == max(-lr,0)
    sq = (np.where(lr < 0, lr, 0.0)) ** 2
    risk = np.full((G, NCOIN), np.nan)
    for k in range(NCOIN):
        for i in range(19, G):
            w = sq[i - 19 : i + 1, k]
            if np.isnan(w).any():
                continue
            risk[i, k] = max(0.15, math.sqrt(w.mean() * 365.0))
    inv = 1.0 / risk
    with np.errstate(invalid="ignore", divide="ignore"):
        W = inv / inv.sum(axis=1, keepdims=True)
    W = np.nan_to_num(W, nan=0.0)

    btc = cl[:, 0]
    sma200 = sma(btc, 200)
    sma50 = sma(btc, 50)
    with np.errstate(invalid="ignore"):
        above = btc >= sma200          # check.py: >= (NaN → False)
        bull = above & (btc > sma50)
    above = np.asarray(above, dtype=bool)
    bull = np.asarray(bull, dtype=bool)

    # 게이트: 관측일 u ≤ b - lag (달력일), 마지막 25관측치 합 / FNG 마지막 관측치
    etf = d["etf"]
    e_obs = etf["date"].to_numpy(dtype="datetime64[D]")
    e_val = etf["total_net_flow_musd"].to_numpy(float)
    e_roll = pd.Series(e_val).rolling(25).sum().to_numpy()
    f = d["fng"]
    f_obs = f["date"].to_numpy(dtype="datetime64[D]")
    f_val = f["value"].to_numpy(float)
    day = dates.to_numpy(dtype="datetime64[D]")

    def asof(obs_days, vals, lag):
        cut = day - np.timedelta64(lag, "D")
        idx = np.searchsorted(obs_days, cut, side="right") - 1
        out = np.full(len(day), np.nan)
        ok = idx >= 0
        out[ok] = vals[idx[ok]]
        return out

    etf_val_g = asof(e_obs, e_roll, 2)     # lag 2일 기준값 (NaN → 필터 비활성=통과)
    fng_val_g = asof(f_obs, f_val, 1)      # lag 1일 기준값
    etf_pass = ~(etf_val_g <= 0.0)         # NaN<=0 은 False → 통과
    fng_pass = ~(fng_val_g <= 15.0)
    etf_avail = ~np.isnan(etf_val_g)
    fng_avail = ~np.isnan(fng_val_g)

    return {
        "sig": sig,
        "W": W,
        "risk": risk,
        "above": above,
        "bull": bull,
        "etf_val": etf_val_g,
        "etf_pass": etf_pass,
        "etf_avail": etf_avail,
        "fng_val": fng_val_g,
        "fng_pass": fng_pass,
        "fng_avail": fng_avail,
        "sma20_btc": sma200,  # 보조
        "btc_sma200": sma200,
        "btc_sma50": sma50,
    }


# ------------------------------------------------------------ simulator
@dataclass
class SimResult:
    model: str
    dates: pd.DatetimeIndex
    equity: np.ndarray
    cash: np.ndarray
    invested: np.ndarray
    exposure: np.ndarray
    contrib: np.ndarray            # (N, 10) 일별 종목 기여도 (전일 총자산 대비)
    pos_val: np.ndarray            # (N, 10) 종가 기준 종목별 보유 평가액
    turnover: np.ndarray           # 일별 거래대금(체결 전 가치 합) / 전일 총자산
    npos: np.ndarray
    orders: pd.DataFrame
    trades: pd.DataFrame
    daily_target_sum: np.ndarray | None = None
    cash_cap_binding_days: int = 0
    min_cash: float = 0.0
    base_eq: float = 1.0


def _cost_mults(bp: float):
    fee = 0.0004
    slip = (bp - 4.0) / 1e4
    return (1.0 + fee) * (1.0 + slip), (1.0 - fee) * (1.0 - slip)


def simulate(
    d,
    f,
    model: str,
    start_i: int | None = None,
    *,
    bp: float = 9.0,
    delay: int = 0,
    etf_lag: int = 2,
    etf_n: int = 25,
    fng_lag: int = 1,
    fng_thr: float = 15.0,
    cap: float = 1.5,
    gate_etf: bool | None = None,
    gate_fng: bool | None = None,
    etf_pass_arr: np.ndarray | None = None,
    fng_pass_arr: np.ndarray | None = None,
) -> SimResult:
    """모델 1종 시뮬레이션.

    start_i=None 이면 재현 모드: V7·FZ 는 인덱스 1에서, 나머지는 공통구간 시작(2022-10-01)에서.
    start_i 를 주면 그 인덱스(예: 공통구간 시작)에서 모두 현금 1.0 으로 시작.
    """
    dates = d["dates"]
    op, cl = d["open_f"], d["close_f"]
    G = len(dates)
    i0 = d["start_i"] if start_i is None else int(start_i)
    slot = model in ("V7", "FZ")
    if start_i is None:
        first = 1 if slot else i0
    else:
        first = i0

    # 모델별 필터 사용 여부
    uses_gate = model in ("FZ", "Dgate", "Hybrid")
    if uses_gate:
        use_etf = True if gate_etf is None else gate_etf
        use_fng = True if gate_fng is None else gate_fng
    else:
        use_etf = bool(gate_etf)
        use_fng = bool(gate_fng)

    # ETF/FNG 기준값(다른 lag·창·문턱은 이 함수 안에서 다시 계산)
    if (use_etf or use_fng) and (etf_lag != 2 or etf_n != 25):
        etf = d["etf"]
        e_obs = etf["date"].to_numpy(dtype="datetime64[D]")
        ev = pd.Series(etf["total_net_flow_musd"].to_numpy(float)).rolling(etf_n).sum().to_numpy()
        cut = dates.to_numpy(dtype="datetime64[D]") - np.timedelta64(etf_lag, "D")
        idx = np.searchsorted(e_obs, cut, side="right") - 1
        etf_g = np.full(G, np.nan)
        ok = idx >= 0
        etf_g[ok] = ev[idx[ok]]
        etf_pass = ~(etf_g <= 0.0)
    else:
        etf_pass = f["etf_pass"]
    if (use_etf or use_fng) and (fng_lag != 1 or fng_thr != 15.0):
        fg = d["fng"]
        fo = fg["date"].to_numpy(dtype="datetime64[D]")
        fv = fg["value"].to_numpy(float)
        cut = dates.to_numpy(dtype="datetime64[D]") - np.timedelta64(fng_lag, "D")
        idx = np.searchsorted(fo, cut, side="right") - 1
        fv_g = np.full(G, np.nan)
        ok = idx >= 0
        fv_g[ok] = fv[idx[ok]]
        fng_pass = ~(fv_g <= fng_thr)
    else:
        fng_pass = f["fng_pass"]
    if etf_pass_arr is not None:
        etf_pass = etf_pass_arr
    if fng_pass_arr is not None:
        fng_pass = fng_pass_arr

    B, L = _cost_mults(bp)
    S = f["sig"]
    Wg = f["W"]
    A = f["above"]
    H = f["bull"]

    cash = 1.0
    qty = np.zeros(NCOIN)
    eq_hist = np.ones(G)
    cash_hist = np.ones(G)
    inv_hist = np.zeros(G)
    exp_hist = np.zeros(G)
    contrib_hist = np.zeros((G, NCOIN))
    pos_hist = np.zeros((G, NCOIN))
    turn_hist = np.zeros(G)
    npos_hist = np.zeros(G, dtype=int)
    tsum_hist = np.zeros(G)

    order_rows = []
    trade_rows = []
    open_ep = [None] * NCOIN  # slot 모델용 미결제 진입 기록

    min_cash = cash
    cap_bind_days = 0
    prev_eq = 1.0
    base_eq = 1.0

    for i in range(first, G):
        j = i - 1 - delay
        if j < 0:
            # 아직 거래 불가(재현 모드의 지연 테스트 초반)
            if i >= i0:
                eq_hist[i] = prev_eq
            continue

        if i == i0:
            base_eq = prev_eq
        opi = op[i]
        cli = cl[i]
        held = qty * opi
        v = cash + held.sum()

        s = S[j].copy()
        if use_etf or use_fng:
            g = np.ones(NCOIN, dtype=bool)
            if use_etf:
                g &= etf_pass[j]
            if use_fng:
                fentry = (qty > 0) | fng_pass[j]  # FNG는 신규 진입만
                g &= fentry
            s &= g

        if slot:
            sold_val = np.where(~s, held, 0.0)
            sell_proceeds = sold_val.sum() * L
            eq_after = v - sold_val.sum() * (1.0 - L)
            budget = 0.10 * eq_after
            cand = s & (qty == 0)
            want_cash = np.where(cand, budget, 0.0)  # 현금 지출(비용 포함)
            cash_avail = cash + sell_proceeds
            # 목록 순서로 배정
            spend = np.zeros(NCOIN)
            rem = cash_avail
            for k in range(NCOIN):
                a = min(want_cash[k], rem)
                spend[k] = a
                rem -= a
            buy_val = spend / B  # 코인 평가액
            buy_cost = spend
            sell_val = sold_val
            # 체결 반영
            cash = cash + sell_proceeds - buy_cost.sum()
            qty_new = (held - sell_val + buy_val) / opi
            # round-trip 기록
            for k in range(NCOIN):
                if sell_val[k] > 0 and open_ep[k] is not None:
                    ep = open_ep[k]
                    # 비례 부분 청산(슬롯 모델은 전량 청산이 원칙)
                    cost_tot = ep["cost"]
                    if abs(sell_val[k] - held[k]) <= 1e-9 * max(1.0, v):
                        proceeds = sell_val[k] * L
                        trade_rows.append(
                            dict(
                                model=model,
                                coin=SYMBOLS[k],
                                entry_date=ep["date"],
                                exit_date=dates[i].strftime("%Y-%m-%d"),
                                entry_signal_date=ep["sig_date"],
                                cost=cost_tot,
                                proceeds=proceeds,
                                ret=proceeds / cost_tot - 1.0,
                                days=(dates[i] - ep["date"]).days,
                            )
                        )
                        open_ep[k] = None
                if buy_cost[k] > 0:
                    open_ep[k] = dict(
                        date=dates[i],
                        sig_date=dates[j],
                        cost=buy_cost[k],
                    )
            if np.any(sell_val > 0):
                for k in np.where(sell_val > 0)[0]:
                    order_rows.append((dates[i].strftime("%Y-%m-%d"), SYMBOLS[k], 0.0, sell_val[k]))
            if np.any(buy_cost > 0):
                for k in np.where(buy_cost > 0)[0]:
                    order_rows.append((dates[i].strftime("%Y-%m-%d"), SYMBOLS[k], buy_cost[k], 0.0))
        else:
            if model == "Equal":
                t = s * 0.10
            else:
                t = Wg[j] * s * (0.5 if not A[j] else 1.0)
            if model in ("T10", "Hybrid", "Regime") and not H[j]:
                t = t * 0.75
            if model in ("T9", "T10", "Hybrid") and (model == "T9" or H[j]):
                with np.errstate(invalid="ignore", divide="ignore"):
                    cur = held / v if v > 0 else np.zeros(NCOIN)
                t = np.maximum(t, np.minimum(t * cap, cur))
            if model == "Band" or model == "T9" or (model in ("T10", "Hybrid") and H[j]):
                cur = held / v if v > 0 else np.zeros(NCOIN)
                t = np.where(s & (np.abs(t - cur) < 0.01), cur, t)
            if model == "Breadth" and S[j].sum() < 5:
                t = t * 0.5
            tsum_hist[i] = t.sum()
            sell_val = np.maximum(held - v * t, 0.0)
            buy_val = np.maximum(v * t - held, 0.0)
            cash = cash + sell_val.sum() * L
            # 현금 한도(목록 순서) — 비용 포함 현금 지출 = buy_val*B
            cum_before = np.cumsum(buy_val * B) - buy_val * B
            max_spend = np.maximum(0.0, cash - cum_before)
            buy_cost = np.minimum(buy_val * B, max_spend)
            if np.any(buy_cost < buy_val * B - 1e-12):
                cap_bind_days += 1
            buy_val = buy_cost / B
            cash = cash - buy_cost.sum()
            qty_new = (held - sell_val + buy_val) / opi
            nz_s = np.abs(sell_val) > 1e-12
            nz_b = np.abs(buy_cost) > 1e-12
            for k in np.where(nz_s)[0]:
                order_rows.append((dates[i].strftime("%Y-%m-%d"), SYMBOLS[k], 0.0, float(sell_val[k])))
            for k in np.where(nz_b)[0]:
                order_rows.append((dates[i].strftime("%Y-%m-%d"), SYMBOLS[k], float(buy_cost[k]), 0.0))

        min_cash = min(min_cash, cash)
        assert cash >= -1e-9, f"{model} cash negative {cash} at {dates[i]}"
        # 종목별 일별 기여도: (신규 종가가치 − 전일 종가가치 + 매도순수익 − 매수지출) / 전일 총자산
        end_val = qty_new * cli
        prev_val = qty * cl[i - 1]
        contrib = (end_val - prev_val + sell_val * L - buy_cost) / prev_eq
        new_eq = cash + end_val.sum()
        if i >= i0:
            eq_hist[i] = new_eq
            cash_hist[i] = cash
            inv_hist[i] = end_val.sum()
            exp_hist[i] = end_val.sum() / new_eq if new_eq > 0 else 0.0
            contrib_hist[i] = contrib
            pos_hist[i] = end_val
            turn_hist[i] = (sell_val.sum() + buy_val.sum()) / prev_eq
            npos_hist[i] = int((qty_new > 0).sum())
        qty = qty_new
        prev_eq = new_eq

    idx = dates[i0:]
    res = SimResult(
        model=model,
        dates=idx,
        equity=eq_hist[i0:],
        cash=cash_hist[i0:],
        invested=inv_hist[i0:],
        exposure=exp_hist[i0:],
        contrib=contrib_hist[i0:],
        pos_val=pos_hist[i0:],
        turnover=turn_hist[i0:],
        npos=npos_hist[i0:],
        orders=pd.DataFrame(order_rows, columns=["date", "coin", "buy_cost", "sell_value"]),
        trades=pd.DataFrame(
            trade_rows,
            columns=["model", "coin", "entry_date", "exit_date", "entry_signal_date", "cost", "proceeds", "ret", "days"],
        ),
        daily_target_sum=tsum_hist[i0:],
        cash_cap_binding_days=cap_bind_days,
        min_cash=min_cash,
        base_eq=base_eq,
    )
    return res


# ------------------------------------------------------------ metrics
def daily_returns(res: SimResult) -> np.ndarray:
    """공통 구간 첫날은 기초 1.0 대비, 이후 전일 종가 대비 일별 단순수익률."""
    eq = res.equity
    r = np.zeros(len(eq))
    r[0] = eq[0] / res.base_eq - 1.0
    r[1:] = eq[1:] / eq[:-1] - 1.0
    return r


def drawdown_stats(r: np.ndarray) -> dict:
    x = np.concatenate(([1.0], np.cumprod(1.0 + r)))
    peak = np.maximum.accumulate(x)
    dd = x / peak - 1.0
    mdd = float(dd.min())
    # ChatGPT check.py 와 동일한 '신고점 아래 체류 최장 연속 일수'
    u = np.arange(len(x))
    below = (u - np.maximum.accumulate(np.where(dd >= 0, u, 0))).max()
    # 표준 정의: 고점 → 회복(신고점)까지 걸린 최장 일수(미회복이면 끝까지)
    peak_i = 0
    best_rec = 0
    best_span = None
    cur_peak = 0
    for i in range(1, len(x)):
        if x[i] >= x[cur_peak]:
            if i - cur_peak > best_rec:
                best_rec = i - cur_peak
                best_span = (int(cur_peak), int(i))
            cur_peak = i
    ongoing = (len(x) - 1 - cur_peak) if x[-1] < x[cur_peak] else 0
    # 최대 낙폭 발생 구간(고점일, 저점일, 회복일)
    trough = int(np.argmin(dd))
    pk = int(np.argmax(x[: trough + 1]))
    rec_i = None
    for i in range(trough, len(x)):
        if x[i] >= x[pk]:
            rec_i = i
            break
    return dict(
        mdd=mdd,
        underwater_days=int(below),
        longest_recovery_days=int(best_rec),
        ongoing_days=int(ongoing),
        trough_idx=trough,
        peak_idx=pk,
        recover_idx=rec_i,
    )


def perf_stats(r: np.ndarray, dates: pd.DatetimeIndex) -> dict:
    x = np.cumprod(1.0 + r)
    total = float(x[-1] - 1.0)
    n = len(r)
    cagr = float(x[-1] ** (YEAR_DAYS / n) - 1.0) if x[-1] > 0 else -1.0
    sd = float(np.std(r, ddof=1))
    sharpe = float(np.mean(r) / sd * math.sqrt(365.0)) if sd > 0 else float("nan")
    dsd = float(math.sqrt(np.mean(np.minimum(r, 0.0) ** 2)))
    sortino = float(np.mean(r) / dsd * math.sqrt(365.0)) if dsd > 0 else float("nan")
    dd = drawdown_stats(r)
    calmar = float(cagr / abs(dd["mdd"])) if dd["mdd"] < 0 else float("nan")
    return dict(
        days=n,
        total_return_pct=total * 100,
        cagr_pct=cagr * 100,
        mdd_pct=dd["mdd"] * 100,
        sharpe=sharpe,
        sortino=sortino,
        calmar=calmar,
        underwater_days=dd["underwater_days"],
        longest_recovery_days=dd["longest_recovery_days"],
        ongoing_days=dd["ongoing_days"],
        peak_date=dates[dd["peak_idx"]].strftime("%Y-%m-%d") if dd["peak_idx"] < n else None,
        trough_date=dates[dd["trough_idx"]].strftime("%Y-%m-%d") if dd["trough_idx"] < n else None,
        recover_date=dates[dd["recover_idx"]].strftime("%Y-%m-%d") if dd["recover_idx"] is not None and dd["recover_idx"] < n else None,
    )


def yearly_returns(r: np.ndarray, dates: pd.DatetimeIndex) -> dict:
    s = pd.Series(r, index=dates)
    out = {}
    for y in [2022, 2023, 2024, 2025, 2026]:
        v = s.loc[str(y)]
        if len(v):
            out[str(y)] = float((np.prod(1.0 + v.to_numpy()) - 1.0) * 100)
    return out


def slice_perf(r: np.ndarray, dates: pd.DatetimeIndex, start: str, end: str | None = None) -> dict:
    m = (dates >= pd.Timestamp(start))
    if end:
        m &= dates <= pd.Timestamp(end)
    rr = r[m]
    dd = dates[m]
    if len(rr) == 0:
        return {}
    p = perf_stats(rr, dd)
    # 슬라이스는 시작 직전을 1.0으로 리베이스
    return p
