#!/usr/bin/env python3
"""
주요 후보 신호의 시장 환경(FNG 공포탐욕지수 · BTC 도미넌스 추세 · BTC 200일선 · BTC 변동성)별 성과 분해.
- results/regime_split.csv 저장 + results.json 의 "regime_split" 에 기록.
"""
import json
import numpy as np
import pandas as pd
from pathlib import Path
import analyze as A

ROOT = Path(__file__).resolve().parent

CANDIDATES = {
    "kimchi": ["K01_prem_chg1_ge2", "K04_prem_chg3_ge3", "K05_prem_chg3_ge5", "K06_prem_chg7_ge5",
               "K07_prem_chg7_ge10", "K16_rv_rel_ge3", "K20_upvol_ge5", "K22_upvol_ge20", "K27_disc_m1_prem_up2"],
    "funding": ["F01_fund8h_le_m003", "F03_fund8h_le_m010", "F12_fund_ge_p003", "F14_fund_ge_p010"],
    "metrics": ["M01_flat_oi15", "M02_flat_oi25", "M04_oi25", "M08_retail_short", "M12_retail_short_whale_long",
                "M17_crash_oi_drop"],
}


def regime_label(df):
    out = pd.DataFrame(index=df.index)
    if "dom_chg7" not in df.columns:
        df = df.copy()
        df["dom_chg7"] = df.groupby("symbol", sort=False)["btc_dominance"].diff(7)
    out["fng_bucket"] = pd.cut(df["fng"], bins=[-1, 20, 40, 60, 80, 100],
                               labels=["≤20 공포", "21-40", "41-60", "61-80", "≥81 탐욕"])
    out["btc_trend"] = np.where(df["btc_above200"] >= 0.5, "BTC>200일선", "BTC<200일선")
    out["dom_trend"] = np.where(df["dom_chg7"] > 0, "도미넌스↑", "도미넌스↓")
    out["btc_vol"] = np.where(df["btc_vol_pct"] >= 0.5, "BTC 변동성 상위", "BTC 변동성 하위")
    return out


def main():
    res = json.load(open(ROOT / "results.json"))
    rows = []

    k = pd.read_csv(ROOT / "data" / "panel_kimchi.csv", parse_dates=["date"])
    k["liq"] = k["liq"].astype(bool)
    ke = k[k["liq"] & k.ret1.notna() & k.ret2.notna() & k.ret3.notna() & k.maxhigh3.notna()].copy()
    ke = A.prep_common(ke).reset_index(drop=True)

    f = pd.read_csv(ROOT / "data" / "panel_funding.csv", parse_dates=["date"])
    fe = f[(f.quote_vol >= 3e6) & f.ret1.notna() & f.ret2.notna() & f.ret3.notna() & f.maxhigh3.notna()].copy()
    fe = A.prep_common(fe).reset_index(drop=True)

    m = pd.read_csv(ROOT / "data" / "panel_metrics.csv", parse_dates=["date"])
    me = m[(m.quote_vol >= 3e6) & (m.n >= 200) & m.oi_val_last.notna() & m.ret1.notna() & m.ret2.notna()
           & m.ret3.notna() & m.maxhigh3.notna()].copy()
    me = A.prep_common(me).reset_index(drop=True)

    fam = {"kimchi": (ke, A.kimchi_variants(ke)), "funding": (fe, A.funding_variants(fe)),
           "metrics": (me, A.metrics_variants(me))}
    for family, names in CANDIDATES.items():
        df, vlist = fam[family]
        vd = {n: (mask.fillna(False).astype(bool), desc) for n, mask, desc in vlist}
        reg = regime_label(df)
        df = pd.concat([df, reg], axis=1)
        for nm in names:
            mask, desc = vd[nm]
            ev = df[mask]
            for dim in ["fng_bucket", "btc_trend", "dom_trend", "btc_vol"]:
                for lev, g in ev.groupby(dim, observed=True):
                    if len(g) == 0:
                        continue
                    rows.append({
                        "family": family, "name": nm, "desc": desc, "dim": dim, "level": str(lev),
                        "n": int(len(g)), "mean1": float(g.ret1.mean()),
                        "ev_net1": float(g.ret1.mean() - A.FEE),
                        "hit10_1": float((g.ret1 >= 0.10).mean()),
                        "hit15_3": float((g.ret3 >= 0.15).mean()),
                        "xs_excess1": float((g.ret1 - g.xs1).mean()),
                        "median1": float(g.ret1.median()),
                    })
    r = pd.DataFrame(rows)
    r.to_csv(ROOT / "results" / "regime_split.csv", index=False)
    res["regime_split"] = rows
    json.dump(res, open(ROOT / "results.json", "w"), ensure_ascii=False, indent=1, default=str)
    print(r.groupby(["family", "name", "dim"]).size().head(20))
    print("saved", len(r), "regime rows")


if __name__ == "__main__":
    main()
