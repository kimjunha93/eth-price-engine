"""Diagnostics for the regime-conditional exit delay: where the R2/R3-vs-D1 equity difference is made.

Attribution uses daily log-return differences of the daily-marked equity curves:
    diff[d] = ln(curve_V[d]/curve_V[d-1]) - ln(curve_D1[d]/curve_D1[d-1])
When both curves are long at the same price ratio the difference is zero, so the whole
difference lands on the days where one holds and the other does not (usually the D1 exit day).
Consecutive days of the same holding state are joined into episodes.

Run: python3 v7_regime_delay_diag.py  ->  prints + v7_regime_delay_diag.json
"""
import json
import math
import pathlib

import v7_regime_delay as G

BST = pathlib.Path(__file__).parent
WINDOWS = {"primary_2018_2026": ("2018-01-01", G.END),
           "recent_2023_2026": ("2023-08-26", G.END),
           "full_history": ("1900-01-01", G.END)}
OUT = {}


def curve_map(cell):
    return {d: v for d, v in cell["curve"].items()}


def episodes(days, base, var, price):
    eps, cur = [], None
    for i in range(1, len(days)):
        d, p = days[i], days[i - 1]
        rb = base[d] / base[p]
        rv = var[d] / var[p]
        diff = math.log(rv) - math.log(rb)
        who = None
        if abs(diff) > 1e-12:
            if rb == 1.0 and rv != 1.0:
                who = "V_long_only"
            elif rv == 1.0 and rb != 1.0:
                who = "D1_long_only"
            else:
                who = "both_shift"
        if cur is None or cur["who"] != who:
            if cur is not None:
                eps.append(cur)
            cur = dict(who=who, start=d, end=d, n=1, diff_pct=diff * 100, price_start=price[p])
        else:
            cur["end"] = d
            cur["n"] += 1
            cur["diff_pct"] += diff * 100
        cur["price_end"] = price[d]
    if cur is not None:
        eps.append(cur)
    return eps


def mdd_span(curve, days):
    peak, pk_day, best, span = -1e9, None, 0.0, None
    for d in days:
        v = curve[d]
        if v > peak:
            peak, pk_day = v, d
        dd = 1 - v / peak
        if dd > best:
            best, span = dd, (pk_day, d)
    return dict(mdd_pct=round(best * 100, 2), peak_day=span[0], trough_day=span[1])


def main():
    R = json.loads((BST / "v7_regime_delay_results.json").read_text())
    for coin in ("BTC", "ETH"):
        D = G.build(coin)
        price = {d: D["bars"][d]["c"] for d in D["days"]}
        ent = {}
        curves = {}
        for tag, (s0, s1) in WINDOWS.items():
            for v in ("D1", "R2", "R3"):
                if tag == "full_history":
                    curves[(tag, v)] = G.run_all(D, v)["curve"]
                else:
                    curves[(tag, v)] = G.window_run(D, v, s0, s1)[1]["curve"]
        for tag, (s0, s1) in WINDOWS.items():
            base = curves[(tag, "D1")]
            wd = sorted(d for d in base if s0 <= d <= s1)
            w = dict(mdd={v: mdd_span(curves[(tag, v)], wd) for v in ("D1", "R2", "R3")},
                     per_variant={})
            for v in ("R2", "R3"):
                var = curves[(tag, v)]
                eps = episodes(wd, base, var, price)
                by_year = {}
                for e in eps:
                    if e["who"] not in ("V_long_only", "D1_long_only", "both_shift"):
                        continue
                    row = by_year.setdefault(e["start"][:4], dict(delay_cost_pct=0.0, gap_saved_pct=0.0,
                                                                  net_pct=0.0, var_long_days=0,
                                                                  d1_long_days=0, shift_days=0))
                    if e["who"] == "V_long_only":
                        row["delay_cost_pct"] += e["diff_pct"]
                        row["var_long_days"] += e["n"]
                    elif e["who"] == "D1_long_only":
                        row["delay_cost_pct"] += e["diff_pct"]
                        row["d1_long_days"] += e["n"]
                    else:
                        row["gap_saved_pct"] += e["diff_pct"]
                        row["shift_days"] += e["n"]
                    row["net_pct"] += e["diff_pct"]
                w["per_variant"][v] = dict(
                    by_year={y: {k: round(x, 2) for k, x in r.items()} for y, r in sorted(by_year.items())},
                    total_diff_pct=round(sum(e["diff_pct"] for e in eps
                                             if e["who"] in ("V_long_only", "D1_long_only", "both_shift")), 2),
                    delay_cost_pct=round(sum(e["diff_pct"] for e in eps
                                             if e["who"] in ("V_long_only", "D1_long_only")), 2),
                    gap_saved_pct=round(sum(e["diff_pct"] for e in eps if e["who"] == "both_shift"), 2),
                    var_long_episodes=sum(1 for e in eps if e["who"] == "V_long_only"),
                    var_long_days=sum(e["n"] for e in eps if e["who"] == "V_long_only"),
                    d1_long_episodes=sum(1 for e in eps if e["who"] == "D1_long_only"),
                    d1_long_days=sum(e["n"] for e in eps if e["who"] == "D1_long_only"),
                    worst=[dict(start=e["start"], end=e["end"], n=e["n"],
                                diff_pct=round(e["diff_pct"], 2),
                                move_pct=round((e["price_end"] / e["price_start"] - 1) * 100, 2))
                           for e in sorted([e for e in eps if e["who"] == "V_long_only"],
                                           key=lambda x: x["diff_pct"])[:5]],
                    best=[dict(start=e["start"], end=e["end"], n=e["n"],
                               diff_pct=round(e["diff_pct"], 2),
                               move_pct=round((e["price_end"] / e["price_start"] - 1) * 100, 2))
                          for e in sorted([e for e in eps if e["who"] == "V_long_only"],
                                          key=lambda x: -x["diff_pct"])[:5]])
            ent[tag] = w
        OUT[coin] = ent
        print("=" * 18, coin)
        for tag in WINDOWS:
            print(" ", tag, "MDD:", ent[tag]["mdd"])
            for v in ("R2", "R3"):
                p = ent[tag]["per_variant"][v]
                print("   ", v, "net %+.2f%% = delay cost %+.2f%% + gap saved %+.2f%% | var-long %d eps/%d d" % (
                    p["total_diff_pct"], p["delay_cost_pct"], p["gap_saved_pct"],
                    p["var_long_episodes"], p["var_long_days"]))
                print("      worst:", p["worst"][:3])
                print("      best :", p["best"][:3])
    (BST / "v7_regime_delay_diag.json").write_text(json.dumps(OUT, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
