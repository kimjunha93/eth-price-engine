#!/usr/bin/env python3
"""
개미×고래 × OI × 펀딩비 30일 백테스트 분석.

- 입력: data/panel.csv (build_panel.py 산출물)
- 시점 규칙: 의사결정 = 캔들 t 종가(ts_t + 1h). 진입가 C_t. ret_4h=C_{t+4}/C_t-1, ret_24h=C_{t+24}/C_t-1.
- 통계 검증:
  * 시점(타임스탬프) 블록 부트스트랩 (블록 길이 24h, circular, B=2000): 평균·승률·기준선 대비 차이의 95% CI
  * 코인별 원형 시프트 무작위화 검정 (시프트 24~n-24h, B=2000): "예측력 없음" 귀무가설 p값 + Bonferroni
  * 코인별 일관성(10개 코인 중 기준선 대비 플러스 개수), 전반/후반 분할 안정성, 최악 에피소드 제거 민감도
  * 시장 중립(같은 시각 10개 코인 평균 차감) 초과수익률
"""
import json
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats as sps

ROOT = Path(__file__).resolve().parent
RES = ROOT / "results"
TBL = RES / "tables"
TBL.mkdir(parents=True, exist_ok=True)

SYMBOLS = ["BTC", "ETH", "XRP", "SOL", "DOGE", "ADA", "AVAX", "LINK", "TRX", "BCH"]
B_BOOT = 2000
B_SHIFT = 2000
BLOCK = 24  # hours
SEED = 20261224
RNG = np.random.default_rng(SEED)


# ----------------------------------------------------------------------------- features
def load_features():
    p = pd.read_csv(ROOT / "data" / "panel.csv").sort_values(["sym", "ts"]).reset_index(drop=True)
    p["acct_ma168"] = p.groupby("sym")["acct_long_pct"].transform(lambda s: s.rolling(168, min_periods=24).mean())
    p["whale_ma168"] = p.groupby("sym")["whale_long_pct"].transform(lambda s: s.rolling(168, min_periods=24).mean())
    f = p.dropna(subset=["oi_chg_24h", "px_chg_24h", "acct_ma168", "whale_ma168"]).copy()
    f["acct_rel"] = f["acct_long_pct"] - f["acct_ma168"]
    f["whale_rel"] = f["whale_long_pct"] - f["whale_ma168"]

    # literal 50% quadrants (brief)
    f["quad_abs"] = np.select(
        [(f.acct_long_pct > 50) & (f.whale_long_pct < 50),
         (f.acct_long_pct < 50) & (f.whale_long_pct > 50),
         (f.acct_long_pct > 50) & (f.whale_long_pct > 50),
         (f.acct_long_pct < 50) & (f.whale_long_pct < 50)],
        ["Q1_개미롱_고래숏", "Q2_개미숏_고래롱", "Q3_둘다롱", "Q4_둘다숏"], default="")
    # relative quadrants (each coin's trailing 168h mean 대비)
    f["quad_rel"] = np.select(
        [(f.acct_rel > 0) & (f.whale_rel < 0),
         (f.acct_rel < 0) & (f.whale_rel > 0),
         (f.acct_rel > 0) & (f.whale_rel > 0),
         (f.acct_rel < 0) & (f.whale_rel < 0)],
        ["R1_개미>평균_고래<평균", "R2_개미<평균_고래>평균", "R3_둘다>평균", "R4_둘다<평균"], default="")
    # OI 4-state
    f["state"] = np.select(
        [(f.px_chg_24h > 0) & (f.oi_chg_24h > 0),
         (f.px_chg_24h > 0) & (f.oi_chg_24h <= 0),
         (f.px_chg_24h <= 0) & (f.oi_chg_24h > 0),
         (f.px_chg_24h <= 0) & (f.oi_chg_24h <= 0)],
        ["P↑OI↑", "P↑OI↓", "P↓OI↑", "P↓OI↓"], default="")
    # funding regime (OKX 상한 = 0.01% 로 캡됨 -> >0.01% 관측 0건)
    f["fund"] = np.select(
        [f.fundingRate < 0, f.fundingRate >= 0.0001],
        ["음수(<0)", "상한(0.01%)"], default="양수(<0.01%)")

    # 시장 중립 초과수익 (같은 시각 10코인 평균 차감)
    f["excess_4h"] = f.ret_4h - f.groupby("ts").ret_4h.transform("mean")
    f["excess_24h"] = f.ret_24h - f.groupby("ts").ret_24h.transform("mean")

    ts_sorted = np.sort(f.ts.unique())
    rank = {t: i for i, t in enumerate(ts_sorted)}
    f["ts_rank"] = f.ts.map(rank)
    f["ts_dt"] = pd.to_datetime(f.ts, unit="ms", utc=True)
    return f, len(ts_sorted)


