"""Library for the independent wave turning-point study (report: ../reports/wave_turning_point_prediction.md,
pre-registration: ../reports/wave_prediction_prereg.md).

Nothing here touches the V7 trading engine. Pure stdlib.

Pieces
  Market        frozen OHLCV + indicators + MVRV + pivot set for one coin and one pivot definition
  Trainer       everything a model may learn, rebuilt every 180 days from waves CONFIRMED before the fold
  predict()     one model, one origin -> level (the undamped target price) or None (abstain)
  run         walk-forward evaluation of every model on the E1 (one origin per wave) and E2 (weekly) sets
  metrics / bootstrap / BH FDR helpers
"""
import bisect
import json
import math
import pathlib
import random
import statistics as st

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parents[1]
END = "2026-12-09"
MIN_TRAIN_DAYS = 730          # ~2 years before the first prediction
RETRAIN_DAYS = 180
MIN_WAVES = 20                # per direction, before a learned model may speak
KNN_K = 25
BOOT_B = 2000
SEED = 20261211

SEGMENTS = {
    "BTC": [("Bitstamp_BTCUSD_1d", "2011-08-18", "2017-08-16"),
            ("Binance_BTCUSDT_1d", "2017-08-17", END)],
    "ETH": [("CMC_ETHUSD_1d", "2015-08-07", "2017-08-16"),
            ("Binance_ETHUSDT_1d", "2017-08-17", END)],
}
PIVOT_DEFS = {
    "ATR2.5": ("atr", 2.5),
    "ATR3.5": ("atr", 3.5),
    "PCT10": ("pct", 0.10),
    "PCT15": ("pct", 0.15),
}
BINANCE_START = "2017-08-17"


def configure_live_end(end):
    """Explicit opt-in for live runs; historical research keeps its frozen default."""
    global END
    END = end
    for coin, segments in SEGMENTS.items():
        name, start, _ = segments[-1]
        SEGMENTS[coin] = segments[:-1] + [(name, start, end)]
    RATIO_CACHE.clear()
    TRAIN_CACHE.clear()


# ------------------------------------------------------------------ data
def find_data_dir():
    import os
    cands = []
    if os.environ.get("EPE_DATA_DIR"):
        cands.append(pathlib.Path(os.environ["EPE_DATA_DIR"]))
    cands += [HERE / "data" / "alltime", REPO / "data" / "alltime",
              REPO.parent / "work" / "backtest-sim" / "data" / "alltime"]
    for c in cands:
        if (c / "Binance_BTCUSDT_1d.json").exists():
            return c
    raise SystemExit("data/alltime not found; run alltime_fetch.py or set EPE_DATA_DIR")


DATA = find_data_dir()


def load_json(p):
    return json.loads(pathlib.Path(p).read_text())


def load_bars(coin):
    bars = {}
    for fname, s0, s1 in SEGMENTS[coin]:
        src = {r["day"]: r for r in load_json(DATA / (fname + ".json"))}
        for d in sorted(x for x in src if s0 <= x <= s1):
            if d in bars:
                raise ValueError("duplicate %s %s" % (coin, d))
            bars[d] = src[d]
    return bars, sorted(bars)


def load_mvrv(coin):
    p = REPO / "market-data-v42" / ("%s_mvrv_verified.json" % coin)
    if not p.exists():
        return {}
    d = load_json(p)
    return {k: float(v) for k, v in (d.get("values") or {}).items() if v is not None}


# ------------------------------------------------------------- indicators
def sma(vals, n):
    out, s = [], 0.0
    for i, v in enumerate(vals):
        s += v
        if i >= n:
            s -= vals[i - n]
        out.append(s / n if i >= n - 1 else None)
    return out


