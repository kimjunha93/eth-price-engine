#!/usr/bin/env python3
"""
외부 수급 신호 전방향 백테스트 (일봉, T close 진입 → T+1/2/3 close 청산).

- 편도 9bp → 왕복 18bp (0.0018) 차감 EV.
- 적중: 종가 기준 T+h 시점 수익률 ≥ +10% / +15%, 그리고 3일 내 최고가 터치(참고).
- 기준선: 같은 가족(family)·같은 유동성 필터의 전체 코인-일.
- 유의성 ① 무작위 코인-일 대비 permutation p (B=1000)
        ② 같은 날 횡단면 대비 초과수익(xs excess) 날짜 클러스터 부호 뒤집기 검정 p (B=2000)
- 전반기/후반기: 이벤트 날짜 중앙값 분할.
- 다중검정: 변형 수 × 지표 수 기준 Bonferroni, BH-FDR.
"""
import json
import numpy as np
import pandas as pd
from pathlib import Path

ROOT = Path(__file__).resolve().parent
FEE = 0.0018
SEED = 20261225
B_PERM = 1000
B_SIGN = 2000
rng = np.random.default_rng(SEED)


# ------------------------------------------------------------------ helpers
def hit(x, thr):
    return (x >= thr).astype(float)


def payoff(net):
    w = net[net > 0]
    l = net[net <= 0]
    if len(w) == 0 or len(l) == 0:
        return float("nan")
    return float(w.mean() / abs(l.mean()))


def dist_stats(ret: pd.Series):
    r = ret.dropna()
    n = len(r)
    if n == 0:
        return dict(n=0)
    net = r - FEE
    return dict(
        n=int(n), mean=float(r.mean()), median=float(r.median()),
        win=float((r > 0).mean()), win_net=float((r > FEE).mean()),
        hit10=float((r >= 0.10).mean()), hit15=float((r >= 0.15).mean()),
        payoff=payoff(net), ev_net=float(net.mean()),
        q25=float(r.quantile(0.25)), q75=float(r.quantile(0.75)),
    )


def date_clustered_signflip(excess_by_date: np.ndarray, B=B_SIGN):
    """날짜별 평균 초과수익의 부호 뒤집기 검정 (양측·단측)"""
    k = len(excess_by_date)
    if k < 3:
        return dict(k=k, t=float("nan"), p_two=float("nan"), p_one=float("nan"))
    obs = excess_by_date.mean()
    sd = excess_by_date.std(ddof=1)
    t = obs / (sd / np.sqrt(k)) if sd > 0 else float("nan")
    signs = rng.choice([-1.0, 1.0], size=(B, k))
    perm = (signs * excess_by_date).mean(axis=1)
    p_one = float((perm >= obs).mean())
    p_two = float((np.abs(perm) >= abs(obs)).mean())
    return dict(k=int(k), mean_excess=float(obs), t=float(t), p_one=p_one, p_two=p_two)