# ----------------------------------------------------------------------------- stats core
class Analyzer:
    def __init__(self, f, n_ts):
        self.f = f.reset_index(drop=True)
        self.n_ts = n_ts
        self.ts = np.arange(n_ts)
        # per-ts counts and sums for baseline
        self.base = {}
        for h in ("4h", "24h"):
            v = self.f[f"ret_{h}"].values
            ok = ~np.isnan(v)
            cnt = np.bincount(self.f.ts_rank.values[ok], minlength=n_ts).astype(float)
            sm = np.bincount(self.f.ts_rank.values[ok], weights=v[ok], minlength=n_ts)
            win = np.bincount(self.f.ts_rank.values[ok], weights=(v[ok] > 0).astype(float), minlength=n_ts)
            ex = self.f[f"excess_{h}"].values
            exok = ~np.isnan(ex)
            sme = np.bincount(self.f.ts_rank.values[exok], weights=ex[exok], minlength=n_ts)
            self.base[h] = dict(cnt=cnt, sm=sm, win=win, sme=sme)
        # bootstrap weight matrix (same draws used for all masks -> paired comparison)
        self.W = self._draw_blocks(B_BOOT, BLOCK)

    def _draw_blocks(self, B, L):
        n = self.n_ts
        nb = int(np.ceil(n / L))
        starts = RNG.integers(0, n, size=(B, nb))
        idx = (starts[:, :, None] + np.arange(L)[None, None, :]).reshape(B, nb * L) % n
        idx = idx[:, :n]
        # weight matrix: count occurrences per ts
        W = np.zeros((B, n))
        for b in range(B):
            W[b] = np.bincount(idx[b], minlength=n)
        return W

    def mask_stats(self, mask, h):
        """mask: boolean over rows of self.f. Returns dict with point estimates + bootstrap CIs."""
        m = mask.values if hasattr(mask, "values") else np.asarray(mask)
        v = self.f[f"ret_{h}"].values
        ok = m & ~np.isnan(v)
        n = int(ok.sum())
        out = dict(N=n)
        if n == 0:
            return out
        r = v[ok]
        out["mean"] = float(r.mean())
        out["median"] = float(np.median(r))
        out["win"] = float((r > 0).mean())
        out["sd"] = float(r.std(ddof=1)) if n > 1 else np.nan
        out["t_naive"] = float(r.mean() / (r.std(ddof=1) / np.sqrt(n))) if n > 1 else np.nan
        ex = self.f[f"excess_{h}"].values[ok]
        out["excess_mean"] = float(np.nanmean(ex)) if np.isfinite(ex).any() else np.nan

        # per-ts aggregates
        rk = self.f.ts_rank.values[ok]
        cnt = np.bincount(rk, minlength=self.n_ts).astype(float)
        sm = np.bincount(rk, weights=r, minlength=self.n_ts)
        win = np.bincount(rk, weights=(r > 0).astype(float), minlength=self.n_ts)
        sme = np.bincount(rk, weights=np.nan_to_num(ex), minlength=self.n_ts)

        W = self.W
        bc = W @ cnt
        bsm = W @ sm
        bwin = W @ win
        bsme = W @ sme
        valid = bc > 0
        bmean = np.where(valid, bsm / np.maximum(bc, 1), np.nan)
        bwinrate = np.where(valid, bwin / np.maximum(bc, 1), np.nan)
        bexcess = np.where(valid, bsme / np.maximum(bc, 1), np.nan)

        bb = self.base[h]
        ball = (W @ bb["sm"]) / np.maximum(W @ bb["cnt"], 1)
        bdiff = bmean - ball
        bwin_diff = bwinrate - (W @ bb["win"]) / np.maximum(W @ bb["cnt"], 1)

        def ci(a, lo=2.5, hi=97.5):
            a = a[np.isfinite(a)]
            if len(a) == 0:
                return (np.nan, np.nan)
            return (float(np.percentile(a, lo)), float(np.percentile(a, hi)))

        out["mean_ci"] = ci(bmean)
        out["excess_ci"] = ci(bexcess)
        out["diff_ci"] = ci(bdiff)
        out["win_ci"] = ci(bwinrate)
        out["win_diff_ci"] = ci(bwin_diff)
        out["diff"] = out["mean"] - float(np.nansum(self.base[h]["sm"]) / np.nansum(self.base[h]["cnt"]))
        out["excess_t"] = float(out["excess_mean"] / (np.nanstd(ex, ddof=1) / np.sqrt(n))) if n > 1 and np.isfinite(ex).any() else np.nan

        # 코인별 일관성: 코인 내 기준선(그 코인 전체 평균) 대비 차이의 부호
        sym = self.f.sym.values[ok]
        pos, tot, detail = 0, 0, {}
        for s in SYMBOLS:
            sel = sym == s
            if sel.sum() < 5:
                continue
            base_s = self.f.loc[(self.f.sym == s) & (~np.isnan(self.f[f"ret_{h}"])) , f"ret_{h}"].mean()
            d = float(r[sel].mean() - base_s)
            detail[s] = (int(sel.sum()), d)
            tot += 1
            if d > 0:
                pos += 1
        out["coins_pos"] = pos
        out["coins_tot"] = tot
        if tot > 0:
            out["coin_sign_p"] = float(sps.binomtest(pos, tot, 0.5).pvalue)
        else:
            out["coin_sign_p"] = np.nan

        # 전반/후반 분할 (시간 순 중앙값 기준)
        med_ts = self.n_ts // 2
        rk_all = self.f.ts_rank.values[ok]
        first = r[rk_all < med_ts]
        second = r[rk_all >= med_ts]
        out["split_first"] = float(first.mean()) if len(first) else np.nan
        out["split_second"] = float(second.mean()) if len(second) else np.nan
        out["split_n"] = (len(first), len(second))

        # 에피소드 집중도: 콤보가 관측된 시각을 연속 구간(간격>6h면 분리)으로 묶음
        ts_hit = np.unique(rk_all)
        eps = []
        if len(ts_hit):
            start = prev = ts_hit[0]
            for t in ts_hit[1:]:
                if t - prev > 6:
                    eps.append((start, prev))
                    start = t
                prev = t
            eps.append((start, prev))
        out["n_episodes"] = len(eps)
        if len(eps) > 1:
            ep_means = []
            for a, b in eps:
                sel = (rk_all >= a) & (rk_all <= b)
                ep_means.append((float(r[sel].mean()), int(sel.sum()), a, b))
            ep_means.sort(key=lambda x: x[0])
            worst = ep_means[0]
            sel_worst = (rk_all >= worst[2]) & (rk_all <= worst[3])
            out["worst_episode_mean"] = worst[0]
            out["worst_episode_N"] = worst[1]
            out["worst_episode_ranks"] = (int(worst[2]), int(worst[3]))
            out["mean_ex_worst"] = float(r[~sel_worst].mean()) if (~sel_worst).sum() else np.nan
            best = ep_means[-1]
            sel_best = (rk_all >= best[2]) & (rk_all <= best[3])
            out["mean_ex_best"] = float(r[~sel_best].mean()) if (~sel_best).sum() else np.nan
        return out

    def shift_pvalue(self, mask, h, B=B_SHIFT):
        """코인별 원형 시프트 무작위화 검정: H0 = 마스크가 수익률과 정렬돼 있지 않다.
        마스크(콤보 발동 시각)를 코인마다 무작위 시간만큼 원형 이동시켜, 그 시각들의
        실제 수익률과 겹쳐서 평균을 다시 계산한다 (자기상관 구조는 보존)."""
        m = mask.values if hasattr(mask, "values") else np.asarray(mask)
        v = self.f[f"ret_{h}"].values
        ok = m & ~np.isnan(v)
        n = int(ok.sum())
        if n < 10:
            return np.nan
        obs = float(v[ok].mean())
        n_s = len(SYMBOLS)
        R = np.zeros((n_s, self.n_ts))
        V = np.zeros((n_s, self.n_ts))
        C = np.zeros((n_s, self.n_ts))
        for i, s in enumerate(SYMBOLS):
            sel = self.f.sym.values == s
            rk = self.f.ts_rank.values[sel]
            vv = v[sel]
            valid = ~np.isnan(vv)
            R[i, rk[valid]] = vv[valid]
            V[i, rk[valid]] = 1.0
            selm = ok & sel
            C[i] = np.bincount(self.f.ts_rank.values[selm], minlength=self.n_ts)
        RV = R * V
        rng = np.random.default_rng(SEED + 7)
        lo, hi = 24, self.n_ts - 24
        ge = 0
        le = 0
        tot = 0
        for _ in range(B):
            k = rng.integers(lo, hi, size=n_s)
            Cs = np.empty_like(C)
            for i in range(n_s):
                Cs[i] = np.roll(C[i], int(k[i]))
            den = float((Cs * V).sum())
            if den == 0:
                continue
            stat = float((Cs * RV).sum()) / den
            tot += 1
            if stat >= obs:
                ge += 1
            if stat <= obs:
                le += 1
        if tot == 0:
            return np.nan
        p = 2 * min(ge, le) / tot
        return float(min(1.0, p))


