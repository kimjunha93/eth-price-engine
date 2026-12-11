"""Phase 3 — regime-conditional deep research run.

Pre-registration: ../reports/phase3_prereg.md (frozen before outcomes were inspected).
Lib: phase3_lib.py   Report: phase3_report.py   Output: ../results/phase3_results.json

    python3 phase3_run.py                 # both coins, full grid + ablation + trading
    python3 phase3_run.py ETH --no-trading
    python3 phase3_run.py BTC --quick     # ATR2.5 only (debug)
"""
import argparse
import json
import math
import pathlib
import statistics as st
import sys
import time

import phase3_lib as P
import wave_prediction_lib as W

HERE = pathlib.Path(__file__).resolve().parent
OUT = HERE.parent / "results" / "phase3_results_v2.json"
BOOT = 1200
BOOT_BLOCK = 5
COSTS = (0.0010, 0.0025, 0.0050)          # per side: 0.1 / 0.25 / 0.5 %


# ------------------------------------------------------------------ walk
def release_confirmed(cal, pending, i):
    """Do not learn an outcome until the target pivot is confirmed."""
    remaining = []
    for ci, key, gap, y in pending:
        if ci <= i:
            cal.add(key, gap, y)
        else:
            remaining.append((ci, key, gap, y))
    return remaining


def walk(feat, items, with_dir_models=True):
    """Walk every origin once. Returns price rows per method and direction rows per model."""
    mkt = feat.mkt
    price = {m: [] for m in P.PRICE_METHODS}
    dirs = {m: [] for m in P.DIR_MODELS}
    reasons = {m: {} for m in P.PRICE_METHODS}
    cal = P.DirCal()
    pending = []
    for i, k in sorted(items):
        pending = release_confirmed(cal, pending, i)
        ctx = P.origin_ctx(mkt, feat, i, k)
        tr = P.trainer3_for(mkt, feat, i)
        levels = {}
        for m in P.METHODS:
            if m == "m_ens":
                continue
            lv, why = W.predict(P.LIB_NAME[m], i, mkt, feat, tr)
            if not P.ok_level(lv):
                lv, why = None, (why if why != "ok" else "nonpositive")
            levels[m] = lv
            reasons[m][why] = reasons[m].get(why, 0) + 1
        levels["m_ens"] = P.ensemble_level(levels)
        reasons["m_ens"]["ok" if levels["m_ens"] else "lt3_models"] = \
            reasons["m_ens"].get("ok" if levels["m_ens"] else "lt3_models", 0) + 1

        # baselines (lib)
        for m in ("b_rw", "b_run", "b_lastwave", "b_atrmean"):
            lv, why = W.predict(m, i, mkt, feat, tr)
            levels[m] = lv if P.ok_level(lv) else None
            reasons[m]["ok" if levels[m] else why] = reasons[m].get(
                "ok" if levels[m] else why, 0) + 1

        y_abs = 1 if ctx["target"] >= ctx["P"] else 0
        y_ext = None
        if ctx["last_same"] is not None:
            y_ext = 1 if (ctx["target"] > ctx["last_same"] if ctx["s"] > 0
                          else ctx["target"] < ctx["last_same"]) else 0
        act_abs = 1 if ctx["target"] > ctx["P"] else 0

        # no trainer yet (first ~2 years): the structural state is still known
        base = (tr.base_rates(ctx["s"]) if tr else
                dict(p_abs=0.999 if ctx["s"] > 0 else 0.001, p_ext=0.5, n=0))
        kn = tr.knn_variants(ctx["s"], feat.at(i), {"base": (tuple(W.FEATS), None)}) if tr else {}
        kv = kn.get("base") if kn else None
        p_knn_abs = kv[1] if kv else base["p_abs"]
        p_knn_ext = kv[2] if kv else base["p_ext"]

        common = dict(k=k, i=i, day=ctx["day"], regime=ctx["regime"], s=ctx["s"],
                      P=ctx["P"], actual=ctx["target"], atr=ctx["atr"], y_abs=y_abs,
                      act_abs=act_abs, y_ext=y_ext, bars=ctx["target_pi"] - i)
        new_cal = []
        for m in P.METHODS:
            lv = levels[m]
            if lv is None:
                continue
            gap = (lv - ctx["P"]) / ctx["atr"] if ctx["atr"] else 0.0
            p_abs = cal.p(("abs", m), gap, base["p_abs"])
            p_ext = cal.p(("ext", m), gap, base["p_ext"]) if y_ext is not None else None
            d25 = (ctx["P"] * math.exp(0.25 * math.log(lv / ctx["P"]))
                   if (P.ok_level(lv) and ctx["P"] > 0) else None)
            price[m].append(dict(common, pred=lv, pred25=d25, p_abs=p_abs, p_ext=p_ext))
            new_cal.append((m, gap))
        for m in ("b_rw", "b_run", "b_lastwave", "b_atrmean"):
            if levels[m] is not None:
                price[m].append(dict(common, pred=levels[m], pred25=levels[m],
                                     p_abs=None, p_ext=None))
        for m in P.PRICE_METHODS:
            if levels[m] is None:
                price[m].append(dict(common, pred=None, p_abs=None, p_ext=None, missing=True))
        dirs["d_state"].append(dict(common, p_abs=base["p_abs"], p_ext=base["p_ext"]))
        # post-hoc comparator (see prereg amendment): the no-model run-extremum rule
        run_ext = feat.at(i).get("run_ext")
        pr = 0.5
        if ctx["last_same"] is not None and run_ext is not None:
            broke = (run_ext > ctx["last_same"]) if ctx["s"] > 0 else (run_ext < ctx["last_same"])
            pr = (tr.run_rule_rate(ctx["s"], broke) if tr else None) or (0.98 if broke else 0.02)
        dirs["d_run"].append(dict(common, p_abs=0.999 if ctx["s"] > 0 else 0.001, p_ext=pr))
        if tr is not None:
            dirs["d_knn"].append(dict(common, p_abs=p_knn_abs, p_ext=p_knn_ext))
        for m in P.METHODS:
            lv = levels[m]
            if lv is None:
                continue
            gap = (lv - ctx["P"]) / ctx["atr"] if ctx["atr"] else 0.0
            dirs["d_" + m].append(dict(common,
                                       p_abs=cal.p(("abs", m), gap, base["p_abs"]),
                                       p_ext=cal.p(("ext", m), gap, base["p_ext"])
                                       if y_ext is not None else None))
        for m, gap in new_cal:
            pending.append((ctx['target_ci'], ('abs', m), gap, y_abs))
            if y_ext is not None:
                pending.append((ctx['target_ci'], ('ext', m), gap, y_ext))
    return price, dirs, reasons


