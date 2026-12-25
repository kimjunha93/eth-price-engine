"""Core library: rebuild daily bars for any KST close hour (00..23) from 1h klines,
run the V7(E1) backtest, and compute metrics.

Conventions
-----------
* Hourly data: Binance spot 1h klines (UTC timestamps, bar open time).
* Close hour H is a KST clock hour (00..23). A daily bar labelled D (KST date of
  the close instant) covers the 24 hourly bars with open time in
  [D-1 H:00 KST, D H:00 KST). Its close is the close of the bar opening at
  D H - 1h (i.e. closing exactly at D H:00 KST). The next day's open (fill for a
  signal fired at D H:00 KST) is the open of the bar opening at D H:00 KST.
* V7(E1): state_D = close_D > SMA20_D and RSI14(Wilder)_D > 50.
  flat & state_{D-1} -> buy at open_D; long & not state_{D-1} -> sell at open_D.
  No same-day re-entry after an exit.  Cost 9bp per side (4bp commission
  round-trip + 5bp slippage per side as stated in the brief).
* A day label is kept only if its 24 hourly bars are ALL present, and the kept
  day set is the intersection across all 24 close hours so every hour is tested
  on exactly the same calendar days (Binance maintenance gaps fall in 2018-2023).
"""
from __future__ import annotations

import gzip
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
DATA = HERE / "data"
COST = 0.0009  # per side
LAST_DAY = pd.Timestamp("2026-12-23", tz="UTC")  # last KST date label kept (label is tz-aware, carries the KST date)
SYMBOLS = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "ADAUSDT"]
PRIMARY = ["BTCUSDT", "ETHUSDT"]


def load_hourly(symbol: str) -> pd.DataFrame:
    df = pd.read_csv(DATA / f"{symbol}_1h.csv.gz")
    df["ts"] = pd.to_datetime(df["open_time"], unit="ms", utc=True)
    df = df.set_index("ts").sort_index()
    return df[["open", "high", "low", "close", "volume", "quote_volume", "trades"]].astype(float)


def _shifted_key(idx_utc: pd.DatetimeIndex, close_hour_kst: int) -> pd.DatetimeIndex:
    # group key = KST date of the close instant
    kst = idx_utc + pd.Timedelta(hours=9)
    return (kst + pd.Timedelta(hours=24 - close_hour_kst)).normalize()


def build_daily(h: pd.DataFrame, close_hour_kst: int) -> pd.DataFrame:
    """Aggregate 1h bars into daily bars closing at KST hour H. Returns only complete days."""
    key = _shifted_key(h.index, close_hour_kst)
    g = h.groupby(key)
    out = pd.DataFrame({
        "open": g["open"].first(),
        "high": g["high"].max(),
        "low": g["low"].min(),
        "close": g["close"].last(),
        "volume": g["volume"].sum(),
        "quote_volume": g["quote_volume"].sum(),
        "n": g["open"].count(),
    })
    out = out[out["n"] == 24].drop(columns="n")
    out.index.name = "day"
    return out


def common_days(h: pd.DataFrame, hours=range(24)) -> pd.DatetimeIndex:
    sets = []
    for H in hours:
        d = build_daily(h, H)
        sets.append(set(d.index))
    common = set.intersection(*sets)
    common = sorted(x for x in common if x <= LAST_DAY)
    return pd.DatetimeIndex(common)


def sma(v: np.ndarray, n: int) -> np.ndarray:
    out = np.full(len(v), np.nan)
    c = np.cumsum(np.insert(v.astype(float), 0, 0.0))
    out[n - 1:] = (c[n:] - c[:-n]) / n
    return out


def rsi_wilder(v: np.ndarray, n: int = 14) -> np.ndarray:
    out = np.full(len(v), np.nan)
    if len(v) <= n:
        return out
    ch = np.diff(v)
    gain = np.where(ch > 0, ch, 0.0)
    loss = np.where(ch < 0, -ch, 0.0)
    ag = gain[:n].mean()
    al = loss[:n].mean()
    out[n] = 100.0 if al == 0 else 100.0 - 100.0 / (1.0 + ag / al)
    for i in range(n + 1, len(v)):
        ag = (ag * (n - 1) + gain[i - 1]) / n
        al = (al * (n - 1) + loss[i - 1]) / n
        out[i] = 100.0 if al == 0 else 100.0 - 100.0 / (1.0 + ag / al)
    return out


