#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Test 11 supplement: phase-aligned comparison. Bithumb daily bars close 00:00 KST while Upbit and
Binance daily bars close 09:00 KST, so same-label returns are only ~0.5 correlated. Here Bithumb
09:00-09:00 KST daily bars are rebuilt from the 1h candles (only days with all 24 hourly bars are used),
giving a like-for-like 09:00 KST comparison across all three exchanges."""
import os
import sys
from datetime import date as _d, timedelta

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import core  # noqa
import audit_lib as al  # noqa

START, END = core.COMMON_START, core.END_DATE


def bithumb_0900_from_hourly(coin):
    h = core.load_hourly(coin)
    idx = h["idx"]
    days = sorted(set(t[:10] for t in h["ts"]))
    D_out, O, H, L, C = [], [], [], [], []
    for D in days:
        keys = []
        ok = True
        for k in range(24):
            hr = 9 + k
            dd = D
            if hr >= 24:
                dd = (_d.fromisoformat(D) + timedelta(days=1)).isoformat()
                hr -= 24
            key = f"{dd}T{hr:02d}:00:00"
            if key not in idx:
                ok = False
                break
            keys.append(key)
        if not ok:
            continue
        ids = [idx[x] for x in keys]
        D_out.append(D)
        O.append(h["o"][ids[0]])
        H.append(float(np.max(h["h"][ids])))
        L.append(float(np.min(h["l"][ids])))
        C.append(h["c"][ids[-1]])
    return {"coin": coin, "dates": D_out, "o": np.asarray(O), "h": np.asarray(H), "l": np.asarray(L),
            "c": np.asarray(C), "idx": {x: i for i, x in enumerate(D_out)}}


def main():
    t11 = al.load_result("test11_cross_exchange")
    b9 = {c: bithumb_0900_from_hourly(c) for c in core.COINS}
    u = core.load_daily(os.path.join(al.BASE, "data", "upbit_daily.csv"))
    n = core.load_daily(os.path.join(al.BASE, "data", "binance_daily.csv"))
    # common calendar of all three at 09:00 alignment: dates present in every exchange/coin
    ex_all = {"bithumb_0900": b9, "upbit": u, "binance": n}
    dates = [d for d in b9["BTC"]["dates"] if START <= d <= END]
    for nm, mm in ex_all.items():
        for c in core.COINS:
            dates = [d for d in dates if d in mm[c]["idx"]]
    print("aligned calendar days:", len(dates), dates[0], dates[-1])
    out = {"window": [dates[0], dates[-1]],
           "note": "빗썸 1시간봉으로 09:00 KST 마감 일봉을 재구성(24시간 모두 있는 날만). 업비트·바이낸스 일봉(09:00 KST 마감)과 같은 위상."}
    ex = {"bithumb_0900": {c: b9[c] for c in core.COINS}, "upbit": u, "binance": n}
    out["basket"] = {}
    sig_store = {}
    ret_store = {}
    for name, m in ex.items():
        sl = {}
        per = {}
        for c in core.COINS:
            d = m[c]
            s0, s1 = dates[0], dates[-1]
            r = al.run_sleeve(m, c, s0, s1)
            # reindex to the aligned calendar (forward fill)
            eqm = {r["dates"][i]: r["eq"][i] for i in range(len(r["dates"]))}
            posm = {r["dates"][i]: bool(r["pos"][i]) for i in range(len(r["dates"]))}
            arr, arrp = [], []
            last = float(r["eq"][0])
            lastp = bool(r["pos"][0])
            for x in dates:
                if x in eqm:
                    last = float(eqm[x])
                    lastp = posm[x]
                arr.append(last)
                arrp.append(lastp)
            r2 = dict(r)
            r2["eq"] = np.asarray(arr)
            r2["pos"] = np.asarray(arrp, dtype=bool)
            r2["dates"] = dates
            sl[c] = r2
            mm = core.summary_metrics(r["eq"], r["dates"], r["trades"], 1 - r["pos"].astype(float))
            per[c] = {"cagr": mm["cagr"], "mdd": mm["mdd"], "sharpe": mm["sharpe"], "trades": mm["trades"]}
        m10, b = al.basket_metrics(sl, list(sl.keys()))
        m3, _ = al.basket_metrics(sl, core.MAJORS)
        out["basket"][name] = {"all10": {k: m10[k] for k in ("cagr", "mdd", "sharpe", "calmar", "trades", "win_rate", "payoff")},
                               "majors3": {k: m3[k] for k in ("cagr", "mdd", "sharpe", "calmar", "trades", "win_rate")},
                               "per_coin": per}
        # signal map & V7 daily returns
        for c in core.COINS:
            d = m[c]
            s = core.v7_signal(d["c"])
            sig_store[(name, c)] = {dt: bool(s[i]) for i, dt in enumerate(d["dates"]) if dt in d["idx"]}
            if c in sl:
                e = sl[c]["eq"]
                ret_store[(name, c)] = {dates[i]: float(e[i] / e[i - 1] - 1) for i in range(1, len(e))}
    # signal agreement & return corr pairwise
    out["agreement"] = {}
    out["ret_corr"] = {}
    for a, bb in (("bithumb_0900", "upbit"), ("bithumb_0900", "binance"), ("upbit", "binance")):
        ags, cors = [], []
        for c in core.COINS:
            sa, sb = sig_store[(a, c)], sig_store[(bb, c)]
            common = sorted(set(sa) & set(sb) & set(dates))
            ags.append(float(np.mean([sa[x] == sb[x] for x in common])))
            ra, rb = ret_store.get((a, c)), ret_store.get((bb, c))
            if ra and rb:
                dts = sorted(set(ra) & set(rb))
                cors.append(float(np.corrcoef([ra[x] for x in dts], [rb[x] for x in dts])[0, 1]))
        out["agreement"][f"{a}_vs_{bb}"] = float(np.mean(ags))
        out["ret_corr"][f"{a}_vs_{bb}"] = float(np.nanmean(cors))
    t11["phase_aligned_0900"] = out
    al.save_result("test11_cross_exchange", t11)
    print({k: (round(v["all10"]["cagr"], 3), round(v["all10"]["mdd"], 3)) for k, v in out["basket"].items()})
    print(out["agreement"], out["ret_corr"])


if __name__ == "__main__":
    main()
