"""Phase 3 — regime-conditional deep research on top of the independent wave study.

Contract: ../reports/phase3_prereg.md (frozen before any outcome was inspected).
Engine under test (V7(E1), market_engine_v43.py, market_confluence_v50.py, dashboard/) is
NOT touched by anything in this file. Pure stdlib.

Layers
  indicators   adx_wilder, rvol, regime rules R1/R2/R3
  Market3      extends wave_prediction_lib.Market with regime + volatility state
  Features3    extends wave_prediction_lib.Features with regime one-hots (ablation only)
  Trainer3     walk-forward trainer: base rates, KNN with feature-subset search
  DirCal       expanding, causal calibration of gap -> P(next turning price above C_t)
  run_spot     long-only spot engine for the V7 baseline and the 12 pre-registered candidates
"""
import bisect
import hashlib
import json
import math
import pathlib
import statistics as st

import wave_prediction_lib as W

LIB_VERSION = "phase3-v2-integrity"

# ---------------------------------------------------------------- constants
REGIMES = {1: "STRONG_UP", 2: "WEAK_UP", 3: "RANGE", 4: "WEAK_DOWN", 5: "STRONG_DOWN"}
REGIME_KO = {1: "① 강한 상승장", 2: "② 약한 상승장", 3: "③ 횡보장", 4: "④ 약한 하락장",
             5: "⑤ 강한 하락장"}
UP_REG = (1, 2)
DOWN_REG = (4, 5)

# the 11 pre-registered calculation methods, plus 4 baselines
METHODS = ["m_knn", "m_logret", "m_atr", "m_fib", "m_ma", "m_bb200", "m_mvrv",
           "m_sma200w", "m_ratio", "m_volprof", "m_ens"]
PRICE_METHODS = METHODS + ["b_rw", "b_run", "b_lastwave", "b_atrmean"]
DIR_MODELS = ["d_state", "d_run", "d_knn"] + ["d_" + m for m in METHODS]

# wave_prediction_lib method names for the 10 primitive methods
LIB_NAME = {"m_knn": "m_knn", "m_logret": "m_logret", "m_atr": "m_atr_ext",
            "m_fib": "m_fib", "m_ma": "m_ma", "m_bb200": "m_bb200", "m_mvrv": "m_mvrv",
            "m_sma200w": "m_sma200w", "m_ratio": "m_ratio", "m_volprof": "m_volprof"}
DAMPS = (1.00, 0.25)
MIN_CELL_WAVES = 20
MIN_CELL_ORIGINS = 30
MIN_REG_SAMPLES = 30

# --------------------------------------------------------------- indicators
def adx_wilder(h, l, c, n=14):
    N = len(c)
    out = [None] * N
    if N < 2 * n + 1:
        return out
    tr = [h[0] - l[0]]
    pdm = [0.0]
    ndm = [0.0]
    for i in range(1, N):
        up = h[i] - h[i - 1]
        dn = l[i - 1] - l[i]
        pdm.append(up if (up > dn and up > 0) else 0.0)
        ndm.append(dn if (dn > up and dn > 0) else 0.0)
        pc = c[i - 1]
        tr.append(max(h[i] - l[i], abs(h[i] - pc), abs(l[i] - pc)))
    atr = sum(tr[1:n + 1])
    ap = sum(pdm[1:n + 1])
    an = sum(ndm[1:n + 1])
    dxs = []
    for i in range(n, N):
        if i > n:
            atr = atr - atr / n + tr[i]
            ap = ap - ap / n + pdm[i]
            an = an - an / n + ndm[i]
        pdi = 100.0 * ap / atr if atr else 0.0
        ndi = 100.0 * an / atr if atr else 0.0
        dxs.append(100.0 * abs(pdi - ndi) / (pdi + ndi) if (pdi + ndi) else 0.0)
    if len(dxs) < n:
        return out
    a = sum(dxs[:n]) / n
    out[2 * n - 1] = a
    for j in range(n, len(dxs)):
        a = (a * (n - 1) + dxs[j]) / n
        out[n + j] = a
    return out