def rsi_wilder(vals, n=14):
    out = [None] * len(vals)
    if len(vals) <= n:
        return out
    gain = loss = 0.0
    for i in range(1, n + 1):
        ch = vals[i] - vals[i - 1]
        gain += max(ch, 0.0)
        loss += max(-ch, 0.0)
    ag, al = gain / n, loss / n
    out[n] = 100.0 if al == 0 else 100.0 - 100.0 / (1.0 + ag / al)
    for i in range(n + 1, len(vals)):
        ch = vals[i] - vals[i - 1]
        ag = (ag * (n - 1) + max(ch, 0.0)) / n
        al = (al * (n - 1) + max(-ch, 0.0)) / n
        out[i] = 100.0 if al == 0 else 100.0 - 100.0 / (1.0 + ag / al)
    return out


def atr_wilder(h, l, c, n=14):
    N = len(c)
    out = [None] * N
    if N <= n:
        return out
    trs = [h[0] - l[0]]
    for i in range(1, N):
        pc = c[i - 1]
        trs.append(max(h[i] - l[i], abs(h[i] - pc), abs(l[i] - pc)))
    a = st.mean(trs[1:n + 1])
    out[n] = a
    for i in range(n + 1, N):
        a = (a * (n - 1) + trs[i]) / n
        out[i] = a
    return out


# ---------------------------------------------------------------- pivots
def detect_pivots(h, l, c, atr, kind, param):
    """Causal ZigZag. A pivot at index p is only CONFIRMED at index q > p where the close has
    retraced more than the threshold from the running extreme. Returns a list of
    {pi, ci, type, price} in confirmation order (types alternate)."""
    n = len(c)
    piv = []
    state = "up"
    ext_i, ext_p = 0, h[0]
    for i in range(n):
        thr = param if kind == "pct" else (param * atr[i] if atr[i] is not None else None)
        if thr is None:
            continue
        if state == "up":
            if h[i] >= ext_p:
                ext_i, ext_p = i, h[i]
            thr_now = param * ext_p if kind == "pct" else thr
            # a pivot is only confirmed at least one bar AFTER it formed (prereg: t_confirm > t_pivot)
            if i > ext_i and c[i] <= ext_p - thr_now:
                piv.append(dict(pi=ext_i, ci=i, type="high", price=ext_p))
                state = "down"
                j = min(range(ext_i + 1, i + 1), key=lambda k: l[k])
                ext_i, ext_p = j, l[j]
        else:
            if l[i] <= ext_p:
                ext_i, ext_p = i, l[i]
            thr_now = param * ext_p if kind == "pct" else thr
            if i > ext_i and c[i] >= ext_p + thr_now:
                piv.append(dict(pi=ext_i, ci=i, type="low", price=ext_p))
                state = "up"
                j = max(range(ext_i + 1, i + 1), key=lambda k: h[k])
                ext_i, ext_p = j, h[j]
    return piv


# --------------------------------------------------------------- market
class Market:
    def __init__(self, coin):
        self.coin = coin
        self.bars, self.days = load_bars(coin)
        self.n = len(self.days)
        self.o = [self.bars[d]["o"] for d in self.days]
        self.h = [self.bars[d]["h"] for d in self.days]
        self.l = [self.bars[d]["l"] for d in self.days]
        self.c = [self.bars[d]["c"] for d in self.days]
        self.v = [self.bars[d].get("v", 0.0) or 0.0 for d in self.days]
        self.atr = atr_wilder(self.h, self.l, self.c, 14)
        self.sma20 = sma(self.c, 20)
        self.sma50 = sma(self.c, 50)
        self.sma200 = sma(self.c, 200)
        self.sma1400 = sma(self.c, 1400)
        self.rsi = rsi_wilder(self.c, 14)
        self.mvrv = load_mvrv(coin)
        self.idx = {d: i for i, d in enumerate(self.days)}
        # 200-day Bollinger (population sd, k=2)
        self.bb_u, self.bb_l = [None] * self.n, [None] * self.n
        for i in range(199, self.n):
            w = self.c[i - 199:i + 1]
            m = st.mean(w)
            sd = st.pstdev(w)
            self.bb_u[i], self.bb_l[i] = m + 2 * sd, m - 2 * sd
        # rolling medians used by the features (90 days)
        self.atr_med90, self.atr_mad90 = [None] * self.n, [None] * self.n
        for i in range(89, self.n):
            w = [x for x in self.atr[i - 89:i + 1] if x is not None]
            if len(w) >= 60:
                m = st.median(w)
                self.atr_med90[i] = m
                self.atr_mad90[i] = st.median([abs(x - m) for x in w]) or 1e-12
        self.pivots = {}
        self._price_by_day = {d: self.c[self.idx[d]] for d in self.days}

    def pivot_set(self, name):
        if name in self.pivots:
            return self.pivots[name]
        kind, param = PIVOT_DEFS[name]
        self.pivots[name] = detect_pivots(self.h, self.l, self.c, self.atr, kind, param)
        return self.pivots[name]

    def mvrv_at(self, i, lag=0):
        d = self.days[i]
        if d in self.mvrv:
            return self.mvrv[d], 0
        j = self.idx.get(d)
        for k in range(1, 4):
            if j - k >= 0 and self.days[j - k] in self.mvrv:
                return self.mvrv[self.days[j - k]], k
        return None, None


