"""Axis 3 — idle-cash rotation into QQQ / GLD / TLT while V7(E1) is CASH.

Account model (one sub-account per coin, no cross-rebalancing, no daily rebalancing noise):
  * the coin sleeve is 0% or 100% of that sub-account (V7(E1), T close -> T+1 open)
  * when the coin sleeve is CASH the money is split EQUALLY over the ETFs whose own
    V7(E1) state is LONG; if none is LONG the money stays in cash (0%)
  * every trade (coin or ETF) pays one-side 0.10%; ETFs are re-weighted only when the LONG
    set changes (drifting weights are not rebalanced daily -> no phantom turnover)

Rules:
  base  cash sits at 0% (published V7 ledger)
  A     cash -> {QQQ, GLD, TLT} that are V7 LONG
  B     cash -> {QQQ, GLD} that are V7 LONG
  D     cash -> TLT only (simple bond benchmark for the same idea)
  C     BTC 50% + ETH 50% sub-accounts, each running rule A on its own half
  Cbase BTC 50% + ETH 50% with idle cash (control for C)

ETF timing: at 00:00 UTC of coin day D the latest US close is session D-1, so window D may
use the ETF state of session D-1 (no look-ahead). The ETF return credited to window D is
close(D)/close(D-1) of the US session inside that window; an ETF traded at the open of
session D is credited open->close only. Total-return series (dividends reinvested).

Run: python3 vm2_axis3.py -> vm2_axis3_results.json
"""
import bisect
import json
import statistics as st

import vm2_lib as M
import vm_lib as L

ETF_NAMES = ["QQQ", "GLD", "TLT"]
COST = M.COST
EPS = 1e-12


class ETF:
    def __init__(self, name):
        e = M.etf(name)
        self.name = name
        self.days = e["days"]
        self.adj = e["adj"]
        self.bars = e["bars"]
        closes = [e["adj"][d] for d in self.days]
        self.state, _, _ = L.state_map(self.days, closes)
        m200 = L.sma(closes, 200)
        self.state200 = {d: bool(m200[i] is not None and closes[i] > m200[i])
                         for i, d in enumerate(self.days)}

    def session_before(self, d, shift=1):
        j = bisect.bisect_left(self.days, d) - shift
        return self.days[j] if j >= 0 else None

    def long_on(self, d, shift=1, key="state"):
        s = self.session_before(d, shift)
        st = getattr(self, key)
        return bool(st.get(s)) if s else False

    def ret_on(self, d):
        j = bisect.bisect_left(self.days, d)
        if j >= len(self.days) or self.days[j] != d or j == 0:
            return 0.0
        return self.adj[d] / self.adj[self.days[j - 1]] - 1.0

    def open_close_ret(self, d):
        j = bisect.bisect_left(self.days, d)
        if j >= len(self.days) or self.days[j] != d:
            return 0.0
        b = self.bars[d]
        return b["c"] / b["o"] - 1.0


