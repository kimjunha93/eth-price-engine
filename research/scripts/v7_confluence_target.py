"""V7 hybrid — 횡보 제외(방향 게이트) + 준하님 중첩(confluence) 핵심가의 First-Touch 검증.

Design frozen before running (see work/backtest-sim/confluence_first_touch_prereg.md):
  * signal on the USDT daily close of day i (direction filter is decided on confirmed daily data)
  * fill at the USDT open of day i+1 (same basis as the V7 prototype: signal close -> next open)
  * direction source, three variants:
        f8      : the shipped V5.0 direction, research_v44.direction(engine score)  (+-3 threshold)
        f24     : Close>SMA20 & RSI14>50 -> LONG ; Close<SMA20 & RSI14<50 -> SHORT ; else NEUTRAL
        f24adx  : f24 additionally requires ADX14 >= 20 (weak-trend box days removed)
  * core price: market_confluence_v50.Model.predict logic, verbatim, with three additions:
        (a) the historical neighbour library / anchors are selected for the *gate's* direction d
        (b) the damping factor is a parameter (0.25 / 0.50 / 1.00)
        (c) the frozen training library is the engine's own train split (< s.a = 2023-08-25),
            so every scored day i >= s.a uses only data dated before it (audited, see integrity)
  * first-touch scoring inside the next 20 USDT dailies from the entry open:
        symmetric 1:1 invalidation  (invalidation distance == target distance)
        2 x ATR14(USDT, signal day) invalidation
        both touched in the same bar -> counted as a LOSS (invalidation first, conservative)
        open beyond invalidation -> loss at the open ; open beyond target -> win at the open
        neither touched in 20 days -> "none", marked at the horizon close
        round-trip cost 0.20% (fee 0.05% + slippage 0.05% per side)

Reusable entry points:
    build_series(coin, rows=None)      -> market_engine_v43.Series on the USDT candles
    adx14(bars_list)                   -> Wilder ADX(14) list aligned to the bar list
    DirConf(...).predict(i, other, damping) -> the confluence forecast for gate direction d
    score_one(...)                     -> win/loss/none for one entry
    aggregate(recs)                    -> first-touch stats
    sequential(recs)                   -> one-position-at-a-time replay
"""
import hashlib
import json
import math
import pathlib
import shutil
import statistics as st
import sys
import tempfile
from datetime import datetime

BST = pathlib.Path(__file__).resolve().parent
REPO = BST.parents[1]
sys.path.insert(0, str(REPO))
import market_engine_v43 as eng        # noqa: E402  (Series, sign, DAY, UTC)
import market_confluence_v50 as mc     # noqa: E402  (V5.0 confluence formula)
import market_research_v44 as r44      # noqa: E402  (direction())

USDT_DIR = BST / "data"
DATA_DIR = REPO / "market-data-v42"
COINS = ("BTC", "ETH")
COST = 0.0020                 # round trip: 0.05% fee + 0.05% slippage per side
HORIZON = 20                  # trading days
MODES = ("sym", "atr", "sym_opt", "atr_opt")   # *_opt = same-bar ambiguity scored as a win (sensitivity)
ADX_MIN = 20.0
PERIODS = {"val": ("2023-08-26", "2025-04-16"), "test": ("2025-04-17", "2026-12-08")}
META = dict(status="available", method="cm_mvrv", lag_days=0, verified=True, usable_for_prediction=True)
CONFIGS = [
    # name, direction source, damping
    ("V5.0-F8-0.25", "f8", 0.25),        # the shipped V5.0 core price
    ("F2F4-0.25", "f24", 0.25),
    ("F2F4-0.50", "f24", 0.50),
    ("F2F4-1.00", "f24", 1.00),
    ("F2F4+ADX-0.25", "f24adx", 0.25),
    ("F2F4+ADX-0.50", "f24adx", 0.50),
    ("F2F4+ADX-1.00", "f24adx", 1.00),
    ("F8-1.00", "f8", 1.00),             # attribution only: damping released, old gate kept
]


# ------------------------------------------------------------------- data
def build_series(coin, rows=None):
    a = json.load(open(USDT_DIR / ("Binance_%sUSDT_1d.json" % coin))) if rows is None else rows
    td = pathlib.Path(tempfile.mkdtemp(prefix="v7conf_"))
    try:
        (td / ("%s_days.json" % coin)).write_text(json.dumps(a))
        last = datetime.fromisoformat(a[-1]["candle_date_time_utc"]).replace(tzinfo=eng.UTC)
        old = eng.ROOT
        eng.ROOT = td
        try:
            return eng.Series(coin, last + eng.DAY)
        finally:
            eng.ROOT = old
    finally:
        shutil.rmtree(td, ignore_errors=True)


