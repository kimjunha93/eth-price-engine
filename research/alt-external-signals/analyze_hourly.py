#!/usr/bin/env python3
"""
1시간봉 김프 신호 백테스트 (2026-09-25 ~ 2026-12-24, 30종목).
- 시간봉 t 종가(= t+1h)에 신호 확정 → close_t 진입, close_{t+h} 청산 (h=1h, 4h, 24h)
- 편도 9bp(왕복 18bp) 차감.
- 같은 시각 횡단면 초과 / 일(day) 클러스터 부호 뒤집기.
"""
import glob
import json
import numpy as np
import pandas as pd
from pathlib import Path

ROOT = Path(__file__).resolve().parent
FEE = 0.0018
rng = np.random.default_rng(20261225)
B = 2000


def signflip(ex_by_day, B=B):
    x = np.asarray(ex_by_day, dtype=float)
    k = len(x)
    if k < 3:
        return float("nan"), float("nan"), float("nan")
    obs = x.mean()
    sd = x.std(ddof=1)
    t = obs / (sd / np.sqrt(k)) if sd > 0 else float("nan")
    signs = rng.choice([-1.0, 1.0], size=(B, k))
    p1 = float(((signs * x).mean(axis=1) >= obs).mean())
    return float(obs), float(t), p1


def main():
    fx = pd.read_csv(ROOT / "data" / "raw" / "fx_yahoo_krwusd.csv", parse_dates=["date"]).rename(columns={"close": "usdkrw"})
    fx = fx.set_index("date").reindex(pd.date_range(fx.date.min(), fx.date.max())).ffill().rename_axis("date").reset_index()
    frames = []
    for p in sorted(glob.glob(str(ROOT / "data" / "hourly" / "*.csv"))):
        sym = Path(p).stem
        d = pd.read_csv(p, parse_dates=["hour_utc"]).sort_values("hour_utc").reset_index(drop=True)
        d.insert(0, "symbol", sym)
        d["fx_date"] = d["hour_utc"].dt.date
        fx2 = fx.assign(fx_date=fx["date"].dt.date)[["fx_date", "usdkrw"]]
        d = d.merge(fx2, on="fx_date", how="left")
        d["prem_pct"] = (d["up_close"] / d["usdkrw"]) / d["bn_close"] * 100 - 100
        d["prem_chg1h"] = d["prem_pct"].diff(1)
        d["prem_chg4h"] = d["prem_pct"].diff(4)
        d["prem_chg24h"] = d["prem_pct"].diff(24)
        d["upvol_rel24"] = d["up_turnover"] / d["up_turnover"].shift(1).rolling(24, min_periods=12).median()
        for h in (1, 4, 24):
            d[f"ret{h}h"] = d["bn_close"].shift(-h) / d["bn_close"] - 1
        d["maxhigh24"] = d["bn_high"].shift(-1).rolling(24).max().shift(-23) / d["bn_close"] - 1
        # rolling(...).max() 이 미래 24봉을 포함하도록: t+1..t+24
        hh = pd.concat([d["bn_high"].shift(-k) for k in range(1, 25)], axis=1).max(axis=1)
        d["maxhigh24"] = hh / d["bn_close"] - 1
        frames.append(d)
    a = pd.concat(frames, ignore_index=True)
    # 완성된 시간봉만: 현재(2026-12-25 02:xx UTC) 기준 마지막 완성봉은 hour_utc <= 2026-12-25T00:00 → 24h 전방 확보 위해 12-24T00:00 까지
    a = a[a["hour_utc"] <= pd.Timestamp("2026-12-24 00:00:00")]
    a["liq"] = (a["up_turnover"] >= 5e7) & (a["bn_quote_vol"] >= 5e4)
    e = a[a["liq"] & a["ret24h"].notna() & a["ret4h"].notna() & a["ret1h"].notna() & a["maxhigh24"].notna()].copy()
    e["day"] = e["hour_utc"].dt.floor("D")
    e = e.sort_values(["symbol", "hour_utc"]).reset_index(drop=True)
    for h in (1, 4, 24):
        e[f"xs{h}h"] = e.groupby("hour_utc")[f"ret{h}h"].transform("mean")
    e["xshit10_24h"] = e.groupby("hour_utc")["ret24h"].transform(lambda s: (s >= 0.10).mean())
    print("hourly eligible rows:", len(e), "symbols", e.symbol.nunique(),
          "from", e.hour_utc.min(), "to", e.hour_utc.max())

    def stats(mask, name, desc):
        ev = e[mask.fillna(False).astype(bool)]
        r = {"name": name, "desc": desc, "n": int(len(ev)), "n_days": int(ev["day"].nunique())}
        if len(ev) == 0:
            return r
        for h in (1, 4, 24):
            x = ev[f"ret{h}h"]
            r[f"h{h}_mean"] = float(x.mean()); r[f"h{h}_median"] = float(x.median())
            r[f"h{h}_hit5"] = float((x >= 0.05).mean()); r[f"h{h}_hit10"] = float((x >= 0.10).mean())
            r[f"h{h}_ev_net"] = float(x.mean() - FEE); r[f"h{h}_win"] = float((x > 0).mean())
            r[f"h{h}_xs_excess"] = float((x - ev[f"xs{h}h"]).mean())
        r["touch10_24h"] = float((ev["maxhigh24"] >= 0.10).mean())
        r["touch15_24h"] = float((ev["maxhigh24"] >= 0.15).mean())
        by_day = ev.assign(ex=ev["ret4h"] - ev["xs4h"]).groupby("day")["ex"].mean().values
        obs, t, p1 = signflip(by_day)
        r["xs4h_p1"] = p1; r["xs4h_t"] = t
        by_day24 = ev.assign(ex=ev["ret24h"] - ev["xs24h"]).groupby("day")["ex"].mean().values
        obs24, t24, p24 = signflip(by_day24)
        r["xs24h_p1"] = p24; r["xs24h_t"] = t24
        med = ev["hour_utc"].median()
        r["h4_mean_first"] = float(ev[ev.hour_utc <= med]["ret4h"].mean())
        r["h4_mean_second"] = float(ev[ev.hour_utc > med]["ret4h"].mean())
        r["h24_hit10_first"] = float((ev[ev.hour_utc <= med]["ret24h"] >= 0.10).mean())
        r["h24_hit10_second"] = float((ev[ev.hour_utc > med]["ret24h"] >= 0.10).mean())
        return r

    base = stats(pd.Series(True, index=e.index), "BASE", "기준선(전체 코인-시간)")
    variants = [
        ("H01_prem_chg1h_ge1", e.prem_chg1h >= 1, "1시간 김프 +1%p↑"),
        ("H02_prem_chg1h_ge2", e.prem_chg1h >= 2, "1시간 김프 +2%p↑"),
        ("H03_prem_chg1h_ge3", e.prem_chg1h >= 3, "1시간 김프 +3%p↑"),
        ("H04_prem_chg4h_ge2", e.prem_chg4h >= 2, "4시간 김프 +2%p↑"),
        ("H05_prem_chg4h_ge3", e.prem_chg4h >= 3, "4시간 김프 +3%p↑"),
        ("H06_prem_chg4h_ge5", e.prem_chg4h >= 5, "4시간 김프 +5%p↑"),
        ("H07_prem_chg24h_ge3", e.prem_chg24h >= 3, "24시간 김프 +3%p↑"),
        ("H08_prem_chg24h_ge5", e.prem_chg24h >= 5, "24시간 김프 +5%p↑"),
        ("H09_prem_ge5", e.prem_pct >= 5, "김프 +5% 이상"),
        ("H10_prem_le_m1", e.prem_pct <= -1, "역김프 -1% 이하"),
        ("H11_prem_le_m2", e.prem_pct <= -2, "역김프 -2% 이하"),
        ("H12_upvol_rel24_ge5", e.upvol_rel24 >= 5, "업비트 시간 거래대금 5배↑"),
        ("H13_upvol_rel24_ge10", e.upvol_rel24 >= 10, "업비트 시간 거래대금 10배↑"),
        ("H14_upvol_rel24_ge20", e.upvol_rel24 >= 20, "업비트 시간 거래대금 20배↑"),
        ("H15_prem_up2_upvol5", (e.prem_chg1h >= 2) & (e.upvol_rel24 >= 5), "1시간 김프 +2%p & 거래대금 5배↑"),
        ("H16_prem_drop2", e.prem_chg1h <= -2, "(대조) 1시간 김프 -2%p↓"),
        ("H17_disc_prem_up2", (e.prem_pct < 0) & (e.prem_chg1h >= 2), "역김프에서 1시간 +2%p↑"),
    ]
    out = [base]
    for nm, mask, desc in variants:
        out.append(stats(mask, nm, desc))
    res = {"meta": {"window": [str(e.hour_utc.min()), str(e.hour_utc.max())], "rows": int(len(e)),
                    "symbols": int(e.symbol.nunique()), "fee_roundtrip": FEE, "liq_filter":
                    "up_turnover>=5e7 KRW/h & bn_quote_vol>=5e4 USDT/h"},
           "baseline": base, "variants": out}
    json.dump(res, open(ROOT / "results" / "hourly_results.json", "w"), ensure_ascii=False, indent=1)
    t = pd.DataFrame(out[1:])
    t.to_csv(ROOT / "results" / "hourly_table.csv", index=False)
    pd.set_option("display.width", 300)
    print("\nBASELINE:", {k: round(v, 4) if isinstance(v, float) else v for k, v in base.items() if k in
                           ["n", "h1_mean", "h4_mean", "h4_hit5", "h4_hit10", "h24_mean", "h24_hit5", "h24_hit10", "touch10_24h"]})
    cols = ["name", "n", "n_days", "h4_mean", "h4_hit5", "h4_hit10", "h24_mean", "h24_hit5", "h24_hit10", "touch10_24h",
            "h4_xs_excess", "xs4h_p1", "h24_xs_excess", "xs24h_p1"]
    print(t[cols].round(4).to_string())


if __name__ == "__main__":
    main()