def eval_variant(df, mask, name, family, base, meta=None):
    ev = df[mask]
    out = {"name": name, "family": family}
    if meta:
        out.update(meta)
    out["n"] = int(len(ev))
    if len(ev) == 0:
        return out
    out["n_dates"] = int(ev["date"].nunique())
    out["n_coins"] = int(ev["symbol"].nunique())
    for h in (1, 2, 3):
        st = dist_stats(ev[f"ret{h}"])
        for k, v in st.items():
            out[f"h{h}_{k}"] = v
    out["touch10_3"] = float((ev["maxhigh3"] >= 0.10).mean())
    out["touch15_3"] = float((ev["maxhigh3"] >= 0.15).mean())
    out["down10_1"] = float((ev["ret1"] <= -0.10).mean())
    out["down15_3"] = float((ev["ret3"] <= -0.15).mean())
    # 기준선 대비
    for h in (1, 2, 3):
        out[f"h{h}_mean_excess_vs_base"] = out[f"h{h}_mean"] - base[f"h{h}"]["mean"]
    # 같은 날 횡단면 초과
    for h in (1, 2, 3):
        ex = ev[f"ret{h}"] - ev[f"xs{h}"]
        out[f"h{h}_xs_excess"] = float(ex.mean())
        out[f"h{h}_xs_excess_med"] = float(ex.median())
    # 날짜 클러스터 부호 뒤집기: ret1 초과, hit15_3 초과
    d1 = ev.assign(ex=ev["ret1"] - ev["xs1"]).groupby("date")["ex"].mean().values
    sf1 = date_clustered_signflip(d1)
    out["xs_t1"] = sf1["t"]; out["xs_p1_two"] = sf1["p_two"]; out["xs_p1_one"] = sf1["p_one"]
    out["xs_dates"] = sf1["k"]
    ex15 = ev.assign(ex=hit(ev["ret3"], 0.15) - ev["xshit15_3"]).groupby("date")["ex"].mean().values
    sf2 = date_clustered_signflip(ex15)
    out["xs_hit15_3_excess"] = float((hit(ev["ret3"], 0.15) - ev["xshit15_3"]).mean())
    out["xs_hit15_3_t"] = sf2["t"]; out["xs_hit15_3_p_two"] = sf2["p_two"]; out["xs_hit15_3_p_one"] = sf2["p_one"]

    # 무작위 코인-일 permutation (기준선 풀에서 n개 무작위 추출)
    n = len(ev)
    r1 = df["ret1"].dropna().values
    r3 = df["ret3"].dropna().values
    if len(r1) > n:
        if n * B_PERM <= 5e7:
            idx = rng.integers(0, len(r1), size=(B_PERM, n))
            perm_mean1 = r1[idx].mean(axis=1)
            idx3 = rng.integers(0, len(r3), size=(B_PERM, n))
            perm_h15_3 = (r3[idx3] >= 0.15).mean(axis=1)
        else:
            perm_mean1 = np.array([r1[rng.integers(0, len(r1), size=n)].mean() for _ in range(B_PERM)])
            perm_h15_3 = np.array([(r3[rng.integers(0, len(r3), size=n)] >= 0.15).mean() for _ in range(B_PERM)])
        out["p_rand_mean1"] = float((perm_mean1 >= out["h1_mean"]).mean())
        out["p_rand_hit15_3"] = float((perm_h15_3 >= out["h3_hit15"]).mean())
    # 전반기/후반기
    med_date = ev["date"].median()
    e1 = ev[ev["date"] <= med_date]; e2 = ev[ev["date"] > med_date]
    out["split_date"] = str(med_date.date())
    out["h1_mean_first"] = float(e1["ret1"].mean()); out["h1_mean_second"] = float(e2["ret1"].mean())
    out["h3_hit15_first"] = float((e1["ret3"] >= 0.15).mean()); out["h3_hit15_second"] = float((e2["ret3"] >= 0.15).mean())
    out["h1_ev_net_first"] = float(e1["ret1"].mean() - FEE); out["h1_ev_net_second"] = float(e2["ret1"].mean() - FEE)
    out["consistent_mean1"] = bool(out["h1_mean_first"] > 0 and out["h1_mean_second"] > 0)
    return out


# ------------------------------------------------------------------ families
def prep_common(df):
    df = df.copy()
    df["xs1"] = df.groupby("date")["ret1"].transform("mean")
    df["xs2"] = df.groupby("date")["ret2"].transform("mean")
    df["xs3"] = df.groupby("date")["ret3"].transform("mean")
    df["xshit15_3"] = df.groupby("date")["ret3"].transform(lambda s: (s >= 0.15).mean())
    return df


def baseline_stats(df):
    b = {"rows": int(len(df)), "dates": int(df.date.nunique()), "symbols": int(df.symbol.nunique()),
         "date_min": str(df.date.min().date()), "date_max": str(df.date.max().date())}
    for h in (1, 2, 3):
        b[f"h{h}"] = dist_stats(df[f"ret{h}"])
    b["touch10_3"] = float((df["maxhigh3"] >= 0.10).mean())
    b["touch15_3"] = float((df["maxhigh3"] >= 0.15).mean())
    b["down10_1"] = float((df["ret1"] <= -0.10).mean())
    b["down15_3"] = float((df["ret3"] <= -0.15).mean())
    return b