RATIO_CACHE = {}


def ratio_series():
    """ETH/BTC daily close ratio (both coins on the same day)."""
    if "v" in RATIO_CACHE:
        return RATIO_CACHE["v"]
    bb, bd = load_bars("BTC")
    eb, ed = load_bars("ETH")
    common = sorted(set(bd) & set(ed))
    r = {}
    for d in common:
        if bb[d]["c"] > 0:
            r[d] = eb[d]["c"] / bb[d]["c"]
    RATIO_CACHE["v"] = r
    return r


def ratio_features(market):
    """log ratio z-score against its own 90-day median (causal). ETH: positive = ETH rich."""
    r = ratio_series()
    days = market.days
    logr = [math.log(r[d]) if d in r and r[d] > 0 else None for d in days]
    out = [None] * len(days)
    for i in range(89, len(days)):
        w = [x for x in logr[i - 89:i + 1] if x is not None]
        if len(w) < 60 or logr[i] is None:
            continue
        m = st.median(w)
        mad = st.median([abs(x - m) for x in w]) or 1e-6
        out[i] = (logr[i] - m) / mad
    return out


# -------------------------------------------------------------- features
FEATS = ("dir", "progress", "atr_pct", "atr_z", "rsi", "d20", "d50", "d200", "ext_gap",
         "days_since", "vol_z", "ratio_z")


def _clip(x, lo, hi):
    return max(lo, min(hi, x))


class Features:
    """Causal feature vectors for every trading day of one Market/pivot definition."""

    def __init__(self, mkt, pname):
        self.mkt = mkt
        self.pname = pname
        self.piv = mkt.pivot_set(pname)
        self.ci = [p["ci"] for p in self.piv]
        n = mkt.n
        self.rows = [None] * n
        self.last = [None] * n          # index into self.piv of the last confirmed pivot
        ratio_raw = ratio_features(mkt)
        ratio_z = [(-x if x is not None else None) if mkt.coin == "BTC" else x for x in ratio_raw]
        # running extreme since the last confirmed pivot, and progress
        k = -1
        run_ext = None
        for i in range(n):
            while k + 1 < len(self.piv) and self.ci[k + 1] <= i:
                k += 1
            if k < 0:
                continue
            self.last[i] = k
            p = self.piv[k]
            s = 1 if p["type"] == "low" else -1
            if i == p["ci"]:
                run_ext = mkt.h[i] if s > 0 else mkt.l[i]
            else:
                run_ext = max(run_ext, mkt.h[i]) if s > 0 else min(run_ext, mkt.l[i])
            a = mkt.atr[i]
            if a is None or a <= 0:
                continue
            P = mkt.c[i]
            v = 0.0
            if i >= 20:
                vv = [x for x in mkt.v[i - 20:i] if x > 0]
                v = math.log(mkt.v[i] / st.mean(vv)) if vv and mkt.v[i] > 0 else 0.0
            self.rows[i] = dict(
                dir=float(s),
                progress=s * (P - p["price"]) / a,
                atr_pct=a / P,
                atr_z=((a - mkt.atr_med90[i]) / mkt.atr_mad90[i]) if mkt.atr_med90[i] else 0.0,
                rsi=((mkt.rsi[i] - 50.0) / 50.0) if mkt.rsi[i] is not None else 0.0,
                d20=_clip((P - mkt.sma20[i]) / a, -8, 8) if mkt.sma20[i] else 0.0,
                d50=_clip((P - mkt.sma50[i]) / a, -8, 8) if mkt.sma50[i] else 0.0,
                d200=_clip((P - mkt.sma200[i]) / a, -8, 8) if mkt.sma200[i] else 0.0,
                ext_gap=_clip(s * (run_ext - P) / a, 0, 20),
                days_since=(i - p["ci"]) / 30.0,
                vol_z=_clip(v, -3, 3),
                ratio_z=_clip(ratio_z[i] if ratio_z[i] is not None else 0.0, -5, 5),
                run_ext=run_ext,
            )

    def at(self, i):
        return self.rows[i]

    def last_pivot(self, i):
        return self.last[i]