def bars_of(rows):
    return {r["candle_date_time_utc"][:10]: dict(o=float(r["opening_price"]), h=float(r["high_price"]),
                                                 l=float(r["low_price"]), c=float(r["trade_price"]))
            for r in rows}


def mvrv(coin):
    return json.load(open(DATA_DIR / ("%s_mvrv_verified.json" % coin)))["values"]


def adx14(bars_list):
    """Wilder ADX(14) aligned to the bar list; None before enough history."""
    n = len(bars_list)
    tr = [None] * n
    pdm = [0.0] * n
    ndm = [0.0] * n
    for i in range(1, n):
        h, l, c = bars_list[i]["h"], bars_list[i]["l"], bars_list[i]["c"]
        ph, pl, pc = bars_list[i - 1]["h"], bars_list[i - 1]["l"], bars_list[i - 1]["c"]
        tr[i] = max(h - l, abs(h - pc), abs(l - pc))
        up, dn = h - ph, pl - l
        pdm[i] = up if (up > dn and up > 0) else 0.0
        ndm[i] = dn if (dn > up and dn > 0) else 0.0
    atr = [None] * n
    sp = [None] * n
    sn = [None] * n
    dx = [None] * n
    adx = [None] * n
    if n <= 14:
        return adx
    atr[14], sp[14], sn[14] = st.mean(tr[1:15]), st.mean(pdm[1:15]), st.mean(ndm[1:15])
    for i in range(15, n):
        atr[i] = (atr[i - 1] * 13 + tr[i]) / 14
        sp[i] = (sp[i - 1] * 13 + pdm[i]) / 14
        sn[i] = (sn[i - 1] * 13 + ndm[i]) / 14
    for i in range(14, n):
        if atr[i] and atr[i] > 0:
            pdi, ndi = 100 * sp[i] / atr[i], 100 * sn[i] / atr[i]
            s = pdi + ndi
            dx[i] = 100 * abs(pdi - ndi) / s if s > 0 else 0.0
    k = 27
    if n > k:
        adx[k] = st.mean(dx[14:28])
        for i in range(k + 1, n):
            adx[i] = (adx[i - 1] * 13 + dx[i]) / 14
    return adx


# ------------------------------------------------- direction gates (close i)
def dir_f8(s):
    return lambda i: r44.direction(s.f[i]["score"]) if i in s.f else 0


def dir_f24(s):
    def f(i):
        c, m, r = s.c[i], s.m20[i], s.rsi[i]
        if not (math.isfinite(m) and math.isfinite(r)):
            return 0
        if c > m and r > 50.0:
            return 1
        if c < m and r < 50.0:
            return -1
        return 0
    return f


def dir_f24adx(s, adx):
    base = dir_f24(s)

    def f(i):
        d = base(i)
        if not d or adx[i] is None or adx[i] < ADX_MIN:
            return 0
        return d
    return f


