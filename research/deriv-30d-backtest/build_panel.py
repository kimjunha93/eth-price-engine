#!/usr/bin/env python3
"""
원본 OKX JSON -> 시간봉 패널(data/panel.csv) 구성.

시점 규칙 (룩어헤드 0):
- 1H 캔들 ts = 봉 시작 시각(UTC, ms). 종가 C_t 는 ts+1h 에 확정.
- rubik 지표(ts 버킷)도 ts+1h 시점에야 확정된 것으로 보수적으로 간주.
- 따라서 의사결정 시점 = ts_t + 1h (= 캔들 t 종가 시점). 진입가 = C_t.
- 전방 수익률: ret_4h = C_{t+4}/C_t - 1  (진입 ts+1h -> 청산 ts+5h, 정확히 4시간)
                ret_24h = C_{t+24}/C_t - 1
- 펀딩비: 의사결정 시점(ts_t + 1h)까지 '확정된' 펀딩(fundingTime <= ts_t + 1h) 중
  가장 최근 정산치를 매핑 (as-of join, 룩어헤드 금지).
- 미확정 캔들(confirm != "1")은 버린다.
"""
import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
RAW = ROOT / "data" / "raw"
SYMBOLS = ["BTC", "ETH", "XRP", "SOL", "DOGE", "ADA", "AVAX", "LINK", "TRX", "BCH"]
HOUR = 3600 * 1000


def load(sym, kind):
    return json.loads((RAW / f"{sym}_{kind}.json").read_text())


def build_symbol(sym):
    # --- candles (confirmed only) ---
    candles = load(sym, "candles")
    cdf = pd.DataFrame(
        [(int(r[0]), float(r[4]), r[8]) for r in candles],
        columns=["ts", "close", "confirm"],
    )
    cdf = cdf[cdf["confirm"] == "1"].drop(columns=["confirm"]).sort_values("ts")
    cdf = cdf[cdf["close"] > 0].reset_index(drop=True)

    # --- rubik: OI, account L/S, top-trader position L/S ---
    oi = pd.DataFrame([(int(r[0]), float(r[1]), float(r[2])) for r in load(sym, "oi")],
                      columns=["ts", "oi_usd", "vol_usd"])
    acct = pd.DataFrame([(int(r[0]), float(r[1])) for r in load(sym, "ls_acct")],
                        columns=["ts", "acct_ls"])
    whale = pd.DataFrame([(int(r[0]), float(r[1])) for r in load(sym, "top_trader")],
                         columns=["ts", "whale_ls"])

    df = cdf.merge(oi[["ts", "oi_usd", "vol_usd"]], on="ts", how="inner")
    df = df.merge(acct, on="ts", how="inner")
    df = df.merge(whale, on="ts", how="inner")
    df = df.sort_values("ts").reset_index(drop=True)

    # 시간 간격 1h 연속성 확인 (병합 후 결측 없음이어야 함)
    assert (df["ts"].diff().dropna() == HOUR).all(), f"{sym}: gap after merge"

    # --- funding: as-of join at decision time (ts + 1h) ---
    f = pd.DataFrame([(int(r["fundingTime"]), float(r["fundingRate"]), float(r["realizedRate"]))
                      for r in load(sym, "funding")],
                     columns=["fundingTime", "fundingRate", "realizedRate"]).sort_values("fundingTime")
    df["decision_ts"] = df["ts"] + HOUR
    df = pd.merge_asof(df, f, left_on="decision_ts", right_on="fundingTime",
                       direction="backward", allow_exact_matches=True)
    assert df["fundingTime"].notna().all(), f"{sym}: funding as-of missing"
    # 룩어헤드 검증: 매핑된 펀딩 시각 <= 의사결정 시각
    assert (df["fundingTime"] <= df["decision_ts"]).all()

    # --- 지표 ---
    df["acct_long_pct"] = 100.0 * df["acct_ls"] / (1.0 + df["acct_ls"])
    df["whale_long_pct"] = 100.0 * df["whale_ls"] / (1.0 + df["whale_ls"])
    df["oi_chg_24h"] = df["oi_usd"] / df["oi_usd"].shift(24) - 1.0
    df["px_chg_24h"] = df["close"] / df["close"].shift(24) - 1.0
    df["px_chg_1h"] = df["close"] / df["close"].shift(1) - 1.0
    df["ret_4h"] = df["close"].shift(-4) / df["close"] - 1.0
    df["ret_24h"] = df["close"].shift(-24) / df["close"] - 1.0
    # 룩어헤드 방향 자기검증용: 직전 4h 수익률(피처가 이미 반영했을 과거)
    df["ret_4h_past"] = df["close"] / df["close"].shift(4) - 1.0

    df["sym"] = sym
    return df


def main():
    panels = []
    for sym in SYMBOLS:
        p = build_symbol(sym)
        panels.append(p)
        print(f"{sym}: rows={len(p)}  {pd.to_datetime(p.ts.iloc[0], unit='ms', utc=True)} -> "
              f"{pd.to_datetime(p.ts.iloc[-1], unit='ms', utc=True)}")

    panel = pd.concat(panels, ignore_index=True)
    cols = ["sym", "ts", "decision_ts", "close", "oi_usd", "acct_ls", "whale_ls",
            "acct_long_pct", "whale_long_pct", "fundingTime", "fundingRate",
            "oi_chg_24h", "px_chg_24h", "px_chg_1h", "ret_4h", "ret_24h", "ret_4h_past"]
    panel = panel[cols].sort_values(["ts", "sym"]).reset_index(drop=True)

    out = ROOT / "data" / "panel.csv"
    panel.to_csv(out, index=False)
    print(f"\npanel -> {out}  shape={panel.shape}")
    print("관측 시점(ts) 범위:", pd.to_datetime(panel.ts.min(), unit='ms', utc=True),
          "->", pd.to_datetime(panel.ts.max(), unit='ms', utc=True))
    print("\n결측치:")
    print(panel.isna().sum()[lambda s: s > 0])
    feas = panel.dropna(subset=["oi_chg_24h", "px_chg_24h", "acct_long_pct", "whale_long_pct"])
    print("\n피처 유효 행(24h 룩백 확보):", len(feas),
          " ts:", pd.to_datetime(feas.ts.min(), unit='ms', utc=True), "->",
          pd.to_datetime(feas.ts.max(), unit='ms', utc=True))
    print("유효 행 중 ret_4h 존재:", feas.ret_4h.notna().sum(), " ret_24h 존재:", feas.ret_24h.notna().sum())


if __name__ == "__main__":
    main()
