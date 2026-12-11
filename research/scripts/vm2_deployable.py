"""Deployable (spot-only, no leverage) candidates for the final recommendation.

BTC: 3-horizon ensemble (E3A) with optional inverse-vol sizing capped at 1.0x (pure spot:
the cap only ever REDUCES size, so no margin is needed). Same engine, same one-side 0.10%.

Run: python3 vm2_deployable.py -> vm2_deployable.json
"""
import json

import vm2_lib as M
import vm_lib as L
from vm2_axis1 import VARIANTS

CASES = [("V7", VARIANTS["V7"], None),
         ("E3A", VARIANTS["E3A"], None),
         ("E3A_vt40_cap1.0", VARIANTS["E3A"], (0.40, 1.0)),
         ("E3A_vt50_cap1.0", VARIANTS["E3A"], (0.50, 1.0)),
         ("E3A_vt60_cap1.0", VARIANTS["E3A"], (0.60, 1.0))]


def legs(coin, krw=False, tag="full"):
    if krw:
        bars = M.krw_bars(coin)
        uc = M.usdt_closes(coin)
        days_all = sorted(uc)
        closes_all = [uc[d] for d in days_all]
        days = sorted(d for d in bars if "2023-08-26" <= d <= "2026-12-08")
    else:
        bars, days_all = M.coin_bars(coin)
        closes_all = [bars[d]["c"] for d in days_all]
        days = M.sub_days(days_all, tag)
    return bars, days_all, closes_all, days


def run(bars, days_all, closes_all, days, parts, vt):
    states = [M.state_series(days_all, closes_all, n, r) for (_, n, r) in parts]
    vol = M.vol20(days_all, closes_all)
    w = {}
    for j, d in enumerate(days):
        if j == 0:
            w[d] = {"A": 0.0}
            continue
        prev = days[j - 1]
        e = sum(wt for (wt, _, _), st in zip(parts, states) if st.get(prev))
        if vt and e > 0:
            v = vol.get(prev)
            e = min(vt[1], vt[0] / v) * e if v and v > 0 else 0.0
        w[d] = {"A": min(e, 1.0)}
    res = M.run_port(days, w, {"A": bars})
    m = M.metrics(res, days)
    return dict(total_return_pct=m["total_return_pct"], cagr_pct=m["cagr_pct"],
                mdd_pct=m["mdd_pct"], calmar=m["calmar"], exposure_pct=m["exposure_pct"],
                days=len(days), first=days[0], last=days[-1])


def main():
    out = {}
    for coin in ("BTC", "ETH"):
        out[coin] = {}
        for tag in ("full", "2018"):
            bars, da, ca, days = legs(coin, tag=tag)
            out[coin][tag] = {name: run(bars, da, ca, days, parts, vt) for name, parts, vt in CASES}
        bars, da, ca, kd = legs(coin, krw=True)
        out[coin]["2023_krw"] = {name: run(bars, da, ca, kd, parts, vt) for name, parts, vt in CASES}
        for tag in ("full", "2018", "2023_krw"):
            print("[%s %s]" % (coin, tag))
            for k, v in out[coin][tag].items():
                print("   %-18s total %10.2f%% cagr %6.2f mdd %5.2f calmar %5s exp %5.1f%%"
                      % (k, v["total_return_pct"], v["cagr_pct"], v["mdd_pct"], v["calmar"],
                         v["exposure_pct"]))
    (M.BST / "vm2_deployable.json").write_text(json.dumps(out, indent=1))
    print("wrote vm2_deployable.json")


if __name__ == "__main__":
    main()