def features_from_daily(d: pd.DataFrame) -> dict:
    c = d["close"].to_numpy(float)
    m20 = sma(c, 20)
    r14 = rsi_wilder(c, 14)
    state = (c > m20) & (r14 > 50.0) & ~np.isnan(m20) & ~np.isnan(r14)
    # long regime gate: close > SMA200 (for regime splits)
    m200 = sma(c, 200)
    return dict(c=c, m20=m20, r14=r14, state=state, m200=m200,
                o=d["open"].to_numpy(float), h=d["high"].to_numpy(float),
                l=d["low"].to_numpy(float), v=d["volume"].to_numpy(float))


def run_v7(f: dict, cost: float = COST, start: int | None = None) -> dict:
    """V7(E1) backtest on arrays. Returns equity curve (daily close marks) and trades."""
    o, c, state = f["o"], f["c"], f["state"]
    n = len(c)
    if start is None:
        start = 20  # SMA20/RSI14 valid from idx 19; first action (at open of day 20) uses state[19]
    eq = 1.0
    curve = np.full(n, np.nan)
    curve[:start] = 1.0
    trades = []
    pos = None
    exit_idx = -10
    for j in range(start, n):
        prev_state = state[j - 1] if j > 0 else False
        # open
        if pos is not None and not prev_state:
            px = o[j]
            eq = pos["qty"] * px * (1 - cost)
            trades.append(dict(entry_idx=pos["i"], exit_idx=j, entry_day=str(0), exit_day=str(0),
                               entry_px=pos["px"], exit_px=px, held=j - pos["i"],
                               gross_pct=(px / pos["px"] - 1) * 100,
                               ret_pct=(pos["qty"] * px * (1 - cost) / pos["eq"] - 1) * 100,
                               reason="trend"))
            pos = None
            exit_idx = j
        if pos is None and prev_state and exit_idx != j and j < n - 1:
            pos = dict(i=j, px=o[j], eq=eq, qty=eq * (1 - cost) / o[j])
        if pos is not None and j == n - 1:
            px = c[j]
            eq = pos["qty"] * px * (1 - cost)
            trades.append(dict(entry_idx=pos["i"], exit_idx=j, entry_day=str(0), exit_day=str(0),
                               entry_px=pos["px"], exit_px=px, held=j - pos["i"],
                               gross_pct=(px / pos["px"] - 1) * 100,
                               ret_pct=(pos["qty"] * px * (1 - cost) / pos["eq"] - 1) * 100,
                               reason="period_end"))
            pos = None
        curve[j] = pos["qty"] * c[j] if pos is not None else eq
    return dict(curve=curve, trades=trades, start=start)


