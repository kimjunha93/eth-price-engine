"""Hypothesis 1 — volatility compression / squeeze.

1-A  Does a Bollinger-width (20d) or ATR/price squeeze inside its own trailing 120/180-day
     distribution actually predict a bigger move over the next 10/20 days?
1-B  Does V7(E1) behave differently when it enters right after a squeeze?

Run: python3 vm_vol.py   ->  vol_results.json
"""
import json
import math
import random
import statistics as st

import vm_lib as L

HORIZONS = (10, 20)
WINDOWS = (120, 180)
LEVELS = (0.15, 0.20)
SHIFTS = 2000
random.seed(20261211)


def build(coin):
    bars, days = L.splice(coin)
    closes = [bars[d]["c"] for d in days]
    highs = [bars[d]["h"] for d in days]
    lows = [bars[d]["l"] for d in days]
    atr = L.atr_wilder([bars[d] for d in days], 14)
    bbw = [L.bb_width(closes, i, 20) for i in range(len(days))]
    atrr = [(atr[i] / closes[i] if atr[i] is not None and closes[i] else None) for i in range(len(days))]
    logret = [None] + [math.log(closes[i] / closes[i - 1]) for i in range(1, len(closes))]

    def rv(i, n):                       # realized vol of the n days ending at i
        if i < n:
            return None
        w = [x for x in logret[i - n + 1:i + 1] if x is not None]
        return st.stdev(w) if len(w) >= n - 1 and len(w) > 2 else None

    rv20 = [rv(i, 20) for i in range(len(days))]
    feats = {}
    for w in WINDOWS:
        feats["bbw_p%d" % w] = [L.pct_rank(bbw, i, w) for i in range(len(days))]
        feats["atr_p%d" % w] = [L.pct_rank(atrr, i, w) for i in range(len(days))]
    return dict(coin=coin, days=days, bars=bars, closes=closes, highs=highs, lows=lows,
                atr=atr, bbw=bbw, atrr=atrr, rv20=rv20, logret=logret, feats=feats)


def outcomes(D, i, h):
    """Forward path outcomes measured from the close of day i (entry basis: close-to-close)."""
    n = len(D["days"])
    if i + h >= n:
        return None
    c0 = D["closes"][i]
    c1 = D["closes"][i + h]
    hi = max(D["highs"][i + 1:i + h + 1])
    lo = min(D["lows"][i + 1:i + h + 1])
    ret = c1 / c0 - 1
    rng = hi / lo - 1
    lr = [x for x in D["logret"][i + 1:i + h + 1] if x is not None]
    fvol = st.stdev(lr) if len(lr) > 2 else None
    base = D["rv20"][i]
    return dict(ret=ret, absret=abs(ret), range=rng, fvol=fvol,
                z=abs(ret) / (base * math.sqrt(h)) if base else None,
                volratio=(fvol / base) if (fvol and base) else None)


