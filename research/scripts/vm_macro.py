"""Hypothesis 2 — macro liquidity filters (DXY dollar index, QQQ Nasdaq, US10Y).

Timing rule (no lookahead):
    A crypto daily bar dated D closes at 00:00 UTC of D+1 (= 09:00 KST D+1).
    The US cash session dated D closes at 16:00 ET D = 20:00/21:00 UTC D, i.e. 3-4 hours
    BEFORE that. So at the crypto close of day D the newest complete US bar is the one
    dated D. Primary alignment therefore uses the macro bar with date <= D.
    A conservative variant (macro date < D, one extra session of lag) is reported too.

Run: python3 vm_macro.py  ->  macro_results.json
"""
import json
import math
import random
import statistics as st

import vm_lib as L

random.seed(20261211)
RAND_ITERS = 300


def macro_series(name, shift=0):
    bars = L.load_macro(name)
    days = sorted(bars)
    closes = [bars[d]["c"] for d in days]
    s20, s50 = L.sma(closes, 20), L.sma(closes, 50)
    idx = {d: i for i, d in enumerate(days)}
    out = {}
    for d in days:
        i = idx[d]
        chg20 = (closes[i] / closes[i - 20] - 1) if i >= 20 else None
        out[d] = dict(c=closes[i], s20=s20[i], s50=s50[i], chg20=chg20,
                      ret1=(closes[i] / closes[i - 1] - 1) if i else None)
    return dict(name=name, days=days, byday=out, shift=shift, closes=closes, idx=idx)


def gate_map(macro, fn, crypto_days):
    """day -> bool for every crypto day, using the macro bar as-of that day."""
    m = {}
    for d in crypto_days:
        md = L.asof(macro["days"], d, macro["shift"])
        if md is None:
            m[d] = False
            continue
        row = macro["byday"][md]
        m[d] = bool(fn(row))
    return m


DXY_GATES = {
    "DXY<SMA20": lambda r: r["s20"] is not None and r["c"] < r["s20"],
    "DXY<SMA50": lambda r: r["s50"] is not None and r["c"] < r["s50"],
    "DXY 20d<0": lambda r: r["chg20"] is not None and r["chg20"] < 0,
    "DXY down(20+SMA20)": lambda r: (r["chg20"] is not None and r["chg20"] < 0
                                     and r["s20"] is not None and r["c"] < r["s20"]),
    "DXY up(20+SMA20)": lambda r: (r["chg20"] is not None and r["chg20"] > 0
                                   and r["s20"] is not None and r["c"] > r["s20"]),
}
QQQ_GATES = {
    "QQQ>SMA20": lambda r: r["s20"] is not None and r["c"] > r["s20"],
    "QQQ>SMA50": lambda r: r["s50"] is not None and r["c"] > r["s50"],
    "QQQ 20d>0": lambda r: r["chg20"] is not None and r["chg20"] > 0,
    "QQQ up(20+SMA20)": lambda r: (r["chg20"] is not None and r["chg20"] > 0
                                   and r["s20"] is not None and r["c"] > r["s20"]),
    "QQQ down(20+SMA20)": lambda r: (r["chg20"] is not None and r["chg20"] < 0
                                     and r["s20"] is not None and r["c"] < r["s20"]),
}
TNX_GATES = {
    "TNX 20d<0 (금리하락)": lambda r: r["chg20"] is not None and r["chg20"] < 0,
    "TNX 20d>0 (금리상승)": lambda r: r["chg20"] is not None and r["chg20"] > 0,
    "TNX<SMA20": lambda r: r["s20"] is not None and r["c"] < r["s20"],
    "TNX>SMA20": lambda r: r["s20"] is not None and r["c"] > r["s20"],
}

WINDOWS = {"full": ("1900-01-01", L.END), "old": ("1900-01-01", "2017-08-16"),
           "2018_2026": ("2018-01-01", L.END), "2018_2022": ("2018-01-01", "2022-12-31"),
           "2023_2026": ("2023-08-26", L.END), "2026": ("2026-01-01", L.END)}