def metrics(curve: np.ndarray, days: pd.DatetimeIndex, trades: list, start: int) -> dict:
    cv = curve[start:]
    d = days[start:]
    years = (d[-1] - d[0]).days / 365.25
    final = float(cv[-1])
    cagr = final ** (1 / years) - 1 if final > 0 else float("nan")
    rets = cv[1:] / cv[:-1] - 1.0
    sd = float(np.std(rets, ddof=1))
    sharpe = float(np.mean(rets) / sd * np.sqrt(365)) if sd > 0 else float("nan")
    neg = rets[rets < 0]
    downside = float(np.sqrt(np.mean(neg ** 2))) if len(neg) else float("nan")
    sortino = float(np.mean(rets) / downside * np.sqrt(365)) if downside and downside > 0 else float("nan")
    peak = np.maximum.accumulate(cv)
    dd = 1 - cv / peak
    mdd = float(dd.max())
    i_trough = int(dd.argmax())
    i_peak = int(np.argmax(cv[: i_trough + 1])) if i_trough > 0 else 0
    calmar = float(cagr / mdd) if mdd > 0 else float("nan")
    tr = [t for t in trades]
    rets_t = np.array([t["ret_pct"] for t in tr]) if tr else np.array([])
    wins = rets_t[rets_t > 0]
    losses = rets_t[rets_t <= 0]
    gp = wins.sum()
    gl = -losses.sum()
    # "fake breakout" = quick stop: exited with a loss within 3 days of entry
    quick_stop = [t for t in tr if t["held"] <= 3 and t["ret_pct"] < 0]
    quick_any = [t for t in tr if t["held"] <= 3]
    exposure = float(np.mean(cv > 1e-12))  # placeholder, replaced by caller if needed
    return dict(
        final=round(final, 4),
        total_return_pct=round((final - 1) * 100, 2),
        cagr_pct=round(cagr * 100, 2),
        mdd_pct=round(mdd * 100, 2),
        mdd_peak=str(d[i_peak].date()), mdd_trough=str(d[i_trough].date()),
        calmar=round(calmar, 2),
        sharpe=round(sharpe, 2),
        sortino=round(sortino, 2),
        vol_ann_pct=round(sd * np.sqrt(365) * 100, 1),
        trades=len(tr),
        win_rate_pct=round(100 * len(wins) / len(tr), 1) if tr else None,
        mean_trade_pct=round(float(rets_t.mean()), 2) if tr else None,
        median_trade_pct=round(float(np.median(rets_t)), 2) if tr else None,
        profit_factor=round(float(gp / gl), 2) if gl > 0 else None,
        payoff=round(float(wins.mean() / abs(losses.mean())), 2) if len(wins) and len(losses) else None,
        avg_win_pct=round(float(wins.mean()), 2) if len(wins) else None,
        avg_loss_pct=round(float(losses.mean()), 2) if len(losses) else None,
        avg_hold_days=round(float(np.mean([t["held"] for t in tr])), 1) if tr else None,
        median_hold_days=round(float(np.median([t["held"] for t in tr])), 1) if tr else None,
        quick_stop_n=len(quick_stop),
        quick_stop_share_pct=round(100 * len(quick_stop) / len(tr), 1) if tr else None,
        quick_stop_avg_loss_pct=round(float(np.mean([t["ret_pct"] for t in quick_stop])), 2) if quick_stop else None,
        quick_stop_total_loss_pct=round(float(np.sum([t["ret_pct"] for t in quick_stop])), 1) if quick_stop else None,
        quick_any_share_pct=round(100 * len(quick_any) / len(tr), 1) if tr else None,
        loss_share_pct=round(100 * len(losses) / len(tr), 1) if tr else None,
        n_days=len(d), years=round(years, 2),
    )


def build_all(symbol: str, hours=range(24), days: pd.DatetimeIndex | None = None) -> dict:
    """Returns dict[hour] -> dict(daily, features, run, metrics)."""
    h = load_hourly(symbol)
    if days is None:
        days = common_days(h, hours)
    out = {}
    for H in hours:
        d = build_daily(h, H).reindex(days)
        assert d["open"].notna().all(), f"{symbol} {H}: incomplete day in common set"
        f = features_from_daily(d)
        r = run_v7(f)
        m = metrics(r["curve"], days, r["trades"], r["start"])
        # mark trade days
        for t in r["trades"]:
            t["entry_day"] = str(days[t["entry_idx"]].date())
            t["exit_day"] = str(days[t["exit_idx"]].date())
        # exposure: fraction of days holding
        expo = float(np.mean(r["curve"][r["start"]:] > 0)) # not meaningful; compute separately below
        held = np.zeros(len(days), bool)
        for t in r["trades"]:
            held[t["entry_idx"]:t["exit_idx"]] = True
        m["exposure_pct"] = round(100 * held[r["start"]:].mean(), 1)
        out[H] = dict(daily=d, features=f, run=r, metrics=m)
    return out


def daily_returns(curve: np.ndarray, start: int) -> np.ndarray:
    cv = curve[start:]
    return cv[1:] / cv[:-1] - 1.0