def rows_for(rows):
    return [r for r in rows if not r.get("missing") and r.get("pred") is not None]


def summarize(rows):
    r = rows_for(rows)
    if not r:
        return dict(n=0)
    s = W.summarize([x["pred"] for x in r], [x["actual"] for x in r], [x["atr"] for x in r])
    return dict(n=s["n"], waves=len({x["k"] for x in r}), mae=round(s["mae"], 2),
                mape=round(s["mape"], 3),
                atr_err=round(s["atr_err"], 3) if s["atr_err"] is not None else None,
                hit1=round(s["hit1"], 1), hit3=round(s["hit3"], 1), hit5=round(s["hit5"], 1),
                bias=round(s["bias"], 2),
                issuance_pct=round(100.0 * len(r) / max(1, len(rows)), 1))


def summarize_d(rows, key="pred25"):
    r = [x for x in rows if not x.get("missing") and x.get(key) is not None]
    if not r:
        return dict(n=0)
    s = W.summarize([x[key] for x in r], [x["actual"] for x in r], [x["atr"] for x in r])
    return dict(n=s["n"], mae=round(s["mae"], 2), mape=round(s["mape"], 3),
                hit3=round(s["hit3"], 1), hit5=round(s["hit5"], 1))


def dir_summary(rows, label="abs"):
    r = [x for x in rows if x.get("p_" + label) is not None and x.get("y_" + label) is not None]
    if not r:
        return dict(n=0)
    if label == "abs":
        ys = [x["y_abs"] for x in r]
        ps = [x["p_abs"] for x in r]
        acc = 100.0 * sum(1 for x, p in zip(r, ps) if (p >= 0.5) == bool(x["y_abs"])) / len(r)
    else:
        ys = [x["y_ext"] for x in r]
        ps = [x["p_ext"] for x in r]
        acc = 100.0 * sum(1 for x, p in zip(r, ps) if (p >= 0.5) == bool(x["y_ext"])) / len(r)
    b = P.brier(ps, ys)
    return dict(n=len(r), base_rate=round(100.0 * sum(ys) / len(ys), 1), acc=round(acc, 1),
                brier=round(b, 5), ece=round(P.ece(ps, ys), 4), avg_p=round(st.mean(ps), 3))