def rand_gate_control(bars, days, state, allow, s0, s1, iters=RAND_ITERS):
    """Same number of allowed signal days, chosen at random among true-state days.
    Tells us whether a filter's Calmar improvement is more than pure exposure cutting."""
    wd = [d for d in days if s0 <= d <= s1]
    cand = [d for d in wd if state.get(d, False)]
    allowed = [d for d in cand if allow.get(d)]
    if len(allowed) < 5 or len(cand) < 20:
        return None
    k = len(allowed)
    realset = set(allowed)
    real = L.metrics(L.run_v7(bars, wd, {d: state[d] for d in wd},
                              allow_entry=lambda d: d in realset), wd)
    stats = []
    for _ in range(iters):
        pick = set(random.sample(cand, k))
        m = L.metrics(L.run_v7(bars, wd, {d: state[d] for d in wd},
                               allow_entry=lambda d, p=pick: d in p), wd)
        stats.append((m["cagr_pct"], m["calmar"] or 0, m["mdd_pct"]))
    cagrs = sorted(s[0] for s in stats)
    calmars = sorted(s[1] for s in stats)
    pct = lambda arr, v: round(100.0 * sum(1 for x in arr if x < v) / len(arr), 1)
    return dict(allowed_days=k, candidates=len(cand),
                real_cagr=real["cagr_pct"], real_calmar=real["calmar"],
                rand_cagr_med=round(st.median(cagrs), 2), rand_cagr_p5=round(cagrs[int(.05 * len(cagrs))], 2),
                rand_cagr_p95=round(cagrs[int(.95 * len(cagrs))], 2),
                rand_calmar_med=round(st.median(calmars), 2),
                calmar_pctile=pct(calmars, real["calmar"] or 0),
                cagr_pctile=pct(cagrs, real["cagr_pct"]))


def lead_lag(coin_bars, days, macro, shift=0):
    """Correlation & directional hit of macro h-day returns with crypto h-day returns,
    at lags k = 0,5,10,20,40 days (macro leads crypto by k days)."""
    closes = [coin_bars[d]["c"] for d in days]
    lr = [None] + [math.log(closes[i] / closes[i - 1]) for i in range(1, len(closes))]
    mc = {d: r["c"] for d, r in macro["byday"].items()}
    mdays = macro["days"]
    out = []
    for h in (1, 5, 10, 20, 40):
        # crypto forward h-day log return starting at close of D
        fwd = [None] * len(days)
        for i in range(len(days) - h):
            fwd[i] = math.log(closes[i + h] / closes[i])
        for k in (0, 5, 10, 20, 40):
            xs, ys = [], []
            for i in range(len(days) - h):
                md = L.asof(mdays, days[i], shift)
                if md is None:
                    continue
                j = macro["idx"][md]
                if j - k - h < 0:
                    continue
                x = math.log(mc[mdays[j - k]] / mc[mdays[j - k - h]])
                xs.append(x); ys.append(fwd[i])
            if len(xs) < 200:
                continue
            mx, my = st.mean(xs), st.mean(ys)
            sx = st.stdev(xs); sy = st.stdev(ys)
            corr = sum((a - mx) * (b - my) for a, b in zip(xs, ys)) / ((len(xs) - 1) * sx * sy)
            nz = [(a, b) for a, b in zip(xs, ys) if abs(a) > 1e-12 and abs(b) > 1e-12]
            hit = sum(1 for a, b in nz if (a > 0) == (b > 0))
            z, p = L.two_prop_z(hit, len(nz), len(nz) - hit, len(nz))  # vs 50%
            out.append(dict(horizon=h, lag=k, n=len(xs), corr=round(corr, 3),
                            hit_pct=round(100 * hit / len(nz), 1) if nz else None,
                            hit_z=z, hit_p=p))
    return out