# ------------------------------------- confluence core price for gate direction
class DirConf(mc.Model):
    """market_confluence_v50.Model with the direction and the damping as parameters.

    hist()/predict() body is copied from market_confluence_v50 so the formula is the
    engine's own; only `d` (gate direction) and `damping` are injected. main() asserts
    that with direction == research_v44.direction(score) and damping == 0.25 the output
    equals the shipped Model.predict() on every scored day.
    """

    def __init__(self, s, mv, meta, name, dir_fn):
        super().__init__(s, mv, meta)
        self.name = name
        self._dir = dir_fn

    def hist(self, i):
        if i in self.cache:
            return self.cache[i]
        s = self.s
        P = s.c[i]
        A = s.atr[i]
        d = self._dir(i)
        n = [z for z in self.r.neighbors(i) if eng.sign(z[3]) == d][:30] if d else []
        vals = []
        if len(n) >= mc.MIN:
            vals = [("local_log", P * math.exp(st.median(z[3] for z in n))),
                    ("local_ATR", P * math.exp(d * st.median(z[4] for z in n) * A / P))]
        elif d and len(self.r.global_k[d]) >= mc.MIN:
            vals = [("global_wave_median_ATR", P * math.exp(d * st.median(self.r.global_k[d]) * A / P))]
        f = s.f[i]
        h = s.h[f["peak"]]
        l = s.l[f["low"]]
        if d and f["state"] == d and h > l and len(s.ratios[d]) >= mc.MIN:
            ratio = st.median(s.ratios[d])
            t = l + (h - l) * ratio if d == 1 else h - (h - l) * ratio
            if mc.valid(t) and d * (t - P) > 0:
                vals.append(("historical_wave_ratio", t))
        vals = [(k, v) for k, v in vals if mc.valid(v) and d * (v - P) > 0]
        anchor = mc.geometric_median([v for _, v in vals]) if vals else None
        horizon = max(1, round(st.median(s.labels[z[1]][1]["ext"] - z[1] for z in n))) if len(n) >= mc.MIN else 14
        result = dict(d=d, anchor=anchor, values=vals, neighbors=n, horizon=horizon)
        self.cache[i] = result
        return result

    def predict(self, i, other, damping, Q=None):
        s = self.s
        P = s.c[i]
        Q = P if Q is None else Q
        A = s.atr[i]
        f = s.f[i]
        hist = self.hist(i)
        d = hist["d"]
        anchor = hist["anchor"]
        out = dict(direction=d, target=None, model=mc.VERSION, horizon_days=hist["horizon"],
                   historical_formulas=dict(hist["values"]), support=0, candidates=[], cluster=[],
                   status_detail="no_direction_or_historical_anchor")
        if not d or anchor is None:
            return out
        h = s.h[f["peak"]]
        l = s.l[f["low"]]
        ext = f["ext"]
        candidates = [mc.cnd("historical", "historical_family_median", anchor)]
        if h > l:
            for z in (.236, .382, .5, .618, .786):
                candidates.append(mc.cnd("structure", f"fib_retrace_{z}", l + (h - l) * z if d == 1 else h - (h - l) * z))
            if ext is not None:
                pivot = s.l[ext] if f["state"] == -1 else s.h[ext]
                if f["state"] == -d:
                    for z in (.618, 1., 1.272, 1.618, 2., 2.618):
                        candidates.append(mc.cnd("structure", f"fib_extension_{z}", pivot + d * (h - l) * z))
            for z in (1.272, 1.618, 2., 2.618):
                candidates.append(mc.cnd("structure", f"confirmed_range_extension_{z}", l + (h - l) * z if d == 1 else h - (h - l) * z))
        m = st.mean(s.c[i - 198:i + 1])
        sd = st.pstdev(s.c[i - 198:i + 1])
        band = 2 * sd * math.sqrt(200 / 195)
        for name, p in (("SMA20", s.m20[i]), ("SMA50", s.m50[i]), ("SMA100", s.m100[i]),
                        ("SMA200", s.m200[i]), ("BB200_dynamic_lower", m - band),
                        ("BB200_dynamic_upper", m + band), ("SMA200_week", self.weekly[i])):
            if mc.valid(p):
                candidates.append(mc.cnd("trend_levels", name, p))
        day = s.dates[i].date().isoformat()
        mv = None
        mv_day = None
        for lag in range(4):
            key = (s.dates[i] - eng.DAY * lag).date().isoformat()
            if mc.valid(self.mvrv.get(key)):
                mv = self.mvrv[key]
                mv_day = key
                break
        out["mvrv"] = mv
        out["mvrv_date"] = mv_day
        out["weekly200"] = self.weekly[i]
        out["mvrv_provenance"] = dict(status=self.mvrv_meta.get("status"), method=self.mvrv_meta.get("method"),
                                      lag_days=self.mvrv_meta.get("lag_days"), verified=self.mvrv_meta.get("verified"),
                                      usable_for_prediction=self.mvrv_meta.get("usable_for_prediction"))
        if mc.valid(mv):
            observations = []
            for z in hist["neighbors"]:
                w = s.labels[z[1]][1]
                v = self.mvrv.get(s.dates[w["ext"]].date().isoformat())
                if mc.valid(v):
                    observations.append(v)
            out["mvrv_sample_count"] = len(observations)
            mv_index = i - (s.dates[i].date() - datetime.fromisoformat(mv_day).date()).days
            realized = s.c[mv_index] / mv
            out["realized_proxy"] = realized
            if len(observations) >= mc.MIN:
                candidates.append(mc.cnd("onchain", "historical_turn_MVRV_median", realized * st.median(observations)))
            out["cycle_mvrv_hypothesis_target"] = realized * (.85971867 if s.coin == "BTC" else .63)
        o = other.s
        if s.dates == o.dates:
            h0 = hist["horizon"]
            oa = other.hist(i)["anchor"]
            if oa is not None and s.a > h0 + 1:
                ratio = [math.log((s.c[j + h0] / o.c[j + h0]) / (s.c[j] / o.c[j])) for j in range(s.a - h0)]
                rel = oa * (P / o.c[i]) * math.exp(st.median(ratio))
                candidates.append(mc.cnd("relative", "paired_ratio", rel))
        out["candidates"] = [dict(v, eligible=mc.valid(v["price"]) and d * (v["price"] - Q) > 0
                                 and not mc.is_swing_extension(v)) for v in candidates if mc.valid(v["price"])]
        if d * (anchor - Q) <= 0:
            out["status_detail"] = "historical_anchor_passed"
            return out
        eligible = [{k: v for k, v in x.items() if k != "eligible"} for x in out["candidates"] if x["eligible"]]
        target, points = mc.cluster(eligible, anchor, A)
        out.update(cluster=points, support=len(points))
        if target is None or len(points) < mc.MIN_SUPPORT:
            out["status_detail"] = "historical_only_low_confidence"
            return out
        level = target
        tgt = P * math.exp(damping * math.log(level / P))
        if d * (tgt - Q) <= 0:
            out["status_detail"] = "dampened_target_passed"
            return out
        out.update(target=tgt, level=level, dampening=damping, status_detail="confluence")
        return out


