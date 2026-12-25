"""Step 3: additional tests — dispersion bootstrap, fresh-signal forward quality,
trade overlap, rolling-window stability, year bull/bear split."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

import core
from analyze import load_curves, logret, block_bootstrap_idx, ann_from_mean_log

HERE = Path(__file__).resolve().parent
RES = HERE / "results"
RNG = np.random.default_rng(424242)


def main():
    sc = json.load(open(RES / "scorecard.json"))
    out = {}

    comb = pd.read_csv(RES / "curves_COMBINED_BTC_ETH.csv", index_col=0, parse_dates=True)
    comb.index = pd.to_datetime(comb.index, utc=True)

    # ---------- (a) dispersion test ----------
    disp = {}
    for sym in ["BTCUSDT", "ETHUSDT", "COMBINED"]:
        curves = comb if sym == "COMBINED" else load_curves(sym)
        lr = logret(curves)
        X = lr[[f"h{H:02d}" for H in range(24)]].to_numpy()
        T = X.shape[0]
        mu = X.mean(axis=0)  # mean log return per hour
        obs_spread = mu.max() - mu.min()
        obs_max_med = mu.max() - np.median(mu)
        obs_top = int(mu.argmax()); obs_bot = int(mu.argmin())
        row = dict(obs_spread_ann_pp=round(ann_from_mean_log(mu.max()) - ann_from_mean_log(mu.min()), 2),
                   obs_best=int(obs_top), obs_worst=int(obs_bot),
                   obs_best_ann=round(ann_from_mean_log(mu.max()), 2),
                   obs_median_ann=round(ann_from_mean_log(np.median(mu)), 2),
                   obs_worst_ann=round(ann_from_mean_log(mu.min()), 2),
                   obs_max_minus_median_pp=round(ann_from_mean_log(mu.max()) - ann_from_mean_log(np.median(mu)), 2))
        for block in [10, 30, 60]:
            idx = block_bootstrap_idx(T, block, 5000, np.random.default_rng(block))
            B = np.stack([X[idx, H].mean(axis=1) for H in range(24)], axis=1)  # (reps, 24)
            # under H0 of no hour effect the resampled dispersion is the sampling noise of the spread
            spread_b = B.max(axis=1) - B.min(axis=1)
            maxmed_b = B.max(axis=1) - np.median(B, axis=1)
            p_spread = (np.sum(spread_b >= obs_spread) + 1) / 5001
            p_maxmed = (np.sum(maxmed_b >= obs_max_med) + 1) / 5001
            # 20 vs mean of other hours (paired difference)
            d20 = X[:, 20] - np.delete(X, 20, axis=1).mean(axis=1)
            b20 = B[:, 20] - np.delete(B, 20, axis=1).mean(axis=1)
            p20 = (np.sum(np.abs(b20 - d20.mean()) >= abs(d20.mean())) + 1) / 5001
            d00 = X[:, 0] - X[:, 9]
            b00 = B[:, 0] - B[:, 9]
            p00 = (np.sum(np.abs(b00 - d00.mean()) >= abs(d00.mean())) + 1) / 5001
            row[f"block{block}"] = dict(
                p_spread=round(float(p_spread), 4), p_max_minus_median=round(float(p_maxmed), 4),
                spread_boot_median_pp=round(ann_from_mean_log(mu.min() + np.median(spread_b)) - ann_from_mean_log(mu.min()), 2),
                spread_boot_p95_pp=round(ann_from_mean_log(mu.min() + np.percentile(spread_b, 95)) - ann_from_mean_log(mu.min()), 2),
                p_h20_vs_mean_others=round(float(p20), 4),
                h20_vs_mean_others_pp=round(ann_from_mean_log(mu.mean() + d20.mean()) - ann_from_mean_log(mu.mean()), 2),
                h00_vs_h09_pp=round(ann_from_mean_log(mu[9] + d00.mean()) - ann_from_mean_log(mu[9]), 2),
                p_h00_vs_h09=round(float(p00), 4),
            )
        disp[sym] = row
    out["dispersion"] = disp

    # ---------- (b) fresh-signal forward quality ----------
    fs = {}
    for sym in ["BTCUSDT", "ETHUSDT"]:
        h = core.load_hourly(sym)
        days = core.common_days(h, range(24))
        tab = {}
        for H in range(24):
            d = core.build_daily(h, H).reindex(days)
            f = core.features_from_daily(d)
            st = f["state"].astype(bool)
            fresh = np.where(st[1:] & ~st[:-1])[0] + 1  # state turns on at close of day i -> enter at close[i] (= next open)
            c = f["c"]
            fwd = {}
            for k in [1, 3, 5, 10, 20]:
                vals = [c[i + k] / c[i] - 1 for i in fresh if i + k < len(c)]
                fwd[f"fwd{k}_mean_pct"] = round(float(np.mean(vals) * 100), 2)
                fwd[f"fwd{k}_median_pct"] = round(float(np.median(vals) * 100), 2)
                fwd[f"fwd{k}_hit_pct"] = round(float(np.mean(np.array(vals) > 0) * 100), 1)
            tab[str(H)] = dict(n_signals=int(len(fresh)), **fwd)
        fs[sym] = tab
    out["fresh_signal_forward"] = fs

    # ---------- (c) trade overlap ----------
    ov = {}
    for sym in ["BTCUSDT", "ETHUSDT"]:
        tr = json.load(open(RES / f"trades_{sym}.json"))
        entries = {H: set(t["entry_day"] for t in tr[str(H)]) for H in range(24)}
        mat = np.zeros((24, 24))
        for a in range(24):
            for b in range(24):
                inter = len(entries[a] & entries[b]); uni = len(entries[a] | entries[b])
                mat[a, b] = inter / uni if uni else 0
        mean_off = (mat.sum() - np.trace(mat)) / (24 * 24 - 24)
        ov[sym] = dict(
            jaccard_00_09=round(float(mat[0, 9]), 3), jaccard_00_20=round(float(mat[0, 20]), 3),
            jaccard_09_20=round(float(mat[9, 20]), 3), jaccard_00_17=round(float(mat[0, 17]), 3),
            jaccard_14_17=round(float(mat[14, 17]), 3),
            mean_pairwise_jaccard=round(float(mean_off), 3),
            neighbour_mean_jaccard=round(float(np.mean([mat[H, (H + 1) % 24] for H in range(24)])), 3),
            overlap_00_09_entries=len(entries[0] & entries[9]),
            n_entries_00=len(entries[0]), n_entries_09=len(entries[9]),
        )
    out["trade_overlap"] = ov

    # ---------- (d) rolling-window stability ----------
    roll = {}
    for sym in ["BTCUSDT", "ETHUSDT", "COMBINED"]:
        curves = comb if sym == "COMBINED" else load_curves(sym)
        lr = logret(curves)
        rows = {}
        for end_year in range(2019, 2027):
            end = pd.Timestamp(f"{end_year}-12-31", tz="UTC")
            start = end - pd.DateOffset(years=3)
            sub = lr[(lr.index > start) & (lr.index <= end)]
            if len(sub) < 300:
                continue
            s = sub.sum().to_numpy()
            order = np.argsort(-s)
            rows[str(end_year)] = dict(best=int(order[0]), rank_00=int(np.where(order == 0)[0][0]) + 1,
                                        rank_09=int(np.where(order == 9)[0][0]) + 1,
                                        rank_20=int(np.where(order == 20)[0][0]) + 1,
                                        rank_17=int(np.where(order == 17)[0][0]) + 1,
                                        top3=[int(x) for x in order[:3]])
        roll[sym] = rows
    # 3-year window used by the earlier quick check: 2023-12-01 ~ 2026-12-16
    sub_win = {}
    for sym in ["BTCUSDT", "ETHUSDT"]:
        curves = load_curves(sym); lr = logret(curves)
        sub = lr[(lr.index >= pd.Timestamp("2023-12-01", tz="UTC")) & (lr.index <= pd.Timestamp("2026-12-16", tz="UTC"))]
        s = sub.sum()
        rk = s.rank(ascending=False)
        sub_win[sym] = dict(top5=[(int(i[1:]), round(float(np.exp(s[i]) - 1) * 100, 1)) for i in s.sort_values(ascending=False).index[:5]],
                            r00=float(np.exp(s["h00"]) - 1) * 100, rank00=int(rk["h00"]),
                            r09=float(np.exp(s["h09"]) - 1) * 100, rank09=int(rk["h09"]),
                            r14_18_mean=round(float(np.mean([np.exp(s[f"h{H:02d}"]) - 1 for H in range(14, 19)]) * 100), 1),
                            rank14_18=round(float(np.mean([rk[f"h{H:02d}"] for H in range(14, 19)])), 1))
        # full-history counterparts
        s_all = lr.sum(); rk_all = s_all.rank(ascending=False)
        sub_win[sym]["full_rank00"] = int(rk_all["h00"]); sub_win[sym]["full_rank09"] = int(rk_all["h09"])
        sub_win[sym]["full_rank14_18"] = round(float(np.mean([rk_all[f"h{H:02d}"] for H in range(14, 19)])), 1)
    out["rolling_windows"] = roll
    out["window_vs_full"] = sub_win

    # ---------- (e) bull/bear YEAR split ----------
    hb = core.load_hourly("BTCUSDT")
    db = core.build_daily(hb, 9); db.index = db.index - pd.Timedelta(days=1)
    yr = db["close"].resample("YE").last()
    yr_ret = yr.pct_change().dropna() * 100
    out["btc_yearly_bh_return_pct"] = {str(k.year): round(float(v), 1) for k, v in yr_ret.items()}
    bull_years = [int(k.year) for k, v in yr_ret.items() if v > 0]
    bear_years = [int(k.year) for k, v in yr_ret.items() if v <= 0]
    out["bull_years"] = bull_years; out["bear_years"] = bear_years
    ysplit = {}
    for sym in ["BTCUSDT", "ETHUSDT", "COMBINED"]:
        curves = comb if sym == "COMBINED" else load_curves(sym)
        lr = logret(curves)
        y = lr.index.year
        b = lr[np.isin(y, bull_years)].sum(); be = lr[np.isin(y, bear_years)].sum()
        rho, p = stats.spearmanr(b.to_numpy(), be.to_numpy())
        ysplit[sym] = dict(bull_year_vec={str(H): round(float(b.iloc[H]), 3) for H in range(24)},
                           bear_year_vec={str(H): round(float(be.iloc[H]), 3) for H in range(24)},
                           spearman=round(float(rho), 3), p=round(float(p), 4),
                           bull_best=int(b.to_numpy().argmax()), bear_best=int(be.to_numpy().argmax()),
                           bull_rank00=int(b.rank(ascending=False).iloc[0]), bull_rank09=int(b.rank(ascending=False).iloc[9]),
                           bear_rank00=int(be.rank(ascending=False).iloc[0]), bear_rank09=int(be.rank(ascending=False).iloc[9]))
    out["year_bull_bear_split"] = ysplit

    with open(RES / "analysis2.json", "w") as fh:
        json.dump(out, fh, indent=1, default=str)
    print(json.dumps(out["dispersion"], indent=1))
    print(json.dumps(out["trade_overlap"], indent=1))
    print(json.dumps(out["window_vs_full"], indent=1, default=str))
    print(json.dumps(out["btc_yearly_bh_return_pct"], indent=1))
    for s in ["BTCUSDT", "ETHUSDT", "COMBINED"]:
        print(s, "year split spearman", out["year_bull_bear_split"][s]["spearman"], out["year_bull_bear_split"][s]["p"])
        print("rolling", json.dumps(out["rolling_windows"][s]))


if __name__ == "__main__":
    main()
