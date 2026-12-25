"""자동 빗각 전략 전수 스윕 -> results/trendline_sweep.json"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from common import Data, slice_metrics
from trendline import Lines, line_stats, run_trendline, summarize_tl

HERE = Path(__file__).resolve().parent
OUT = HERE / "results"
OUT.mkdir(exist_ok=True)


def variant_id(strat, w, M, exit_mode, stop, buf):
    s = "nostop" if stop is None else f"stop{int(round(stop * 100))}"
    b = f"buf{int(round(buf * 1000))}"
    return f"tl{strat}_{exit_mode}_w{w}_M{M}_{s}_{b}"


def main():
    D = Data()
    rows = []
    line_cache = {}
    for w in (3, 5):
        for M in (4, 6, 8):
            L = Lines(D, w=w, M=M)
            line_cache[(w, M)] = L
            print("lines", w, M, line_stats(L))
            for strat in ("A", "B"):
                exits = ("support", "support_failed") if strat == "A" else ("resistance", "line_break")
                for exit_mode in exits:
                    for stop in (None, 0.02, 0.04, 0.05, 0.08):
                        if strat == "A" and stop in (0.02, 0.04):
                            continue
                        if strat == "B" and stop in (0.05, 0.08):
                            continue
                        for buf in (0.0, 0.005, 0.01):
                            res = run_trendline(D, L, strategy=strat, exit_mode=exit_mode, stop=stop, buf=buf)
                            vid = variant_id(strat, w, M, exit_mode, stop, buf)
                            row = dict(id=vid, strategy=strat, w=w, M=M, exit_mode=exit_mode,
                                       stop_pct=stop, buf=buf)
                            row.update(slice_metrics(res["r"], D)[0])
                            row.update(summarize_tl(res, D))
                            np.save(OUT / f"eq_{vid}.npy", res["equity"])
                            tr = res["trades"]
                            if tr:
                                worst = sorted(tr, key=lambda x: x["ret_pct"])[:5]
                                row["worst_trades"] = [
                                    dict(entry_day=D.date(w_["entry_idx"]),
                                         exit_day=D.date(min(w_["exit_idx"], D.n - 1)),
                                         ret_pct=round(w_["ret_pct"], 2), reason=w_["reason"],
                                         entry_px=round(w_["entry_px"], 2), exit_px=round(w_["exit_px"], 2))
                                    for w_ in worst]
                            rows.append(row)

    json.dump(rows, open(OUT / "trendline_sweep.json", "w"), ensure_ascii=False, indent=1, default=float)
    print("variants", len(rows))
    for strat in ("A", "B"):
        sub = sorted([r for r in rows if r["strategy"] == strat], key=lambda r: -r["cagr_pct"])
        print(f"\n== strategy {strat}: top 12 by CAGR")
        for r in sub[:12]:
            print(f"{r['id']:52s} CAGR {r['cagr_pct']:7.2f} MDD {r['mdd_pct']:6.2f} Calmar {r['calmar']:5.2f} "
                  f"IS {r['is_cagr_pct']:6.2f} OOS {r['oos_cagr_pct']:7.2f} tr {r['trades']:3d} win {r['win_rate_pct']} "
                  f"PF {r['profit_factor']} worst {r['worst_trade_pct']}")
        sub2 = sorted([r for r in rows if r["strategy"] == strat], key=lambda r: -r["calmar"])
        print(f"== strategy {strat}: top 8 by Calmar")
        for r in sub2[:8]:
            print(f"{r['id']:52s} CAGR {r['cagr_pct']:7.2f} MDD {r['mdd_pct']:6.2f} Calmar {r['calmar']:5.2f} "
                  f"IS {r['is_cagr_pct']:6.2f} OOS {r['oos_cagr_pct']:7.2f} tr {r['trades']:3d} win {r['win_rate_pct']}")


if __name__ == "__main__":
    main()