def paired_p(rows_m, rows_b, label="price"):
    """One-sided bootstrap p that the model is NOT better than the baseline (paired by origin)."""
    if label == "price":
        bm = {x["i"]: x for x in rows_for(rows_b)}
        pairs = [(x, bm[x["i"]]) for x in rows_for(rows_m) if x["i"] in bm]
    else:
        bm = {x["i"]: x for x in rows_b}
        pairs = [(x, bm[x["i"]]) for x in rows_m if x["i"] in bm and x.get("p_abs") is not None and bm[x["i"]].get("p_abs") is not None]
    if len(pairs) < 10:
        return None, len(pairs), None, None
    if label == "price":
        me = [abs(a["pred"] - a["actual"]) for a, _ in pairs]
        be = [abs(b["pred"] - b["actual"]) for _, b in pairs]
        out = (W.boot_p_better(me, be, B=BOOT, block=BOOT_BLOCK), len(pairs),
               st.mean(me), st.mean(be))
        return out
    else:
        me = [(a["p_abs"] - a["y_abs"]) ** 2 if a["p_abs"] is not None else 0.0 for a, _ in pairs]
        be = [(b["p_abs"] - b["y_abs"]) ** 2 if b["p_abs"] is not None else 0.0 for _, b in pairs]
    p = W.boot_p_better(me, be, B=BOOT, block=BOOT_BLOCK)
    return p, len(pairs), st.mean(me), st.mean(be)


def cell_pass(n, waves):
    return n >= P.MIN_CELL_ORIGINS and waves >= P.MIN_CELL_WAVES


# --------------------------------------------------------------- ablation
def ablation(feat, items):
    mkt = feat.mkt
    variants = {"full": (P.FEATS3, None), "base12": (tuple(W.FEATS), None),
                "regime_only": (tuple(P.REG_FEATS), None),
                "cond_regime": (tuple(W.FEATS), "same")}
    for f in W.FEATS:
        variants["loo_" + f] = tuple(x for x in P.FEATS3 if x != f), None
    for g, cols in P.GROUPS.items():
        variants["drop_" + g] = tuple(x for x in P.FEATS3 if x not in cols), None
    out = {v: dict(price=[], dir_abs=[], dir_ext=[]) for v in variants}
    for i, k in items:
        ctx = P.origin_ctx(mkt, feat, i, k)
        tr = P.trainer3_for(mkt, feat, i)
        if tr is None:
            continue
        f = feat.at(i)
        vs = {}
        for name, (cols, reg) in variants.items():
            vs[name] = (cols, (ctx["regime"] if reg == "same" else None))
        res = tr.knn_variants(ctx["s"], f, vs)
        y_abs = 1 if ctx["target"] >= ctx["P"] else 0
        y_ext = None
        if ctx["last_same"] is not None:
            y_ext = 1 if (ctx["target"] > ctx["last_same"] if ctx["s"] > 0
                          else ctx["target"] < ctx["last_same"]) else 0
        for name, r in res.items():
            if r is None:
                continue
            lr, pa, pe, _ = r
            level = ctx["P"] * math.exp(lr)
            out[name]["price"].append(dict(i=i, k=k, pred=level, actual=ctx["target"],
                                           atr=ctx["atr"], y_abs=y_abs, y_ext=y_ext,
                                           p_abs=pa, p_ext=pe))
    summ = {}
    base_mae = None
    for name, d in out.items():
        s = summarize(d["price"])
        s["dir_abs_brier"] = dir_summary(d["price"], "abs")["brier"]
        s["dir_abs_acc"] = dir_summary(d["price"], "abs")["acc"]
        s["dir_ext_brier"] = dir_summary(d["price"], "ext")["brier"] if d["price"] else None
        s["dir_ext_acc"] = dir_summary(d["price"], "ext")["acc"] if d["price"] else None
        s["dir_ext_base"] = dir_summary(d["price"], "ext")["base_rate"] if d["price"] else None
        summ[name] = s
    ref = summ.get("base12", {}).get("mae")
    for name, s in summ.items():
        if ref and s.get("mae"):
            s["mae_vs_base12_pct"] = round((s["mae"] / ref - 1.0) * 100.0, 2)
    return summ


