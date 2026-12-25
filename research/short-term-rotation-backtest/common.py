"""Shared data loading & feature helpers.

Short-term (1h) reversal dip-buy + Top-10 cross-sectional rotation study.
Data: Binance spot 1h klines already cached in research/v7-close-hour-study/data/
      (10 majors, listing ~ 2026-12-23 23:00 UTC; identical files the V7 close-hour study used).

Conventions
-----------
* Grid: common UTC hourly grid, open_time 2017-08-17 04:00 .. 2026-12-23 23:00 (81,980 bars).
* A signal computed on bar t (its close) is executed at the OPEN of bar t+1 (no lookahead).
* Fees (per side): market 9bp (round-trip 18bp) = primary; limit/VIP 4bp (round-trip 8bp) = sensitivity.
* Daily bars for regimes: KST 00:00 close (= UTC 15:00) exactly like the user's V7 daily
  (V7(E1): close > SMA20 & RSI14(Wilder) > 50 -> long, else cash).
"""
from __future__ import annotations

from pathlib import Path
import numpy as np
import pandas as pd

ROOT = Path("/workspace")
DATA_DIR = ROOT / "research/v7-close-hour-study/data"
OUT = ROOT / "research/short-term-rotation-backtest"
RES = OUT / "results"
RES.mkdir(parents=True, exist_ok=True)

SYMBOLS = ["BTC", "ETH", "XRP", "SOL", "DOGE", "ADA", "AVAX", "LINK", "TRX", "BCH"]
FILES = {
    "BTC": "BTCUSDT_1h.csv.gz", "ETH": "ETHUSDT_1h.csv.gz",
    "XRP": "XRPUSDT_1h.csv.gz", "SOL": "SOLUSDT_1h.csv.gz",
    "DOGE": "DOGEUSDT_full_1h.csv.gz", "ADA": "ADAUSDT_1h.csv.gz",
    "AVAX": "AVAXUSDT_full_1h.csv.gz", "LINK": "LINKUSDT_full_1h.csv.gz",
    "TRX": "TRXUSDT_full_1h.csv.gz", "BCH": "BCHUSDT_full_1h.csv.gz",
}

FEE_MKT = 0.0009   # per side -> 0.18% round trip
FEE_LMT = 0.0004   # per side -> 0.08% round trip

TP_SL = [(0.015, 0.015), (0.02, 0.02), (0.03, 0.02), (0.04, 0.03)]
TS = [6, 12, 24, 48]
HMAX = max(TS)

# evaluation windows (UTC)
MAIN_START = pd.Timestamp("2020-01-01", tz="UTC")
MAIN_END_EXCL = pd.Timestamp("2026-12-24", tz="UTC")   # last bar closes 2026-12-24 00:00 UTC
H1_START, H1_END = pd.Timestamp("2020-01-01", tz="UTC"), pd.Timestamp("2023-01-01", tz="UTC")
H2_START, H2_END = pd.Timestamp("2023-01-01", tz="UTC"), pd.Timestamp("2026-12-24", tz="UTC")
ETF_START, ETF_END = pd.Timestamp("2024-01-01", tz="UTC"), pd.Timestamp("2026-12-24", tz="UTC")


def rsi_wilder(c: np.ndarray, n: int = 14) -> np.ndarray:
    """Wilder RSI on a NaN-free close array."""
    out = np.full(len(c), np.nan)
    if len(c) <= n:
        return out
    ch = np.diff(c)
    gain = np.where(ch > 0, ch, 0.0)
    loss = np.where(ch < 0, -ch, 0.0)
    ag = gain[:n].mean()
    al = loss[:n].mean()
    out[n] = 100.0 if al == 0 else 100.0 - 100.0 / (1.0 + ag / al)
    for i in range(n + 1, len(c)):
        ag = (ag * (n - 1) + gain[i - 1]) / n
        al = (al * (n - 1) + loss[i - 1]) / n
        out[i] = 100.0 if al == 0 else 100.0 - 100.0 / (1.0 + ag / al)
    return out


def sma(v: np.ndarray, n: int) -> np.ndarray:
    out = np.full(len(v), np.nan)
    c = np.cumsum(np.insert(v.astype(float), 0, 0.0))
    out[n - 1:] = (c[n:] - c[:-n]) / n
    return out


