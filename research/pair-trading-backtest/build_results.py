"""Stage 5: assemble results.json from all intermediate outputs."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

OUT = Path("/workspace/research/pair-trading-backtest")
RES = OUT / "results"

TS = [72.0, 168.0, 336.0, 0.0]
TS_LAB = ["72h", "168h", "336h", "none"]


def fnum(x, nd=5):
    """JSON-safe rounding."""
    if isinstance(x, (np.floating, float)):
        if not np.isfinite(x):
            return None
        return round(float(x), nd)
    if isinstance(x, (np.integer, int)):
        return int(x)
    return x


def clean(d):
    out = {}
    for k, v in d.items():
        if isinstance(v, (np.floating, float, np.integer, int, np.bool_, bool, str)) or v is None:
            out[k] = fnum(v) if not isinstance(v, (str, bool, np.bool_)) else (bool(v) if isinstance(v, (bool, np.bool_)) else v)
        else:
            out[k] = v
    return out


def bh_fdr(pv):
    pv = np.asarray(pv, float)
    q = np.full_like(pv, np.nan)
    m = np.isfinite(pv)
    v = pv[m]; n = len(v)
    if n == 0:
        return q
    o = np.argsort(v)
    r = v[o] * n / np.arange(1, n + 1)
    r = np.minimum.accumulate(r[::-1])[::-1]
    r = np.minimum(r, 1.0)
    out = np.empty(n); out[o] = r
    q[m] = out
    return q


def main():
    meta = json.loads((RES / "prep_meta.json").read_text())
    g = pd.read_pickle(RES / "grid_all.pkl")
    p = pd.read_pickle(RES / "portfolio_all.pkl")
    vi = pd.read_csv(RES / "individual_shortlist_validation.csv")
    vp = pd.read_csv(RES / "portfolio_shortlist_validation.csv")
    cen = pd.read_csv(RES / "portfolio_central_templates.csv")
    bench = json.loads((RES / "benchmarks.json").read_text())
    diag = pd.read_csv(RES / "pair_diagnostics.csv")

    g30 = g[g.n >= 30].copy()
    g30["avg_net_4bp"] = g30.avg_gross + g30.avg_fund - 0.0004
    g30["avg_net_20bp"] = g30.avg_gross + g30.avg_fund - 0.0020

    # ---------- individual summary
    all3 = g30[(g30.cagr_h1 > 0) & (g30.cagr_h2 > 0) & (g30.cagr_etf > 0)]
    ind_summary = dict(
        n_combos=len(g),
        n_combos_valid_target=len(g30),
        n_trades_pooled=int(g.n.sum()),
        avg_net_positive_share=float((g.avg_net > 0).mean()),
        avg_net_bp_mean=float(g.avg_net.mean() * 1e4),
        avg_net_bp_median=float(g.avg_net.median() * 1e4),
        avg_net_bp_p25=float(g.avg_net.quantile(.25) * 1e4),
        avg_net_bp_p75=float(g.avg_net.quantile(.75) * 1e4),
        avg_net_bp_p95=float(g.avg_net.quantile(.95) * 1e4),
        avg_net_bp_p99=float(g.avg_net.quantile(.99) * 1e4),
        avg_gross_bp_mean=float(g.avg_gross.mean() * 1e4),
        avg_gross_bp_median=float(g.avg_gross.median() * 1e4),
        avg_fund_bp_mean=float(g.avg_fund.mean() * 1e4),
        avg_fund_bp_median=float(g.avg_fund.median() * 1e4),
        pooled_avg_net_pct=float(g.sum_net.sum() / g.n.sum() * 100),
        pooled_avg_gross_pct=float(g.sum_gross.sum() / g.n.sum() * 100),
        fee_sensitivity=dict(
            limit_4bp_positive_share=float(((g.avg_gross + g.avg_fund - 0.0004) > 0).mean()),
            limit_4bp_median_bp=float(((g.avg_gross + g.avg_fund - 0.0004).median()) * 1e4),
            base_10bp_positive_share=float((g.avg_net > 0).mean()),
            base_10bp_median_bp=float(g.avg_net.median() * 1e4),
            full_20bp_positive_share=float(((g.avg_gross + g.avg_fund - 0.0020) > 0).mean()),
            full_20bp_median_bp=float(((g.avg_gross + g.avg_fund - 0.0020).median()) * 1e4),
        ),
        fdr=dict(rule="BH-FDR over 288,000 individual-pair combos (one-sided t-test on per-trade net returns, n>=5)",
                 q_lt_0_05=int((g.q_val < 0.05).sum()), q_lt_0_10=int((g.q_val < 0.10).sum()),
                 q_lt_0_25=int((g.q_val < 0.25).sum()), min_q=float(g.q_val.min()),
                 n_t_gt_3=int((g.t_stat > 3).sum()), n_t_gt_3_5=int((g.t_stat > 3.5).sum())),
        period_consistency=dict(all3_positive_count=int(len(all3)),
                                 all3_positive_share=float(len(all3) / len(g30))),
        frequency=dict(days_per_trade_median=float(g.days_per_trade.median()),
                       trades_per_year_median=float(g.trades_per_year.median()),
                       avg_hours_median=float(g.avg_hours.median()),
                       n_trades_median=float(g.n.median())),
        tail=dict(worst_trade_p01=float(g.worst.quantile(.01)), worst_trade_p05=float(g.worst.quantile(.05))),
        best_pairs_by_mean_avg_net=[dict(pair=k, mean_avg_net=float(v)) for k, v in
                                     g.groupby("pair").avg_net.mean().sort_values(ascending=False).head(5).items()],
        worst_pairs_by_mean_avg_net=[dict(pair=k, mean_avg_net=float(v)) for k, v in
                                      g.groupby("pair").avg_net.mean().sort_values().head(5).items()],
    )

    # dimension aggregates (for report)
    def dim_agg(col):
        t = g.groupby(col).agg(avg_net_mean=("avg_net", "mean"), avg_net_median=("avg_net", "median"),
                               positive_share=("avg_net", lambda s: (s > 0).mean()),
                               avg_net_median_bp=("avg_net", lambda s: s.median() * 1e4))
        return [dict(**{col: str(k)}, avg_net_bp_mean=float(v["avg_net_mean"] * 1e4),
                     avg_net_bp_median=float(v["avg_net_median"] * 1e4),
                     positive_share=float(v["positive_share"]))
                for k, v in t.iterrows()]

    ind_summary["by_model"] = dim_agg("model")
    ind_summary["by_window"] = dim_agg("W")
    ind_summary["by_ez"] = dim_agg("ez")
    ind_summary["by_xz"] = dim_agg("xz")
    ind_summary["by_div"] = dim_agg("div")
    ind_summary["by_ploss"] = dim_agg("ploss")
    ind_summary["by_ts"] = dim_agg("ts_lab")
    ind_summary["by_filter"] = dim_agg("filter")

    cols_ind = ["pair", "model", "W", "ez", "xz", "div", "ploss", "ts_lab", "filter", "n", "win_rate",
                "avg_net", "avg_gross", "avg_fund", "avg_hours", "worst", "cagr", "mdd", "cagr_h1",
                "cagr_h2", "cagr_etf", "t_stat", "q_val"]
    top_ind = dict(
        by_avg_net=[clean(r) for r in g30.sort_values("avg_net", ascending=False).head(10)[cols_ind].to_dict("records")],
        by_tstat=[clean(r) for r in g30.sort_values("t_stat", ascending=False).head(10)[cols_ind].to_dict("records")],
        by_cagr=[clean(r) for r in g30.sort_values("cagr", ascending=False).head(10)[cols_ind].to_dict("records")],
        by_etf=[clean(r) for r in g30.sort_values("cagr_etf", ascending=False).head(10)[cols_ind].to_dict("records")],
        by_q=[clean(r) for r in g30.sort_values("q_val").head(10)[cols_ind].to_dict("records")],
        all3_consistent_by_cagr=[clean(r) for r in all3.sort_values("cagr", ascending=False).head(10)[cols_ind].to_dict("records")],
    )

    # ---------- portfolio summary
    p["days_per_trade"] = 2549 / p.n.replace(0, np.nan)
    p["trades_per_year"] = p.n / 6.9788
    all3p = p[(p.cagr_h1 > 0) & (p.cagr_h2 > 0) & (p.cagr_etf > 0)]
    port_summary = dict(
        n_templates=6400, n_sims=len(p),
        cagr_median=float(p.cagr.median()), cagr_mean=float(p.cagr.mean()),
        cagr_p25=float(p.cagr.quantile(.25)), cagr_p75=float(p.cagr.quantile(.75)),
        cagr_p95=float(p.cagr.quantile(.95)), cagr_p99=float(p.cagr.quantile(.99)), cagr_max=float(p.cagr.max()),
        share_cagr_positive=float((p.cagr > 0).mean()),
        share_cagr_gt_20=float((p.cagr > 0.2).mean()),
        share_etf_positive=float((p.cagr_etf > 0).mean()),
        share_all3_positive=float(len(all3p) / len(p)),
        all3_positive_count=int(len(all3p)),
        by_K={str(k): dict(cagr_median=float(v.cagr.median()), cagr_mean=float(v.cagr.mean()),
                           share_positive=float((v.cagr > 0).mean()), n_median=float(v.n.median()),
                           mdd_median=float(v.mdd.median()))
              for k, v in p.groupby("K")},
        fdr=dict(rule="BH-FDR over 12,800 portfolio sims (one-sided t of daily returns, n=2549 days)",
                 q_lt_0_05=int((p.q_daily < 0.05).sum()), q_lt_0_10=int((p.q_daily < 0.10).sum()),
                 min_q=float(p.q_daily.min())),
        freq_bands=[],
    )
    for lo, hi in [(0, 1), (1, 2), (2, 3), (3, 7), (7, 30), (30, 1e9)]:
        q = p[(p.days_per_trade >= lo) & (p.days_per_trade < hi)]
        if len(q) == 0:
            continue
        b = q.loc[q.cagr.idxmax()]
        port_summary["freq_bands"].append(dict(
            days_per_trade_lo=lo, days_per_trade_hi=(None if hi > 1e8 else hi), n_sims=int(len(q)),
            median_cagr=float(q.cagr.median()), best_cagr=float(q.cagr.max()),
            share_positive=float((q.cagr > 0).mean()),
            best=clean({k: b[k] for k in ["model", "W", "ez", "xz", "div", "ploss", "ts", "filter", "K",
                                          "n", "cagr", "mdd", "cagr_h1", "cagr_h2", "cagr_etf", "d_t"]})))

    cols_p = ["model", "W", "ez", "xz", "div", "ploss", "ts", "filter", "K", "n", "avg_net", "cagr", "mdd",
              "cagr_h1", "cagr_h2", "cagr_etf", "sharpe", "d_t", "q_daily"]
    top_port = dict(
        by_cagr=[clean(r) for r in p.sort_values("cagr", ascending=False).head(10)[cols_p].to_dict("records")],
        by_dt=[clean(r) for r in p.sort_values("d_t", ascending=False).head(10)[cols_p].to_dict("records")],
        by_etf=[clean(r) for r in p.sort_values("cagr_etf", ascending=False).head(10)[cols_p].to_dict("records")],
        all3_consistent_by_cagr=[clean(r) for r in all3p.sort_values("cagr", ascending=False).head(10)[cols_p].to_dict("records")],
        min_period_best=[clean(r) for r in p.assign(minp=p[["cagr_h1", "cagr_h2", "cagr_etf"]].min(axis=1))
                         .sort_values("minp", ascending=False).head(10)[cols_p + ["minp"]].to_dict("records")],
    )

    vp2 = vp.copy()
    vp2["funding_bp_per_trade"] = vp2["avg_fund"] * 1e4
    short_port = [clean(r) for r in vp2.to_dict("records")]
    short_ind = [clean(r) for r in vi.to_dict("records")]
    central = [clean(r) for r in cen.to_dict("records")]

    # 2021 dependence of top template: from yearly columns
    top_row = vp2.sort_values("cagr", ascending=False).iloc[0]
    yr = {f"y{y}": top_row.get(f"y{y}") for y in range(2020, 2027)}
    ex21 = np.prod([1 + yr[f"y{y}"] for y in [2022, 2023, 2024, 2025, 2026]])
    ex21_cagr = ex21 ** (1 / (5 - 0.02)) - 1

    results = dict(
        meta=dict(
            study="Top-10 코인 짝꿍 페어 트레이딩 전 역사 백테스트",
            created="2026-12-25 KST",
            data="Binance spot 1h klines, 10 symbols (BTC·ETH·XRP·SOL·DOGE·ADA·AVAX·LINK·TRX·BCH)",
            data_warmup_start="2019-01-01", eval_start="2020-01-01", eval_end="2026-12-23 23:00 UTC (close 2026-12-24 00:00 UTC)",
            eval_years=6.98, n_days=2549,
            pairs=45, pair_names=meta["pairs"],
            spread_models=["ratio: z of log(PA/PB) rolling demean/sd", "beta: rolling OLS logPA = a + b logPB over W; resid z"],
            windows_h=[72, 120, 240, 480, 720],
            entry_z=[1.5, 2.0, 2.5, 3.0], exit_z=[0.0, 0.5], div_stop=[4.0, 4.5], pair_loss_stop=[0.05, 0.08],
            time_stop_h=[72, 168, 336, None],
            filters=["all", "corr30>=0.7", "corr60>=0.7", "adf30 p<0.05", "adf60 p<0.05"],
            fee_base="0.10% round-trip on total capital (5bp/side x 2 legs at 50/50 notional)",
            fee_limit="0.04% round-trip (2bp/side)",
            fee_full_notional_200="0.20% round-trip with 2x exposure (1x+1x legs = 200% notional, lev 2)",
            funding="daily fund_day_pct from research/alt-external-signals panel_funding.csv applied pro-rata hourly; long pays positive funding",
            n_combos_individual=288000, n_templates_portfolio=6400, n_sims_portfolio=12800,
            n_combos_total=300800,
            bootstrap="circular block bootstrap, 5-day blocks, 5,000 reps on daily returns",
            data_caveats="survivorship: universe = current Binance Top-10; USDT perps proxy spot; staking/borrow costs ignored",
        ),
        pair_diagnostics=[clean(r) for r in diag.to_dict("records")],
        individual_pair_grid=ind_summary,
        individual_top=top_ind,
        individual_shortlist_validation=short_ind,
        portfolio=port_summary,
        portfolio_top=top_port,
        portfolio_shortlist_validation=short_port,
        portfolio_central_templates=central,
        benchmarks=bench,
        top_template_2021_dependence=dict(template="beta W240 ez2.5 xz0.5 div4.5 ploss0.08 ts168 all K3",
                                          yearly=yr, ex2021_cagr=float(ex21_cagr)),
    )
    (OUT / "results.json").write_text(json.dumps(results, ensure_ascii=False, indent=1, default=str))
    print("wrote results.json", (OUT / "results.json").stat().st_size, "bytes")
    print("\nkey numbers:")
    print(json.dumps({k: results["individual_pair_grid"][k] for k in
                      ["n_combos", "avg_net_bp_mean", "avg_net_bp_median", "avg_net_positive_share", "fdr",
                       "period_consistency"]}, ensure_ascii=False, indent=1))
    print(json.dumps({k: results["portfolio"][k] for k in
                      ["n_sims", "cagr_median", "share_cagr_positive", "share_etf_positive",
                       "share_all3_positive", "fdr"]}, ensure_ascii=False, indent=1))
    print("top template yearly", yr, "ex2021 CAGR", ex21_cagr)


if __name__ == "__main__":
    main()