# ------------------------------------------------------------ walk-forward
class Trainer:
    """Everything learned from waves confirmed STRICTLY before `cutoff` (an index)."""

    def __init__(self, mkt, feat, cutoff):
        self.mkt = mkt
        self.feat = feat
        self.cutoff = cutoff
        piv = feat.piv
        self.samples = []          # weekly origins inside completed waves
        for k in range(len(piv) - 1):
            b, t = piv[k], piv[k + 1]
            if t["ci"] >= cutoff:
                break
            if b["ci"] + 1 >= t["ci"]:
                continue
            s = 1 if b["type"] == "low" else -1
            for i in range(b["ci"] + 1, t["ci"], 7):
                f = feat.at(i)
                if f is None:
                    continue
                self.samples.append(dict(
                    i=i, s=s, f=f, target=t["price"], tgt_pi=t["pi"], base=b["price"],
                    logret=math.log(t["price"] / mkt.c[i]),
                    atr_gap=s * (t["price"] - mkt.c[i]) / mkt.atr[i],
                    overshoot=s * (t["price"] - f["run_ext"]) / mkt.atr[i],
                    bars_to=t["pi"] - i))
        # completed waves only (for wave-shape statistics)
        self.waves = []
        for k in range(len(piv) - 1):
            b, t = piv[k], piv[k + 1]
            if t["ci"] >= cutoff:
                break
            s = 1 if b["type"] == "low" else -1
            prev = piv[k - 1] if k > 0 else None
            self.waves.append(dict(s=s, base=b["price"], target=t["price"],
                                   size=s * (t["price"] - b["price"]),
                                   prev_range=abs(b["price"] - prev["price"]) if prev else None,
                                   bars=t["pi"] - b["pi"], type=t["type"]))
        self.by_dir = {}
        for s in (1, -1):
            ss = [x for x in self.samples if x["s"] == s]
            ww = [w for w in self.waves if w["s"] == s]
            if not ss:
                self.by_dir[s] = None
                continue
            fills = [w["prev_range"] / w["size"] for w in ww
                     if w["prev_range"] and w["size"] and w["prev_range"] > 0]
            self.by_dir[s] = dict(
                n_samples=len(ss), n_waves=len(ww),
                atr_mean=st.mean([x["atr_gap"] for x in ss]),
                over_med=st.median([x["overshoot"] for x in ss]),
                over_mean=st.mean([x["overshoot"] for x in ss]),
                h_hat=st.median([x["bars_to"] for x in ss]),
                logret_med=st.median([x["logret"] for x in ss]),
                ext_ratio=st.median(fills) if fills else 1.0,
                last_wave_sizes=[w["size"] for w in ww[-5:]],
                progress_edges=(st.quantiles([x["f"]["progress"] for x in ss], n=5)
                                if len(ss) >= 10 else None),
                mvrv_med=self._mvrv_median(ww, s),
                ok=len(ww) >= MIN_WAVES)
        # KNN matrix
        self.knn = {}
        for s in (1, -1):
            ss = [x for x in self.samples if x["s"] == s]
            if len(ss) < 30:
                self.knn[s] = None
                continue
            X = [[x["f"][k] for k in FEATS] for x in ss]
            med = [st.median([row[j] for row in X]) for j in range(len(FEATS))]
            iqr = []
            for j in range(len(FEATS)):
                col = sorted(row[j] for row in X)
                q1 = col[int(0.25 * (len(col) - 1))]
                q3 = col[int(0.75 * (len(col) - 1))]
                iqr.append((q3 - q1) or 1.0)
            Z = [[(row[j] - med[j]) / iqr[j] for j in range(len(FEATS))] for row in X]
            self.knn[s] = dict(Z=Z, y=[x["logret"] for x in ss], med=med, iqr=iqr)

    def _mvrv_median(self, waves, s):
        vals = []
        want = "high" if s > 0 else "low"
        for p in self.feat.piv:
            if p["ci"] >= self.cutoff:
                break
            if p["type"] != want:
                continue
            v, _ = self.mkt.mvrv_at(p["pi"])
            if v is not None:
                vals.append(v)
        return st.median(vals) if len(vals) >= MIN_WAVES else None

    def knn_predict(self, s, f):
        kd = self.knn.get(s)
        if kd is None or len(kd["Z"]) < 30:
            return None
        z = [(f[k] - kd["med"][j]) / kd["iqr"][j] for j, k in enumerate(FEATS)]
        d = [(sum((a - b) ** 2 for a, b in zip(z, row)), y) for row, y in zip(kd["Z"], kd["y"])]
        d.sort()
        yy = [y for _, y in d[:KNN_K]]
        return st.median(yy)

    def logret_bucket(self, s, progress):
        stt = self.by_dir.get(s)
        if not stt or not stt["progress_edges"]:
            return None
        ss = [x for x in self.samples if x["s"] == s]
        edges = stt["progress_edges"]
        b = 0
        while b < len(edges) and progress > edges[b]:
            b += 1
        vals = [x["logret"] for x in ss
                if (b == 0 or x["f"]["progress"] > edges[b - 1])
                and (b == len(edges) or x["f"]["progress"] <= edges[b])]
        return st.median(vals) if len(vals) >= 10 else None


