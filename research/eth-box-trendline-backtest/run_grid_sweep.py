"""그리드 변형 전수 스윕 -> results/grid_sweep.json"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from common import COST, COST_LIMIT, Data, slice_metrics, trade_stats
from grid import run_grid, summarize_grid

HERE = Path(__file__).resolve().parent
OUT = HERE / "results"
OUT.mkdir(exist_ok=True)


def variant_id(N, K, mode, policy, stop, fee):
    sp = "nostop" if stop is None else f"stop{int(round(stop * 100))}"
    fe = "lim4" if fee == COST_LIMIT else "mkt9"
    if mode == "expand":
        base = f"expand_K{K}"
    elif mode == "wide365":
        base = f"wide365_K{K}_{policy}"
    else:
        base = f"roll{N}_K{K}_{policy}"
    return f"{base}_{sp}_{fe}"


def sweep(D: Data, fee: float, tag: str) -> list[dict]:
    rows = []
    for N in (14, 30, 60):
        for K in (10, 20):
            for policy in ("daily", "breakout"):
                for stop in (None, 0.03, 0.05, 0.10):
                    res = run_grid(D, K=K, N=N, mode="roll", policy=policy, stop_pct=stop, fee=fee)
                    row = dict(id=variant_id(N, K, "roll", policy, stop, fee), group="roll",
                               N=N, K=K, mode="roll", policy=policy, stop_pct=stop,
                               fee_bp=round(fee * 1e4, 1))
                    row.update(slice_metrics(res["r"], D)[0])
                    row.update(summarize_grid(res, D))
                    row["_res"] = res
                    rows.append(row)
    for policy in ("daily", "breakout"):
        for K in (10, 20):
            for stop in (None, 0.03, 0.05, 0.10):
                res = run_grid(D, K=K, N=365, mode="wide365", policy=policy, stop_pct=stop, fee=fee)
                row = dict(id=variant_id(365, K, "wide365", policy, stop, fee), group="wide365",
                           N=365, K=K, mode="wide365", policy=policy, stop_pct=stop,
                           fee_bp=round(fee * 1e4, 1))
                row.update(slice_metrics(res["r"], D)[0])
                row.update(summarize_grid(res, D))
                row["_res"] = res
                rows.append(row)
    for K in (10, 20):
        for stop in (None, 0.03, 0.05, 0.10):
            res = run_grid(D, K=K, N=0, mode="expand", policy="daily", stop_pct=stop, fee=fee)
            row = dict(id=variant_id(0, K, "expand", "daily", stop, fee), group="expand",
                       N=0, K=K, mode="expand", policy="daily", stop_pct=stop,
                       fee_bp=round(fee * 1e4, 1))
            row.update(slice_metrics(res["r"], D)[0])
            row.update(summarize_grid(res, D))
            row["_res"] = res
            rows.append(row)
    return rows


def main():
    D = Data()
    allrows = {}
    for fee, tag in ((COST_LIMIT, "lim4"), (COST, "mkt9")):
        rows = sweep(D, fee, tag)
        # save equities of all variants for later (best-curve chart)
        eqs = {}
        for r in rows:
            res = r.pop("_res", None)
            if res is not None:
                key = r["id"]
                np.save(OUT / f"eq_{key}.npy", res["equity"])
                # save stops for best examples later
                if res["stops"]:
                    json.dump([{**s, "date": D.date(s["day"])} for s in res["stops"]],
                              open(OUT / f"stops_{key}.json", "w"), ensure_ascii=False)
        allrows[tag] = rows
        print(tag, "variants", len(rows))

    json.dump(allrows, open(OUT / "grid_sweep.json", "w"), ensure_ascii=False, indent=1, default=float)
    # print summary top
    for tag in ("lim4", "mkt9"):
        rows = sorted(allrows[tag], key=lambda r: -r["cagr_pct"])
        print("\n== top 12 by CAGR", tag)
        for r in rows[:12]:
            print(f"{r['id']:44s} CAGR {r['cagr_pct']:7.2f} MDD {r['mdd_pct']:6.2f} Calmar {r['calmar']:5.2f} "
                  f"IS {r['is_cagr_pct']:7.2f} OOS {r['oos_cagr_pct']:7.2f} sells {r['grid_sells']:5d} "
                  f"win {r['grid_sell_win_rate_pct']} stops {r['stop_events']:3d} worst_sell {r['worst_sell_pct']}")
        print("\n== top 8 by Calmar", tag)
        rows = sorted(allrows[tag], key=lambda r: -r["calmar"])
        for r in rows[:8]:
            print(f"{r['id']:44s} CAGR {r['cagr_pct']:7.2f} MDD {r['mdd_pct']:6.2f} Calmar {r['calmar']:5.2f} "
                  f"OOS {r['oos_cagr_pct']:7.2f} sells {r['grid_sells']:5d} win {r['grid_sell_win_rate_pct']} stops {r['stop_events']}")


if __name__ == "__main__":
    main()