def load_all():
    """Load 10 symbols onto one hourly grid, compute features.

    Returns (grid_ms, idx_utc, data) where data[sym] is a dict of numpy arrays.
    """
    dfs = []
    for s in SYMBOLS:
        d = pd.read_csv(DATA_DIR / FILES[s],
                        usecols=["open_time", "open", "high", "low", "close", "volume"])
        dfs.append(d)
    start = min(int(d["open_time"].iloc[0]) for d in dfs)
    end = max(int(d["open_time"].iloc[-1]) for d in dfs)
    grid = np.arange(start, end + 3_600_000, 3_600_000, dtype=np.int64)
    idx = pd.to_datetime(grid, unit="ms", utc=True)
    data = {}
    for s, d in zip(SYMBOLS, dfs):
        d = d.set_index("open_time").reindex(grid)
        close = d["close"].astype(float)
        cf = close.ffill()
        vol = d["volume"].astype(float)
        f = {}
        f["open"] = d["open"].to_numpy(float)
        f["high"] = d["high"].to_numpy(float)
        f["low"] = d["low"].to_numpy(float)
        f["close"] = close.to_numpy(float)
        f["close_ff"] = cf.to_numpy(float)
        f["volume"] = vol.to_numpy(float)
        f["valid"] = (~close.isna()).to_numpy()
        cfa = cf.to_numpy(float)
        f["ret1"] = np.r_[np.nan, cfa[1:] / cfa[:-1] - 1.0]
        f["ret4"] = np.r_[np.full(4, np.nan), cfa[4:] / cfa[:-4] - 1.0]
        f["ret12"] = np.r_[np.full(12, np.nan), cfa[12:] / cfa[:-12] - 1.0]
        f["ret24"] = np.r_[np.full(24, np.nan), cfa[24:] / cfa[:-24] - 1.0]
        f["rsi14"] = rsi_wilder(cfa, 14)
        sma20 = cf.rolling(20, min_periods=20).mean()
        sd20 = cf.rolling(20, min_periods=20).std(ddof=0)
        f["bbz"] = ((cf - sma20) / sd20).to_numpy(float)
        vbase = vol.shift(1).rolling(20, min_periods=15).mean()
        f["vratio"] = (vol / vbase).to_numpy(float)
        data[s] = f
    return grid, idx, data


def build_daily_utc(data_s: dict, grid: np.ndarray) -> pd.DataFrame:
    """UTC 00:00 daily bars from a coin's hourly arrays. Index = UTC date (tz-aware midnight)."""
    idx = pd.to_datetime(grid, unit="ms", utc=True)
    df = pd.DataFrame({
        "day": idx.normalize(),
        "open": data_s["open"], "high": data_s["high"], "low": data_s["low"],
        "close": data_s["close"], "volume": data_s["volume"],
        "ok": data_s["valid"].astype(int),
    }).set_index("day")
    g = df.groupby(level=0)
    out = pd.DataFrame({
        "open": g["open"].first(), "high": g["high"].max(), "low": g["low"].min(),
        "close": g["close"].last(), "volume": g["volume"].sum(), "n": g["ok"].sum(),
    })
    out["complete"] = out["n"] == 24
    out["close_ff"] = out["close"].ffill()
    out["open_ff"] = out["open"].ffill()
    return out