def log_returns(c):
    return [None] + [math.log(c[i] / c[i - 1]) if c[i - 1] > 0 else 0.0
                     for i in range(1, len(c))]


def rolling_std(vals, n):
    out = [None] * len(vals)
    for i in range(n - 1, len(vals)):
        w = [x for x in vals[i - n + 1:i + 1] if x is not None]
        if len(w) >= max(5, n - 3):
            out[i] = st.pstdev(w)
    return out


def rolling_median(vals, n, min_n=None):
    """median of vals[i-n:i] (strictly BEFORE i) — causal by construction."""
    out = [None] * len(vals)
    for i in range(len(vals)):
        w = [x for x in vals[max(0, i - n):i] if x is not None]
        if w and (min_n is None or len(w) >= min_n):
            out[i] = st.median(w)
    return out


# ---------------------------------------------------------------- Market3
class Market3(W.Market):
    def __init__(self, coin, bars=None, days=None):
        if bars is None:
            super().__init__(coin)
        else:
            self._build(coin, bars, days)
        self.adx = adx_wilder(self.h, self.l, self.c, 14)
        lr = log_returns(self.c)
        sd20 = rolling_std(lr, 20)
        self.rvol = [(x * math.sqrt(365.0) if x is not None else None) for x in sd20]
        self.slope50 = [None] * self.n
        self.spread = [None] * self.n
        for i in range(self.n):
            a = self.atr[i]
            if a is None or a <= 0 or self.sma50[i] is None:
                continue
            if i >= 20 and self.sma50[i - 20] is not None:
                self.slope50[i] = (self.sma50[i] - self.sma50[i - 20]) / (20.0 * a)
            if self.sma200[i] is not None:
                self.spread[i] = (self.sma50[i] - self.sma200[i]) / a
        self.regime = self._regimes_r1()
        self.regime2 = self._regimes_r2()
        self.regime3 = self._regimes_r3()
        self.rvol_med365 = rolling_median(self.rvol, 365, min_n=120)

    # --- same construction as wave_prediction_lib.Market, from explicit bars ---
    def _build(self, coin, bars, days):
        self.coin = coin
        self.bars, self.days = bars, days
        self.n = len(days)
        self.o = [bars[d]["o"] for d in days]
        self.h = [bars[d]["h"] for d in days]
        self.l = [bars[d]["l"] for d in days]
        self.c = [bars[d]["c"] for d in days]
        self.v = [bars[d].get("v", 0.0) or 0.0 for d in days]
        self.atr = W.atr_wilder(self.h, self.l, self.c, 14)
        self.sma20 = W.sma(self.c, 20)
        self.sma50 = W.sma(self.c, 50)
        self.sma200 = W.sma(self.c, 200)
        self.sma1400 = W.sma(self.c, 1400)
        self.rsi = W.rsi_wilder(self.c, 14)
        self.mvrv = W.load_mvrv(coin)
        self.idx = {d: i for i, d in enumerate(days)}
        self.bb_u, self.bb_l = [None] * self.n, [None] * self.n
        for i in range(199, self.n):
            w = self.c[i - 199:i + 1]
            mean_ = st.mean(w)
            sd = st.pstdev(w)
            self.bb_u[i], self.bb_l[i] = mean_ + 2 * sd, mean_ - 2 * sd
        self.atr_med90, self.atr_mad90 = [None] * self.n, [None] * self.n
        for i in range(89, self.n):
            w = [x for x in self.atr[i - 89:i + 1] if x is not None]
            if len(w) >= 60:
                med_ = st.median(w)
                self.atr_med90[i] = med_
                self.atr_mad90[i] = st.median([abs(x - med_) for x in w]) or 1e-12
        self.pivots = {}
        self._price_by_day = {d: self.c[self.idx[d]] for d in days}

    def mvrv_at(self, i, lag=1):
        """Conservative publication-delay proxy; use only values 1–3 days old."""
        for k in range(max(1, lag), 4):
            if i >= k and self.days[i-k] in self.mvrv:
                return self.mvrv[self.days[i-k]], k
        return None, None

    # --- R1: MA arrangement + ATR-normalised slope -----------------------
    def _regimes_r1(self):
        out = [None] * self.n
        for i in range(self.n):
            s50, s200, a = self.sma50[i], self.sma200[i], self.atr[i]
            if s50 is None or s200 is None or a is None or a <= 0:
                continue
            up = self.c[i] > s200 and s50 > s200
            dn = self.c[i] < s200 and s50 < s200
            sl = self.slope50[i]
            if up:
                out[i] = 1 if (sl is not None and sl > 0.05) else 2
            elif dn:
                out[i] = 5 if (sl is not None and sl < -0.05) else 4
            else:
                out[i] = 3
        return out

    # --- R2: ADX strength variant ---------------------------------------
    def _regimes_r2(self):
        out = [None] * self.n
        for i in range(self.n):
            s50, s200 = self.sma50[i], self.sma200[i]
            if s50 is None or s200 is None:
                continue
            up = self.c[i] > s200 and s50 > s200
            dn = self.c[i] < s200 and s50 < s200
            strong = self.adx[i] is not None and self.adx[i] >= 25.0
            if up:
                out[i] = 1 if strong else 2
            elif dn:
                out[i] = 5 if strong else 4
            else:
                out[i] = 3
        return out

    # --- R3: confirmed pivot structure (descriptive only) ---------------
    def _regimes_r3(self):
        piv = self.pivot_set("ATR2.5")
        out = [None] * self.n
        k = -1
        for i in range(self.n):
            while k + 1 < len(piv) and piv[k + 1]["ci"] <= i:
                k += 1
            if k < 3:
                continue
            hs = [piv[j]["price"] for j in (k - 1, k - 3)]
            ls = [piv[j]["price"] for j in (k, k - 2)]
            hh, hl = hs[0] > hs[1], ls[0] > ls[1]
            out[i] = 1 if (hh and hl) else 5 if (not hh and not hl) else 3
        return out