# ------------------------------------------------------------ first touch
def score_one(bars, days, e, d, entry, target_px, inval_px, horizon=HORIZON, same_bar="loss"):
    """Walk the window [e, e+horizon) with invalidation-first (conservative) ordering.

    same_bar="loss": both levels inside one bar -> LOSS (the preregistered rule).
    same_bar="win" : the optimistic bracket, reported only as a sensitivity.
    """
    n = len(days)
    end = min(e + horizon, n)
    matured = (n - e) >= horizon
    for j in range(e, end):
        b = bars[days[j]]
        o, h, l = b["o"], b["h"], b["l"]
        if d == 1:
            if o <= inval_px:
                return dict(status="loss", exit_i=j, exit_px=o, exit_kind="gap_open")
            if o >= target_px:
                return dict(status="win", exit_i=j, exit_px=o, exit_kind="gap_open")
            if h >= target_px and l <= inval_px:
                if same_bar == "win":
                    return dict(status="win", exit_i=j, exit_px=target_px, exit_kind="same_bar_both")
                return dict(status="loss", exit_i=j, exit_px=inval_px, exit_kind="same_bar_both")
            if l <= inval_px:
                return dict(status="loss", exit_i=j, exit_px=inval_px, exit_kind="touch")
            if h >= target_px:
                return dict(status="win", exit_i=j, exit_px=target_px, exit_kind="touch")
        else:
            if o >= inval_px:
                return dict(status="loss", exit_i=j, exit_px=o, exit_kind="gap_open")
            if o <= target_px:
                return dict(status="win", exit_i=j, exit_px=o, exit_kind="gap_open")
            if l <= target_px and h >= inval_px:
                if same_bar == "win":
                    return dict(status="win", exit_i=j, exit_px=target_px, exit_kind="same_bar_both")
                return dict(status="loss", exit_i=j, exit_px=inval_px, exit_kind="same_bar_both")
            if h >= inval_px:
                return dict(status="loss", exit_i=j, exit_px=inval_px, exit_kind="touch")
            if l <= target_px:
                return dict(status="win", exit_i=j, exit_px=target_px, exit_kind="touch")
    if not matured:
        return dict(status="immature", exit_i=end - 1, exit_px=bars[days[end - 1]]["c"], exit_kind="data_end")
    return dict(status="none", exit_i=end - 1, exit_px=bars[days[end - 1]]["c"], exit_kind="horizon")


def net_pct(d, entry, exit_px):
    gross = exit_px / entry - 1.0 if d == 1 else 1.0 - exit_px / entry
    return ((1.0 + gross) * (1.0 - COST) - 1.0) * 100.0


def wilson(k, n, z=1.959964):
    if not n:
        return None
    p = k / n
    den = 1 + z * z / n
    c = (p + z * z / (2 * n)) / den
    hh = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return [round(max(0.0, c - hh), 4), round(min(1.0, c + hh), 4)]


def q(xs, p):
    if not xs:
        return None
    xs = sorted(xs)
    j = (len(xs) - 1) * p
    k = int(j)
    return xs[k] + (xs[min(k + 1, len(xs) - 1)] - xs[k]) * (j - k)


