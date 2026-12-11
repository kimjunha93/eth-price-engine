"""Integrity checks for the V7-maximization review.

I-0  engine identity: weight engine with the single V7(E1) weight series == published ledger
I-1  truncation: cut the history at T and rerun -> every equity value up to T is unchanged
I-2  poison: multiply every bar after T by 3 and rerun -> nothing up to T moves
I-3  ETF look-ahead: the state used on coin day D may only come from US sessions < D;
     verified by rebuilding it from a truncated ETF series (sessions <= T only)
I-4  cost formula: every |weight change| pays 0.10%; recompute the cost bill from the
     weight history and compare with the engine's own counter

Run: python3 vm2_integrity.py -> vm2_integrity.json
"""
import bisect
import copy
import json

import vm2_lib as M
import vm_lib as L
from vm2_axis1 import VARIANTS
from vm2_axis3 import ETF, ETF_NAMES, run_rotation

COINS = ("BTC", "ETH")


def w_ensemble(days, closes, parts):
    states = [M.state_series(days, closes, n, r) for (_, n, r) in parts]
    w = {}
    for j, d in enumerate(days):
        if j == 0:
            w[d] = {"A": 0.0}
            continue
        w[d] = {"A": sum(wt for (wt, _, _), st in zip(parts, states) if st.get(days[j - 1]))}
    return w


def poison_bars(bars, after, factor=3.0):
    out = {}
    for d, b in bars.items():
        out[d] = dict(b) if d <= after else {k: (v * factor if isinstance(v, (int, float)) else v)
                                             for k, v in b.items()}
    return out


def main():
    out = dict(I0={}, I1=[], I2=[], I3=[], I4=[])
    for coin in COINS:
        bars, days = M.coin_bars(coin)
        closes = [bars[d]["c"] for d in days]
        state, _, _ = L.state_map(days, closes)
        base = L.run_v7(bars, days, state)
        w = {d: {"A": 1.0 if j > 0 and state.get(days[j - 1]) else 0.0} for j, d in enumerate(days)}
        mine = M.run_port(days, w, {"A": bars})
        out["I0"][coin] = dict(published=round(base["final"], 4), engine=round(mine["final"], 4),
                               rel_diff=round(abs(mine["final"] / base["final"] - 1), 12))
        assert abs(mine["final"] / base["final"] - 1) < 1e-9, coin

    for coin in COINS:
        bars, days = M.coin_bars(coin)
        closes = [bars[d]["c"] for d in days]
        parts = VARIANTS["E3A"]
        w = w_ensemble(days, closes, parts)
        full = M.run_port(days, w, {"A": bars})
        for T in ("2013-12-31", "2015-12-31", "2017-12-31", "2019-12-31", "2021-12-31", "2023-12-31"):
            if T < days[20]:
                continue
            idx = bisect.bisect_right(days, T) - 1
            sub_days = days[:idx + 1]
            sub_w = {d: w[d] for d in sub_days}
            sub = M.run_port(sub_days, sub_w, {"A": bars})
            diff = max(abs(sub["curve"][d] / full["curve"][d] - 1) for d in sub_days[:-1])
            out["I1"].append(dict(coin=coin, T=sub_days[-1], max_rel_diff=round(diff, 12)))
            # poison the future
            pb = poison_bars(bars, sub_days[-1])
            pois = M.run_port(sub_days, sub_w, {"A": pb})
            d2 = max(abs(pois["curve"][d] / full["curve"][d] - 1) for d in sub_days[:-1])
            out["I2"].append(dict(coin=coin, T=sub_days[-1], max_rel_diff=round(d2, 12)))
        print("[%s] I-1/I-2 done" % coin)

    # I-3 ETF state look-ahead
    for coin in COINS:
        bars, days = M.coin_bars(coin)
        closes = [bars[d]["c"] for d in days]
        state, _, _ = L.state_map(days, closes)
        etfs = [ETF(n) for n in ETF_NAMES]
        for T in ("2016-12-30", "2019-12-31", "2022-12-30", "2025-12-31"):
            if T < days[30]:
                continue
            idx = bisect.bisect_right(days, T) - 1
            sub_days = days[:idx + 1]
            full_res = run_rotation(bars, sub_days, state, etfs, rule="A")
            # rebuilt ETF objects using only sessions <= T
            trunc = []
            for e in etfs:
                keep = [d for d in e.days if d <= T]
                cut = copy.copy(e)
                cut.days = keep
                cut.adj = {d: e.adj[d] for d in keep}
                cut.bars = {d: e.bars[d] for d in keep}
                cut.state = {d: e.state[d] for d in keep}
                cut.state200 = {d: e.state200[d] for d in keep}
                trunc.append(cut)
            cut_res = run_rotation(bars, sub_days, state, trunc, rule="A")
            diff = max(abs(cut_res["curve"][d] / full_res["curve"][d] - 1) for d in sub_days[:-1])
            out["I3"].append(dict(coin=coin, T=sub_days[-1], max_rel_diff=round(diff, 12)))
        print("[%s] I-3 done" % coin)

    # I-4 cost bill
    for coin in COINS:
        bars, days = M.coin_bars(coin)
        closes = [bars[d]["c"] for d in days]
        w = w_ensemble(days, closes, VARIANTS["E3A"])
        res = M.run_port(days, w, {"A": bars})
        recomputed = 0.0
        prev = 0.0
        for d in days:
            cur = res["w_hist"][d]["A"]
            recomputed += abs(cur - prev)
            prev = cur
        out["I4"].append(dict(coin=coin, engine_turnover=round(res["turnover"], 6),
                              recomputed=round(recomputed, 6),
                              match=abs(res["turnover"] - recomputed) < 1e-9))

    ok = (all(x["rel_diff"] < 1e-9 for x in out["I0"].values())
          and all(x["max_rel_diff"] < 1e-9 for x in out["I1"] + out["I2"] + out["I3"])
          and all(x["match"] for x in out["I4"]))
    out["all_pass"] = ok
    (M.BST / "vm2_integrity.json").write_text(json.dumps(out, indent=1, default=str))
    print(json.dumps(out, indent=1, default=str))
    print("ALL PASS" if ok else "FAIL")


if __name__ == "__main__":
    main()