# --------------------------------------------------------------- Features3
FEATS3 = tuple(W.FEATS) + ("reg_1", "reg_2", "reg_3", "reg_4", "reg_5", "adx_n", "rvol_n")
GROUPS = {
    "ma": ("d20", "d50", "d200"),
    "momentum": ("rsi", "progress", "days_since"),
    "volatility": ("atr_pct", "atr_z", "vol_z"),
    "structure": ("dir", "ext_gap"),
    "cross": ("ratio_z",),
}
REG_FEATS = ("reg_1", "reg_2", "reg_3", "reg_4", "reg_5", "adx_n", "rvol_n")


class Features3(W.Features):
    def __init__(self, mkt, pname):
        super().__init__(mkt, pname)
        for i, row in enumerate(self.rows):
            if row is None:
                continue
            rg = mkt.regime[i]
            row["regime"] = rg
            for k in range(1, 6):
                row["reg_%d" % k] = 1.0 if rg == k else -1.0
            ad = mkt.adx[i]
            row["adx_n"] = 0.0 if ad is None else max(-2.0, min(2.0, (ad - 25.0) / 25.0))
            rv, rm = mkt.rvol[i], mkt.rvol_med365[i]
            row["rvol_n"] = 0.0 if (rv is None or not rm) else max(-2.0, min(2.0, math.log(rv / rm)))