# ---------------------------------------------------------------- trading
def trading(coin, mkt, feat, p_ext_knn):
    days = mkt.days
    bars = mkt.bars
    n = mkt.n
    state = [bool(mkt.sma20[i] is not None and mkt.rsi[i] is not None
                  and mkt.c[i] > mkt.sma20[i] and mkt.rsi[i] > 50.0) for i in range(n)]
    reg = mkt.regime

    def reg_of(i):
        return reg[i] or 0

    sigs, weights, exs = {}, {}, {}
    # V7(E1) baseline
    sigs["V7_baseline"] = state
    weights["V7_baseline"] = [1.0] * n
    exs["V7_baseline"] = [not s for s in state]
    # C1 only in up regimes
    sigs["C1_reg_up"] = [s and reg_of(i) in P.UP_REG for i, s in enumerate(state)]
    # C2 only in strong up
    sigs["C2_reg_strong"] = [s and reg_of(i) == 1 for i, s in enumerate(state)]
    # C3 not in RANGE
    sigs["C3_no_range"] = [s and reg_of(i) != 3 for i, s in enumerate(state)]
    # C4 stricter entry inside RANGE
    sigs["C4_range_strict"] = [
        s and (reg_of(i) != 3 or (mkt.rsi[i] > 55.0 and mkt.sma50[i] is not None
                                  and mkt.c[i] > mkt.sma50[i]))
        for i, s in enumerate(state)]
    # C5 volatility sizing
    sigs["C5_vol_size"] = list(state)
    weights["C5_vol_size"] = [
        max(0.5, min(1.0, (mkt.rvol_med365[i] / mkt.rvol[i])
                       if (mkt.rvol[i] and mkt.rvol_med365[i]) else 1.0)) for i in range(n)]
    # C6 regime cash weights, no entries in downtrends
    sigs["C6_cash_reg"] = [s and reg_of(i) in (1, 2, 3) for i, s in enumerate(state)]
    weights["C6_cash_reg"] = [{1: 1.0, 2: 0.75, 3: 0.5}.get(reg_of(i), 0.0) for i in range(n)]
    # C7 direction-model gate (walk-forward d_ext KNN >= 0.55)
    gate = [(p_ext_knn.get(i) or 0.0) >= 0.55 for i in range(n)]
    sigs["C7_dir_gate"] = [s and g for s, g in zip(state, gate)]
    # C8 C1 + C5
    sigs["C8_combo"] = [s and reg_of(i) in P.UP_REG for i, s in enumerate(state)]
    weights["C8_combo"] = weights["C5_vol_size"]
    # fixed weights on the baseline signal
    for wid, wv in (("C9_w50", 0.50), ("C10_w75", 0.75), ("C11_w25", 0.25)):
        sigs[wid] = list(state)
        weights[wid] = [wv] * n
    # C12 exit on a downtrend regime
    sigs["C12_exit_dn"] = list(state)
    exs["C12_exit_dn"] = [(not s) or reg_of(i) in P.DOWN_REG for i, s in enumerate(state)]

    samples = {"full": 0}
    st0 = next((i for i, d in enumerate(days) if d >= "2017-08-17"), None)
    if st0:
        samples["post2017"] = st0
    res = {}
    for name in sigs:
        sig = [bool(x) for x in sigs[name]]
        ex = [bool(x) for x in exs.get(name, [not s for s in state])]
        w = weights.get(name, [1.0] * n)
        res[name] = {}
        for sname, a in samples.items():
            dd, bb = days[a:], bars
            block = {}
            for c in COSTS:
                out = P.run_spot(bb, dd, sig[a:], ex[a:], w[a:], c)
                block["cost_%.2f" % (c * 100)] = P.spot_metrics(out, dd, c)
            block["total_by_cost"] = {k: v["total_return_pct"] for k, v in block.items()
                                      if k.startswith("cost_")}
            block["yearly"] = block["cost_0.10"]["yearly"]
            res[name][sname] = block

    # paired test on log yearly returns vs the baseline (main cost), per sample
    tests = {}
    for sname in samples:
        base_y = res["V7_baseline"][sname]["yearly"]
        t = {}
        for name in res:
            if name == "V7_baseline":
                continue
            ys = sorted(set(base_y) & set(res[name][sname]["yearly"]))
            d = [math.log1p(res[name][sname]["yearly"][y] / 100.0)
                 - math.log1p(base_y[y] / 100.0) for y in ys]
            if len(d) >= 8:
                ci = W.boot_ci(d, B=1000, seed=W.SEED)
                t[name] = dict(mean_log_excess_pct=round(100.0 * st.mean(d), 2),
                               ci=[round(100.0 * ci["lo"], 2), round(100.0 * ci["hi"], 2)],
                               years=len(d), better_years=sum(1 for x in d if x > 0),
                               p=_boot_p_nonpos(d))
        q = W.bh_fdr([t[k]["p"] for k in t])
        for k, qq in zip(t, q):
            t[k]["q"] = round(qq, 4) if qq is not None else None
        tests[sname] = t
    return res, tests