def main():
    out = dict(config=dict(hypothesis="H2 macro liquidity filters (DXY/QQQ/US10Y)",
                           end=L.END, cost_side=L.COST_SIDE,
                           alignment="macro bar dated <= crypto bar date (US session of D closes "
                                     "3-4h before the 00:00Z crypto close of D)",
                           random_iters=RAND_ITERS), coins={}, lead_lag={}, data={})

    dxy = macro_series("DXY")
    qqq = macro_series("QQQ")
    tnx = macro_series("TNX")
    dxy_c = macro_series("DXY", shift=1)
    qqq_c = macro_series("QQQ", shift=1)
    out["data"] = {m["name"]: dict(days=len(m["days"]), first=m["days"][0], last=m["days"][-1])
                   for m in (dxy, qqq, tnx)}

    for coin in ("BTC", "ETH"):
        bars, days = L.splice(coin)
        closes = [bars[d]["c"] for d in days]
        state, _, _ = L.state_map(days, closes)
        base = {}
        for tag, (s0, s1) in WINDOWS.items():
            wm, r, b = L.window(bars, days, state, s0, s1)
            base[tag] = wm
            if tag == "full":
                pass
        full = L.run_v7(bars, days, state)
        base["yearly"] = L.year_table(full, L.buy_hold(bars, days), days)

        gates = {}
        for group, table, macro, macro_cons in (("DXY", DXY_GATES, dxy, dxy_c),
                                                ("QQQ", QQQ_GATES, qqq, qqq_c),
                                                ("TNX", TNX_GATES, tnx, None)):
            for name, fn in table.items():
                gates[name] = gate_map(macro, fn, days)
        gates["DXY down + QQQ up"] = {d: gates["DXY down(20+SMA20)"][d] and gates["QQQ up(20+SMA20)"][d]
                                      for d in days}
        gates["DXY<SMA20 + QQQ>SMA20"] = {d: gates["DXY<SMA20"][d] and gates["QQQ>SMA20"][d] for d in days}

        res = {"baseline": base, "gates": {}}
        for name, gm in gates.items():
            entry = {"gate": {}, "per_year": None}
            for tag, (s0, s1) in WINDOWS.items():
                wm, r, _ = L.window(bars, days, state, s0, s1, allow_entry=lambda d, g=gm: g.get(d, False))
                entry["gate"][tag] = wm
            # yearly on the full-history run with the gate
            rg = L.run_v7(bars, days, state, allow_entry=lambda d, g=gm: g.get(d, False))
            entry["per_year"] = L.year_table(rg, L.buy_hold(bars, days), days)
            # how often the gate is open (share of all days)
            entry["open_share_pct"] = round(100 * sum(1 for d in days if gm[d]) / len(days), 1)
            res["gates"][name] = entry

        # conservative 1-day-lagged alignment for the two headline gates
        cons = {}
        for name, macro in (("DXY<SMA20", dxy_c), ("QQQ>SMA20", qqq_c)):
            fn = DXY_GATES["DXY<SMA20"] if name.startswith("DXY") else QQQ_GATES["QQQ>SMA20"]
            gm = gate_map(macro, fn, days)
            cons[name] = {}
            for tag in ("full", "2018_2026", "2023_2026", "2026"):
                s0, s1 = WINDOWS[tag]
                wm, r, _ = L.window(bars, days, state, s0, s1, allow_entry=lambda d, g=gm: g.get(d, False))
                cons[name][tag] = wm
        res["conservative_alignment"] = cons

        # random-gate control for headline gates
        res["random_control"] = {}
        for name in ("DXY<SMA20", "QQQ>SMA20", "DXY down(20+SMA20)", "QQQ up(20+SMA20)"):
            res["random_control"][name] = {}
            for tag in ("full", "2018_2026", "2023_2026"):
                s0, s1 = WINDOWS[tag]
                res["random_control"][name][tag] = rand_gate_control(bars, days, state, gates[name], s0, s1)

        out["coins"][coin] = res
        out["lead_lag"][coin] = {"DXY": lead_lag(bars, days, dxy), "QQQ": lead_lag(bars, days, qqq),
                                 "TNX": lead_lag(bars, days, tnx)}

        # digest
        print("[%s] baseline full cagr %s mdd %s calmar %s | 2018+ cagr %s calmar %s | 2023+ cagr %s calmar %s"
              % (coin, base["full"]["cagr_pct"], base["full"]["mdd_pct"], base["full"]["calmar"],
                 base["2018_2026"]["cagr_pct"], base["2018_2026"]["calmar"],
                 base["2023_2026"]["cagr_pct"], base["2023_2026"]["calmar"]))
        for name, e in res["gates"].items():
            f, a, b = e["gate"]["full"], e["gate"]["2018_2026"], e["gate"]["2023_2026"]
            print("   %-24s open %5.1f%% | full cagr %6.2f mdd %5.2f calmar %5s | 2018+ %6.2f calmar %5s | 2023+ %6.2f calmar %5s | 2026 %7.2f%%"
                  % (name, e["open_share_pct"], f["cagr_pct"], f["mdd_pct"], f["calmar"],
                     a["cagr_pct"], a["calmar"], b["cagr_pct"], b["calmar"], e["gate"]["2026"]["total_return_pct"]))
    (L.BST / "macro_results.json").write_text(json.dumps(out, indent=1, default=str))
    print("wrote macro_results.json")


if __name__ == "__main__":
    main()