def fmt_pct(x):
    return "" if pd.isna(x) else f"{x*100:+.3f}%"


def summarize(an, mask, label_cols, h_list=("4h", "24h")):
    row = {}
    for h in h_list:
        st = an.mask_stats(mask, h)
        for k, v in st.items():
            row[f"{h}_{k}"] = v
    return row


def table_from_masks(an, masks: dict, h_list=("4h", "24h")):
    rows = []
    for name, mask in masks.items():
        r = {"group": name}
        r.update(summarize(an, mask, None, h_list))
        rows.append(r)
    df = pd.DataFrame(rows)
    return df


def main():
    f, n_ts = load_features()
    an = Analyzer(f, n_ts)

    # 시장 최악 72시간 창 (전 코인 평균 4h 수익률 최저) — 크래시 편중 민감도 검사용
    ts_rank_sort = np.sort(f.ts.unique())
    cross = f.groupby("ts").ret_4h.mean().reindex(ts_rank_sort)
    roll72 = cross.rolling(72).mean()
    worst_end = int(np.nanargmin(roll72.values))
    worst_start = worst_end - 71
    crash_lo, crash_hi = ts_rank_sort[worst_start], ts_rank_sort[worst_end]
    crash_mask = (f.ts >= crash_lo) & (f.ts <= crash_hi)
    crash_info = dict(
        rank_start=worst_start, rank_end=worst_end,
        ts_start=str(pd.to_datetime(crash_lo, unit="ms", utc=True)),
        ts_end=str(pd.to_datetime(crash_hi, unit="ms", utc=True)),
        mean_ret4_in=float(f.loc[crash_mask, "ret_4h"].mean()),
        mean_ret4_out=float(f.loc[~crash_mask, "ret_4h"].mean()),
        rows=int(crash_mask.sum()),
    )
    f = f.copy()
    f["_crash"] = crash_mask.values

    summary = {"window": {}, "baseline": {}, "worst_72h_window": crash_info}

    # ---- overview
    ts_dt = pd.to_datetime(f.ts, unit="ms", utc=True)
    summary["window"] = dict(
        feature_ts_min=str(ts_dt.min()), feature_ts_max=str(ts_dt.max()),
        decision_ts_min=str(ts_dt.min() + pd.Timedelta(hours=1)),
        decision_ts_max=str(ts_dt.max() + pd.Timedelta(hours=1)),
        kst_feature_min=str((ts_dt.min() + pd.Timedelta(hours=9))),
        kst_feature_max=str((ts_dt.max() + pd.Timedelta(hours=9))),
        n_hours=int(n_ts), n_symbols=len(SYMBOLS), rows=int(len(f)),
        rows_ret4=int(f.ret_4h.notna().sum()), rows_ret24=int(f.ret_24h.notna().sum()),
        n_per_symbol=int(f.groupby("sym").size().iloc[0]),
    )

    for h in ("4h", "24h"):
        v = f[f"ret_{h}"].dropna()
        st = an.mask_stats(pd.Series(True, index=f.index), h)
        summary["baseline"][h] = dict(
            N=int(len(v)), mean=float(v.mean()), median=float(np.median(v)),
            win=float((v > 0).mean()), sd=float(v.std(ddof=1)),
            mean_ci=st["mean_ci"], win_ci=st["win_ci"],
        )

    # ---- feature distribution summary
    desc = f.groupby("sym")[["acct_long_pct", "whale_long_pct", "fundingRate"]].agg(["mean", "min", "max"]).round(4)
    desc.to_csv(TBL / "feature_distribution_by_symbol.csv")

    # ============ (A) literal 50% quadrants
    masks_A = {
        "Q1 개미롱(>50%) + 고래숏(<50%)": f.quad_abs == "Q1_개미롱_고래숏",
        "Q2 개미숏(<50%) + 고래롱(>50%)": f.quad_abs == "Q2_개미숏_고래롱",
        "Q3 개미롱 + 고래롱": f.quad_abs == "Q3_둘다롱",
        "Q4 개미숏 + 고래숏": f.quad_abs == "Q4_둘다숏",
    }
    A_abs = table_from_masks(an, masks_A)
    A_abs.to_csv(TBL / "A_quad_abs_50pct.csv", index=False)

    # ============ (A') relative quadrants
    masks_Ar = {
        "R1 개미>평균롱 · 고래<평균롱": f.quad_rel == "R1_개미>평균_고래<평균",
        "R2 개미<평균롱 · 고래>평균롱": f.quad_rel == "R2_개미<평균_고래>평균",
        "R3 둘다 >평균": f.quad_rel == "R3_둘다>평균",
        "R4 둘다 <평균": f.quad_rel == "R4_둘다<평균",
    }
    A_rel = table_from_masks(an, masks_Ar)
    A_rel.to_csv(TBL / "A_quad_rel_trailing168h.csv", index=False)

    # ============ (A'') extreme filters (single)
    masks_E = {
        "개미 롱비율 > 65%": f.acct_long_pct > 65,
        "개미 롱비율 > 70%": f.acct_long_pct > 70,
        "개미 롱비율 > 75%": f.acct_long_pct > 75,
        "개미 롱비율 ≤ 65%": f.acct_long_pct <= 65,
        "개미 롱비율 ≤ 70%": f.acct_long_pct <= 70,
        "고래 롱비율 < 45%": f.whale_long_pct < 45,
        "고래 롱비율 < 47%": f.whale_long_pct < 47,
        "고래 롱비율 ≥ 47%": f.whale_long_pct >= 47,
        "고래 롱비율 > 49%": f.whale_long_pct > 49,
        "개미>75% & 고래<45% (극단 개미롱·고래숏)": (f.acct_long_pct > 75) & (f.whale_long_pct < 45),
        "개미≤70% & 고래≥47% (개미 덜롱·고래 더롱)": (f.acct_long_pct <= 70) & (f.whale_long_pct >= 47),
        "개미>70% & 고래<47%": (f.acct_long_pct > 70) & (f.whale_long_pct < 47),
        "개미≤70% & 고래<47%": (f.acct_long_pct <= 70) & (f.whale_long_pct < 47),
        "개미>70% & 고래≥47%": (f.acct_long_pct > 70) & (f.whale_long_pct >= 47),
        # relative extreme
        "개미 rel > +2σ(트레일링)": f.acct_rel > f.groupby("sym").acct_rel.transform(lambda s: s.rolling(168, min_periods=48).std()) * 2,
        "개미 rel < -2σ(트레일링)": f.acct_rel < -f.groupby("sym").acct_rel.transform(lambda s: s.rolling(168, min_periods=48).std()) * 2,
    }
    A_ext = table_from_masks(an, masks_E)
    A_ext.to_csv(TBL / "A_extreme_filters.csv", index=False)

    # ============ (B) combos: quadrant × state × funding
    def combo_table(quad_col, min_n=30, prefix="B"):
        rows = []
        qs = [q for q in f[quad_col].unique() if q]
        for q in qs:
            for st in ["P↑OI↑", "P↑OI↓", "P↓OI↑", "P↓OI↓"]:
                for fu in ["음수(<0)", "양수(<0.01%)", "상한(0.01%)"]:
                    mask = (f[quad_col] == q) & (f.state == st) & (f.fund == fu)
                    if mask.sum() < min_n:
                        continue
                    r = {"quad": q, "state": st, "fund": fu, "label": f"{q} | {st} | {fu}"}
                    r.update(summarize(an, mask, None))
                    r["_mask"] = mask
                    rows.append(r)
        df = pd.DataFrame(rows)
        return df

    B_abs = combo_table("quad_abs", 30)
    B_rel = combo_table("quad_rel", 30)
    B_abs.drop(columns=["_mask"]).to_csv(TBL / "B_combos_abs_quad.csv", index=False)
    B_rel.drop(columns=["_mask"]).to_csv(TBL / "B_combos_rel_quad.csv", index=False)

    # ============ (C) validation for interesting combos
    def validate(df, name):
        out = []
        for _, row in df.iterrows():
            mask = row["_mask"]
            rec = {"label": row["label"], "N_4h": int(row["4h_N"]),
                   "N_24h": int(an.mask_stats(mask, "24h")["N"])}
            for h in ("4h", "24h"):
                st = an.mask_stats(mask, h)
                p_shift = an.shift_pvalue(mask, h)
                rec[f"{h}_mean"] = st["mean"]
                rec[f"{h}_win"] = st["win"]
                rec[f"{h}_diff"] = st["diff"]
                rec[f"{h}_diff_ci_lo"], rec[f"{h}_diff_ci_hi"] = st["diff_ci"]
                rec[f"{h}_excess"] = st["excess_mean"]
                rec[f"{h}_excess_ci_lo"], rec[f"{h}_excess_ci_hi"] = st["excess_ci"]
                rec[f"{h}_coins_pos"] = f"{st['coins_pos']}/{st['coins_tot']}"
                rec[f"{h}_coin_sign_p"] = st["coin_sign_p"]
                rec[f"{h}_split"] = f"{st['split_first']*100:+.2f}% / {st['split_second']*100:+.2f}%"
                rec[f"{h}_n_episodes"] = st["n_episodes"]
                rec[f"{h}_mean_ex_worst_ep"] = st.get("mean_ex_worst", np.nan)
                rec[f"{h}_worst_ep_mean"] = st.get("worst_episode_mean", np.nan)
                rec[f"{h}_shift_p"] = p_shift
                rec[f"{h}_shift_p_bonf"] = min(1.0, p_shift * len(df)) if np.isfinite(p_shift) else np.nan
                # 시장 최악 72h 창 제외 민감도
                exc = an.mask_stats(mask & (~f["_crash"]), h)
                rec[f"{h}_excrash_N"] = exc["N"]
                rec[f"{h}_excrash_mean"] = exc.get("mean", np.nan)
                rec[f"{h}_excrash_win"] = exc.get("win", np.nan)
            out.append(rec)
        return pd.DataFrame(out)

    # 상위/하위 후보: 4h·24h 평균 기준 상·하위 8개씩 + 주요 개별
    for B, nm in [(B_abs, "abs"), (B_rel, "rel")]:
        top = pd.concat([B.sort_values("4h_mean", ascending=False).head(8),
                         B.sort_values("4h_mean").head(8),
                         B.sort_values("24h_mean", ascending=False).head(8),
                         B.sort_values("24h_mean").head(8)]).drop_duplicates(subset="label")
        V = validate(top, nm)
        V.to_csv(TBL / f"C_validation_{nm}.csv", index=False)

    # full validation for all rel combos (for the report's multiple-testing accounting)
    V_all_rel = validate(B_rel, "rel_all")
    V_all_rel.to_csv(TBL / "C_validation_rel_all.csv", index=False)
    V_all_abs = validate(B_abs, "abs_all")
    V_all_abs.to_csv(TBL / "C_validation_abs_all.csv", index=False)

    # ============ (B2) marginals and the validated group tables
    def mask_table_validate(masks, fname):
        rows = []
        for name, mask in masks.items():
            r = {"label": name, "_mask": mask}
            for h in ("4h", "24h"):
                st = an.mask_stats(mask, h)
                r[f"{h}_N"] = st["N"]
                if st["N"] > 0:
                    r[f"{h}_win"] = st["win"]
                    r[f"{h}_mean"] = st["mean"]
                    r[f"{h}_diff"] = st["diff"]
                    r[f"{h}_diff_ci_lo"], r[f"{h}_diff_ci_hi"] = st["diff_ci"]
                    r[f"{h}_excess"] = st["excess_mean"]
                    r[f"{h}_excess_ci_lo"], r[f"{h}_excess_ci_hi"] = st["excess_ci"]
                    r[f"{h}_coins_pos"] = f"{st['coins_pos']}/{st['coins_tot']}"
                    r[f"{h}_split"] = f"{st['split_first']*100:+.2f}% / {st['split_second']*100:+.2f}%"
                    r[f"{h}_n_episodes"] = st["n_episodes"]
                    r[f"{h}_mean_ex_worst_ep"] = st.get("mean_ex_worst", np.nan)
            rows.append(r)
        df = pd.DataFrame(rows)
        V = validate(df, fname)
        V.to_csv(TBL / fname, index=False)
        return V

    # A(절대 50%)·A(상대)·A(극단필터) 테이블도 검정 포함으로 저장
    mask_table_validate(masks_A, "A_quad_abs_50pct_validated.csv")
    mask_table_validate(masks_Ar, "A_quad_rel_trailing168h_validated.csv")
    mask_table_validate(masks_E, "A_extreme_filters_validated.csv")

    # 주변(marginal) 분해
    masks_state_fund = {f"{st} | {fu}": (f.state == st) & (f.fund == fu)
                        for st in ["P↑OI↑", "P↑OI↓", "P↓OI↑", "P↓OI↓"]
                        for fu in ["음수(<0)", "양수(<0.01%)", "상한(0.01%)"]}
    masks_quad_state = {f"{q[:2]} | {st}": (f.quad_rel == q) & (f.state == st)
                        for q in ["R1_개미>평균_고래<평균", "R2_개미<평균_고래>평균", "R3_둘다>평균", "R4_둘다<평균"]
                        for st in ["P↑OI↑", "P↑OI↓", "P↓OI↑", "P↓OI↓"]}
    masks_quad_fund = {f"{q[:2]} | {fu}": (f.quad_rel == q) & (f.fund == fu)
                       for q in ["R1_개미>평균_고래<평균", "R2_개미<평균_고래>평균", "R3_둘다>평균", "R4_둘다<평균"]
                       for fu in ["음수(<0)", "양수(<0.01%)", "상한(0.01%)"]}
    mask_table_validate(masks_state_fund, "D_marginal_state_x_fund.csv")
    mask_table_validate(masks_quad_state, "D_marginal_quad_rel_x_state.csv")
    mask_table_validate(masks_quad_fund, "D_marginal_quad_rel_x_fund.csv")

    # ============ single-feature decile monotonicity (block-bootstrapped spread)
    dec_rows = []
    for col, label in [("acct_long_pct", "개미 롱비율(절대 %)"), ("acct_rel", "개미 rel(트레일링 편차)"),
                       ("whale_long_pct", "고래 롱비율(절대 %)"), ("whale_rel", "고래 rel(트레일링 편차)"),
                       ("oi_chg_24h", "OI 24h 변화율"), ("px_chg_24h", "가격 24h 변화율"), ("fundingRate", "펀딩비")]:
        try:
            q = pd.qcut(f[col], 10, labels=False, duplicates="drop")
        except ValueError:
            continue
        hi = q == q.max()
        lo = q == q.min()
        m_hi = f[col] >= f[col].quantile(0.9)
        m_lo = f[col] <= f[col].quantile(0.1)
        for h in ("4h", "24h"):
            sh = an.mask_stats(m_hi, h)
            sl = an.mask_stats(m_lo, h)
            spread = sh["mean"] - sl["mean"]
            dec_rows.append(dict(feature=label, horizon=h,
                                 top_decile_mean=sh["mean"], top_decile_win=sh["win"], top_N=sh["N"],
                                 top_diff_vs_base=sh["diff"], top_diff_ci_lo=sh["diff_ci"][0], top_diff_ci_hi=sh["diff_ci"][1],
                                 bottom_decile_mean=sl["mean"], bottom_decile_win=sl["win"], bottom_N=sl["N"],
                                 bottom_diff_vs_base=sl["diff"], bottom_diff_ci_lo=sl["diff_ci"][0], bottom_diff_ci_hi=sl["diff_ci"][1],
                                 spread=spread))
    dec = pd.DataFrame(dec_rows)
    dec.to_csv(TBL / "C_feature_deciles.csv", index=False)

    # ============ correlation (naive) feature vs forward returns
    corr_rows = []
    for col in ["acct_long_pct", "acct_rel", "whale_long_pct", "whale_rel", "oi_chg_24h", "px_chg_24h", "fundingRate", "ret_4h_past"]:
        corr_rows.append(dict(feature=col,
                              corr_ret4=f[col].corr(f.ret_4h),
                              corr_ret24=f[col].corr(f.ret_24h),
                              corr_contemp_1h=f[col].corr(f.px_chg_1h),
                              corr_past_4h=f[col].corr(f.ret_4h_past)))
    pd.DataFrame(corr_rows).to_csv(TBL / "C_feature_correlations.csv", index=False)

    # ============ save summary json (selected scalars)
    def rec_val(x):
        if isinstance(x, (np.floating, np.integer)):
            return x.item()
        if isinstance(x, tuple):
            return [rec_val(v) for v in x]
        if isinstance(x, dict):
            return {k: rec_val(v) for k, v in x.items()}
        return x
    summary["n_combos_abs"] = int(len(B_abs))
    summary["n_combos_rel"] = int(len(B_rel))
    (RES / "summary.json").write_text(json.dumps(rec_val(summary), ensure_ascii=False, indent=2, default=str))
    print(json.dumps(rec_val(summary), ensure_ascii=False, indent=2, default=str))
    print("\nA_abs:\n", A_abs[["group", "4h_N", "4h_win", "4h_mean", "24h_N", "24h_win", "24h_mean"]].round(4).to_string(index=False))
    print("\nA_rel:\n", A_rel[["group", "4h_N", "4h_win", "4h_mean", "24h_N", "24h_win", "24h_mean"]].round(4).to_string(index=False))
    print("\nA_ext:\n", A_ext[["group", "4h_N", "4h_win", "4h_mean", "24h_N", "24h_win", "24h_mean"]].round(4).to_string(index=False))
    print("\ndeciles:\n", dec.round(4).to_string(index=False))
    print("\ncorr:\n", pd.DataFrame(corr_rows).round(4).to_string(index=False))


if __name__ == "__main__":
    main()
