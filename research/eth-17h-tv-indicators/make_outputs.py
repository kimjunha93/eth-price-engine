"""results.json 통합 + REPORT.md용 마크다운 표 출력."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
RES = HERE / "results"

BASE = json.load(open(RES / "validation_summary.json"))["baseline"]


def r2(x, n=2):
    if pd.isna(x):
        return None
    return round(float(x), n)


def main():
    df = pd.read_csv(RES / "sweep_results_with_stats.csv.gz", low_memory=False)
    byk = pd.read_csv(RES / "table_by_k.csv")
    byk_raw = pd.read_csv(RES / "table_by_k_raw.csv")
    sel = pd.read_csv(RES / "table_is_selection.csv")
    val = pd.read_csv(RES / "table_candidates_validated.csv")
    b38 = pd.read_csv(RES / "table_both_half_winners_38.csv")
    fam = pd.read_csv(RES / "table_family_frequency.csv", index_col=0)
    summ = json.load(open(RES / "validation_summary.json"))
    extra = json.load(open(RES / "extra_summary.json"))
    yr = pd.read_csv(RES / "table_yearly_comparison.csv", index_col=0)

    cols5 = ["tier", "k", "entry_ids", "exit_ids", "trail", "full_cagr", "full_mdd", "full_calmar", "full_sharpe",
             "trades", "win_rate", "exposure", "is_cagr", "is_sharpe", "oos_cagr", "oos_sharpe", "etf_cagr", "etf_sharpe"]
    top5 = df.sort_values("full_cagr", ascending=False).head(5)[cols5].copy()
    top5s = df.sort_values("full_sharpe", ascending=False).head(5)[cols5].copy()
    top5c = df.sort_values("full_calmar", ascending=False).head(5)[cols5].copy()

    def recs(t):
        out = []
        for _, r in t.iterrows():
            d = {}
            for c in t.columns:
                v = r[c]
                if isinstance(v, (np.floating, float)):
                    d[c] = None if pd.isna(v) else round(float(v), 4)
                elif isinstance(v, (np.integer,)):
                    d[c] = int(v)
                else:
                    d[c] = None if (isinstance(v, float) and pd.isna(v)) else v
            out.append(d)
        return out

    cand_cols = ["uid", "tier", "k", "entry_ids", "exit_ids", "trail", "full_cagr", "full_mdd", "full_calmar",
                 "full_sharpe", "is_cagr", "is_sharpe", "oos_cagr", "oos_sharpe", "etf_cagr", "etf_sharpe",
                 "trades", "win_rate", "exposure", "boot_p_mean", "boot_p_sharpe", "q_mean", "q_sharpe",
                 "remove1_cagr", "remove1_sharpe", "remove2_cagr", "top1_trade_ret_pct", "top2_trade_ret_pct",
                 "nb_n_neighbors", "nb_share_full_cagr_beat", "nb_share_both_cagr_beat", "nb_med_full_cagr",
                 "nb_med_oos_cagr", "beat_full_cagr", "beat_both_cagr", "beat_both_sharpe", "beat_etf_cagr"]
    val_out = recs(val[val.uid.isin(val.uid)].sort_values("full_cagr", ascending=False)[cand_cols])

    b38_cols = ["uid", "k", "tier", "entry_ids", "trail", "full_cagr", "full_mdd", "full_calmar", "full_sharpe",
                "is_cagr", "is_sharpe", "oos_cagr", "oos_sharpe", "etf_cagr", "etf_sharpe", "trades", "win_rate",
                "boot_p_mean", "boot_p_sharpe", "remove1_cagr", "remove2_cagr", "top1_trade_ret_pct",
                "nb_share_full_cagr_beat", "nb_share_both_cagr_beat", "nb_med_oos_cagr"]

    results = dict(
        title="ETH 17시(KST) 마감 전 역사 트레이딩뷰 지표 1~4개 조합 대규모 백테스트 & 과최적화 검증",
        generated="2026-12-25",
        data=dict(symbol="ETHUSDT (Binance spot 1h -> 17:00 KST daily)",
                  complete_days=3357, eval_days=3337, eval_start="2017-09-10", eval_end="2026-12-23",
                  years=9.284, cost_per_side_bp=9, fill="T일 종가 신호 -> T+1일 시가 체결 (당일 재진입 금지, 롱온리·현금)"),
        baseline_v7=BASE,
        universe=dict(families=22, modes_total=112, modes_core=44),
        sweep=dict(n_raw=int(summ["n_raw"]), n_unique=int(summ["n_unique"]),
                   by_tier_k=summ["by_tier"],
                   by_k_unique=recs(byk), by_k_raw=recs(byk_raw),
                   is_selection_protocol=recs(sel),
                   family_frequency_share_pct=fam.round(1).to_dict(),
                   yearly_cagr_like_pct=yr.drop(index=[i for i in yr.index if i.endswith("_id")]).round(1).to_dict()),
        top5_full_cagr=recs(top5),
        top5_full_sharpe=recs(top5s),
        top5_full_calmar=recs(top5c),
        reality_check=summ["rc"],
        multiple_testing=dict(n_tests=summ["n_tests"], bonferroni_thr=summ["bonferroni_thr"],
                              n_p_mean_lt05=summ["n_p_mean_lt05"], n_q_mean_lt05=summ["n_q_mean_lt05"],
                              n_q_mean_lt10=summ["n_q_mean_lt10"], n_p_sharpe_lt05=summ["n_p_sh_lt05"],
                              n_q_sharpe_lt05=summ["n_q_sh_lt05"], n_q_sharpe_lt10=summ["n_q_sh_lt10"],
                              min_boot_p_mean=float(df.boot_p_mean.min()),
                              min_boot_p_sharpe=float(df.boot_p_sharpe.min())),
        counts=dict(n_beat_full_cagr=summ["n_beat_full_cagr"], n_beat_full_sharpe=summ["n_beat_full_sharpe"],
                    n_beat_both_cagr=summ["n_beat_both_cagr"], n_beat_both_sharpe=summ["n_beat_both_sharpe"],
                    n_beat_both_full_cagr=summ["n_beat_both_full_cagr"], n_beat_etf_cagr=summ["n_beat_etf_cagr"]),
        screens=extra["screens"],
        candidates_validated=val_out,
        both_half_winners_38=recs(b38[b38_cols].sort_values("full_calmar", ascending=False)),
    )
    with open(HERE / "results.json", "w") as f:
        json.dump(results, f, indent=1, ensure_ascii=False)
    print("wrote", HERE / "results.json", "size", (HERE / "results.json").stat().st_size)

    # ---- 마크다운 표 출력 (보고서 작성용)
    def md(t, cols=None, nd=2):
        t = t.copy()
        if cols:
            t = t[cols]
        for c in t.columns:
            if t[c].dtype.kind == "f":
                t[c] = t[c].round(nd)
        print(t.to_markdown(index=False))

    print("\n### by_k")
    md(byk[["k", "n_unique", "med_cagr", "med_sharpe", "med_mdd", "pct_beat_full_cagr", "pct_beat_full_sharpe",
             "pct_beat_is_cagr", "pct_beat_oos_cagr", "pct_beat_both_cagr", "n_full_cagr_winner",
             "winner_survive_oos_pct", "winner_survive_both_pct", "best_cagr", "best_sharpe", "best_calmar"]])
    print("\n### RAW by_k")
    md(byk_raw)
    print("\n### IS selection")
    md(sel)
    print("\n### TOP5 CAGR")
    md(top5, ["tier", "k", "entry_ids", "trail", "full_cagr", "full_mdd", "full_calmar", "full_sharpe", "trades",
              "win_rate", "is_cagr", "oos_cagr", "etf_cagr"])
    print("\n### TOP5 Sharpe")
    md(top5s, ["tier", "k", "entry_ids", "trail", "full_cagr", "full_mdd", "full_calmar", "full_sharpe", "trades",
               "win_rate", "is_cagr", "oos_cagr", "etf_cagr"])
    print("\n### TOP5 Calmar")
    md(top5c, ["tier", "k", "entry_ids", "trail", "full_cagr", "full_mdd", "full_calmar", "full_sharpe", "trades",
               "win_rate", "is_cagr", "oos_cagr", "etf_cagr"])
    print("\n### top5 validation rows")
    md(val[val.uid.isin(top5.index)][["uid", "entry_ids", "boot_p_mean", "boot_p_sharpe", "remove1_cagr", "remove2_cagr",
                                       "top1_trade_ret_pct", "nb_share_full_cagr_beat", "nb_share_both_cagr_beat"]])
    print("\n### both38 top 10")
    md(b38.sort_values("full_calmar", ascending=False).head(10)[
        ["uid", "k", "entry_ids", "trail", "full_cagr", "full_mdd", "full_calmar", "full_sharpe", "is_cagr", "oos_cagr",
         "etf_cagr", "trades", "win_rate", "boot_p_mean", "boot_p_sharpe", "remove1_cagr", "nb_share_both_cagr_beat"]])
    print("\n### yearly")
    print(yr.round(1).to_string())


if __name__ == "__main__":
    main()
