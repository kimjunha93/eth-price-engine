#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
build_panel.py — 일별 정렬 패널 + 룩어헤드 0 피처 생성

시간 규칙 (모두 UTC 일봉 기준)
  * 일봉 t = UTC 00:00 ~ 24:00.  종가 C_t 는 t+1 00:00 UTC 에 확정.
  * 전략 신호는 't일 종가 시점'(= t+1 00:00 UTC)에 계산되고, t+1일 시가에 체결된다.
  * 따라서 패널의 피처 컬럼(…_sig)은 모두 "t일 종가 시점에 알 수 있는 값"이어야 한다.

  소스별 as-of 규칙 (보수적)
  - Binance 가격 / V7 / ETH-BTC 비율 : t일 종가까지 사용 (신호→t+1 시가 체결)
  - DefiLlama 스테이블코인 스냅샷(UTC 00:00 라벨) : 라벨 ≤ t-1 인 값만 사용  (shift 1일)
  - CoinMarketCap 도미넌스 스냅샷(UTC 00:00 라벨) : 라벨 ≤ t-1 인 값만 사용  (shift 1일)
  - FRED DGS10 : 관측일 ≤ t-2 (H.15 는 같은 날 16:15 ET 발표; 2일 여유)
  - FRED DTWEXBGS : 관측일 ≤ t-7 (H.10 은 주 1회 월요일 발표, 직전 금요일 값 → 최대 4~5일 지연)
    → 보수적으로 7일 shift. (민감도: 2일 shift 도 analyze.py 에서 별도 확인)
  결측: 주말·휴일은 직전 영업일 값 forward-fill.  CMC 도미넌스 0값(5일)과 결측 2일은 NaN→ffill.