def summarize(vals):
    vals = [v for v in vals if v is not None]
    if not vals:
        return dict(n=0)
    return dict(n=len(vals), mean=st.mean(vals), median=st.median(vals),
                p25=sorted(vals)[len(vals) // 4], p75=sorted(vals)[3 * len(vals) // 4])


def shift_pvalue(mask, series, observed, iters=SHIFTS, stat="mean_log"):
    """Circular-shift permutation: keeps both series' own autocorrelation, breaks the link."""
    n = len(mask)
    idx = [i for i in range(n) if mask[i]]
    if len(idx) < 30:
        return None
    pool = [i for i in range(n) if series[i] is not None]
    if not pool:
        return None
    obs_in = [series[i] for i in idx if series[i] is not None]
    out_idx = [i for i in pool if not mask[i]]
    obs_out = [series[i] for i in out_idx]
    if len(obs_in) < 20 or len(obs_out) < 20:
        return None
    mu_in, mu_out = st.mean(obs_in), st.mean(obs_out)
    obs = mu_in - mu_out
    hits = 0
    valid = 0
    for _ in range(iters):
        k = random.randrange(1, n)
        sin = []; sout = []
        for i in pool:
            j = (i + k) % n
            if series[i] is None or not mask[j]:
                continue
            sin.append(series[i])
        for i in pool:
            j = (i + k) % n
            if series[i] is None or mask[j]:
                continue
            sout.append(series[i])
        if len(sin) < 20 or len(sout) < 20:
            continue
        valid += 1
        if abs(st.mean(sin) - st.mean(sout)) >= abs(obs):
            hits += 1
    return dict(obs_diff=obs, p=round((hits + 1) / (valid + 1), 4) if valid else None,
                iters=valid, n_in=len(obs_in), n_out=len(obs_out),
                mean_in=mu_in, mean_out=mu_out, perm_abs_baseline=None)


def h1a(D):
    """Squeeze -> bigger forward move? per coin, per window/level/horizon."""
    out = {"coin": D["coin"], "cells": [], "by_year": []}
    n = len(D["days"])
    for w in WINDOWS:
        for feat in ("bbw", "atr"):
            key = "%s_p%d" % (feat, w)
            pr = D["feats"][key]
            for lv in LEVELS:
                for h in HORIZONS:
                    comp, rest = [], []
                    for i in range(n):
                        o = outcomes(D, i, h)
                        if o is None or pr[i] is None:
                            continue
                        (comp if pr[i] <= lv else rest).append(o)
                    if len(comp) < 30 or len(rest) < 30:
                        continue
                    cell = dict(feat=key, level=lv, horizon=h,
                                comp_n=len(comp), rest_n=len(rest))
                    for m, fn in (("absret", lambda o: math.log(max(o["absret"], 1e-6))),
                                  ("range", lambda o: math.log(max(o["range"], 1e-6))),
                                  ("fvol", lambda o: math.log(o["fvol"]) if o["fvol"] else None)):
                        a = [fn(o) for o in comp]; a = [x for x in a if x is not None]
                        b = [fn(o) for o in rest]; b = [x for x in b if x is not None]
                        if len(a) < 20 or len(b) < 20:
                            continue
                        t, p = L.welch_t(a, b)
                        cell[m] = dict(comp_mean=st.mean(a), rest_mean=st.mean(b),
                                       ratio=math.exp(st.mean(a) - st.mean(b)), t=t, p=p)
                    # raw medians for readability
                    cell["absret_med_pct"] = dict(comp=round(100 * st.median([o["absret"] for o in comp]), 2),
                                                  rest=round(100 * st.median([o["absret"] for o in rest]), 2))
                    cell["range_med_pct"] = dict(comp=round(100 * st.median([o["range"] for o in comp]), 2),
                                                 rest=round(100 * st.median([o["range"] for o in rest]), 2))
                    # big-move rates (absolute thresholds of the coin's own scale)
                    thr = 0.10 if h == 10 else 0.15
                    k1 = sum(1 for o in comp if o["absret"] >= thr)
                    k2 = sum(1 for o in rest if o["absret"] >= thr)
                    z, pz = L.two_prop_z(k1, len(comp), k2, len(rest))
                    cell["bigmove"] = dict(thr=thr, comp_pct=round(100 * k1 / len(comp), 1),
                                           rest_pct=round(100 * k2 / len(rest), 1), z=z, p=pz)
                    # vol expansion ratio: forward 10d vol / trailing 20d vol
                    a = [o["volratio"] for o in comp if o["volratio"]]
                    b = [o["volratio"] for o in rest if o["volratio"]]
                    if a and b:
                        cell["volratio_med"] = dict(comp=round(st.median(a), 3), rest=round(st.median(b), 3))
                    # explosion relative to the day's own vol: |fwd ret| > 2 x trailing-20d sigma x sqrt(h)
                    ca = [o for o in comp if o["z"] is not None]
                    ra = [o for o in rest if o["z"] is not None]
                    if len(ca) >= 30 and len(ra) >= 30:
                        k1 = sum(1 for o in ca if o["z"] > 2.0)
                        k2 = sum(1 for o in ra if o["z"] > 2.0)
                        z, pz = L.two_prop_z(k1, len(ca), k2, len(ra))
                        cell["explode_2sigma"] = dict(comp_pct=round(100 * k1 / len(ca), 1),
                                                      rest_pct=round(100 * k2 / len(ra), 1), z=z, p=pz)
                    out["cells"].append(cell)

    # primary cells + permutation test
    prim = []
    for coin_feat, w, lv in (("bbw", 120, 0.20), ("bbw", 120, 0.15), ("atr", 120, 0.20), ("bbw", 180, 0.20)):
        key = "%s_p%d" % (coin_feat, w)
        pr = D["feats"][key]
        for h in HORIZONS:
            mask = [bool(pr[i] is not None and pr[i] <= lv) for i in range(n)]
            series = []
            for i in range(n):
                o = outcomes(D, i, h)
                series.append(math.log(max(o["range"], 1e-6)) if o else None)
            s1 = shift_pvalue(mask, series, None)
            series2 = []
            for i in range(n):
                o = outcomes(D, i, h)
                series2.append(math.log(max(o["absret"], 1e-6)) if o else None)
            s2 = shift_pvalue(mask, series2, None)
            prim.append(dict(feat=key, level=lv, horizon=h, n_comp=sum(mask),
                             range_logdiff=s1, absret_logdiff=s2))
    out["primary_permutation"] = prim

    # by calendar year: 10d forward range, compressed(bbw120<=20%) vs rest
    for y in sorted({d[:4] for d in D["days"]}):
        pr = D["feats"]["bbw_p120"]
        a, b = [], []
        for i in range(n):
            if D["days"][i][:4] != y:
                continue
            o = outcomes(D, i, 10)
            if o is None or pr[i] is None:
                continue
            (a if pr[i] <= 0.20 else b).append(o["range"])
        if len(a) >= 20 and len(b) >= 20:
            out["by_year"].append(dict(year=y, comp_n=len(a), rest_n=len(b),
                                       comp_med_pct=round(100 * st.median(a), 2),
                                       rest_med_pct=round(100 * st.median(b), 2),
                                       ratio=round(st.median(a) / st.median(b), 2)))
    return out


def trade_tag(D, signal_day, idx):
    """Compression state known at the signal close."""
    f = D["feats"]
    tags = {}
    for key, lv in (("bbw_p120", 0.20), ("bbw_p120", 0.15), ("atr_p120", 0.20), ("bbw_p180", 0.20)):
        pr = f[key][idx]
        tags["%s_le%.2f" % (key, lv)] = bool(pr is not None and pr <= lv)
    pr = f["bbw_p120"]
    tags["sqz_recent5"] = any(pr[j] is not None and pr[j] <= 0.20 for j in range(max(0, idx - 4), idx + 1))
    hi20 = max(D["closes"][max(0, idx - 20):idx]) if idx >= 21 else None
    tags["breakout20"] = bool(hi20 is not None and D["closes"][idx] > hi20)
    tags["sqz_breakout"] = bool(tags["sqz_recent5"] and tags["breakout20"])
    return tags


def trade_stats(trades):
    if not trades:
        return dict(n=0)
    rets = [t["ret_pct"] for t in trades]
    wins = [r for r in rets if r > 0]
    loss = [r for r in rets if r <= 0]
    whip = [t for t in trades if t["ret_pct"] < -2 and t["held"] <= 5]
    return dict(n=len(trades), win_rate_pct=round(100 * len(wins) / len(rets), 1),
                avg_ret_pct=round(st.mean(rets), 2), med_ret_pct=round(st.median(rets), 2),
                payoff=round(st.mean(wins) / abs(st.mean(loss)), 2) if wins and loss else None,
                avg_hold=round(st.mean([t["held"] for t in trades]), 1),
                whip_5d_pct=round(100 * len(whip) / len(trades), 1),
                sum_ret_pct=round(sum(rets), 1))


def h1b(D):
    days, bars, closes = D["days"], D["bars"], D["closes"]
    state, _, _ = L.state_map(days, closes)
    base = L.run_v7(bars, days, state)
    idx_of = {d: i for i, d in enumerate(days)}
    tagged = []
    for t in base["trades"]:
        tg = trade_tag(D, t["signal_day"], idx_of[t["signal_day"]])
        tagged.append(dict(t, **tg))
    out = dict(coin=D["coin"], baseline=L.metrics(base, days, L.buy_hold(bars, days)),
               groups={}, variants={}, by_era={})
    keys = ["bbw_p120_le0.20", "bbw_p120_le0.15", "atr_p120_le0.20", "bbw_p180_le0.20",
            "sqz_recent5", "breakout20", "sqz_breakout"]
    for k in keys:
        yes = [t for t in tagged if t[k]]
        no = [t for t in tagged if not t[k]]
        out["groups"][k] = dict(yes=trade_stats(yes), no=trade_stats(no),
                                perm=L.trade_perm(yes, no, "ret_pct"))

    # equity-level variants: only allow an entry when the tag is true
    def mask_fn(pred):
        return lambda d: pred(idx_of[d])

    variants = {
        "V7_comp20": ("only enter when BBwidth20 pct<=20% (120d)",
                      mask_fn(lambda i: D["feats"]["bbw_p120"][i] is not None and D["feats"]["bbw_p120"][i] <= 0.20)),
        "V7_comp15": ("only enter when BBwidth20 pct<=15% (120d)",
                      mask_fn(lambda i: D["feats"]["bbw_p120"][i] is not None and D["feats"]["bbw_p120"][i] <= 0.15)),
        "V7_atr20": ("only enter when ATR/price pct<=20% (120d)",
                     mask_fn(lambda i: D["feats"]["atr_p120"][i] is not None and D["feats"]["atr_p120"][i] <= 0.20)),
        "V7_no_comp20": ("enter only when NOT compressed (BBwidth>20th pct)",
                         mask_fn(lambda i: not (D["feats"]["bbw_p120"][i] is not None and D["feats"]["bbw_p120"][i] <= 0.20))),
        "V7_sqz_breakout": ("enter only on a 20d-high breakout within 5d of a squeeze",
                            mask_fn(lambda i: trade_tag(D, days[i], i)["sqz_breakout"])),
    }
    wins = {"full": (days[0], days[-1]), "old": ("1900-01-01", "2017-08-16"),
            "2018_2026": ("2018-01-01", L.END), "2023_2026": ("2023-08-26", L.END),
            "2026": ("2026-01-01", L.END)}
    gates = {name: {d: fn(d) for d in days} for name, (desc, fn) in variants.items()}
    for name, (desc, fn) in variants.items():
        out["variants"][name] = dict(desc=desc, windows={}, random_control={})
        for tag, (s0, s1) in wins.items():
            wm, r, _ = L.window(bars, days, state, s0, s1, allow_entry=fn)
            out["variants"][name]["windows"][tag] = wm
            if tag in ("full", "2018_2026", "2023_2026"):
                out["variants"][name]["random_control"][tag] = L.rand_gate_control(
                    bars, days, state, gates[name], s0, s1)
    for tag, (s0, s1) in wins.items():
        wm, r, _ = L.window(bars, days, state, s0, s1)
        out["by_era"].setdefault(tag, {})["V7"] = wm
        d_idx = {d: i for i, d in enumerate(days)}
        tr = [t for t in r["trades"]]
        for k in ("bbw_p120_le0.20", "atr_p120_le0.20", "sqz_breakout"):
            yes = [t for t in tr if trade_tag(D, t["signal_day"], d_idx[t["signal_day"]])[k]]
            no = [t for t in tr if not trade_tag(D, t["signal_day"], d_idx[t["signal_day"]])[k]]
            out["by_era"][tag][k] = dict(yes=trade_stats(yes), no=trade_stats(no))
    out["tagged_trades"] = tagged
    return out


def main():
    out = dict(config=dict(hypothesis="H1 volatility compression / squeeze", end=L.END,
                           cost_side=L.COST_SIDE, horizons=list(HORIZONS), windows=list(WINDOWS),
                           levels=list(LEVELS), shifts=SHIFTS), coins={})
    for coin in ("BTC", "ETH"):
        D = build(coin)
        a = h1a(D)
        b = h1b(D)
        out["coins"][coin] = dict(h1a=a, h1b=b)
        print("[%s] h1a cells %d  primary %d" % (coin, len(a["cells"]), len(a["primary_permutation"])))
        for c in a["cells"]:
            if c["feat"] in ("bbw_p120", "atr_p120") and c["horizon"] == 10 and c["level"] == 0.20:
                print("   %-8s lv%.2f h%d  range med %.2f%% vs %.2f%%  absret med %.2f%% vs %.2f%%  bigmove %.1f%% vs %.1f%%  (p_range %.4f)"
                      % (c["feat"], c["level"], c["horizon"], c["range_med_pct"]["comp"], c["range_med_pct"]["rest"],
                         c["absret_med_pct"]["comp"], c["absret_med_pct"]["rest"],
                         c["bigmove"]["comp_pct"], c["bigmove"]["rest_pct"],
                         c.get("range", {}).get("p") or -1))
        print("   trades base %d  win %.1f  avg %.2f" % (b["baseline"]["trades"], b["baseline"]["win_rate_pct"],
                                                        b["baseline"]["total_return_pct"]))
        for k, g in b["groups"].items():
            print("   %-18s yes n=%3d win %5s avg %7s | no n=%3d win %5s avg %7s"
                  % (k, g["yes"].get("n", 0), g["yes"].get("win_rate_pct"), g["yes"].get("avg_ret_pct"),
                     g["no"].get("n", 0), g["no"].get("win_rate_pct"), g["no"].get("avg_ret_pct")))
        for name, v in b["variants"].items():
            f = v["windows"]["full"]; w = v["windows"]["2018_2026"]
            print("   %-16s full: total %10.2f cagr %6.2f mdd %5.2f calmar %5s tr %3d exp %5.1f | 2018+: %8.2f cagr %6.2f calmar %5s"
                  % (name, f["total_return_pct"], f["cagr_pct"], f["mdd_pct"], f["calmar"], f["trades"],
                     f["exposure_pct"], w["total_return_pct"], w["cagr_pct"], w["calmar"]))
        for k, g in b["groups"].items():
            pm = g.get("perm")
            if pm:
                print("     perm %-18s diff_mean %+6.2f p=%.3f  diff_med %+5.2f p=%.3f"
                      % (k, pm["diff_mean"], pm["p_mean"], pm["diff_median"], pm["p_median"]))
    (L.BST / "vol_results.json").write_text(json.dumps(out, indent=1, default=str))
    print("wrote vol_results.json")


if __name__ == "__main__":
    main()
