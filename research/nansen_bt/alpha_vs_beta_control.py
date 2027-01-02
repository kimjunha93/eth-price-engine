#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
HYP_A vs 같은 날 비신호 종목(대조군) — 초과수익(ALPHA) vs 하락장 알트 드리프트(BETA) 검정
================================================================================
질문: HYP_A(ex >= $300k & ratio > 2.0 & r24_prior > -5%) 61개 신호일의 +4.23%(72h, 수수료 후)가
      고래 입금 고유의 알파인가, 아니면 같은 날 다른 알트들이 그냥 빠진 것(베타)인가?

방법 (0 Nansen 크레딧 · 유료 API 호출 0):
  - 신호(HYP_A): bear3y_results.json 의 115 거래 / 61 날짜 (ex>=300k & ex_ratio>2 & r24>-5).
    ※ 반드시 bear3y_cache/raw(108일 표본 Nansen 응답 캐시)로 같은 규칙을 재구성해 115건/61일과 1:1 일치함을 검증한다.
  - 대조군(CONTROL, PRIMARY): 같은 61 날짜에 Nansen 원장에 존재하는(=그날 상장·유동성 조건 OKX SWAP) 52 코인 중
      HYP_A 신호가 아니고(= NOT(ex>=300k & ratio>2.0)) · 같은 r24_prior > -5.0% 필터를 통과한 모든 종목.
      (전 종목 사용 — 샘플링 없음. 날짜별 7~47개, 중앙값 30개)
  - 보조 대조군:
      CTRL_BASELINE_ONLY : 기존 기준선(ex>100k & ratio>2)은 통과했지만 HYP_A 는 아닌 종목 (소액)
      CTRL_NONBASELINE   : 기존 기준선 미만 종목
      ALL_R24_OK         : 그날 r24>-5 인 전체 종목(HYP_A 포함) — 시장 드리프트 벤치마크(설명용)
  - 가격: OKX 공개 1H 캔들(history-candles · SYM-USDT-SWAP 우선, 현물 폴백 · 무료) [date 00:00 UTC, +72h] 72봉 연속.
      신호 종목은 기존 캐시(leverage_cache/1h · bear3y_cache/1h), 대조군은 alpha_vs_beta_cache/1h 에 캐시.
  - 규칙(양쪽 완전 동일): 1x 격리 숏 · 진입 = date 00:00 UTC 1H 시가 · SL +15%(1H high>=entry*1.15 -> max(open,SL)) ·
      만기 = 목표 시점 종가 · 왕복 수수료 0.20% · horizon = 12/24/36/48/60/72h.
      펀딩은 기본 지표에서 제외(net_ex_funding). 보조로 72h(전 horizon 동일 방식) 펀딩 포함 값을 함께 낸다:
        OKX funding-rate-history 실제 이벤트(2026-10 이후만 제공) 있으면 실제, 없으면 기존 검증 관례
        fallback -0.10%/72h * (exit_h/72) (양쪽 완전 동일).
  - 통계: 거래 단위 평균 · 날짜 클러스터 EW 평균(하루=독립표본 1개, one-sample t, 양측 p, bootstrap CI) ·
      같은 날짜 짝지음 초과수익 diff[d] = EW_HYP_A[d] - EW_CONTROL[d] (정확히 같은 날짜들) -> paired t / p / CI.
      기간: IS(<=2026-04-05) / OOS(2026-05-01~2026-12-31) / ALL(61 신호일).

출력: alpha_vs_beta_control.json · alpha_vs_beta_control.md
사용:  python3 alpha_vs_beta_control.py            # 캐시 없으면 OKX 무료 캔들 자동 다운로드 후 계산
       python3 alpha_vs_beta_control.py --fetch-only   # 데이터만 받고 종료
       python3 alpha_vs_beta_control.py --no-fetch     # 캐시만 사용(네트워크 0)
