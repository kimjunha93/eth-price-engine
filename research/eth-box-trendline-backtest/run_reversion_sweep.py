"""돈치안 역추세 전수 스윕 -> results/reversion_sweep.json"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from common import Data, slice_metrics
from reversion import run_reversion, summarize_rev

HERE = Path(__file__).resolve().parent
OUT = HERE / "results"
OUT.mkdir(exist_ok=True)


def variant_id(N, tol, exit_level, stop, entry_mode):
    t = f"tol{int(round(tol * 100))}"
    s = "nostop" if stop is None else f"stop{int(round(stop * 100))}"
    return f"donch{N}_{t}_{exit_level}_{s}_{entry_mode}"


def main():
    D = Data()
    rows = []
    for entry_mode in ("close", "touch"):
        for N in (20, 30, 60):
            for tol in (0.0, 0.02):
                for exit_level in ("mid", "upper"):
                    for stop in (None, 0.03, 0.05, 0.08):
                        res = run_reversion(D, N=N, tol=tol, exit_level=exit_level, stop=stop,
                                            entry_mode=entry_mode)
                        row = dict(id=variant_id(N, tol, exit_level, stop, entry_mode), N=N, tol=tol,
                                   exit_level=exit_level, stop_pct=stop, entry_mode=entry_mode)
                        row.update(slice_metrics(res["r"], D)[0])
                        row.update(summarize_rev(res, D))
                        np.save(OUT / f"eq_{row['id']}.npy", res["equity"])
                        if len(res["trades"]):
                            tr = res["trades"]
                            worst = sorted(tr, key=lambda x: x["ret_pct"])[:5]
                            row["worst_trades"] = [
                                dict(entry_day=D.date(w["entry_idx"]), exit_day=D.date(min(w["exit_idx"], D.n - 1)),
                                     ret_pct=round(w["ret_pct"], 2), reason=w["reason"],
                                     entry_px=round(w["entry_px"], 2), exit_px=round(w["exit_px"], 2))
                                for w in worst]
                        rows.append(row)

    json.dump(rows, open(OUT / "reversion_sweep.json", "w"), ensure_ascii=False, indent=1, default=float)
    print("variants", len(rows))
    rows.sort(key=lambda r: -r["cagr_pct"])
    print("== top 15 by CAGR")
    for r in rows[:15]:
        print(f"{r['id']:42s} CAGR {r['cagr_pct']:7.2f} MDD {r['mdd_pct']:6.2f} Calmar {r['calmar']:5.2f} "
              f"IS {r['is_cagr_pct']:6.2f} OOS {r['oos_cagr_pct']:7.2f} tr {r['trades']:4d} win {r['win_rate_pct']} "
              f"PF {r['profit_factor']} worst {r['worst_trade_pct']}")
    print("== top 10 by Calmar")
    rows.sort(key=lambda r: -r["calmar"])
    for r in rows[:10]:
        print(f"{r['id']:42s} CAGR {r['cagr_pct']:7.2f} MDD {r['mdd_pct']:6.2f} Calmar {r['calmar']:5.2f} "
              f"IS {r['is_cagr_pct']:6.2f} OOS {r['oos_cagr_pct']:7.2f} tr {r['trades']:4d} win {r['win_rate_pct']} PF {r['profit_factor']}")


if __name__ == "__main__":
    main()
