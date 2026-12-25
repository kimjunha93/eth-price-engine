"""Step 2: deep analysis — decomposition, consistency, statistical tests.

Inputs : results/scorecard.json, results/curves_{sym}.csv, results/trades_{sym}.json,
         data/{sym}_1h.csv.gz
Outputs: results/analysis.json (everything numeric), printed summary tables
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

import core

HERE = Path(__file__).resolve().parent
RES = HERE / "results"

RNG = np.random.default_rng(20261224)


def load_curves(sym):
    c = pd.read_csv(RES / f"curves_{sym}.csv", index_col=0, parse_dates=True)
    c.index = pd.to_datetime(c.index, utc=True)
    return c  # columns h00..h23, equity (starts at 1.0 at day index 20)


def logret(c):
    return np.log(c).diff().fillna(0.0)


def block_bootstrap_idx(n, block, reps, rng):
    """circular block bootstrap index matrix (reps, n)"""
    nb = int(np.ceil(n / block))
    starts = rng.integers(0, n, size=(reps, nb))
    offs = np.arange(block)
    idx = (starts[:, :, None] + offs[None, None, :]) % n
    return idx.reshape(reps, nb * block)[:, :n]


def bootstrap_mean_p(x, block=30, reps=5000, rng=RNG):
    """two-sided block-bootstrap p for mean(x)==0 (circular blocks)."""
    n = len(x)
    idx = block_bootstrap_idx(n, block, reps, rng)
    means = x[idx].mean(axis=1)
    obs = x.mean()
    # centered null
    null = means - obs
    p = (np.sum(np.abs(null) >= abs(obs) - 1e-15) + 1) / (reps + 1)
    # CI
    lo, hi = np.percentile(means, [2.5, 97.5])
    return float(obs), float(p), (float(lo), float(hi))


def ann_from_mean_log(m):
    return (np.exp(m * 365.0) - 1.0) * 100.0


def main():
    sc = json.load(open(RES / "scorecard.json"))
    out = {}

    # ---------- combined 50:50 BTC+ETH (daily rebalanced) ----------
    cb, ce = load_curves("BTCUSDT"), load_curves("ETHUSDT")
    rb, re_ = logret(cb), logret(ce)
    comb_log = 0.5 * rb + 0.5 * re_
    # keep 0.5/0.5 weights rebalanced daily: log(0.5*exp(rb)+0.5*exp(re))
    comb_simple = np.log(0.5 * np.exp(rb) + 0.5 * np.exp(re_))
    comb_curve = np.exp(comb_simple.cumsum())
    comb_curve.index = cb.index
    comb_curve.to_csv(RES / "curves_COMBINED_BTC_ETH.csv")
    comb = {}
    days = comb_curve.index
    years = (days[-1] - days[0]).days / 365.25
    for H in range(24):
        cv = comb_curve[f"h{H:02d}"].to_numpy()
        cagr = cv[-1] ** (1 / years) - 1
        r = np.exp(comb_simple[f"h{H:02d}"].to_numpy()) - 1
        sd = r.std(ddof=1)
        sharpe = r.mean() / sd * np.sqrt(365)
        peak = np.maximum.accumulate(cv); mdd = (1 - cv / peak).max()
        comb[str(H)] = dict(cagr_pct=round(cagr * 100, 2), total_return_pct=round((cv[-1] - 1) * 100, 1),
                            mdd_pct=round(mdd * 100, 2), calmar=round(cagr / mdd, 2),
                            sharpe=round(sharpe, 2), final=round(float(cv[-1]), 3))
    out["combined_btc_eth"] = comb

    # ---------- per-year and regime consistency ----------
    def period_stats(curves, sym):
        lr = logret(curves)
        years_idx = curves.index.year
        per_year = {}
        for y in sorted(set(years_idx)):
            sel = years_idx == y
            sub = lr[sel]
            days_y = (curves.index[sel][-1] - curves.index[sel][0]).days + 1
            per_year[str(int(y))] = {
                f"h{H:02d}": round(float(np.exp(sub[f"h{H:02d}"].sum()) - 1) * 100, 1) for H in range(24)}
            per_year[str(int(y))]["_days"] = int(sel.sum())
        return per_year

    consistency = {}
    for sym in core.SYMBOLS + ["COMBINED"]:
        curves = comb_curve if sym == "COMBINED" else load_curves(sym)
        lr = logret(curves)
        py = period_stats(curves, sym)
        # halves
        h1 = curves.index < pd.Timestamp("2022-01-01", tz="UTC")
        tot_h1 = {H: float(lr.loc[h1, f"h{H:02d}"].sum()) for H in range(24)}
        tot_h2 = {H: float(lr.loc[~h1, f"h{H:02d}"].sum()) for H in range(24)}
        rho, p = stats.spearmanr([tot_h1[H] for H in range(24)], [tot_h2[H] for H in range(24)])
        pr = stats.pearsonr([tot_h1[H] for H in range(24)], [tot_h2[H] for H in range(24)])
        # neighbour smoothness (circular)
        full = {H: float(lr[f"h{H:02d}"].sum()) for H in range(24)}
        v = np.array([full[H] for H in range(24)])
        v_next = np.roll(v, -1)
        nb_rho, nb_p = stats.spearmanr(v, v_next)
        # permutation null for neighbour correlation
        perm = []
        for _ in range(2000):
            vp = RNG.permutation(v)
            perm.append(stats.spearmanr(vp, np.roll(vp, -1))[0])
        nb_perm_p = float((np.sum(np.abs(perm) >= abs(nb_rho)) + 1) / 2001)
        # year-rank table
        yr_ret = pd.DataFrame({y: {int(k[1:]): v for k, v in d.items() if k.startswith("h")}
                               for y, d in py.items()})
        yr_rank = yr_ret.rank(ascending=False)
        consistency[sym] = dict(
            per_year=py,
            h1_h2_spearman=round(float(rho), 3), h1_h2_spearman_p=round(float(p), 4),
            h1_h2_pearson=round(float(pr[0]), 3),
            neighbour_spearman=round(float(nb_rho), 3), neighbour_perm_p=round(nb_perm_p, 4),
            mean_rank_by_hour={str(H): round(float(yr_rank.loc[H].mean()), 1) for H in range(24)},
            rank_std_by_hour={str(H): round(float(yr_rank.loc[H].std()), 1) for H in range(24)},
            yr_ret=yr_ret.to_dict(),
            yr_rank=yr_rank.to_dict(),
        )
    out["consistency"] = consistency

    # cross-symbol rank correlation (full history CAGR / total log return)
    sym_vec = {}
    for sym in core.SYMBOLS:
        c = load_curves(sym); lr = logret(c)
        sym_vec[sym] = np.array([float(lr[f"h{H:02d}"].sum()) for H in range(24)])
    cross = {}
    for i, a in enumerate(core.SYMBOLS):
        for b in core.SYMBOLS[i + 1:]:
            rho, p = stats.spearmanr(sym_vec[a], sym_vec[b])
            cross[f"{a}~{b}"] = dict(spearman=round(float(rho), 3), p=round(float(p), 4))
    out["cross_symbol_rank_corr"] = cross

    # ---------- bull / bear regimes (BTC 200D SMA on 09:00 UTC daily) ----------
    hbtc = core.load_hourly("BTCUSDT")
    db = core.build_daily(hbtc, 9)
    dbb = db.copy(); dbb.index = dbb.index - pd.Timedelta(days=1)  # UTC-date labels
    m200 = core.sma(dbb["close"].to_numpy(float), 200)
    reg = pd.Series(np.where(np.isnan(m200), np.nan, (dbb["close"].to_numpy(float) > m200).astype(float)), index=dbb.index)
    reg = reg.reindex(comb_curve.index).fillna(method="ffill")
    out["regime"] = {}
    for sym in ["BTCUSDT", "ETHUSDT", "COMBINED"]:
        curves = comb_curve if sym == "COMBINED" else load_curves(sym)
        lr = logret(curves)
        res_reg = {}
        vecs = {}
        for name, mask in [("bull_above200", reg > 0.5), ("bear_below200", reg <= 0.5)]:
            v = {H: float(lr.loc[mask, f"h{H:02d}"].mean() * 365) for H in range(24)}
            vecs[name] = v
            res_reg[name] = {str(H): round(v[H], 3) for H in range(24)}
        rho, p = stats.spearmanr([vecs["bull_above200"][H] for H in range(24)],
                                 [vecs["bear_below200"][H] for H in range(24)])
        res_reg["bull_bear_spearman"] = round(float(rho), 3)
        res_reg["bull_bear_spearman_p"] = round(float(p), 4)
        res_reg["bull_days"] = int((reg > 0.5).sum()); res_reg["bear_days"] = int((reg <= 0.5).sum())
        out["regime"][sym] = res_reg

    # ---------- market microstructure: intraday profile by KST hour ----------
    prof = {}
    for sym in ["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "ADAUSDT"]:
        h = core.load_hourly(sym)
        h = h[h.index <= pd.Timestamp("2026-12-23 14:00", tz="UTC")]  # through last full KST day end
        kst = h.index + pd.Timedelta(hours=9)
        hr = kst.hour
        r1 = np.log(h["close"] / h["open"])
        absr = np.abs(r1)
        qv = h["quote_volume"]
        g = pd.DataFrame({"hr": hr, "absr": absr, "r1": r1, "qv": qv, "trades": h["trades"]}).groupby("hr")
        tab = g.agg(mean_abs_ret_bp=("absr", lambda s: float(s.mean() * 1e4)),
                    std_ret_bp=("r1", lambda s: float(s.std() * 1e4)),
                    mean_qv_share=("qv", lambda s: float(s.sum() / qv.sum() * 100)))
        prof[sym] = {str(int(i)): {k: round(float(v), 3) for k, v in row.items()} for i, row in tab.iterrows()}
    out["intraday_profile_kst"] = prof

    # ---------- close-hour feature table & relation with performance ----------
    feats = {}
    for H in range(24):
        # hours immediately before the close: KST H-3..H-1
        pre = [(H - 1) % 24, (H - 2) % 24, (H - 3) % 24]
        f = {}
        for sym in ["BTCUSDT", "ETHUSDT"]:
            p = prof[sym]
            f[f"{sym}_absret_last1h_bp"] = p[str((H - 1) % 24)]["mean_abs_ret_bp"]
            f[f"{sym}_absret_last3h_bp"] = round(float(np.mean([p[str(x)]["mean_abs_ret_bp"] for x in pre])), 3)
            f[f"{sym}_volshare_last3h_pct"] = round(float(sum(p[str(x)]["mean_qv_share"] for x in pre)), 3)
        feats[str(H)] = f
    out["close_hour_features"] = feats

    # ---------- fake breakout decomposition per hour ----------
    fb = {}
    for sym in ["BTCUSDT", "ETHUSDT", "COMBINED"]:
        t = json.load(open(RES / ("trades_BTCUSDT.json" if sym == "COMBINED" else f"trades_{sym}.json")))
        if sym == "COMBINED":
            continue
        tab = {}
        for H in range(24):
            tr = t[str(H)]
            n = len(tr)
            qs = [x for x in tr if x["held"] <= 3 and x["ret_pct"] < 0]
            qa = [x for x in tr if x["held"] <= 3]
            qlost = sum(x["ret_pct"] for x in qs)
            allret = sum(x["ret_pct"] for x in tr)
            tab[str(H)] = dict(
                trades=n, quick_stop_n=len(qs), quick_stop_share_pct=round(100 * len(qs) / n, 1),
                quick_any_share_pct=round(100 * len(qa) / n, 1),
                quick_stop_mean_loss_pct=round(float(np.mean([x["ret_pct"] for x in qs])), 2) if qs else None,
                quick_stop_sum_pct=round(float(qlost), 1),
                share_of_total_trade_sum_pct=round(100 * qlost / allret, 1) if allret else None,
                avg_loss_pct=round(float(np.mean([x["ret_pct"] for x in tr if x["ret_pct"] <= 0])), 2),
                avg_win_pct=round(float(np.mean([x["ret_pct"] for x in tr if x["ret_pct"] > 0])), 2),
                median_win_pct=round(float(np.median([x["ret_pct"] for x in tr if x["ret_pct"] > 0])), 2),
                biggest_win_pct=round(float(max(x["ret_pct"] for x in tr)), 1),
                top1_contrib_pct=round(float(max(x["ret_pct"] for x in tr)) / allret * 100, 1) if allret else None,
            )
        fb[sym] = tab
    out["fake_breakout"] = fb

    # ---------- statistical tests: block bootstrap ----------
    tests = {}
    for sym in ["BTCUSDT", "ETHUSDT", "COMBINED"]:
        curves = comb_curve if sym == "COMBINED" else load_curves(sym)
        lr = logret(curves)
        X = lr[[f"h{H:02d}" for H in range(24)]].to_numpy()  # (T, 24) log returns
        T = X.shape[0]
        tests[sym] = {}
        for block in [10, 30, 60]:
            idx = block_bootstrap_idx(T, block, 5000, np.random.default_rng(7 + block))
            # mean log return per hour per replicate
            boot = np.stack([X[idx, H].mean(axis=1) for H in range(24)], axis=1)  # (B, 24)
            base = X.mean(axis=0)  # (24,)
            res = {}
            for H in [0, 14, 15, 16, 17, 18, 20]:
                d = X[:, H] - X[:, 9]
                obs = d.mean()
                bs = boot[:, H] - boot[:, 9]
                null = bs - obs
                p = (np.sum(np.abs(null) >= abs(obs)) + 1) / 5001
                lo, hi = np.percentile(bs, [2.5, 97.5])
                res[f"h{H:02d}_vs_h09"] = dict(obs_mean_log_diff=round(float(obs), 6),
                                               obs_ann_diff_pp=round(ann_from_mean_log(base[9] + obs) - ann_from_mean_log(base[9]), 2),
                                               p_two_sided=round(float(p), 4),
                                               ci95_ann_diff_pp=[round(ann_from_mean_log(base[9] + lo) - ann_from_mean_log(base[9]), 2),
                                                                 round(ann_from_mean_log(base[9] + hi) - ann_from_mean_log(base[9]), 2)])
            # 14-18 block average vs 09
            blk = X[:, 14:19].mean(axis=1) - X[:, 9]
            obs = blk.mean(); bs = boot[:, 14:19].mean(axis=1) - boot[:, 9]; null = bs - obs
            p = (np.sum(np.abs(null) >= abs(obs)) + 1) / 5001
            res["block_14_18_vs_h09"] = dict(obs_ann_diff_pp=round(ann_from_mean_log(base[9] + obs) - ann_from_mean_log(base[9]), 2),
                                             p_two_sided=round(float(p), 4))
            # White's Reality Check: max over 24 hours of (mean log ret - bench 09)
            diffs = X - X[:, [9]]  # (T,24)
            obs_max = diffs.mean(axis=0).max(); obs_arg = int(diffs.mean(axis=0).argmax())
            # bootstrap null: centered
            bd = np.stack([diffs[idx, H].mean(axis=1) - diffs[:, H].mean() for H in range(24)], axis=1)
            max_null = bd.max(axis=1)
            p_rc = (np.sum(max_null >= obs_max) + 1) / 5001
            res["reality_check_max_vs_h09"] = dict(best_hour=obs_arg, obs_ann_diff_pp=round(ann_from_mean_log(base[9] + obs_max) - ann_from_mean_log(base[9]), 2),
                                                    p=round(float(p_rc), 4))
            # same vs 00 benchmark
            diffs0 = X - X[:, [0]]
            obs_max0 = diffs0.mean(axis=0).max(); obs_arg0 = int(diffs0.mean(axis=0).argmax())
            bd0 = np.stack([diffs0[idx, H].mean(axis=1) - diffs0[:, H].mean() for H in range(24)], axis=1)
            p_rc0 = (np.sum(bd0.max(axis=1) >= obs_max0) + 1) / 5001
            res["reality_check_max_vs_h00"] = dict(best_hour=obs_arg0, obs_ann_diff_pp=round(ann_from_mean_log(base[0] + obs_max0) - ann_from_mean_log(base[0]), 2),
                                                    p=round(float(p_rc0), 4))
            # per-hour vs 09 p-values for all hours (for Holm)
            pvals = {}
            for H in range(24):
                if H == 9:
                    continue
                d = X[:, H] - X[:, 9]; obs = d.mean(); null = (boot[:, H] - boot[:, 9]) - obs
                pvals[H] = round(float((np.sum(np.abs(null) >= abs(obs)) + 1) / 5001), 4)
            # Holm
            items = sorted(pvals.items(), key=lambda kv: kv[1])
            m = len(items); holm = {}; prev = 0.0
            for k, (H, pv) in enumerate(items):
                adj = min(1.0, max(prev, pv * (m - k)))
                holm[H] = round(adj, 4); prev = adj
            res["pvals_vs_h09"] = {str(k): v for k, v in pvals.items()}
            res["holm_vs_h09"] = {str(k): v for k, v in holm.items()}
            tests[sym][f"block{block}"] = res
    out["bootstrap_tests"] = tests

    # ---------- sensitivity: remove top-1 / top-2 trades ----------
    sens = {}
    for sym in ["BTCUSDT", "ETHUSDT", "COMBINED"]:
        if sym == "COMBINED":
            continue
        curves = load_curves(sym)
        tr_all = json.load(open(RES / f"trades_{sym}.json"))
        years = (curves.index[-1] - curves.index[0]).days / 365.25
        tab = {}
        for H in range(24):
            cv = curves[f"h{H:02d}"].to_numpy()
            final = cv[-1]
            tr = tr_all[str(H)]
            # trade multiplier = (1+ret/100) ; note ret in % of equity at entry
            mult = np.array([1 + x["ret_pct"] / 100 for x in tr])
            order = np.argsort(-mult)
            res = {}
            for k in [0, 1, 2]:
                f_adj = final / np.prod(mult[order[:k]]) if k else final
                res[f"cagr_drop_top{k}"] = round(((f_adj) ** (1 / years) - 1) * 100, 2)
            tab[str(H)] = res
        sens[sym] = tab
    out["top_trade_sensitivity"] = sens

    # ---------- walk-forward hour selection ----------
    wf = {}
    for sym in ["BTCUSDT", "ETHUSDT", "COMBINED"]:
        curves = comb_curve if sym == "COMBINED" else load_curves(sym)
        lr = logret(curves)
        yrs = sorted(set(curves.index.year))
        picks = {}
        for y in yrs[1:]:
            tr_mask = curves.index.year < y
            te_mask = curves.index.year == y
            past = lr[tr_mask].sum()
            best = int(np.argmax(past.to_numpy()))
            te = lr[te_mask].sum()
            te_rank = int(te.rank(ascending=False).loc[f"h{best:02d}"])
            te_best = int(te.to_numpy().argmax())
            picks[str(int(y))] = dict(picked=best, picked_ret_pct=round((np.exp(te[f"h{best:02d}"]) - 1) * 100, 1),
                                      oos_rank=te_rank, ex_post_best=te_best,
                                      ex_post_best_ret_pct=round((np.exp(te[f"h{te_best:02d}"]) - 1) * 100, 1),
                                      h00_ret_pct=round((np.exp(te["h00"]) - 1) * 100, 1),
                                      h09_ret_pct=round((np.exp(te["h09"]) - 1) * 100, 1),
                                      h20_ret_pct=round((np.exp(te["h20"]) - 1) * 100, 1))
        wf[sym] = picks
    out["walk_forward"] = wf

    with open(RES / "analysis.json", "w") as fh:
        json.dump(out, fh, indent=1, default=str)
    print("saved analysis.json")
    print(json.dumps(out["cross_symbol_rank_corr"], indent=1))
    for sym in ["BTCUSDT", "ETHUSDT", "COMBINED"]:
        c = out["consistency"][sym]
        print(sym, "h1/h2 spearman", c["h1_h2_spearman"], "p", c["h1_h2_spearman_p"], "| neighbour", c["neighbour_spearman"], "p", c["neighbour_perm_p"])
        for b in [10, 30, 60]:
            t = out["bootstrap_tests"][sym][f"block{b}"]
            print("  blk", b, "00vs09 p", t["h00_vs_h09"]["p_two_sided"], t["h00_vs_h09"]["obs_ann_diff_pp"],
                  "| 14-18vs09", t["block_14_18_vs_h09"], "| RC09", t["reality_check_max_vs_h09"], "| RC00", t["reality_check_max_vs_h00"])


if __name__ == "__main__":
    main()