def kimchi_variants(q):
    c = []
    a = c.append
    a(("K01_prem_chg1_ge2", q.prem_chg1 >= 2, "김프 1일 +2%p↑"))
    a(("K02_prem_chg1_ge3", q.prem_chg1 >= 3, "김프 1일 +3%p↑"))
    a(("K03_prem_chg1_ge5", q.prem_chg1 >= 5, "김프 1일 +5%p↑"))
    a(("K04_prem_chg3_ge3", q.prem_chg3 >= 3, "김프 3일 +3%p↑"))
    a(("K05_prem_chg3_ge5", q.prem_chg3 >= 5, "김프 3일 +5%p↑"))
    a(("K06_prem_chg7_ge5", q.prem_chg7 >= 5, "김프 7일 +5%p↑"))
    a(("K07_prem_chg7_ge10", q.prem_chg7 >= 10, "김프 7일 +10%p↑"))
    a(("K08_prem_ge3", q.prem_pct >= 3, "김프 +3% 이상"))
    a(("K09_prem_ge5", q.prem_pct >= 5, "김프 +5% 이상"))
    a(("K10_prem_ge10", q.prem_pct >= 10, "김프 +10% 이상"))
    a(("K11_prem_le_m1", q.prem_pct <= -1, "역김프 -1% 이하"))
    a(("K12_prem_le_m2", q.prem_pct <= -2, "역김프 -2% 이하"))
    a(("K13_prem_le_m3", q.prem_pct <= -3, "역김프 -3% 이하"))
    a(("K14_prem_ge_q95", q.prem_pct >= q.prem_q95_prev, "김프 자기 1년 95분위 돌파"))
    a(("K15_prem_le_q05", q.prem_pct <= q.prem_q05_prev, "김프 자기 1년 5분위 이탈"))
    a(("K16_rv_rel_ge3", q.rv_rel20 >= 3, "국내/해외 거래대금비 3배↑"))
    a(("K17_rv_rel_ge5", q.rv_rel20 >= 5, "국내/해외 거래대금비 5배↑"))
    a(("K18_rv_rel_ge10", q.rv_rel20 >= 10, "국내/해외 거래대금비 10배↑"))
    a(("K19_upvol_ge3", q.upvol_rel20 >= 3, "업비트 거래대금 3배↑"))
    a(("K20_upvol_ge5", q.upvol_rel20 >= 5, "업비트 거래대금 5배↑"))
    a(("K21_upvol_ge10", q.upvol_rel20 >= 10, "업비트 거래대금 10배↑"))
    a(("K22_upvol_ge20", q.upvol_rel20 >= 20, "업비트 거래대금 20배↑"))
    a(("K23_prem_up2_and_upvol5", (q.prem_chg1 >= 2) & (q.upvol_rel20 >= 5), "김프 +2%p & 거래대금 5배"))
    a(("K24_prem_up3_and_upvol5", (q.prem_chg1 >= 3) & (q.upvol_rel20 >= 5), "김프 +3%p & 거래대금 5배"))
    a(("K25_prem_up2_and_rv3", (q.prem_chg1 >= 2) & (q.rv_rel20 >= 3), "김프 +2%p & 국내비중 3배"))
    a(("K26_disc_prem_up2", (q.prem_pct < 0) & (q.prem_chg1 >= 2), "역김프에서 +2%p 반등"))
    a(("K27_disc_m1_prem_up2", (q.prem_pct <= -1) & (q.prem_chg1 >= 2), "역김프 -1%↓에서 +2%p 반등"))
    a(("K28_prem_drop3", q.prem_chg1 <= -3, "김프 1일 -3%p↓ (붕괴)"))
    a(("K29_crash5_prem_up2", (q.chg1 <= -0.05) & (q.prem_chg1 >= 2), "가격 -5%↓ & 김프 +2%p↑"))
    a(("K30_rv_xs90_prem_up2", (q.rv_xs_pct >= 0.9) & (q.prem_chg1 >= 2), "당일 거래대금 쏠림 상위10% & 김프 +2%p↑"))
    a(("K31_disc_prem_up1_upvol3", (q.prem_pct < 0) & (q.prem_chg1 >= 1) & (q.upvol_rel20 >= 3), "역김프 +1%p↑ & 거래대금 3배"))
    a(("K32_flat_upvol5", (q.chg1.abs() <= 0.02) & (q.upvol_rel20 >= 5), "(대조) 보합 & 거래대금 5배↑"))
    a(("K33_drop3_upvol5", (q.chg1 <= -0.03) & (q.upvol_rel20 >= 5), "(대조) -3%↓ & 거래대금 5배↑"))
    return c