# --------------------------------------------------------------- Trainer3
class Trainer3(W.Trainer):
    """Adds direction labels and a feature-subset KNN on top of the frozen wave trainer."""

    def __init__(self, mkt, feat, cutoff):
        super().__init__(mkt, feat, cutoff)
        piv = feat.piv
        self.z = {1: None, -1: None}
        # direction labels for every training sample + subset-KNN matrices
        for x in self.samples:
            tgt = x["target"]
            x["y_abs"] = 1 if tgt >= self.mkt.c[x["i"]] else 0
            last_same = self._last_same(piv, x["tgt_pi"])
            x["y_ext"] = None
            x["rb"] = None
            if last_same is not None:
                x["y_ext"] = 1 if (tgt > last_same if x["s"] > 0 else tgt < last_same) else 0
                re_ = x["f"].get("run_ext")
                if re_ is not None:
                    x["rb"] = bool(re_ > last_same) if x["s"] > 0 else bool(re_ < last_same)
        for s in (1, -1):
            ss = [x for x in self.samples if x["s"] == s]
            if len(ss) < 30:
                continue
            X = [[x["f"][k] for k in FEATS3] for x in ss]
            med = [st.median([r[j] for r in X]) for j in range(len(FEATS3))]
            iqr = []
            for j in range(len(FEATS3)):
                col = sorted(r[j] for r in X)
                q1 = col[int(0.25 * (len(col) - 1))]
                q3 = col[int(0.75 * (len(col) - 1))]
                iqr.append((q3 - q1) or 1.0)
            Z = [[(r[j] - med[j]) / iqr[j] for j in range(len(FEATS3))] for r in X]
            self.z[s] = dict(Z=Z, med=med, iqr=iqr,
                             y=[x["logret"] for x in ss],
                             ya=[x["y_abs"] for x in ss],
                             ye=[x["y_ext"] if x["y_ext"] is not None else 0 for x in ss],
                             reg=[x["f"]["regime"] for x in ss])

    @staticmethod
    def _last_same(piv, tgt_pi):
        """price of the most recent pivot of the SAME type as piv[tgt_pi], before it."""
        t = None
        for j in range(len(piv)):
            if piv[j]["pi"] == tgt_pi:
                t = j
                break
        if t is None:
            return None
        want = piv[t]["type"]
        for j in range(t - 1, -1, -1):
            if piv[j]["type"] == want:
                return piv[j]["price"]
        return None

    # --- base rates ------------------------------------------------------
    def base_rates(self, s):
        ss = [x for x in self.samples if x["s"] == s]
        if not ss:
            return dict(p_abs=0.5, p_ext=0.5, n=0)
        ya = [x["y_abs"] for x in ss]
        ye = [x["y_ext"] for x in ss if x["y_ext"] is not None]
        return dict(p_abs=(sum(ya) + 1.0) / (len(ya) + 2.0),
                    p_ext=((sum(ye) + 1.0) / (len(ye) + 2.0)) if ye else 0.5,
                    n=len(ss))

    def run_rule_rate(self, s, broke):
        """Calibrated P(higher high / lower low) for the no-model run-extremum rule."""
        ss = [x for x in self.samples if x["s"] == s and x["rb"] is not None
              and x["y_ext"] is not None]
        grp = [x for x in ss if x["rb"] == broke]
        if len(grp) < 10:
            return None
        return (sum(x["y_ext"] for x in grp) + 1.0) / (len(grp) + 2.0)

    # --- subset KNN ------------------------------------------------------
    def knn_variants(self, s, f, variants, k=W.KNN_K):
        """variants: {name: (feature names tuple, regime filter or None)}.
        Returns {name: (logret_median, p_abs, p_ext, n_neighbors)}."""
        kd = self.z.get(s)
        out = {}
        if not kd or len(kd["Z"]) < 30:
            return {name: None for name in variants}
        z = [(f[k] - kd["med"][j]) / kd["iqr"][j] for j, k in enumerate(FEATS3)]
        for name, (fnames, reg) in variants.items():
            idx = [FEATS3.index(x) for x in fnames]
            pool = range(len(kd["Z"]))
            if reg is not None:
                pool = [j for j in pool if kd["reg"][j] == reg]
                if len(pool) < MIN_REG_SAMPLES:
                    pool = range(len(kd["Z"]))
            d = []
            for j in pool:
                row = kd["Z"][j]
                acc = 0.0
                for c in idx:
                    dv = z[c] - row[c]
                    acc += dv * dv
                d.append((acc, j))
            d.sort()
            nb = d[:k]
            if not nb:
                out[name] = None
                continue
            lr = st.median([kd["y"][j] for _, j in nb])
            pa = (sum(kd["ya"][j] for _, j in nb) + 1.0) / (len(nb) + 2.0)
            pe = (sum(kd["ye"][j] for _, j in nb) + 1.0) / (len(nb) + 2.0)
            out[name] = (lr, pa, pe, len(nb))
        return out


