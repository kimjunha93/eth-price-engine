"""Axis 2 — where the leverage / vol-target candidate breaks, and funding sensitivity.

1. Deepest drawdown episode (peak -> trough -> recovery date) for 1.25x / 1.5x / 2.0x.
2. Funding cost sensitivity 5% / 10% / 20% per year for the 1.25x and 1.5x cases.
3. Time under water and the share of days the account was below 50% of its peak.

Run: python3 vm2_axis2_diag.py -> vm2_axis2_diag.json
"""
import json

import vm2_lib as M
import vm_lib as L
from vm2_axis2 import fixed_w, run, vol_w

CASES = [("lev_1.25", 1.25), ("lev_1.50", 1.5), ("lev_2.00", 2.0)]


def drawdown_episodes(res, days):
    cv = res["curve"]
    peak, peak_d = -1.0, None
    worst = None
    episodes = []
    cur = None
    for d in days:
        v = cv[d]
        if v >= peak:
            if cur:
                cur["recover_day"] = d
                episodes.append(cur)
                cur = None
            peak, peak_d = v, d
        else:
            dd = 1 - v / peak
            if cur is None:
                cur = dict(peak_day=peak_d, trough_day=d, peak_v=round(peak, 4),
                           trough_v=round(v, 6), dd_pct=round(dd * 100, 2), recover_day=None)
            elif dd > cur["dd_pct"] / 100:
                cur.update(trough_day=d, trough_v=round(v, 6), dd_pct=round(dd * 100, 2))
            if v >= peak * 0.999999 and cur["recover_day"] is None:
                cur["recover_day"] = d
                episodes.append(cur)
                cur = None
    if cur:
        episodes.append(cur)
    episodes.sort(key=lambda e: -e["dd_pct"])
    top = episodes[0] if episodes else None
    peak2, below = -1.0, 0
    for d in days:
        peak2 = max(peak2, cv[d])
        if cv[d] < 0.5 * peak2:
            below += 1
    return dict(worst=top, n_episodes_gt20pct=sum(1 for e in episodes if e["dd_pct"] > 20),
                days_below_50pct=below, pct_days_below_50pct=round(100 * below / len(days), 1))


def main():
    out = {}
    for coin in ("BTC", "ETH"):
        bars, days = M.coin_bars(coin)
        closes = [bars[d]["c"] for d in days]
        state, _, _ = L.state_map(days, closes)
        volmap = M.vol20(days, closes)
        out[coin] = dict(drawdowns={}, funding={})
        for tag in ("full", "2018"):
            wd = M.sub_days(days, tag)
            for name, lev in CASES:
                m, res = run(bars, wd, fixed_w(wd, state, lev))
                out[coin]["drawdowns"]["%s_%s" % (name, tag)] = drawdown_episodes(res, wd)
            m, res = run(bars, wd, vol_w(wd, state, volmap, 0.60, 1.5))
            out[coin]["drawdowns"]["vt_60_cap1.50_%s" % tag] = drawdown_episodes(res, wd)
            print("[%s %s] worst DD: %s" % (coin, tag, " | ".join(
                "%s %s%% %s->%s" % (k, v["worst"]["dd_pct"], v["worst"]["peak_day"],
                                    v["worst"]["trough_day"])
                for k, v in out[coin]["drawdowns"].items() if k.endswith(tag))))
        # funding sensitivity (full history)
        wd = M.sub_days(days, "full")
        for rate in (0.05, 0.10, 0.20):
            rec = {}
            for name, lev in (("lev_1.25", 1.25), ("lev_1.50", 1.5), ("lev_2.00", 2.0)):
                M.FUND_DAY = rate / 365.0
                m, _ = run(bars, wd, fixed_w(wd, state, lev))
                rec["%s_%d%%" % (name, int(rate * 100))] = dict(
                    cagr_pct=m["cagr_pct"], mdd_pct=m["mdd_pct"], calmar=m["calmar"])
            M.FUND_DAY = M.FUND_YEAR / 365.0
            out[coin]["funding"]["%d%%" % int(rate * 100)] = rec
            print("[%s] funding %d%%/y: %s" % (coin, int(rate * 100), rec))

    (M.BST / "vm2_axis2_diag.json").write_text(json.dumps(out, indent=1, default=str))
    print("wrote vm2_axis2_diag.json")


if __name__ == "__main__":
    main()
