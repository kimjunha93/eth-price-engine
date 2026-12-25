#!/usr/bin/env python3
"""
일별 패널 3종 생성 (look-ahead 0 규칙):

  data/panel_kimchi.csv   : 업비트 KRW × 바이낸스 USDT 일봉 + 김프/거래대금 피처 + 전방 수익률
  data/panel_funding.csv  : 바이낸스 USDT-M 펀딩비(일 합계) + 전방 수익률
  data/panel_metrics.csv  : 바이낸스 USDT-M OI·상위트레이더 L/S·계좌 L/S·테이커 비율 + 전방 수익률

규칙
 - 일봉 t = UTC 00:00~24:00 (업비트 일봉도 UTC 00:00 경계; KST 09:00 개장 기준과 동일)
 - 신호는 t일 종가(= t+1 00:00 UTC)에 확정 → 진입 close_t, 청산 close_{t+h}
 - ret_h = close_{t+h} / close_t − 1
 - 2026-12-25(진행 중 봉)는 잘라낸다: AS_OF = 2026-12-24
 - 환율: Yahoo KRW=X 일별 종가(주말·휴일은 직전 값 ffill)
"""
import json
import numpy as np
import pandas as pd
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RAW = ROOT / "data" / "raw"
AS_OF = "2026-12-24"
H = [1, 2, 3]


def load_fx():
    fx = pd.read_csv(RAW / "fx_yahoo_krwusd.csv", parse_dates=["date"]).drop_duplicates("date").sort_values("date")
    idx = pd.date_range(fx.date.min(), fx.date.max())
    fx = fx.set_index("date").reindex(idx).ffill().rename_axis("date").reset_index()
    fx.columns = ["date", "usdkrw"]
    u = pd.read_csv(RAW / "upbit_krw_usdt.csv", parse_dates=["date"]).rename(columns={"close": "usdtkrw"})
    fx = fx.merge(u, on="date", how="left")
    return fx


def load_macro():
    fng = pd.read_csv(RAW / "fng.csv", parse_dates=["date"])[["date", "value"]].rename(columns={"value": "fng"})
    dom = pd.read_csv(RAW / "cmc_dominance.csv", parse_dates=["date"])[["date", "btc_dominance"]]
    return fng, dom


def add_binance_btc_regime(btc: pd.DataFrame):
    """BTC 환경: 20일 실현변동성(연율), 200일선 대비, 도미넌스 변화"""
    b = btc.sort_values("date").copy()
    b["btc_ret"] = b["close"].pct_change()
    b["btc_vol20"] = b["btc_ret"].rolling(20, min_periods=15).std() * np.sqrt(365)
    b["btc_sma200"] = b["close"].rolling(200, min_periods=120).mean()
    b["btc_above200"] = (b["close"] > b["btc_sma200"]).astype(float)
    b["btc_vol_pct"] = b["btc_vol20"].rolling(365, min_periods=120).rank(pct=True)
    return b[["date", "btc_vol20", "btc_above200", "btc_vol_pct"]]


def forward_cols(df: pd.DataFrame, close_col="close", high_col="high", prefix="ret", mh="maxhigh3"):
    """close_t 기준 전방 수익률 h=1..3 + 3일 내 최고가 터치 수익률"""
    out = {}
    for h in H:
        out[f"{prefix}{h}"] = df[close_col].shift(-h) / df[close_col] - 1
    hh = pd.concat([df[high_col].shift(-h) for h in H], axis=1).max(axis=1)
    out[mh] = hh / df[close_col] - 1
    return pd.DataFrame(out, index=df.index)


