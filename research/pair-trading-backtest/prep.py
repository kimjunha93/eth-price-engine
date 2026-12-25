"""Pair-trading backtest: data preparation.

Builds, on one common UTC hourly grid (2019-01-01 00:00 .. 2026-12-24 00:00 exclusive,
last bar open 2026-12-23 23:00 UTC):

  * 10 Binance spot 1h series (cached in research/v7-close-hour-study/data)
  * 45 pairs (10C2), alphabetical by SYMBOLS order
  * z-scores for 2 spread models x 5 rolling windows
        ratio : s = log P_A - log P_B , z = (s - mean_W) / sd_W
        beta  : rolling OLS log P_A = a + b log P_B over W bars,
                resid = log P_A - a - b log P_B, z = resid / sd(resid_W)
  * 4 entry filters (+ "all"):
        corr30/60  : trailing 720h/1440h return correlation >= 0.70
        adf30/60   : trailing 720h/1440h ADF (constant + 1 lag) t < -2.86  (5% CV)
  * hourly funding prefix sums per pair (from research/alt-external-signals panel_funding.csv)

Output: results/prep.npz
"""
from __future__ import annotations

import json
from pathlib import Path
import numpy as np
import pandas as pd

ROOT = Path("/workspace")
DATA_DIR = ROOT / "research/v7-close-hour-study/data"
OUT = ROOT / "research/pair-trading-backtest"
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
PAIRS = [(i, j) for i in range(10) for j in range(i + 1, 10)]  # 45
PAIR_NAMES = [f"{SYMBOLS[i]}/{SYMBOLS[j]}" for i, j in PAIRS]

T0 = pd.Timestamp("2019-01-01", tz="UTC")
T_END = pd.Timestamp("2026-12-24", tz="UTC")   # exclusive (bar open 23:00 closes at 24:00)
EVAL0 = pd.Timestamp("2020-01-01", tz="UTC")
H1_END = pd.Timestamp("2023-01-01", tz="UTC")
H2_END = pd.Timestamp("2024-01-01", tz="UTC")

WINDOWS = [72, 120, 240, 480, 720]      # 3d, 5d, 10d, 20d, 30d
MODELS = ["ratio", "beta"]
ADF_CV = -2.86                          # 5% (constant, no trend), MacKinnon
CORR_THR = 0.70