TRAIN_CACHE3 = {}


def trainer3_for(mkt, feat, origin_i):
    if origin_i < W.MIN_TRAIN_DAYS:
        return None
    b = W.MIN_TRAIN_DAYS + ((origin_i - W.MIN_TRAIN_DAYS) // W.RETRAIN_DAYS) * W.RETRAIN_DAYS
    key = (mkt, feat, b)
    if key not in TRAIN_CACHE3:
        TRAIN_CACHE3[key] = Trainer3(mkt, feat, b)
    return TRAIN_CACHE3[key]


# ---------------------------------------------------------------- origins
def origins(feat):
    """E1: one origin per wave (independent, no overlap). E2: every 7 days (secondary)."""
    piv = feat.piv
    e1, e2 = [], []
    for k in range(len(piv) - 1):
        i = piv[k]["ci"] + 1
        if i >= len(feat.rows) - 1:
            continue
        if feat.last_pivot(i) != k or feat.at(i) is None:
            continue
        e1.append((i, k))
    for i in range(W.MIN_TRAIN_DAYS, len(feat.rows) - 1, 7):
        k = feat.last_pivot(i)
        if k is None or k + 1 >= len(piv) or feat.at(i) is None:
            continue
        e2.append((i, k))
    return e1, e2


def origin_ctx(mkt, feat, i, k):
    piv = feat.piv
    s = 1 if piv[k]["type"] == "low" else -1
    last_same = None
    for j in range(k, -1, -1):
        if piv[j]["type"] == piv[k + 1]["type"]:
            last_same = piv[j]["price"]
            break
    return dict(i=i, k=k, s=s, P=mkt.c[i], atr=mkt.atr[i], target=piv[k + 1]["price"],
                target_ci=piv[k + 1]["ci"], target_pi=piv[k + 1]["pi"],
                base=piv[k]["price"], last_same=last_same, day=mkt.days[i],
                regime=mkt.regime[i] or 0)


def ok_level(x):
    return x is not None and math.isfinite(x) and x > 0


def ensemble_level(levels):
    parts = [levels[m] for m in METHODS if m != "m_ens" and ok_level(levels.get(m))]
    return math.exp(st.median([math.log(x) for x in parts])) if len(parts) >= 3 else None


# --------------------------------------------------------- direction calib
GAP_EDGES = (-1.0, -0.25, 0.25, 1.0)


def gap_bucket(gap_atr):
    return bisect.bisect_right(GAP_EDGES, gap_atr)


class DirCal:
    """Expanding, strictly causal calibration: bucket(gap in ATR) -> P(next pivot > C_t)."""

    def __init__(self):
        self.cells = {}

    def p(self, m, gap_atr, fallback):
        d = self.cells.setdefault(m, {})
        b = gap_bucket(gap_atr)
        n, y = d.get(b, (0, 0))
        if n >= 20:
            return (y + 1.0) / (n + 2.0)
        return fallback

    def add(self, m, gap_atr, y):
        d = self.cells.setdefault(m, {})
        n, s = d.get(gap_bucket(gap_atr), (0, 0))
        d[gap_bucket(gap_atr)] = (n + 1, s + y)


# ------------------------------------------------------------------ metrics
def brier(ps, ys):
    return st.mean([(p - y) ** 2 for p, y in zip(ps, ys)]) if ps else None


def ece(ps, ys, bins=10):
    if not ps:
        return None
    tot = len(ps)
    acc = 0.0
    for b in range(bins):
        lo, hi = b / bins, (b + 1) / bins
        idx = [i for i, p in enumerate(ps) if (lo < p <= hi) or (b == 0 and p == 0.0)]
        if not idx:
            continue
        conf = st.mean([ps[i] for i in idx])
        freq = st.mean([ys[i] for i in idx])
        acc += len(idx) / tot * abs(conf - freq)
    return acc


def rel_bins(ps, ys, bins=10):
    rows = []
    for b in range(bins):
        lo, hi = b / bins, (b + 1) / bins
        idx = [i for i, p in enumerate(ps) if (lo < p <= hi) or (b == 0 and p == 0.0)]
        if idx:
            rows.append(dict(lo=lo, hi=hi, n=len(idx), conf=st.mean([ps[i] for i in idx]),
                             freq=st.mean([ys[i] for i in idx])))
    return rows


def summarize_rows(rows):
    """Price + direction summary for one (method, regime) cell."""
    if not rows:
        return dict(n=0)
    s = W.summarize([r["pred"] for r in rows], [r["actual"] for r in rows],
                    [r["atr"] for r in rows])
    s["dir_n"] = len(rows)
    s["acc_abs"] = 100.0 * sum(r["y_abs"] for r in rows) / len(rows)
    s["base_abs"] = 100.0 * sum(r["act_abs"] for r in rows) / len(rows)
    s["brier"] = round(brier([r["p_abs"] for r in rows], [r["y_abs"] for r in rows]), 5)
    ext = [r for r in rows if r["y_ext"] is not None]
    s["ext_n"] = len(ext)
    if ext:
        s["acc_ext"] = 100.0 * sum(r["y_ext"] for r in ext) / len(ext)
        s["brier_ext"] = round(brier([r["p_ext"] for r in ext], [r["y_ext"] for r in ext]), 5)
    s["waves"] = len({r["k"] for r in rows})
    s["regimes"] = len({r["regime"] for r in rows})
    return s


# ------------------------------------------------------------ spot engine
def spot_weights(kind, mkt, i):
    """Pre-registered weight rules evaluated on signal day i (close)."""
    if kind == "w100":
        return 1.0
    if kind == "w75":
        return 0.75
    if kind == "w50":
        return 0.50
    if kind == "w25":
        return 0.25
    raise KeyError(kind)


def run_spot(bars, days, sig, ex, weight, cost):
    """Long-only, single position, stop-free engine.
    sig[i]  enter decision after close of day i -> fill open of i+1
    ex[i]   exit decision after close of day i  -> fill open of i+1
    weight[i] notional weight decided with day i information
    Cost is charged per side on notional: net = (exit/entry)*(1-cost)**2 - 1."""
    n = len(days)
    eq = 1.0
    peak = 1.0
    mdd = 0.0
    curve = {}
    trades = []
    pos = None
    last_exit = None
    in_market = set()
    for j in range(n):
        d = days[j]
        b = bars[d]
        if pos is not None and j > 0 and ex[j - 1]:
            px = b["o"]
            gross = px / pos["entry_px"] - 1.0
            net = (1.0 + gross) * (1.0 - cost) ** 2 - 1.0
            eq *= (1.0 + pos["w"] * net)
            trades.append(dict(signal_day=pos["signal_day"], entry_day=pos["entry_day"],
                               exit_day=d, entry_px=pos["entry_px"], exit_px=px,
                               held=j - pos["entry_i"], gross_pct=gross * 100.0,
                               ret_pct=net * 100.0, w=pos["w"]))
            pos = None
            last_exit = d
        if pos is None and j > 0 and sig[j - 1] and last_exit != d and j < n:
            pos = dict(signal_day=days[j - 1], entry_day=d, entry_i=j, entry_px=b["o"],
                       w=weight[j - 1])
        if pos is not None:
            in_market.add(d)
            mark = eq * (1.0 + pos["w"] * ((1.0 - cost) * b["c"] / pos["entry_px"] - 1.0))
        else:
            mark = eq
        curve[d] = mark
        peak = max(peak, mark)
        mdd = max(mdd, 1.0 - mark / peak)
    if pos is not None:                       # close on the last bar
        px = bars[days[-1]]["c"]
        gross = px / pos["entry_px"] - 1.0
        net = (1.0 + gross) * (1.0 - cost) ** 2 - 1.0
        eq *= (1.0 + pos["w"] * net)
        trades.append(dict(signal_day=pos["signal_day"], entry_day=pos["entry_day"],
                           exit_day=days[-1], entry_px=pos["entry_px"], exit_px=px,
                           held=n - 1 - pos["entry_i"], gross_pct=gross * 100.0,
                           ret_pct=net * 100.0, w=pos["w"]))
        curve[days[-1]] = eq
        peak = max(peak, eq)
        mdd = max(mdd, 1.0 - eq / peak)
    return dict(curve=curve, trades=trades, final=eq, mdd=mdd,
                exposure=len(in_market) / max(1, n), in_market=in_market)


def spot_metrics(res, days, cost):
    tr_ = res["trades"]
    years = len(days) / 365.25
    cagr = (res["final"] ** (1 / years) - 1) if (years > 0 and res["final"] > 0) else None
    cv = [res["curve"][d] for d in days]
    rets = [0.0] + [cv[i] / cv[i - 1] - 1.0 for i in range(1, len(cv))]
    sd = st.stdev(rets) if len(rets) > 2 else 0.0
    sharpe = (st.mean(rets) / sd * math.sqrt(365)) if sd > 0 else None
    calmar = (cagr / res["mdd"]) if (cagr is not None and res["mdd"] > 1e-9) else None
    streak = best = 0
    for t in tr_:
        if t["ret_pct"] <= 0:
            streak += 1
            best = max(best, streak)
        else:
            streak = 0
    yr = {}
    years_seen = sorted({d[:4] for d in days})
    for y in years_seen:
        idx = [i for i, d in enumerate(days) if d[:4] == y]
        base = cv[idx[0] - 1] if idx[0] > 0 else 1.0
        yr[y] = round((cv[idx[-1]] / base - 1.0) * 100.0, 2)
    return dict(total_return_pct=round((res["final"] - 1.0) * 100.0, 2),
                cagr_pct=round(cagr * 100.0, 2) if cagr is not None else None,
                mdd_pct=round(res["mdd"] * 100.0, 2),
                sharpe=round(sharpe, 2) if sharpe is not None else None,
                calmar=round(calmar, 2) if calmar is not None else None,
                trades=len(tr_),
                win_rate_pct=round(100.0 * sum(1 for t in tr_ if t["ret_pct"] > 0) / len(tr_), 1)
                if tr_ else None,
                max_consec_loss=best,
                exposure_pct=round(res["exposure"] * 100.0, 1),
                avg_weight=round(st.mean([t["w"] for t in tr_]), 2) if tr_ else None,
                yearly=yr, cost_per_side_pct=cost * 100.0)


# ------------------------------------------------------------- data hashing
def data_hash(coin, rows, asof):
    """sha256 over the OHLCV used up to `asof` (inclusive), stable ordering."""
    h = hashlib.sha256()
    h.update(("phase3|%s|%s|" % (coin, asof)).encode())
    for r in rows:
        h.update(("%s|%.6f|%.6f|%.6f|%.6f|%.6f;" % (r["day"], r["o"], r["h"], r["l"],
                                                     r["c"], r.get("v", 0.0))).encode())
    return h.hexdigest()[:32]


# ------------------------------------------------------------- integrity
def _piv_sig(feat, asof):
    return [(p["pi"], p["ci"], p["type"], round(p["price"], 6)) for p in feat.piv
            if feat.mkt.days[p["ci"]] <= asof]


def _feat_sig(feat, asof):
    out = {}
    for i, row in enumerate(feat.rows):
        if row is None or feat.mkt.days[i] > asof:
            continue
        out[feat.mkt.days[i]] = {k: (round(v, 9) if isinstance(v, float) else v)
                                 for k, v in row.items()}
    return out


def integrity(coin, dates, pname="ATR2.5"):
    """Future-information tests: truncation and poison. Nothing after `asof` may change
    the regime, the features or the confirmed pivots up to `asof`."""
    bars, days = W.load_bars(coin)
    full = Market3(coin)
    ffeat = Features3(full, pname)
    rows = []
    for asof in dates:
        keep = [d for d in days if d <= asof]
        tb = {d: bars[d] for d in keep}
        tm = Market3(coin, tb, keep)
        tfeat = Features3(tm, pname)
        reg = sum(1 for d in keep if full.regime[full.idx[d]] != tm.regime[tm.idx[d]])
        piv = _piv_sig(ffeat, asof) == _piv_sig(tfeat, asof)
        f_full, f_trunc = _feat_sig(ffeat, asof), _feat_sig(tfeat, asof)
        feat_diff = sum(1 for d in f_full if f_full[d] != f_trunc.get(d))
        # poison: every bar strictly after asof replaced by a 50x-shifted copy
        pb = dict(bars)
        for d in days:
            if d > asof:
                r = bars[d]
                pb[d] = dict(o=r["o"] * 50.0, h=r["h"] * 50.0, l=r["l"] * 50.0,
                             c=r["c"] * 50.0, v=1.0)
        pm = Market3(coin, pb, days)
        pfeat = Features3(pm, pname)
        reg2 = sum(1 for d in keep if full.regime[full.idx[d]] != pm.regime[pm.idx[d]])
        piv2 = _piv_sig(ffeat, asof) == _piv_sig(pfeat, asof)
        f_poi = _feat_sig(pfeat, asof)
        feat_diff2 = sum(1 for d in f_full if f_full[d] != f_poi.get(d))
        rows.append(dict(coin=coin, pivot_def=pname, asof=asof,
                         trunc_regime_mismatch=reg, trunc_pivots_equal=piv,
                         trunc_feature_mismatch=feat_diff, trunc_feature_days=len(f_full),
                         poison_regime_mismatch=reg2, poison_pivots_equal=piv2,
                         poison_feature_mismatch=feat_diff2,
                         ok=(reg == 0 and piv and feat_diff == 0 and reg2 == 0 and piv2
                             and feat_diff2 == 0)))
    return rows


def predict_live(name, i, mkt, feat, tr):
    """W.predict, but allowed while the current wave has no confirmed end yet.

    The frozen predictors never read piv[k+1]; only the library's boundary check does.
    A placeholder next pivot is therefore appended for the call and removed afterwards,
    so live forecasting and the walk-forward study use exactly the same formulas.
    """
    piv = feat.piv
    k = feat.last_pivot(i)
    added = False
    if k is not None and k == len(piv) - 1:
        row = feat.at(i)
        s = 1 if piv[k]["type"] == "low" else -1
        piv.append(dict(pi=i, ci=i, type=("high" if s > 0 else "low"),
                        price=(row["run_ext"] if row else mkt.c[i]), placeholder=True))
        added = True
    try:
        return W.predict(name, i, mkt, feat, tr)
    finally:
        if added:
            piv.pop()
