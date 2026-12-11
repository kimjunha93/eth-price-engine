"""Combination check — 50/50 BTC/ETH book (sub-accounts of 0.5 each, no cross-rebalancing).

P0 V7(E1) both · P1 E3A both · P2 E3A BTC + V7 ETH · P3 P2 with vol target 60%/cap 1.25x on BTC
"""
import json
import sys

import vm2_lib as M
import vm_lib as L
from vm2_axis1 import VARIANTS

VT = (0.60, 1.25)


def weights(coin, days, key):
    bars = M.coin_bars(coin)[0]
    closes = [bars[d]["c"] for d in days]
    parts = VARIANTS["V7"] if key == "V7" else VARIANTS["E3A"]
    states = [M.state_series(days, closes, n, r) for (_, n, r) in parts]
    volmap = M.vol20(days, closes)
    w = {}
    for j, d in enumerate(days):
        if j == 0:
            w[d] = {"A": 0.0}
            continue
        prev = days[j - 1]
        ens = sum(wt for (wt, _, _), st in zip(parts, states) if st.get(prev))
        if ens <= 0:
            w[d] = {"A": 0.0}
            continue
        if key == "E3Avt":
            v = volmap.get(prev)
            ens = ens * (min(VT[1], VT[0] / v) if v and v > 0 else 0.0)
        w[d] = {"A": ens}
    return w


def curve(coin, days, key):
    bars = M.coin_bars(coin)[0]
    return M.run_port(days, weights(coin, days, key), {"A": bars})["curve"]


def stats(c, days):
    peak, mdd = 1e-12, 0.0
    for d in days:
        peak = max(peak, c[d])
        mdd = max(mdd, 1 - c[d] / peak)
    yrs = len(days) / 365.25
    cagr = c[days[-1]] ** (1 / yrs) - 1 if c[days[-1]] > 0 else -1.0
    return dict(total_return_pct=round((c[days[-1]] - 1) * 100, 2), cagr_pct=round(cagr * 100, 2),
                mdd_pct=round(mdd * 100, 2), calmar=round(cagr / mdd, 2) if mdd > 0 else None)


def main():
    ed = M.coin_bars("ETH")[1]
    out = {}
    for tag in ("full", "2018", "2023"):
        days = [d for d in ed if M.WINDOWS[tag][0] <= d <= M.WINDOWS[tag][1]]
        print("[tag %s] %s..%s n=%d" % (tag, days[0], days[-1], len(days)), flush=True)
        bv = curve("BTC", days, "V7")
        ev = curve("ETH", days, "V7")
        be = curve("BTC", days, "E3A")
        ee = curve("ETH", days, "E3A")
        bvt = curve("BTC", days, "E3Avt")
        print("  curves done", flush=True)
        combos = {
            "P0_V7_both": {d: 0.5 * bv[d] + 0.5 * ev[d] for d in days},
            "P1_E3A_both": {d: 0.5 * be[d] + 0.5 * ee[d] for d in days},
            "P2_E3A_BTC_V7_ETH": {d: 0.5 * be[d] + 0.5 * ev[d] for d in days},
            "P3_E3Avt_BTC_V7_ETH": {d: 0.5 * bvt[d] + 0.5 * ev[d] for d in days},
        }
        out[tag] = {k: stats(c, days) for k, c in combos.items()}
        for k, v in out[tag].items():
            print("   %-22s total %12.2f%% cagr %6.2f mdd %5.2f calmar %5s"
                  % (k, v["total_return_pct"], v["cagr_pct"], v["mdd_pct"], v["calmar"]), flush=True)
    (M.BST / "vm2_combo.json").write_text(json.dumps(out, indent=1))
    print("wrote vm2_combo.json")


if __name__ == "__main__":
    main()