# -------------------------------------------------------------------- kimchi panel
def build_kimchi(univ, fx, fng, dom, btc_regime):
    frames = []
    dropped = 0
    for i, sym in enumerate(univ):
        up = pd.read_csv(RAW / "upbit_daily" / f"{sym}.csv", parse_dates=["date"])
        bi = pd.read_csv(RAW / "binance_daily" / f"{sym}.csv", parse_dates=["date"])
        up = up[up.date <= AS_OF].drop_duplicates("date")
        bi = bi[bi.date <= AS_OF].drop_duplicates("date")
        m = up.merge(bi, on="date", suffixes=("_u", "_b")).sort_values("date").reset_index(drop=True)
        if len(m) < 30:
            dropped += 1
            continue
        m.insert(0, "symbol", sym)
        m = m.merge(fx, on="date", how="left")
        # 환율 결측(초기)은 bfill 불가 → 그 행 제거
        m = m.dropna(subset=["usdkrw"]).reset_index(drop=True)
        m["prem"] = (m["close_u"] / m["usdkrw"]) / m["close_b"] - 1
        m["prem_pct"] = m["prem"] * 100
        m["chg1"] = m["close_b"].pct_change()
        m["chg3"] = m["close_b"].pct_change(3)
        m["chg7"] = m["close_b"].pct_change(7)
        # 김프 변화
        for k in (1, 2, 3, 7):
            m[f"prem_chg{k}"] = (m["prem"] - m["prem"].shift(k)) * 100  # %p
        # 거래대금
        m["kr_vol_usd"] = m["krw_turnover"] / m["usdkrw"]
        m["rv"] = m["kr_vol_usd"] / m["quote_vol"].replace(0, np.nan)
        # 자기 이력 대비 (직전 20일 중앙값, shift1)
        for col, nm in (("rv", "rv_rel20"), ("krw_turnover", "upvol_rel20"), ("quote_vol", "bnvol_rel20")):
            base = m[col].shift(1).rolling(20, min_periods=10).median()
            m[nm] = m[col] / base.replace(0, np.nan)
        # 김프 자기 이력 분위
        prev = m["prem"].shift(1)
        m["prem_q95_prev"] = prev.rolling(252, min_periods=60).quantile(0.95) * 100
        m["prem_q05_prev"] = prev.rolling(252, min_periods=60).quantile(0.05) * 100
        m["prem_mean20_prev"] = prev.rolling(20, min_periods=10).mean() * 100
        # 전방 수익률 (바이낸스 USDT close / 업비트 KRW close)
        fw = forward_cols(m, "close_b", "high_b", prefix="ret", mh="maxhigh3")
        fw_u = forward_cols(m, "close_u", "high_u", prefix="uret", mh="umaxhigh3")
        m = pd.concat([m, fw, fw_u], axis=1)
        frames.append(m)
        if (i + 1) % 25 == 0:
            print("kimchi", i + 1, sym, len(m), flush=True)
    p = pd.concat(frames, ignore_index=True)
    # 같은 날 종목 간 상대 지표: 거래대금 쏠림(rv XS 분위), 20일 거래대금 폭증 XS 분위
    p["rv_xs_pct"] = p.groupby("date")["rv"].rank(pct=True)
    p["upvol_rel20_xs_pct"] = p.groupby("date")["upvol_rel20"].rank(pct=True)
    # 시장 환경 (같은 날짜)
    p = p.merge(fng, on="date", how="left").merge(dom, on="date", how="left").merge(btc_regime, on="date", how="left")
    p["dom_chg1"] = p.groupby("symbol", sort=False)["btc_dominance"].diff()
    p["dom_chg7"] = p.groupby("symbol", sort=False)["btc_dominance"].diff(7)
    # 유동성 필터용
    p["liq"] = (p["quote_vol"] >= 3e6) & (p["krw_turnover"] >= 3e8)  # 바이낸스 $3M, 업비트 3억
    return p