def _boot_p_nonpos(d, B=1000):
    import random
    rng = random.Random(W.SEED)
    n = len(d)
    ge = 0
    for _ in range(B):
        if st.mean([d[rng.randrange(n)] for _ in range(n)]) <= 0:
            ge += 1
    return (1 + ge) / (B + 1)


def p_ext_series(mkt, feat, step=1):
    """Walk-forward d_ext KNN probability for every day (causal, used by the C7 gate)."""
    out = {}
    for i in range(0, mkt.n):
        if feat.at(i) is None or i < W.MIN_TRAIN_DAYS:
            continue
        tr = P.trainer3_for(mkt, feat, i)
        if tr is None:
            continue
        k = feat.last_pivot(i)
        if k is None:
            continue
        s = 1 if feat.piv[k]["type"] == "low" else -1
        r = tr.knn_variants(s, feat.at(i), {"base": (tuple(W.FEATS), None)}).get("base")
        if r:
            out[i] = r[2]
    return out


# --------------------------------------------------------------- run coin

def pooled_tests(defs):
    """BH over (method x pivot definition) on the pooled (all-regime) cells, per metric."""
    out = {}
    for metric, key in (("price", "p_price_pooled"), ("brier_abs", "p_brier_abs_pooled"),
                        ("brier_ext", "p_brier_ext_pooled")):
        fam, keys = [], []
        for pname, pd in defs.items():
            if metric == "price":
                cells = [(m, pd["pooled"].get(m) or {}) for m in P.METHODS]
                src = "p_price"
            else:
                src = "p_brier_abs" if metric == "brier_abs" else "p_brier_ext"
                cells = []
                for m in P.DIR_MODELS:
                    d = pd["pooled_dir"].get(m) or {}
                    cells.append((m, dict(d.get('abs' if metric == 'brier_abs' else 'ext', {}), judgeable=d.get('abs', {}).get('judgeable', False))))
            for m, c in cells:
                p = c.get(src)
                if p is None or not c.get("judgeable", True):
                    continue
                fam.append(p)
                keys.append((pname, m))
        qs = W.bh_fdr(fam)
        qmap = {("%s|%s" % k): (round(q, 4) if q is not None else None) for k, q in zip(keys, qs)}
        out[metric] = dict(n_tests=len(fam), q=qmap)
    return out


