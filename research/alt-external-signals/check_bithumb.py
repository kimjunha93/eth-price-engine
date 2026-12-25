#!/usr/bin/env python3
"""
빗썸 공개 API(최근 200봉 한도, 페이지네이션 없음) 최근 200일 일봉 ↔ 업비트 일봉 교차검증.
빗썸 24h 캔들 경계는 KST 00:00(=15:00 UTC), 업비트 일봉은 UTC 00:00(=09:00 KST) 로 9시간 어긋남.
→ 같은 'KST 날짜' 라벨(빗썸 ts+9h) 기준으로 김프 레벨을 비교한다.
"""
import json
import time
import urllib.request
import numpy as np
import pandas as pd
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RAW = ROOT / "data" / "raw"


def get(url):
    r = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    return json.loads(urllib.request.urlopen(r, timeout=40).read())


def main():
    k = pd.read_csv(ROOT / "data" / "panel_kimchi.csv", parse_dates=["date"])
    top = (k[k.date >= "2026-01-01"].groupby("symbol")["quote_vol"].median()
           .sort_values(ascending=False).head(30).index.tolist())
    fx = pd.read_csv(RAW / "fx_yahoo_krwusd.csv", parse_dates=["date"]).rename(columns={"close": "usdkrw"})
    fx = fx.set_index("date").reindex(pd.date_range(fx.date.min(), fx.date.max())).ffill().rename_axis("date").reset_index()
    out = []
    for sym in top:
        try:
            d = get(f"https://api.bithumb.com/public/candlestick/{sym}_KRW/24h")
        except Exception as e:
            print("err", sym, e); continue
        if d.get("status") != "0000":
            continue
        b = pd.DataFrame(d["data"], columns=["ts", "open", "close", "high", "low", "vol"])
        b["ts"] = b["ts"].astype("int64")
        b["close"] = pd.to_numeric(b["close"])
        b["date"] = (pd.to_datetime(b["ts"], unit="ms", utc=True) + pd.Timedelta(hours=9)).dt.tz_convert(None).dt.normalize()
        b = b[["date", "close"]].rename(columns={"close": "bithumb_krw"}).drop_duplicates("date")
        m = k[(k.symbol == sym) & (k.date >= b.date.min())][["date", "close_b", "prem_pct", "close_u", "usdkrw"]]
        m = m.merge(b, on="date", how="inner").merge(fx, on="date", how="left", suffixes=("", "_fx"))
        if len(m) < 30:
            continue
        m["prem_bithumb"] = (m["bithumb_krw"] / m["usdkrw_fx"]) / m["close_b"] * 100 - 100
        m["prem_upbit"] = (m["close_u"] / m["usdkrw_fx"]) / m["close_b"] * 100 - 100
        out.append(m.assign(symbol=sym))
        time.sleep(0.15)
    if not out:
        print("no bithumb data"); return
    a = pd.concat(out)
    diff = (a.prem_bithumb - a.prem_upbit).abs()
    corr = a[["prem_bithumb", "prem_upbit"]].corr().iloc[0, 1]
    res = {"coins": int(a.symbol.nunique()), "obs": int(len(a)),
           "date_min": str(a.date.min().date()), "date_max": str(a.date.max().date()),
           "pearson_corr_premium": float(corr),
           "median_abs_diff_pp": float(diff.median()), "mean_abs_diff_pp": float(diff.mean()),
           "p95_abs_diff_pp": float(diff.quantile(0.95)),
           "mean_prem_bithumb": float(a.prem_bithumb.mean()), "mean_prem_upbit": float(a.prem_upbit.mean())}
    json.dump(res, open(ROOT / "data" / "bithumb_crosscheck.json", "w"), ensure_ascii=False, indent=1)
    print(json.dumps(res, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
