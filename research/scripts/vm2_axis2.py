"""Axis 2 — volatility targeting and small leverage on V7(E1).

Fixed leverage sweep 0.75x / 1.0x / 1.25x / 1.5x / 2.0x, and inverse-vol sizing
w = min(cap, target_vol / ann_vol_20d) with target 40/50/60% and cap 1.0x / 1.25x / 1.5x.

Reality costs:
  * one-side 0.10% on every |weight change|
  * borrowing cost 10%/yr (0.0274%/day) on the exposure above 1.0x
  * liquidation check: weight x (intraday low / open - 1) <= -100%, and the overnight gap
    weight x (open / previous close - 1) <= -100%  ->  account wiped (0)

Segments: full, 2018+, 2023+ (Binance USD), and the Upbit KRW live window.
Run: python3 vm2_axis2.py -> vm2_axis2_results.json
"""
import json

import vm2_lib as M
import vm_lib as L

LEVS = [0.75, 1.0, 1.25, 1.5, 2.0]
VT = [(t, cap) for t in (0.40, 0.50, 0.60) for cap in (1.0, 1.25, 1.5)]


def lev_page(days, state):
    return {d: {"A": (L_w if j > 0 and state.get(days[j - 1]) else 0.0)}
            for j, d in enumerate(days)} if False else None


def fixed_w(days, state, lev):
    w = {}
    for j, d in enumerate(days):
        w[d] = {"A": lev if (j > 0 and state.get(days[j - 1])) else 0.0}
    return w


def vol_w(days, state, volmap, target, cap):
    w = {}
    for j, d in enumerate(days):
        if j == 0 or not state.get(days[j - 1]):
            w[d] = {"A": 0.0}
            continue
        v = volmap.get(days[j - 1])
        w[d] = {"A": min(cap, target / v) if v and v > 0 else 0.0}
    return w


def run(bars, days, w):
    res = M.run_port(days, w, {"A": bars})
    m = M.metrics(res, days)
    m["liq_note"] = dict(events=res["liq"]["events"], first_day=res["liq"]["first_day"],
                         min_equity=round(res["liq"]["min_equity"], 6))
    return m, res


def main():
    out = dict(config=dict(cost=M.COST, funding_year=M.FUND_YEAR, levs=LEVS, vt=VT), coins={})
    for coin in ("BTC", "ETH"):
        bars, days = M.coin_bars(coin)
        closes = [bars[d]["c"] for d in days]
        state, _, _ = L.state_map(days, closes)
        volmap = M.vol20(days, closes)
        out["coins"][coin] = dict(fixed={}, vt={}, krw=dict(fixed={}, vt={}))
        for tag in ("full", "2018", "2023"):
            wd = M.sub_days(days, tag)
            rec = {}
            for lev in LEVS:
                m, _ = run(bars, wd, fixed_w(wd, state, lev))
                rec["lev_%.2f" % lev] = m
            out["coins"][coin]["fixed"][tag] = rec
            rec2 = {}
            for t, cap in VT:
                m, _ = run(bars, wd, vol_w(wd, state, volmap, t, cap))
                rec2["vt_%02d_cap%.2f" % (int(t * 100), cap)] = m
            out["coins"][coin]["vt"][tag] = rec2
            print("[%s %s]" % (coin, tag))
            for k, m in rec.items():
                print("   %-10s cagr %6.2f mdd %5.2f calmar %5s exp %5.1f%% fund %4.2f%%/y worst %6.2f%% liq %d"
                      % (k, m["cagr_pct"], m["mdd_pct"], m["calmar"], m["exposure_pct"],
                         m["funding_pct_per_year"], m["worst_day_pct"], m["liq_events"]))
            for k, m in rec2.items():
                print("   %-14s cagr %6.2f mdd %5.2f calmar %5s exp %5.1f%% fund %4.2f%%/y worst %6.2f%% liq %d"
                      % (k, m["cagr_pct"], m["mdd_pct"], m["calmar"], m["exposure_pct"],
                         m["funding_pct_per_year"], m["worst_day_pct"], m["liq_events"]))

        # Upbit KRW live window
        kb = M.krw_bars(coin)
        uc = M.usdt_closes(coin)
        udays = sorted(uc)
        ucloses = [uc[d] for d in udays]
        ustate = M.state_series(udays, ucloses, 20, 14)
        uvol = M.vol20(udays, ucloses)
        kd = sorted(d for d in kb if "2023-08-26" <= d <= "2026-12-08")
        rec = {}
        for lev in LEVS:
            m, _ = run(kb, kd, fixed_w(kd, ustate, lev))
            rec["lev_%.2f" % lev] = m
        out["coins"][coin]["krw"]["fixed"] = rec
        rec2 = {}
        for t, cap in VT:
            m, _ = run(kb, kd, vol_w(kd, ustate, uvol, t, cap))
            rec2["vt_%02d_cap%.2f" % (int(t * 100), cap)] = m
        out["coins"][coin]["krw"]["vt"] = rec2
        print("[%s KRW 2023]" % coin)
        for k, m in list(rec.items()) + list(rec2.items()):
            print("   %-14s total %8.2f%% cagr %6.2f mdd %5.2f calmar %5s exp %5.1f%% liq %d"
                  % (k, m["total_return_pct"], m["cagr_pct"], m["mdd_pct"], m["calmar"],
                     m["exposure_pct"], m["liq_events"]))

    (M.BST / "vm2_axis2_results.json").write_text(json.dumps(out, indent=1, default=str))
    print("wrote vm2_axis2_results.json")


if __name__ == "__main__":
    main()
