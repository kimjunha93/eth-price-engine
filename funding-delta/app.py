#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""펀딩비 델타중립 — 바이낸스 전용(현물 USDT + 선물 USDT-M) 델타중립 레이더.

GET  /api/load   마지막 스캔 스냅샷 (앱 로그 → 공유 로그 → 캐시). 파일만 읽어 빠름.
POST /api/scan   실시간 병렬 스캔: 바이낸스 선물 프리미엄/펀딩 + 바이낸스 현물 USDT
                 페어(+현물 가격·거래대금) + USD/KRW 환율. 10초 요청 예산 안에서 끝난다.
                 이어서 진입 후보 최대 12종목의 최근 5회 정산 내역(/fapi/v1/fundingRate)을
                 병렬 조회해 지속성·추세·3회 평균 APR과 기관형 품질 등급(추천/단기/보류),
                 베이시스 합산 3일 기대수익을 계산한다.
                 같은 형식으로 그림자 로그(data/funding_kimp_shadow/log.jsonl)에도 1줄 남긴다.

공개 엔드포인트만, 읽기 전용, API 키 없음.
"""

import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import datetime, timedelta, timezone
from itertools import combinations

import requests
from flask import Flask, jsonify, send_from_directory

APP_DIR = os.path.dirname(os.path.abspath(__file__))
app = Flask(__name__)

KST = timezone(timedelta(hours=9))
UA = {
    "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1",
    "Accept": "application/json",
}

VERSION = "mini-2.3"
CROSS_VERSION = "cross-1"

# 진입/탈출 공통 기준: 연 20% 아래면 왕복비용(0.4%)을 7일 넘게 벌어야 해서 메리트가 없다.
MIN_APR = 20.0          # 진입 기준 연환산 %
EXIT_APR = 20.0         # 탈출 기준 연환산 %
# 유동성 필터는 중소형 알트까지 넓게 잡는다. 현물 다리가 얇은 종목은 여기서 걸러내지 않고
# 아래 risk_of의 '현물 얇음(고위험)' + 권장 상한 축소로 안전하게 다룬다.
MIN_VOL = 5_000_000     # 선물 24h 거래대금 USD (유동성 필터, 구 3,000만)
SPOT_MIN_VOL = 200_000  # 현물 USDT 24h 거래대금 USD (다리 만들 수 있는 최소, 구 50만)
SPOT_THIN_VOL = 2_000_000
ROUNDTRIP_PCT = 0.40    # 왕복 수수료 0.3% + 슬리피지 0.1%
MAJORS = ("BTC", "ETH", "SOL", "XRP")

# 기관형 검증 필터
FUND_HIST_N = 5         # 최근 정산 몇 회를 볼지
HIST_CANDS = 12         # 정산 이력 조회 최대 종목 (현물+선물 교집합 상위)
HIST_BUDGET_S = 3.0     # 이력 조회에 쓸 최대 시간(초)
HIST_ABS_S = 7.0        # 요청 시작 후 이 시각을 절대 넘지 않는다
HIST_WORKERS = 8        # 이력 조회 병렬 워커

# 품질 등급 (2 추천 / 1 단기 / 0 보류)
Q_LABEL = {2: "추천", 1: "단기", 0: "보류"}
Q_CLS = {2: "rec", 1: "short", 0: "hold"}

# 위험도 3단계와 권장 투자 상한
#  고위험: 현물 24h $10M 미만 · 4h↓ + 연 100%↑ · 상장 90일 미만
#  주의  : 4h↓ · 현물 24h $30M 미만 · 상장 180일 미만
#  안정  : 8h · 현물 $30M↑ · 상장 180일↑ (BTC/ETH/SOL/XRP는 지표와 무관하게 안정)
# 권장 상한 = 현물 24h 거래대금의 일정 비율(슬리피지·펀딩 왜곡 방지)을 등급별 상한으로 자름.
RISK_FRAC = {"high": 0.002, "caution": 0.004, "stable": 0.01}
RISK_MAX_USD = {"high": 50_000, "caution": 150_000, "stable": 600_000}
RISK_LABEL = {"high": "고위험", "caution": "주의", "stable": "안정"}


# ---------------------------------------------------------------- paths

def _ws_root():
    """선택적 공유 그림자 로그 루트. FUNDING_SHARED_ROOT env → 스크립트 기준 상위 폴더 순으로 탐색.
    없으면 공유 로그 없이 앱 자체 로그(DATA_DIR/scan_log.jsonl)만 남긴다."""
    here = APP_DIR
    cands = [
        os.environ.get("FUNDING_SHARED_ROOT"),
        os.path.abspath(os.path.join(here, "..", "..")),
        os.path.abspath(os.path.join(here, "..")),
        here,
    ]
    for p in cands:
        if p and os.path.isdir(os.path.join(p, "data", "funding_kimp_shadow")):
            return p
    return None


WS = _ws_root()
LOG_PATH = os.path.join(WS, "data", "funding_kimp_shadow", "log.jsonl") if WS else None
DATA_DIR = os.environ.get("DATA_DIR") or os.path.dirname(os.path.abspath(__file__))
CACHE_PATH = os.path.join(DATA_DIR, "last_snapshot.json")
CROSS_CACHE_PATH = os.path.join(DATA_DIR, "cross_snapshot.json")
APP_LOG_PATH = os.path.join(DATA_DIR, "scan_log.jsonl")


# ---------------------------------------------------------------- http

def get_json(url, timeout):
    r = requests.get(url, headers=UA, timeout=max(0.6, timeout))
    if r.status_code != 200:
        raise RuntimeError("HTTP %s" % r.status_code)
    return r.json()


def _f(v, default=None):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _basis(mark, index):
    m, i = _f(mark), _f(index)
    if not m or not i or i <= 0:
        return None
    return round((m / i - 1.0) * 100.0, 3)


def _usd_short(v):
    """$6.9M / $701M / $1.2B — 카드 한 줄에 들어가는 거래대금 표기."""
    if v is None:
        return "—"
    v = float(v)
    if v >= 1e9:
        return "$%.1fB" % (v / 1e9)
    if v >= 1e8:
        return "$%.0fM" % (v / 1e6)
    if v >= 1e6:
        return "$%sM" % (("%.1f" % (v / 1e6)).rstrip("0").rstrip("."))
    if v >= 1e3:
        return "$%.0fk" % (v / 1e3)
    return "$%.0f" % v


def _listed_txt(days):
    if days is None:
        return "상장 미상"
    if days < 60:
        return "상장 %d일" % round(days)
    if days < 365:
        return "상장 %d개월" % round(days / 30.0)
    return "상장 %s년" % (("%.1f" % (days / 365.0)).rstrip("0").rstrip("."))


def risk_of(item):
    """현물 다리 두께·정산 주기·상장 기간으로 3단계 위험도 + 이유 + 권장 상한(USD)."""
    vol = item.get("spot_vol24_usd")
    if not item.get("spot_price") or vol is None:
        return {"grade": "none", "label": "", "reason": "", "cap_usd": 0}

    iv = item.get("interval_h") or 8
    apr = item.get("apr_pct")
    apr = float(apr) if apr is not None else 0.0
    days = item.get("days_listed")
    major = (item.get("base") or "") in MAJORS

    thin = vol < 10_000_000
    hot = iv <= 4 and apr >= 100
    new90 = days is not None and days < 90

    if not major and (thin or hot or new90):
        grade = "high"
    elif not major and (iv <= 4 or vol < 30_000_000 or (days is not None and days < 180)):
        grade = "caution"
    else:
        grade = "stable"

    if grade == "stable":
        reason = "%dh 주기 · 현물 %s · %s" % (iv, _usd_short(vol), _listed_txt(days))
    else:
        # 등급을 끌어올린 사유를 먼저 보여 준다(3=고위험 사유, 2=주의 사유).
        flags = []
        if thin:
            flags.append((3, "현물 호가 얇음 (%s)" % _usd_short(vol)))
        if hot:
            flags.append((3, "%gh 과열 급변동" % iv))
        if new90:
            flags.append((3, _listed_txt(days) + " 신규"))
        if 10_000_000 <= vol < 30_000_000:
            flags.append((2, "현물 거래대금 %s" % _usd_short(vol)))
        if iv <= 4 and not hot:
            flags.append((2, "%gh 정산 급변동" % iv))
        if days is not None and 90 <= days < 180:
            flags.append((2, _listed_txt(days)))
        flags.sort(key=lambda f: -f[0])
        reason = " · ".join(f[1] for f in flags[:2]) or "변동성 큼"

    cap = min(vol * RISK_FRAC[grade], RISK_MAX_USD[grade])
    cap = int(round(cap / 100.0) * 100) if cap >= 1000 else int(round(cap / 10.0) * 10)
    return {"grade": grade, "label": RISK_LABEL[grade], "reason": reason, "cap_usd": cap}


# ---------------------------------------------------------------- funding history
# 기관 퀀트가 피하는 '헛방' = 들어간 직후 펀딩이 꺾이거나, 한 번 튄 값이 계속되는 줄
# 착각하는 경우. 그래서 최근 5회 정산 내역으로 지속성과 추세를 따로 본다.

def _funding_history_one(sym, deadline):
    """(epoch, rate_pct) 오래된→최신 최대 5개. 실패하면 None."""
    for host in ("https://www.binance.com", "https://fapi.binance.com"):
        left = deadline - time.monotonic()
        if left < 0.5:
            return None
        try:
            r = requests.get(host + "/fapi/v1/fundingRate",
                             params={"symbol": sym, "limit": FUND_HIST_N},
                             headers=UA, timeout=max(0.5, min(2.0, left)))
            if r.status_code != 200:
                continue
            data = r.json()
            if not isinstance(data, list) or not data:
                continue
            out = []
            for row in data:
                rt = _f((row or {}).get("fundingRate"))
                ft = _f((row or {}).get("fundingTime"))
                if rt is None or ft is None:
                    continue
                out.append((round(ft / 1000.0), round(rt * 100.0, 6)))
            if not out:
                continue
            out.sort()
            return out[-FUND_HIST_N:]
        except Exception:  # noqa: BLE001
            continue
    return None


def fetch_funding_history(symbols, notes, deadline):
    """종목별 최근 정산 내역 병렬 조회. 절대 예외를 올리지 않고, 예산을 넘기지 않는다."""
    if not symbols:
        return {}
    out, fails = {}, 0
    pool = ThreadPoolExecutor(max_workers=min(HIST_WORKERS, len(symbols)))
    futs = {pool.submit(_funding_history_one, s, deadline): s for s in symbols}
    done, pending = wait(list(futs.keys()), timeout=max(0.2, deadline - time.monotonic()))
    for f in done:
        try:
            res = f.result()
        except Exception:  # noqa: BLE001
            fails += 1
            continue
        if res:
            out[futs[f]] = res
        else:
            fails += 1
    for f in pending:
        f.cancel()
        fails += 1
    pool.shutdown(wait=False, cancel_futures=True)
    if fails:
        notes.append("정산 이력 %d종목 미확인" % fails)
    return out


def pick_hist_symbols(rows):
    """현물+선물 교집합(executable) 중 APR 상위 → 최대 HIST_CANDS 종목."""
    exe = [r for r in rows if r.get("executable") and (r.get("vol24_usd") or 0) >= MIN_VOL]
    exe.sort(key=lambda r: r.get("apr_pct") or 0, reverse=True)
    hit = [r for r in exe if (r.get("apr_pct") or 0) >= MIN_APR]
    rest = [r for r in exe if (r.get("apr_pct") or 0) < MIN_APR]
    return [r["symbol"] for r in (hit + rest)[:HIST_CANDS]]


def analyze_history(series, iv):
    """최근 정산 시리즈로 추세·연속성·3회 평균 APR을 계산한다."""
    if not series:
        return None
    rates = [v for _, v in series]
    n = len(rates)
    k = (24.0 / (iv or 8)) * 365.0          # 정산 1회 → 연환산 배수
    aprs = [r * k for r in rates]
    thr = MIN_APR / k                      # 연 20%에 해당하는 정산 1회 요율(%) 
    last = rates[-1]
    prev = rates[:-1]

    streak = 0
    for a in reversed(aprs):
        if a >= MIN_APR - 1e-9:
            streak += 1
        else:
            break

    avg3 = sum(aprs[-3:]) / len(aprs[-3:])
    pm = (sum(prev) / len(prev)) if prev else 0.0
    mx = max(prev) if prev else 0.0

    if last <= 0:
        trend = "음전"
    elif n < 3:
        trend = "이력 부족"
    elif mx > 0 and last >= mx * 1.5 and last >= thr:
        trend = "1회성 급등"
    elif pm <= 0:
        trend = "회복"
    elif last >= pm * 1.15:
        trend = "상승·유지"
    elif last >= pm * 0.8:
        trend = "유지"
    else:
        trend = "꺾임 주의"

    return {
        "n": n,
        "times": [t for t, _ in series],
        "rates": [round(r, 5) for r in rates],
        "aprs": [round(a, 1) for a in aprs],
        "streak_ge20": streak,
        "avg3_apr_pct": round(avg3, 1),
        "last_rate_pct": round(last, 5),
        "prev_mean_rate_pct": round(pm, 5),
        "thr_rate_pct": round(thr, 6),
        "trend": trend,
    }


# ---------------------------------------------------------------- quality / expectation

def quality_of(item):
    """기관형 진입 품질: 펀딩 지속성 + 양의 베이시스 + 현물 유동성(+위험도).

    등급은 진입 가능한 후보에만 의미가 있으므로, 연 20% 미달이거나 현물 다리가
    없으면 지속성이 좋아도 '보류'다.
    """
    h = item.get("fund_hist") or {}
    basis = item.get("spot_basis_pct")
    svol = item.get("spot_vol24_usd")
    rk = (item.get("risk") or {}).get("grade")
    apr = float(item.get("apr_pct") or 0)
    score, why = 0, []
    streak, trend = None, None

    if not h:
        score -= 2
        why.append("정산 이력 없음")
    else:
        streak = int(h.get("streak_ge20") or 0)
        trend = h.get("trend")
        if trend == "음전":
            return {"grade": 0, "label": Q_LABEL[0], "cls": Q_CLS[0], "score": -6,
                    "why": "펀딩 음전 · 숏이 수수료를 냄", "streak": streak, "trend": trend}
        if streak >= 3:
            score += 3
        elif streak == 2:
            score += 2
        elif streak == 1:
            score += 0
        else:
            score -= 2
            why.append("20%↑ 연속 없음")
        if trend == "상승·유지":
            score += 1
        elif trend == "유지":
            score += 0
        elif trend == "꺾임 주의":
            score -= 2
            why.append("꺾임")
        elif trend == "1회성 급등":
            score -= 3
            why.append("1회성 급등")
        elif trend == "회복":
            score -= 1
            why.append("음전 뒤 복귀")

    if basis is None:
        score -= 1
        why.append("베이시스 미상")
    elif basis >= 0.05:
        score += 2
    elif basis >= 0:
        score += 1
    elif basis >= -0.15:
        why.append("역프리미엄")
    else:
        score -= 2
        why.append("역프리미엄 큼")

    if svol is None:
        score -= 1
    elif svol >= 100_000_000:
        score += 2
    elif svol >= 30_000_000:
        score += 1
    elif svol >= 10_000_000:
        pass
    else:
        score -= 1
        why.append("현물 얇음")

    if rk == "stable":
        score += 1
    elif rk == "high":
        score -= 1
        why.append("고위험")

    enterable = bool(item.get("executable")) and apr >= MIN_APR
    if not enterable:
        g = 0
        why = (["현물 다리 없음"] if not item.get("executable") else ["연 20% 미달"]) + why
    elif not h:
        g = 0      # 이력 없이는 지속성을 확인할 수 없으므로 등급을 주지 않는다
    elif (streak or 0) >= 2 and score >= 5 and trend in ("상승·유지", "유지") and (basis or 0) >= 0:
        g = 2
    elif score >= 1:
        g = 1
    else:
        g = 0
    return {"grade": g, "label": Q_LABEL[g], "cls": Q_CLS[g], "score": score,
            "why": " · ".join(why[:2]) or "지속성·베이시스 양호",
            "streak": streak, "trend": trend}


def expect_of(item, hist):
    """3일 기대수익(%): 펀딩 + 베이시스 − 왕복비용.

    펀딩은 현재 연 APR과 최근 3회 평균 중 **낮은 쪽**을 쓴다(보수적). 추세가 올라갈 때는
    평균을, 꺾일 때는 현재 값을 믿지 않도록 해서 기대수익을 부풀리지 않는다.
    """
    apr = float(item.get("apr_pct") or 0)
    avg3 = (hist or {}).get("avg3_apr_pct")
    apr_used = apr if avg3 is None else min(apr, float(avg3))
    basis = item.get("spot_basis_pct")
    f3 = apr_used * 3.0 / 365.0
    net = f3 - ROUNDTRIP_PCT
    total = net + (float(basis) if basis is not None else 0.0)
    return {
        "apr_now_pct": round(apr, 1),
        "apr_used_pct": round(apr_used, 1),
        "funding_3d_pct": round(f3, 3),
        "fee_pct": ROUNDTRIP_PCT,
        "basis_pct": None if basis is None else round(float(basis), 3),
        "net_3d_pct": round(net, 3),
        "total_3d_pct": round(total, 3),
    }


def _qsort_key(r):
    q = r.get("quality") or {}
    return (int(q.get("grade", -1)), int(q.get("score", 0)), float(r.get("apr_pct") or 0))


# ---------------------------------------------------------------- fetchers
# Each fetcher gets an absolute monotonic deadline so one slow exchange can
# never push the request past its 10 s budget.

def fetch_binance_futures(notes, deadline):
    def left():
        return deadline - time.monotonic()

    premium = None
    for host in ("https://www.binance.com", "https://fapi.binance.com"):
        if left() < 0.8:
            break
        try:
            premium = get_json(host + "/fapi/v1/premiumIndex", min(3.0, left()))
            if isinstance(premium, list) and premium:
                break
            premium = None
        except Exception as e:  # noqa: BLE001
            notes.append("바이낸스 선물 실패: %s" % str(e)[:50])
    if not premium:
        return None

    tickers = []
    if left() > 0.7:
        try:
            tickers = get_json("https://www.binance.com/fapi/v1/ticker/24hr", min(3.2, left()))
        except Exception as e:  # noqa: BLE001
            notes.append("바이낸스 24h 실패: %s" % str(e)[:50])

    intervals = {}
    if left() > 0.6:
        try:
            for row in get_json("https://www.binance.com/fapi/v1/fundingInfo", min(2.4, left())):
                sym = row.get("symbol")
                if sym:
                    intervals[sym] = _f(row.get("fundingIntervalHours"), 8.0) or 8.0
        except Exception:  # noqa: BLE001
            pass

    listed = {}
    if left() > 1.2:
        try:
            ex = get_json("https://www.binance.com/fapi/v1/exchangeInfo", min(3.0, left()))
            for s in ex.get("symbols", []):
                if s.get("symbol") and s.get("onboardDate"):
                    listed[s["symbol"]] = int(s["onboardDate"])
        except Exception:  # noqa: BLE001
            pass

    vol, price = {}, {}
    for t in tickers:
        sym = t.get("symbol")
        vol[sym] = _f(t.get("quoteVolume"), 0.0) or 0.0
        price[sym] = _f(t.get("lastPrice"), 0.0) or 0.0

    now_ms = time.time() * 1000.0
    rows = []
    for p in premium:
        sym = p.get("symbol", "")
        if not sym.endswith("USDT"):
            continue
        rate = _f(p.get("lastFundingRate"))
        if rate is None:
            continue
        iv = intervals.get(sym, 8.0)
        nft = _f(p.get("nextFundingTime"))
        rows.append({
            "exchange": "Binance",
            "symbol": sym,
            "base": sym[:-4],
            "rate_pct": round(rate * 100, 5),
            "interval_h": iv,
            "apr_pct": round(rate * (24.0 / iv) * 365.0 * 100.0, 2),
            "vol24_usd": round(vol.get(sym, 0.0)),
            "last": price.get(sym) or None,
            "mark": _f(p.get("markPrice")),
            "index": _f(p.get("indexPrice")),
            "hours_to_next": round((nft / 1000.0 - time.time()) / 3600.0, 2) if nft else None,
            "days_listed": round((now_ms - listed[sym]) / 86400000.0, 1) if sym in listed else None,
            "basis_pct": _basis(p.get("markPrice"), p.get("indexPrice")),
        })
    return {"host": "www.binance.com", "rows": rows}


def fetch_binance_spot(notes, deadline):
    """base(USDT) → {px: 마지막 체결가, vol: 24h 거래대금}. 한 번의 요청으로 전 종목."""
    urls = [
        "https://www.binance.com/api/v3/ticker/24hr",
        "https://data-api.binance.vision/api/v3/ticker/24hr",
        "https://api.binance.com/api/v3/ticker/24hr",
    ]
    for url in urls:
        if deadline - time.monotonic() < 0.7:
            break
        try:
            data = get_json(url, min(3.4, deadline - time.monotonic()))
            out = {}
            for t in data:
                sym = t.get("symbol", "")
                if not sym.endswith("USDT"):
                    continue
                px = _f(t.get("lastPrice"))
                if not px or px <= 0:
                    continue
                out[sym[:-4]] = {"px": px, "vol": round(_f(t.get("quoteVolume"), 0.0) or 0.0)}
            if out:
                return out
        except Exception as e:  # noqa: BLE001
            notes.append("바이낸스 현물 실패: %s" % str(e)[:50])
    return {}


def fetch_fx(notes, deadline):
    for url in ("https://open.er-api.com/v6/latest/USD",
                "https://api.frankfurter.app/latest?from=USD&to=KRW"):
        if deadline - time.monotonic() < 0.6:
            break
        try:
            d = get_json(url, min(2.2, deadline - time.monotonic()))
            v = _f((d.get("rates") or {}).get("KRW"))
            if v:
                return v
        except Exception as e:  # noqa: BLE001
            notes.append("환율 실패: %s" % str(e)[:40])
    return None


# ---------------------------------------------------------------- collect

def collect(t0=None):
    """바이낸스 선물·현물 + 환율 한 번에. 절대 예외를 올리지 않는다."""
    notes = []
    start = time.monotonic()
    w1 = (t0 or start) + 4.0      # 1차 수집은 요청 시작 후 4초까지

    ex = ThreadPoolExecutor(max_workers=3)
    jobs = {
        "fx": ex.submit(fetch_fx, notes, w1),
        "fut": ex.submit(fetch_binance_futures, notes, w1),
        "spot": ex.submit(fetch_binance_spot, notes, w1),
    }
    wait(list(jobs.values()), timeout=max(0.1, w1 - time.monotonic()))

    def grab(key, default=None):
        f = jobs[key]
        if not f.done():
            f.cancel()
            return default
        try:
            return f.result()
        except Exception as e:  # noqa: BLE001
            notes.append("%s 예외: %s" % (key, str(e)[:50]))
            return default

    fx = grab("fx")
    fut = grab("fut")
    spot = grab("spot", {}) or {}
    ex.shutdown(wait=False, cancel_futures=True)

    status = {}
    rows = []
    if fut:
        rows = fut["rows"]
        status["Binance"] = {"host": fut["host"], "symbols": len(rows), "spot_symbols": len(spot)}
    else:
        status["Binance"] = "unavailable"

    return {"rows": rows, "status": status, "spot": spot, "notes": notes, "fx": fx}


# ---------------------------------------------------------------- items

def decorate(rows, spot, scan_epoch):
    """바이낸스 현물 USDT 페어가 있고 거래대금이 있는 종목만 executable."""
    for r in rows:
        s = spot.get(r["base"])
        r["spot_price"] = round(s["px"], 10) if s else None
        r["spot_vol24_usd"] = s["vol"] if s else None
        r["spot_listed"] = bool(s)
        r["executable"] = bool(s and s["vol"] >= SPOT_MIN_VOL)
        # 실제 진입 베이시스: 선물 마지막 체결가 vs 현물 마지막 체결가
        if s and r.get("last"):
            r["spot_basis_pct"] = round((r["last"] / s["px"] - 1.0) * 100.0, 3)
        else:
            r["spot_basis_pct"] = None

        iv = r.get("interval_h") or 8
        if r.get("hours_to_next") is not None:
            r["next_epoch"] = round(scan_epoch + r["hours_to_next"] * 3600)
        else:
            r["next_epoch"] = None

        tags = []
        if not r["executable"]:
            tags.append("바이낸스 현물 없음" if not s else "현물 거래대금 부족")
            tags.append("진입 불가")
        elif s["vol"] < SPOT_THIN_VOL:
            tags.append("현물 얇음")
        if iv < 8:
            tags.append("%gh 주기" % iv)
        if (r.get("rate_pct") or 0) >= 0.10:
            tags.append("펀딩 과열")
        dl = r.get("days_listed")
        if dl is not None and dl < 60:
            tags.append("신규 %d일" % round(dl))
        r["tags"] = tags[:3]
        r["hot"] = bool(r.get("hot"))
    return rows


def summarize(rows, liquid):
    aprs = sorted(r["apr_pct"] for r in liquid)
    med = None
    if aprs:
        n = len(aprs)
        med = aprs[n // 2] if n % 2 else round((aprs[n // 2 - 1] + aprs[n // 2]) / 2, 2)
    exe = [r for r in liquid if r["executable"] and r["apr_pct"] >= MIN_APR]
    aprs_exe = sorted(r["apr_pct"] for r in liquid if r["executable"]) or [0]
    return {
        "liquid_symbols_total": len(liquid),
        "median_apr_pct": med,
        "count_ge_min": len(exe),
        "count_negative": len([r for r in liquid if r["apr_pct"] < 0]),
        "executable_count": len([r for r in liquid if r["executable"]]),
        "min_apr_threshold": MIN_APR,
        "exit_apr_threshold": EXIT_APR,
        "spot_symbols": len([r for r in rows if r.get("spot_listed")]),
        "by_exchange": {"Binance": {"n": len([r for r in liquid if r["executable"]]),
                                   "ge_min": len(exe),
                                   "median": round(aprs_exe[len(aprs_exe) // 2], 2)}},
    }


def make_verdict(items, stats):
    """품질(지속성·베이시스·유동성) 우선으로 1순위를 만들고, APR 1등이 왜 밀렸는지 밝힌다."""
    lines = []
    cands = [i for i in items if i.get("executable") and (i.get("apr_pct") or 0) >= MIN_APR]
    cands.sort(key=_qsort_key, reverse=True)
    if cands:
        t = cands[0]
        q = t.get("quality") or {}
        h = t.get("fund_hist") or {}
        e = t.get("expect") or {}
        bits = ["품질 1순위 %s · %s" % (t["base"], q.get("label") or "보류"),
                "연 %.0f%%" % (t.get("apr_pct") or 0)]
        if h.get("streak_ge20"):
            bits.append("%d연속 20%%↑" % h["streak_ge20"])
        if h.get("trend"):
            bits.append(h["trend"])
        b = t.get("spot_basis_pct")
        if b is not None:
            bits.append("베이시스 %+.2f%%" % b)
        total3 = e.get("total_3d_pct")
        if total3 is not None:
            bits.append("1,000만원 3일 기대 %s원" % format(round(10_000_000 * total3 / 100.0), ","))
        lines.append(" · ".join(bits) + ".")
        if q.get("why") and q.get("grade") != 2:
            lines.append("%s 판정 이유: %s." % (q.get("label") or "보류", q["why"]))
    else:
        lines.append("지금은 바이낸스 현물 다리까지 갖춘 연 20%↑ 종목이 없습니다.")

    if cands:
        top_apr = max(cands, key=lambda x: x.get("apr_pct") or 0)
        if top_apr is not cands[0]:
            th = top_apr.get("fund_hist") or {}
            tq = top_apr.get("quality") or {}
            lines.append("APR 1등 %s(연 %.0f%%)는 %s — 품질 '%s'로 순위를 내렸습니다."
                         % (top_apr["base"], top_apr.get("apr_pct") or 0,
                            th.get("trend") or "지속성 미확인", tq.get("label") or "보류"))

    blocked, seen = [], set()
    for i in sorted([x for x in items if not x.get("executable") and x["apr_pct"] >= 30],
                    key=lambda x: x["apr_pct"], reverse=True):
        if i["base"] in seen:
            continue
        seen.add(i["base"])
        blocked.append(i)
    if blocked:
        lines.append("APR은 높지만 바이낸스 현물 페어가 없어 제외: %s — 숏 단독은 가격 방향 베팅입니다."
                     % ", ".join("%s %.0f%%" % (b["base"], b["apr_pct"]) for b in blocked[:3]))

    med = stats.get("median_apr_pct")
    if med is not None:
        lines.append("바이낸스 선물 중앙값 연 %+.2f%% · 현물 다리 있는 종목 %d개. 4h 주기·신규 상장은 며칠 만에 뒤집힐 수 있습니다."
                     % (med, stats.get("executable_count", 0)))
    return lines


def build_record(collected, t0=None):
    scan_epoch = time.time()
    rows = decorate(collected["rows"], collected["spot"], scan_epoch)
    liquid = [r for r in rows if (r.get("vol24_usd") or 0) >= MIN_VOL]

    # --- 최근 정산 이력(진입 후보 최대 12종목) 병렬 조회
    t_h = time.monotonic()
    base = t0 if t0 is not None else t_h
    hd = min(base + HIST_ABS_S, t_h + HIST_BUDGET_S)
    hist_map = fetch_funding_history(pick_hist_symbols(liquid), collected["notes"], hd)
    hist_ms = round((time.monotonic() - t_h) * 1000)

    for r in rows:
        series = hist_map.get(r["symbol"])
        r["fund_hist"] = analyze_history(series, r.get("interval_h")) if series else None
        item = dict(r)
        item["risk"] = risk_of(item)
        r["expect"] = expect_of(item, r["fund_hist"])
        item["expect"] = r["expect"]
        r["quality"] = quality_of(item)

    liquid.sort(key=lambda r: r["apr_pct"], reverse=True)
    stats = summarize(rows, liquid)
    qc = {2: 0, 1: 0, 0: 0}
    for r in liquid:
        if r.get("executable") and (r.get("apr_pct") or 0) >= MIN_APR:
            qc[(r.get("quality") or {}).get("grade", 0)] = qc.get((r.get("quality") or {}).get("grade", 0), 0) + 1
    stats["quality_counts"] = {"rec": qc[2], "short": qc[1], "hold": qc[0]}
    stats["hist_checked"] = len(hist_map)
    stats["hist_ms"] = hist_ms

    exe = sorted([r for r in liquid if r["executable"] and r["apr_pct"] >= MIN_APR],
                 key=_qsort_key, reverse=True)
    top_pos = [r for r in liquid if r["apr_pct"] > 0][:40]
    weak = [r for r in liquid if r["executable"] and r["apr_pct"] < MIN_APR][:12]
    blocked = [r for r in liquid if not r["executable"] and r["apr_pct"] > 0][:25]
    majors_rows = [r for r in rows if r["base"] in MAJORS]
    neg = sorted([r for r in liquid if r["apr_pct"] < 0], key=lambda r: r["apr_pct"])[:3]

    groups = [exe[:40], top_pos, weak, blocked, majors_rows]
    seen, items = set(), []
    for group in groups:
        for r in group:
            if r["symbol"] in seen:
                continue
            seen.add(r["symbol"])
            items.append(r)

    fx = collected.get("fx")
    if not fx:
        prev = latest_record("shared")
        fx = ((prev or {}).get("kimchi") or {}).get("fx_usdkrw")

    now = datetime.now(KST)
    return {
        "ts_kst": now.isoformat(timespec="seconds"),
        "ts_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "version": VERSION,
        "source": "mini-app",
        "funding": {
            "status": collected["status"],
            "stats": stats,
            "majors": {r["base"]: r["apr_pct"] for r in majors_rows},
            "candidates_ge_min": exe[:40],
            "top_pos": top_pos,
            "weak": weak,
            "blocked": blocked,
            "top_neg": neg,
            "majors_rows": majors_rows,
        },
        "shadow": {
            "capital_usd": 10000, "fee_roundtrip_pct": 0.3, "slip_pct": 0.1,
            "items": [{"symbol": r["symbol"], "exchange": r["exchange"], "apr_pct": r["apr_pct"],
                       "daily_usd": round(10000 * r["apr_pct"] / 100 / 365, 2),
                       "breakeven_days": round(ROUNDTRIP_PCT / (r["apr_pct"] / 365), 1) if r["apr_pct"] > 0 else None}
                      for r in exe[:5]],
        },
        "kimchi": {"fx_usdkrw": round(fx, 2) if fx else None, "fx_source": "open.er-api.com"},
        "verdict_lines": make_verdict(items, stats),
        "notes": collected["notes"],
    }


# ---------------------------------------------------------------- log

def append_log(record):
    """공유 그림자 로그. ws가 읽기 전용인 백엔드에서는 실패하고 앱 로그만 남는다."""
    if not LOG_PATH:
        return False, "no_log_path"
    try:
        os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
        last = _read_jsonl(LOG_PATH, 1)
        if last:
            try:
                prev = datetime.fromisoformat(last[-1]["ts_kst"])
                cur = datetime.fromisoformat(record["ts_kst"])
                if abs((cur - prev).total_seconds()) < 60:
                    return False, "dedupe"
            except Exception:  # noqa: BLE001
                pass
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
        return True, None
    except Exception as e:  # noqa: BLE001
        return False, "%s: %s" % (type(e).__name__, str(e)[:120])


def append_app_log(record):
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        tail = _read_jsonl(APP_LOG_PATH, 1)
        if tail:
            try:
                prev = datetime.fromisoformat(tail[-1]["ts_kst"])
                cur = datetime.fromisoformat(record["ts_kst"])
                if abs((cur - prev).total_seconds()) < 30:
                    return False
            except Exception:  # noqa: BLE001
                pass
        with open(APP_LOG_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
        return True
    except OSError:
        return False


def _read_jsonl(path, n=120):
    try:
        with open(path, "r", encoding="utf-8") as f:
            lines = f.readlines()[-n:]
    except OSError:
        return []
    out = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out


def read_app_tail(n=40):
    return _read_jsonl(APP_LOG_PATH, n)


def read_log_tail(n=40):
    return _read_jsonl(LOG_PATH, n) if LOG_PATH else []


def save_cache(record):
    try:
        with open(CACHE_PATH, "w", encoding="utf-8") as f:
            json.dump(record, f, ensure_ascii=False)
    except OSError:
        pass


def read_cache():
    try:
        with open(CACHE_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return None


def parse_epoch(record):
    for key in ("ts_utc", "ts_kst"):
        v = record.get(key)
        if not v:
            continue
        try:
            dt = datetime.fromisoformat(v.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=KST)
            return dt.timestamp()
        except Exception:  # noqa: BLE001
            continue
    return time.time()


def latest_record(which=None):
    """(record, source). 앱 로그와 공유 로그 중 더 최신 것."""
    app = read_app_tail(1)
    shared = read_log_tail(1)
    cands = []
    if app:
        cands.append((app[-1], "scan"))
    if shared:
        cands.append((shared[-1], "log"))
    if which == "shared":
        return shared[-1] if shared else None
    if not cands:
        c = read_cache()
        return (c, "cache") if c else (None, None)
    return max(cands, key=lambda c: parse_epoch(c[0]))


# ---------------------------------------------------------------- envelope

def _row_item(r, scan_epoch):
    item = {
        "symbol": r.get("symbol"),
        "base": r.get("base") or (r.get("symbol") or "")[:-4],
        "exchange": r.get("exchange"),
        "apr_pct": r.get("apr_pct"),
        "rate_pct": r.get("rate_pct"),
        "interval_h": r.get("interval_h") or 8,
        "vol24_usd": r.get("vol24_usd"),
        "spot_price": r.get("spot_price"),
        "spot_vol24_usd": r.get("spot_vol24_usd"),
        "spot_basis_pct": r.get("spot_basis_pct"),
        "last": r.get("last"),
        "mark": r.get("mark"),
        "index": r.get("index"),
        "basis_pct": r.get("basis_pct"),
        "days_listed": r.get("days_listed"),
    }
    item["risk"] = risk_of(item)
    item["fund_hist"] = r.get("fund_hist")
    item["expect"] = r.get("expect") or expect_of(item, item["fund_hist"])
    item["quality"] = r.get("quality") or quality_of(item)
    sp = item.get("spot_price")
    item["defense_price"] = round(sp * 1.6, 10) if sp else None
    if "executable" in r:
        item["executable"] = bool(r["executable"])
    else:
        item["executable"] = bool(r.get("spot_vol24_usd") or r.get("spot_price"))
    nxt = r.get("next_epoch")
    if nxt is None and r.get("hours_to_next") is not None:
        nxt = round(scan_epoch + r["hours_to_next"] * 3600)
    item["next_epoch"] = nxt
    if "tags" in r:
        item["tags"] = r["tags"]
    else:
        tags = []
        if not item["executable"]:
            tags = ["바이낸스 현물 없음", "진입 불가"]
        if (item["interval_h"] or 8) < 8:
            tags.append("%gh 주기" % item["interval_h"])
        if (item["rate_pct"] or 0) >= 0.10:
            tags.append("펀딩 과열")
        if item["days_listed"] is not None and item["days_listed"] < 60:
            tags.append("신규 %d일" % round(item["days_listed"]))
        item["tags"] = tags[:3]
    return item


def envelope(record, source):
    funding = record.get("funding") or {}
    scan_epoch = parse_epoch(record)

    groups = [
        funding.get("candidates_ge_min"),
        funding.get("top_pos"),
        funding.get("weak"),
        funding.get("blocked"),
        funding.get("majors_rows"),
        funding.get("top_neg"),
    ]
    seen, items = set(), []
    for group in groups:
        for r in group or []:
            if r.get("exchange") != "Binance":
                continue
            sym = r.get("symbol")
            if not sym or sym in seen:
                continue
            seen.add(sym)
            items.append(_row_item(r, scan_epoch))

    stats = funding.get("stats") or {}
    out = {
        "ok": True,
        "source": source,
        "version": record.get("version"),
        "need_scan": record.get("version") != VERSION,
        "scan_epoch": round(scan_epoch),
        "scan_ts_kst": record.get("ts_kst"),
        "items": items,
        "stats": stats,
        "status": funding.get("status") or {},
        "verdict": (record.get("verdict_lines") or [])[:4],
        "notes": (record.get("notes") or [])[-4:],
        "min_apr": MIN_APR,
        "exit_apr": EXIT_APR,
        "fees_pct": ROUNDTRIP_PCT,
        "fx_usdkrw": (record.get("kimchi") or {}).get("fx_usdkrw"),
        "exchange": "Binance",
    }
    return out


# ---------------------------------------------------------------- 선물↔선물 (거래소 간)
# 바이낸스 현물+선물 탭과 완전히 분리된 별도 스캔이다. 한 거래소 롱 + 다른 거래소 숏으로
# 펀딩비 차이(순 스프레드 APR)를 먹는 구조라, 현물 다리가 필요 없다.
# 공개 엔드포인트만, 읽기 전용, API 키 없음.
CROSS_MIN_VOL = 3_000_000.0   # 양쪽 24h 거래대금 최소(USD)
CROSS_MIN_APR = 20.0          # 순 스프레드 연환산 최소(%)
CROSS_COST = 0.35             # 4-leg 왕복 비용(%) — 노셔널(레그) 기준
CROSS_MAX_PAIRS = 30
CROSS_PROBE_MAX = 35          # OKX 펀딩비를 개별 조회할 최대 종목
CROSS_WORKERS = 8
CROSS_TIMEOUT = 3.5           # 거래소별 1차 수집 타임아웃(초)

# 바이낸스 주식·ETF 무기한 — 펀딩이 0으로 고정되는 축이라 지속형 틈새가 자주 나온다.
CROSS_STOCK_BASES = ("EWY", "KORU", "SOXL", "NVDA", "MSTR", "TSLA", "AAPL", "MSFT",
                     "AMZN", "GOOGL", "META", "COIN", "HOOD", "SPY", "QQQ", "TQQQ",
                     "SQQQ", "PLTR", "AMD", "INTC", "AVGO", "BABA", "TSM", "NFLX")

_UNIT_PREFIX = re.compile(r"^(1000000|1M|10000|1000)([A-Z0-9].*)$")


def canon_base(raw, venue):
    """단위를 보존한 기초자산 라벨. kPEPE(Hyperliquid) → 1000PEPE, PEPE는 따로."""
    b = (raw or "").strip()
    if not b:
        return None
    if venue == "Hyperliquid" and b[:1] == "k" and len(b) > 1:
        return "1000" + b[1:].upper()
    b = b.upper()
    m = _UNIT_PREFIX.match(b)
    if m:
        unit = "1000000" if m.group(1) == "1M" else m.group(1)
        return unit + m.group(2)
    return b


def cross_row(venue, symbol, base, rate, iv, vol, px, next_epoch=None):
    if rate is None or not iv:
        return None
    try:
        iv = float(iv)
    except (TypeError, ValueError):
        return None
    if iv <= 0:
        return None
    apr = rate * (24.0 / iv) * 365.0 * 100.0
    try:
        vol = float(vol or 0.0)
    except (TypeError, ValueError):
        vol = 0.0
    p = _f(px)
    return {
        "venue": venue,
        "symbol": symbol,
        "base": base,
        "rate_pct": round(rate * 100.0, 5),
        "interval_h": round(iv, 2),
        "apr_pct": round(apr, 2),
        "vol24_usd": round(vol),
        "px": p if p and p > 0 else None,
        "next_epoch": next_epoch,
    }


def cross_fetch_binance(notes, deadline):
    """USDT-M 펀딩·정산주기·24h 거래대금·마크가격. 1차 수집 예산 안에서."""
    def left():
        return deadline - time.monotonic()

    prem = None
    for host in ("https://www.binance.com", "https://fapi.binance.com"):
        if left() < 0.6:
            break
        try:
            prem = get_json(host + "/fapi/v1/premiumIndex", min(CROSS_TIMEOUT, left()))
            if isinstance(prem, list) and prem:
                break
            prem = None
        except Exception as e:  # noqa: BLE001
            notes.append("바이낸스 선물 실패: %s" % str(e)[:40])
    if not prem:
        return []

    vols = {}
    if left() > 0.4:
        try:
            for t in get_json("https://www.binance.com/fapi/v1/ticker/24hr", min(CROSS_TIMEOUT, left())):
                if t.get("symbol"):
                    vols[t["symbol"]] = _f(t.get("quoteVolume"), 0.0) or 0.0
        except Exception:  # noqa: BLE001
            pass

    ivs = {}
    if left() > 0.4:
        try:
            for row in get_json("https://www.binance.com/fapi/v1/fundingInfo", min(CROSS_TIMEOUT, left())):
                if row.get("symbol"):
                    ivs[row["symbol"]] = _f(row.get("fundingIntervalHours"), 8.0) or 8.0
        except Exception:  # noqa: BLE001
            pass

    out = []
    for p in prem:
        sym = p.get("symbol", "")
        if not sym.endswith("USDT"):
            continue
        nft = _f(p.get("nextFundingTime"))
        r = cross_row("Binance", sym, canon_base(sym[:-4], "Binance"),
                      _f(p.get("lastFundingRate")), ivs.get(sym, 8.0),
                      vols.get(sym, 0.0), _f(p.get("markPrice")) or _f(p.get("indexPrice")),
                      int(nft // 1000) if nft else None)
        if r:
            out.append(r)
    return out


def cross_fetch_gate(notes, deadline):
    """Gate.io USDT 무기한 — tickers 한 번에 펀딩률·거래대금·마크가격."""
    def left():
        return deadline - time.monotonic()

    try:
        tick = get_json("https://api.gateio.ws/api/v4/futures/usdt/tickers", min(CROSS_TIMEOUT, left()))
    except Exception as e:  # noqa: BLE001
        notes.append("게이트 실패: %s" % str(e)[:40])
        return []

    ivs = {}
    if left() > 0.4:
        try:
            for c in get_json("https://api.gateio.ws/api/v4/futures/usdt/contracts", min(CROSS_TIMEOUT, left())):
                n = c.get("name")
                if n:
                    ivs[n] = (_f(c.get("funding_interval"), 28800.0) or 28800.0) / 3600.0
        except Exception:  # noqa: BLE001
            pass

    out = []
    for t in tick:
        c = t.get("contract", "")
        if not c.endswith("_USDT"):
            continue
        r = cross_row("Gate", c, canon_base(c[:-5], "Gate"),
                      _f(t.get("funding_rate")), ivs.get(c, 8.0),
                      _f(t.get("volume_24h_settle"), 0.0), _f(t.get("mark_price")) or _f(t.get("last")),
                      int(_f(t.get("funding_next_apply"))) if _f(t.get("funding_next_apply")) else None)
        if r:
            out.append(r)
    return out


def cross_fetch_hyper(notes, deadline):
    """Hyperliquid Perp DEX — 1시간 정산(APR = rate×24×365)."""
    try:
        r = requests.post("https://api.hyperliquid.xyz/info", json={"type": "metaAndAssetCtxs"},
                          headers=UA, timeout=max(0.6, min(CROSS_TIMEOUT, deadline - time.monotonic())))
        if r.status_code != 200:
            raise RuntimeError("HTTP %s" % r.status_code)
        d = r.json()
        uni, ctxs = d[0]["universe"], d[1]
    except Exception as e:  # noqa: BLE001
        notes.append("하이퍼리퀴드 실패: %s" % str(e)[:40])
        return []
    out = []
    for meta, ctx in zip(uni, ctxs):
        if not ctx:
            continue
        coin = meta.get("name")
        r = cross_row("Hyperliquid", coin, canon_base(coin, "Hyperliquid"),
                      _f(ctx.get("funding")), 1.0, _f(ctx.get("dayNtlVlm"), 0.0),
                      _f(ctx.get("markPx")) or _f(ctx.get("oraclePx")))
        if r:
            out.append(r)
    return out


def cross_fetch_okx_tickers(notes, deadline):
    """OKX SWAP 전 종목 24h 거래대금. 펀딩비는 종목별 조회라 후보만 골라 쓴다."""
    try:
        tk = get_json("https://www.okx.com/api/v5/market/tickers?instType=SWAP",
                      min(CROSS_TIMEOUT, deadline - time.monotonic()))
        data = tk.get("data") or []
    except Exception as e:  # noqa: BLE001
        notes.append("OKX 실패: %s" % str(e)[:40])
        return []
    out = []
    for t in data:
        inst = t.get("instId", "")
        if not inst.endswith("-USDT-SWAP"):
            continue
        base = canon_base(inst.split("-")[0], "OKX")
        last = _f(t.get("last"), 0.0) or 0.0
        usd = last * (_f(t.get("volCcy24h"), 0.0) or 0.0)
        out.append({"inst": inst, "base": base, "usd": usd, "last": last,
                    "bid": _f(t.get("bidPx")), "ask": _f(t.get("askPx"))})
    return out


def cross_probe_okx(cands, deadline, notes):
    """교집합·유동성 통과 후보만 펀딩비 병렬 조회(8워커, 각 2.5초, 절대 예산 준수)."""
    if not cands:
        return []

    def one(c):
        left = deadline - time.monotonic()
        if left < 0.5:
            return None
        try:
            fr = get_json("https://www.okx.com/api/v5/public/funding-rate?instId=" + c["inst"],
                          min(2.5, left))
            dd = (fr.get("data") or [None])[0]
            if not dd:
                return None
            ft, nft = _f(dd.get("fundingTime")), _f(dd.get("nextFundingTime"))
            iv = 8.0
            if ft and nft and nft > ft:
                iv = (nft - ft) / 3600000.0
            px = ((c["bid"] + c["ask"]) / 2.0) if (c.get("bid") and c.get("ask")) else c.get("last")
            return cross_row("OKX", c["inst"], c["base"], _f(dd.get("fundingRate")), iv,
                             c.get("usd"), px, int(nft // 1000) if nft else None)
        except Exception:  # noqa: BLE001
            return None

    rows, fails = [], 0
    pool = ThreadPoolExecutor(max_workers=min(CROSS_WORKERS, len(cands)))
    futs = {pool.submit(one, c): c for c in cands}
    done, pending = wait(list(futs.keys()), timeout=max(0.2, deadline - time.monotonic()))
    for f in done:
        try:
            r = f.result()
        except Exception:  # noqa: BLE001
            r = None
        if r:
            rows.append(r)
        else:
            fails += 1
    for f in pending:
        f.cancel()
        fails += 1
    pool.shutdown(wait=False, cancel_futures=True)
    if fails:
        notes.append("OKX 펀딩 %d종목 미확인" % fails)
    return rows


def cross_stability(pair, side, hist):
    """바이낸스 다리의 최근 정산 5회로 스프레드가 유지되는지 판별.

    반대쪽(OKX·게이트·하이퍼리퀀드)은 현재 펀딩을 고정해 두고, 바이낸스 다리만 과거 값으로
    바꿔 '그때도 이 스프레드가 있었는지'를 본다. keep_pct = 5회 평균 스프레드 / 현재 스프레드.
    """
    if not side:
        return {"label": "미확인", "stable": False, "keep_pct": None, "cls": "none"}
    other = pair["short" if side == "long" else "long"]
    if not hist:
        return {"label": "미확인", "stable": False, "keep_pct": None, "cls": "none"}

    iv = pair[side].get("interval_h") or 8
    k = (24.0 / iv) * 365.0
    if side == "long":
        spreads = [other["apr_pct"] - rate * k for _, rate in hist]
    else:
        spreads = [rate * k - other["apr_pct"] for _, rate in hist]
    avg = sum(spreads) / len(spreads)
    cur = pair["net_apr"] or 0.0
    keep = round(avg / cur * 100.0, 1) if cur else 0.0
    fixed_zero = abs(pair[side].get("rate_pct") or 0) < 1e-9 and all(abs(r) < 1e-9 for _, r in hist)

    if fixed_zero and avg >= CROSS_MIN_APR:
        return {"label": "지속·고정", "stable": True, "keep_pct": keep, "cls": "stable",
                "fixed_zero": True}
    if keep >= 70 and min(spreads) >= CROSS_MIN_APR:
        return {"label": "지속·고정", "stable": True, "keep_pct": keep, "cls": "stable"}
    if keep >= 35:
        return {"label": "단기", "stable": False, "keep_pct": keep, "cls": "caution"}
    return {"label": "변동 주의", "stable": False, "keep_pct": keep, "cls": "high"}


def collect_cross(notes=None):
    """4거래소 병렬 수집 → 교집합 페어 → 지속성. 10초 예산 안에서 절대 예외를 올리지 않는다."""
    notes = [] if notes is None else notes
    t0 = time.monotonic()
    dline = t0 + CROSS_TIMEOUT

    ex = ThreadPoolExecutor(max_workers=4)
    jobs = {
        "binance": ex.submit(cross_fetch_binance, notes, dline),
        "gate": ex.submit(cross_fetch_gate, notes, dline),
        "hyper": ex.submit(cross_fetch_hyper, notes, dline),
        "okx": ex.submit(cross_fetch_okx_tickers, notes, dline),
    }
    wait(list(jobs.values()), timeout=CROSS_TIMEOUT + 0.3)

    def grab(key):
        f = jobs[key]
        if not f.done():
            f.cancel()
            return []
        try:
            return f.result() or []
        except Exception:  # noqa: BLE001
            return []

    bn, gate, hyper, okx_tk = grab("binance"), grab("gate"), grab("hyper"), grab("okx")
    ex.shutdown(wait=False, cancel_futures=True)

    # OKX 펀딩비는 종목별 조회라, 교집합·유동성 통과 후보 중 '거래대금 / 스프레드 잠재력 /
    # 펀딩 0 고정축' 상위를 골라 최대 35개만 병렬 조회한다(전체 5초 안).
    known = {}
    for r in bn + gate + hyper:
        known.setdefault(r["base"], []).append(r)
    other_bases = {b for b, rows in known.items() if any(r["vol24_usd"] >= CROSS_MIN_VOL for r in rows)}
    cands = [c for c in okx_tk if c["usd"] >= CROSS_MIN_VOL and c["base"] in other_bases]
    by_vol = sorted(cands, key=lambda c: -c["usd"])

    def potential(c):
        return max([abs(r["apr_pct"]) for r in known.get(c["base"], [])] or [0.0])

    by_spread = sorted(cands, key=lambda c: (-potential(c), -c["usd"]))
    by_zero = [c for c in by_vol
               if c["base"] in CROSS_STOCK_BASES
               and any(abs(r["rate_pct"]) < 1e-9 for r in known.get(c["base"], []))]

    picked, seen = [], set()
    for group, quota in ((by_zero, 8), (by_spread, 14), (by_vol, 18)):
        n = 0
        for c in group:
            if n >= quota or len(picked) >= CROSS_PROBE_MAX:
                break
            if c["inst"] in seen:
                continue
            seen.add(c["inst"])
            picked.append(c)
            n += 1
    for c in by_vol:  # 남는 자리는 거래대금 순으로
        if len(picked) >= CROSS_PROBE_MAX:
            break
        if c["inst"] in seen:
            continue
        seen.add(c["inst"])
        picked.append(c)
    cands = picked
    okx = cross_probe_okx(cands, t0 + 4.9, notes)

    by_base = {}
    for r in bn + gate + hyper + okx:
        if r.get("base"):
            by_base.setdefault(r["base"], {})[r["venue"]] = r

    pairs = []
    for base, by in by_base.items():
        vs = [v for v, r in by.items() if r["vol24_usd"] >= CROSS_MIN_VOL]
        if len(vs) < 2:
            continue
        best = None
        for a, b in combinations(vs, 2):
            ra, rb = by[a], by[b]
            if ra["apr_pct"] == rb["apr_pct"]:
                continue
            lo, sh = (ra, rb) if ra["apr_pct"] < rb["apr_pct"] else (rb, ra)
            net = sh["apr_pct"] - lo["apr_pct"]
            if net < CROSS_MIN_APR:
                continue
            if best is None or net > best["net_apr"]:
                best = {"base": base, "net_apr": round(net, 2), "long": lo, "short": sh,
                        "min_vol_usd": min(lo["vol24_usd"], sh["vol24_usd"])}
        if best:
            pairs.append(best)
    pairs.sort(key=lambda p: -p["net_apr"])
    over_min = len(pairs)
    pairs = pairs[:CROSS_MAX_PAIRS]

    # 상위 10개(바이낸스 포함)만 최근 5회 정산 이력 — 1.5초 예산
    hist_targets = [p for p in pairs
                    if p["long"]["venue"] == "Binance" or p["short"]["venue"] == "Binance"][:10]
    for p in hist_targets:
        p["_bn"] = "long" if p["long"]["venue"] == "Binance" else "short"
    hd = min(t0 + 5.9, time.monotonic() + 1.5)
    hist_map = fetch_funding_history([p[p["_bn"]]["symbol"] for p in hist_targets], notes, hd)

    for p in pairs:
        side = p.pop("_bn", None)
        st = cross_stability(p, side, hist_map.get(p[side]["symbol"]) if side else None)
        lp, sp = p["long"].get("px"), p["short"].get("px")
        p["cross_pct"] = round((sp / lp - 1.0) * 100.0, 3) if lp and sp else None
        p["stability_label"] = st["label"]
        p["stability_cls"] = st["cls"]
        p["stable_carry"] = bool(st["stable"])
        p["keep_pct"] = st.get("keep_pct")
        p["fixed_zero"] = bool(st.get("fixed_zero"))
        p["bn_hist_side"] = side

    # 지속형 먼저, 그 다음 순 스프레드 순 — 1회성 급등이 1순위로 못 올라온다.
    pairs.sort(key=lambda p: (0 if p["stable_carry"] else 1, -p["net_apr"]))

    fx = None
    try:
        rec, _src = latest_record()
        fx = ((rec or {}).get("kimchi") or {}).get("fx_usdkrw")
    except Exception:  # noqa: BLE001
        fx = None

    now = datetime.now(KST)
    return {
        "ok": True,
        "source": "scan_cross",
        "version": CROSS_VERSION,
        "scan_epoch": round(time.time()),
        "scan_ts_kst": now.isoformat(timespec="seconds"),
        "pairs": pairs,
        "stats": {
            "pairs_total": len(pairs),
            "over_min": over_min,
            "stable": len([p for p in pairs if p["stable_carry"]]),
            "over100": len([p for p in pairs if (p["net_apr"] or 0) >= 100]),
            "bases": len({p["base"] for p in pairs}),
            "collected": {"Binance": len(bn), "OKX": len(okx), "Gate": len(gate),
                          "Hyperliquid": len(hyper)},
            "probe": {"candidates": len(cands), "okx_rows": len(okx)},
            "hist_checked": len(hist_map),
        },
        "min_vol_usd": CROSS_MIN_VOL,
        "min_apr": CROSS_MIN_APR,
        "cost_pct": CROSS_COST,
        "fx_usdkrw": round(fx, 2) if fx else None,
        "notes": notes[-4:],
        "ms": round((time.monotonic() - t0) * 1000),
    }


def save_cross(rec):
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        tmp = CROSS_CACHE_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(rec, f, ensure_ascii=False)
        os.replace(tmp, CROSS_CACHE_PATH)
    except OSError:
        pass


def read_cross():
    try:
        with open(CROSS_CACHE_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return None


# ---------------------------------------------------------------- routes

@app.get("/")
def index():
    """단독 실행용: 같은 폴더의 index.html 서빙 (프런트가 상대경로 api/load·api/scan 호출)."""
    return send_from_directory(APP_DIR, "index.html")


@app.get("/api/load")
def load():
    t0 = time.monotonic()
    rec, source = latest_record()
    if rec:
        out = envelope(rec, source)
    else:
        out = {"ok": False, "error": "no_data", "items": [], "server_epoch": round(time.time())}
    cross = read_cross()
    if cross:
        out["cross"] = cross
    out["load_ms"] = round((time.monotonic() - t0) * 1000)
    return jsonify(out)


@app.post("/api/scan")
def scan():
    t0 = time.monotonic()
    collected = collect(t0)
    if not collected["rows"]:
        return jsonify(ok=False, error="binance_failed",
                       notes=collected["notes"][:6],
                       server_epoch=round(time.time()),
                       scan_ms=round((time.monotonic() - t0) * 1000)), 200

    record = build_record(collected, t0)
    app_logged = append_app_log(record)
    shared_logged, log_err = append_log(record)
    if not app_logged:
        save_cache(record)
    out = envelope(record, "scan")
    out["logged"] = app_logged or shared_logged
    out["shared_log"] = shared_logged
    if log_err and log_err not in ("dedupe", "no_log_path") and "Read-only file system" not in log_err:
        out["log_note"] = log_err
    out["scan_ms"] = round((time.monotonic() - t0) * 1000)
    out["load_ms"] = out["scan_ms"]
    return jsonify(out)


@app.post("/api/scan_cross")
def scan_cross():
    """선물↔선물 전용 스캔. 기존 /api/scan과 분리되어 4~6초 안에 끝난다."""
    t0 = time.monotonic()
    try:
        rec = collect_cross([])
    except Exception as e:  # noqa: BLE001
        return jsonify(ok=False, error="cross_failed", notes=[str(e)[:80]],
                       server_epoch=round(time.time()),
                       scan_ms=round((time.monotonic() - t0) * 1000)), 200

    if not any((rec.get("stats") or {}).get("collected", {}).values()):
        return jsonify(ok=False, error="venues_unavailable",
                       notes=(rec.get("notes") or [])[:4],
                       server_epoch=round(time.time()),
                       scan_ms=round((time.monotonic() - t0) * 1000)), 200

    save_cross(rec)
    rec["scan_ms"] = round((time.monotonic() - t0) * 1000)
    return jsonify(rec)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5000"))
    app.run(host="127.0.0.1", port=port, debug=False)