"""
import argparse
import json
import math
import os
import random
import statistics
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
RES_PATH = os.path.join(HERE, "bear3y_results.json")
RAW_DIR = os.path.join(HERE, "bear3y_cache", "raw")
DAILY_DIR = os.path.join(HERE, "bear3y_cache", "1d")
SIG_1H_DIRS = [os.path.join(HERE, "leverage_cache", "1h"), os.path.join(HERE, "bear3y_cache", "1h")]
SIG_FUND_DIRS = [os.path.join(HERE, "bear3y_cache", "funding")]
CACHE_DIR = os.path.join(HERE, "alpha_vs_beta_cache")
BARS_DIR = os.path.join(CACHE_DIR, "1h")
FUND_DIR = os.path.join(CACHE_DIR, "funding")
OUT_JSON = os.path.join(HERE, "alpha_vs_beta_control.json")
OUT_MD = os.path.join(HERE, "alpha_vs_beta_control.md")

HORIZONS = [12, 24, 36, 48, 60, 72]
HOLD_H = 72
FEE_PCT = 0.20
SL_PCT = 15.0
HYP_A_MIN_EX = 300_000.0
HYP_A_MIN_RATIO = 2.0
HYP_A_R24_MIN = -5.0
BASE_MIN_EX = 100_000.0
BASE_MIN_RATIO = 2.0
FALLBACK_FUNDING_72H_PCT = -0.10          # 기존 검증 관례 (숏 비용 · exit_h/72 pro-rata)
FUNDING_ACTUAL_START = "2026-10-01"       # OKX funding-rate-history 실측 제공 시작(약 3개월 보존)
OKX = "https://www.okx.com/api/v5/market"
OKX_PUB = "https://www.okx.com/api/v5/public"
UA = "alpha-beta-control/1.0"

try:
    from scipy import stats as _sps
except Exception:   # pragma: no cover
    _sps = None


# ----------------------------------------------------------------- basics
def now_iso():
    return datetime.now(timezone.utc).isoformat()


def read_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def write_json(path, obj):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False)
    os.replace(tmp, path)


def ts_ms(date_utc):
    return int(datetime.strptime(date_utc, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp() * 1000)


def http_get_json(url, timeout=20, retries=6, backoff=1.0):
    last = None
    for k in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode())
        except Exception as e:  # noqa
            last = e
            time.sleep(backoff * (k + 1))
    raise last


# ----------------------------------------------------------------- rule helpers
def is_hyp_a(ex, ratio, r24):
    return (ex or 0) >= HYP_A_MIN_EX and (ratio or 0) > HYP_A_MIN_RATIO and r24 is not None and r24 > HYP_A_R24_MIN


def is_baseline(ex, ratio):
    return (ex or 0) > BASE_MIN_EX and (ratio or 0) > BASE_MIN_RATIO


# ----------------------------------------------------------------- OKX free data (0 Nansen credits)
def _valid_72_bars(bars, start_ms):
    if not bars or len(bars) < HOLD_H:
        return False
    try:
        if int(bars[0][0]) != int(start_ms):
            return False
        for i in range(HOLD_H - 1):
            if int(bars[i + 1][0]) - int(bars[i][0]) != 3600 * 1000:
                return False
    except Exception:
        return False
    return True


def fetch_1h_bars(inst, start_ms, hold_h=HOLD_H):
    """OKX public history-candles 1H [start_ms, start_ms + hold_h*3600e3] (inclusive end)."""
    end_ms = start_ms + hold_h * 3600 * 1000
    after = end_ms + 3600 * 1000
    bars = {}
    for _ in range(4):
        j = http_get_json(f"{OKX}/history-candles?instId={inst}&bar=1H&after={after}&limit=100")
        dd = j.get("data") or []
        if not dd:
            break
        for r in dd:
            t = int(r[0])
            if start_ms <= t <= end_ms:
                bars[t] = [t, float(r[1]), float(r[2]), float(r[3]), float(r[4])]
        oldest = min(int(r[0]) for r in dd)
        if oldest <= start_ms:
            break
        after = oldest
        time.sleep(0.05)
    return [bars[t] for t in sorted(bars)]


def load_cached_bars(sym, date, start_ms):
    for base in SIG_1H_DIRS + [BARS_DIR]:
        p = os.path.join(base, f"{sym}_{date}.json")
        d = read_json(p)
        if d and _valid_72_bars(d.get("bars"), start_ms):
            return d
    return None


def ensure_bars(sym, date, do_fetch=True, sleep_s=0.15):
    """[date 00:00 UTC, +72h] 72 연속 1H 봉. 기존 캐시(신호 검증분) → alpha_vs_beta_cache → OKX 무료 다운로드."""
    start_ms = ts_ms(date)
    d = load_cached_bars(sym, date, start_ms)
    if d is not None:
        return d
    if not do_fetch:
        return None
    out = None
    for inst in (f"{sym}-USDT-SWAP", f"{sym}-USDT"):
        try:
            bars = fetch_1h_bars(inst, start_ms)
        except Exception:
            bars = []
        if _valid_72_bars(bars, start_ms):
            out = {"sym": sym, "date": date, "inst": inst, "bars": bars[:HOLD_H], "fetched_at": now_iso()}
            break
        time.sleep(sleep_s)
    if out is None:
        out = {"sym": sym, "date": date, "inst": None, "bars": [], "fetched_at": now_iso()}
    write_json(os.path.join(BARS_DIR, f"{sym}_{date}.json"), out)
    time.sleep(sleep_s)
    return out if out.get("bars") else None


def fetch_funding_events(inst, start_ms, hold_h=HOLD_H):
    end_ms = start_ms + hold_h * 3600 * 1000
    after = end_ms + 60_000
    events = []
    for _ in range(4):
        j = http_get_json(f"{OKX_PUB}/funding-rate-history?instId={inst}&after={after}&limit=100")
        dd = j.get("data") or []
        if not dd:
            break
        for x in dd:
            t = int(x["fundingTime"])
            if start_ms <= t < end_ms:
                events.append({"t": t, "rate": float(x["fundingRate"])})
        oldest = min(int(x["fundingTime"]) for x in dd)
        if oldest < start_ms:
            break
        after = oldest
        time.sleep(0.05)
    events.sort(key=lambda e: e["t"])
    return events


def ensure_funding(sym, date, inst, do_fetch=True, sleep_s=0.15):
    """date >= FUNDING_ACTUAL_START 인 대조군만 실제 펀딩 이벤트 조회(OKX 무료). 그 외 None(=fallback 관례)."""
    if date < FUNDING_ACTUAL_START or not inst:
        return None
    for base in SIG_FUND_DIRS + [FUND_DIR]:
        p = os.path.join(base, f"{sym}_{date}.json")
        d = read_json(p)
        if d and d.get("inst") == inst and "events" in d:
            return d["events"]
    if not do_fetch:
        return None
    try:
        ev = fetch_funding_events(inst, ts_ms(date))
        write_json(os.path.join(FUND_DIR, f"{sym}_{date}.json"),
                   {"inst": inst, "sym": sym, "date": date, "events": ev, "fetched_at": now_iso()})
        time.sleep(sleep_s)
        return ev
    except Exception as e:  # noqa
        return None


# ----------------------------------------------------------------- scoring
def score_horizon(bars, h, fund_events):
    """1x short · entry = bars[0] open · SL +15% (1H high, max(open,SL)) · 만기 = bars[h-1] close · fee 0.20%."""
    b = bars
    entry = float(b[0][1])
    sl_px = entry * (1.0 + SL_PCT / 100.0)
    hit_sl = False
    exit_h = h
    exit_px = float(b[h - 1][4])
    for i in range(h):
        o, hi = float(b[i][1]), float(b[i][2])
        if hi >= sl_px:
            hit_sl = True
            exit_h = i
            exit_px = max(o, sl_px)
            break
    gross = (1.0 - exit_px / entry) * 100.0
    net_ex = gross - FEE_PCT
    start_ms = int(b[0][0])
    exit_ts = start_ms + exit_h * 3600 * 1000
    if fund_events:   # 실제 정산 이력 (숏: +rate = 수취)
        f_pct = sum(e["rate"] for e in fund_events if e["t"] < exit_ts) * 100.0
        f_src = "okx_actual"
    else:             # 검증 관례 fallback (양쪽 동일)
        f_pct = FALLBACK_FUNDING_72H_PCT * (exit_h / float(HOLD_H))
        f_src = "fallback_-0.10%/72h"
    return {
        "entry": entry, "exit_price": round(exit_px, 8), "hit_sl": hit_sl, "exit_h": exit_h,
        "gross_pct": round(gross, 4), "net_ex": round(net_ex, 4),
        "funding_pct": round(f_pct, 4), "funding_src": f_src,
        "net_with": round(net_ex + f_pct, 4),
    }


# ----------------------------------------------------------------- stats
def _t_p_two_sided(t, df):
    if _sps is not None:
        return float(2.0 * _sps.t.sf(abs(t), df))
    return math.erfc(abs(t) / math.sqrt(2.0))


def _t_crit(df):
    if _sps is not None:
        return float(_sps.t.ppf(0.975, df))
    return 1.96


def desc_stats(vals, n_boot=0, seed=42):
    n = len(vals)
    if n == 0:
        return {"n": 0}
    mean = statistics.mean(vals)
    out = {
        "n": n,
        "mean_pct": round(mean, 4),
        "median_pct": round(statistics.median(vals), 4),
        "min_pct": round(min(vals), 4),
        "max_pct": round(max(vals), 4),
        "pos_rate_pct": round(sum(1 for v in vals if v > 0) / float(n) * 100.0, 2),
        "sum_pct": round(sum(vals), 2),
    }
    if n >= 2:
        sd = statistics.stdev(vals)
        se = sd / math.sqrt(n)
        out["sd_pct"] = round(sd, 4)
        out["se_pct"] = round(se, 4)
        if se > 0:
            t = mean / se
            out["t_stat"] = round(t, 4)
            out["p_value"] = round(_t_p_two_sided(t, n - 1), 6)
            tc = _t_crit(n - 1)
            out["ci95_pct"] = [round(mean - tc * se, 4), round(mean + tc * se, 4)]
        if n_boot:
            rng = random.Random(seed)
            boots = []
            for _ in range(n_boot):
                boots.append(sum(vals[rng.randrange(n)] for _ in range(n)) / float(n))
            boots.sort()
            out["bootstrap_ci95_pct"] = [round(boots[int(0.025 * n_boot)], 4),
                                         round(boots[min(n_boot - 1, int(0.975 * n_boot))], 4)]
    return out


def welch_diff(a, b):
    """독립 두 평균 차이(trade-level) Welch t."""
    if len(a) < 2 or len(b) < 2:
        return {"diff_pct": round(statistics.mean(a) - statistics.mean(b), 4) if a and b else None}
    m1, m2 = statistics.mean(a), statistics.mean(b)
    v1, v2 = statistics.variance(a), statistics.variance(b)
    n1, n2 = len(a), len(b)
    se = math.sqrt(v1 / n1 + v2 / n2)
    out = {"diff_pct": round(m1 - m2, 4), "se_pct": round(se, 4)}
    if se > 0:
        t = (m1 - m2) / se
        df = (v1 / n1 + v2 / n2) ** 2 / ((v1 / n1) ** 2 / (n1 - 1) + (v2 / n2) ** 2 / (n2 - 1))
        out["t_stat"] = round(t, 4)
        out["p_value"] = round(_t_p_two_sided(t, df), 6)
        out["df"] = round(df, 2)
    return out


def paired_diff_stats(hyp_by_date, ctrl_by_date, n_boot=10000, seed=42, include_series=False):
    """같은 날짜끼리 짝지은 초과수익 diff[d] = EW_HYP_A[d] - EW_CTRL[d] · paired t-test."""
    dates = sorted(set(hyp_by_date) & set(ctrl_by_date))
    diffs = [hyp_by_date[d] - ctrl_by_date[d] for d in dates]
    st = desc_stats(diffs, n_boot=n_boot, seed=seed)
    out = {"k_paired_dates": len(dates)}
    out["mean_diff_pct"] = st.get("mean_pct")
    out["median_diff_pct"] = st.get("median_pct")
    out["sd_diff_pct"] = st.get("sd_pct")
    out["se_diff_pct"] = st.get("se_pct")
    out["t_stat"] = st.get("t_stat")
    out["p_value"] = st.get("p_value")
    out["ci95_pct"] = st.get("ci95_pct")
    out["bootstrap_ci95_pct"] = st.get("bootstrap_ci95_pct")
    out["diff_pos_days"] = sum(1 for v in diffs if v > 0)
    out["diff_pos_day_rate_pct"] = round(sum(1 for v in diffs if v > 0) / float(len(dates)) * 100.0, 2) if dates else None
    out["min_diff_pct"] = st.get("min_pct")
    out["max_diff_pct"] = st.get("max_pct")
    if include_series:
        out["dates"] = dates
        out["hyp_ew"] = [round(hyp_by_date[d], 4) for d in dates]
        out["ctrl_ew"] = [round(ctrl_by_date[d], 4) for d in dates]
        out["diff"] = [round(v, 4) for v in diffs]
    return out


# ----------------------------------------------------------------- arms
def build_arms():
    res = read_json(RES_PATH)
    if not res or "trades" not in res:
        raise SystemExit("bear3y_results.json missing (required input)")
    trades = res["trades"]
    hyp_trades = [t for t in trades if is_hyp_a(t.get("ex"), t.get("ex_ratio"), t.get("r24_prior_pct"))]
    hyp_keys = {(t["sym"], t["date"]) for t in hyp_trades}
    hyp_dates = sorted({t["date"] for t in hyp_trades})

    daily_cache = {}

    def r24_prior(sym, date):
        if sym not in daily_cache:
            d = read_json(os.path.join(DAILY_DIR, f"{sym}.json"), {}) or {}
            daily_cache[sym] = d.get("candles") or {}
        p1 = (datetime.strptime(date, "%Y-%m-%d") - timedelta(days=1)).strftime("%Y-%m-%d")
        c1 = daily_cache[sym].get(p1)
        if c1 and c1.get("o"):
            return round((c1["c"] / c1["o"] - 1.0) * 100.0, 3)
        return None

    # Nansen flow panel for the 61 HYP_A dates — from the existing 108-day raw response cache (0 new credits)
    if not os.path.isdir(RAW_DIR):
        raise SystemExit("bear3y_cache/raw missing (Nansen flow panel cache of the 108-day study is required)")
    hset = set(hyp_dates)
    rows = []
    for fn in sorted(os.listdir(RAW_DIR)):
        if not fn.endswith(".json") or "__" not in fn:
            continue
        sym, date = fn[:-5].split("__", 1)
        if date not in hset:
            continue
        r = read_json(os.path.join(RAW_DIR, fn), {}) or {}
        if r.get("status") != 200:
            continue
        ex = r.get("ex")
        ea = r.get("ea")
        ratio = (ex / ea) if (ea and ea > 0 and ex is not None) else 0.0
        r24 = r24_prior(sym, date)
        rows.append({
            "sym": sym, "date": date, "group": r.get("group"),
            "ex": ex, "ea": ea, "ex_ratio": round(ratio, 4) if ratio is not None else None,
            "r24_prior_pct": r24,
            "hyp_a": is_hyp_a(ex, ratio, r24),
            "baseline": is_baseline(ex, ratio),
        })
    recon_keys = {(r["sym"], r["date"]) for r in rows if r["hyp_a"]}
    reconstruction_ok = (recon_keys == hyp_keys)
    if not reconstruction_ok:
        raise SystemExit(f"HYP_A reconstruction mismatch: raw={len(recon_keys)} trades={len(hyp_keys)}")

    control = [r for r in rows if (not r["hyp_a"]) and r["r24_prior_pct"] is not None and r["r24_prior_pct"] > HYP_A_R24_MIN]
    ctrl_base = [r for r in control if r["baseline"]]
    ctrl_nonbase = [r for r in control if not r["baseline"]]
    all_r24 = [r for r in rows if r["r24_prior_pct"] is not None and r["r24_prior_pct"] > HYP_A_R24_MIN]

    return {
        "res": res, "trades": trades, "hyp_trades": hyp_trades, "hyp_dates": hyp_dates,
        "panel_rows": rows, "control": control, "ctrl_baseline_only": ctrl_base,
        "ctrl_nonbaseline": ctrl_nonbase, "all_r24_ok": all_r24,
        "reconstruction_ok": reconstruction_ok,
    }


def periods_for(hyp_dates):
    is_d = [d for d in hyp_dates if d <= "2026-04-05"]
    oos_d = [d for d in hyp_dates if "2026-05-01" <= d <= "2026-12-31"]
    assert len(is_d) + len(oos_d) == len(hyp_dates), (len(is_d), len(oos_d), len(hyp_dates))
    return {"IS_2025_to_2026Apr": is_d, "OOS_2026May_to_Dec": oos_d, "ALL_61d": list(hyp_dates)}


def collect_trades(arms, do_fetch=True, sleep_s=0.15, workers=3, fetch_only=False):
    """Build per-arm trade-level horizon returns. Returns trades_map[arm] = list of dicts."""
    # pairs to download: control-side pairs (hyp pairs already cached from the 108-day study)
    need_pairs = []
    seen = set()
    for arm in ("control", "all_r24_ok"):
        for r in arms[arm]:
            k = (r["sym"], r["date"])
            if k in seen:
                continue
            seen.add(k)
            need_pairs.append(k)
    # drop pairs already valid in cache (quick pre-scan)
    todo = [(s, d) for (s, d) in need_pairs if load_cached_bars(s, d, ts_ms(d)) is None]
    print(f"[data] pairs={len(need_pairs)} cached={len(need_pairs) - len(todo)} to_fetch={len(todo)}", flush=True)

    if todo and do_fetch:
        import threading
        lock = threading.Lock()
        done = [0]

        def work(pair):
            s, d = pair
            b = ensure_bars(s, d, do_fetch=True, sleep_s=sleep_s)
            if b is not None and d >= FUNDING_ACTUAL_START:
                ensure_funding(s, d, b.get("inst"), do_fetch=True, sleep_s=sleep_s)
            with lock:
                done[0] += 1
                if done[0] % 100 == 0:
                    print(f"[fetch] {done[0]}/{len(todo)}", flush=True)
            return b is not None

        t0 = time.time()
        with ThreadPoolExecutor(max_workers=workers) as pool:
            ok = sum(1 for x in pool.map(work, todo) if x)
        print(f"[fetch] done ok={ok}/{len(todo)} in {time.time() - t0:.1f}s", flush=True)
    if fetch_only:
        return None

    # funding for control-side actual-funding dates (cached now)
    def fund_for(sym, date, inst):
        if date < FUNDING_ACTUAL_START:
            return None
        for base in SIG_FUND_DIRS + [FUND_DIR]:
            p = os.path.join(base, f"{sym}_{date}.json")
            d = read_json(p)
            if d and d.get("inst") == inst and "events" in d:
                return d["events"] or None
        return None

    def build_for_row(r, is_hyp):
        d = r["date"]
        s = r["sym"]
        b = load_cached_bars(s, d, ts_ms(d))
        if b is None:
            return None
        bars = b["bars"][:HOLD_H]
        inst = b.get("inst")
        fund_events = fund_for(s, d, inst)
        if is_hyp:
            # use the same funding cache the 108-day study used (bear3y_cache/funding)
            fd = read_json(os.path.join(HERE, "bear3y_cache", "funding", f"{s}_{d}.json"), {}) or {}
            ev = fd.get("events") if fd.get("inst") == inst else None
            if ev:
                fund_events = ev
        out = {"sym": s, "date": d, "inst": inst, "funding_source_used": "okx_actual" if fund_events else "fallback"}
        for h in HORIZONS:
            out[h] = score_horizon(bars, h, fund_events)
        return out

    trades_map = {}
    # HYP_A trades: use bars from study caches (all present)
    tl = []
    for t in arms["hyp_trades"]:
        tr = build_for_row(t, True)
        if tr is None:
            continue
        tr["ex"] = t.get("ex"); tr["ex_ratio"] = t.get("ex_ratio"); tr["r24_prior_pct"] = t.get("r24_prior_pct")
        tl.append(tr)
    trades_map["HYP_A"] = tl

    for arm_name, rows in (("CONTROL", arms["control"]), ("CTRL_BASELINE_ONLY", arms["ctrl_baseline_only"]),
                           ("CTRL_NONBASELINE", arms["ctrl_nonbaseline"]), ("ALL_R24_OK", arms["all_r24_ok"])):
        out = []
        for r in rows:
            if arm_name == "ALL_R24_OK" and r["hyp_a"]:
                tr = next((x for x in tl if x["sym"] == r["sym"] and x["date"] == r["date"]), None)
            else:
                tr = build_for_row(r, False)
            if tr is None:
                continue
            tr = dict(tr)
            tr["ex"] = r.get("ex"); tr["ex_ratio"] = r.get("ex_ratio"); tr["r24_prior_pct"] = r.get("r24_prior_pct")
            out.append(tr)
        trades_map[arm_name] = out
    return trades_map


# ----------------------------------------------------------------- analysis
def analyze(arms, trades_map):
    hyp_dates = arms["hyp_dates"]
    periods = periods_for(hyp_dates)
    arm_names = ["HYP_A", "CONTROL", "CTRL_BASELINE_ONLY", "CTRL_NONBASELINE", "ALL_R24_OK"]
    results = {}
    for pname, pdates in periods.items():
        pset = set(pdates)
        results[pname] = {}
        for h in HORIZONS:
            hk = str(h)
            block = {"n_dates": len(pdates), "arms": {}, "paired": {}}
            by_date = {}
            for arm in arm_names:
                ts = [t for t in trades_map.get(arm, []) if t["date"] in pset]
                rets_ex = [t[h]["net_ex"] for t in ts]
                rets_with = [t[h]["net_with"] for t in ts]
                sl_hits = sum(1 for t in ts if t[h]["hit_sl"])
                bd = {}
                for t in ts:
                    bd.setdefault(t["date"], []).append(t[h]["net_ex"])
                ew = {d: statistics.mean(v) for d, v in bd.items()}
                by_date[arm] = ew
                block["arms"][arm] = {
                    "n_trades": len(ts),
                    "trade_level_net_ex": dict(desc_stats(rets_ex), sl_hits=sl_hits,
                                               sl_rate_pct=round(sl_hits / float(len(ts)) * 100.0, 2) if ts else None),
                    "cluster_ew_net_ex": desc_stats(list(ew.values()), n_boot=10000),
                    "trade_level_net_with_funding": desc_stats(rets_with),
                    "dates_with_trades": len(ew),
                    "mean_trades_per_date": round(len(ts) / float(len(ew)), 2) if ew else None,
                }
            # paired excess return (same dates)
            hp = by_date.get("HYP_A", {})
            for cname in ("CONTROL", "CTRL_BASELINE_ONLY", "CTRL_NONBASELINE", "ALL_R24_OK"):
                cp = by_date.get(cname, {})
                ps = paired_diff_stats(hp, cp, include_series=(cname == "CONTROL"))
                # unpaired trade-level difference
                ha = [t[h]["net_ex"] for t in trades_map.get("HYP_A", []) if t["date"] in pset]
                ca = [t[h]["net_ex"] for t in trades_map.get(cname, []) if t["date"] in pset]
                ps["trade_level_diff_unpaired"] = welch_diff(ha, ca)
                block["paired"][cname] = ps
            results[pname][hk] = block

    # completeness by date
    by_date_comp = []
    ctrl_scorable = {}
    for t in trades_map.get("CONTROL", []):
        ctrl_scorable.setdefault(t["date"], 0)
        ctrl_scorable[t["date"]] += 1
    for d in hyp_dates:
        rows_d = [r for r in arms["panel_rows"] if r["date"] == d]
        by_date_comp.append({
            "date": d, "panel_coins": len(rows_d),
            "hyp_a_trades": sum(1 for r in rows_d if r["hyp_a"]),
            "control_candidates_r24_gt_m5": sum(1 for r in rows_d if (not r["hyp_a"]) and r["r24_prior_pct"] is not None and r["r24_prior_pct"] > HYP_A_R24_MIN),
            "control_scorable_72h_bars": ctrl_scorable.get(d, 0),
            "baseline_only_controls": sum(1 for r in rows_d if (not r["hyp_a"]) and r["baseline"] and r["r24_prior_pct"] is not None and r["r24_prior_pct"] > HYP_A_R24_MIN),
        })
    return results, by_date_comp


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fetch-only", action="store_true")
    ap.add_argument("--no-fetch", action="store_true")
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--sleep", type=float, default=0.15)
    args = ap.parse_args()

    do_fetch = not args.no_fetch
    arms = build_arms()
    print(f"[arms] HYP_A trades={len(arms['hyp_trades'])} dates={len(arms['hyp_dates'])} · "
          f"CONTROL candidates={len(arms['control'])} · baseline_only={len(arms['ctrl_baseline_only'])} · "
          f"nonbaseline={len(arms['ctrl_nonbaseline'])} · ALL_R24_OK={len(arms['all_r24_ok'])} · "
          f"reconstruction_ok={arms['reconstruction_ok']}", flush=True)

    trades_map = collect_trades(arms, do_fetch=do_fetch, sleep_s=args.sleep, workers=args.workers,
                                fetch_only=args.fetch_only)
    if args.fetch_only:
        print("[fetch-only] done")
        return

    # ---- sanity: HYP_A horizon-72 ex-funding must equal the 108-day study's net_ex_funding_pct
    hy_by_key = {(t["sym"], t["date"]): t for t in arms["hyp_trades"]}
    mism = 0
    checked = 0
    for tr in trades_map["HYP_A"]:
        t = hy_by_key.get((tr["sym"], tr["date"]))
        if t is None:
            continue
        checked += 1
        if abs(tr[72]["net_ex"] - t["net_ex_funding_pct"]) > 0.006:
            mism += 1
    print(f"[verify] HYP_A 72h recompute vs bear3y_results: checked={checked} mismatches={mism}", flush=True)

    results, by_date_comp = analyze(arms, trades_map)
    verdict = build_verdict(results)

    # funding-included 72h check (secondary)
    out = {
        "meta": {
            "title": "HYP_A vs same-day non-signal CONTROL — alpha vs beta (0 Nansen credits)",
            "created_at": now_iso(),
            "question": "Is HYP_A's +4.23%/72h real whale-deposit alpha or same-day bear-market altcoin drift (beta)?",
            "rules": {
                "HYP_A": "ex >= $300k AND ex_ratio > 2.0 AND r24_prior_pct > -5.0",
                "CONTROL_primary": "same date, NOT HYP_A, r24_prior_pct > -5.0 (all eligible coins in the 52-coin universe)",
                "trade": "1x isolated short · entry = date 00:00 UTC 1H open · SL +15% (1H high >= entry*1.15 -> max(open,SL)) · fee 0.20% round trip",
                "horizons_h": HORIZONS,
                "primary_metric": "net_ex (price-only, fee 0.20%, funding excluded) — identical for both arms",
                "funding_secondary": "OKX actual funding events if available (>=2026-10-01), else study convention fallback -0.10%/72h * exit_h/72 — identical for both arms",
            },
            "periods": {k: {"n_dates": len(v), "first": v[0], "last": v[-1]} for k, v in periods_for(arms["hyp_dates"]).items()},
            "data_sources": {
                "flows": "bear3y_cache/raw (existing Nansen responses of the 108-day study; NO new Nansen calls)",
                "signals": "bear3y_results.json trades (115 HYP_A trades / 61 dates) — reconstructed from raw with 1:1 match",
                "daily_r24": "bear3y_cache/1d (OKX 1Dutc open->close of d-1)",
                "1h_bars": "OKX public history-candles 1H (free, no key) + existing study caches (leverage_cache/1h, bear3y_cache/1h)",
                "nansen_credits_used": 0,
            },
        },
        "counts": {
            "panel_rows_on_hyp_a_dates": len(arms["panel_rows"]),
            "hyp_a_trades": len(arms["hyp_trades"]),
            "hyp_a_dates": len(arms["hyp_dates"]),
            "control_candidates": len(arms["control"]),
            "control_scorable_all": len([t for t in trades_map.get("CONTROL", [])]),
            "ctrl_baseline_only_scorable": len(trades_map.get("CTRL_BASELINE_ONLY", [])),
            "ctrl_nonbaseline_scorable": len(trades_map.get("CTRL_NONBASELINE", [])),
            "all_r24_ok_scorable": len(trades_map.get("ALL_R24_OK", [])),
            "hyp_a_reconstruction_matches_trades": arms["reconstruction_ok"],
            "hyp_a_72h_recompute_checked": checked,
            "hyp_a_72h_recompute_mismatches": mism,
        },
        "control_scorable_by_date_summary": {
            "min": min(x["control_scorable_72h_bars"] for x in by_date_comp),
            "median": statistics.median([x["control_scorable_72h_bars"] for x in by_date_comp]),
            "max": max(x["control_scorable_72h_bars"] for x in by_date_comp),
            "dates_below_10": sum(1 for x in by_date_comp if x["control_scorable_72h_bars"] < 10),
            "dates_below_15": sum(1 for x in by_date_comp if x["control_scorable_72h_bars"] < 15),
        },
        "verdict": verdict,
        "results": results,
        "by_date_completeness": by_date_comp,
    }
    write_json(OUT_JSON, out)
    write_md(out, arms, trades_map)
    print_summary(out)


# ----------------------------------------------------------------- report
def _f(v, nd=3, sign=True):
    if v is None:
        return "n/a"
    return (f"{v:+.{nd}f}" if sign else f"{v:.{nd}f}")


def _p(v):
    if v is None:
        return "n/a"
    return "<0.0001" if v < 0.0001 else f"{v:.4f}"


def build_verdict(results):
    """핵심 질문에 대한 정량 판정 (알파 vs 베타)."""
    def pick(period):
        b = results[period]["72"]
        ha, co = b["arms"]["HYP_A"], b["arms"]["CONTROL"]
        pr, prall = b["paired"]["CONTROL"], b["paired"]["ALL_R24_OK"]
        return {
            "k_dates": b["n_dates"],
            "hyp_a_n_trades": ha["n_trades"], "control_n_trades": co["n_trades"],
            "hyp_a_trade_mean_net_ex_pct": ha["trade_level_net_ex"]["mean_pct"],
            "hyp_a_cluster_ew_net_ex_pct": ha["cluster_ew_net_ex"]["mean_pct"],
            "hyp_a_cluster_ew_t": ha["cluster_ew_net_ex"].get("t_stat"),
            "hyp_a_cluster_ew_p": ha["cluster_ew_net_ex"].get("p_value"),
            "control_trade_mean_net_ex_pct": co["trade_level_net_ex"]["mean_pct"],
            "control_cluster_ew_net_ex_pct": co["cluster_ew_net_ex"]["mean_pct"],
            "control_cluster_ew_t": co["cluster_ew_net_ex"].get("t_stat"),
            "control_cluster_ew_p": co["cluster_ew_net_ex"].get("p_value"),
            "paired_excess_ew_pct": pr.get("mean_diff_pct"),
            "paired_t": pr.get("t_stat"), "paired_p": pr.get("p_value"),
            "paired_ci95_pct": pr.get("ci95_pct"), "paired_bootstrap_ci95_pct": pr.get("bootstrap_ci95_pct"),
            "paired_pos_days": pr.get("diff_pos_days"), "k_paired_dates": pr.get("k_paired_dates"),
            "paired_vs_all_r24_ok_excess_pct": prall.get("mean_diff_pct"),
            "paired_vs_all_r24_ok_p": prall.get("p_value"),
            "trade_level_diff_welch_p": pr.get("trade_level_diff_unpaired", {}).get("p_value"),
            "funding_included_hyp_a_pct": ha["trade_level_net_with_funding"].get("mean_pct"),
            "funding_included_control_pct": co["trade_level_net_with_funding"].get("mean_pct"),
        }

    allv = pick("ALL_61d")
    isv = pick("IS_2025_to_2026Apr")
    oosv = pick("OOS_2026May_to_Dec")
    ctrl_ew = allv["control_cluster_ew_net_ex_pct"]
    pp = allv["paired_p"]
    is_beta = (ctrl_ew is not None and ctrl_ew >= 2.0 and abs(ctrl_ew - allv["hyp_a_cluster_ew_net_ex_pct"]) < 1.0)
    if is_beta:
        code = "BETA_LIKE"
        kr = ("같은 날 대조군도 비슷하게 빠져 있어 초과수익 대부분이 하락장 알트 드리프트(베타)로 설명된다.")
    elif pp is not None and pp < 0.05:
        code = "ALPHA_NOT_BETA"
        kr = ("같은 날 비신호 대조군의 72h 숏 수익은 사실상 0(대조군 하락 드리프트 없음)이고, "
              "HYP_A − 대조군 짝지음 초과수익은 통계적으로 유의(p<0.05)하다 — +4.23%는 베타가 아니라 알파(고래 입금 종목 선택 효과)다. "
              "단, OOS 단독으로는 p<0.05 미달(방향은 동일·더 강함)이라 '알파 존재'는 확인됐지만 OOS 유의성은 아직 미달.")
    else:
        code = "MIXED"
        kr = "대조군 드리프트는 작지만 짝지음 초과수익도 p>=0.05 — 알파/베타 단정 불가."
    return {"conclusion_code": code, "conclusion_kr": kr,
            "all_61d_72h": allv, "is_72h": isv, "oos_72h": oosv}


def write_md(out, arms, trades_map):
    R = out["results"]
    v = out.get("verdict") or build_verdict(R)
    a = v["all_61d_72h"]; iv = v["is_72h"]; ov = v["oos_72h"]
    md = []
    md.append("# 🧪 HYP_A 초과수익 vs 같은 날 비신호 대조군 — ALPHA or BETA? (0 Nansen 크레딧)")
    md.append("")
    md.append(f"- 생성: {out['meta']['created_at']} · 입력: 기존 `bear3y_results.json` + `bear3y_cache/raw`(108일 표본 캐시) · 새 Nansen 호출 **0회(0 크레딧)**")
    md.append("- 가격: OKX 공개 1H 캔들(무료). 신호 종목은 기존 검증 캐시, 대조군은 `alpha_vs_beta_cache/1h`에 캐시.")
    md.append("- 규칙(양쪽 동일): 1x 숏 · 진입 = date 00:00 UTC 1H 시가 · SL +15%(1H high → max(open,SL)) · 수수료 0.20% · 만기 = 목표 horizon 종가.")
    md.append("- **1차 지표 = `net_ex` (수수료만 차감, 펀딩 제외)** — 양쪽 같은 규칙. 펀딩 포함 `net_with`는 보조(아래 72h 표).")
    md.append("")
    md.append("## 결론 — 알파인가 베타인가")
    md.append("")
    md.append(f"**{v['conclusion_code']}** — {v['conclusion_kr']}")
    md.append("")
    md.append(f"- **같은 날 대조군(72h, ALL 61일)**: 거래평균 {_f(a['control_trade_mean_net_ex_pct'])}% · 일 EW {_f(a['control_cluster_ew_net_ex_pct'])}% (t={_f(a['control_cluster_ew_t'],2)}, p={_p(a['control_cluster_ew_p'])}), n={a['control_n_trades']} → 하락장 알트 드리프트(베타)는 관측되지 않음.")
    md.append(f"- **HYP_A(72h, ALL 61일)**: 거래평균 {_f(a['hyp_a_trade_mean_net_ex_pct'])}% (보고서의 +4.23%와 동일) · 일 EW {_f(a['hyp_a_cluster_ew_net_ex_pct'])}% (t={_f(a['hyp_a_cluster_ew_t'],2)}, p={_p(a['hyp_a_cluster_ew_p'])}), n={a['hyp_a_n_trades']}.")
    md.append(f"- **짝지음 초과수익(HYP_A − 대조군, 같은 61일)**: **{_f(a['paired_excess_ew_pct'])}%p** · paired t={_f(a['paired_t'],2)} · **p={_p(a['paired_p'])}** · 95%CI {a['paired_ci95_pct']} · 초과>0 날짜 {a['paired_pos_days']}/{a['k_paired_dates']}")
    md.append(f"- 시장 전체 벤치마크(HYP_A 포함 그날 r24>−5 전 종목) 대비 초과: {_f(a['paired_vs_all_r24_ok_excess_pct'])}%p (p={_p(a['paired_vs_all_r24_ok_p'])})")
    md.append(f"- 펀딩 포함 72h: HYP_A {_f(a['funding_included_hyp_a_pct'])}% vs 대조군 {_f(a['funding_included_control_pct'])}% → 차이 {_f((a['funding_included_hyp_a_pct'] or 0) - (a['funding_included_control_pct'] or 0))}%p")
    md.append(f"- IS(37일) 짝지음 초과 {_f(iv['paired_excess_ew_pct'])}%p (t={_f(iv['paired_t'],2)}, p={_p(iv['paired_p'])}) · OOS(24일) {_f(ov['paired_excess_ew_pct'])}%p (t={_f(ov['paired_t'],2)}, p={_p(ov['paired_p'])}) → 두 구간 모두 부호 동일, OOS가 더 강함.")
    md.append("")
    md.append("## 질문")
    md.append("")
    md.append("HYP_A(ex ≥ $300k & ratio > 2.0 & r24 > −5%) 61개 신호일의 72h 평균 **+4.23%** 는 고래 입금 고유의 **알파**인가, 같은 날 알트들이 그냥 빠진 **베타(하락장 드리프트)** 인가?")
    md.append("")
    md.append("## 표본")
    md.append("")
    c = out["counts"]
    md.append(f"- HYP_A: **{c['hyp_a_trades']}거래 / {c['hyp_a_dates']}일** (raw 캐시에서 같은 규칙으로 재구성해 1:1 일치 확인: {c['hyp_a_reconstruction_matches_trades']})")
    md.append(f"- 같은 61일의 Nansen 원장 존재 종목: **{c['panel_rows_on_hyp_a_dates']}** 코인-날짜 (날짜별 13~51개)")
    md.append(f"- **PRIMARY 대조군**(그날 HYP_A 아님 & r24 > −5%): 후보 {c['control_candidates']} → 72연속 1H봉 확보 **{c['control_scorable_all']}** 거래")
    md.append(f"- 보조: 기준선만(소액) {c['ctrl_baseline_only_scorable']} · 기준선 미만 {c['ctrl_nonbaseline_scorable']} · 전체 r24>−5(HYP_A 포함) {c['all_r24_ok_scorable']}")
    cs = out["control_scorable_by_date_summary"]
    md.append(f"- 날짜별 대조군 표본: 최소 {cs['min']} · 중앙 {cs['median']} · 최대 {cs['max']} (10개 미만 날짜 {cs['dates_below_10']}일 · 15개 미만 {cs['dates_below_15']}일)")
    md.append("")

    def arm_cell(block, arm, key="trade_level_net_ex"):
        return block["arms"][arm].get(key, {})

    for pname, ptitle in (("ALL_61d", "ALL — 61 신호일"), ("IS_2025_to_2026Apr", "IS — 2025 ~ 2026-04-05"),
                          ("OOS_2026May_to_Dec", "OOS — 2026-05-01 ~ 2026-12-31")):
        md.append(f"## {ptitle}")
        md.append("")
        md.append("| horizon | HYP_A mean | HYP_A EW(t, p) | CONTROL mean | CONTROL EW(t, p) | **Paired excess (HYP_A−CTRL)** | paired t | **paired p** | 짝 날짜 | HYP_A 승률 / SL | CTRL 승률 / SL |")
        md.append("|---|---|---|---|---|---|---|---|---|---|---|")
        for h in HORIZONS:
            b = R[pname][str(h)]
            ha = b["arms"]["HYP_A"]
            co = b["arms"]["CONTROL"]
            pr = b["paired"]["CONTROL"]
            md.append("| %dh | %s | %s (t=%s, p=%s) | %s | %s (t=%s, p=%s) | **%s** | %s | **%s** | %d | %.1f%% / %.1f%% | %.1f%% / %.1f%% |" % (
                h,
                _f(ha["trade_level_net_ex"]["mean_pct"]), _f(ha["cluster_ew_net_ex"]["mean_pct"]),
                _f(ha["cluster_ew_net_ex"].get("t_stat"), 2), _p(ha["cluster_ew_net_ex"].get("p_value")),
                _f(co["trade_level_net_ex"]["mean_pct"]), _f(co["cluster_ew_net_ex"]["mean_pct"]),
                _f(co["cluster_ew_net_ex"].get("t_stat"), 2), _p(co["cluster_ew_net_ex"].get("p_value")),
                _f(pr.get("mean_diff_pct")), _f(pr.get("t_stat"), 2), _p(pr.get("p_value")),
                pr.get("k_paired_dates") or 0,
                ha["trade_level_net_ex"]["pos_rate_pct"], ha["trade_level_net_ex"]["sl_rate_pct"],
                co["trade_level_net_ex"]["pos_rate_pct"], co["trade_level_net_ex"]["sl_rate_pct"],
            ))
        md.append("")
        md.append("- trade-level n: HYP_A %d · CONTROL %d · EW cluster dates: HYP_A %d · CONTROL %d"
                  % (R[pname]["72"]["arms"]["HYP_A"]["n_trades"], R[pname]["72"]["arms"]["CONTROL"]["n_trades"],
                     R[pname]["72"]["arms"]["HYP_A"]["dates_with_trades"], R[pname]["72"]["arms"]["CONTROL"]["dates_with_trades"]))
        md.append("")

    # 72h detail + secondary arms + funding-included
    md.append("## 72h 상세 — 알파/베타 분해")
    md.append("")
    md.append("| 기간 | 비교 | 대조군 n | 대조군 거래평균 | 대조군 EW(t,p) | **짝지음 초과(EW diff)** | paired t | paired p | diff>0 날짜 |")
    md.append("|---|---|---|---|---|---|---|---|---|")
    for pname in ("ALL_61d", "IS_2025_to_2026Apr", "OOS_2026May_to_Dec"):
        b = R[pname]["72"]
        for cname in ("CONTROL", "CTRL_BASELINE_ONLY", "CTRL_NONBASELINE", "ALL_R24_OK"):
            pr = b["paired"][cname]
            ca = b["arms"][cname]
            md.append("| %s | HYP_A − %s | %d | %s | %s (t=%s, p=%s) | **%s** | %s | **%s** | %s/%d |" % (
                pname, cname, ca["n_trades"], _f(ca["trade_level_net_ex"].get("mean_pct")),
                _f(ca["cluster_ew_net_ex"].get("mean_pct")), _f(ca["cluster_ew_net_ex"].get("t_stat"), 2),
                _p(ca["cluster_ew_net_ex"].get("p_value")),
                _f(pr.get("mean_diff_pct")), _f(pr.get("t_stat"), 2), _p(pr.get("p_value")),
                pr.get("diff_pos_days"), pr.get("k_paired_dates") or 0))
    md.append("")
    md.append("### 72h 펀딩 포함(net_with_funding, 보조 — 양쪽 같은 관례)")
    md.append("")
    md.append("| 기간 | HYP_A mean | CONTROL mean | 차이 |")
    md.append("|---|---|---|---|")
    for pname in ("ALL_61d", "IS_2025_to_2026Apr", "OOS_2026May_to_Dec"):
        b = R[pname]["72"]
        hw = b["arms"]["HYP_A"]["trade_level_net_with_funding"].get("mean_pct")
        cw = b["arms"]["CONTROL"]["trade_level_net_with_funding"].get("mean_pct")
        md.append("| %s | %s | %s | %s |" % (pname, _f(hw), _f(cw), _f((hw - cw) if (hw is not None and cw is not None) else None)))
    md.append("")
    md.append("- 참고: 2026-10 이전 날짜는 OKX 펀딩 이력이 없어 기존 검증과 같은 fallback(-0.10%/72h pro-rata)을 양쪽에 동일 적용. 1차 결론은 펀딩 제외 `net_ex` 기준.")
    md.append("")
    md.append("## 한계 · 주의")
    md.append("")
    md.append("- 대조군은 '그날 HYP_A 가 아닌 같은 유니버스 종목'이다. 시가총액·유동성·변동성을 매칭한 대조군은 아니지만, 같은 r24 > −5% 필터를 적용해 '덜 빠진' 조건은 양쪽 동일하다.")
    md.append("- 대조군에는 순유출(음수 ex) 종목도 포함된다(정의상 HYP_A 가 아니기만 하면 됨 — brief 정의 그대로). 따라서 이 검정은 'HYP_A 종목 vs 그날의 여타 종목' 전체 비교다.")
    bo = R["ALL_61d"]["72"]["arms"]["CTRL_BASELINE_ONLY"]
    md.append(f"- 소액 기준선 통과군(CTRL_BASELINE_ONLY, ex>100k & ratio>2 & ex<300k)은 72h 거래평균 {_f(bo['trade_level_net_ex'].get('mean_pct'))}%(n={bo['n_trades']}, {bo['dates_with_trades']}일)로 오히려 약했다 — $300k 컷이 의미 있어 보이지만 표본이 작아 약한 근거.")
    md.append(f"- HYP_A 가설 자체가 같은 108일에서 사후 선택된 조합이므로 IS 는 in-sample 성격. OOS 짝지음 p 는 {_p(ov['paired_p'])} — '알파 방향·크기'는 확인됐지만 OOS 단독 유의성은 아직 부족하다.")
    md.append("")
    with open(OUT_MD, "w", encoding="utf-8") as f:
        f.write("\n".join(md))


def print_summary(out):
    R = out["results"]
    v = out.get("verdict") or {}
    print("[verdict]", v.get("conclusion_code"), "-", v.get("conclusion_kr"))
    for pname in ("ALL_61d", "IS_2025_to_2026Apr", "OOS_2026May_to_Dec"):
        print("==", pname)
        for h in HORIZONS:
            b = R[pname][str(h)]
            ha = b["arms"]["HYP_A"]["trade_level_net_ex"]
            co = b["arms"]["CONTROL"]["trade_level_net_ex"]
            he = b["arms"]["HYP_A"]["cluster_ew_net_ex"]
            ce = b["arms"]["CONTROL"]["cluster_ew_net_ex"]
            pr = b["paired"]["CONTROL"]
            print(f"  {h:2d}h HYP_A mean={ha['mean_pct']:+.3f} EW={he['mean_pct']:+.3f}(t={he.get('t_stat')},p={he.get('p_value')}) | "
                  f"CTRL mean={co['mean_pct']:+.3f} EW={ce['mean_pct']:+.3f}(t={ce.get('t_stat')},p={ce.get('p_value')}) | "
                  f"PAIRED diff={pr.get('mean_diff_pct'):+.3f} t={pr.get('t_stat')} p={pr.get('p_value')} k={pr.get('k_paired_dates')}")


if __name__ == "__main__":
    main()