"""
import csv
import datetime as dt
import json
import os

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
RAW = os.path.join(HERE, "data", "raw")
OUT_PANEL = os.path.join(HERE, "data", "panel_daily.csv")
OUT_COV = os.path.join(HERE, "data", "coverage.json")

LAG_SC = 1       # 일
LAG_CMC = 1      # 일
LAG_US10Y = 2    # 일
LAG_DXY = 7      # 일 (H.10 주간 발표)


def rsi_wilder(c, k=14):
    c = np.asarray(c, dtype=float)
    n = len(c)
    out = np.full(n, np.nan)
    if n <= k:
        return out
    ch = np.diff(c)
    ag = np.maximum(ch[:k], 0).sum() / k
    al = np.maximum(-ch[:k], 0).sum() / k
    out[k] = 100.0 if al == 0 else 100.0 - 100.0 / (1.0 + ag / al)
    for i in range(k + 1, n):
        ag = ((k - 1) * ag + max(ch[i - 1], 0.0)) / k
        al = ((k - 1) * al + max(-ch[i - 1], 0.0)) / k
        out[i] = 100.0 if al == 0 else 100.0 - 100.0 / (1.0 + ag / al)
    return out


def load_binance(sym):
    raw = json.load(open(os.path.join(RAW, f"binance_{sym}_1d_raw.json")))
    rows = []
    for r in raw:
        d = dt.datetime.fromtimestamp(r[0] / 1000, dt.timezone.utc).date()
        rows.append((d, float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[5])))
    df = pd.DataFrame(rows, columns=["date", "o", "h", "l", "c", "v"]).set_index("date")
    df.index = pd.to_datetime(df.index)
    assert not df.index.duplicated().any()
    return df


def load_stablecoins(name):
    raw = json.load(open(os.path.join(RAW, name)))
    rows = []
    for x in raw:
        d = dt.datetime.fromtimestamp(int(x["date"]), dt.timezone.utc).date()
        usd = x.get("totalCirculatingUSD", {})
        circ = x.get("totalCirculating", {})
        rows.append((d, float(usd.get("peggedUSD", np.nan)),
                     float(sum(v for v in usd.values())),
                     float(circ.get("peggedUSD", np.nan))))
    df = pd.DataFrame(rows, columns=["date", "pegged_usd", "all_pegs_usd", "circulating_pegged_usd"])
    df = df.drop_duplicates("date").set_index("date").sort_index()
    df.index = pd.to_datetime(df.index)
    return df


def load_fred(name):
    rows = []
    with open(os.path.join(RAW, name), newline="") as f:
        rd = csv.reader(f)
        hdr = next(rd)
        for r in rd:
            if len(r) < 2:
                continue
            v = r[1].strip()
            if v in ("", ".", "NaN", "nan"):
                continue
            rows.append((dt.date.fromisoformat(r[0].strip()), float(v)))
    s = pd.Series({pd.Timestamp(d): v for d, v in rows}, name=hdr[1]).sort_index()
    return s


def load_cmc():
    raw = json.load(open(os.path.join(RAW, "cmc_global_daily.json")))
    rows = []
    for x in raw:
        d = pd.Timestamp(x["timestamp"][:10])
        q = x["quote"][0]
        rows.append((d, x.get("btcDominance"), x.get("ethDominance"),
                     q.get("totalMarketCap"), q.get("altcoinMarketCap")))
    df = pd.DataFrame(rows, columns=["date", "btc_dom", "eth_dom", "total_mcap", "alt_mcap"])
    df = df.drop_duplicates("date").set_index("date").sort_index()
    return df


def main():
    # ------------------------------------------------ calendar
    btc = load_binance("BTCUSDT")
    eth = load_binance("ETHUSDT")
    start = min(btc.index.min(), eth.index.min())
    end = min(btc.index.max(), eth.index.max())
    cal = pd.date_range(start, end, freq="D")
    assert len(cal) == len(btc) == len(eth), (len(cal), len(btc), len(eth))
    p = pd.DataFrame(index=cal)
    p.index.name = "date"
    for k in ("o", "h", "l", "c", "v"):
        p[f"btc_{k}"] = btc[k].reindex(cal)
        p[f"eth_{k}"] = eth[k].reindex(cal)
    assert p.notna().all().all()

    # ------------------------------------------------ price indicators (signal at close of t)
    for a in ("btc", "eth"):
        c = p[f"{a}_c"].values
        p[f"{a}_sma20"] = p[f"{a}_c"].rolling(20).mean()
        p[f"{a}_sma60"] = p[f"{a}_c"].rolling(60).mean()
        p[f"{a}_rsi14"] = rsi_wilder(c, 14)
        p[f"{a}_ret1"] = p[f"{a}_c"].pct_change()
        p[f"{a}_v7"] = ((p[f"{a}_c"] > p[f"{a}_sma20"]) & (p[f"{a}_rsi14"] > 50.0)).astype(float)
        p.loc[p[f"{a}_rsi14"].isna(), f"{a}_v7"] = np.nan
    p["v7_btc"] = p["btc_v7"].astype(float)
    p["v7_eth"] = p["eth_v7"].astype(float)

    # ------------------------------------------------ ETH/BTC ratio (signal at close of t)
    r = p["eth_c"] / p["btc_c"]
    p["ethbtc"] = r
    p["ethbtc_sma20"] = r.rolling(20).mean()
    p["ethbtc_sma60"] = r.rolling(60).mean()
    p["ethbtc_rsi14"] = rsi_wilder(r.values, 14)
    p["ethbtc_chg20"] = r / r.shift(20) - 1.0
    p["ethbtc_chg60"] = r / r.shift(60) - 1.0

    # ------------------------------------------------ stablecoins (as-of: label <= t-1)
    sc = load_stablecoins("sc_all.json")
    usdt = load_stablecoins("sc_usdt.json")
    usdc = load_stablecoins("sc_usdc.json")
    sc_raw = sc["pegged_usd"].reindex(pd.date_range(sc.index.min(), end, freq="D")).ffill()
    usdt_raw = usdt["pegged_usd"].reindex(pd.date_range(usdt.index.min(), end, freq="D")).ffill()
    usdc_raw = usdc["pegged_usd"].reindex(pd.date_range(usdc.index.min(), end, freq="D")).ffill()
    p["sc_total_raw"] = sc_raw.reindex(cal)
    p["sc_usdt_raw"] = usdt_raw.reindex(cal)
    p["sc_usdc_raw"] = usdc_raw.reindex(cal)

    def sc_feats(s, prefix, lags=(7, 14, 30)):
        out = {}
        for k in lags:
            out[f"{prefix}_chg{k}"] = (s / s.shift(k) - 1.0).shift(LAG_SC)
        out[f"{prefix}_gt_sma30"] = (s > s.rolling(30).mean()).astype(float).shift(LAG_SC)
        out[f"{prefix}_sma30"] = s.rolling(30).mean().shift(LAG_SC)
        out[f"{prefix}_sig"] = s.shift(LAG_SC)
        return out

    for k, v in sc_feats(sc_raw, "sc", (7, 14, 30)).items():
        p[k] = v
    for k, v in sc_feats(usdt_raw, "usdt", (7, 30)).items():
        p[k] = v
    for k, v in sc_feats(usdc_raw, "usdc", (7, 30)).items():
        p[k] = v

    # ------------------------------------------------ FRED DXY / US10Y
    dxy_obs = load_fred("fred_dxy.csv")
    us10_obs = load_fred("fred_us10y.csv")
    # 관측일(영업일) 시리즈에서 지표 계산 → 달력으로 ffill → lag shift
    def macro_feats(obs, prefix, lag, lags=(20, 60)):
        out = {}
        for k in lags:
            out[f"{prefix}_chg{k}"] = (obs / obs.shift(k) - 1.0)
            out[f"{prefix}_sma{k}"] = obs.rolling(k).mean()
        out[f"{prefix}"] = obs
        cal_s = pd.DataFrame(out).reindex(cal, method="ffill")
        return cal_s.shift(lag)

    dxy_fe = macro_feats(dxy_obs, "dxy", LAG_DXY, (20, 60))
    us10_fe = macro_feats(us10_obs, "us10y", LAG_US10Y, (20, 60))
    p = p.join(dxy_fe).join(us10_fe)

    # ------------------------------------------------ CMC dominance & total mcap (as-of <= t-1)
    cmc = load_cmc()
    cmc = cmc.reindex(pd.date_range(cmc.index.min(), end, freq="D"))
    cmc.loc[cmc["btc_dom"] <= 0, "btc_dom"] = np.nan
    cmc.loc[cmc["eth_dom"] <= 0, "eth_dom"] = np.nan
    cmc = cmc.ffill()
    cmc["btc_dom_sma20"] = cmc["btc_dom"].rolling(20).mean()
    cmc["btc_dom_sma60"] = cmc["btc_dom"].rolling(60).mean()
    cmc["btc_dom_chg20"] = cmc["btc_dom"] / cmc["btc_dom"].shift(20) - 1.0
    cmc["btc_dom_chg60"] = cmc["btc_dom"] / cmc["btc_dom"].shift(60) - 1.0
    cmc["eth_dom_chg20"] = cmc["eth_dom"] / cmc["eth_dom"].shift(20) - 1.0
    cmc_cols = ["btc_dom", "eth_dom", "total_mcap", "btc_dom_sma20", "btc_dom_sma60",
                "btc_dom_chg20", "btc_dom_chg60", "eth_dom_chg20"]
    p = p.join(cmc[cmc_cols].shift(LAG_CMC))

    # ------------------------------------------------ lookahead asserts
    # (1) stablecoin: t 시점 값은 t-1 스냅샷에서만 나와야 한다
    t = pd.Timestamp("2026-06-15")
    assert np.isclose(p.loc[t, "sc_total_raw"], sc_raw.loc[t])
    assert np.isclose(p.loc[t, "sc_sig"], sc_raw.loc[t - pd.Timedelta(days=LAG_SC)])
    assert np.isclose(p.loc[t, "sc_chg7"],
                      sc_raw.loc[t - pd.Timedelta(days=LAG_SC)] / sc_raw.loc[t - pd.Timedelta(days=LAG_SC + 7)] - 1)
    # (2) DXY: 관측일 <= t-7
    dxy_ffill_cal = dxy_obs.reindex(cal, method="ffill")
    assert np.isclose(p.loc[t, "dxy"], dxy_ffill_cal.loc[t - pd.Timedelta(days=LAG_DXY)])
    # (3) US10Y: 관측일 <= t-2
    us10_ffill_cal = us10_obs.reindex(cal, method="ffill")
    assert np.isclose(p.loc[t, "us10y"], us10_ffill_cal.loc[t - pd.Timedelta(days=LAG_US10Y)])
    # (4) CMC 도미넌스: 라벨 <= t-1
    cmc_ff = load_cmc()
    cmc_ff = cmc_ff.reindex(pd.date_range(cmc_ff.index.min(), end, freq="D")).ffill()
    assert np.isclose(p.loc[t, "btc_dom"], cmc_ff.loc[t - pd.Timedelta(days=LAG_CMC), "btc_dom"])
    # (5) 가격 지표는 t일 종가까지 (신호 → t+1 시가 체결은 analyze.py 에서 shift(1))
    btc_c = btc["c"].reindex(cal)
    assert np.isclose(p.loc[t, "btc_sma20"], btc_c.loc[:t].tail(20).mean())

    p.to_csv(OUT_PANEL, float_format="%.10g")

    # ------------------------------------------------ coverage report
    def cov(name, first_raw, last_raw, n_raw, note):
        return {"source": name, "raw_first": str(first_raw), "raw_last": str(last_raw),
                "raw_rows": int(n_raw), "note": note}

    sc_dates = [dt.datetime.fromtimestamp(int(x["date"]), dt.timezone.utc).date() for x in json.load(open(os.path.join(RAW, "sc_all.json")))]
    usdt_dates = [dt.datetime.fromtimestamp(int(x["date"]), dt.timezone.utc).date() for x in json.load(open(os.path.join(RAW, "sc_usdt.json")))]
    usdc_dates = [dt.datetime.fromtimestamp(int(x["date"]), dt.timezone.utc).date() for x in json.load(open(os.path.join(RAW, "sc_usdc.json")))]
    cmc_raw = json.load(open(os.path.join(RAW, "cmc_global_daily.json")))
    cmc_dates = [x["timestamp"][:10] for x in cmc_raw]
    all_cmc_days = pd.date_range("2018-08-01", end, freq="D").strftime("%Y-%m-%d")
    cmc_missing = sorted(set(all_cmc_days) - set(cmc_dates))
    cmc_zero = [x["timestamp"][:10] for x in cmc_raw if x["btcDominance"] in (0, None)]
    cov_info = {
        "panel": {"first": str(cal[0].date()), "last": str(cal[-1].date()), "rows": int(len(cal))},
        "binance_btc": {"first": str(btc.index.min().date()), "last": str(btc.index.max().date()), "rows": int(len(btc)), "missing_days": 0},
        "binance_eth": {"first": str(eth.index.min().date()), "last": str(eth.index.max().date()), "rows": int(len(eth)), "missing_days": 0},
        "defillama_sc_all": {"first": str(min(sc_dates)), "last": str(max(sc_dates)), "rows": len(sc_dates), "missing_days": 0},
        "defillama_usdt": {"first": str(min(usdt_dates)), "last": str(max(usdt_dates)), "rows": len(usdt_dates)},
        "defillama_usdc": {"first": str(min(usdc_dates)), "last": str(max(usdc_dates)), "rows": len(usdc_dates)},
        "fred_DTWEXBGS": {"first": str(dxy_obs.index.min().date()), "last": str(dxy_obs.index.max().date()), "obs": int(len(dxy_obs))},
        "fred_DGS10": {"first": str(us10_obs.index.min().date()), "last": str(us10_obs.index.max().date()), "obs": int(len(us10_obs))},
        "cmc_global": {"first": cmc_dates[0], "last": cmc_dates[-1], "rows": len(cmc_dates),
                       "missing_days": cmc_missing, "zero_dominance_days": cmc_zero},
        "lags_calendar_days": {"stablecoin": LAG_SC, "cmc": LAG_CMC, "us10y": LAG_US10Y, "dxy": LAG_DXY},
    }
    json.dump(cov_info, open(OUT_COV, "w"), indent=2, ensure_ascii=False)
    print(json.dumps(cov_info, indent=2, ensure_ascii=False))
    print("wrote", OUT_PANEL, p.shape)


if __name__ == "__main__":
    main()
