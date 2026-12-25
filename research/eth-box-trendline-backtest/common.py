"""ETH 17:00 KST 일봉 + 1시간봉 세션 데이터 + 공통 성과지표 / 기준선.

research/v7-close-hour-study/core.py 와 동일한 날짜 집합·일봉 재구성 규칙을 쓴다.
  - Binance 현물 1h 봉(UTC) -> 17:00 KST 마감 일봉 (24시간 완전일, 24개 시간대 공통 날짜)
  - 완전일 3,357일 (2017-08-19 ~ 2026-12-23), 워밍업 20일 제외 평가 3,337일 (2017-09-10 ~ 2026-12-23, 9.28년)
  - 시간봉 세션: 일봉 D = KST (D-1) 17:00 ~ D 17:00 의 24개 1시간봉 (배열 [day, 0..23]).
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
V7DIR = ROOT / "research" / "v7-close-hour-study"
if str(V7DIR) not in sys.path:
    sys.path.insert(0, str(V7DIR))
import core as v7core  # noqa: E402

COST = 0.0009          # 시장가 편도 9bp (수수료 4bp + 슬리피지 5bp)
COST_LIMIT = 0.0004    # 그리드 지정가 편도 4bp
HOUR = 17
START = 20             # 첫 평가일 인덱스 (2017-09-10)
SPLIT_IS = "2022-01-01"
SPLIT_ETF = "2024-01-01"


class Data:
    """17시 KST 일봉 + 일별 24개 시간봉 배열."""

    def __init__(self):
        h = v7core.load_hourly("ETHUSDT")
        days = v7core.common_days(h, range(24))
        d = v7core.build_daily(h, HOUR).reindex(days)
        assert d["open"].notna().all()
        self.daily = d
        self.days = days
        self.n = len(days)
        self.o = d["open"].to_numpy(float)
        self.h = d["high"].to_numpy(float)
        self.l = d["low"].to_numpy(float)
        self.c = d["close"].to_numpy(float)
        self.v = d["volume"].to_numpy(float)

        # 시간봉 -> 일 인덱스 매핑 (KST 17시 마감 라벨)
        kst = h.index + pd.Timedelta(hours=9)
        label = (kst + pd.Timedelta(hours=24 - HOUR)).normalize()
        pos = days.get_indexer(label)
        mask = pos >= 0
        assert mask.sum() == self.n * 24
        assert np.array_equal(pos[mask], np.repeat(np.arange(self.n), 24))
        hh = h[mask]
        self.ho = hh["open"].to_numpy(float).reshape(self.n, 24)
        self.hh = hh["high"].to_numpy(float).reshape(self.n, 24)
        self.hl = hh["low"].to_numpy(float).reshape(self.n, 24)
        self.hc = hh["close"].to_numpy(float).reshape(self.n, 24)
        # 일봉 == 시간봉 집계 검증
        assert np.allclose(self.ho[:, 0], self.o) and np.allclose(self.hc[:, -1], self.c)
        assert np.allclose(self.hh.max(1), self.h) and np.allclose(self.hl.min(1), self.l)

        self.slices = {
            "full": (START, self.n),
            "is": (START, int(np.searchsorted(days, pd.Timestamp(SPLIT_IS, tz="UTC")))),
            "oos": (int(np.searchsorted(days, pd.Timestamp(SPLIT_IS, tz="UTC"))), self.n),
            "etf": (int(np.searchsorted(days, pd.Timestamp(SPLIT_ETF, tz="UTC"))), self.n),
        }
        self.years = (days[-1] - days[START]).days / 365.25

    def date(self, i: int) -> str:
        return str(self.days[min(max(i, 0), self.n - 1)].date())


def slice_years(days: pd.DatetimeIndex, a: int, b: int) -> float:
    return (days[b - 1] - days[a]).days / 365.25


def perf_from_returns(r: np.ndarray, D: Data, a: int, b: int) -> dict:
    """r: 일별 수익률(equity[t]/equity[t-1]-1), 구간 [a, b) 성과."""
    seg = np.asarray(r[a:b], float)
    eq = np.cumprod(1.0 + seg)
    final = float(eq[-1])
    yrs = slice_years(D.days, a, b)
    cagr = final ** (1.0 / yrs) - 1.0 if final > 0 else float("nan")
    rets = seg[1:] if len(seg) > 1 else seg
    sd = float(np.std(rets, ddof=1)) if len(rets) > 1 else float("nan")
    sharpe = float(np.mean(rets) / sd * np.sqrt(365)) if sd and sd > 0 else float("nan")
    peak = np.maximum.accumulate(eq)
    dd = 1.0 - eq / peak
    mdd = float(dd.max()) if len(dd) else 0.0
    i_tr = int(dd.argmax()) if len(dd) else 0
    i_pk = int(np.argmax(eq[: i_tr + 1])) if i_tr > 0 else 0
    calmar = float(cagr / mdd) if mdd > 0 else float("nan")
    return dict(
        final=round(final, 4), total_return_pct=round((final - 1) * 100, 2),
        cagr_pct=round(cagr * 100, 2), mdd_pct=round(mdd * 100, 2),
        mdd_peak=D.date(a + i_pk), mdd_trough=D.date(a + i_tr),
        calmar=round(calmar, 2), sharpe=round(sharpe, 2),
        vol_ann_pct=round(sd * np.sqrt(365) * 100, 1) if sd == sd else None,
        years=round(yrs, 2), n_days=int(b - a),
    )


def slice_metrics(r: np.ndarray, D: Data) -> dict:
    out = {}
    for k, (a, b) in D.slices.items():
        m = perf_from_returns(r, D, a, b)
        out[k] = m
        # flat aliases (full)
    f = out["full"]
    flat = {}
    for k in ("cagr_pct", "mdd_pct", "calmar", "sharpe", "final", "total_return_pct",
              "mdd_peak", "mdd_trough", "vol_ann_pct"):
        flat[k] = f[k]
    for k in ("is", "oos", "etf"):
        flat[f"{k}_cagr_pct"] = out[k]["cagr_pct"]
        flat[f"{k}_mdd_pct"] = out[k]["mdd_pct"]
        flat[f"{k}_calmar"] = out[k]["calmar"]
        flat[f"{k}_sharpe"] = out[k]["sharpe"]
    return flat, out


def trade_stats(rets: list[float], holds: list[int] | None = None) -> dict:
    """거래별 순수익률(%) 목록 -> 통계."""
    if not rets:
        return dict(trades=0, win_rate_pct=None, avg_win_pct=None, avg_loss_pct=None,
                    payoff=None, profit_factor=None, mean_trade_pct=None, median_trade_pct=None,
                    worst_trade_pct=None, best_trade_pct=None, avg_hold_days=None)
    x = np.asarray(rets, float)
    w, l = x[x > 0], x[x <= 0]
    return dict(
        trades=int(len(x)),
        win_rate_pct=round(100 * len(w) / len(x), 1),
        avg_win_pct=round(float(w.mean()), 2) if len(w) else None,
        avg_loss_pct=round(float(l.mean()), 2) if len(l) else None,
        payoff=round(float(w.mean() / abs(l.mean())), 2) if len(w) and len(l) else None,
        profit_factor=round(float(w.sum() / -l.sum()), 2) if len(l) and l.sum() < 0 else None,
        mean_trade_pct=round(float(x.mean()), 2),
        median_trade_pct=round(float(np.median(x)), 2),
        worst_trade_pct=round(float(x.min()), 2),
        best_trade_pct=round(float(x.max()), 2),
        avg_hold_days=round(float(np.mean(holds)), 1) if holds else None,
    )


# ------------------------------------------------------------------ baselines
def baseline_buy_hold(D: Data) -> dict:
    """2017-09-10 시가 전액 매수(9bp) 후 마지막 날 종가까지 보유."""
    r = np.zeros(D.n)
    qty = (1.0 - COST) / D.o[START]
    eq = np.full(D.n, np.nan)
    eq[:START] = 1.0
    eq[START:] = qty * D.c[START:]
    r[START:] = eq[START:] / np.concatenate([[1.0], eq[START:-1]]) - 1.0
    return dict(r=r, equity=eq, entry_day=D.date(START),
                entry_px=float(D.o[START]), last_px=float(D.c[-1]))


def baseline_v7(D: Data) -> dict:
    """V7(E1) 17시 마감 기준선 (core.py 와 동일 규칙)."""
    f = v7core.features_from_daily(D.daily)
    run = v7core.run_v7(f)
    curve = run["curve"]
    r = np.zeros(D.n)
    r[1:] = curve[1:] / curve[:-1] - 1.0
    r[0] = curve[0] - 1.0
    trades = run["trades"]
    rets = [t["ret_pct"] for t in trades]
    holds = [t["held"] for t in trades]
    ts = trade_stats(rets, holds)
    ts["exposure_pct"] = None
    # exposure
    held = np.zeros(D.n, bool)
    for t in trades:
        held[t["entry_idx"]:t["exit_idx"]] = True
    ts["exposure_pct"] = round(100 * held[START:].mean(), 1)
    return dict(r=r, curve=curve, trades=trades, trade_stats=ts)


def btc_bh_compare(D: Data) -> dict:
    """참고: 같은 구간 BTC Buy & Hold (V7 연구 결과에서는 ETH +421% 수준)."""
    h = v7core.load_hourly("BTCUSDT")
    days = v7core.common_days(h, range(24))
    d = v7core.build_daily(h, HOUR).reindex(days)
    return dict(start=str(days[START].date()), start_close=float(d["open"].iloc[START]),
                last_close=float(d["close"].iloc[-1]),
                total_pct=round((d["close"].iloc[-1] / d["open"].iloc[START] - 1) * 100, 1))


if __name__ == "__main__":
    D = Data()
    print("complete days", D.n, D.date(0), D.date(START), D.date(D.n - 1), "years", round(D.years, 3))
    print("slices", {k: (D.date(a), D.date(b - 1)) for k, (a, b) in D.slices.items()})
    bh = baseline_buy_hold(D)
    m, _ = slice_metrics(bh["r"], D)
    print("BUY&HOLD:", {k: m[k] for k in ("cagr_pct", "mdd_pct", "calmar", "sharpe", "final", "total_return_pct", "mdd_peak", "mdd_trough", "is_cagr_pct", "oos_cagr_pct", "etf_cagr_pct")})
    v7 = baseline_v7(D)
    m, _ = slice_metrics(v7["r"], D)
    print("V7:", {k: m[k] for k in ("cagr_pct", "mdd_pct", "calmar", "sharpe", "final", "total_return_pct", "mdd_peak", "mdd_trough", "is_cagr_pct", "oos_cagr_pct", "etf_cagr_pct")})
    print("V7 trades:", v7["trade_stats"])
    print("BTC B&H ref:", btc_bh_compare(D))
