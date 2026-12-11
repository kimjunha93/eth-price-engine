"""Axis 1 — statistics and diagnostics.

1. Single-horizon sleeves at 100% (is the ensemble gain really diversification, or just a
   faster/slower single rule doing the work?).
2. Circular block bootstrap (block 60 days, 2,000 draws) on the paired daily return series
   of ensemble vs baseline: distribution of the CAGR difference and MDD difference.
3. Cost sensitivity of the winner (round trip 0.40% instead of 0.20%).

Run: python3 vm2_axis1_stats.py -> vm2_axis1_stats.json
"""
import json
import math
import random
import statistics as st

import vm2_lib as M
import vm_lib as L
from vm2_axis1 import VARIANTS, round_trips, trip_stats

SINGLE = {"S10": (10, 14), "S10r": (10, 10), "S40": (40, 14), "S40r": (40, 21),
          "S60": (60, 14)}


def weights_from(parts, states, wd):
    w = {}
    for j, d in enumerate(wd):
        if j == 0:
            w[d] = {"A": 0.0}
            continue
        prev = wd[j - 1]
        w[d] = {"A": sum(wt for (wt, _, _), stt in zip(parts, states) if stt.get(prev))}
    return w


def run(bars, wd, w, cost=M.COST):
    res = M.run_port(wd, w, {"A": bars}, cost=cost)
    m = M.metrics(res, wd)
    m.update(trip_stats(round_trips(res, wd)))
    return m, res


def daily_rets(res, days):
    cv = [res["curve"][d] for d in days]
    return [cv[i] / cv[i - 1] - 1 if cv[i - 1] > 0 else -1.0 for i in range(1, len(cv))]


def cagr_from(rets, days_per_year=365.25):
    tot = 1.0
    for r in rets:
        tot *= (1 + r)
    yrs = len(rets) / days_per_year
    return tot ** (1 / yrs) - 1 if yrs > 0 and tot > 0 else -1.0


def mdd_from(rets):
    eq, peak, mdd = 1.0, 1.0, 0.0
    for r in rets:
        eq *= (1 + r)
        peak = max(peak, eq)
        mdd = max(mdd, 1 - eq / peak)
    return mdd


def block_bootstrap(a, b, iters=2000, block=60, seed=17):
    """a, b paired daily return series (same length). Circular block bootstrap of the pair."""
    rng = random.Random(seed)
    n = len(a)
    nb = math.ceil(n / block)
    d_cagr, d_mdd = [], []
    for _ in range(iters):
        idx = []
        for _ in range(nb):
            s = rng.randrange(n)
            idx.extend([(s + k) % n for k in range(block)])
        idx = idx[:n]
        ra = [a[i] for i in idx]
        rb = [b[i] for i in idx]
        d_cagr.append(cagr_from(ra) - cagr_from(rb))
        d_mdd.append(mdd_from(ra) - mdd_from(rb))
    d_cagr.sort()
    d_mdd.sort()
    q = lambda arr, p: arr[int(p * (len(arr) - 1))]
    return dict(d_cagr_obs_pct=round((cagr_from(a) - cagr_from(b)) * 100, 2),
                d_cagr_p5=round(q(d_cagr, 0.05) * 100, 2),
                d_cagr_med=round(q(d_cagr, 0.5) * 100, 2),
                d_cagr_p95=round(q(d_cagr, 0.95) * 100, 2),
                p_cagr_gt0=round(100 * sum(1 for x in d_cagr if x > 0) / len(d_cagr), 1),
                d_mdd_obs_pct=round((mdd_from(a) - mdd_from(b)) * 100, 2),
                p_mdd_better=round(100 * sum(1 for x in d_mdd if x < 0) / len(d_mdd), 1))


def main():
    out = dict(single={}, bootstrap={}, cost_sensitivity={})
    for coin in ("BTC", "ETH"):
        bars, days = M.coin_bars(coin)
        closes = [bars[d]["c"] for d in days]
        states_by = {}
        for name, parts in VARIANTS.items():
            states_by[name] = [M.state_series(days, closes, n, r) for (_, n, r) in parts]
        for tag in ("full", "2018", "2023"):
            wd = M.sub_days(days, tag)
            base_m, base_res = run(bars, wd, weights_from(VARIANTS["V7"], states_by["V7"], wd))
            ens_m, ens_res = run(bars, wd, weights_from(VARIANTS["E3A"], states_by["E3A"], wd))
            ensb_m, ensb_res = run(bars, wd, weights_from(VARIANTS["E3B"], states_by["E3B"], wd))
            out.setdefault("bootstrap", {}).setdefault(coin, {})[tag] = dict(
                E3A_vs_V7=block_bootstrap(daily_rets(ens_res, wd), daily_rets(base_res, wd)),
                E3B_vs_V7=block_bootstrap(daily_rets(ensb_res, wd), daily_rets(base_res, wd)),
                n_days=len(wd))
            print("[%s %s] bstrap E3A dCAGR %s p>0 %s | E3B dCAGR %s p>0 %s"
                  % (coin, tag, out["bootstrap"][coin][tag]["E3A_vs_V7"]["d_cagr_obs_pct"],
                     out["bootstrap"][coin][tag]["E3A_vs_V7"]["p_cagr_gt0"],
                     out["bootstrap"][coin][tag]["E3B_vs_V7"]["d_cagr_obs_pct"],
                     out["bootstrap"][coin][tag]["E3B_vs_V7"]["p_cagr_gt0"]))
        # single horizons, full history + 2023 KRW
        out["single"][coin] = {}
        for tag in ("full", "2018", "2023"):
            wd = M.sub_days(days, tag)
            rec = {}
            for name, (n, r) in SINGLE.items():
                stt = M.state_series(days, closes, n, r)
                w = {}
                for j, d in enumerate(wd):
                    w[d] = {"A": 1.0 if j > 0 and stt.get(wd[j - 1]) else 0.0}
                m, _ = run(bars, wd, w)
                rec[name] = m
            m, _ = run(bars, wd, weights_from(VARIANTS["V7"], states_by["V7"], wd))
            rec["V7"] = m
            out["single"][coin][tag] = rec
            print("[%s %s] single-horizon CAGR: %s" % (coin, tag, " ".join(
                "%s %.1f/%.2f" % (k, v["cagr_pct"], v["calmar"]) for k, v in rec.items())))

    # cost sensitivity: double the one-side cost (round trip ~0.3998%)
    for coin in ("BTC", "ETH"):
        bars, days = M.coin_bars(coin)
        closes = [bars[d]["c"] for d in days]
        out["cost_sensitivity"][coin] = {}
        for tag in ("full", "2018"):
            wd = M.sub_days(days, tag)
            rec = {}
            for name in ("V7", "E3A"):
                parts = VARIANTS[name]
                stt = [M.state_series(days, closes, n, r) for (_, n, r) in parts]
                w = weights_from(parts, stt, wd)
                for ctag, c in (("rt0.20", 0.0010), ("rt0.40", 0.0020)):
                    m, _ = run(bars, wd, w, cost=c)
                    rec["%s_%s" % (name, ctag)] = dict(cagr_pct=m["cagr_pct"], mdd_pct=m["mdd_pct"],
                                                       calmar=m["calmar"])
            out["cost_sensitivity"][coin][tag] = rec
            print("[%s %s] cost sensitivity: %s" % (coin, tag, rec))

    (M.BST / "vm2_axis1_stats.json").write_text(json.dumps(out, indent=1, default=str))
    print("wrote vm2_axis1_stats.json")


if __name__ == "__main__":
    main()