def run_rotation(bars, days, coin_state, etfs, rule="A", cap=1.0, cost=COST, shift=1,
                 cash_rate=0.0):
    eq = cap
    coin_val, cash_val = 0.0, cap
    etf_val = {e.name: 0.0 for e in etfs}
    holding_coin = False
    curve, w_hist = {}, {}
    turn, etf_days = 0.0, 0
    invested = []
    for j, d in enumerate(days):
        prev = days[j - 1] if j > 0 else None
        b = bars.get(d)
        traded = set()
        # 1) overnight gap on the coin held at the previous close
        if holding_coin and prev is not None and prev in bars:
            coin_val *= b["o"] / bars[prev]["c"]
        total = coin_val + cash_val + sum(etf_val.values())
        # 2) decision at the open (signal = coin state of d-1, ETF state of the last US close)
        sig = bool(prev is not None and coin_state.get(prev))
        longs = [e for e in etfs if e.long_on(d, shift, "state200" if rule == "F" else "state")]
        if rule == "base":
            longs = []
        elif rule == "ALL":
            longs = list(etfs)
        elif rule == "TLT0":
            longs = [e for e in etfs if e.name == "TLT"]
        elif rule == "B":
            longs = [e for e in longs if e.name in ("QQQ", "GLD")]
        elif rule == "D":
            longs = [e for e in longs if e.name == "TLT"]
        if sig and not holding_coin:
            turn += total
            for e in etfs:
                etf_val[e.name] = 0.0
            cash_val = 0.0
            coin_val = total * (1.0 - cost)
            holding_coin = True
        elif not sig and holding_coin:
            turn += coin_val
            total = coin_val * (1.0 - cost)
            coin_val, holding_coin = 0.0, False
            cash_val, etf_val = total, {e.name: 0.0 for e in etfs}
        if not holding_coin:
            total_now = coin_val + cash_val + sum(etf_val.values())
            if longs:
                etf_days += 1
                each = total_now / len(longs)
                for e in etfs:
                    want = each if e in longs else 0.0
                    delta = want - etf_val[e.name]
                    if abs(delta) <= EPS:
                        continue
                    turn += abs(delta)
                    traded.add(e.name)
                    if delta > 0:                       # buy with idle cash
                        cash_val -= delta
                        etf_val[e.name] += delta * (1.0 - cost)
                    else:                               # sell back to idle cash
                        cash_val += (-delta) * (1.0 - cost)
                        etf_val[e.name] += delta
            else:
                for e in etfs:
                    if etf_val[e.name] > EPS:
                        turn += etf_val[e.name]
                        cash_val += etf_val[e.name] * (1.0 - cost)
                        etf_val[e.name] = 0.0
                        traded.add(e.name)
        # 3) the day's returns
        cash_val *= (1.0 + cash_rate / 365.0)
        if holding_coin and b is not None:
            coin_val *= b["c"] / b["o"]
        for e in etfs:
            if etf_val[e.name] > EPS:
                r = e.open_close_ret(d) if e.name in traded else e.ret_on(d)
                etf_val[e.name] *= (1.0 + r)
        eq = coin_val + cash_val + sum(etf_val.values())
        curve[d] = eq
        inv = (coin_val + sum(etf_val.values())) / eq if eq > 0 else 0.0
        w_hist[d] = {"X": inv}
        invested.append(inv)
    curve[days[-1]] *= (1.0 - cost * (1.0 if holding_coin else 0.0))
    return dict(curve=curve, final=curve[days[-1]], w_hist=w_hist, turnover=turn / cap,
                exposure=st.mean(invested), etf_days=etf_days, turn_abs=turn)


def pack(res, days):
    """Wrap the rotation result in the shape vm2_lib.metrics expects."""
    peak, mdd = 1e-12, 0.0
    for d in days:
        peak = max(peak, res["curve"][d])
        mdd = max(mdd, 1 - res["curve"][d] / peak)
    r = dict(curve=res["curve"], final=res["final"], mdd=mdd, w_hist=res["w_hist"],
             turnover=res["turnover"], funding=0.0, cost=res["turnover"] * COST,
             exposure=res["exposure"], liq=dict(events=0, worst_day=None, worst_day_ret=0.0),
             held_days=set())
    m = M.metrics(r, days)
    m["etf_active_pct"] = round(100 * res["etf_days"] / len(days), 1)
    # the absolute-money turnover counter inside run_rotation is not a portfolio fraction,
    # so it is dropped here; the cost bill is measured as the CAGR difference vs a zero-cost run
    m["turnover_per_year"] = None
    m["cost_drag_pct_per_year"] = None
    m["funding_pct_per_year"] = None
    return m, d, r