def funding_variants(f):
    c = []
    a = c.append
    a(("F01_fund8h_le_m003", f.fund_8h <= -0.03, "펀딩(8h) ≤ -0.03%"))
    a(("F02_fund8h_le_m005", f.fund_8h <= -0.05, "펀딩(8h) ≤ -0.05%"))
    a(("F03_fund8h_le_m010", f.fund_8h <= -0.10, "펀딩(8h) ≤ -0.10%"))
    a(("F04_fund_m003_flat", (f.fund_8h <= -0.03) & (f.chg1.between(-0.05, 0.02)), "펀딩 ≤-0.03% & 당일 -5~+2% 보합"))
    a(("F05_fund_m005_flat", (f.fund_8h <= -0.05) & (f.chg1.between(-0.05, 0.02)), "펀딩 ≤-0.05% & 당일 -5~+2% 보합"))
    a(("F06_fund_m010_flat", (f.fund_8h <= -0.10) & (f.chg1.between(-0.05, 0.02)), "펀딩 ≤-0.10% & 당일 -5~+2% 보합"))
    a(("F07_fund_m003_down", (f.fund_8h <= -0.03) & (f.chg1 <= 0), "펀딩 ≤-0.03% & 당일 하락"))
    a(("F08_neg_streak_ge3", f.neg_streak >= 3, "펀딩 음수 3일 연속"))
    a(("F09_neg_streak_ge3_down", (f.neg_streak >= 3) & (f.chg3 <= 0), "펀딩 음수 3일 연속 & 3일 하락"))
    a(("F10_fund3d_le_m003", f.fund_3d <= -0.03, "3일 평균 펀딩 ≤ -0.03%"))
    a(("F11_fund_le_q05", f.fund_8h <= f.fund_q05_90, "펀딩 90일 하위 5%"))
    a(("F12_fund_ge_p003", f.fund_8h >= 0.03, "펀딩(8h) ≥ +0.03%"))
    a(("F13_fund_ge_p005", f.fund_8h >= 0.05, "펀딩(8h) ≥ +0.05%"))
    a(("F14_fund_ge_p010", f.fund_8h >= 0.10, "펀딩(8h) ≥ +0.10%"))
    a(("F15_fund_ge_q95", f.fund_8h >= f.fund_q95_90, "펀딩 90일 상위 5%"))
    a(("F16_fund_m003_crash5", (f.fund_8h <= -0.03) & (f.chg1 <= -0.05), "펀딩 ≤-0.03% & 당일 -5%↓"))
    a(("F17_fund_m003_flat2", (f.fund_8h <= -0.03) & (f.chg1.between(-0.02, 0.03)), "펀딩 ≤-0.03% & 당일 -2~+3% 보합"))
    a(("F18_fund_p003_pump5", (f.fund_8h >= 0.03) & (f.chg1 >= 0.05), "펀딩 ≥+0.03% & 당일 +5%↑ (과열 추격)"))
    return c