def aggregate(recs):
    if not recs:
        return None
    dec = [r for r in recs if r["status"] in ("win", "loss")]
    wins = [r for r in dec if r["status"] == "win"]
    losses = [r for r in dec if r["status"] == "loss"]
    none = [r for r in recs if r["status"] == "none"]
    imm = [r for r in recs if r["status"] == "immature"]
    void = [r for r in recs if r["status"] == "void"]
    done = [r for r in recs if r["status"] not in ("immature", "void")]
    tw = [abs(r["target_pct"]) for r in done]
    sw = [abs(r["stop_pct"]) for r in done]
    nominal = [abs(r["target_pct"]) / (abs(r["target_pct"]) + abs(r["stop_pct"])) for r in done]
    days_to = [r["exit_i"] - r["entry_i"] for r in dec]
    ret_all = [r["ret_net"] for r in done]
    return dict(
        signals=len(recs), scored=len(done), decided=len(dec), wins=len(wins), losses=len(losses),
        untouched=len(none), immature=len(imm), void=len(void),
        hit_rate_decided=round(len(wins) / len(dec), 4) if dec else None,
        hit_rate_decided_ci95=wilson(len(wins), len(dec)),
        hit_rate_all=round(len(wins) / len(done), 4) if done else None,
        hit_rate_all_ci95=wilson(len(wins), len(done)),
        null_hit_rate=round(st.mean(nominal), 4) if nominal else None,
        edge_vs_null_pp=(round(100 * (len(wins) / len(dec) - st.mean(nominal)), 2)
                         if dec and nominal else None),
        target_pct_median=round(st.median(tw), 3) if tw else None,
        target_pct_mean=round(st.mean(tw), 3) if tw else None,
        target_pct_p10=round(q(tw, .10), 3) if tw else None,
        target_pct_p90=round(q(tw, .90), 3) if tw else None,
        stop_pct_median=round(st.median(sw), 3) if sw else None,
        stop_pct_mean=round(st.mean(sw), 3) if sw else None,
        expectancy_decided_pct=round(st.mean([r["ret_net"] for r in dec]), 3) if dec else None,
        expectancy_all_pct=round(st.mean(ret_all), 3) if ret_all else None,
        expectancy_all_se=round(st.stdev(ret_all) / len(ret_all) ** 0.5, 3) if len(ret_all) > 1 else None,
        mean_days_to_touch=round(st.mean(days_to), 1) if days_to else None,
        target_below_1atr_share=round(sum(1 for r in done if abs(r["target_pct"]) < r["atr_pct"]) / len(done), 4) if done else None,
        resolve_day1_share=round(sum(1 for r in dec if r["exit_i"] == r["entry_i"]) / len(dec), 4) if dec else None,
        win_mean_pct=round(st.mean([r["ret_net"] for r in wins]), 3) if wins else None,
        loss_mean_pct=round(st.mean([r["ret_net"] for r in losses]), 3) if losses else None,
        same_bar_both=sum(1 for r in dec if r.get("exit_kind") == "same_bar_both"),
        gap_exits=sum(1 for r in dec if r.get("exit_kind") == "gap_open"),
    )


def sequential(recs):
    """One position at a time, no same-day re-entry: next signal must come after the exit day."""
    taken = []
    pos_end = -1
    for r in sorted(recs, key=lambda r: r["i"]):
        if r["status"] in ("immature", "void") or r["i"] <= pos_end:
            continue
        taken.append(r)
        pos_end = r["exit_i"]
    eq = 1.0
    for r in taken:
        eq *= (1.0 + r["ret_net"] / 100.0)
    return dict(trades=len(taken), final_mult=round(eq, 4),
                total_pct=round((eq - 1) * 100, 2),
                hit_rate=round(sum(1 for r in taken if r["status"] == "win") / len(taken), 4) if taken else None,
                same_day_reentry=0)


# ------------------------------------------------------------- universe
class Universe:
    def __init__(self, rows_override=None, meta=META):
        self.S, self.bars, self.days, self.idx, self.MV, self.models, self.adx, self.rows = {}, {}, {}, {}, {}, {}, {}, {}
        for c in COINS:
            rows = rows_override[c] if rows_override else None
            self.rows[c] = json.load(open(USDT_DIR / ("Binance_%sUSDT_1d.json" % c))) if rows is None else rows
            s = build_series(c, self.rows[c])
            self.S[c] = s
            self.bars[c] = bars_of(self.rows[c])
            self.days[c] = sorted(self.bars[c])
            self.idx[c] = {d: i for i, d in enumerate(self.days[c])}
            self.MV[c] = mvrv(c)
            self.adx[c] = adx14([self.bars[c][d] for d in self.days[c]])
            fn = {"f8": dir_f8(s), "f24": dir_f24(s), "f24adx": dir_f24adx(s, self.adx[c])}
            self.models[c] = {k: DirConf(s, self.MV[c], meta, k, f) for k, f in fn.items()}


