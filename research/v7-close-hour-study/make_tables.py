"""Generate markdown tables for REPORT.md -> results/tables.md"""
import json
from pathlib import Path
import pandas as pd
import numpy as np

HERE = Path(__file__).resolve().parent
RES = HERE / "results"
sc = json.load(open(RES / "scorecard.json"))
an = json.load(open(RES / "analysis.json"))
a2 = json.load(open(RES / "analysis2.json"))

out = []


def md(df, floatfmt="{:.2f}"):
    cols = list(df.columns)
    lines = ["| " + " | ".join(str(c) for c in cols) + " |", "|" + "|".join(["---"] * len(cols)) + "|"]
    for idx, row in df.iterrows():
        cells = []
        for c in cols:
            v = row[c]
            if isinstance(v, (float, np.floating)):
                cells.append(floatfmt.format(v))
            else:
                cells.append(str(v))
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


COLS = ["cagr_pct", "total_return_pct", "mdd_pct", "calmar", "sharpe", "trades", "win_rate_pct",
        "avg_hold_days", "exposure_pct", "quick_stop_share_pct", "quick_stop_avg_loss_pct"]

# 1. full scorecard (BTC, ETH, COMBINED) sorted by CAGR
for sym in ["BTCUSDT", "ETHUSDT", "COMBINED"]:
    if sym == "COMBINED":
        d = pd.DataFrame(an["combined_btc_eth"]).T
        d.index = d.index.astype(int)
        d = d.astype(float)
        d["total_return_pct"] = d["total_return_pct"].round(0)
        # add trades/win etc from BTC/ETH not available: show only combined columns
        d = d[["cagr_pct", "total_return_pct", "mdd_pct", "calmar", "sharpe"]]
        d["cagr_rank"] = d["cagr_pct"].rank(ascending=False).astype(int)
        d = d.sort_values("cagr_pct", ascending=False)
        d.index = [f"{i:02d}시" for i in d.index]
        d = d.reset_index().rename(columns={"index": "마감시각(KST)", "cagr_pct": "CAGR%", "total_return_pct": "누적수익%",
                                            "mdd_pct": "MDD%", "calmar": "Calmar", "sharpe": "Sharpe", "cagr_rank": "순위"})
        out.append(f"### COMBINED BTC+ETH 50:50 (재조정) — 2017-09-08 ~ 2026-12-23, 9.15년\n\n" + md(d, "{:.2f}"))
    else:
        d = pd.DataFrame(sc[sym]["hours"]).T[COLS].astype(float)
        d.index = d.index.astype(int)
        d["cagr_rank"] = d["cagr_pct"].rank(ascending=False).astype(int)
        d = d.sort_values("cagr_pct", ascending=False)
        d.index = [f"{i:02d}시" for i in d.index]
        d = d.reset_index().rename(columns={"index": "마감시각(KST)"})
        d = d.rename(columns=dict(cagr_pct="CAGR%", total_return_pct="누적수익%", mdd_pct="MDD%", calmar="Calmar",
                                  sharpe="Sharpe", trades="거래수", win_rate_pct="승률%", avg_hold_days="평균보유일",
                                  exposure_pct="노출%", quick_stop_share_pct="3일내손절%",
                                  quick_stop_avg_loss_pct="3일내손절 평균손실%", cagr_rank="순위"))
        out.append(f"### {sym} — 2017-08-19 ~ 2026-12-23 (거래개시 2017-09-08, 9.15년, {sc[sym]['hours']['0']['n_days']}일)\n\n" + md(d, "{:.2f}"))

# 2. alt symbols compact top/bottom + ranks of 00/09
rows = []
for sym in ["SOLUSDT", "XRPUSDT", "ADAUSDT"]:
    d = pd.DataFrame(sc[sym]["hours"]).T["cagr_pct"].astype(float)
    d.index = d.index.astype(int)
    r = d.rank(ascending=False)
    top5 = [(f"{int(i):02d}시", round(float(d[i]), 1)) for i in d.sort_values(ascending=False).index[:5]]
    bot3 = [(f"{int(i):02d}시", round(float(d[i]), 1)) for i in d.sort_values(ascending=False).index[-3:]]
    rows.append(dict(symbol=sym, 기간=f"{sc[sym]['first_day']}~{sc[sym]['last_day']}", top5=str(top5), bot3=str(bot3),
                     r00=int(r[0]), r09=int(r[9]),
                     r1418=",".join(str(int(r[i])) for i in range(14, 19))))
out.append("### 보조 종목 (SOL/XRP/ADA) 요약\n\n" + md(pd.DataFrame(rows)))