def metrics_variants(m):
    c = []
    a = c.append
    flat = m.chg1.between(-0.02, 0.03)
    flat3 = m.chg3.between(-0.02, 0.03)
    a(("M01_flat_oi15", flat & (m.oi_chg1 >= 0.15), "보합 & OI +15%↑"))
    a(("M02_flat_oi25", flat & (m.oi_chg1 >= 0.25), "보합 & OI +25%↑"))
    a(("M03_flat_oi40", flat & (m.oi_chg1 >= 0.40), "보합 & OI +40%↑"))
    a(("M04_oi25", m.oi_chg1 >= 0.25, "OI +25%↑ (가격 무관)"))
    a(("M05_flat3_oi3d20", flat3 & (m.oi_chg3 >= 0.20), "3일 보합 & OI 3일 +20%↑"))
    a(("M06_flat3_oi3d40", flat3 & (m.oi_chg3 >= 0.40), "3일 보합 & OI 3일 +40%↑"))
    a(("M07_oi_pct90_flat", (m.oi_pct30 >= 0.9) & flat, "OI 급증(30일 상위10%) & 보합"))
    a(("M08_retail_short", m.count_ls_last_pct30 <= 0.1, "개미 숏 쏠림 (계좌 L/S 하위10%)"))
    a(("M09_retail_long", m.count_ls_last_pct30 >= 0.9, "개미 롱 쏠림 (계좌 L/S 상위10%)"))
    a(("M10_whale_long", m.top_sum_ls_last_pct30 >= 0.9, "고래(상위 트레이더 포지션) 롱 쏠림"))
    a(("M11_whale_short", m.top_sum_ls_last_pct30 <= 0.1, "고래 숏 쏠림"))
    a(("M12_retail_short_whale_long", (m.count_ls_last_pct30 <= 0.1) & (m.top_sum_ls_last_pct30 >= 0.9),
       "개미 숏 & 고래 롱"))
    a(("M13_retail_long_whale_short", (m.count_ls_last_pct30 >= 0.9) & (m.top_sum_ls_last_pct30 <= 0.1),
       "개미 롱 & 고래 숏"))
    a(("M14_taker_buy_heavy", m.taker_ratio_last_pct30 >= 0.9, "테이커 매수 우위 상위10%"))
    a(("M15_taker_sell_heavy", m.taker_ratio_last_pct30 <= 0.1, "테이커 매도 우위 하위10%"))
    a(("M16_up_oi_up", (m.chg1 > 0) & (m.oi_chg1 > 0), "가격↑ & OI↑ (4분면)"))
    a(("M17_crash_oi_drop", (m.chg3 <= -0.10) & (m.oi_chg1 <= -0.15), "3일 -10%↓ & OI -15%↓ (청산 후 반등)"))
    a(("M18_retail_ls_lt08_whale_ge12", (m.count_ls_last <= 0.8) & (m.top_sum_ls_last >= 1.2), "계좌 L/S<0.8 & 상위 L/S≥1.2"))
    return c