# -------------------------------------------------------------------- funding panel
def load_funding_daily(sym_futures, sym):
    p = RAW / "funding" / f"{sym_futures}.csv"
    if not p.exists():
        return None
    f = pd.read_csv(p)
    f["ts"] = f["calc_time"]
    f["date"] = pd.to_datetime(f["ts"] // 86400000, unit="D")
    f["day_pct"] = 100 * f["rate"] * f["interval_h"] / 8.0  # 하루 정산(8h×3 기준) 합계 %
    g = f.groupby("date").agg(fund_day_pct=("day_pct", "sum"), n_settle=("rate", "size")).reset_index()
    # OKX 최근 보충 (2026-12-01~)
    ok = RAW / "funding_okx_recent" / f"{sym}.csv"
    if ok.exists():
        o = pd.read_csv(ok)
        o["date"] = pd.to_datetime(o["fundingTime"] // 86400000, unit="D")
        o["day_pct"] = 100 * o["fundingRate"]  # 8h 가정 → 하루 합 = 3회 합
        og = o.groupby("date").agg(fund_day_pct=("day_pct", "sum"), n_settle=("fundingRate", "size")).reset_index()
        og = og[og.date >= pd.Timestamp("2026-12-01")]
        g = pd.concat([g[g.date < pd.Timestamp("2026-12-01")], og], ignore_index=True)
    g["fund_8h"] = g["fund_day_pct"] / 3.0  # 8h 등가 (하루 합/3, 8h 정산 코인 기준 평균 1회 rate)
    return g


def build_funding(univ_fut, fng, dom, btc_regime):
    frames = []
    for i, (sym, fs) in enumerate(univ_fut):
        g = load_funding_daily(fs, sym)
        if g is None:
            continue
        bi = pd.read_csv(RAW / "binance_daily" / f"{sym}.csv", parse_dates=["date"])
        bi = bi[bi.date <= AS_OF].drop_duplicates("date").sort_values("date")
        if len(bi) < 30:
            continue
        start, end = g.date.min(), bi.date.max()
        idx = pd.date_range(start, end)
        d = pd.DataFrame({"date": idx}).merge(g, on="date", how="left").merge(
            bi[["date", "open", "high", "low", "close", "quote_vol"]], on="date", how="left")
        d.insert(0, "symbol", sym)
        d = d.merge(fng, on="date", how="left").merge(dom, on="date", how="left").merge(btc_regime, on="date", how="left")
        # 펀딩 피처
        d["fund_3d"] = d["fund_8h"].shift(1).rolling(3, min_periods=2).mean()
        d["fund_7d"] = d["fund_8h"].shift(1).rolling(7, min_periods=4).mean()
        d["fund_q05_90"] = d["fund_8h"].shift(1).rolling(90, min_periods=30).quantile(0.05)
        d["fund_q95_90"] = d["fund_8h"].shift(1).rolling(90, min_periods=30).quantile(0.95)
        neg = (d["fund_8h"] < 0).astype(int)
        # 연속 음수 일수 (t 포함)
        streak = np.zeros(len(d), dtype=int)
        for j in range(len(d)):
            if neg.iloc[j] == 1:
                streak[j] = (streak[j - 1] + 1) if j > 0 else 1
        d["neg_streak"] = streak
        d["chg1"] = d["close"].pct_change()
        d["chg3"] = d["close"].pct_change(3)
        d["chg7"] = d["close"].pct_change(7)
        fw = forward_cols(d, "close", "high", prefix="ret")
        d = pd.concat([d, fw], axis=1)
        frames.append(d)
        if (i + 1) % 25 == 0:
            print("funding", i + 1, sym, len(d), flush=True)
    p = pd.concat(frames, ignore_index=True)
    p["dom_chg1"] = p.groupby("symbol", sort=False)["btc_dominance"].diff()
    return p


# -------------------------------------------------------------------- metrics panel
def build_metrics(fng, dom, btc_regime):
    univ = pd.read_csv(RAW / "metrics_universe.csv")
    frames = []
    for i, r in univ.iterrows():
        sym = r["symbol"]
        m = pd.read_csv(RAW / "metrics_daily" / f"{sym}.csv", parse_dates=["date"]).sort_values("date")
        m = m[m.date <= "2026-12-23"]
        bi = pd.read_csv(RAW / "binance_daily" / f"{sym}.csv", parse_dates=["date"])
        bi = bi[bi.date <= AS_OF].drop_duplicates("date")[["date", "open", "high", "low", "close", "quote_vol"]]
        d = bi.merge(m, on="date", how="left").sort_values("date").reset_index(drop=True)
        d.insert(0, "symbol", sym)
        # 0 값(수집 결측)은 NaN 로 → pct_change inf 방지
        d.loc[d["oi_val_last"] <= 0, ["oi_val_last", "oi_val_first", "oi_val_max", "oi_val_min", "oi_coin_last"]] = np.nan
        d["oi_chg1"] = d["oi_val_last"].pct_change()
        d["oi_chg3"] = d["oi_val_last"].pct_change(3)
        d["oi_chg7"] = d["oi_val_last"].pct_change(7)
        d = d.replace([np.inf, -np.inf], np.nan)
        d["chg1"] = d["close"].pct_change()
        d["chg3"] = d["close"].pct_change(3)
        d["chg7"] = d["close"].pct_change(7)
        # L/S 비율 자기 이력 분위 (오늘 값이 직전 30일 창에서 차지하는 분위; 미래 정보 없음)
        for c in ["count_ls_last", "top_sum_ls_last", "top_count_ls_last", "taker_ratio_last"]:
            d[c + "_pct30"] = d[c].rolling(30, min_periods=15).rank(pct=True)
        d["oi_pct30"] = d["oi_chg1"].rolling(30, min_periods=15).rank(pct=True)
        d = d.merge(fng, on="date", how="left").merge(dom, on="date", how="left").merge(btc_regime, on="date", how="left")
        fw = forward_cols(d, "close", "high", prefix="ret")
        d = pd.concat([d, fw], axis=1)
        frames.append(d)
        print("metrics", i + 1, sym, len(d), flush=True)
    return pd.concat(frames, ignore_index=True)


def main():
    univ_df = pd.read_csv(RAW / "universe_common.csv")
    univ = [s for s in univ_df["symbol"].tolist()]
    fx = load_fx()
    fng, dom = load_macro()
    btc = pd.read_csv(RAW / "binance_daily" / "BTC.csv", parse_dates=["date"])
    btc = btc[btc.date <= AS_OF]
    btc_regime = add_binance_btc_regime(btc)

    k = build_kimchi(univ, fx, fng, dom, btc_regime)
    k.to_csv(ROOT / "data" / "panel_kimchi.csv", index=False)
    print("kimchi panel", k.shape, "symbols", k.symbol.nunique(),
          "dates", k.date.min().date(), k.date.max().date())

    uf = [(r["symbol"], r["futures_symbol"]) for _, r in univ_df.iterrows() if isinstance(r["futures_symbol"], str) and r["futures_symbol"]]
    f = build_funding(uf, fng, dom, btc_regime)
    f.to_csv(ROOT / "data" / "panel_funding.csv", index=False)
    print("funding panel", f.shape, "symbols", f.symbol.nunique(),
          "dates", f.date.min().date(), f.date.max().date())

    m = build_metrics(fng, dom, btc_regime)
    m.to_csv(ROOT / "data" / "panel_metrics.csv", index=False)
    print("metrics panel", m.shape, "symbols", m.symbol.nunique(),
          "dates", m.date.min().date(), m.date.max().date())

    # 커버리지
    cov = {
        "as_of": AS_OF,
        "kimchi": {"rows": int(len(k)), "symbols": int(k.symbol.nunique()),
                   "date_min": str(k.date.min().date()), "date_max": str(k.date.max().date()),
                   "events_ret1_nonnull": int(k["ret1"].notna().sum())},
        "funding": {"rows": int(len(f)), "symbols": int(f.symbol.nunique()),
                    "date_min": str(f.date.min().date()), "date_max": str(f.date.max().date()),
                    "settlements": int(pd.concat([
                        pd.read_csv(p) for p in sorted((RAW / "funding").glob("*.csv"))
                    ]).shape[0])},
        "metrics": {"rows": int(len(m)), "symbols": int(m.symbol.nunique()),
                    "date_min": str(m.date.min().date()), "date_max": str(m.date.max().date())},
    }
    json.dump(cov, open(ROOT / "data" / "coverage.json", "w"), ensure_ascii=False, indent=1)
    print(json.dumps(cov, indent=1))


if __name__ == "__main__":
    main()