def run_coin(coin, quick=False, do_ablation=True, do_trading=True):
    t0 = time.time()
    mkt = P.Market3(coin)
    out = dict(coin=coin, bars=mkt.n, first=mkt.days[0], last=mkt.days[-1],
               regime_rule="R1 (MA arrangement + ATR-normalised slope)")
    # regime distribution + agreement + profiles
    cnt = {k: 0 for k in P.REGIMES}
    for r in mkt.regime:
        if r:
            cnt[r] += 1
    tot = sum(cnt.values())
    agree = sum(1 for a, b in zip(mkt.regime, mkt.regime2) if a and b and a == b)
    agree3 = sum(1 for a, b in zip(mkt.regime, mkt.regime3) if a and b and a == b)
    prof = {}
    for k in P.REGIMES:
        idx = [i for i in range(mkt.n) if mkt.regime[i] == k]
        if not idx:
            continue
        prof[P.REGIMES[k]] = dict(
            days=len(idx), pct=round(100.0 * len(idx) / max(1, tot), 1),
            rsi=round(st.median([mkt.rsi[i] for i in idx if mkt.rsi[i] is not None]), 1),
            adx=round(st.median([mkt.adx[i] for i in idx if mkt.adx[i] is not None]), 1),
            rvol=round(st.median([mkt.rvol[i] for i in idx if mkt.rvol[i] is not None]), 2),
            mvrv=(round(st.median([mkt.mvrv[mkt.days[i]] for i in idx if mkt.days[i] in mkt.mvrv]), 2)
                  if any(mkt.days[i] in mkt.mvrv for i in idx) else None),
            close_vs_sma200=(round(100.0 * st.median([mkt.c[i] / mkt.sma200[i] - 1.0 for i in idx])
                                  , 1) if all(mkt.sma200[i] for i in idx) else None))
    out["regimes"] = dict(counts={P.REGIMES[k]: v for k, v in cnt.items()},
                          pct={P.REGIMES[k]: round(100.0 * v / max(1, tot), 1)
                               for k, v in cnt.items()},
                          n_classified=tot,
                          agree_r1_r2_pct=round(100.0 * agree / max(1, tot), 1),
                          agree_r1_r3_pct=round(100.0 * agree3 / max(1, tot), 1),
                          profile=prof)

    defs = ["ATR2.5"] if quick else list(W.PIVOT_DEFS)
    out["pivot_defs"] = {}
    for pname in defs:
        feat = P.Features3(mkt, pname)
        e1, e2 = P.origins(feat)
        t1 = time.time()
        price, dirs, reasons = walk(feat, e1)
        # ---- structural determinism of the d_abs label
        rabs = dirs["d_state"]
        up_in_up = [x for x in rabs if x["s"] > 0]
        dn_in_dn = [x for x in rabs if x["s"] < 0]
        struct = dict(
            n=len(rabs),
            up_leg_up_label=round(100.0 * sum(x["y_abs"] for x in up_in_up) / max(1, len(up_in_up)), 2),
            down_leg_up_label=round(100.0 * sum(x["y_abs"] for x in dn_in_dn) / max(1, len(dn_in_dn)), 2),
            ties=sum(1 for x in rabs if x["actual"] == x["P"]),
            base_rate=round(100.0 * sum(x["y_abs"] for x in rabs) / max(1, len(rabs)), 1),
            ext_base_rate=(round(100.0 * sum(x["y_ext"] for x in rabs if x["y_ext"] is not None)
                                 / max(1, len([x for x in rabs if x["y_ext"] is not None])), 1)))
        # ---- pooled + per-regime summaries
        pool = {m: summarize(price[m]) for m in P.PRICE_METHODS}
        for m in P.PRICE_METHODS:
            if m == "b_run":
                continue
            pv, npair, mm, bb = paired_p(price[m], price["b_run"], "price")
            pool[m]["p_price"] = pv
            pool[m]["pair_n"] = npair
            pool[m]["mae_pair"] = round(mm, 1) if mm else None
            pool[m]["mae_base_pair"] = round(bb, 1) if bb else None
            pool[m]["delta_pair_pct"] = round((mm / bb - 1) * 100, 1) if (mm and bb) else None
        pool_dir = {}
        for m in P.DIR_MODELS:
            dsub = dirs[m]
            dbase = dirs["d_state"]
            a = dir_summary(dsub, "abs")
            e = dir_summary(dsub, "ext")
            pb, _, _, _ = (paired_p(dsub, dbase, "brier") if m != "d_state"
                           else (None, 0, None, None))
            pe, _, _, _ = _paired_brier_ext(dsub, dbase)
            a.update(p_brier_abs=pb, judgeable=bool(cell_pass(a.get("n", 0),
                                                             len({x["k"] for x in dsub}))))
            e.update(p_brier_ext=pe)
            pool_dir[m] = dict(abs=a, ext=e)
        cells = {}
        for rk, rname in P.REGIMES.items():
            sub = {m: [x for x in price[m] if x["regime"] == rk] for m in P.PRICE_METHODS}
            if not sub["b_run"]:
                continue
            c = {}
            for m in P.PRICE_METHODS:
                s = summarize(sub[m])
                p_p, npair, mm, bb = (paired_p(sub[m], sub["b_run"], "price")
                                  if m not in ("b_run",) else (None, 0, None, None))
                s["p_price"] = p_p
                s["pair_n"] = npair
                s["mae_pair"] = round(mm, 1) if mm else None
                s["mae_base_pair"] = round(bb, 1) if bb else None
                s["delta_pair_pct"] = round((mm / bb - 1) * 100, 1) if (mm and bb) else None
                s["judgeable"] = bool(cell_pass(s.get("n", 0), s.get("waves", 0)))
                c[m] = s
            for m in P.DIR_MODELS:
                dsub = [x for x in dirs[m] if x["regime"] == rk]
                dbase = [x for x in dirs["d_state"] if x["regime"] == rk]
                a = dir_summary(dsub, "abs")
                e = dir_summary(dsub, "ext")
                p_b, _, _, _ = (paired_p(dsub, dbase, "brier") if m != "d_state"
                                else (None, 0, None, None))
                p_be, _, _, _ = _paired_brier_ext(dsub, dbase)
                judg = bool(cell_pass(a.get("n", 0), len({x["k"] for x in dsub})))
                c[m] = dict(dir_abs=a, dir_ext=e, p_brier_abs=p_b, p_brier_ext=p_be,
                            judgeable=judg)
            cells[P.REGIMES[rk]] = c
        # BH per family (coin x def x metric) over regime cells x methods
        for metric in ("price", "brier_abs", "brier_ext"):
            fam, keys = [], []
            for rk, rname in cells.items():
                for m in (P.PRICE_METHODS if metric == "price" else P.DIR_MODELS):
                    cell = cells[rk].get(m)
                    if not cell:
                        continue
                    p = (cell.get("p_price") if metric == "price"
                         else cell.get("p_brier_abs") if metric == "brier_abs"
                         else cell.get("p_brier_ext"))
                    if p is None or not cell.get("judgeable"):
                        continue
                    fam.append(p)
                    keys.append((rk, m))
            qs = W.bh_fdr(fam)
            for (rk, m), qv in zip(keys, qs):
                cell = cells[rk][m]
                kk = {"price": "q_price", "brier_abs": "q_brier_abs",
                      "brier_ext": "q_brier_ext"}[metric]
                cell[kk] = round(qv, 4) if qv is not None else None
        # ---- E2 secondary (pooled only)
        price2, dirs2, _ = walk(feat, e2) if e2 else ({}, {}, {})
        pool2 = {m: summarize(price2[m]) for m in price2} if price2 else {}
        pool2_dir = ({m: dict(abs=dir_summary(dirs2[m], "abs"),
                              ext=dir_summary(dirs2[m], "ext")) for m in dirs2}
                     if dirs2 else {})
        pooled_d025 = {m: summarize_d(price[m]) for m in P.PRICE_METHODS}
        out["pivot_defs"][pname] = dict(
            pooled_d025=pooled_d025,
            pivots=len(feat.piv), e1=len(e1), e2=len(e2),
            structural=struct,
            pooled=pool, pooled_dir=pool_dir,
            pooled_e2=pool2, pooled_dir_e2=pool2_dir,
            cells=cells,
            reasons={m: reasons[m] for m in reasons},
        )
        # ---- combined models (pre-registered, ATR2.5 only to keep the grid readable)
        if pname == "ATR2.5":
            out["pivot_defs"][pname]["combined"] = combined_models(price, dirs)
            if do_ablation:
                out["pivot_defs"][pname]["ablation"] = ablation(feat, e1)
        print("  [%s/%s] pivots=%d e1=%d  %.1fs" % (coin, pname, len(feat.piv), len(e1),
                                                    time.time() - t1), flush=True)

    out["pooled_tests"] = pooled_tests(out["pivot_defs"])
    if do_trading:
        feat = P.Features3(mkt, "ATR2.5")
        t1 = time.time()
        pe = p_ext_series(mkt, feat)
        out["trading"] = {}
        res, tests = trading(coin, mkt, feat, pe)
        out["trading"] = dict(results=res, tests=tests,
                              gate_coverage_pct=round(100.0 * len(pe) / mkt.n, 1),
                              samples={"full": [mkt.days[0], mkt.days[-1]],
                                       "post2017": ["2017-08-17", mkt.days[-1]]},
                              cost_levels=[c * 100 for c in COSTS])
        print("  [%s/trading] %.1fs" % (coin, time.time() - t1), flush=True)
    out["seconds"] = round(time.time() - t0, 1)
    return out


