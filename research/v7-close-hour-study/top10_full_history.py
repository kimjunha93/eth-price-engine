"""Top-10 (자산 추세 시그널 유니버스) V7(E1) 24 close-hour study — FULL HISTORY (listing first bar ~ 2026-12-23).

Universe: mini-apps/crypto-v50/app.py TOP10_ASSETS
  BTC, ETH, XRP, SOL, DOGE, ADA, AVAX, LINK, TRX, BCH  (all *USDT spot on Binance)

Data: data/{SYM}_full_1h.csv.gz for the 5 newly collected symbols (DOGE/AVAX/LINK/TRX/BCH),
      data/{SYM}_1h.csv.gz for the 5 existing symbols (BTC/ETH/SOL/XRP/ADA, full history).
Method: identical to core.py — 24 KST close-hour daily bars, common complete-day filter
      (intersection across the 24 hours, per symbol), V7(E1) Close>SMA20 & RSI14>50,
      9bp per side. Every symbol runs from its own listing date (no cross-symbol date alignment:
      the brief asks for each symbol's own full history).

Output: results/top10_full_history_hours.json
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

import core

HERE = Path(__file__).resolve().parent
RES = HERE / "results"
DATA = HERE / "data"

TOP10 = ["BTCUSDT", "ETHUSDT", "XRPUSDT", "SOLUSDT", "DOGEUSDT",
         "ADAUSDT", "AVAXUSDT", "LINKUSDT", "TRXUSDT", "BCHUSDT"]
NAMES = {"BTCUSDT": "BTC", "ETHUSDT": "ETH", "XRPUSDT": "XRP", "SOLUSDT": "SOL", "DOGEUSDT": "DOGE",
         "ADAUSDT": "ADA", "AVAXUSDT": "AVAX", "LINKUSDT": "LINK", "TRXUSDT": "TRX", "BCHUSDT": "BCH"}
KO = {"BTCUSDT": "비트코인", "ETHUSDT": "이더리움", "XRPUSDT": "리플", "SOLUSDT": "솔라나", "DOGEUSDT": "도지코인",
      "ADAUSDT": "에이다", "AVAXUSDT": "아발란체", "LINKUSDT": "체인링크", "TRXUSDT": "트론", "BCHUSDT": "비트코인캐시"}
OLD5 = {"BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "ADAUSDT"}
KEY_HOURS = [0, 9, 14]


def data_path(sym: str) -> Path:
    p = DATA / f"{sym}_full_1h.csv.gz"
    if p.exists():
        return p
    return DATA / f"{sym}_1h.csv.gz"


def load_hourly(sym: str) -> pd.DataFrame:
    df = pd.read_csv(data_path(sym))
    df["ts"] = pd.to_datetime(df["open_time"], unit="ms", utc=True)
    df = df.set_index("ts").sort_index()
    return df[["open", "high", "low", "close", "volume", "quote_volume", "trades"]].astype(float)


def build_symbol(sym: str) -> dict:
    h = load_hourly(sym)
    days = core.common_days(h, range(24))
    hours = {}
    curves = {}
    rets_ser = {}
    for H in range(24):
        d = core.build_daily(h, H).reindex(days)
        assert d["open"].notna().all(), f"{sym} {H}: incomplete day in common set"
        f = core.features_from_daily(d)
        r = core.run_v7(f)
        m = core.metrics(r["curve"], days, r["trades"], r["start"])
        held = np.zeros(len(days), bool)
        for t in r["trades"]:
            held[t["entry_idx"]:t["exit_idx"]] = True
        m["exposure_pct"] = round(float(100 * held[r["start"]:].mean()), 1)
        m["hour_kst"] = H
        hours[H] = m
        curves[H] = r["curve"]
        cv = r["curve"][r["start"]:]
        dd = days[r["start"]:]
        rets_ser[H] = pd.Series(cv[1:] / cv[:-1] - 1.0, index=dd[1:])
    # ranks by CAGR (primary), Calmar tie-break
    order = sorted(hours, key=lambda H: (-hours[H]["cagr_pct"], -hours[H]["calmar"]))
    for i, H in enumerate(order):
        hours[H]["rank"] = i + 1
    order_c = sorted(hours, key=lambda H: -hours[H]["calmar"])
    for i, H in enumerate(order_c):
        hours[H]["calmar_rank"] = i + 1

    start = 20  # core.run_v7 default
    first_bar = h.index[0]
    last_bar = h.index[-1]
    gaps = h.index.to_series().diff()
    n_gaps = int((gaps > pd.Timedelta(hours=1)).sum())
    missing_h = int(((gaps[gaps > pd.Timedelta(hours=1)] - pd.Timedelta(hours=1)).sum()) / pd.Timedelta(hours=1)) if n_gaps else 0

    best = order[0]
    return dict(
        symbol=sym, name=NAMES[sym], ko=KO[sym],
        source_file=data_path(sym).name,
        n_bars=int(len(h)),
        data_start=str(first_bar), data_end=str(last_bar),
        gaps=n_gaps, missing_hours=missing_h,
        first_day=str(days[0].date()), last_day=str(days[-1].date()),
        n_days=int(len(days)),
        eval_start=str(days[start].date()),
        eval_end=str(days[-1].date()),
        years=float(hours[0]["years"]),
        best_hour=int(best),
        hours={str(H): {k: (int(v) if isinstance(v, (np.integer,)) else float(v) if isinstance(v, (np.floating,)) else v)
                        for k, v in hours[H].items()} for H in range(24)},
        curves={H: curves[H] for H in range(24)},
        rets_ser=rets_ser,
        days=days,
    )


def kendall_w(rank_mat: np.ndarray) -> tuple[float, float]:
    """rank_mat: n_symbols x n_hours ranks (1=best). Returns (W, chi2 p)."""
    m, n = rank_mat.shape
    Rj = rank_mat.sum(axis=0)
    Rbar = Rj.mean()
    S = ((Rj - Rbar) ** 2).sum()
    W = 12 * S / (m ** 2 * (n ** 3 - n))
    chi2 = m * (n - 1) * W
    p = 1 - stats.chi2.cdf(chi2, n - 1)
    return float(W), float(p)


def block_bootstrap_panel(R: np.ndarray, block: int = 30, reps: int = 5000, seed: int = 42,
                          years: float | None = None) -> dict:
    """R: n_days x 24 daily returns of the equal-weight combined, column H = close hour H.
    Circular block bootstrap, same resampled blocks across hours."""
    n = len(R)
    yrs = years if years is not None else n / 365.25
    lr = np.log1p(R)
    obs_cagr = np.exp(lr.sum(axis=0) / yrs) - 1.0
    rng = np.random.default_rng(seed)
    nb = int(np.ceil(n / block))
    starts = rng.integers(0, n, size=(reps, nb))
    offs = np.arange(block)
    idx = (starts[:, :, None] + offs[None, None, :]) % n
    idx = idx.reshape(reps, nb * block)[:, :n]
    boot = np.empty((reps, 24))
    for h in range(24):
        boot[:, h] = lr[:, h][idx].sum(axis=1) / yrs
    boot_cagr = np.exp(boot) - 1.0
    boot_diff = boot_cagr - boot_cagr[:, [0]]  # vs 00h
    obs_diff = obs_cagr - obs_cagr[0]
    tests = {}
    for h in [0, 9, 14, 20, 23]:
        d = boot_diff[:, h]
        p_two = 2 * min((d <= 0).mean(), (d >= 0).mean())
        tests[str(h)] = dict(
            obs_diff_pp=round(float(obs_diff[h]) * 100, 2),
            ci95_pp=[round(float(np.percentile(d, 2.5)) * 100, 2), round(float(np.percentile(d, 97.5)) * 100, 2)],
            p_two_sided=round(float(min(1.0, p_two)), 3))
    centered = boot_diff - boot_diff.mean(axis=0)
    maxc = centered.max(axis=1)
    max_obs = float(obs_diff.max())
    rc_p = float((maxc >= max_obs).mean())
    spread_obs = float(obs_cagr.max() - obs_cagr.min())
    spread_boot = boot_cagr.max(axis=1) - boot_cagr.min(axis=1)
    return dict(
        block_days=block, reps=reps, seed=seed, n_days=int(n), years=round(yrs, 2),
        tests_vs_00=tests,
        best_hour=int(np.argmax(obs_cagr)), best_obs_diff_pp=round(max_obs * 100, 2),
        reality_check_p=round(rc_p, 3),
        spread_obs_pp=round(spread_obs * 100, 2),
        spread_boot_median_pp=round(float(np.median(spread_boot)) * 100, 2),
        spread_p=round(float((spread_boot >= spread_obs).mean()), 3),
    )


def random_distinct_expectation(k: int, hours: int, sims: int) -> float:
    rng = np.random.default_rng(7)
    draws = rng.integers(0, hours, size=(sims, k))
    distinct = np.array([len(set(r)) for r in draws])
    return float(distinct.mean())


def random_distinct_p(k: int, hours: int, thresh: int, sims: int) -> float:
    rng = np.random.default_rng(7)
    draws = rng.integers(0, hours, size=(sims, k))
    distinct = np.array([len(set(r)) for r in draws])
    return float((distinct <= thresh).mean())


def main():
    sym_out = {}
    sym_rets = {}
    rank_rows = []
    for sym in TOP10:
        r = build_symbol(sym)
        curves, days, rs = r.pop("curves"), r.pop("days"), r.pop("rets_ser")
        sym_out[sym] = r
        sym_rets[sym] = rs
        rank_rows.append([r["hours"][str(H)]["rank"] for H in range(24)])
        print(f"{sym:9s} days={r['n_days']:5d} {r['eval_start']}~{r['eval_end']} ({r['years']:.2f}y) "
              f"best={r['best_hour']:02d}h {r['hours'][str(r['best_hour'])]['cagr_pct']:6.2f}% "
              f"00={r['hours']['0']['rank']:2d}({r['hours']['0']['cagr_pct']:6.2f}%) "
              f"09={r['hours']['9']['rank']:2d}({r['hours']['9']['cagr_pct']:6.2f}%) "
              f"14={r['hours']['14']['rank']:2d}({r['hours']['14']['cagr_pct']:6.2f}%)", flush=True)

    # cross-check: existing 5 vs results.json scorecard
    old = json.load(open(RES / "results.json"))["scorecard"]
    mism = []
    for sym in ["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "ADAUSDT"]:
        for H in range(24):
            o = old[sym]["hours"][str(H)]
            n = sym_out[sym]["hours"][str(H)]
            for k in ("cagr_pct", "mdd_pct", "calmar", "total_return_pct", "trades", "win_rate_pct", "sharpe"):
                if o.get(k) != n.get(k):
                    mism.append((sym, H, k, o.get(k), n.get(k)))
    print("cross-check old5 vs results.json mismatches:", len(mism), mism[:10])

    # ---- cross-symbol summaries ----
    mat = np.array(rank_rows, float)  # 10 x 24, rank 1=best
    hour1 = {}
    for sym in TOP10:
        b = sym_out[sym]["best_hour"]
        hour1.setdefault(str(b), []).append(sym)
    hour1_sorted = {k: hour1[k] for k in sorted(hour1, key=lambda x: int(x))}

    mean_rank = {str(H): round(float(mat[:, H].mean()), 2) for H in range(24)}
    median_rank = {str(H): float(np.median(mat[:, H])) for H in range(24)}
    mean_rank_order = sorted(range(24), key=lambda H: mat[:, H].mean())

    def counts_within(k: int) -> dict:
        c = {str(H): int((mat[:, H] <= k).sum()) for H in range(24)}
        return {h: v for h, v in sorted(c.items(), key=lambda kv: (-kv[1], int(kv[0])))}

    top3 = counts_within(3)
    top5 = counts_within(5)
    top10 = counts_within(10)

    W, Wp = kendall_w(mat)
    # pairwise spearman between symbol hour-rank vectors (CAGR-based)
    sp = []
    for i in range(10):
        for j in range(i + 1, 10):
            a = [sym_out[TOP10[i]]["hours"][str(H)]["cagr_pct"] for H in range(24)]
            b = [sym_out[TOP10[j]]["hours"][str(H)]["cagr_pct"] for H in range(24)]
            sp.append(stats.spearmanr(a, b).statistic)
    sp = np.array(sp)

    # hour-level CAGR dispersion across symbols
    def stats_hour(H: int) -> dict:
        vals = np.array([sym_out[s]["hours"][str(H)]["cagr_pct"] for s in TOP10])
        return dict(mean_cagr=round(float(vals.mean()), 2), median_cagr=round(float(np.median(vals)), 2),
                    min_cagr=round(float(vals.min()), 2), max_cagr=round(float(vals.max()), 2))

    # rank by mean CAGR would be wrong scale; use mean rank above

    # ---- supplementary: 10-symbol equal-weight combined over the common window (all 10 alive) ----
    common_start = max(pd.Timestamp(sym_out[s]["eval_start"], tz="UTC") for s in TOP10)
    comb = {}
    for H in range(24):
        df = pd.DataFrame({s: sym_rets[s][H] for s in TOP10}).sort_index()
        df = df[df.index >= common_start].dropna(how="any")
        rc = df.mean(axis=1)
        eq = (1 + rc).cumprod()
        yrs = (df.index[-1] - df.index[0]).days / 365.25
        cagr = eq.iloc[-1] ** (1 / yrs) - 1
        dd_ = 1 - eq / np.maximum.accumulate(eq.values)
        mdd = float(dd_.max())
        r = rc
        sd = float(r.std(ddof=1))
        comb[str(H)] = dict(
            cagr_pct=round(float(cagr) * 100, 2), total_return_pct=round(float(eq.iloc[-1] - 1) * 100, 2),
            mdd_pct=round(mdd * 100, 2), calmar=round(float(cagr / mdd), 2),
            sharpe=round(float(r.mean() / sd * np.sqrt(365)), 2),
            n_days=int(len(df)), start=str(df.index[0].date()), end=str(df.index[-1].date()),
            years=round(yrs, 2))
    order_c = sorted(comb, key=lambda k: -comb[k]["cagr_pct"])
    for i, k in enumerate(order_c):
        comb[k]["rank"] = i + 1

    # ---- supplementary: circular block bootstrap on the 10-symbol equal-weight combined returns ----
    R = None
    ref_idx = None
    for H in range(24):
        dfh = pd.DataFrame({s: sym_rets[s][H] for s in TOP10}).sort_index()
        dfh = dfh[dfh.index >= common_start].dropna(how="any")
        if R is None:
            R = np.empty((len(dfh), 24))
            ref_idx = dfh.index
        else:
            assert dfh.index.equals(ref_idx)
        R[:, H] = dfh.mean(axis=1).to_numpy()
    assert not np.isnan(R).any()
    boot = block_bootstrap_panel(R, block=30, reps=5000, seed=42, years=(ref_idx[-1] - ref_idx[0]).days / 365.25)
    print("bootstrap: 23h vs 00h", boot["tests_vs_00"]["23"], "| 14h vs 00h", boot["tests_vs_00"]["14"])
    print("bootstrap: 09h vs 00h", boot["tests_vs_00"]["9"], "| RC p", boot["reality_check_p"], "spread p", boot["spread_p"])

    out = dict(
        meta=dict(
            title="Top 10 전 종목 전 역사 V7(E1) 24개 마감 시간대",
            generated="2026-12-24",
            symbols=TOP10,
            source="Binance spot 1h klines via https://data-api.binance.vision/api/v3/klines; "
                   "data/{SYM}_full_1h.csv.gz (new 5: listing first bar ~ 2026-12-23 23:00 UTC), "
                   "data/{SYM}_1h.csv.gz (old 5: full history already cached)",
            last_bar_utc="2026-12-23 23:00:00+00:00",
            close_hours="24 KST clock hours 00..23",
            day_filter="only days with all 24 hourly bars; for each symbol the kept day set is the "
                       "intersection across the 24 close hours (core.common_days); last KST label 2026-12-23",
            v7_rule="state = Close > SMA20 and RSI14(Wilder) > 50; buy next open when prev state true; "
                    "sell next open when prev state false; no same-day re-entry; all-in; final-day close exit",
            cost="9bp per side",
            warmup="20 daily bars; first evaluated/traded day = days[20] (core.run_v7 default start=20)",
            ranking="rank 1 = highest full-history CAGR among the 24 close hours (Calmar tie-break); "
                    "calmar_rank separately ranked by Calmar",
            note_combined="supplementary 10-symbol equal-weight (1/10 daily rebalance) over the window where "
                          "all 10 symbols are past warm-up",
        ),
        symbols=sym_out,
        summary=dict(
            best_hour_by_symbol={s: sym_out[s]["best_hour"] for s in TOP10},
            hour1_symbols=hour1_sorted,
            distinct_best_hours=int(len(hour1_sorted)),
            mean_rank_by_hour=mean_rank,
            mean_rank_order=[int(h) for h in mean_rank_order],
            median_rank_by_hour=median_rank,
            top3_counts=top3, top5_counts=top5, top10_counts=top10,
            kendall_w=round(W, 3), kendall_w_p=round(Wp, 6),
            pairwise_spearman_mean=round(float(np.nanmean(sp)), 3),
            pairwise_spearman_pos=int((sp > 0).sum()), pairwise_spearman_n=int(len(sp)),
            hour_cagr_profile={str(H): stats_hour(H) for H in range(24)},
            key_hours_rank_by_symbol={s: {str(H): sym_out[s]["hours"][str(H)]["rank"] for H in KEY_HOURS} for s in TOP10},
            random_distinct_expectation=round(random_distinct_expectation(10, 24, 100000), 2),
            distinct_le_7_random_p=round(float(random_distinct_p(10, 24, 7, 100000)), 4),
            any_hour_got_3_or_more_symbols=str(bool(max(len(v) for v in hour1.values()) >= 3)),
        ),
        combined_10_equal_weight=dict(
            common_start=common_start.strftime("%Y-%m-%d"),
            ranked=sorted(comb, key=lambda k: comb[k]["rank"]),
            hours=comb,
            bootstrap=boot,
        ),
    )
    with open(RES / "top10_full_history_hours.json", "w") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("wrote", RES / "top10_full_history_hours.json")
    print("hour1 distribution:", {h: [NAMES[s] for s in v] for h, v in hour1_sorted.items()})
    print("mean rank order:", [(H, mean_rank[str(H)]) for H in mean_rank_order])
    print("kendall W", W, "p", Wp, "pairwise spearman mean", np.nanmean(sp))
    for k in sorted(comb, key=lambda k: comb[k]["rank"])[:8]:
        print(f"  combined {k:>2}h rank{comb[k]['rank']:2d} cagr {comb[k]['cagr_pct']:6.2f} mdd {comb[k]['mdd_pct']:5.2f}")


if __name__ == "__main__":
    main()
