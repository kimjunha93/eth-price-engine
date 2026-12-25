"""Step 1: full-history 24-close-hour scorecard for all symbols -> results/scorecard.json"""
import json
from pathlib import Path

import numpy as np
import pandas as pd

import core

OUT = Path(__file__).resolve().parent / "results"
OUT.mkdir(exist_ok=True)

res = {}
for sym in core.SYMBOLS:
    h = core.load_hourly(sym)
    days = core.common_days(h, range(24))
    print(sym, "common days", len(days), days[0].date(), "->", days[-1].date(), flush=True)
    out = core.build_all(sym, range(24), days)
    res[sym] = {
        "days": [str(d.date()) for d in days],
        "first_day": str(days[0].date()),
        "last_day": str(days[-1].date()),
        "hours": {str(H): out[H]["metrics"] for H in range(24)},
    }
    # also save daily equity returns per hour for later statistical tests
    arr = {}
    for H in range(24):
        start = out[H]["run"]["start"]
        arr[H] = out[H]["run"]["curve"][start:]
    pd.DataFrame({f"h{H:02d}": arr[H] for H in range(24)}, index=days[start:]).to_csv(OUT / f"curves_{sym}.csv")
    with open(OUT / f"trades_{sym}.json", "w") as fh:
        json.dump({str(H): out[H]["run"]["trades"] for H in range(24)}, fh)

with open(OUT / "scorecard.json", "w") as fh:
    json.dump(res, fh, indent=1)

cols = ["cagr_pct", "mdd_pct", "calmar", "sharpe", "trades", "win_rate_pct", "avg_hold_days",
        "quick_stop_share_pct", "quick_stop_avg_loss_pct", "exposure_pct"]
for sym in core.PRIMARY:
    df = pd.DataFrame(res[sym]["hours"]).T[cols]
    df.index = [f"{int(i):02d}시" for i in df.index]
    df["rank_cagr"] = df["cagr_pct"].rank(ascending=False).astype(int)
    print(f"\n=== {sym} {res[sym]['first_day']} ~ {res[sym]['last_day']} ===")
    print(df.sort_values("cagr_pct", ascending=False).to_string())