GRID = np.arange(int(T0.value // 10**6), int(T_END.value // 10**6), 3_600_000, dtype=np.int64)
N = len(GRID)
IDX = pd.to_datetime(GRID, unit="ms", utc=True)
B_EVAL0 = int((EVAL0 - T0) / pd.Timedelta(hours=1))
B_H1END = int((H1_END - T0) / pd.Timedelta(hours=1))
B_H2END = int((H2_END - T0) / pd.Timedelta(hours=1))
print("N", N, "eval0", B_EVAL0, "h1end", B_H1END, "h2end", B_H2END)


def load_hourly():
    opens = np.full((10, N), np.nan)
    closes = np.full((10, N), np.nan)
    valid = np.zeros((10, N), bool)
    for k, s in enumerate(SYMBOLS):
        d = pd.read_csv(DATA_DIR / FILES[s], usecols=["open_time", "open", "close"])
        pos = ((d["open_time"].to_numpy(np.int64) - GRID[0]) // 3_600_000)
        m = (pos >= 0) & (pos < N)
        # keep last duplicate if any
        opens[k, pos[m]] = d["open"].to_numpy(float)[m]
        closes[k, pos[m]] = d["close"].to_numpy(float)[m]
        valid[k, pos[m]] = True
        print(s, "bars", int(m.sum()), "first", pd.to_datetime(d["open_time"].iloc[0], unit="ms", utc=True),
              "last", pd.to_datetime(d["open_time"].iloc[-1], unit="ms", utc=True))
    return opens, closes, valid


def ffill_2d(a):
    out = a.copy()
    for k in range(a.shape[0]):
        s = pd.Series(a[k]).ffill()
        out[k] = s.to_numpy(float)
    return out


def roll_mean(x, w):
    return pd.Series(x).rolling(w, min_periods=w).mean().to_numpy(float)


def z_ratio(x, y, w):
    s = y - x
    mu = roll_mean(s, w)
    sd = pd.Series(s).rolling(w, min_periods=w).std(ddof=0).to_numpy(float)
    with np.errstate(invalid="ignore", divide="ignore"):
        z = (s - mu) / sd
    z[~np.isfinite(z)] = np.nan
    return z.astype(np.float32)


def z_beta(x, y, w):
    """rolling OLS y = a + b x over w bars -> residual z."""
    Ex = roll_mean(x, w); Ey = roll_mean(y, w)
    Exx = roll_mean(x * x, w); Eyy = roll_mean(y * y, w); Exy = roll_mean(x * y, w)
    varx = Exx - Ex * Ex
    cov = Exy - Ex * Ey
    with np.errstate(invalid="ignore", divide="ignore"):
        beta = cov / varx
        alpha = Ey - beta * Ex
        sse = (Eyy - Ey * Ey) - beta * cov
        sd = np.sqrt(np.maximum(sse, 0.0))
        resid = y - alpha - beta * x
        z = resid / sd
    z[~np.isfinite(z) | (sd <= 1e-12)] = np.nan
    return z.astype(np.float32)


def roll_corr(rx, ry, w):
    Ex = roll_mean(rx, w); Ey = roll_mean(ry, w)
    Exx = roll_mean(rx * rx, w); Eyy = roll_mean(ry * ry, w); Exy = roll_mean(rx * ry, w)
    vx = Exx - Ex * Ex; vy = Eyy - Ey * Ey
    with np.errstate(invalid="ignore", divide="ignore"):
        c = (Exy - Ex * Ey) / np.sqrt(vx * vy)
    c[~np.isfinite(c) | (vx <= 0) | (vy <= 0)] = np.nan
    return c


def adf_tstat(s):
    """ADF test (constant + 1 lag): ds_t = a + b*s_{t-1} + c*ds_{t-1}. Return t(b)."""
    ds = np.diff(s)
    dy = ds[1:]
    lvl = s[1:-1]
    lag = ds[:-1]
    n = len(dy)
    if n < 30:
        return np.nan
    X = np.empty((n, 3))
    X[:, 0] = 1.0
    X[:, 1] = lvl
    X[:, 2] = lag
    XtX = X.T @ X
    try:
        XtXi = np.linalg.inv(XtX)
    except np.linalg.LinAlgError:
        return np.nan
    Xty = X.T @ dy
    b = XtXi @ Xty
    resid = dy - X @ b
    s2 = float(resid @ resid) / (n - 3)
    var_b1 = s2 * XtXi[1, 1]
    if var_b1 <= 0:
        return np.nan
    return float(b[1] / np.sqrt(var_b1))


def build_adf_masks(s):
    """Daily (00:00 UTC close) ADF on trailing 720h / 1440h of simple log-ratio spread.
    Returns (mask30, mask60) bool hourly arrays + arrays of daily t-stat (for diagnostics)."""
    out = {}
    for L, key in ((720, "adf30"), (1440, "adf60")):
        # bar index i whose close time is a UTC midnight
        i0 = B_EVAL0 - 1  # bar 23:00 2019-12-31 closes at 2020-01-01 00:00
        idxs = np.arange(i0, N - 1, 24)
        flag = np.zeros(len(idxs), bool)
        ts = np.full(len(idxs), np.nan)
        for q, i in enumerate(idxs):
            if i - L + 1 < 0:
                continue
            window = s[i - L + 1: i + 1]
            if not np.all(np.isfinite(window)):
                continue
            t = adf_tstat(window)
            ts[q] = t
            flag[q] = np.isfinite(t) and t < ADF_CV
        mask = np.zeros(N, bool)
        for q, i in enumerate(idxs):
            mask[i: min(i + 24, N)] = flag[q]
        out[key] = (mask, idxs, ts)
    return out


def main():
    opens, closes, valid = load_hourly()
    opens_ff = np.where(valid, opens, np.nan)
    closes_ff = ffill_2d(closes)
    # before first valid bar: NaN already (ffill does not backfill)

    listed = np.array([int(np.argmax(valid[k])) for k in range(10)])
    print("listed idx", listed, [str(IDX[i]) for i in listed])

    # hourly funding -> per-hour fraction array per symbol
    fund = pd.read_csv(ROOT / "research/alt-external-signals/data/panel_funding.csv",
                       usecols=["symbol", "date", "fund_day_pct"])
    fund = fund[fund.symbol.isin(SYMBOLS)]
    fund_hour = np.zeros((10, N))
    fund_cov = np.zeros((10, N), bool)
    day_str = pd.Series(IDX).dt.strftime("%Y-%m-%d").to_numpy()
    for k, s in enumerate(SYMBOLS):
        f = fund[fund.symbol == s].set_index("date")["fund_day_pct"] / 100.0  # fraction/day
        v = pd.Series(day_str).map(f).to_numpy(float)
        ok = np.isfinite(v)
        fund_hour[k] = np.where(ok, v, 0.0) / 24.0
        fund_cov[k] = ok
    print("funding coverage days per sym", {s: int(fund_cov[k].sum() / 24) for k, s in enumerate(SYMBOLS)})

    z_all = np.full((45, 10, N), np.nan, np.float32)   # 45 pairs x (2 models x 5 windows) x N
    masks = np.zeros((45, 5, N), bool)                  # all / corr30 / corr60 / adf30 / adf60
    Fpref = np.zeros((45, N + 1), np.float64)           # prefix sum of 0.5*(hB - hA) hourly funding (dir=+1 = long A short B)
    eval_start = np.zeros(45, np.int64)

    diag_rows = []
    for p, (ia, ib) in enumerate(PAIRS):
        x = np.log(closes_ff[ia]); y = np.log(closes_ff[ib])
        for mi, m in enumerate(MODELS):
            for wi, w in enumerate(WINDOWS):
                z = z_ratio(x, y, w) if m == "ratio" else z_beta(x, y, w)
                z_all[p, mi * 5 + wi] = z
        # returns for corr
        rx = np.diff(np.log(closes_ff[ia]), prepend=np.log(closes_ff[ia, 0]))
        ry = np.diff(np.log(closes_ff[ib]), prepend=np.log(closes_ff[ib, 0]))
        # Where price is NaN (pre-listing) return is NaN -> keep NaN so rolling min_periods fails
        rx[~np.isfinite(rx)] = np.nan
        ry[~np.isfinite(ry)] = np.nan
        c30 = roll_corr(rx, ry, 720)
        c60 = roll_corr(rx, ry, 1440)
        masks[p, 0] = True
        masks[p, 1] = np.nan_to_num(c30, nan=-1.0) >= CORR_THR
        masks[p, 2] = np.nan_to_num(c60, nan=-1.0) >= CORR_THR
        s_simple = y - x
        adf = build_adf_masks(s_simple)
        masks[p, 3] = adf["adf30"][0]
        masks[p, 4] = adf["adf60"][0]

        # funding prefix (dir=+1 => long A short B): per hour pnl = 0.5*(hB - hA)
        # only apply when both legs have funding data for that hour
        both = fund_cov[ia] & fund_cov[ib]
        fh = np.where(both, 0.5 * (fund_hour[ib] - fund_hour[ia]), 0.0)
        Fpref[p, 1:] = np.cumsum(fh)

        es = max(B_EVAL0, int(listed[ia]), int(listed[ib]))
        eval_start[p] = es

        # ---- pair diagnostics
        valid_win = slice(es, N)
        rr_a = np.diff(np.log(closes_ff[ia, valid_win]), prepend=np.log(closes_ff[ia, es]))
        rr_b = np.diff(np.log(closes_ff[ib, valid_win]), prepend=np.log(closes_ff[ib, es]))
        full_corr = float(np.corrcoef(rr_a, rr_b)[0, 1])
        # full-sample ADF t on simple log-ratio
        t_full = adf_tstat(s_simple[es:N])
        # AR(1) half life on beta-residual (W=240) and simple spread
        sp = s_simple[es:N]
        sp = sp[np.isfinite(sp)]
        d = np.diff(sp)
        rho = np.corrcoef(sp[:-1], sp[1:])[0, 1]
        hl_h = float(-np.log(2) / np.log(max(rho, 1e-6))) if 0 < rho < 1 else np.nan
        frac_c30 = float(masks[p, 1, es:N].mean())
        frac_c60 = float(masks[p, 2, es:N].mean())
        frac_a30 = float(masks[p, 3, es:N].mean())
        frac_a60 = float(masks[p, 4, es:N].mean())
        # full-sample hedge beta (log levels)
        bb = np.polyfit(x[es:N], y[es:N], 1)
        diag_rows.append(dict(pair=PAIR_NAMES[p], a=SYMBOLS[ia], b=SYMBOLS[ib],
                              start=str(IDX[es]), full_corr_h=full_corr,
                              adf_t_full=t_full, ar1_rho=float(rho), half_life_h_spread=hl_h,
                              hedge_beta_full=float(bb[0]),
                              frac_corr30=frac_c30, frac_corr60=frac_c60,
                              frac_adf30=frac_a30, frac_adf60=frac_a60))
        print(f"{PAIR_NAMES[p]:9s} start {IDX[es].date()} corr {full_corr:+.2f} adf_t {t_full:+.2f} "
              f"half-life {hl_h:7.1f}h  pass c30 {frac_c30:.2f} c60 {frac_c60:.2f} a30 {frac_a30:.2f} a60 {frac_a60:.2f}")

    pd.DataFrame(diag_rows).to_csv(RES / "pair_diagnostics.csv", index=False)

    np.savez(RES / "prep.npz",
             grid=GRID, opens=opens, closes=closes, valid=valid, closes_ff=closes_ff,
             listed=listed, z_all=z_all, masks=masks, Fpref=Fpref, eval_start=eval_start,
             B_EVAL0=B_EVAL0, B_H1END=B_H1END, B_H2END=B_H2END, N=N,
             pairs=np.array(PAIRS), windows=np.array(WINDOWS))
    meta = dict(N=N, t0=str(T0), t_end=str(T_END), eval0=str(EVAL0), h1_end=str(H1_END), h2_end=str(H2_END),
                B_EVAL0=B_EVAL0, B_H1END=B_H1END, B_H2END=B_H2END,
                symbols=SYMBOLS, pairs=PAIR_NAMES, windows=WINDOWS, models=MODELS,
                adf_cv=ADF_CV, corr_thr=CORR_THR)
    (RES / "prep_meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1))
    print("saved prep.npz")


if __name__ == "__main__":
    main()