def main():
    out = dict(config=dict(cost=COST, etfs=ETF_NAMES, end=M.END), coins={})
    for coin in ("BTC", "ETH"):
        bars, days = M.coin_bars(coin)
        closes = [bars[d]["c"] for d in days]
        state, _, _ = L.state_map(days, closes)
        etfs = [ETF(n) for n in ETF_NAMES]
        out["coins"][coin] = {}
        for tag in ("full", "2018", "2023"):
            wd = M.sub_days(days, tag)
            rec = {}
            for rule in ("base", "A", "B", "D", "ALL", "TLT0", "F", "RF3"):
                rr = "base" if rule == "RF3" else rule
                res = run_rotation(bars, wd, state, etfs, rule=rr,
                                   cash_rate=(0.03 if rule == "RF3" else 0.0))
                m, _, _ = pack(res, wd)
                res0 = run_rotation(bars, wd, state, etfs, rule=rr, cost=0.0,
                                    cash_rate=(0.03 if rule == "RF3" else 0.0))
                m0, _, _ = pack(res0, wd)
                m["cagr_no_cost"] = m0["cagr_pct"]
                m["calmar_no_cost"] = m0["calmar"]
                m["cost_drag_cagr_pp"] = round(m0["cagr_pct"] - m["cagr_pct"], 2)
                m["year"] = []  # filled for A below
                rec[rule] = m
            out["coins"][coin][tag] = rec
            print("[%s %s] %s..%s" % (coin, tag, wd[0], wd[-1]))
            for k, m in rec.items():
                print("   %-4s total %12.2f%% cagr %6.2f mdd %5.2f calmar %5s exp %5.1f%% etf %5.1f%%"
                      % (k, m["total_return_pct"], m["cagr_pct"], m["mdd_pct"], m["calmar"],
                         m["exposure_pct"], m["etf_active_pct"]))

    # ---- rule C: BTC 50 / ETH 50 sub-accounts (each runs rule A on its own half)
    bd, ed = M.coin_bars("BTC")[1], M.coin_bars("ETH")[1]
    extra = {}
    for tag in ("full", "2018", "2023"):
        wd = [d for d in ed if M.WINDOWS[tag][0] <= d <= M.WINDOWS[tag][1]]   # ETH starts later
        bb, eb = M.coin_bars("BTC")[0], M.coin_bars("ETH")[0]
        sb, _, _ = L.state_map(bd, [bb[d]["c"] for d in bd])
        se, _, _ = L.state_map(ed, [eb[d]["c"] for d in ed])
        etfs = [ETF(n) for n in ETF_NAMES]
        rec = {}
        for rule, label in (("A", "C"), ("base", "Cbase")):
            rb = run_rotation(bb, wd, sb, etfs, rule=rule, cap=0.5)
            re_ = run_rotation(eb, wd, se, etfs, rule=rule, cap=0.5)
            curve = {d: rb["curve"][d] + re_["curve"][d] for d in wd}
            res = dict(curve=curve, final=curve[wd[-1]], w_hist=rb["w_hist"],
                       turnover=(rb["turnover"] + re_["turnover"]) / 2,
                       exposure=(rb["exposure"] + re_["exposure"]) / 2,
                       etf_days=max(rb["etf_days"], re_["etf_days"]))
            m, _, _ = pack(res, wd)
            rec[label] = m
        extra[tag] = rec
        print("[50/50 %s] %s..%s" % (tag, wd[0], wd[-1]))
        for k, m in rec.items():
            print("   %-6s total %12.2f%% cagr %6.2f mdd %5.2f calmar %5s exp %5.1f%%"
                  % (k, m["total_return_pct"], m["cagr_pct"], m["mdd_pct"], m["calmar"],
                     m["exposure_pct"]))
    out["portfolio_50_50"] = extra

    # ---- year table for rule A vs base (BTC & ETH, full history)
    for coin in ("BTC", "ETH"):
        bars, days = M.coin_bars(coin)
        state, _, _ = L.state_map(days, [bars[d]["c"] for d in days])
        etfs = [ETF(n) for n in ETF_NAMES]
        for rule in ("base", "A"):
            res = run_rotation(bars, days, state, etfs, rule=rule)
            out["coins"][coin].setdefault("year_%s" % rule, M.year_table(
                dict(curve=res["curve"], w_hist=res["w_hist"]), days))

    # ---- conservative timing: ETF state from session D-2 instead of D-1
    out["timing_sensitivity"] = {}
    for coin in ("BTC", "ETH"):
        bars, days = M.coin_bars(coin)
        state, _, _ = L.state_map(days, [bars[d]["c"] for d in days])
        etfs = [ETF(n) for n in ETF_NAMES]
        rec = {}
        for shift in (1, 2, 5):
            res = run_rotation(bars, days, state, etfs, rule="A", shift=shift)
            m, _, _ = pack(res, days)
            rec["shift_%d" % shift] = dict(total_return_pct=m["total_return_pct"],
                                           cagr_pct=m["cagr_pct"], mdd_pct=m["mdd_pct"],
                                           calmar=m["calmar"])
        out["timing_sensitivity"][coin] = rec
        print("[%s timing] %s" % (coin, rec))

    (M.BST / "vm2_axis3_results.json").write_text(json.dumps(out, indent=1, default=str))
    print("wrote vm2_axis3_results.json")


if __name__ == "__main__":
    main()
