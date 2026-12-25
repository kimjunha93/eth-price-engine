"""추가 분석: 가족 빈도, 전반/후반 모두 이긴 38개 전수 민감도, 연도별 비교, 종합 스크린."""
from __future__ import annotations

import json
import pickle
from pathlib import Path

import numpy as np
import pandas as pd

import common as C
import modes as M
import validate as V

HERE = Path(__file__).resolve().parent
RES = HERE / "results"


def main():
    V._setup()
    D = V._G["_D"]
    modes = V._G["_modes"]
    df = pd.read_csv(RES / "sweep_results_with_stats.csv.gz", low_memory=False)
    with open(RES / "sweep_meta.pkl", "rb") as f:
        meta = pickle.load(f)
    uniques = meta["unique"]
    V._G["unique"] = uniques
    B = V.BASE

    # ---- 가족 빈도: 전체, full CAGR 상위 100, 전·후반 모두 이긴 38개
    rows = []
    sets = {
        "all_unique": df,
        "full_cagr_top100": df.sort_values("full_cagr", ascending=False).head(100),
        "full_sharpe_top100": df.sort_values("full_sharpe", ascending=False).head(100),
        "both_half_cagr_38": df[df.beat_both_cagr],
        "both_half_sharpe_193": df[df.beat_both_sharpe],
    }
    for name, g in sets.items():
        cnt = g.families.str.split("+").explode().value_counts(normalize=True) * 100
        for fam, pct in cnt.items():
            rows.append(dict(set=name, family=fam, share_pct=round(float(pct), 1), n=len(g)))
    fam_tab = pd.DataFrame(rows)
    fam_piv = fam_tab.pivot(index="family", columns="set", values="share_pct").fillna(0)
    fam_piv = fam_piv.sort_values("full_cagr_top100", ascending=False)
    fam_piv.to_csv(RES / "table_family_frequency.csv")
    print(fam_piv.round(1).to_string())

    # ---- 전·후반 모두 이긴 38개 전수: 거래 제거 · 이웃 안정성
    both = df[df.beat_both_cagr].copy()
    rows = []
    for i, row in both.iterrows():
        u = uniques[i]
        pos, r, trades = V.strategy_pos(u)
        tr = V.trade_removal(r, trades, D, topn=2)
        nb, _ = V.neighbor_stability(u, D, modes)
        rows.append(dict(
            uid=int(i), k=int(row.k), tier=row.tier, entry_ids=row.entry_ids, trail=row.trail,
            full_cagr=row.full_cagr, full_mdd=row.full_mdd, full_calmar=row.full_calmar, full_sharpe=row.full_sharpe,
            is_cagr=row.is_cagr, is_sharpe=row.is_sharpe, oos_cagr=row.oos_cagr, oos_sharpe=row.oos_sharpe,
            etf_cagr=row.etf_cagr, etf_sharpe=row.etf_sharpe, trades=int(row.trades), win_rate=row.win_rate,
            boot_p_mean=row.boot_p_mean, boot_p_sharpe=row.boot_p_sharpe,
            remove1_cagr=tr["remove_top1"]["cagr"], remove1_oos_cagr=tr["remove_top1"]["oos_cagr"],
            remove2_cagr=tr["remove_top2"]["cagr"],
            top1_trade_ret_pct=tr["top_trades"][0]["ret_pct"],
            top2_trade_ret_pct=tr["top_trades"][1]["ret_pct"] if len(tr["top_trades"]) > 1 else np.nan,
            nb_share_full_cagr_beat=nb.get("share_full_cagr_beat", np.nan),
            nb_share_both_cagr_beat=nb.get("share_both_cagr_beat", np.nan),
            nb_med_full_cagr=nb.get("med_full_cagr", np.nan),
            nb_med_oos_cagr=nb.get("med_oos_cagr", np.nan),
            n_neighbors=nb.get("n_neighbors", 0),
        ))
    both38 = pd.DataFrame(rows).sort_values("full_calmar", ascending=False)
    both38.to_csv(RES / "table_both_half_winners_38.csv", index=False)
    print("\n38 both-half CAGR winners summary:")
    print(both38[["full_cagr", "is_cagr", "oos_cagr", "etf_cagr", "full_sharpe", "oos_sharpe", "trades",
                  "remove1_cagr", "remove2_cagr", "nb_share_full_cagr_beat", "nb_share_both_cagr_beat",
                  "boot_p_mean", "boot_p_sharpe"]].describe().round(2).to_string())

    screens = dict(
        n_both=len(both38),
        survive_remove1_cagr_gt_v7=int((both38.remove1_cagr > B["full_cagr"]).sum()),
        survive_remove1_and_neighbor50=int(((both38.remove1_cagr > B["full_cagr"]) & (both38.nb_share_both_cagr_beat >= 50)).sum()),
        survive_remove1_oos_gt_v7=int((both38.remove1_oos_cagr > B["oos_cagr"]).sum()),
        survive_etf_gt_v7=int((both38.etf_cagr > B["etf_cagr"]).sum()),
        survive_etf_and_remove1=int(((both38.etf_cagr > B["etf_cagr"]) & (both38.remove1_cagr > B["full_cagr"])).sum()),
        neighbor_majority_both=int((both38.nb_share_both_cagr_beat >= 50).sum()),
    )
    print(screens)

    # ---- 후보 2~3개의 연도별 성과 (V7 대비)
    years = {}
    def yearly(r):
        out = {}
        yrs = D.days.year.to_numpy()
        for y in sorted(set(yrs[D.start:])):
            m = (yrs == y) & (np.arange(D.n) >= D.start)
            rr = r[m]
            out[str(y)] = round(float(np.prod(1 + rr) ** (365.25 / max(len(rr), 1)) - 1) * 100, 1) if len(rr) else None
        return out

    s20 = C.sma(D.c, 20); r14 = C.rsi(D.c, 14)
    v7pos = C.pos_from_signals((D.c > s20) & (r14 > 50), (D.c < s20) | (r14 < 50), D.start)
    r_v7 = C.daily_returns(v7pos, D)
    years["V7(E1)"] = yearly(r_v7)
    picks = {
        "top1_full_cagr": int(df.sort_values("full_cagr", ascending=False).index[0]),
        "best_both_half_calmar": int(both38.iloc[0].uid),
    }
    for name, uid in picks.items():
        _, r, _ = V.strategy_pos(uniques[uid])
        years[name] = yearly(r)
        years[name + "_id"] = df.loc[uid, "entry_ids"]
    yr = pd.DataFrame(years).T
    yr.to_csv(RES / "table_yearly_comparison.csv")
    print("\nYearly CAGR-like (%):")
    print(yr.to_string())

    with open(RES / "extra_summary.json", "w") as f:
        json.dump(dict(screens=screens, picks=picks), f, indent=1, ensure_ascii=False)


if __name__ == "__main__":
    main()