# 3. per-year ranks
for sym in ["BTCUSDT", "ETHUSDT", "COMBINED"]:
    py = an["consistency"][sym]["per_year"]
    df = pd.DataFrame(py).T.drop(columns=["_days"])
    df.columns = [f"{int(c[1:]):02d}" for c in df.columns]
    df = df.astype(float)
    blocks = {"00": ["00"], "09": ["09"], "20": ["20"], "14~18평균": ["14", "15", "16", "17", "18"], "06~09평균": ["06", "07", "08", "09"]}
    tab = {}
    for name, hs in blocks.items():
        b = df[hs].mean(axis=1)
        tab[name] = {y: int((df.loc[y] > b.loc[y]).sum() + 1) for y in df.index}
    t = pd.DataFrame(tab)
    t.index.name = "연도"
    out.append(f"### {sym} 연도별 시간대 순위 (24개 중, 1=최고)\n\n" + md(t.reset_index(), "{:.0f}"))

# 4. fake breakout
for sym in ["BTCUSDT", "ETHUSDT"]:
    d = pd.DataFrame(an["fake_breakout"][sym]).T.astype(float)
    d.index = d.index.astype(int)
    d = d[["trades", "quick_stop_n", "quick_stop_share_pct", "quick_stop_mean_loss_pct", "quick_stop_sum_pct",
           "share_of_total_trade_sum_pct", "avg_loss_pct", "avg_win_pct", "biggest_win_pct", "top1_contrib_pct"]]
    d = d.sort_index()
    d.index = [f"{i:02d}시" for i in d.index]
    d = d.reset_index().rename(columns={"index": "시각"})
    out.append(f"### {sym} 가짜 돌파(3일 이내 손절) 분해\n\n" + md(d, "{:.2f}"))

# 5. intraday profile
p = an["intraday_profile_kst"]
prof = pd.DataFrame({sym: {int(k): v["mean_abs_ret_bp"] for k, v in p[sym].items()} for sym in ["BTCUSDT", "ETHUSDT"]})
vol = pd.DataFrame({sym: {int(k): v["mean_qv_share"] for k, v in p[sym].items()} for sym in ["BTCUSDT", "ETHUSDT"]})
t = pd.DataFrame({"BTC 1h변동 bp": prof["BTCUSDT"], "ETH 1h변동 bp": prof["ETHUSDT"],
                  "BTC 거래대금 비중%": vol["BTCUSDT"], "ETH 거래대금 비중%": vol["ETHUSDT"]})
t.index.name = "KST 시각(봉 시작)"
out.append("### 시간대별 장중 변동성 프로파일 (1시간봉, 전 역사)\n\n" + md(t.reset_index(), "{:.2f}"))

# 6. statistical tests summary
rows = []
for sym in ["BTCUSDT", "ETHUSDT", "COMBINED"]:
    t30 = an["bootstrap_tests"][sym]["block30"]
    d30 = a2["dispersion"][sym]["block30"]
    rows.append(dict(
        sym=sym,
        d00_09=t30["h00_vs_h09"]["obs_ann_diff_pp"], p00_09=t30["h00_vs_h09"]["p_two_sided"],
        ci00_09=str(t30["h00_vs_h09"]["ci95_ann_diff_pp"]),
        d1418_09=t30["block_14_18_vs_h09"]["obs_ann_diff_pp"], p1418_09=t30["block_14_18_vs_h09"]["p_two_sided"],
        RC09_best=f"{t30['reality_check_max_vs_h09']['best_hour']}시", RC09_d=t30["reality_check_max_vs_h09"]["obs_ann_diff_pp"],
        RC09_p=t30["reality_check_max_vs_h09"]["p"],
        RC00_best=f"{t30['reality_check_max_vs_h00']['best_hour']}시", RC00_d=t30["reality_check_max_vs_h00"]["obs_ann_diff_pp"],
        RC00_p=t30["reality_check_max_vs_h00"]["p"],
        spread_obs=an["bootstrap_tests"][sym]["block30"]["reality_check_max_vs_h09"]["obs_ann_diff_pp"] * 0 + a2["dispersion"][sym]["obs_spread_ann_pp"],
        spread_boot_med=d30["spread_boot_median_pp"], p_spread=d30["p_spread"],
        p_h20_vs_others=d30["p_h20_vs_mean_others"],
    ))
out.append("### 통계 검정 요약 (블록 부트스트랩 30일, 5,000회, 원형 블록)\n\n" + md(pd.DataFrame(rows), "{:.3f}"))

# 7. walk-forward summary
rows = []
for sym in ["BTCUSDT", "ETHUSDT", "COMBINED"]:
    wf = an["walk_forward"][sym]
    ranks = [int(wf[y]["oos_rank"]) for y in wf]
    rows.append(dict(sym=sym, oos_ranks=str(ranks), mean_oos_rank=round(float(np.mean(ranks)), 1),
                     n_years=len(ranks), share_top6_pct=round(100 * np.mean(np.array(ranks) <= 6), 0)))
out.append("### 워크포워드: 전년도까지 최고 시간대를 다음 해에 사용 → 다음 해 순위\n\n" + md(pd.DataFrame(rows), "{:.1f}"))

(RES / "tables.md").write_text("\n\n".join(out))
print("written", RES / "tables.md", len("\n\n".join(out)))