def _paired_brier_ext(dsub, dbase):
    bm = {x["i"]: x for x in dbase if x["y_ext"] is not None}
    pairs = [(x, bm[x["i"]]) for x in dsub if x["y_ext"] is not None and x["i"] in bm and x.get("p_ext") is not None and bm[x["i"]].get("p_ext") is not None]
    if len(pairs) < 10:
        return None, 0, None, None
    me = [(a["p_ext"] - a["y_ext"]) ** 2 if a["p_ext"] is not None else 0.0 for a, _ in pairs]
    be = [(b["p_ext"] - b["y_ext"]) ** 2 if b["p_ext"] is not None else 0.0 for _, b in pairs]
    return (W.boot_p_better(me, be, B=BOOT, block=BOOT_BLOCK), len(pairs),
            st.mean(me), st.mean(be))


def combined_models(price, dirs):
    """(1) direction-probability model selection, (2) probability-weighted ensemble."""
    out = {}
    # (1) pick the method with the highest p_abs at each origin, score its price
    by_i = {}
    for m in P.METHODS:
        for x in rows_for(price[m]):
            by_i.setdefault(x["i"], {})[m] = x
    sel = []
    wgt = []
    for i, d in by_i.items():
        cand = [(x["p_abs"] if x["pred"] >= x["P"] else 1.0 - x["p_abs"], m, x)
                for m, x in d.items() if x["p_abs"] is not None]
        if not cand:
            continue
        cand.sort(key=lambda t: -t[0])
        sel.append(dict(cand[0][2], pred=cand[0][2]["pred"]))
        parts = sorted((x["pred"], confidence) for confidence, _, x in cand)
        tot = sum(w for _, w in parts)
        if tot <= 0:
            continue
        acc, lev = 0.0, None
        for lv, w in parts:
            acc += w
            if acc >= tot / 2.0:
                lev = lv
                break
        if lev:
            wgt.append(dict(next(iter(d.values())), pred=lev))
    out["dir_select"] = summarize(sel)
    out["prob_weighted"] = summarize(wgt)
    base = summarize(price["b_run"])
    out["b_run"] = base
    for k in ("dir_select", "prob_weighted"):
        if base.get("mae") and out[k].get("mae"):
            out[k]["mae_vs_b_run_pct"] = round((out[k]["mae"] / base["mae"] - 1.0) * 100.0, 2)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("coins", nargs="*", default=["BTC", "ETH"])
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--no-ablation", action="store_true")
    ap.add_argument("--no-trading", action="store_true")
    ap.add_argument("--out", default=str(OUT))
    ap.add_argument("--integrity", action="store_true",
                    help="run the future-information (truncation/poison) tests only")
    a = ap.parse_args()
    coins = a.coins or ["BTC", "ETH"]
    path = pathlib.Path(a.out)
    data = json.loads(path.read_text()) if path.exists() else {}
    if data and data.get("meta", {}).get("lib_version") != P.LIB_VERSION:
        raise SystemExit("Refusing to mix results from different engine versions; use a new --out")
    data.setdefault("meta", dict(lib_version=P.LIB_VERSION, prereg="phase3_prereg.md",
                                 end=W.END, boot=BOOT))
    if a.integrity:
        data["integrity"] = []
        for c in coins:
            dates = (["2019-04-14", "2023-02-10"] if c == "BTC"
                     else ["2021-04-08", "2024-02-08"])
            data["integrity"] += P.integrity(c, dates)
            print("[%s] integrity done" % c, flush=True)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=1))
        print("written", path)
        return
    for c in coins:
        print("[%s] start" % c, flush=True)
        data.setdefault("coins", {})[c] = run_coin(c, quick=a.quick,
                                                   do_ablation=not a.no_ablation,
                                                   do_trading=not a.no_trading)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=1))
        print("[%s] written %s" % (c, path), flush=True)
    data["meta"]["updated"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