def build_daily_kst00(btc: dict, grid: np.ndarray) -> pd.DataFrame:
    """Daily bars closing at 00:00 KST (UTC 15:00), the user's V7 daily convention.

    A bar opening at UTC 14:00 closes at 15:00 UTC = 00:00 KST next day.
    Group key = KST date of the close instant = floor((open_time + 10h) UTC to day).
    Closing instant (UTC) = key - 9h.
    """
    idx = pd.to_datetime(grid, unit="ms", utc=True)
    # daily bar labelled D (KST date of the 00:00 KST close) covers the 24 hourly bars whose
    # KST open-date is D-1 (UTC open-time [D-1 15:00 UTC, D 14:00 UTC]).
    key = (idx + pd.Timedelta(hours=9)).normalize() + pd.Timedelta(days=1)
    df = pd.DataFrame({
        "key": key, "open": btc["open"], "high": btc["high"], "low": btc["low"],
        "close": btc["close"], "ok": btc["valid"].astype(int),
    }).set_index("key")
    g = df.groupby(level=0)
    out = pd.DataFrame({
        "open": g["open"].first(), "high": g["high"].max(), "low": g["low"].min(),
        "close": g["close"].last(), "n": g["ok"].sum(),
    })
    out["complete"] = out["n"] == 24
    # UTC timestamp (ms) when this daily bar closes: key (midnight UTC label) - 9h
    out["close_ms"] = (out.index.asi8 // 1_000_000) - 9 * 3_600_000
    out["close_utc"] = pd.to_datetime(out["close_ms"], unit="ms", utc=True)
    return out


def align_daily_to_hours(daily_close_ms: np.ndarray, daily_val: np.ndarray, grid: np.ndarray) -> np.ndarray:
    """For each hourly signal bar t (signal time = bar close = grid[t] + 1h), take the value of the
    most recent daily bar whose close time <= signal time."""
    sig_time = grid + 3_600_000
    pos = np.searchsorted(daily_close_ms, sig_time, side="right") - 1
    out = np.full(len(grid), np.nan)
    ok = pos >= 0
    out[ok] = daily_val[pos[ok]]
    return out


def build_regimes(data: dict, grid: np.ndarray) -> dict:
    """Hourly regime boolean arrays (aligned to signal bar t) + daily BTC diagnostics."""
    btc = data["BTC"]
    dk_all = build_daily_kst00(btc, grid)
    # use complete (24 hourly bars) daily bars only, so a partial day never forms a daily close
    dk = dk_all[dk_all["n"] == 24].copy()
    c = dk["close"].to_numpy(float)
    m20 = sma(c, 20)
    m200 = sma(c, 200)
    r14 = rsi_wilder(c, 14)
    v7 = (c > m20) & (r14 > 50.0) & ~np.isnan(m20) & ~np.isnan(r14)
    above200 = (c > m200) & ~np.isnan(m200)
    cms = dk["close_ms"].to_numpy(np.int64)
    # V7 state is valid from the bar where SMA20 exists (index 19+)
    v7_h = align_daily_to_hours(cms, v7.astype(float), grid)
    ab_h = align_daily_to_hours(cms, above200.astype(float), grid)
    v7_cash_h = (v7_h == 0.0)          # NaN -> nan==0 is False; early days: treat as cash
    nan_mask = np.isnan(v7_h)
    v7_cash_h = v7_cash_h | nan_mask
    ab_h = (ab_h == 1.0)
    ret24 = btc["ret24"]
    btc24_ok = np.nan_to_num(ret24, nan=0.0) > -0.03
    # main window mask (signal time): bar closes inside [MAIN_START, MAIN_END_EXCL)
    sig = pd.to_datetime(grid + 3_600_000, unit="ms", utc=True)
    main = (sig >= MAIN_START) & (sig < MAIN_END_EXCL)
    return {
        "daily_kst": dk, "v7_daily": v7, "above200_daily": above200,
        "v7": v7_h == 1.0, "v7_cash": v7_cash_h, "above200": ab_h,
        "btc24_ok": btc24_ok, "main": main,
    }


def bh_fdr(p: np.ndarray) -> np.ndarray:
    """Benjamini-Hochberg q-values (NaN-safe)."""
    p = np.asarray(p, float)
    q = np.full_like(p, np.nan)
    m = np.isfinite(p)
    pv = p[m]
    n = len(pv)
    if n == 0:
        return q
    order = np.argsort(pv)
    ranked = pv[order] * n / np.arange(1, n + 1)
    ranked = np.minimum.accumulate(ranked[::-1])[::-1]
    ranked = np.minimum(ranked, 1.0)
    out = np.empty(n)
    out[order] = ranked
    q[m] = out
    return q


def one_sided_t_p(x: np.ndarray) -> tuple[float, float, float]:
    """One-sided t-test mean(x) > 0 (returns t, p, n)."""
    from scipy import stats
    x = np.asarray(x, float)
    x = x[np.isfinite(x)]
    n = len(x)
    if n < 3:
        return np.nan, np.nan, n
    m = x.mean()
    sd = x.std(ddof=1)
    if sd == 0:
        return (np.inf if m > 0 else (-np.inf if m < 0 else 0.0)), (0.0 if m > 0 else 1.0), n
    t = m / (sd / np.sqrt(n))
    p = float(stats.t.sf(t, df=n - 1))
    return float(t), p, n


def cluster_day_t_p(entry_hour: np.ndarray, ret: np.ndarray) -> tuple[float, float, int]:
    """One-sided t-test of mean net trade return > 0, clustered by entry UTC day.

    Trades on the same day (and overlapping ones) are averaged into one daily cluster value.
    Returns (t, p, n_days).
    """
    from scipy import stats
    d = entry_hour.astype(np.int64) // 24
    df = pd.DataFrame({"d": d, "r": ret})
    daily = df.groupby("d")["r"].mean().to_numpy()
    n = len(daily)
    if n < 3:
        return np.nan, np.nan, n
    m = daily.mean()
    sd = daily.std(ddof=1)
    if sd == 0:
        return (np.inf if m > 0 else -np.inf), (0.0 if m > 0 else 1.0), n
    t = m / (sd / np.sqrt(n))
    p = float(stats.t.sf(t, df=n - 1))
    return float(t), p, n


def cagr_from_multiple(mult: float, years: float) -> float:
    if mult <= 0 or years <= 0:
        return np.nan
    return mult ** (1.0 / years) - 1.0


def max_drawdown(eq: np.ndarray) -> float:
    eq = np.asarray(eq, float)
    if len(eq) == 0:
        return np.nan
    peak = np.maximum.accumulate(eq)
    dd = 1.0 - eq / peak
    return float(np.nanmax(dd))