def signals_for(U, coin, src, damping):
    s = U.S[coin]
    other = U.models["ETH" if coin == "BTC" else "BTC"][src]
    model = U.models[coin][src]
    d_fn = {"f8": dir_f8(s), "f24": dir_f24(s), "f24adx": dir_f24adx(s, U.adx[coin])}[src]
    recs, statuses = [], {}
    for i in range(s.a, s.n):
        d = d_fn(i)
        if not d:
            continue
        p = model.predict(i, other, damping)
        statuses[p["status_detail"]] = statuses.get(p["status_detail"], 0) + 1
        if p["target"] is None or i + 1 >= s.n:
            continue
        P = s.c[i]
        entry = U.bars[coin][U.days[coin][i + 1]]["o"]
        tgt_px = p["target"]                      # the price the model actually issued
        target_pct = (tgt_px / entry - 1) * 100   # distance from the real fill
        raw_pct = (p["level"] / P - 1) * 100
        atr = s.atr[i]
        rec = dict(coin=coin, i=i, signal_day=U.days[coin][i], entry_i=i + 1,
                   entry_day=U.days[coin][i + 1], side="LONG" if d == 1 else "SHORT", d=d,
                   entry_px=entry, target_pct=target_pct, raw_pct=raw_pct, support=p["support"],
                   model_pct=(tgt_px / P - 1) * 100,
                   atr_px=atr, atr_pct=atr / P * 100, target_px=tgt_px)
        both = []
        for mode in MODES:
            if d * (tgt_px - entry) <= 0:
                # the open already sits at/through the core price: nothing to be filled
                r2 = dict(rec, mode=mode, stop_pct=0.0, inval_px=None, status="void", exit_i=i + 1,
                          exit_px=entry, exit_kind="void_gap_passed", ret_net=0.0)
                both.append(r2)
                continue
            if mode.startswith("sym"):
                inval_pct = -target_pct                      # symmetric 1:1 around the fill
            else:
                inval_pct = -d * (2 * atr / entry * 100)     # 2 x ATR14 stop below/above the fill
            inval_px = entry * (1 + inval_pct / 100)
            r2 = dict(rec, mode=mode, stop_pct=inval_pct, inval_px=inval_px)
            r2.update(score_one(U.bars[coin], U.days[coin], i + 1, d, entry, tgt_px, inval_px,
                                same_bar="win" if mode.endswith("_opt") else "loss"))
            r2["ret_net"] = net_pct(d, entry, r2["exit_px"])
            both.append(r2)
        recs.extend(both)
    return recs, statuses


def split(U, coin, recs, mode):
    out = {}
    for per, (a, b) in PERIODS.items():
        out[per] = aggregate([r for r in recs if r["mode"] == mode and a <= r["signal_day"] <= b])
    out["full"] = aggregate([r for r in recs if r["mode"] == mode])
    return out


def fresh_flags(U, coin, src, recs):
    """First signal day of a directional run (direction != previous day's direction)."""
    s = U.S[coin]
    d_fn = {"f8": dir_f8(s), "f24": dir_f24(s), "f24adx": dir_f24adx(s, U.adx[coin])}[src]
    out = []
    for r in recs:
        i = r["i"]
        prev = d_fn(i - 1) if i > 0 else 0
        if prev != r["d"]:
            out.append(r)
    return out



def anchor_mix(U, coin, src):
    """Which historical families supplied the anchor, and how many families voted."""
    s = U.S[coin]
    other = U.models["ETH" if coin == "BTC" else "BTC"][src]
    m = U.models[coin][src]
    fam = {}
    sup = {}
    n = 0
    for i in range(s.a, s.n):
        p = m.predict(i, other, 1.00)
        if p["target"] is None:
            continue
        n += 1
        for k in p["historical_formulas"]:
            fam[k] = fam.get(k, 0) + 1
        sup[p["support"]] = sup.get(p["support"], 0) + 1
    return dict(issued=n, families=fam, support_hist=sup)


# ------------------------------------------------------- integrity helpers
class GuardList(list):
    """list that refuses indices beyond the simulated 'today'."""
    limit = 10 ** 9
    maxseen = -1
    violations = 0

    def __getitem__(self, k):
        if isinstance(k, slice):
            idx = range(*k.indices(len(self)))
            mx = idx[-1] if len(idx) else -1
            if mx > self.limit:
                GuardList.violations += 1
                raise IndexError("future read %d > %d" % (mx, self.limit))
            GuardList.maxseen = max(GuardList.maxseen, mx)
            return super().__getitem__(k)
        if k > self.limit:
            GuardList.violations += 1
            raise IndexError("future read %d > %d" % (k, self.limit))
        GuardList.maxseen = max(GuardList.maxseen, k)
        return super().__getitem__(k)


class GuardDict(dict):
    limit = 10 ** 9
    maxseen = -1
    violations = 0

    def __getitem__(self, k):
        if isinstance(k, int):
            if k > self.limit:
                GuardDict.violations += 1
                raise IndexError("future label read %d > %d" % (k, self.limit))
            GuardDict.maxseen = max(GuardDict.maxseen, k)
        return super().__getitem__(k)


def install_guards(s):
    return (s.c, s.h, s.l, s.f, s.labels), (GuardList(s.c), GuardList(s.h), GuardList(s.l),
                                            GuardDict(s.f), GuardDict(s.labels))


def restore(s, originals, keep):
    s.c, s.h, s.l, s.f, s.labels = originals


