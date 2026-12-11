"""Extra checks for the volatility / macro review.

1. Macro gate used as POSITION SIZING (half weight when the gate is closed) instead of a
   hard entry block.
2. Cost-basis sensitivity on the live window (Upbit KRW fills, 2023-08-26 .. 2026-12-08):
   baseline and the two headline gates at round trip 0.10% and 0.20%.
3. Lead-lag summary across all lags/horizons (DXY, QQQ, US10Y vs BTC/ETH).

Run: python3 vm_extra.py -> extra_results.json
"""
import json
import statistics as st
import sys

import vm_lib as L
import vm_macro as M

sys.path.insert(0, str(L.BST.parents[1]))
sys.path.insert(0, str(L.BST))

WINDOWS = {"full": ("1900-01-01", L.END), "2018_2026": ("2018-01-01", L.END),
           "2023_2026": ("2023-08-26", L.END), "2026": ("2026-01-01", L.END)}


def main():
    out = dict(config=dict(end=L.END, cost_side=L.COST_SIDE), sizing={}, krw_cost={}, leadlag={})
    dxy, qqq = M.macro_series("DXY"), M.macro_series("QQQ")
    tnx = M.macro_series("TNX")

    for coin in ("BTC", "ETH"):
        bars, days = L.splice(coin)
        closes = [bars[d]["c"] for d in days]
        state, _, _ = L.state_map(days, closes)
        gates = {
            "DXY<SMA20 half": M.gate_map(dxy, M.DXY_GATES["DXY<SMA20"], days),
            "QQQ>SMA20 half": M.gate_map(qqq, M.QQQ_GATES["QQQ>SMA20"], days),
            "DXY down half": M.gate_map(dxy, M.DXY_GATES["DXY down(20+SMA20)"], days),
        }
        out["sizing"][coin] = {}
        for name, g in gates.items():
            rec = {}
            for tag, (s0, s1) in WINDOWS.items():
                wd = [d for d in days if s0 <= d <= s1]
                sw = {d: state[d] for d in wd}
                res = L.run_v7_w(bars, wd, sw, lambda d, g=g: 1.0 if g.get(d) else 0.5)
                rec[tag] = L.metrics(res, wd)
                rec[tag]["exposure_pct"] = round(res["exposure"] * 100, 1)
            out["sizing"][coin][name] = rec
        # baseline for the same windows
        out["sizing"][coin]["V7"] = {}
        for tag, (s0, s1) in WINDOWS.items():
            wm, _, _ = L.window(bars, days, state, s0, s1)
            out["sizing"][coin]["V7"][tag] = wm

        # ---- lead-lag summary
        ll = {}
        for name, macro in (("DXY", dxy), ("QQQ", qqq), ("TNX", tnx)):
            rows = M.lead_lag(bars, days, macro)
            ll[name] = rows
        out["leadlag"][coin] = ll

    # ---- KRW (Upbit) cost sensitivity on the live window
    import v7_proto as vp
    for coin in ("BTC", "ETH"):
        kb = vp.krw_bars(coin)
        feat = vp.usdt_features(coin)
        stt = vp.state_series(feat, "v7", coin)
        kd = sorted(d for d in kb if "2023-08-26" <= d <= "2026-12-08")
        rec = {}
        for label, cost in (("round_trip_0.20", 0.0010), ("round_trip_0.10", 0.0005)):
            base = L.run_v7(kb, kd, stt, cost=cost)
            rec[label] = dict(V7=L.metrics(base, kd))
            for gname, macro, fn in (("DXY<SMA20", dxy, M.DXY_GATES["DXY<SMA20"]),
                                     ("QQQ>SMA20", qqq, M.QQQ_GATES["QQQ>SMA20"])):
                gm = M.gate_map(macro, fn, kd)
                r = L.run_v7(kb, kd, stt, cost=cost, allow_entry=lambda d, g=gm: g.get(d, False))
                rec[label][gname] = L.metrics(r, kd)
        out["krw_cost"][coin] = rec
        print("[%s] KRW 0.20%%: V7 %.2f%% | 0.10%%: V7 %.2f%%" % (
            coin, rec["round_trip_0.20"]["V7"]["total_return_pct"],
            rec["round_trip_0.10"]["V7"]["total_return_pct"]))
        for g in ("DXY<SMA20", "QQQ>SMA20"):
            print("   %-10s 0.20%%: %.2f%% calmar %s | 0.10%%: %.2f%% calmar %s" % (
                g, rec["round_trip_0.20"][g]["total_return_pct"], rec["round_trip_0.20"][g]["calmar"],
                rec["round_trip_0.10"][g]["total_return_pct"], rec["round_trip_0.10"][g]["calmar"]))

    for coin in ("BTC", "ETH"):
        print("[%s] sizing" % coin)
        for name, rec in out["sizing"][coin].items():
            print("   %-16s full cagr %6.2f mdd %5.2f calmar %5s | 2018+ %6.2f calmar %5s | 2023+ %6.2f calmar %5s"
                  % (name, rec["full"]["cagr_pct"], rec["full"]["mdd_pct"], rec["full"]["calmar"],
                     rec["2018_2026"]["cagr_pct"], rec["2018_2026"]["calmar"],
                     rec["2023_2026"]["cagr_pct"], rec["2023_2026"]["calmar"]))

    (L.BST / "extra_results.json").write_text(json.dumps(out, indent=1, default=str))
    print("wrote extra_results.json")


if __name__ == "__main__":
    main()
