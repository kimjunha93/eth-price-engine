"""Integrity checks for the volatility/macro review.

I-1  truncation: rebuild everything on bars <= T; trades closed before T must be identical.
I-2  poison: multiply every crypto bar after T by 3; states/trades up to T must not move.
I-3  macro lookahead: recompute each gate for a sample of crypto days using ONLY macro bars
     dated <= that day and compare with the gate map actually used.
"""
import json
import random
import sys

import vm_lib as L
import vm_macro as M

random.seed(5)


def trunc_check(bars, days, T):
    sub_bars = {d: bars[d] for d in days if d <= T}
    sub_days = [d for d in days if d <= T]
    st_sub, _, _ = L.state_map(sub_days, [sub_bars[d]["c"] for d in sub_days])
    sub = L.run_v7(sub_bars, sub_days, st_sub)
    st_full, _, _ = L.state_map(days, [bars[d]["c"] for d in days])
    full = L.run_v7(bars, days, st_full)
    key = lambda t: (t["entry_day"], t["exit_day"], round(t["entry_px"], 6), round(t["exit_px"], 6))
    ref = [t for t in full["trades"] if t["exit_day"] < T]
    got = [t for t in sub["trades"] if t["exit_day"] < T]
    return dict(cut=T, checked=len(ref), got=len(got),
                mismatches=sum(1 for a, b in zip(map(key, ref), map(key, got)) if a != b),
                ok=(len(ref) == len(got) and
                    all(a == b for a, b in zip(map(key, ref), map(key, got)))))


def poison_check(bars, days, T, factor=3.0):
    pb = {d: (dict(bars[d]) if d <= T else {k: bars[d][k] * factor for k in "ohlc"}) for d in days}
    st_p, _, _ = L.state_map(days, [pb[d]["c"] for d in days])
    st_f, _, _ = L.state_map(days, [bars[d]["c"] for d in days])
    feat_mism = sum(1 for d in days if d <= T and st_p[d] != st_f[d])
    pois = L.run_v7(pb, days, st_p)
    full = L.run_v7(bars, days, st_f)
    key = lambda t: (t["entry_day"], t["exit_day"], round(t["entry_px"], 6), round(t["exit_px"], 6))
    ref = [t for t in full["trades"] if t["exit_day"] < T]
    got = [t for t in pois["trades"] if t["exit_day"] < T]
    return dict(cut=T, state_checks=sum(1 for d in days if d <= T), state_mismatches=feat_mism,
                trades_checked=len(ref),
                trade_mismatches=sum(1 for a, b in zip(map(key, ref), map(key, got)) if a != b),
                ok=(feat_mism == 0 and len(ref) == len(got) and
                    all(a == b for a, b in zip(map(key, ref), map(key, got)))))


def macro_lookahead_check(macro, gates, crypto_days, sample=400):
    """For each sampled crypto day, rebuild the gate value from macro bars <= that day only."""
    bad = 0
    checked = 0
    for d in random.sample(crypto_days, min(sample, len(crypto_days))):
        md = L.asof(macro["days"], d, macro["shift"])
        checked += 1
        if md is None:
            continue
        for gname, fn in gates.items():
            v = bool(fn(macro["byday"][md]))
            if gates_map_value(gates, gname, d) != v:
                bad += 1
    return dict(checked=checked, gates=len(gates), mismatches=bad, ok=bad == 0)


def gates_map_value(holder, name, d):
    return holder["_maps"][name][d]


def main():
    out = {}
    dxy, qqq, tnx = M.macro_series("DXY"), M.macro_series("QQQ"), M.macro_series("TNX")
    for coin in ("BTC", "ETH"):
        bars, days = L.splice(coin)
        cuts = [c for c in ("2013-12-31", "2015-12-31", "2017-12-31", "2019-12-31",
                            "2021-12-31", "2023-12-31") if days[0] < c < days[-1]]
        rec = dict(truncation=[trunc_check(bars, days, c) for c in cuts],
                   poison=[poison_check(bars, days, c) for c in cuts[:3]])
        allg = {}
        allg.update(M.DXY_GATES); allg.update(M.QQQ_GATES); allg.update(M.TNX_GATES)
        holder = {}
        for name, macro in (("DXY", dxy), ("QQQ", qqq), ("TNX", tnx)):
            maps = {g: M.gate_map(macro, f, days) for g, f in
                    (M.DXY_GATES.items() if name == "DXY" else
                     M.QQQ_GATES.items() if name == "QQQ" else M.TNX_GATES.items())}
            bad = 0
            for d in random.sample(days, 300):
                md = L.asof(macro["days"], d, 0)
                if md is None:
                    continue
                for g, f in ((M.DXY_GATES if name == "DXY" else
                              M.QQQ_GATES if name == "QQQ" else M.TNX_GATES).items()):
                    if maps[g][d] != bool(f(macro["byday"][md])):
                        bad += 1
            rec["macro_lookahead_" + name] = dict(checked=300, gates=len(maps), mismatches=bad,
                                                  ok=bad == 0)
        out[coin] = rec
        print(coin, "trunc", all(x["ok"] for x in rec["truncation"]),
              "poison", all(x["ok"] for x in rec["poison"]),
              "macro", {k: v["ok"] for k, v in rec.items() if k.startswith("macro")})
    (L.BST / "integrity_results.json").write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1)[:1500])


if __name__ == "__main__":
    main()
