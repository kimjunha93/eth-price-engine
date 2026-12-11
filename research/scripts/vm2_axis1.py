"""Axis 1 — multi-horizon V7 ensemble.

Single V7(E1) is 0% / 100% (Close>SMA20 & RSI14>50). Here three independent horizons are
run side by side at 1/3 each, and the |weight change| pays one-side 0.10%.

Variants (all long-only, same E1 exit logic per sub-strategy, same T close -> T+1 open fill):
    E3A  (SMA10&RSI10) + (SMA20&RSI14) + (SMA40&RSI21)   x 1/3    <- brief
    E3B  (SMA10&RSI14) + (SMA20&RSI14) + (SMA40&RSI14)   x 1/3    <- brief
    E3C  (SMA5 &RSI14) + (SMA20&RSI14) + (SMA60&RSI14)   x 1/3    robustness
    E2   (SMA10&RSI14) + (SMA40&RSI14)                   x 1/2    robustness
    E3W  (SMA10, SMA20, SMA40, all RSI14) at 0.25/0.50/0.25        robustness
    V7   (SMA20&RSI14) x 1.0                                       baseline (exact reproduction)

Segments: full history, 2018-01-01+, Upbit KRW live window 2023-08-26 .. 2026-12-08
(KRW fills, signals from the Binance USDT close -- the published live-window convention).

Run: python3 vm2_axis1.py -> vm2_axis1_results.json
"""
import json
import statistics as st

import vm2_lib as M
import vm_lib as L

VARIANTS = {
    "V7": [(1.0, 20, 14)],
    "E3A": [(1 / 3, 10, 10), (1 / 3, 20, 14), (1 / 3, 40, 21)],
    "E3B": [(1 / 3, 10, 14), (1 / 3, 20, 14), (1 / 3, 40, 14)],
    "E3C": [(1 / 3, 5, 14), (1 / 3, 20, 14), (1 / 3, 60, 14)],
    "E2": [(0.5, 10, 14), (0.5, 40, 14)],
    "E3W": [(0.25, 10, 14), (0.5, 20, 14), (0.25, 40, 14)],
}


def state_from(bars, days, n, r):
    closes = [bars[d]["c"] for d in days]
    return M.state_series(days, closes, n, r)


def round_trips(res, days):
    """Contiguous stretches with any exposure; net return measured on the equity curve."""
    trips, start = [], None
    for j, d in enumerate(days):
        w = sum(res["w_hist"][d].values())
        if w > 0 and start is None:
            start = j
        elif w == 0 and start is not None:
            trips.append((start, j))
            start = None
    if start is not None:
        trips.append((start, len(days) - 1))
    out = []
    for a, b in trips:
        base = res["curve"][days[a - 1]] if a > 0 else 1.0
        ret = res["curve"][days[b]] / base - 1.0 if base > 0 else -1.0
        out.append(dict(entry=days[a], exit=days[b], days=b - a, ret_pct=round(ret * 100, 3)))
    return out


def trip_stats(trips):
    if not trips:
        return {}
    wins = [t for t in trips if t["ret_pct"] > 0]
    loss = [t for t in trips if t["ret_pct"] <= 0]
    return dict(n=len(trips), win_rate_pct=round(100 * len(wins) / len(trips), 1),
                avg_pct=round(st.mean([t["ret_pct"] for t in trips]), 2),
                avg_win_pct=round(st.mean([t["ret_pct"] for t in wins]), 2) if wins else None,
                avg_loss_pct=round(st.mean([t["ret_pct"] for t in loss]), 2) if loss else None,
                med_hold_days=round(st.median([t["days"] for t in trips]), 1),
                worst_pct=round(min(t["ret_pct"] for t in trips), 2))


def run_period(bars, days, states, tag):
    wd = M.sub_days(days, tag)
    if len(wd) < 60:
        return None, None
    out = {}
    for name, parts in VARIANTS.items():
        w = {}
        for j, d in enumerate(wd):
            if j == 0:
                w[d] = {"A": 0.0}
                continue
            prev = wd[j - 1]
            tot = 0.0
            for (wt, n, r), stt in zip(parts, states[name]):
                if stt.get(prev):
                    tot += wt
            w[d] = {"A": tot}
        res = M.run_port(wd, w, {"A": bars})
        m = M.metrics(res, wd)
        m.update(trip_stats(round_trips(res, wd)))
        m["year"] = M.year_table(res, wd)
        out[name] = (m, res)
    return out, wd


def main():
    result = dict(config=dict(cost=M.COST, end=M.END, variants={k: v for k, v in VARIANTS.items()}),
                  coins={})
    for coin in ("BTC", "ETH"):
        bars, days = M.coin_bars(coin)
        states = {name: [state_from(bars, days, n, r) for (_, n, r) in parts]
                  for name, parts in VARIANTS.items()}
        result["coins"][coin] = {}
        for tag in ("full", "2018", "2023"):
            out, wd = run_period(bars, days, states, tag)
            result["coins"][coin][tag] = {name: m for name, (m, _) in out.items()}
            print("[%s %s] %s..%s" % (coin, tag, wd[0], wd[-1]))
            for name in VARIANTS:
                m = result["coins"][coin][tag][name]
                print("   %-4s total %10.2f%% cagr %6.2f mdd %5.2f calmar %5s exp %5.1f%% turn/yr %5.1f "
                      "trips %4s win %5s avg %6s"
                      % (name, m["total_return_pct"], m["cagr_pct"], m["mdd_pct"], m["calmar"],
                         m["exposure_pct"], m["turnover_per_year"] or 0, m.get("n"),
                         m.get("win_rate_pct"), m.get("avg_pct")))

        # KRW live window: Upbit prices, signals from the Binance USDT close (published convention)
        import v7_proto as vp
        kb = M.krw_bars(coin)
        uc = M.usdt_closes(coin)
        udays = sorted(uc)
        ucloses = [uc[d] for d in udays]
        kstates = {name: [M.state_series(udays, ucloses, n, r) for (_, n, r) in parts]
                   for name, parts in VARIANTS.items()}
        kd = sorted(d for d in kb if "2023-08-26" <= d <= "2026-12-08")
        kres = {}
        for name, parts in VARIANTS.items():
            w = {}
            for j, d in enumerate(kd):
                if j == 0:
                    w[d] = {"A": 0.0}
                    continue
                prev = kd[j - 1]
                tot = sum(wt for (wt, _, _), stt in zip(parts, kstates[name]) if stt.get(prev))
                w[d] = {"A": tot}
            res = M.run_port(kd, w, {"A": kb})
            m = M.metrics(res, kd)
            m.update(trip_stats(round_trips(res, kd)))
            m["year"] = M.year_table(res, kd)
            kres[name] = m
        result["coins"][coin]["2023_krw"] = kres
        print("[%s 2023 KRW] %s..%s" % (coin, kd[0], kd[-1]))
        for name in VARIANTS:
            m = kres[name]
            print("   %-4s total %9.2f%% cagr %6.2f mdd %5.2f calmar %5s exp %5.1f%% trips %3s win %5s avg %6s"
                  % (name, m["total_return_pct"], m["cagr_pct"], m["mdd_pct"], m["calmar"],
                     m["exposure_pct"], m.get("n"), m.get("win_rate_pct"), m.get("avg_pct")))

    (M.BST / "vm2_axis1_results.json").write_text(json.dumps(result, indent=1, default=str))
    print("wrote vm2_axis1_results.json")


if __name__ == "__main__":
    main()