def main():
    res = {"meta": {"as_of": "2026-12-24", "fee_roundtrip": FEE, "fee_side_bp": 9,
                    "B_perm": B_PERM, "B_signflip": B_SIGN, "seed": SEED}}

    # ---------------------------------------------------------- kimchi
    k = pd.read_csv(ROOT / "data" / "panel_kimchi.csv", parse_dates=["date"])
    k["liq"] = k["liq"].astype(bool)
    ke = k[k["liq"] & k.ret1.notna() & k.ret2.notna() & k.ret3.notna() & k.maxhigh3.notna()].copy()
    ke = prep_common(ke).reset_index(drop=True)
    kbase = baseline_stats(ke)
    res["baseline"] = {"kimchi": kbase}
    out_k = []
    for name, mask, desc in kimchi_variants(ke):
        mask = mask.fillna(False).astype(bool)
        v = eval_variant(ke, mask, name, "kimchi", kbase, meta={"desc": desc})
        out_k.append(v)
    res["kimchi"] = out_k
    print("kimchi variants", len(out_k))

    # ---------------------------------------------------------- funding
    f = pd.read_csv(ROOT / "data" / "panel_funding.csv", parse_dates=["date"])
    fe = f[(f.quote_vol >= 3e6) & f.ret1.notna() & f.ret2.notna() & f.ret3.notna() & f.maxhigh3.notna()].copy()
    fe = prep_common(fe).reset_index(drop=True)
    fbase = baseline_stats(fe)
    res["baseline"]["funding"] = fbase
    out_f = []
    for name, mask, desc in funding_variants(fe):
        mask = mask.fillna(False).astype(bool)
        out_f.append(eval_variant(fe, mask, name, "funding", fbase, meta={"desc": desc}))
    res["funding"] = out_f
    print("funding variants", len(out_f))

    # ---------------------------------------------------------- metrics
    m = pd.read_csv(ROOT / "data" / "panel_metrics.csv", parse_dates=["date"])
    me = m[(m.quote_vol >= 3e6) & (m.n >= 200) & m.oi_val_last.notna() & m.ret1.notna() & m.ret2.notna() & m.ret3.notna() & m.maxhigh3.notna()].copy()
    me = prep_common(me).reset_index(drop=True)
    mbase = baseline_stats(me)
    res["baseline"]["metrics"] = mbase
    out_m = []
    for name, mask, desc in metrics_variants(me):
        mask = mask.fillna(False).astype(bool)
        out_m.append(eval_variant(me, mask, name, "metrics", mbase, meta={"desc": desc}))
    res["metrics"] = out_m
    print("metrics variants", len(out_m))

    # ---------------------------------------------------------- multiple testing
    allv = out_k + out_f + out_m
    V = len(allv)
    for key in ["xs_p1_one", "xs_hit15_3_p_one"]:
        for v in allv:
            p = v.get(key, float("nan"))
            v[key + "_bonf"] = float(min(1.0, p * V * 2)) if p == p else float("nan")
    # BH-FDR (전체 변형 × 2 지표)
    pairs = []
    for v in allv:
        for key in ["xs_p1_one", "xs_hit15_3_p_one"]:
            p = v.get(key, float("nan"))
            if p == p:
                pairs.append((p, v["name"], key))
    pairs.sort()
    mtest = len(pairs)
    qvals = {}
    for i, (p, nm, key) in enumerate(pairs):
        q = p * mtest / (i + 1)
        qvals[(nm, key)] = min(1.0, q)
    for v in allv:
        for key in ["xs_p1_one", "xs_hit15_3_p_one"]:
            v[key + "_fdr"] = qvals.get((v["name"], key), float("nan"))
    res["meta"]["n_variants"] = V
    res["meta"]["n_tests"] = mtest

    # 요약 테이블 (csv)
    rows = []
    for v in allv:
        r = {"family": v["family"], "name": v["name"], "desc": v.get("desc", ""), "n": v.get("n", 0),
             "n_dates": v.get("n_dates", 0), "n_coins": v.get("n_coins", 0)}
        for h in (1, 2, 3):
            for kk in ["mean", "median", "win_net", "hit10", "hit15", "payoff", "ev_net"]:
                r[f"h{h}_{kk}"] = v.get(f"h{h}_{kk}", float("nan"))
        r["touch10_3"] = v.get("touch10_3"); r["touch15_3"] = v.get("touch15_3")
        r["down10_1"] = v.get("down10_1"); r["down15_3"] = v.get("down15_3")
        r["h1_xs_excess"] = v.get("h1_xs_excess"); r["xs_t1"] = v.get("xs_t1")
        r["xs_p1_one"] = v.get("xs_p1_one"); r["xs_p1_one_fdr"] = v.get("xs_p1_one_fdr")
        r["xs_hit15_3_excess"] = v.get("xs_hit15_3_excess"); r["xs_hit15_3_p_one"] = v.get("xs_hit15_3_p_one")
        r["xs_hit15_3_p_one_fdr"] = v.get("xs_hit15_3_p_one_fdr")
        r["p_rand_mean1"] = v.get("p_rand_mean1"); r["p_rand_hit15_3"] = v.get("p_rand_hit15_3")
        r["h1_mean_first"] = v.get("h1_mean_first"); r["h1_mean_second"] = v.get("h1_mean_second")
        r["h3_hit15_first"] = v.get("h3_hit15_first"); r["h3_hit15_second"] = v.get("h3_hit15_second")
        r["consistent_mean1"] = v.get("consistent_mean1")
        rows.append(r)
    tab = pd.DataFrame(rows)
    (ROOT / "results").mkdir(exist_ok=True)
    tab.to_csv(ROOT / "results" / "variants_table.csv", index=False)

    with open(ROOT / "results.json", "w") as fp:
        json.dump(res, fp, ensure_ascii=False, indent=1, default=str)
    print("saved results.json; variants:", V)
    # 콘솔 요약: 하위 20
    show = tab.sort_values("xs_p1_one").head(15)
    cols = ["family", "name", "n", "h1_mean", "h1_hit10", "h1_ev_net", "h3_hit15", "h3_ev_net", "h1_xs_excess",
            "xs_p1_one", "xs_p1_one_fdr", "xs_hit15_3_p_one", "h1_mean_first", "h1_mean_second"]
    print(show[cols].round(4).to_string())
    print("\nbaselines:", json.dumps(res["baseline"], ensure_ascii=False, default=str)[:800])


if __name__ == "__main__":
    main()