TRAIN_CACHE = {}


def trainer_for(mkt, feat, name, origin_i):
    if origin_i < MIN_TRAIN_DAYS:
        return None
    b = MIN_TRAIN_DAYS + ((origin_i - MIN_TRAIN_DAYS) // RETRAIN_DAYS) * RETRAIN_DAYS
    key = (mkt.coin, name, b)
    if key not in TRAIN_CACHE:
        TRAIN_CACHE[key] = Trainer(mkt, feat, b)
    return TRAIN_CACHE[key]


# ------------------------------------------------------------- predictors
def predict(name, i, mkt, feat, tr):
    """Returns (level, eligible_reason) with level the UNDAMPED target price, or (None, reason)."""
    f = feat.at(i)
    if f is None:
        return None, "no_pivot_or_atr"
    k = feat.last_pivot(i)
    piv = feat.piv
    if k is None or k + 1 >= len(piv):
        return None, "no_next_pivot"
    s = int(f["dir"])
    P = mkt.c[i]
    a = mkt.atr[i]
    base = piv[k]["price"]
    last_of_type = None
    for j in range(k, -1, -1):
        if piv[j]["type"] == ("high" if s > 0 else "low"):
            last_of_type = piv[j]
            break

    if name == "b_rw":
        return P, "ok"
    if name == "b_run":
        return f["run_ext"], "ok"
    if name == "b_lastwave":
        if k == 0:
            return None, "no_prev_pivot"
        prev = piv[k - 1]
        return base + s * abs(base - prev["price"]), "ok"

    if tr is None:
        return None, "no_trainer"
    stt = tr.by_dir.get(s)
    if not stt or not stt["ok"]:
        return None, "train_too_small"

    if name == "b_atrmean":
        return P + s * stt["atr_mean"] * a, "ok"
    if name == "m_atr_ext":
        return f["run_ext"] + s * stt["over_med"] * a, "ok"
    if name == "m_knn":
        lr = tr.knn_predict(s, f)
        return (P * math.exp(lr), "ok") if lr is not None else (None, "knn_too_small")
    if name == "m_logret":
        lr = tr.logret_bucket(s, f["progress"])
        return (P * math.exp(lr), "ok") if lr is not None else (None, "bucket_empty")
    if name == "m_fib":
        if k == 0:
            return None, "no_prev_pivot"
        rng = abs(base - piv[k - 1]["price"])
        if rng <= 0:
            return None, "zero_range"
        return base + s * stt["ext_ratio"] * rng, "ok"
    if name == "m_ma":
        if s > 0:
            ma = mkt.sma50[i]
            ref = mkt.sma50
        else:
            ma = mkt.sma200[i]
            ref = mkt.sma200
        if ma is None:
            return None, "ma_missing"
        slope = (ref[i] - ref[i - 20]) / 20.0 if i >= 20 and ref[i - 20] is not None else 0.0
        return ma + slope * stt["h_hat"], "ok"
    if name == "m_bb200":
        band = mkt.bb_u[i] if s > 0 else mkt.bb_l[i]
        return (band, "ok") if band is not None else (None, "bb_missing")
    if name == "m_sma200w":
        if s > 0:
            return None, "weekly_ma_only_bottom"
        return (mkt.sma1400[i], "ok") if mkt.sma1400[i] is not None else (None, "sma1400_missing")
    if name == "m_mvrv":
        mv, lag = mkt.mvrv_at(i)
        q = stt["mvrv_med"]
        if mv is None or q is None or mv <= 0:
            return None, "mvrv_missing"
        return (P / mv) * q, "ok"
    if name == "m_ratio":
        r = ratio_series()
        days = mkt.days
        logr = [math.log(r[d]) for d in days[max(0, i - 89):i + 1] if d in r]
        if len(logr) < 60 or days[i] not in r:
            return None, "ratio_missing"
        med = st.median(logr)
        cur = math.log(r[days[i]])
        adj = math.exp(med - cur) if mkt.coin == "ETH" else math.exp(cur - med)
        return P * adj, "ok"
    if name == "m_volprof":
        return volprof(mkt, i, s)
    raise KeyError(name)


def volprof(mkt, i, s):
    """Nearest high-volume price node (approximated from daily OHLCV) in the leg direction."""
    if i < 180 or mkt.days[i] < BINANCE_START:
        return None, "volprof_binance_only"
    lo, hi = mkt.c[i], mkt.c[i]
    for j in range(i - 179, i + 1):
        lo, hi = min(lo, mkt.l[j]), max(hi, mkt.h[j])
    if lo <= 0 or hi <= lo:
        return None, "volprof_no_range"
    width = hi * 0.005
    nb = max(1, min(400, int((hi - lo) / width) + 1))
    width = (hi - lo) / nb
    bins = [0.0] * nb
    for j in range(i - 179, i + 1):
        v = mkt.v[j]
        if v <= 0:
            continue
        a = int((mkt.l[j] - lo) / width)
        b = int((mkt.h[j] - lo) / width)
        if b < a:
            a, b = b, a
        share = v / (b - a + 1)
        for k in range(max(0, a), min(nb - 1, b) + 1):
            bins[k] += share
    P = mkt.c[i]
    if s > 0:
        cand = [(bins[k], lo + (k + 0.5) * width) for k in range(nb)
                if lo + (k + 0.5) * width > P * 1.002]
        if not cand:
            return None, "volprof_no_node_above"
    else:
        cand = [(bins[k], lo + (k + 0.5) * width) for k in range(nb)
                if lo + (k + 0.5) * width < P * 0.998]
        if not cand:
            return None, "volprof_no_node_below"
    best = max(cand, key=lambda x: x[0])
    return best[1], "ok"


def damp_level(P, level, d):
    if level is None or level <= 0 or P <= 0:
        return None
    return P * math.exp(d * math.log(level / P))


# ---------------------------------------------------------------- metrics
def abs_errors(preds, actuals):
    return [abs(p - a) for p, a in zip(preds, actuals)]


def summarize(preds, actuals, atrs):
    n = len(preds)
    if n == 0:
        return dict(n=0)
    err = [abs(p - a) for p, a in zip(preds, actuals)]
    rel = [abs(p / a - 1.0) for p, a in zip(preds, actuals)]
    atr_e = [e / a for e, a in zip(err, atrs) if a]
    return dict(n=n, mae=st.mean(err), mape=st.mean(rel) * 100.0,
                atr_err=st.mean(atr_e) if atr_e else None,
                hit1=100.0 * sum(1 for x in rel if x <= 0.01) / n,
                hit3=100.0 * sum(1 for x in rel if x <= 0.03) / n,
                hit5=100.0 * sum(1 for x in rel if x <= 0.05) / n,
                bias=st.mean([p / a - 1.0 for p, a in zip(preds, actuals)]) * 100.0)


def binom_p(k, n):
    """Two-sided binomial test against 0.5 (normal approximation, continuity not applied)."""
    if n < 10:
        return None
    z = (k / n - 0.5) / math.sqrt(0.25 / n)
    return 2 * (1 - _phi(abs(z)))


def mcnemar_p(b, c):
    """Two-sided McNemar test (normal approximation) on discordant pairs b and c."""
    n = b + c
    if n < 10:
        return None
    z = (abs(b - c) - 1) / math.sqrt(n)
    return 2 * (1 - _phi(max(0.0, z)))


def _phi(x):
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def boot_ci(vals, B=BOOT_B, block=None, seed=SEED, alpha=0.05):
    if not vals:
        return None
    rng = random.Random(seed)
    n = len(vals)
    means = []
    if block:
        nb = int(math.ceil(n / block))
        for _ in range(B):
            start = rng.randrange(n)
            s = []
            for k in range(nb):
                for j in range(block):
                    s.append(vals[(start + k * block + j) % n])
            means.append(st.mean(s[:n]))
    else:
        for _ in range(B):
            means.append(st.mean([vals[rng.randrange(n)] for _ in range(n)]))
    means.sort()
    return dict(mean=st.mean(vals), lo=means[int(alpha / 2 * B)],
                hi=means[int((1 - alpha / 2) * B) - 1])


def boot_p_better(model_err, base_err, B=BOOT_B, block=None, seed=SEED):
    """One-sided bootstrap p that the model's mean absolute error is LOWER than the baseline's."""
    d = [m - b for m, b in zip(model_err, base_err)]
    if len(d) < 10:
        return None
    rng = random.Random(seed)
    n = len(d)
    ge = 0
    for _ in range(B):
        if block:
            nb = int(math.ceil(n / block))
            start = rng.randrange(n)
            s = []
            for k in range(nb):
                for j in range(block):
                    s.append(d[(start + k * block + j) % n])
            m = st.mean(s[:n])
        else:
            m = st.mean([d[rng.randrange(n)] for _ in range(n)])
        if m >= 0:
            ge += 1
    return (1 + ge) / (B + 1)


def boot_diff_ci(model_err, base_err, B=BOOT_B, block=None, seed=SEED):
    """Paired bootstrap CI for mean(model_err - base_err) (negative = model better)."""
    d = [m - b for m, b in zip(model_err, base_err)]
    return boot_ci(d, B=B, block=block, seed=seed)


def boot_acc_ci(flags, B=BOOT_B, seed=SEED):
    """Bootstrap CI of a hit rate (0/1 list)."""
    if not flags:
        return None
    ci = boot_ci([100.0 * f for f in flags], B=B, seed=seed)
    return dict(mean=ci["mean"], lo=ci["lo"], hi=ci["hi"])


def bh_fdr(pvals):
    """Benjamini-Hochberg q-values, aligned with the input order."""
    idx = [i for i, p in enumerate(pvals) if p is not None]
    m = len(idx)
    q = [None] * len(pvals)
    if not m:
        return q
    order = sorted(idx, key=lambda i: pvals[i])
    prev = 1.0
    for rank in range(m, 0, -1):
        i = order[rank - 1]
        val = min(prev, pvals[i] * m / rank)
        q[i] = val
        prev = val
    return q