def access_audit(U):
    """Every scored day: no array/label index beyond that day may be read."""
    out = {}
    for c in COINS:
        s = U.S[c]
        other = U.models["ETH" if c == "BTC" else "BTC"]["f24"]
        originals, guards = install_guards(s)
        GuardList.violations = 0
        GuardDict.violations = 0
        GuardList.maxseen = -1
        GuardDict.maxseen = -1
        GuardList.limit = 10 ** 9
        GuardDict.limit = 10 ** 9
        s.c, s.h, s.l, s.f, s.labels = guards
        calls = 0
        try:
            for src in ("f8", "f24", "f24adx"):
                m = U.models[c][src]
                for i in range(s.a, s.n):
                    GuardList.limit = i
                    GuardDict.limit = i
                    GuardList.maxseen = -1
                    GuardDict.maxseen = -1
                    m.predict(i, other, 1.00)
                    calls += 1
        finally:
            s.c, s.h, s.l, s.f, s.labels = originals
        out[c] = dict(calls=calls, array_violations=GuardList.violations,
                      label_violations=GuardDict.violations,
                      note="arrays read up to the signal day only; guards removed after the pass")
    return out


def poison_rows(coin, T, factor=3.0):
    rows = json.load(open(USDT_DIR / ("Binance_%sUSDT_1d.json" % coin)))
    out = []
    for r in rows:
        r2 = dict(r)
        if r2["candle_date_time_utc"][:10] > T:
            for k in ("opening_price", "high_price", "low_price", "trade_price"):
                r2[k] = float(r2[k]) * factor
        out.append(r2)
    return out


def signal_map(U, coin, src, damping, T=None):
    recs, _ = signals_for(U, coin, src, damping)
    out = {}
    for r in recs:
        if r["mode"] != "sym":
            continue
        if T and r["signal_day"] > T:
            continue
        out[r["signal_day"]] = (r["side"], round(r["model_pct"], 8), round(r["raw_pct"], 8), r["support"])
    return out


def poison_check(U0, T, factor=3.0):
    rows = {c: poison_rows(c, T, factor) for c in COINS}
    U1 = Universe(rows_override=rows)
    out = dict(cut=T, factor=factor, configs={})
    if U1.S["BTC"].a != U0.S["BTC"].a:
        out["library_split_shifted"] = True
    for name, src, damping in CONFIGS:
        for coin in COINS:
            a = signal_map(U0, coin, src, damping, T)
            b = signal_map(U1, coin, src, damping, T)
            keys = sorted(set(a) | set(b))
            mism = sum(1 for k in keys if a.get(k) != b.get(k))
            out["configs"].setdefault(name, {})[coin] = dict(days_compared=len(keys), mismatches=mism)
    out["mismatch_total"] = sum(v["mismatches"] for c in out["configs"].values() for v in c.values())
    return out


