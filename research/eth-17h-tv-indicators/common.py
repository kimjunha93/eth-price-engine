"""ETH 17:00 KST 일봉 + 트레이딩뷰 지표 라이브러리 + 벡터화 백테스트 엔진.

데이터/규칙은 research/v7-close-hour-study/core.py 와 동일:
  - Binance 현물 1h 봉(UTC) -> KST 17시 마감 일봉 재구성 (24시간 완전일, 24개 시간대 공통 날짜)
  - 완전일 3,357일 (2017-08-19 ~ 2026-12-23), 워밍업 20일 제외 평가 3,337일 (9.28년)
  - 신호: T일 종가 -> T+1일 시가 체결, 편도 비용 9bp, 롱온리/현금 관망, 당일 재진입 금지
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
V7DIR = ROOT / "research" / "v7-close-hour-study"
sys.path.insert(0, str(V7DIR))
import core as v7core  # noqa: E402

COST = 0.0009
HOUR = 17
START = 20
EPS = 1e-12


# ----------------------------------------------------------------------------- data
def build_daily():
    h = v7core.load_hourly("ETHUSDT")
    days = v7core.common_days(h, range(24))  # 3,357일, V7(E1) 17시 기준선과 동일한 날짜 집합
    d = v7core.build_daily(h, HOUR).reindex(days)
    assert d["open"].notna().all()
    d = d.copy()
    d.insert(0, "tidx", np.arange(len(d)))
    return d


# ----------------------------------------------------------------------- indicators
def sma(x, n):
    x = np.asarray(x, float)
    out = np.full(len(x), np.nan)
    valid = np.flatnonzero(~np.isnan(x))
    if len(valid) == 0:
        return out
    i0 = int(valid[0])
    if i0 + n > len(x):
        return out
    c = np.cumsum(np.insert(x[i0:], 0, 0.0))
    out[i0 + n - 1:] = (c[n:] - c[:-n]) / n
    return out


def ema(x, n):
    """TradingView ta.ema: 첫 유효값은 직전 n개의 SMA, 이후 alpha=2/(n+1) 재귀. 선행 NaN 허용."""
    x = np.asarray(x, float)
    out = np.full(len(x), np.nan)
    valid = np.flatnonzero(~np.isnan(x))
    if len(valid) == 0:
        return out
    i0 = int(valid[0])
    if i0 + n > len(x):
        return out
    alpha = 2.0 / (n + 1.0)
    out[i0 + n - 1] = np.mean(x[i0:i0 + n])
    for i in range(i0 + n, len(x)):
        out[i] = alpha * x[i] + (1 - alpha) * out[i - 1]
    return out


def rma(x, n):
    """Wilder RMA (TradingView ta.rma) — SMA 시드 후 재귀. 선행 NaN 허용."""
    x = np.asarray(x, float)
    out = np.full(len(x), np.nan)
    valid = np.flatnonzero(~np.isnan(x))
    if len(valid) == 0:
        return out
    i0 = int(valid[0])
    if i0 + n > len(x):
        return out
    out[i0 + n - 1] = np.mean(x[i0:i0 + n])
    for i in range(i0 + n, len(x)):
        out[i] = (out[i - 1] * (n - 1) + x[i]) / n
    return out


def rolling_max(x, n):
    return pd.Series(x).rolling(n, min_periods=n).max().to_numpy()


def rolling_min(x, n):
    return pd.Series(x).rolling(n, min_periods=n).min().to_numpy()


def rolling_sum(x, n):
    return pd.Series(x).rolling(n, min_periods=n).sum().to_numpy()


def rolling_std(x, n):
    return pd.Series(x).rolling(n, min_periods=n).std(ddof=0).to_numpy()


def shift(x, k):
    x = np.asarray(x, float)
    out = np.full(len(x), np.nan)
    if k > 0:
        out[k:] = x[:-k]
    elif k < 0:
        out[:k] = x[-k:]
    else:
        out[:] = x
    return out


def true_range(h, l, c):
    pc = np.concatenate([[np.nan], c[:-1]])
    return np.nanmax(np.vstack([h - l, np.abs(h - pc), np.abs(l - pc)]), axis=0)


def cross_up(a, b):
    a = np.asarray(a, float)
    b = np.asarray(b, float)
    if b.ndim == 0:
        b = np.full(len(a), float(b))
    out = np.zeros(len(a), bool)
    out[1:] = (a[1:] > b[1:]) & (a[:-1] <= b[:-1])
    return out & ~np.isnan(a) & ~np.isnan(b)


def cross_down(a, b):
    a = np.asarray(a, float)
    b = np.asarray(b, float)
    if b.ndim == 0:
        b = np.full(len(a), float(b))
    out = np.zeros(len(a), bool)
    out[1:] = (a[1:] < b[1:]) & (a[:-1] >= b[:-1])
    return out & ~np.isnan(a) & ~np.isnan(b)


# -- momentum / trend
def rsi(x, n=14):
    return v7core.rsi_wilder(np.asarray(x, float), n)


def kama(c, n=10, fast=2, slow=30):
    c = np.asarray(c, float)
    L = len(c)
    out = np.full(L, np.nan)
    if L <= n:
        return out
    change = np.full(L, np.nan)
    vol = rolling_sum(np.abs(np.diff(c, prepend=c[0])), n)
    change[n:] = np.abs(c[n:] - c[:-n])
    fastsc = 2.0 / (fast + 1.0)
    slowsc = 2.0 / (slow + 1.0)
    er = np.where(vol > 0, change / vol, 0.0)
    sc = (er * (fastsc - slowsc) + slowsc) ** 2
    out[n - 1] = np.mean(c[:n])
    for i in range(n, L):
        out[i] = out[i - 1] + sc[i] * (c[i] - out[i - 1])
    return out


def stoch(h, l, c, n=14, smooth=3, d=3):
    hh = rolling_max(h, n)
    ll = rolling_min(l, n)
    raw = 100.0 * (c - ll) / np.where(hh - ll > 0, hh - ll, np.nan)
    k = sma(raw, smooth)
    dd = sma(k, d)
    return k, dd


def cci(h, l, c, n=20):
    tp = (h + l + c) / 3.0
    m = sma(tp, n)
    md = pd.Series(tp).rolling(n, min_periods=n).apply(lambda a: np.mean(np.abs(a - a.mean())), raw=True).to_numpy()
    return (tp - m) / (0.015 * md)


def williams_r(h, l, c, n=14):
    hh = rolling_max(h, n)
    ll = rolling_min(l, n)
    return -100.0 * (hh - c) / np.where(hh - ll > 0, hh - ll, np.nan)


def roc(c, n=10):
    c = np.asarray(c, float)
    out = np.full(len(c), np.nan)
    out[n:] = 100.0 * (c[n:] / c[:-n] - 1.0)
    return out


def macd(c, fast=12, slow=26, sig=9):
    m = ema(c, fast) - ema(c, slow)
    s = ema(m, sig)  # ema() 는 NaN 구간을 건너뛰고 첫 유효 9개 평균으로 시드
    return m, s, m - s


def adx(h, l, c, n=14):
    up = np.concatenate([[np.nan], h[1:] - h[:-1]])
    dn = np.concatenate([[np.nan], l[:-1] - l[1:]])
    pdm = np.where((up > dn) & (up > 0), up, 0.0)
    mdm = np.where((dn > up) & (dn > 0), dn, 0.0)
    tr = true_range(h, l, c)
    atr = rma(tr, n)
    sp = rma(pdm, n)
    sm = rma(mdm, n)
    pdi = 100.0 * sp / atr
    mdi = 100.0 * sm / atr
    dx = 100.0 * np.abs(pdi - mdi) / np.where(pdi + mdi > 0, pdi + mdi, np.nan)
    out = np.full(len(c), np.nan)
    valid = np.flatnonzero(~np.isnan(dx))
    if len(valid) > n:
        s0 = valid[0]
        out[s0 + n - 1] = np.nanmean(dx[s0:s0 + n])
        for i in range(s0 + n, len(c)):
            out[i] = (out[i - 1] * (n - 1) + dx[i]) / n
    return out, pdi, mdi


def mfi(h, l, c, v, n=14):
    tp = (h + l + c) / 3.0
    mf = tp * v
    dtp = np.concatenate([[np.nan], np.diff(tp)])
    pos = np.where(dtp > 0, mf, 0.0)
    neg = np.where(dtp < 0, mf, 0.0)
    ps = rolling_sum(pos, n)
    ns = rolling_sum(neg, n)
    return 100.0 * ps / np.where(ps + ns > 0, ps + ns, np.nan)


def cmf(h, l, c, v, n=20):
    mfm = np.where(h - l > 0, ((c - l) - (h - c)) / np.where(h - l > 0, h - l, np.nan), 0.0)
    mfv = mfm * v
    return rolling_sum(mfv, n) / rolling_sum(v, n)


def obv(c, v):
    sgn = np.sign(np.concatenate([[0.0], np.diff(c)]))
    return np.cumsum(sgn * v)


def vwma(c, v, n=20):
    return rolling_sum(c * v, n) / rolling_sum(v, n)


def vwap(h, l, c, v, n=20):
    tp = (h + l + c) / 3.0
    return rolling_sum(tp * v, n) / rolling_sum(v, n)


def bollinger(c, n=20, k=2.0):
    m = sma(c, n)
    s = rolling_std(c, n)
    return m, m + k * s, m - k * s


def donchian(h, l, n):
    return rolling_max(h, n), rolling_min(l, n)


def keltner(c, h, l, n=20, atr_n=10, mult=2.0):
    mid = ema(c, n)
    a = rma(true_range(h, l, c), atr_n)
    return mid, mid + mult * a, mid - mult * a


def heikin_ashi(o, h, l, c):
    hc = (o + h + l + c) / 4.0
    ho = np.empty(len(c))
    ho[0] = (o[0] + c[0]) / 2.0
    for i in range(1, len(c)):
        ho[i] = (ho[i - 1] + hc[i - 1]) / 2.0
    return ho, hc


def supertrend(h, l, c, period=10, mult=3.0):
    hl2 = (h + l) / 2.0
    atr = rma(true_range(h, l, c), period)
    L = len(c)
    direction = np.zeros(L, int)  # +1 = uptrend(price above band), -1 = downtrend
    st = np.full(L, np.nan)
    fu = np.full(L, np.nan)
    fl = np.full(L, np.nan)
    bu = hl2 + mult * atr
    bl = hl2 - mult * atr
    start = int(np.flatnonzero(~np.isnan(atr))[0]) if np.any(~np.isnan(atr)) else L
    for i in range(start, L):
        prev_fu = fu[i - 1] if i > start else bu[i]
        prev_fl = fl[i - 1] if i > start else bl[i]
        prev_c = c[i - 1] if i > start else np.nan
        fu[i] = bu[i] if (bu[i] < prev_fu or prev_c > prev_fu or i == start) else prev_fu
        fl[i] = bl[i] if (bl[i] > prev_fl or prev_c < prev_fl or i == start) else prev_fl
        if i == start:
            direction[i] = 1 if c[i] > fu[i] else -1
        else:
            if direction[i - 1] == 1:
                direction[i] = 1 if c[i] >= fl[i] else -1
            else:
                direction[i] = -1 if c[i] <= fu[i] else 1
        st[i] = fl[i] if direction[i] == 1 else fu[i]
    return st, direction


def psar(h, l, c, step=0.02, max_step=0.2):
    L = len(c)
    sar = np.full(L, np.nan)
    trend = np.zeros(L, int)  # +1 up, -1 down
    if L < 2:
        return sar, trend
    up = c[1] >= c[0]
    af = step
    ep = h[0] if up else l[0]
    sar[0] = l[0] if up else h[0]
    trend[0] = 1 if up else -1
    for i in range(1, L):
        prev = sar[i - 1]
        if trend[i - 1] == 1:
            cur = prev + af * (ep - prev)
            cur = min(cur, l[i - 1], l[i - 2] if i >= 2 else l[i - 1])
            if l[i] < cur:
                trend[i] = -1
                cur = ep
                ep = l[i]
                af = step
            else:
                trend[i] = 1
                if h[i] > ep:
                    ep = h[i]
                    af = min(af + step, max_step)
        else:
            cur = prev + af * (ep - prev)
            cur = max(cur, h[i - 1], h[i - 2] if i >= 2 else h[i - 1])
            if h[i] > cur:
                trend[i] = 1
                cur = ep
                ep = h[i]
                af = step
            else:
                trend[i] = -1
                if l[i] < ep:
                    ep = l[i]
                    af = min(af + step, max_step)
        sar[i] = cur
    return sar, trend


def ichimoku(h, l, c, tenkan_n=9, kijun_n=26, senkou_n=52, disp=26):
    tenkan = (rolling_max(h, tenkan_n) + rolling_min(l, tenkan_n)) / 2.0
    kijun = (rolling_max(h, kijun_n) + rolling_min(l, kijun_n)) / 2.0
    spanA = shift((tenkan + kijun) / 2.0, disp)
    spanB = shift((rolling_max(h, senkou_n) + rolling_min(l, senkou_n)) / 2.0, disp)
    chikou_ref = shift(c, disp)  # close[t - disp]
    return tenkan, kijun, spanA, spanB, chikou_ref


def atr(h, l, c, n=14):
    return rma(true_range(h, l, c), n)


# ------------------------------------------------------------------------ engine
class Data:
    def __init__(self):
        d = build_daily()
        self.daily = d
        self.days = d.index
        self.n = len(d)
        self.o = d["open"].to_numpy(float)
        self.h = d["high"].to_numpy(float)
        self.l = d["low"].to_numpy(float)
        self.c = d["close"].to_numpy(float)
        self.v = d["volume"].to_numpy(float)
        self.qv = d["quote_volume"].to_numpy(float)
        self.start = START
        # 일별 수익률 구성요소 (평가 구간 전체 길이 n)
        self.c_prev = np.concatenate([[np.nan], self.c[:-1]])
        self.r_hold = self.c / self.c_prev - 1.0
        self.r_entry = self.c / self.o * (1 - COST) - 1.0
        self.r_exit = self.o / self.c_prev * (1 - COST) - 1.0
        self.years = (self.days[-1] - self.days[self.start]).days / 365.25
        # 구간 슬라이스 (인덱스: [a, b))
        self.slices = {
            "full": (self.start, self.n),
            "is": (self.start, int(np.searchsorted(self.days, pd.Timestamp("2022-01-01", tz="UTC")))),
            "oos": (int(np.searchsorted(self.days, pd.Timestamp("2022-01-01", tz="UTC"))), self.n),
            "etf": (int(np.searchsorted(self.days, pd.Timestamp("2024-01-01", tz="UTC"))), self.n),
        }
        self.slice_years = {k: (self.days[b - 1] - self.days[a]).days / 365.25 for k, (a, b) in self.slices.items()}
        self.slice_years["full"] = self.years


def pos_from_signals(entry: np.ndarray, exit_: np.ndarray, start: int = START) -> np.ndarray:
    """T일 종가 신호(entry/exit) -> T+1일 시가 체결 기준 보유 상태(pos[j]=1: j일 종가 보유).

    규칙: 보유 중 exit[j-1]=True 면 j일 시가 매도; 무포지션이면 entry[j-1]=True 일 때 j일 시가 매수;
    매도한 당일 재진입 금지.
    """
    n = len(entry)
    e = np.zeros(n, bool)
    x = np.zeros(n, bool)
    e[1:] = entry[:-1]
    x[1:] = exit_[:-1]
    e[:start] = False
    x[:start] = False
    pos = np.zeros(n, bool)
    e_days = np.flatnonzero(e)
    if len(e_days) == 0:
        return pos
    x_days = np.flatnonzero(x)
    diff = np.zeros(n + 1, np.int32)
    cursor = -1
    ei = 0
    xi = 0
    ne, nx = len(e_days), len(x_days)
    while True:
        # first entry day > cursor
        ei = int(np.searchsorted(e_days, cursor, side="right"))
        if ei >= ne:
            break
        en = int(e_days[ei])
        # first exit day strictly after en
        xj = int(np.searchsorted(x_days, en, side="right")) if nx else 0
        ex = int(x_days[xj]) if xj < nx else n
        diff[en] += 1
        diff[ex] -= 1
        cursor = ex
        if ex >= n:
            break
    pos = np.cumsum(diff[:n]) > 0
    return pos


def daily_returns(pos: np.ndarray, D: Data) -> np.ndarray:
    r = np.zeros(len(pos))
    prev = np.zeros(len(pos), bool)
    prev[1:] = pos[:-1]
    both = pos & prev
    ent = pos & ~prev
    ext = ~pos & prev
    r[both] = D.r_hold[both]
    r[ent] = D.r_entry[ent]
    r[ext] = D.r_exit[ext]
    return r


def metrics_from_returns(r_slice: np.ndarray, years: float) -> dict:
    """r_slice: 구간 첫날부터의 일별 수익률(첫날은 시가->종가 포함). years: 달력 연수(core.metrics와 동일)."""
    n = len(r_slice)
    if n == 0:
        return {}
    eq = np.cumprod(1.0 + r_slice)
    final = float(eq[-1])
    cagr = final ** (1.0 / years) - 1.0 if final > 0 else np.nan
    rets = eq[1:] / eq[:-1] - 1.0
    sd = float(np.std(rets, ddof=1)) if len(rets) > 1 else np.nan
    sharpe = float(np.mean(rets) / sd * np.sqrt(365)) if sd and sd > 0 else np.nan
    peak = np.maximum.accumulate(eq)
    dd = 1.0 - eq / peak
    mdd = float(dd.max())
    calmar = float(cagr / mdd) if mdd > 0 else np.nan
    return dict(final=final, cagr=cagr, mdd=mdd, calmar=calmar, sharpe=sharpe,
                vol=float(sd * np.sqrt(365)) if sd else np.nan)


def full_metrics(pos: np.ndarray, trades: list, D: Data) -> dict:
    """전체 기간 + 구간별 지표. trades: [(entry_idx, exit_idx)] (exit_idx=청산 체결일, 미청산 n)."""
    r = daily_returns(pos, D)
    out = {}
    for key, (a, b) in D.slices.items():
        rr = r[a:b].copy()
        yrs = (D.days[b - 1] - D.days[a]).days / 365.25
        m = metrics_from_returns(rr, yrs)
        out[key] = m
    # 거래 통계 (전체 기간)
    tr = []
    for en, ex in trades:
        end = min(ex, D.n - 1)
        # entry: open en 매수 -> exit: open ex 매도 (or 마지막날 종가)
        if ex >= D.n:
            ret = float(np.prod(1.0 + r[en:D.n]) - 1.0)
        else:
            ret = float(np.prod(1.0 + r[en:ex + 1]) - 1.0)  # ex일 r_exit 포함
        tr.append((en, ex, ret))
    if tr:
        rets = np.array([t[2] for t in tr])
        wins = rets[rets > 0]
        losses = rets[rets <= 0]
        out["trades"] = len(tr)
        out["win_rate"] = float(100.0 * len(wins) / len(tr))
        out["avg_hold"] = float(np.mean([min(t[1], D.n - 1) - t[0] for t in tr]))
        gp = wins.sum()
        gl = -losses.sum()
        out["profit_factor"] = float(gp / gl) if gl > 0 else np.nan
        out["mean_trade"] = float(rets.mean()) * 100
    else:
        out["trades"] = 0
        out["win_rate"] = np.nan
        out["avg_hold"] = np.nan
        out["profit_factor"] = np.nan
        out["mean_trade"] = np.nan
    held = pos[D.start:]
    out["exposure"] = float(held.mean() * 100)
    out["_r"] = r
    out["_trades"] = tr
    return out


def trades_from_pos(pos: np.ndarray) -> list:
    """pos 시계열에서 (entry_idx, exit_idx) 목록 추출. exit_idx = 청산 체결일(마지막 보유 다음날), 미청산이면 n."""
    n = len(pos)
    d = np.diff(np.concatenate([[0], pos.astype(np.int8), [0]]))
    en = np.flatnonzero(d == 1)
    ex = np.flatnonzero(d == -1)
    return [(int(a), int(b)) for a, b in zip(en, ex)]


def run_static(entry, exit_, D: Data, need_trades=False):
    pos = pos_from_signals(entry, exit_, D.start)
    trades = trades_from_pos(pos) if need_trades else None
    return pos, trades


# ------------------------------------------------------------- trailing-stop engine
def run_trailing(entry: np.ndarray, atr_arr: np.ndarray, mult: float, D: Data,
                 exit_static: np.ndarray | None = None):
    """진입은 entry 신호(T일 종가 -> T+1 시가). 청산은
       (a) 종가 < 진입 이후 최고 종가 - mult*ATR[t]  또는 (b) exit_static[t] (있으면)
    먼저 발생한 날의 종가 신호 -> 다음날 시가 매도. 매도 당일 재진입 금지.
    """
    n = D.n
    c = D.c
    pos = np.zeros(n, bool)
    trades = []
    in_pos = False
    peak = -np.inf
    blocked = False
    for j in range(D.start, n):
        if not in_pos:
            if entry[j - 1] and not blocked:
                in_pos = True
                peak = -np.inf
                trades.append([j, n])
        blocked = False
        if in_pos:
            pos[j] = True
            if c[j] > peak:
                peak = c[j]
            stop = peak - mult * atr_arr[j]
            hit = c[j] < stop
            if exit_static is not None and exit_static[j]:
                hit = True
            if hit:
                trades[-1][1] = j + 1  # 다음날 시가 매도
                in_pos = False
                blocked = True
    return pos, [tuple(t) for t in trades]


def loop_backtest_with_position(pos: np.ndarray, trades: list, D: Data):
    return full_metrics(pos, trades, D)