def sha256(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# --------------------------------------------------------------------- main
def main():
    WATCH = [USDT_DIR / ("Binance_%sUSDT_1d.json" % c) for c in COINS] + \
            [DATA_DIR / ("%s_mvrv_verified.json" % c) for c in COINS] + [pathlib.Path(__file__)]
    h0 = {str(p): sha256(p) for p in WATCH}

    U = Universe()
    out = dict(
        title="횡보 제외 + 중첩 핵심가 선도달률(First-Touch) 검증",
        written="2026-12-09", basis="USDT 일봉",
        config=dict(cost_round_trip=COST, horizon=HORIZON, adx_min=ADX_MIN, periods=PERIODS,
                    execution="USDT i일 종가 신호 -> i+1일 시가 진입",
                    entry_anchor="목표·무효화 거리는 진입 시가 기준으로 재앵커(중첩 목표의 % 거리 유지)",
                    target_formula="market_confluence_v50.Model.predict (감쇠만 파라미터화)"),
        dataset={c: dict(rows=len(U.days[c]), first=U.days[c][0], last=U.days[c][-1],
                         library_cut_day=U.S[c].dates[U.S[c].a].date().isoformat(),
                         library_split_index=U.S[c].a, library_end_index=U.S[c].b,
                         groups=len(U.S[c].groups), ratios_pos=len(U.S[c].ratios[1]),
                         ratios_neg=len(U.S[c].ratios[-1])) for c in COINS},
        coins={}, integrity={})

    print("series", out["dataset"], flush=True)

    # ---- I-0 formula fidelity against the shipped V5.0 predict
    fid = {}
    for c in COINS:
        s = U.S[c]
        oc = "ETH" if c == "BTC" else "BTC"
        ship = mc.Model(s, U.MV[c], META)
        ship_other = mc.Model(U.S[oc], U.MV[oc], META)
        mine, mine_other = U.models[c]["f8"], U.models[oc]["f8"]
        mism = 0
        for i in range(s.a, s.n):
            a = ship.predict(i, ship_other)
            b = mine.predict(i, mine_other, 0.25)
            for k in ("direction", "support", "status_detail"):
                if a.get(k) != b.get(k):
                    mism += 1
                    break
            else:
                for k in ("target", "level"):
                    va, vb = a.get(k), b.get(k)
                    if (va is None) != (vb is None) or (va is not None and abs(va - vb) > 1e-9 * max(1.0, abs(va))):
                        mism += 1
                        break
        fid[c] = dict(days_compared=s.n - s.a, mismatches=mism)
    out["integrity"]["I0_formula_fidelity_vs_shipped"] = fid
    print("fidelity", fid, flush=True)

    # ---- main grid
    for coin in COINS:
        s = U.S[coin]
        C = dict(configs={})
        for name, src, damping in CONFIGS:
            recs, statuses = signals_for(U, coin, src, damping)
            e = dict(name=name, source=src, damping=damping, statuses=statuses,
                     directional_days=sum(1 for i in range(s.a, s.n)
                                         if {"f8": dir_f8(s), "f24": dir_f24(s),
                                             "f24adx": dir_f24adx(s, U.adx[coin])}[src](i)))
            for mode in MODES:
                e[mode] = dict(periods=split(U, coin, recs, mode), sides={
                    side: aggregate([r for r in recs if r["mode"] == mode and r["side"] == side])
                    for side in ("LONG", "SHORT")},
                    fresh={p: aggregate([r for r in fresh_flags(U, coin, src, recs)
                                         if r["mode"] == mode and a <= r["signal_day"] <= b])
                           for p, (a, b) in PERIODS.items()},
                    fresh_full=aggregate([r for r in fresh_flags(U, coin, src, recs) if r["mode"] == mode]),
                    sequential_full=sequential([r for r in recs if r["mode"] == mode]))
            C["configs"][name] = e
        C["anchor_mix"] = {src: anchor_mix(U, coin, src) for src in ("f8", "f24", "f24adx")}
        out["coins"][coin] = C
        print(coin, "grid done", flush=True)

    # ---- I-1 execution audit (every entry strictly next open, exit not before entry)
    aud = {}
    for coin in COINS:
        bad = 0
        checked = 0
        for name, src, damping in CONFIGS[:1]:
            recs, _ = signals_for(U, coin, src, damping)
            for r in recs:
                checked += 1
                if r["entry_i"] != r["i"] + 1:
                    bad += 1
                if r["entry_px"] != U.bars[coin][r["entry_day"]]["o"]:
                    bad += 1
                if r["exit_i"] < r["entry_i"]:
                    bad += 1
        aud[coin] = dict(checked=checked, violations=bad)
    out["integrity"]["I1_execution"] = aud

    # ---- I-2 no future access (mechanical guard on c/h/l/f/labels)
    out["integrity"]["I2_access_audit"] = access_audit(U)
    print("audit", out["integrity"]["I2_access_audit"], flush=True)

    # ---- I-3 poison (bars after T x3 must not move any signal at or before T)
    pc = []
    for T in ("2024-09-30", "2025-04-16", "2026-03-31"):
        pc.append(poison_check(U, T))
        print("poison", T, pc[-1]["mismatch_total"], flush=True)
    out["integrity"]["I3_poison"] = pc

    # ---- I-4 determinism
    det = {}
    for coin in COINS:
        s = U.S[coin]
        other = U.models["ETH" if coin == "BTC" else "BTC"]["f24"]
        ok = True
        for i in (s.a, s.a + 200, s.b, s.n - 1):
            ok = ok and U.models[coin]["f24"].predict(i, other, 0.5) == U.models[coin]["f24"].predict(i, other, 0.5)
        det[coin] = ok
    out["integrity"]["I4_determinism"] = det

    # ---- I-5 inputs untouched
    h1 = {str(p): sha256(p) for p in WATCH}
    out["integrity"]["I5_inputs"] = dict(unchanged=h0 == h1, files={k: v[:16] for k, v in h0.items()})

    json.dump(out, open(str(BST / "confluence_first_touch.json"), "w"), indent=1)

    # ---- console summary
    print("=" * 132)
    for coin in COINS:
        print(coin)
        for name, src, damping in CONFIGS:
            e = out["coins"][coin]["configs"][name]
            cells = []
            for mode in ("sym", "atr"):
                m = e[mode]["periods"]["full"]
                cells.append("%s n=%3d hit=%5.1f%% (null %5.1f) tgt=%5.2f%% exp=%6.2f%%" % (
                    mode, m["decided"], 100 * (m["hit_rate_decided"] or 0), 100 * (m["null_hit_rate"] or 0),
                    m["target_pct_median"] or 0, m["expectancy_all_pct"] or 0))
            print("%-14s %s" % (name, " | ".join(cells)))
    print("wrote confluence_first_touch.json")


if __name__ == "__main__":
    main()
