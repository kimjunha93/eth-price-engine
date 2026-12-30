import calendar
import csv
import html
import json
import math
import os
import re
import statistics
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_CEILING, ROUND_DOWN, ROUND_FLOOR, ROUND_HALF_UP
from flask import Flask, jsonify, request

app = Flask(__name__)

APP_DIR = os.path.dirname(os.path.abspath(__file__))
GITHUB_BASE = "https://raw.githubusercontent.com/kimjunha93/eth-price-engine/main/market-data-v42"


def _pick_existing(cands, default):
    """__file__ 기준 상대 후보 중 실제로 존재하는 첫 경로. 없으면 default(상대)를 정규화해 돌려준다.

    같은 앱이 워크스페이스 배치(mini-apps/crypto-v50)와 저장소 사본
    (eth-price-engine/research/v8d-independent/mini_app/crypto-v50) 두 곳에 있을 수 있어
    어느 쪽에서도 절대경로 없이 저장소 데이터를 찾도록 깊이가 다른 후보를 차례로 본다.
    """
    for rel in cands:
        p = os.path.normpath(os.path.join(APP_DIR, rel))
        if os.path.exists(p):
            return p
    return os.path.normpath(os.path.join(APP_DIR, default))


# 깃허브 조회가 실패했을 때 읽는 로컬 사본(저장소 market-data-v42). ETH_DATA_DIR로 덮어쓸 수 있다.
LOCAL_BASE = os.environ.get("ETH_DATA_DIR") or _pick_existing(
    ["../../eth-price-engine/market-data-v42", "../../../../market-data-v42"],
    "../../eth-price-engine/market-data-v42")
BINANCE_KLINES = "https://data-api.binance.vision/api/v3/klines"
UPBIT_CANDLES = "https://api.upbit.com/v1/candles/days"
DATA_DIR = os.environ.get("DATA_DIR") or APP_DIR
STREAK_CACHE = os.path.join(DATA_DIR, "v7_streak_cache.json")
CATCHUP_CACHE = os.path.join(DATA_DIR, "v7_catchup_cache.json")
# The engine builds v7_e1 on a rolling run of this many daily bars (its KRW days feed),
# so the catch-up window has to be the same length to reproduce and extend it.
V7_HISTORY_BARS = 3000
V7_RULE = ("Close_USDT > SMA20_USDT and RSI14_USDT > 50 "
           "(exit when either breaks, next-day open, 0 params)")


def fetch_json(url, timeout=4):
    req = urllib.request.Request(url, headers={"User-Agent": "pickle-miniapp/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def load_repo_json(filename):
    try:
        return fetch_json(f"{GITHUB_BASE}/{filename}", timeout=4), "github"
    except Exception:
        local_path = os.path.join(LOCAL_BASE, filename)
        if os.path.exists(local_path):
            with open(local_path, "r", encoding="utf-8") as f:
                return json.load(f), "local_cache"
        return None, "unavailable"


def _num(v, nd=2):
    try:
        return round(float(v), nd)
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------- V7 exact streak
# The engine's V7 rule (Close_USDT > SMA20_USDT and RSI14_USDT > 50) is rebuilt here
# from the same Binance daily closes market-data-v42 uses, so the trailing run is not
# cut at the 30 bars the published record carries. Definitions are market_engine_v43's:
# plain SMA20 and Wilder RSI14 seeded on the first 14 changes.

def binance_klines(symbol, limit=1000, timeout=5, end_ms=None):
    url = f"{BINANCE_KLINES}?symbol={symbol}&interval=1d&limit={limit}"
    if end_ms:
        url += f"&endTime={int(end_ms)}"
    return fetch_json(url, timeout=timeout)


def _closed_daily(raw):
    """바이낸스 일봉 중 마감된 봉만 (오래된 순).

    - 지금 진행 중인 봉(UTC 일봉 마감 = 09:00 KST)은 버린다: 마감 시각 k[6] >= now.
    - 일봉 간격(24시간 − 1ms)이 아닌 봉, 시각을 읽을 수 없는 봉은 버린다.
    - 종가가 0 이하·NaN·inf인 봉은 버린다.
    - 같은 날짜가 겹치면 마지막 값 하나만 남기고 날짜 오름차순으로 돌려준다.
    """
    now_ms = datetime.now(timezone.utc).timestamp() * 1000
    by_day = {}
    for k in raw:
        try:
            open_ms, close_ms = int(k[0]), int(k[6])
            if close_ms >= now_ms:
                continue  # bar still forming, the engine drops it too
            if close_ms - open_ms != 86_400_000 - 1:
                continue  # 24시간 일봉이 아닌 봉(비정상 타임스탬프)
            close = float(k[4])
            if not math.isfinite(close) or close <= 0:
                continue
            day = datetime.fromtimestamp(open_ms / 1000, timezone.utc).date().isoformat()
        except Exception:
            continue
        by_day[day] = (day, close)
    return [by_day[d] for d in sorted(by_day)]


def binance_daily_closes(symbol, limit=1000, timeout=5, end_ms=None):
    return _closed_daily(binance_klines(symbol, limit=limit, timeout=timeout, end_ms=end_ms))


def binance_daily_bars(symbol, need=V7_HISTORY_BARS, timeout=6):
    """The newest `need` finished daily bars, oldest first, read back page by page."""
    rows, end_ms = [], None
    for _ in range(6):
        if len(rows) >= need:
            break
        raw = binance_klines(symbol, limit=1000, timeout=timeout, end_ms=end_ms)
        if not raw:
            break
        page = _closed_daily(raw)
        if not page:
            break
        rows = page + rows
        end_ms = int(datetime.fromisoformat(page[0][0]).replace(tzinfo=timezone.utc).timestamp() * 1000) - 1
        if len(raw) < 1000:
            break
    return rows[-need:]


def sma_series(vals, k=20):
    return [None] * (k - 1) + [sum(vals[i - k + 1:i + 1]) / k for i in range(k - 1, len(vals))]


def rsi_series(vals, k=14):
    n = len(vals)
    out = [None] * n
    if n <= k:
        return out
    ch = [vals[i + 1] - vals[i] for i in range(n - 1)]

    def pct(ag, al):
        return 100.0 - 100.0 / (1.0 + ag / al) if al else (100.0 if ag else 50.0)

    ag = sum(max(c, 0.0) for c in ch[:k]) / k
    al = sum(max(-c, 0.0) for c in ch[:k]) / k
    out[k] = pct(ag, al)
    for i in range(k + 1, n):
        ag = ((k - 1) * ag + max(ch[i - 1], 0.0)) / k
        al = ((k - 1) * al + max(-ch[i - 1], 0.0)) / k
        out[i] = pct(ag, al)
    return out


def v7_signal_series(rows):
    closes = [r[1] for r in rows]
    m20 = sma_series(closes, 20)
    rsi = rsi_series(closes, 14)
    out = []
    for i, close in enumerate(closes):
        long_now = m20[i] is not None and rsi[i] is not None and close > m20[i] and rsi[i] > 50
        out.append("LONG" if long_now else "CASH")
    return out


def v7_switch_price(closes):
    """다음 일봉 종가가 이 값 '초과'면 LONG, '이하'면 CASH가 되는 V7 전환 경계.

    verified.py `boundary`와 같은 식. V7 = 종가 > SMA20 그리고 RSI14 > 50이므로 다음 종가 P는
      · SMA20: (sum(c[-19:]) + P) / 20 < P  ⟺  P > sum(c[-19:]) / 19
      · RSI14: Wilder (평균 상승 − 평균 하락) = diff 이면 다음 diff' = (13*diff + (P − c[-1])) / 14,
               RSI14 > 50 ⟺ diff' > 0  ⟺  P > c[-1] − 13*diff
    둘 다 넘어야 LONG이므로 경계는 둘 중 큰 값(max). 현재 LONG인 종목도 이 값 이하로 내려오면
    CASH로 바뀌므로 진입·청산에 같은 경계 하나를 쓴다(반대쪽 조건은 '이하' 쪽으로 걸린다).
    돌려주는 값: (전환 경계, SMA20 경계, RSI14=50 경계).
    """
    if len(closes) < 20:
        return None, None, None
    delta = [b - a for a, b in zip(closes, closes[1:])]
    diff = sum(delta[:14]) / 14
    for d in delta[14:]:
        diff = (13 * diff + d) / 14
    sma_bound = sum(closes[-19:]) / 19
    rsi_bound = closes[-1] - 13 * diff
    return max(sma_bound, rsi_bound), sma_bound, rsi_bound


def read_streak_cache(as_of):
    try:
        with open(STREAK_CACHE, "r", encoding="utf-8") as f:
            cached = json.load(f)
        if as_of and cached.get("as_of") == as_of and cached.get("coins"):
            return cached["coins"]
    except Exception:
        pass
    return None


def write_streak_cache(as_of, coins):
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(STREAK_CACHE, "w", encoding="utf-8") as f:
            json.dump({"as_of": as_of, "coins": coins,
                       "checked_utc": datetime.now(timezone.utc).isoformat()}, f)
    except Exception:
        pass


def v7_streaks(v7_raw):
    """How many bars in a row each coin has been in its current state, and since when.

    Only trustworthy when the recomputed last 30 signals agree with the published trail;
    otherwise the page keeps its old 30-day-bounded wording rather than a wrong number.
    """
    as_of = (v7_raw.get("as_of_bar_utc") or "")[:10]
    cached = read_streak_cache(as_of)
    if cached:
        return cached

    out = {}
    for coin in ("BTC", "ETH"):
        rec = {"signal": None, "streak_days": None, "since_date": None, "exact": False,
               "source": "unavailable"}
        try:
            rows = binance_daily_closes(coin + "USDT")
            if not rows:
                raise RuntimeError("empty klines")
            # count up to the same bar the card shows, never past it
            if as_of:
                cut = [i for i, (d, _) in enumerate(rows) if d == as_of]
                if not cut:
                    raise RuntimeError("as_of bar missing")
                rows = rows[:cut[0] + 1]
            sig = v7_signal_series(rows)
            day_index = {d: i for i, (d, _) in enumerate(rows)}
            published = (v7_raw.get("recent") or {}).get(coin) or []
            checked = mismatch = 0
            for row in published:
                i = day_index.get(row.get("day"))
                if i is None:
                    continue
                checked += 1
                if sig[i] != row.get("signal"):
                    mismatch += 1

            streak = 0
            for s in reversed(sig):
                if s == sig[-1]:
                    streak += 1
                else:
                    break
            capped = streak >= len(rows) - 25
            rec = {
                "signal": sig[-1],
                "streak_days": streak,
                "since_date": rows[len(rows) - streak][0] if 0 < streak < len(rows) else None,
                "exact": bool(checked >= 20 and mismatch == 0 and not capped),
                "capped": capped,
                "checked_bars": checked,
                "mismatch_bars": mismatch,
                "scanned_bars": len(rows),
                "last_day": rows[-1][0],
                "source": "binance_recompute",
            }
        except Exception as exc:
            rec["error"] = type(exc).__name__
        out[coin] = rec

    if as_of and any(v.get("source") == "binance_recompute" for v in out.values()):
        write_streak_cache(as_of, out)
    return out


# ------------------------------------------------------- V7 catch-up to the last close
# The published shadow record is written by the engine's workflow on its own schedule, so
# its last bar can be a day behind the market. Everything here rebuilds the very same
# v7_e1 bars from Binance's own daily closes and carries the block forward to the newest
# finished bar, but only after every bar the record already published has been re-derived
# and found identical. If that check fails, the record is left exactly as it is.

def v7_action(prev_signal, signal):
    """The trade the signal implies against the previous bar (the engine's own wording)."""
    if prev_signal is None:
        return "INIT_LONG" if signal == "LONG" else "INIT_CASH"
    if signal == "LONG":
        return "HOLD_LONG" if prev_signal == "LONG" else "ENTER_LONG"
    return "EXIT_TO_CASH" if prev_signal == "LONG" else "STAY_CASH"


def upbit_day_fx(coin, day, usdt_close, fallback=None):
    """KRW per USDT on `day`: Upbit's KRW close over Binance's USDT close, as the engine does."""
    if not usdt_close:
        return fallback
    try:
        candles = fetch_json(f"{UPBIT_CANDLES}?market=KRW-{coin}&count=8", timeout=3)
        for c in candles:
            if (c.get("candle_date_time_utc") or "")[:10] == day:
                return round(float(c["trade_price"]) / usdt_close, 6)
    except Exception:
        pass
    try:
        tick = fetch_json(f"https://api.upbit.com/v1/ticker?markets=KRW-{coin}", timeout=3)
        if tick:
            return round(float(tick[0]["trade_price"]) / usdt_close, 6)
    except Exception:
        pass
    return fallback


def read_catchup_cache():
    try:
        with open(CATCHUP_CACHE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def write_catchup_cache(block, streaks, fx_map, meta, latest):
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        tmp = CATCHUP_CACHE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"written_day": datetime.now(timezone.utc).date().isoformat(),
                       "checked_latest": latest, "block": block,
                       "streaks": streaks, "fx": fx_map, "meta": meta}, f)
        os.replace(tmp, CATCHUP_CACHE)
    except Exception:
        pass


def v7_catchup(v7_raw, fx_fallback):
    """v7_e1 carried forward to the newest finished Binance daily bar.

    Returns (block, streaks, fx_map, meta); block is None when the record already holds
    the newest bar. Raises when the re-derivation of the published bars does not agree.
    """
    pub_as_of = (v7_raw.get("as_of_bar_utc") or "")[:10]
    bars = {}
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = {c: pool.submit(binance_daily_bars, c + "USDT") for c in ("BTC", "ETH")}
        for c, fut in futures.items():
            bars[c] = fut.result()
    for c, rows in bars.items():
        if not rows:
            raise RuntimeError(f"{c}: no daily bars")
    latest = min(rows[-1][0] for rows in bars.values())
    for c in bars:
        bars[c] = [r for r in bars[c] if r[0] <= latest]
    if pub_as_of and latest <= pub_as_of:
        return None, None, None, {"latest": latest, "published_as_of": pub_as_of}

    rule = v7_raw.get("rule") or V7_RULE
    coins_out, recent_out, history_out, streaks_out, fx_out = {}, {}, {}, {}, {}
    checked_all = mismatch_all = 0
    for coin, rows in bars.items():
        days = [r[0] for r in rows]
        closes = [r[1] for r in rows]
        m20 = sma_series(closes, 20)
        r14 = rsi_series(closes, 14)
        sig = [("LONG" if m20[i] is not None and r14[i] is not None
                and closes[i] > m20[i] and r14[i] > 50 else "CASH") for i in range(len(closes))]

        # The published trail is the yardstick: same bar, same signal, same numbers.
        index = {d: i for i, d in enumerate(days)}
        checked = mismatch = 0
        for row in ((v7_raw.get("recent") or {}).get(coin) or []):
            i = index.get(row.get("day"))
            if i is None:
                continue
            checked += 1
            off = sig[i] != row.get("signal")
            if not off and isinstance(row.get("close_usdt"), (int, float)):
                off = abs(closes[i] - float(row["close_usdt"])) > 0.02
            if not off and isinstance(row.get("sma20_usdt"), (int, float)):
                off = m20[i] is None or abs(m20[i] - float(row["sma20_usdt"])) > 0.05
            if not off and isinstance(row.get("rsi14_usdt"), (int, float)):
                off = r14[i] is None or abs(r14[i] - float(row["rsi14_usdt"])) > 1e-6
            if off:
                mismatch += 1
        checked_all += checked
        mismatch_all += mismatch
        if checked < 20 or mismatch:
            raise RuntimeError(f"{coin}: published bars do not re-derive ({mismatch}/{checked} off)")

        n = len(days)
        entries = []
        for i in range(max(0, n - 30), n):
            f2 = m20[i] is not None and closes[i] > m20[i]
            f4 = r14[i] is not None and r14[i] > 50
            s = "LONG" if (f2 and f4) else "CASH"
            prev_sig = sig[i - 1] if i else None
            entries.append(dict(
                day=days[i], close_usdt=closes[i], sma20_usdt=m20[i], rsi14_usdt=r14[i],
                f2_above_sma20=bool(f2), f4_rsi_above_50=bool(f4), signal=s,
                action_vs_prev_day=v7_action(prev_sig, s),
                prev_day=days[i - 1] if i else None, prev_signal=prev_sig, rule=rule))
        coins_out[coin] = entries[-1]
        recent_out[coin] = entries

        streak = 0
        for s in reversed(sig):
            if s == sig[-1]:
                streak += 1
            else:
                break
        streaks_out[coin] = dict(
            signal=sig[-1], streak_days=streak,
            since_date=days[n - streak] if 0 < streak < n else None,
            exact=True, capped=streak >= n - 25, checked_bars=checked, mismatch_bars=mismatch,
            scanned_bars=n, last_day=days[-1], source="binance_realtime_catchup")

        longs = sum(1 for s in sig if s == "LONG")
        history_out[coin] = dict(bars=n, first_day=days[0], last_day=days[-1], long_bars=longs,
                                 long_share_pct=round(100.0 * longs / n, 2))
        fx_out[coin] = upbit_day_fx(coin, days[-1], closes[-1], (fx_fallback or {}).get(coin))

    added = sum(1 for d in [bars[c][-1][0] for c in bars] if not pub_as_of or d > pub_as_of)
    new_days = sorted({d for c in bars for d, _ in bars[c] if not pub_as_of or d > pub_as_of})
    meta = dict(data_source="binance_realtime_catchup", published_as_of=pub_as_of, as_of=latest,
                latest=latest, days_added=len(new_days), verified_bars=checked_all,
                mismatch_bars=mismatch_all, fx={c: fx_out.get(c) for c in fx_out},
                checked_utc=datetime.now(timezone.utc).isoformat(timespec="seconds"))
    block = dict(v7_raw)
    block.update(as_of_bar_utc=latest + "T00:00:00+00:00", status="ok", coins=coins_out,
                 recent=recent_out, history=history_out, data_source="binance_realtime_catchup")
    return block, streaks_out, fx_out, meta


def v7_catchup_cached(v7_raw, fx_fallback):
    """One Binance read per UTC day: a finished bar cannot change once it has closed."""
    pub_as_of = (v7_raw.get("as_of_bar_utc") or "")[:10]
    today = datetime.now(timezone.utc).date().isoformat()
    cached = read_catchup_cache() or {}
    checked = (cached.get("checked_latest") or "")[:10]
    fresh = cached.get("written_day") == today
    if fresh and checked and checked <= (pub_as_of or ""):
        return None, None, None, {"latest": checked, "published_as_of": pub_as_of}
    if fresh and cached.get("block"):
        return (cached["block"], cached.get("streaks") or {}, cached.get("fx") or {},
                cached.get("meta") or {})
    try:
        result = v7_catchup(v7_raw, fx_fallback)
    except Exception:
        # A read that fails now is no reason to drop back to an older record than the one
        # already verified: keep the last block while it is ahead of the published one.
        if cached.get("block") and checked > (pub_as_of or ""):
            meta = dict(cached.get("meta") or {}, live_check="failed")
            return (cached["block"], cached.get("streaks") or {}, cached.get("fx") or {}, meta)
        raise
    block, streaks, fx_map, meta = result
    write_catchup_cache(block, streaks, fx_map, meta, meta.get("latest") or "")
    return result


# ------------------------------------------------------------- 하락장 경보 (bear alarm)
# 참고용 화재경보기. 평소엔 꺼져 있고, 장기 추세(200일선) 아래로 내려가고 50/200일선
# 데드크로스가 확인될 때만 켜진다. 계산은 페이지가 이미 쓰는 바이낸스 일봉 그대로.

BEAR_CACHE = os.path.join(DATA_DIR, "bear_alarm_cache.json")
BEAR_BARS = 300
BEAR_MIN_BARS = 210


def _sma_last(vals, k):
    if len(vals) < k:
        return None
    return sum(vals[-k:]) / k


def bear_alarm_from_rows(rows, source="binance_daily"):
    """Latest closed daily bar -> SMA20/50/200, RSI14, and the alarm level."""
    if len(rows) < BEAR_MIN_BARS:
        raise RuntimeError(f"only {len(rows)} daily bars")
    closes = [r[1] for r in rows]
    close = closes[-1]
    m20 = _sma_last(closes, 20)
    m50 = _sma_last(closes, 50)
    m200 = _sma_last(closes, 200)
    r14 = rsi_series(closes, 14)[-1]
    if m20 is None or m50 is None or m200 is None or r14 is None:
        raise RuntimeError("not enough history for SMA200/RSI14")
    dead_cross = m50 < m200
    below = close < m200
    if dead_cross and close < m20 and r14 < 50:
        level = "ACTIVE"          # 경보 켜짐 (하락장 진입)
    elif below:
        level = "WATCH"           # 주의 (200일선 아래)
    else:
        level = "OFF"             # 꺼짐 (평상시)
    return {
        "as_of": rows[-1][0],
        "close": round(close, 2),
        "sma20": round(m20, 2),
        "sma50": round(m50, 2),
        "sma200": round(m200, 2),
        "rsi14": round(r14, 1),
        "dist_sma200_pct": round((close / m200 - 1) * 100, 2),
        "dead_cross": bool(dead_cross),
        "below_sma200": bool(below),
        "bear_alarm_level": level,
        "sh1_active": bool(below and close < m50 and close < m20 and r14 < 45),
        "bars": len(rows),
        "source": source,
    }


def _bear_alarm_coin(coin):
    rows = binance_daily_bars(coin + "USDT", need=BEAR_BARS, timeout=6)
    return bear_alarm_from_rows(rows)


def _read_bear_cache():
    try:
        with open(BEAR_CACHE, "r", encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:
        return {}


def bear_alarm_coins():
    """BTC·ETH 하락장 경보 — 한 UTC 일에는 한 번만 바이낸스에서 새로 읽는다.

    마감된 일봉은 다시 바뀌지 않으므로 하루 한 번이면 충분하고, 읽기가 실패하면
    지난번에 확인한 값을 그대로 쓰되 stale 표시만 남긴다.
    """
    today = datetime.now(timezone.utc).date().isoformat()
    cached = _read_bear_cache()
    coins = dict(cached.get("coins") or {})
    if cached.get("written_day") == today and any(
            (v or {}).get("bear_alarm_level") for v in coins.values()):
        return coins

    fresh, got_any = {}, False
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = {c: pool.submit(_bear_alarm_coin, c) for c in ("BTC", "ETH")}
        for c, fut in futures.items():
            try:
                fresh[c] = fut.result()
                got_any = True
            except Exception as exc:
                prev = coins.get(c)
                fresh[c] = (dict(prev, stale=True) if prev else
                            {"bear_alarm_level": None, "source": "unavailable",
                             "error": type(exc).__name__})
    coins.update(fresh)
    if got_any:
        try:
            os.makedirs(DATA_DIR, exist_ok=True)
            tmp = BEAR_CACHE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"written_day": today, "coins": coins}, f)
            os.replace(tmp, BEAR_CACHE)
        except Exception:
            pass
    return coins


def attach_bear_alarm(coins):
    bear = bear_alarm_coins()
    for k in ("BTC", "ETH"):
        if coins.get(k) is not None:
            coins[k]["bear_alarm"] = bear.get(k)
    return coins


# ------------------------------------------------------------------- summaries

def summarize_coin(raw):
    if not raw:
        return None
    fresh = raw.get("fresh_calculation") or {}
    cands = fresh.get("candidates") or raw.get("candidates") or []
    cluster = fresh.get("cluster") or []
    cluster_names = {c.get("name") for c in cluster}

    simplified_cands = []
    for c in cands:
        simplified_cands.append({
            "group": c.get("group"),
            "name": c.get("name"),
            "price": round(float(c["price"])) if c.get("price") else None,
            "eligible": bool(c.get("eligible", False)),
            "in_cluster": c.get("name") in cluster_names,
        })

    return {
        "coin": raw.get("coin"),
        "daily_utc": raw.get("daily_utc"),
        "snapshot_price": round(float(raw["current"])) if raw.get("current") else None,
        "close": round(float(raw["close"])) if raw.get("close") else None,
        "target": round(float(raw["target"])) if raw.get("target") else None,
        "direction": raw.get("direction"),
        "atr": round(float(raw["atr"])) if raw.get("atr") else None,
        "rsi": round(float(raw["rsi"]), 1) if raw.get("rsi") is not None else None,
        "support": raw.get("support", 0),
        "status": raw.get("status"),
        "invalidation": round(float(raw["invalidation"])) if raw.get("invalidation") else None,
        "candidates": simplified_cands,
        "mvrv_status": (raw.get("mvrv_source") or {}).get("status"),
        "mvrv_value": round(float((raw.get("mvrv_source") or {}).get("latest_value")), 3)
        if (raw.get("mvrv_source") or {}).get("latest_value") is not None
        else None,
    }


def summarize_shadow(raw):
    if not raw:
        return None
    policy = raw.get("policy") or {}
    history = raw.get("history") or {}
    coins_out = {}
    for sym, c in (raw.get("coins") or {}).items():
        v6 = c.get("v6_usdt") or {}
        coins_out[sym] = {
            "target": round(float(v6["target"])) if v6.get("target") else None,
            "direction": v6.get("direction"),
            "support": v6.get("support", 0),
            "status": v6.get("status"),
            "fx": round(float(c["fx_krw_per_usdt"]), 2) if c.get("fx_krw_per_usdt") else None,
            "cluster_names": [x.get("name") if isinstance(x, dict) else x for x in (v6.get("cluster") or [])],
        }
    return {
        "daily_utc": raw.get("daily_utc"),
        "obs_count": history.get("observations", history.get("independent_forward_observations", 0)),
        "obs_min": policy.get("minimum_independent_forward_observations", 20),
        "eligible_for_review": bool(history.get("eligible_for_review", False)),
        "coins": coins_out,
    }


def _fx_for(raw, sym):
    coins = raw.get("coins") or {}
    fx = _num((coins.get(sym) or {}).get("fx_krw_per_usdt"), 4)
    if fx:
        return fx
    top = raw.get("fx_krw_per_usdt")
    if isinstance(top, dict):
        return _num(top.get(sym), 4)
    return _num(top, 4)


def summarize_v7(raw, streaks=None, fx_map=None):
    """V7(E1) parallel shadow: Close>SMA20 and RSI14>50, next-day action."""
    if not raw:
        return None
    streaks = streaks or {}
    fx_map = fx_map or {}
    coins_out = {}
    recent_out = {}
    long_share = {}
    for sym, c in (raw.get("coins") or {}).items():
        close_usdt = _num(c.get("close_usdt"), 2)
        sma20 = _num(c.get("sma20_usdt"), 2)
        fx = fx_map.get(sym) or _fx_for(raw, sym)
        gap = None
        if close_usdt and sma20:
            gap = round((close_usdt / sma20 - 1) * 100, 2)
        coins_out[sym] = {
            "day": c.get("day"),
            "as_of": c.get("day"),
            "close_usdt": close_usdt,
            "close_usd": close_usdt,          # 직전 마감 일봉 종가 (USD)
            "close_krw": round(close_usdt * fx) if close_usdt and fx else None,
            "fx": fx,
            "sma20_usdt": sma20,
            "gap_pct": gap,
            "rsi14": _num(c.get("rsi14_usdt"), 1),
            "f2": bool(c.get("f2_above_sma20")),
            "f4": bool(c.get("f4_rsi_above_50")),
            "signal": c.get("signal"),
            "action": c.get("action_vs_prev_day"),
            "prev_day": c.get("prev_day"),
            "prev_signal": c.get("prev_signal"),
        }
        rows = (raw.get("recent") or {}).get(sym) or []
        recent_out[sym] = [{"day": r.get("day"), "signal": r.get("signal")} for r in rows]
        streak = 0
        for r in reversed(rows):
            if r.get("signal") == "CASH":
                streak += 1
            else:
                break
        coins_out[sym]["cash_streak"] = streak
        coins_out[sym]["recent_bars"] = len(rows)
        long_share[sym] = _num(((raw.get("history") or {}).get(sym) or {}).get("long_share_pct"), 1)

        # ── exact trailing run (not cut at 30 bars) ──
        st = streaks.get(sym) or {}
        coins_out[sym]["streak_days"] = st.get("streak_days")
        coins_out[sym]["since_date"] = st.get("since_date")
        coins_out[sym]["streak_exact"] = bool(st.get("exact"))
        coins_out[sym]["streak_source"] = st.get("source")

        # ── trend-switch price: the SMA20 line itself, in USD and KRW ──
        basis = None
        trig_usd = sma20
        if trig_usd:
            basis = "sma20_usdt"
        elif close_usdt and gap is not None:
            trig_usd = _num(close_usdt / (1 + gap / 100), 2)
            basis = "derived_from_gap"
        coins_out[sym]["fx"] = fx
        coins_out[sym]["trigger_basis"] = basis
        coins_out[sym]["trigger_price_usd"] = trig_usd
        coins_out[sym]["trigger_price_krw"] = round(trig_usd * fx) if trig_usd and fx else None

    return {
        "as_of": raw.get("as_of_bar_utc"),
        "status": raw.get("status"),
        "rule": "Close_USDT > SMA20_USDT and RSI14_USDT > 50",
        "coins": coins_out,
        "recent": recent_out,
        "long_share": long_share,
    }


def summarize_funding(raw):
    """ETH 90-day relative funding: 3d avg bp/8h vs its own trailing distribution."""
    if not raw:
        return None
    return {
        "status": raw.get("status"),
        "symbol": raw.get("symbol"),
        "interval_hours": raw.get("interval_hours", 8),
        "avg_bp": _num(raw.get("funding_3d_avg_bp"), 4),
        "avg_bp_day": _num(raw.get("funding_3d_avg_bp_per_day"), 4),
        "p80": _num(raw.get("p80_threshold_bp"), 4),
        "p90": _num(raw.get("p90_threshold_bp"), 4),
        "mean": _num(raw.get("mean_bp"), 4),
        "stdev": _num(raw.get("stdev_bp"), 4),
        "z": _num(raw.get("z_score"), 2),
        "overheated": raw.get("overheated_q80"),
        "signal": raw.get("signal"),
        "sample_days": raw.get("sample_days"),
        "as_of": raw.get("as_of_utc"),
        "source": raw.get("source"),
        "errors": raw.get("errors") or [],
    }


def summarize_backtest(raw):
    if not raw:
        return {}
    out = {}
    for coin in ("BTC", "ETH"):
        c = raw.get(coin) or {}
        val = c.get("validation") or {}
        ret = c.get("retrospective") or {}
        out[coin] = {
            "val_dir_acc": round(float(val.get("day_direction_accuracy_conditional", 0)) * 100, 1),
            "val_hit": round(float(val.get("day_hit_rate_conditional", 0)) * 100, 1),
            "val_err": round(float(val.get("wave_log_error", 0)), 4),
            "ret_hit": round(float(ret.get("day_hit_rate_conditional", 0)) * 100, 1),
        }
    return out


def v7_payload(sh_raw):
    v7_raw = (sh_raw or {}).get("v7_e1")
    if not v7_raw:
        return None
    fx_map = {sym: _fx_for(sh_raw, sym) for sym in ("BTC", "ETH")}
    meta = {"data_source": "github",
            "published_as_of": (v7_raw.get("as_of_bar_utc") or "")[:10]}
    try:
        caught = v7_catchup_cached(v7_raw, fx_map)
    except Exception as exc:
        caught = None
        meta["catchup_error"] = type(exc).__name__
    if caught and caught[0]:
        block, streaks, fx_map2, meta = caught
        fx_map.update({k: v for k, v in (fx_map2 or {}).items() if v})
        out = summarize_v7(block, streaks, fx_map)
        out["data_source"] = "binance_realtime_catchup"
        out["catchup"] = meta
        return out
    out = summarize_v7(v7_raw, v7_streaks(v7_raw), fx_map)
    out["data_source"] = "github"
    if meta.get("catchup_error"):
        out["catchup"] = meta
    return out


# ------------------------------------- 빗썸 일봉 참고 통계 (현금 구간 · 유사 프랙탈)
# 아래 두 기능은 빗썸 원화마켓 일봉 전 역사(2013.12~, BTC 4,4xx봉 · ETH 3,3xx봉)만 쓴다. 규칙은 V7 그대로
# (종가 > 20일선 그리고 RSI14 > 50), 매매는 이 앱의 실측 관례대로 신호일 종가 진입·청산에
# 왕복 0.08%를 뺀 값이다. 기존 api/load·api/live 응답은 손대지 않고 별도 엔드포인트로만 낸다.

BITHUMB_DAYS_API = "https://api.bithumb.com/v1/candles/days"
BITHUMB_CACHE = os.path.join(DATA_DIR, "bithumb_daily_cache.json")
INSIGHTS_CACHE = os.path.join(DATA_DIR, "insights_cache.json")
BITHUMB_BARS = 6000        # 빗썸 일봉 전 역사(2013.12~ ≈ 4,500봉) — 저장 상한
BITHUMB_MIN_BARS = 400     # 이보다 적으면 통계를 내지 않는다
FRACTAL_WINDOW = 60        # 최근 60봉 종가 모양
FRACTAL_FWD = 30           # 이후 7·14·30일 수익률
FRACTAL_GAP = 60           # 고른 구간끼리 최소 60봉 비겹침(같은 사건 중복 방지)
FRACTAL_FROM = "2021-01-01"  # 동시 결합 프랙탈 후보 탐색 시작일(이 날짜 이후에 시작하는 60일 구간만)
FRACTAL_SKIP = 90          # 현재 구간과 겹치지 않도록 최근 90봉은 후보에서 뺀다
FRACTAL_CHART_FWD = 60     # 미니 차트: 고른 구간 이후 60일 실제 경로
JOINT_FWD = 60             # 동시 결합: 이후 60일까지 마감된 구간만 후보
# 동시 결합 4지표 가중치 — 가격 모양 45% · 낙폭 깊이 25% · RSI14 흐름 20% · 거래량 변화 10%
JOINT_WEIGHTS = (("price", 0.45), ("dd", 0.25), ("rsi", 0.20), ("vol", 0.10))
JOINT_DD_SCALE = 15.0      # 낙폭 %p 차이 → exp(-d/15)
JOINT_DEV_SCALE = 12.0     # 20일선 이격도 %p 차이 → exp(-d/12)
JOINT_RSI_SCALE = 15.0     # RSI 끝값 차이 → exp(-d/15)
JOINT_VOL_SCALE = 0.8      # 거래량 배율(20일 평균 대비) 차이 → exp(-d/0.8)
VOLUME_BACKFILL_SEC = 15.0 # 거래량 없는 옛 캐시를 한 번 채울 때 쓰는 예산
INSIGHTS_SCHEMA = 7        # 7 = 6 + 200일 장기 바닥 경보(long_bottom: BTC 200일선 괴리 · ETH 200일 볼밴 하단)
INSIGHTS_TTL_SEC = 3600
LONG_BOTTOM_FWD = 60       # 경보 후 승률을 재는 지평(일봉)
LONG_BOTTOM_COOLDOWN = 30  # 경보 사이 최소 간격(일봉) — 같은 바닥 구간을 반복해서 세지 않는다
BTC_LONG_BOTTOM_PCT = -35.0  # BTC: 200일선 대비 종가 괴리율이 이 값 이하이면 경보
ETH_BB200_MULT = 2.0         # ETH: 200일 볼린저밴드 하단 = MA200 - 2 × std200
V7_FEE_PCT = 0.08          # 왕복 수수료(%)
CASH_BUCKETS = (("1-9", "1~9일", 1, 9), ("10-19", "10~19일", 10, 19),
                ("20-29", "20~29일", 20, 29), ("30+", "30일 이상", 30, 10 ** 9))


def _read_json(path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default if default is not None else {}


def _write_json(path, payload):
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f)
        os.replace(tmp, path)
        return True
    except Exception:
        return False


def _kst_today():
    return (datetime.now(timezone.utc) + timedelta(hours=9)).date().isoformat()


def bithumb_day_page(coin, to_utc=None, count=200, timeout=6):
    url = "%s?market=KRW-%s&count=%d" % (BITHUMB_DAYS_API, coin, count)
    if to_utc:
        url += "&to=" + to_utc
    raw = fetch_json(url, timeout=timeout)
    if not isinstance(raw, list):
        raise RuntimeError("bithumb_candles_error")
    return raw


def _bithumb_closed_rows(raw, today_kst):
    """빗썸 일봉을 [일자(KST), 시가, 종가, 고가, 저가, 거래량]으로(오래된 순).

    - 빗썸 KRW 일봉은 KST 00:00 시작 → 다음 날 00:00 KST 마감이다. 오늘(KST) 봉과
      미래 날짜 봉은 아직 마감되지 않았으므로 버린다.
    - 일봉 시작 시각이 KST 자정(00:00:00)이 아니거나 날짜를 읽을 수 없는 봉은 버린다
      (비정상 타임스탬프 · 장중 봉 방어).
    - 시·고·저·종가가 0 이하·NaN·inf인 봉은 버린다.
    - 거래량이 없거나 0 이하·NaN이면 None(누락)으로 둔다 — 0배 거래량으로 신호·비율을
      흔들지 않기 위해서다.
    - 같은 날짜 봉이 겹치면 마지막 값 하나만 남긴다.
    """
    rows = {}
    for c in raw:
        try:
            ts = str(c["candle_date_time_kst"])
            dt = datetime.strptime(ts[:19], "%Y-%m-%dT%H:%M:%S")
            if (dt.hour, dt.minute, dt.second) != (0, 0, 0):
                continue                      # 일봉이 아닌 봉(비정상 타임스탬프)
            day = dt.date().isoformat()
            if day >= today_kst:
                continue                      # 아직 마감 전인 당일 봉 · 미래 날짜
            op = float(c["opening_price"])
            hi = float(c["high_price"])
            lo = float(c["low_price"])
            cl = float(c["trade_price"])
            if not all(math.isfinite(x) and x > 0 for x in (op, hi, lo, cl)):
                continue
            vol = c.get("candle_acc_trade_volume")
            if vol in (None, ""):
                v = None
            else:
                v = float(vol)
                if not math.isfinite(v) or v <= 0:
                    v = None                  # 거래량 누락·이상치
            rows[day] = [day, op, cl, hi, lo, v]
        except Exception:
            continue
    oldest_utc = raw[-1].get("candle_date_time_utc") if raw else None
    return [rows[d] for d in sorted(rows)], oldest_utc


def _bars_have_volume(bars):
    return bool(bars) and all(
        len(r) >= 6 and isinstance(r[5], (int, float))
        and math.isfinite(r[5]) and r[5] > 0 for r in bars)


def bithumb_daily_bars(coin, budget_sec=7.0, max_pages=48):
    """마감된 빗썸 일봉 전 역사 — 처음 한 번은 2013.12(빗썸 최초 봉)까지 백필, 이후 하루 1회 증분.

    v1/candles/days 를 to= 페이지네이션으로 내려가며 len(raw) < 200(마지막 페이지)이 될 때까지
    받아 캐시에 저장한다. 전 역사가 채워진 뒤에는 하루 한 번 첫 페이지(최신 200봉)만 읽어
    새로 마감된 봉을 앞에 붙이고, 그 페이지가 이미 아는 날과 겹치면 바로 멈춘다.
    요청 하나의 10초 제한 안에 다 못 받으면 history_complete=False 로 저장하고, 다음 호출이
    oldest_utc 부터 이어서 받는다.
    """
    cache = _read_json(BITHUMB_CACHE, {})
    coins = dict(cache.get("coins") or {})
    entry = dict(coins.get(coin) or {})
    bars = [list(r) for r in (entry.get("bars") or [])]
    today = _kst_today()
    have_vol = _bars_have_volume(bars)
    complete = bool(entry.get("history_complete")) and bool(bars)
    if entry.get("fetched_day") == today and complete and have_vol:
        return bars, {"refreshed": False, "fetched_day": today, "complete": True,
                      "bars": len(bars)}

    by_day = {r[0]: r for r in bars}
    known = set(by_day)
    known_oldest = bars[0][0] if bars else None
    resume_utc = entry.get("oldest_utc") if (bars and not complete) else None
    oldest_seen = entry.get("oldest_utc")
    deadline = time.time() + (VOLUME_BACKFILL_SEC if (not have_vol and not complete) else budget_sec)
    to_utc = None
    pages = errors = 0
    while pages < max_pages and time.time() < deadline:
        try:
            raw = bithumb_day_page(coin, to_utc, timeout=4)
        except Exception:
            errors += 1
            break
        page, oldest_utc = _bithumb_closed_rows(raw, today)
        if raw and oldest_utc and (not oldest_seen or oldest_utc < oldest_seen):
            oldest_seen = oldest_utc
        if not page:
            break
        for r in page:
            by_day[r[0]] = r
        pages += 1
        if len(raw) < 200:
            complete = True          # 빗썸이 주는 가장 오래된 봉까지 내려옴
            break
        if complete and (any(r[0] in known for r in page)
                         or (known_oldest and page[0][0] <= known_oldest)):
            break                    # 증분: 최신 페이지가 캐시와 겹치면 끝
        if not complete and resume_utc and to_utc is None:
            to_utc = resume_utc      # 지난번 백필이 멈춘 지점부터 이어서
        else:
            to_utc = oldest_utc
        time.sleep(0.2)          # 빗썸이 연속 요청을 막지 않도록
    if pages:
        bars = [by_day[d] for d in sorted(by_day)][-BITHUMB_BARS:]
        coins[coin] = {"bars": bars, "fetched_day": today, "history_complete": complete,
                       "oldest_utc": oldest_seen}
        cache["coins"] = coins
        cache["written_day"] = today
        _write_json(BITHUMB_CACHE, cache)
    return bars, {"refreshed": bool(pages), "fetched_day": entry.get("fetched_day"),
                  "pages": pages, "errors": errors, "volume": _bars_have_volume(bars),
                  "complete": complete, "bars": len(bars)}


# ------------------------------------- 메이저 Top 10 V7 시그널 (종목별 마감 시각 일봉)
# 코인과 같은 V7 규칙(종가 > 20일선 그리고 RSI14 > 50 → 보유, 하나라도 깨지면 현금)을
# 빗썸 원화마켓 메이저 10종목에 그대로 적용한다. 일봉은 빗썸 1시간봉(v1/candles/minutes/60)을
# 종목별 최적 마감 시각(KST) 기준 24시간 일봉으로 재구성한 것이고, 마감된 일봉은 다시 바뀌지
# 않으므로 종목의 마감 시각이 지날 때만 그 종목을 다시 읽는다(아래 TOP10_CLOSE_HOUR).
# 200일 장기 바닥 배지(insights.long_bottom)는 BTC·ETH 전용이라 이 둘에만 붙는다.

TOP10_PAGE = 200          # 빗썸 분봉 API 한 번에 주는 최대 봉 수
TOP10_BARS = 400          # 400일 ≈ 20일선·RSI14·연속 일수·SMA200에 충분(기존 일봉 워밍업과 같은 깊이)
TOP10_MIN_BARS = 60
TOP10_ASSETS = (
    ("BTC", "비트코인"), ("ETH", "이더리움"), ("XRP", "리플"), ("SOL", "솔라나"),
    ("DOGE", "도지코인"), ("ADA", "에이다"), ("AVAX", "아발란체"), ("LINK", "체인링크"),
    ("TRX", "트론"), ("BCH", "비트코인캐시"),
)
TOP10_LONG_BOTTOM = ("BTC", "ETH")   # 200일 장기 바닥 '매수' 배지는 이 둘만 (하락장 경보는 10종목 전부)
# 1군 / 2군 — 같은 V7 규칙을 5.5년(상장 이후) 돌린 종목별 연복리 실측으로 나눈 두 그룹.
#   1군(SOL +62.8 · ETH +52.1 · AVAX +39.1 · BTC +35.8 · XRP +34.0 · DOGE +30.6%)
#   2군(TRX +22.7 · ADA · BCH · LINK → +13~23%)
# 배지는 판단(보유/현금)이 아니라 종목의 등급이라 신호 칩과 다른 색으로 둔다.
TOP10_TIER1 = ("SOL", "ETH", "AVAX", "BTC", "XRP", "DOGE")
TOP10_TIER2 = ("TRX", "ADA", "BCH", "LINK")
TOP10_TIER_META = {
    1: {"label": "1군", "symbols": list(TOP10_TIER1), "cagr_pct": "+30~63%",
        "note": "에이스 6종목 · 5.5년 V7 연복리 +30~63%"},
    2: {"label": "2군", "symbols": list(TOP10_TIER2), "cagr_pct": "+13~23%",
        "note": "보조 4종목 · 5.5년 V7 연복리 +13~23%"},
}
# ------------------------------------- 종목별 마감 시각(KST) V7 — 빗썸 1시간봉 → 일봉 재구성
# 전 역사(상장 첫 봉~2026-12-23) 24개 마감 시간대 V7(E1) 백테스트에서 뽑은 종목별 1등 마감 시간을
# 사용자가 확정(2026-12-25). 빗썸 1시간봉(v1/candles/minutes/60)을 그 시각 기준 일봉으로 다시
# 묶어 Close > SMA20 그리고 RSI14 > 50 신호와 상승 전환선(필요 종가)을 계산한다.
#   · 일봉 라벨 D = 마감 시점의 KST 날짜. 그 봉은 (D-1) H:00 ~ D (H-1):00 KST 24개 1시간봉이고,
#     종가는 D (H-1):00 봉(마감 D H:00)의 종가다. 24시간이 모두 찬 날만 쓴다.
#   · LINK(0시)는 기존 빗썸 일봉과 같은 봉이다(라벨만 하루 차이: 0시 일봉 D ↔ 일봉 라벨 D-1).
#   · 캐시: 종목별로 400일(9,600시간 = 48페이지)을 모아 두고, 그 종목의 마감 시각이 지나면
#     최신 1페이지(200시간 ≈ 8일)만 다시 받아 최근 일봉을 덮어써 증분 갱신한다.
#     캐시가 비어 있으면(콜드 스타트) 요청 시간 예산 안에서 페이지를 이어 받아 차곡차곡 쌓는다.
TOP10_CLOSE_HOUR = {
    "BTC": 20, "ETH": 17, "XRP": 22, "SOL": 17, "DOGE": 14,
    "ADA": 6, "AVAX": 23, "LINK": 0, "TRX": 20, "BCH": 22,
}
TOP10_HOURLY_API = "https://api.bithumb.com/v1/candles/minutes/60"
TOP10_HOURLY_CACHE = os.path.join(DATA_DIR, "top10_hourly_cache.json")
TOP10_HOURLY_SCHEMA = 1
TOP10_HOURLY_PAGE = 200           # 빗썸 1시간봉 한 페이지(분봉 API 최대 200봉)
TOP10_HOURLY_DAYS = TOP10_BARS    # 400일 — SMA200·closes_hist 260까지 기존과 같은 깊이
TOP10_HOURLY_MIN_DAYS = 100       # RSI14 Wilder 안정화 최소 일수(≈ 2,400시간) — 이보다 적으면 신호를 내지 않는다
TOP10_HOURLY_BUDGET_SEC = 0.9     # 요청 한 번에 1시간봉 갱신에 쓰는 최대 시간(/api/live 1~2초 유지)
TOP10_CLOSE_GRACE_SEC = 90        # 마감 정각 직후 마지막 1시간봉 확정을 기다리는 여유


def _kst_naive_now():
    return (datetime.now(timezone.utc) + timedelta(hours=9)).replace(tzinfo=None)


def top10_expected_closed_day(H, now_kst=None):
    """마감 시각 H:00 KST 기준, 지금 마감이 끝난 마지막 일봉의 라벨(마감 시점의 KST 날짜)."""
    now = now_kst or _kst_naive_now()
    return (now - timedelta(seconds=TOP10_CLOSE_GRACE_SEC) - timedelta(hours=int(H))).date().isoformat()


def top10_last_closed_bar_iso(H, day):
    """일봉 라벨 D와 마감 시각 H → 마지막 마감 봉의 시각 'D H:00:00+09:00'."""
    return "%sT%02d:00:00+09:00" % (day, int(H))


def bithumb_hour_page(coin, to_kst=None, count=TOP10_HOURLY_PAGE, timeout=5):
    """빗썸 1시간봉 한 페이지(최신 → 과거). `to`는 그 시각의 캔들은 빼는 KST 기준 시각."""
    url = "%s?market=KRW-%s&count=%d" % (TOP10_HOURLY_API, coin, count)
    if to_kst:
        url += "&to=" + to_kst
    raw = fetch_json(url, timeout=timeout)
    if not isinstance(raw, list):
        raise RuntimeError("bithumb_hourly_error")
    return raw


def _bithumb_hour_rows(raw, now_kst):
    """빗썸 1시간봉 → {시작 시각 KST 'YYYY-MM-DDTHH:00:00': (시가, 고가, 저가, 종가, 거래량)}.

    아직 마감되지 않은 진행 중 시간봉(시작 + 1시간 > now)과 비정상 값은 버린다.
    """
    out = {}
    for c in raw or []:
        try:
            ts = str(c.get("candle_date_time_kst") or "")[:19]
            t = datetime.strptime(ts, "%Y-%m-%dT%H:%M:%S")
            if t.minute or t.second:
                continue
            if t + timedelta(hours=1) > now_kst:
                continue                      # 진행 중인 시간봉
            op, hi, lo, cl = (float(c["opening_price"]), float(c["high_price"]),
                              float(c["low_price"]), float(c["trade_price"]))
            if not all(math.isfinite(x) and x > 0 for x in (op, hi, lo, cl)):
                continue
            try:
                vol = float(c.get("candle_acc_trade_volume") or 0.0)
            except (TypeError, ValueError):
                vol = 0.0
            if not math.isfinite(vol) or vol < 0:
                vol = 0.0
            out[ts] = (op, hi, lo, cl, vol)
        except Exception:
            continue
    return out


def _top10_daily_from_hours(hours, H):
    """1시간봉(시작 시각 KST 키) → 마감 H:00 KST 일봉. 24시간이 모두 찬 날만 남긴다.

    1시간봉 시작 시각 t를 (t + (24-H)시간)의 날짜로 묶으면 그 날짜 D가 마감 시점(D H:00 KST)의
    날짜다. 봉을 연 순서대로 시가·종가를, 최고·최저·거래량 합을 낸다.
    반환: {라벨 D: [D, 시가, 종가, 고가, 저가, 거래량]} (기존 빗썸 일봉과 같은 열 순서)
    """
    agg = {}
    for ts, v in (hours or {}).items():
        try:
            t = datetime.strptime(ts, "%Y-%m-%dT%H:%M:%S")
        except Exception:
            continue
        day = (t + timedelta(hours=24 - int(H))).strftime("%Y-%m-%d")
        d = agg.get(day)
        if d is None:
            agg[day] = {"n": 1, "first": t, "last": t,
                        "o": v[0], "h": v[1], "l": v[2], "cl": v[3], "v": v[4]}
        else:
            d["n"] += 1
            if t < d["first"]:
                d["first"], d["o"] = t, v[0]
            if t > d["last"]:
                d["last"], d["cl"] = t, v[3]
            if v[1] > d["h"]:
                d["h"] = v[1]
            if v[2] < d["l"]:
                d["l"] = v[2]
            d["v"] += v[4]
    out = {}
    for day, d in agg.items():
        if d["n"] != 24:
            continue
        out[day] = [day, round(d["o"], 6), round(d["cl"], 6),
                    round(d["h"], 6), round(d["l"], 6), round(d["v"], 6)]
    return out


def _top10_hourly_coin_refresh(coin, H, entry, now_kst, deadline):
    """종목 하나의 1시간봉 캐시를 최신 마감 일봉까지 맞춘다(증분) · 캐시가 없으면 콜드 빌드를 잇는다.

    deadline(monotonic) 안에서만 빗썸을 호출한다. 시간이 모자라 남긴 페이지는 다음 호출이 이어 받고,
    그때까지는 이미 받아 둔 일봉으로 계산한다. 반환: (entry, 받은 페이지 수)
    """
    entry = dict(entry or {})
    H = int(H)
    entry["close_hour_kst"] = H
    bars_map = {r[0]: list(r) for r in (entry.get("bars") or [])}
    expected = top10_expected_closed_day(H, now_kst)
    depth_done = bool(entry.get("depth_done"))
    prev_newest = max(bars_map) if bars_map else None
    if depth_done and prev_newest and prev_newest >= expected and len(bars_map) >= TOP10_HOURLY_MIN_DAYS:
        return entry, 0                   # 이미 최신 마감 봉까지 있고 깊이도 찼다

    need_newest = (not prev_newest) or (prev_newest < expected)
    to_kst = None if need_newest else entry.get("oldest_hour_kst")
    hours = {}
    pages = 0
    while True:
        if pages and time.monotonic() >= deadline:
            break
        try:
            raw = bithumb_hour_page(coin, to_kst, timeout=4)
        except Exception:
            break                         # 실패하면 받아 둔 것까지; 다음 호출이 이어서 받는다
        pages += 1
        if not raw:
            depth_done = True             # 빗썸이 주는 가장 오래된 봉까지 내려옴(상장 초기)
            break
        for k, v in _bithumb_hour_rows(raw, now_kst).items():
            hours[k] = v
        days = _top10_daily_from_hours(hours, H)
        bars_map.update(days)
        oldest_raw = str(raw[-1].get("candle_date_time_kst") or "")[:19]
        oldest_prev = entry.get("oldest_hour_kst")
        if oldest_raw and (not oldest_prev or oldest_raw < oldest_prev):
            entry["oldest_hour_kst"] = oldest_raw
        if need_newest and prev_newest and days and min(days) <= prev_newest:
            need_newest = False           # 캐시의 마지막 봉까지 닿았다
        if len(raw) < TOP10_HOURLY_PAGE or not oldest_raw:
            depth_done = True
        if len(bars_map) >= TOP10_HOURLY_DAYS:
            depth_done = True
            need_newest = False
        if depth_done and not need_newest:
            break
        to_kst = oldest_raw
    if pages:
        ordered = sorted(bars_map)
        entry["bars"] = [bars_map[d] for d in ordered][-TOP10_HOURLY_DAYS:]
        entry["depth_done"] = bool(depth_done or len(entry["bars"]) >= TOP10_HOURLY_DAYS)
        entry["updated_at"] = _kst_now_iso()
    entry.setdefault("bars", [])
    entry.setdefault("depth_done", bool(depth_done))
    return entry, pages


def top10_hourly_cached(budget_sec=TOP10_HOURLY_BUDGET_SEC):
    """10종목 1시간봉→마감 시각 일봉 캐시. 마감이 지났거나 아직 덜 쌓인 종목만 병렬로 갱신한다.

    갱신은 데몬 스레드로 종목마다 하나씩 돌고, 시간 예산(deadline)을 넘긴 스레드는 응답을 막지 않는다.
    캐시 쓰기는 여기(메인 스레드)서 한 번만 한다.
    """
    now_kst = _kst_naive_now()
    cache = _read_json(TOP10_HOURLY_CACHE, {})
    if not isinstance(cache, dict) or cache.get("schema") != TOP10_HOURLY_SCHEMA:
        cache = {"schema": TOP10_HOURLY_SCHEMA, "coins": {}}
    coins = dict(cache.get("coins") or {})
    need = []
    for sym, _label in TOP10_ASSETS:
        H = TOP10_CLOSE_HOUR[sym]
        e = coins.get(sym) or {}
        bars = e.get("bars") or []
        newest = bars[-1][0] if bars else None
        if (e.get("depth_done") and len(bars) >= TOP10_HOURLY_DAYS
                and newest and newest >= top10_expected_closed_day(H, now_kst)):
            continue
        need.append(sym)
    ready = sum(1 for s, _l in TOP10_ASSETS
                if len((coins.get(s) or {}).get("bars") or []) >= TOP10_HOURLY_MIN_DAYS)
    if not need:
        return coins, {"cache": "fresh", "refreshed": 0, "ready": ready, "total": len(TOP10_ASSETS)}

    deadline = time.monotonic() + max(0.2, float(budget_sec))
    results = {}
    rlock = threading.Lock()

    def _work(sym):
        try:
            entry, _pages = _top10_hourly_coin_refresh(
                sym, TOP10_CLOSE_HOUR[sym], coins.get(sym) or {}, now_kst, deadline)
            with rlock:
                results[sym] = (entry, None)
        except Exception as exc:
            with rlock:
                results[sym] = (None, type(exc).__name__)

    threads = [threading.Thread(target=_work, args=(s,), daemon=True) for s in need]
    for t in threads:
        t.start()
    wait_until = deadline + 1.4
    for t in threads:
        t.join(timeout=max(0.0, wait_until - time.monotonic()))
    with rlock:
        snapshot = dict(results)
    fresh, errors = {}, {}
    for sym in need:
        got = snapshot.get(sym)
        if got and got[0] is not None:
            fresh[sym] = got[0]
        else:
            errors[sym] = (got[1] if got else "timeout")
    for sym, entry in fresh.items():
        coins[sym] = entry
    if fresh:
        _write_json(TOP10_HOURLY_CACHE, {"schema": TOP10_HOURLY_SCHEMA, "coins": coins,
                                          "written_at": _kst_now_iso()})
    ready = sum(1 for s, _l in TOP10_ASSETS
                if len((coins.get(s) or {}).get("bars") or []) >= TOP10_HOURLY_MIN_DAYS)
    meta = {"cache": ("refreshed" if not errors else "partial"), "refreshed": len(fresh),
            "ready": ready, "total": len(TOP10_ASSETS)}
    if errors:
        meta["errors"] = errors
    return coins, meta


TOP10_LIVE_BARS = 60       # 실시간 RSI14를 이어 계산할 종가 수(워밍업)
MODEL_HIST_BARS = 260      # 모델 레이어용 종가 이력: BTC SMA200(200) + 20일 수익률 워밍업
RSI_TO_PCT = 0.05          # RSI 1포인트를 가격 0.05%로 환산 → 20포인트 ≈ 1%
# 거래량 배수 = 그날 거래량 ÷ 직전 20일 평균 거래량(그날 제외, sum(v[i-20:i])/20).
# Top 10 907건 V7 진입일 검증: 1.2배↑ 342건 승률 33.6%·건당 +6.26% vs 1.2배 미만 565건 22.8%·+1.07%.
# 장중 거래량 배수(volume_live_*)는 분모(종목 마감 시각 기준 24시간 일봉 거래량의 20일 평균)와
# 같은 24시간 기준인 빗썸 티커의 '최근 24시간 누적 거래량'(acc_trade_volume_24h)을 그대로 나눈다.
# (빗썸 acc_trade_volume은 KST 달력일 00:00~ 누적이라 종목별 마감 시각 일봉 평균과 기준이 달라 쓰지 않는다.)
VOL_RATIO_LOOKBACK = 20
VOL_RATIO_HOT = 1.2
VOL_PACE_MIN_FRAC = 1.0 / 12      # (폴백 전용) 달력일 누적을 쓸 때만 0시~2시를 2시간 경과로 본다
# ------------------------------------------ 급등·펀딩비 과열 경계 (참고 배지 전용)
# V7 / FZ2027-1 / V8-D의 신호·전환가·비중·원장 계산에는 전혀 쓰지 않는다.
#   1) 30일 급등 과열: 마감 일봉 종가 기준 close / close_30d_ago - 1 >= +50%
#   2) 펀딩비 과열: 최신 1회(8시간) 펀딩비 > +0.03% (0.0003)
#      ※ 연구 정의는 '3일 평균 펀딩비 > +0.03%'(v61)지만, 라이브 엔드포인트(바이낸스 premiumIndex
#        lastFundingRate · OKX fundingRate)는 최신 1회 값만 준다. 그래서 배지는 최신 1회 기준으로
#        계산하고 화면 문구·응답(funding_basis='latest_8h')에 "연구 기준 3일 평균과 상이"를 명시한다.
# 펀딩비는 바이낸스 공개 API → OKX 폴백, 짧은 타임아웃 + TTL 디스크 캐시. 실패해도 API는 정상 응답.
OVERHEAT_SURGE_PCT = 50.0
OVERHEAT_FUNDING_RATE = 0.0003
FUNDING_TTL_SEC = 600
FUNDING_TIMEOUT = 2.5
FUNDING_CACHE = os.path.join(DATA_DIR, "funding_overheat_cache.json")
FUNDING_BINANCE_URL = "https://fapi.binance.com/fapi/v1/premiumIndex"
FUNDING_OKX_URL = "https://www.okx.com/api/v5/public/funding-rate?instId=%s-USDT-SWAP"


def _kst_now():
    return datetime.now(timezone.utc) + timedelta(hours=9)


def _kst_day_fraction():
    """KST 하루 중 지난 비율(0~1). 장중 거래량을 하루치로 환산할 때 쓴다."""
    now = _kst_now()
    return (now.hour * 3600 + now.minute * 60 + now.second) / 86400.0


def volume_ratio_of(vols, k=VOL_RATIO_LOOKBACK):
    """마감 일봉 거래량의 20일 평균 대비 배수 — 그날 봉은 평균에서 뺀다(검증과 같은 식).

    돌려주는 값: (배수, 20일 평균 거래량) 또는 계산할 수 없으면 None.
    """
    if not vols or len(vols) < k + 1:
        return None
    window = vols[-(k + 1):-1]
    if any(v is None for v in window) or vols[-1] is None:
        return None
    try:
        nums = [float(v) for v in window] + [float(vols[-1])]
    except (TypeError, ValueError):
        return None
    if any((not math.isfinite(x)) or x <= 0 for x in nums):
        return None                       # 누락·0 이하·NaN 거래량 → 비율 없음
    avg = sum(nums[:-1]) / k
    if avg <= 0:
        return None
    return nums[-1] / avg, avg


def volume_live(vol_avg20, acc_volume, acc_volume_24h=None):
    """장중 거래량 배수 — 분자·분모를 같은 24시간 기준으로 맞춘다.

    분모 vol_avg20은 종목 마감 시각(H:00 KST) 기준 24시간 일봉 거래량의 20일 평균(24시간 거래량)이다.
    분자로는 같은 24시간 누적값인 빗썸 티커 acc_trade_volume_24h를 그대로 쓴다 —
    경과 시간 보정이 필요 없고 마감 배수(volume_ratio)와 같은 눈금(24시간 거래량 배수)으로 비교된다.
    acc_trade_volume_24h가 없을 때만, KST 달력일(00:00~) 누적 acc_volume ÷ 달력일 경과 비율로
    하루치를 추정하고(기준이 다르다는 표시로 volume_live_basis='calendar_day_scaled') 남긴다.
    """
    out = {"volume_live_raw": None, "volume_live_pace": None, "volume_live_basis": None}
    try:
        avg = float(vol_avg20)
    except (TypeError, ValueError):
        return out
    if not math.isfinite(avg) or avg <= 0:
        return out
    try:
        acc24 = float(acc_volume_24h) if acc_volume_24h is not None else None
    except (TypeError, ValueError):
        acc24 = None
    if acc24 is not None and math.isfinite(acc24) and acc24 >= 0:
        raw = round(acc24 / avg, 2)
        out["volume_live_raw"] = raw
        out["volume_live_pace"] = raw          # 24시간 누적 ÷ 24시간 평균 — 경과 시간 보정 없음
        out["volume_live_basis"] = "24h"
        return out
    try:
        acc = float(acc_volume)
    except (TypeError, ValueError):
        return out
    if not math.isfinite(acc) or acc < 0:
        return out
    raw = acc / avg
    out["volume_live_raw"] = round(raw, 2)
    out["volume_live_pace"] = round(raw / max(_kst_day_fraction(), VOL_PACE_MIN_FRAC), 2)
    out["volume_live_basis"] = "calendar_day_scaled"
    return out


def top10_tier(sym):
    """종목의 등급(1 또는 2). 두 그룹 어디에도 없으면 None."""
    if sym in TOP10_TIER1:
        return 1
    return 2 if sym in TOP10_TIER2 else None


def top10_one(coin, label, bars, close_hour_kst=None):
    """한 종목: 마감 시각 기준 일봉으로 V7 상태·연속 일수·20일선 이격·RSI14 (10종목 하락장 경보까지)."""
    if len(bars) < TOP10_MIN_BARS:
        raise RuntimeError("only %d bars" % len(bars))
    days = [r[0] for r in bars]
    closes = [r[2] for r in bars]
    m20 = sma_series(closes, 20)
    r14 = rsi_series(closes, 14)
    if m20[-1] is None or r14[-1] is None:
        raise RuntimeError("not enough history for SMA20/RSI14")
    sig = [("LONG" if m20[i] is not None and r14[i] is not None
            and closes[i] > m20[i] and r14[i] > 50 else "CASH") for i in range(len(closes))]
    vols = [r[5] if len(r) > 5 else None for r in bars]
    vr = volume_ratio_of(vols)
    streak = 0
    for s in reversed(sig):
        if s == sig[-1]:
            streak += 1
        else:
            break
    longs = sum(1 for s in sig if s == "LONG")
    prev_signal = sig[-2] if len(sig) > 1 else None
    # V7 전환가: 다음 일봉(종목의 마감 시각 H:00 KST) 종가가 이 값 초과면 보유, 이하면 현금 —
    # SMA20 경계와 RSI14=50 경계 중 높은 쪽(둘 다 넘어야 LONG). 카드의 '상승 전환가/현금 전환가'에 쓴다.
    sw, sw_sma, sw_rsi = v7_switch_price(closes)
    H = int(close_hour_kst) if close_hour_kst is not None else None
    src = "bithumb_hourly_1h" if H is not None else "bithumb_daily"
    out = {
        "symbol": coin,
        "label": label,
        "signal": sig[-1],
        "close_krw": int(round(closes[-1])),
        "close_date": days[-1],
        "close_hour_kst": H,
        "last_closed_bar_kst": (top10_last_closed_bar_iso(H, days[-1]) if H is not None else None),
        "hourly_ready": bool(H is not None),
        "sma20_krw": int(round(m20[-1])),
        "switch_krw": round(sw, 4),
        "switch_sma_krw": round(sw_sma, 4),
        "switch_rsi_krw": round(sw_rsi, 4),
        "switch_binding": "sma20" if sw_sma >= sw_rsi else "rsi50",
        "gap_pct": round((closes[-1] / m20[-1] - 1) * 100, 2),
        "rsi14": round(r14[-1], 1),
        "streak_days": streak,
        "since_date": days[len(days) - streak] if 0 < streak < len(days) else None,
        "streak_exact": bool(streak < len(days) - 25),
        "prev_signal": prev_signal,
        "action": v7_action(prev_signal, sig[-1]),
        "as_of": days[-1],
        "bars": len(days),
        "long_share_pct": round(100.0 * longs / len(days), 1),
        "recent_30d": [{"date": days[i], "signal": sig[i]}
                       for i in range(max(0, len(days) - 30), len(days))],
        # FZ2027-1 보유 상태머신용 V7 신호 이력(과거 → 현재, 최대 MODEL_HIST_BARS봉) — API 응답에서는 뺀다.
        "signal_hist": [{"date": days[i], "signal": sig[i]}
                        for i in range(max(0, len(days) - MODEL_HIST_BARS), len(days))],
        "closes_60": [round(c, 4) for c in closes[-TOP10_LIVE_BARS:]],
        "closes_hist": [round(c, 4) for c in closes[-MODEL_HIST_BARS:]],
        "vol_last": _num(vols[-1], 4) if vols and vols[-1] is not None else None,
        "vol_avg20": _num(vr[1], 4) if vr else None,
        "volume_ratio": _num(vr[0], 2) if vr else None,
        "close_volume_ratio": _num(vr[0], 2) if vr else None,
        "volume_rule": ("volume / 20일 평균(당일 제외) · 빗썸 KRW 1시간봉 → %d시 마감 일봉" % H
                        if H is not None else "volume / 20일 평균(당일 제외) · 빗썸 KRW 일봉"),
        "source": src,
    }
    # 하락장 경보는 10종목 전부 — 카드와 같은 일봉으로 200일선·50/200 데드크로스·RSI14를 잰다.
    # (200일 장기 바닥 '매수' 배지는 종전대로 BTC·ETH 전용 — insights.long_bottom에서 붙는다.)
    try:
        out["bear_alarm"] = bear_alarm_from_rows([(r[0], r[2]) for r in bars], source=src)
    except Exception as exc:
        out["bear_alarm"] = {"as_of": days[-1], "close": round(closes[-1], 1),
                             "bear_alarm_level": None, "source": "unavailable",
                             "error": type(exc).__name__}
    return out


def top10_cached():
    """10종목 V7 세트 — 종목별 마감 시각(KST) 기준 1시간봉→일봉 캐시에서 만든다.

    캐시(top10_hourly_cache)는 종목의 마감 시각이 지나면 그 종목만 증분 갱신된다.
    아직 1시간봉 이력이 100일에 못 미치는 종목(콜드 스타트 누적 중)은 신호 없이 내려보낸다.
    """
    hcoins, hmeta = top10_hourly_cached()
    out, errors = {}, {}
    for c, label in TOP10_ASSETS:
        entry = hcoins.get(c) or {}
        bars = entry.get("bars") or []
        H = TOP10_CLOSE_HOUR.get(c)
        if len(bars) < TOP10_HOURLY_MIN_DAYS:
            errors[c] = "building"
            out[c] = {"symbol": c, "label": label, "signal": None, "source": "unavailable",
                      "close_hour_kst": H, "hourly_ready": False, "bars": len(bars),
                      "error": "building"}
            continue
        try:
            coin = top10_one(c, label, bars, H)
            if bars[-1][0] < top10_expected_closed_day(H):
                coin["stale"] = True
            out[c] = coin
        except Exception as exc:
            errors[c] = type(exc).__name__
            out[c] = {"symbol": c, "label": label, "signal": None, "source": "unavailable",
                      "close_hour_kst": H, "hourly_ready": False,
                      "error": type(exc).__name__}
    dates = [x.get("close_date") for x in out.values() if x.get("close_date")]
    meta = {"cache": hmeta.get("cache") or "fresh", "ready": hmeta.get("ready"),
            "total": len(TOP10_ASSETS), "close_hours": dict(TOP10_CLOSE_HOUR),
            "day": max(dates) if dates else None}
    if errors:
        meta["errors"] = errors
    return out, meta


# ------------------------------------------- 보유 → 돌파 임박 순 자동 정렬
# 공식 V7 판정(종가 > 20일선 그리고 RSI14 > 50)과 마찬가지로, '줄 세우기'도 종목별 마감 시각
# 기준 일봉 종가로 한다. 지표와 정렬이 같은 종가를 쓰므로 화면의 20일선 대비·RSI14와
# 카드 순서가 어긋없이 맞는다. 실시간 시세는 현재가와 오늘 거래량 페이스에만 쓴다.
#   1순위  이미 LONG (그 안에서는 20일선 위 이격이 큰 순 = 추세가 센 순)
#   2순위  CASH지만 종가 기준으로 두 조건을 이미 넘은 종목(이격이 큰 순)
#   3순위  나머지 CASH — LONG까지 남은 거리가 짧은 순
#          거리 = max(0, -이격%) + max(0, 50 - RSI14) × 0.05   (RSI 1포인트 ≈ 0.05%)
#   4순위  집계 대기(신호 없음)

def _coin_live(coin, tk):
    """실시간 값 중 화면이 쓰는 것만: 현재가와 오늘 거래량 페이스.

    20일선 이격·RSI14는 마감 종가 값(coin['gap_pct'] / coin['rsi14'])을 그대로 쓴다.
    """
    price = _num((tk or {}).get("price"), 6)
    out = {"live_price": price, "volume_live_raw": None, "volume_live_pace": None,
           "volume_live_basis": None}
    # 거래량 배수는 현재가가 없어도 24시간 누적 거래량이 있으면 잰다.
    out.update(volume_live((coin or {}).get("vol_avg20"), (tk or {}).get("acc_volume"),
                           (tk or {}).get("acc_volume_24h")))
    return out


def _breakout_distance(gap, rsi):
    """LONG 조건까지 남은 거리를 % 하나로 환산. 작을수록 돌파에 가깝다."""
    if gap is None:
        return None
    below = max(0.0, -float(gap))
    rsi_below = max(0.0, 50.0 - (float(rsi) if rsi is not None else 50.0))
    return round(below + rsi_below * RSI_TO_PCT, 3)


def top10_ranked(coins, tickers=None):
    """10종목을 보유 → 돌파 임박 순으로. 코인별 실시간 값과 남은 거리도 함께 돌려준다."""
    tickers = tickers or {}
    rows = []
    for idx, (sym, label) in enumerate(TOP10_ASSETS):
        c = coins.get(sym) or {}
        live = _coin_live(c, tickers.get(sym))
        # 정렬도 종목별 마감 시각 일봉 종가 기준 지표로 — 화면에 보이는 값과 같은 잣대
        gap = _num(c.get("gap_pct"), 2)
        rsi = _num(c.get("rsi14"), 1)
        dist = _breakout_distance(gap, rsi)
        sig = c.get("signal")
        if sig == "LONG":
            key = (0, 0.0, -(gap if gap is not None else -99.0), idx)
        elif sig == "CASH" and gap is not None and gap >= 0 and rsi is not None and rsi >= 50:
            key = (1, 0.0, -gap, idx)          # 종가 기준으로 이미 두 조건 충족
        elif sig == "CASH" and dist is not None:
            key = (2, dist, 0.0, idx)
        elif sig is None:
            key = (4, 0.0, 0.0, idx)
        else:
            key = (3, 0.0, 0.0, idx)
        rows.append((key, sym, label, live, dist))
    rows.sort(key=lambda r: r[0])
    ordered, live_map, dist_map = [], {}, {}
    for _key, sym, label, live, dist in rows:
        ordered.append((sym, label))
        live_map[sym] = live
        dist_map[sym] = dist
    return ordered, live_map, dist_map


def _funding_read_cache():
    c = _read_json(FUNDING_CACHE, {})
    if isinstance(c, dict) and isinstance(c.get("rates"), dict):
        return c
    return None


def _funding_fetch_binance():
    raw = fetch_json(FUNDING_BINANCE_URL, timeout=FUNDING_TIMEOUT)
    if not isinstance(raw, list):
        raise RuntimeError("binance premiumIndex bad response")
    want = {sym + "USDT": sym for sym, _l in TOP10_ASSETS}
    rates = {}
    for row in raw:
        try:
            sym = want.get(row.get("symbol"))
            if not sym:
                continue
            r = float(row["lastFundingRate"])
            if math.isfinite(r):
                rates[sym] = r
        except (TypeError, ValueError, KeyError, AttributeError):
            continue
    if not rates:
        raise RuntimeError("binance premiumIndex empty")
    return rates, "binance"


def _funding_fetch_okx():
    def one(sym):
        raw = fetch_json(FUNDING_OKX_URL % sym, timeout=FUNDING_TIMEOUT)
        rows = (raw or {}).get("data") or []
        r = float(rows[0]["fundingRate"])
        if not math.isfinite(r):
            raise ValueError("bad funding rate")
        return sym, r

    rates = {}
    with ThreadPoolExecutor(max_workers=5) as pool:
        futs = {s: pool.submit(one, s) for s, _l in TOP10_ASSETS}
        for s, fut in futs.items():
            try:
                sym, r = fut.result()
                rates[sym] = r
            except Exception:
                continue
    if not rates:
        raise RuntimeError("okx funding empty")
    return rates, "okx"


def funding_rates():
    """Top 10 최신 펀딩비(소수). 바이낸스 → OKX 폴백, TTL 캐시. 어떤 실패도 예외를 밖으로 내지 않는다."""
    now = time.time()
    cached = None
    try:
        cached = _funding_read_cache()
        if cached and now - float(cached.get("ts") or 0) < FUNDING_TTL_SEC and cached.get("rates"):
            return {"rates": cached["rates"], "source": cached.get("source") or "cache",
                    "ok": True, "stale": False}
    except Exception:
        cached = None
    rates, source = {}, None
    try:
        rates, source = _funding_fetch_binance()
    except Exception:
        try:
            rates, source = _funding_fetch_okx()
        except Exception:
            rates, source = {}, None
    if rates:
        try:
            _write_json(FUNDING_CACHE, {"ts": now, "source": source, "rates": rates})
        except Exception:
            pass
        return {"rates": rates, "source": source, "ok": True, "stale": False}
    if cached and cached.get("rates"):
        return {"rates": cached["rates"], "source": cached.get("source") or "cache",
                "ok": True, "stale": True}
    return {"rates": {}, "source": "unavailable", "ok": False, "stale": False}


def overheat_info(coin, funding_rate=None):
    """종목 하나의 과열 경계(참고용) — 30일 급등 +50% 이상 또는 펀딩비 +0.03% 초과."""
    hist = coin.get("closes_hist") or coin.get("closes_60") or []
    ret30 = None
    if len(hist) > 30:
        try:
            base, last = float(hist[-31]), float(hist[-1])
            if base > 0 and math.isfinite(base) and math.isfinite(last):
                ret30 = last / base - 1.0
        except (TypeError, ValueError):
            ret30 = None
    surge = bool(ret30 is not None and ret30 >= OVERHEAT_SURGE_PCT / 100.0)
    try:
        fr = float(funding_rate) if funding_rate is not None else None
    except (TypeError, ValueError):
        fr = None
    if fr is not None and not math.isfinite(fr):
        fr = None
    fund_hot = bool(fr is not None and fr > OVERHEAT_FUNDING_RATE)
    reasons = []
    if surge:
        reasons.append("30일 급등")
    if fund_hot:
        reasons.append("펀딩비")
    return {
        "active": bool(surge or fund_hot),
        "surge": surge,
        "funding": fund_hot,
        "funding_basis": "latest_8h",
        "funding_note": "최신 1회(8h) 펀딩비 > +0.03% (참고용 · 연구 기준 3일 평균과 상이)",
        "ret30d_pct": round(ret30 * 100.0, 2) if ret30 is not None else None,
        "funding_rate_pct": round(fr * 100.0, 4) if fr is not None else None,
        "reasons": reasons,
    }


# ------------------------------------- 파생수급 · 개미·고래 쏠림 (OKX 공개 API, 참고용)
# Top 10 종목 카드에 붙는 실시간 팩트 3종. V7/V8-D 신호·비중·원장 계산에는 쓰지 않는다.
#   (1) 파생수급 4상태: OKX USDT 무기한 24h 가격변화 × 최근 24h OI 변화율
#         가격↑ & OI↑ → 신규 롱 유입 / 가격↑ & OI↓ → 숏 커버링 반등
#         가격↓ & OI↑ → 신규 숏 유입 / 가격↓ & OI↓ → 롱 청산 투매
#       (객관적 상태 라벨만 — 해석·예측 문구는 넣지 않는다)
#   (2) 개미 쏠림: OKX 전체 계좌 롱/숏 비율(1H) 최신값 → 롱 % / 숏 %
#   (3) 고래 쏠림: OKX 상위 트레이더 포지션 비율(1H) 최신값 → 롱 % / 숏 %
# OKX rubik 통계 API는 엔드포인트당 5회/2초(IP 기준) 제한(초과 시 429, code 50011)이 있고
# 짧은 시간에 몰아 보내도 429가 나서, 한 바퀴의 모든 요청을 하나의 페이서(약 7회/초)로
# 종목마다 [OI → 계좌 비율 → 상위 트레이더] 순서로 번갈아 보낸다(종목별 조회 ≈ 2.3회/초).
# 실패는 종목·지표별로 비우고(화면 '—'), 디스크 캐시(120초)로 매 요청 재조회를 막는다.

DERIV_TTL_SEC = 120
DERIV_TIMEOUT = 3.0
DERIV_RATE_PER_SEC = 7.0        # OKX 공개 API 전체 요청을 하나의 페이서로 약 7회/초 (엔드포인트별 2.3회/초)
DERIV_CACHE = os.path.join(DATA_DIR, "deriv_flow_cache.json")
DERIV_LOCK = os.path.join(DATA_DIR, "deriv_flow_cache.lock")
OKX_SWAP_TICKERS = "https://www.okx.com/api/v5/market/tickers?instType=SWAP"
OKX_TICKER = "https://www.okx.com/api/v5/market/ticker?instId=%s-USDT-SWAP"
OKX_OI_URL = "https://www.okx.com/api/v5/rubik/stat/contracts/open-interest-volume?ccy=%s&period=1H"
OKX_LS_ACCOUNT_URL = "https://www.okx.com/api/v5/rubik/stat/contracts/long-short-account-ratio?ccy=%s&period=1H"
OKX_LS_TOP_URL = ("https://www.okx.com/api/v5/rubik/stat/contracts/"
                  "long-short-position-ratio-contract-top-trader?instId=%s-USDT-SWAP&period=1H")
DERIV_STATES = {
    "new_long": "신규 롱 유입",
    "short_cover": "숏 커버링 반등",
    "new_short": "신규 숏 유입",
    "long_liquidate": "롱 청산 투매",
}


class _RatePacer:
    """간단한 토큰 페이서 — 호출 간 최소 간격 1/rate 초."""

    def __init__(self, rate):
        self.gap = 1.0 / max(float(rate), 0.1)
        self.next_at = time.monotonic()
        self.lock = threading.Lock()

    def wait(self):
        with self.lock:
            now = time.monotonic()
            at = max(now, self.next_at)
            self.next_at = at + self.gap
            delay = at - now
        if delay > 0:
            time.sleep(delay)


def _deriv_state_of(price_pct, oi_pct):
    """24h 가격변화 × 24h OI 변화율 → 4상태 코드. 둘 중 하나라도 없으면 None."""
    if price_pct is None or oi_pct is None:
        return None
    if price_pct >= 0:
        return "new_long" if oi_pct >= 0 else "short_cover"
    return "new_short" if oi_pct >= 0 else "long_liquidate"


def _deriv_ratio_pct(r):
    """롱/숏 비율 r → (롱 %, 숏 %) 정수. 비정상 값이면 (None, None)."""
    try:
        x = float(r)
    except (TypeError, ValueError):
        return None, None
    if not math.isfinite(x) or x < 0:
        return None, None
    long_pct = int(round(x / (1.0 + x) * 100.0))
    long_pct = max(0, min(100, long_pct))
    return long_pct, 100 - long_pct


def _deriv_latest(rows):
    """[[ts, value], ...] 중 가장 최신 시각의 값 → (ts_ms, value). 없으면 (None, None)."""
    best_ts, best_v = None, None
    for row in rows or []:
        try:
            ts = int(row[0])
            v = float(row[1])
        except (TypeError, ValueError, IndexError):
            continue
        if not math.isfinite(v) or v <= 0:
            continue
        if best_ts is None or ts > best_ts:
            best_ts, best_v = ts, v
    return best_ts, best_v


def _deriv_oi_change_24h(rows):
    """[[ts, oi, vol], ...]에서 최신 OI ÷ 24시간 전 OI − 1 → (변화율 %, 최신 ts_ms)."""
    pts = []
    for row in rows or []:
        try:
            ts = int(row[0])
            oi = float(row[1])
        except (TypeError, ValueError, IndexError):
            continue
        if math.isfinite(oi) and oi > 0:
            pts.append((ts, oi))
    if len(pts) < 2:
        return None, None
    pts.sort(key=lambda x: x[0])
    latest_ts, latest_oi = pts[-1]
    cutoff = latest_ts - 24 * 3600 * 1000
    base = pts[0][1]                      # 24시간이 안 되는 짧은 시리즈면 가장 오래된 값
    for ts, oi in pts:
        if ts <= cutoff:
            base = oi
        else:
            break
    if base <= 0:
        return None, latest_ts
    return round((latest_oi / base - 1.0) * 100.0, 2), latest_ts


def _deriv_fetch_raw():
    """OKX에서 Top 10 종목의 원값(24h 가격변화·OI·계좌 비율·상위 트레이더 비율)을 읽는다.

    OKX는 엔드포인트당 5회/2초(ccy 조회는 IP 기준)에 더해 짧은 시간의 몰아치기에도 429를 내서,
    모든 요청을 하나의 페이서로 보낸다: 전체 약 7회/초, 종목마다 [OI → 계좌 비율 → 상위 트레이더]
    순서로 번갈아 보내 같은 엔드포인트는 약 2.3회/초(= 5회/2초 안쪽)가 되게 한다.
    전부 무료 공개 API이고, 한 바퀴에 약 4.5초 걸린다(120초 캐시).
    """
    syms = [s for s, _l in TOP10_ASSETS]
    out = {s: {} for s in syms}
    pacer = _RatePacer(DERIV_RATE_PER_SEC)

    def fetch(kind, sym):
        try:
            if kind == "tick":
                return kind, sym, fetch_json(OKX_SWAP_TICKERS, timeout=DERIV_TIMEOUT)
            if kind == "oi":
                d = fetch_json(OKX_OI_URL % sym, timeout=DERIV_TIMEOUT)
                return kind, sym, (d or {}).get("data") or []
            if kind == "ls":
                d = fetch_json(OKX_LS_ACCOUNT_URL % sym, timeout=DERIV_TIMEOUT)
                return kind, sym, (d or {}).get("data") or []
            if kind == "top":
                d = fetch_json(OKX_LS_TOP_URL % sym, timeout=DERIV_TIMEOUT)
                return kind, sym, (d or {}).get("data") or []
            if kind == "px":
                d = fetch_json(OKX_TICKER % sym, timeout=DERIV_TIMEOUT)
                rows = (d or {}).get("data") or []
                r = rows[0] if rows else {}
                last = float(r.get("last"))
                op = float(r.get("open24h"))
                val = round((last / op - 1.0) * 100.0, 2) if (last > 0 and op > 0) else None
                return kind, sym, val
        except Exception:
            return kind, sym, None
        return kind, sym, None

    # 24h 가격변화 — SWAP 전체 티커 1회 조회(종목별 ticker와 같은 last/open24h). 빠진 종목만 개별 ticker로.
    t_start = time.monotonic()
    price_chg = {}
    order = []
    for s in syms:
        order += [("oi", s), ("ls", s), ("top", s)]
    with ThreadPoolExecutor(max_workers=4) as pool:
        pacer.wait()
        tick_fut = pool.submit(fetch, "tick", None)
        futures = []
        for kind, sym in order:
            pacer.wait()                     # 보내는 순서·간격을 메인 스레드에서 정한다
            futures.append(pool.submit(fetch, kind, sym))
        _kind, _sym, raw = tick_fut.result()
        for r in (raw or {}).get("data") or []:
            inst = r.get("instId") or ""
            if not inst.endswith("-USDT-SWAP"):
                continue
            try:
                last = float(r.get("last"))
                op = float(r.get("open24h"))
            except (TypeError, ValueError):
                continue
            if last > 0 and op > 0 and math.isfinite(last) and math.isfinite(op):
                price_chg[inst[:-len("-USDT-SWAP")]] = round((last / op - 1.0) * 100.0, 2)
        for s in syms:
            if s not in price_chg:
                pacer.wait()
                futures.append(pool.submit(fetch, "px", s))
        for fut in futures:
            kind, sym, val = fut.result()
            if kind == "px":
                if val is not None:
                    price_chg[sym] = val
            else:
                out[sym][kind] = val
        # 실패(429·타임아웃) 항목만 한 번 더 — 1.2초 쉬었다가 같은 페이서로 재시도(전체 약 7초 안에서).
        missing = []
        for s in syms:
            for kind in ("oi", "ls", "top"):
                if not out[s].get(kind):
                    missing.append((kind, s))
        if missing and time.monotonic() + 1.2 < t_start + 6.8:
            time.sleep(1.2)
            retry_futs = []
            for kind, sym in missing:
                if time.monotonic() >= t_start + 6.8:
                    break
                pacer.wait()
                retry_futs.append(pool.submit(fetch, kind, sym))
            for fut in retry_futs:
                kind, sym, val = fut.result()
                if val:
                    out[sym][kind] = val
    for s in syms:
        out[s]["px"] = price_chg.get(s)
    return out


def _deriv_entry(raw):
    """원값 → 카드에 내려줄 지표 3종. 빠진 값은 None으로 두고 항상 dict를 돌려준다."""
    px = raw.get("px")
    oi_pct, oi_ts = _deriv_oi_change_24h(raw.get("oi"))
    ls_ts, ls_r = _deriv_latest(raw.get("ls"))
    top_ts, top_r = _deriv_latest(raw.get("top"))
    state = _deriv_state_of(px, oi_pct)
    rl, rs = _deriv_ratio_pct(ls_r)
    wl, ws = _deriv_ratio_pct(top_r)
    ts_list = [t for t in (oi_ts, ls_ts, top_ts) if t]
    as_of = None
    if ts_list:
        try:
            as_of = (datetime.fromtimestamp(max(ts_list) / 1000.0, timezone.utc)
                     + timedelta(hours=9)).strftime("%Y-%m-%dT%H:%M+09:00")
        except Exception:
            as_of = None
    return {
        "state": state,
        "state_label": DERIV_STATES.get(state) if state else None,
        "price_change_24h_pct": _num(px, 2),
        "oi_change_24h_pct": _num(oi_pct, 2),
        "retail": {"long_pct": rl, "short_pct": rs,
                   "ratio": _num(ls_r, 2) if ls_r is not None else None},
        "whale": {"long_pct": wl, "short_pct": ws,
                  "ratio": _num(top_r, 2) if top_r is not None else None},
        "as_of": as_of,
        "source": "okx",
    }


def _deriv_merge(old, new):
    """이번 조회에서 빠진 지표만 직전 캐시값으로 메운다(네트워크 429·타임아웃 때 칸이 비지 않게)."""
    if not isinstance(old, dict):
        return new
    out = dict(new)
    if out.get("state") is None and old.get("state") is not None:
        out["state"] = old.get("state")
        out["state_label"] = old.get("state_label")
        out["price_change_24h_pct"] = old.get("price_change_24h_pct")
        out["oi_change_24h_pct"] = old.get("oi_change_24h_pct")
    for key in ("retail", "whale"):
        cur = out.get(key) or {}
        prev = old.get(key) or {}
        if cur.get("long_pct") is None and prev.get("long_pct") is not None:
            out[key] = prev
    if not out.get("as_of"):
        out["as_of"] = old.get("as_of")
    return out


def _deriv_refresh(prev_coins):
    """OKX 한 바퀴 조회 → ({sym: entry}, meta). 실패해도 예외를 밖으로 내지 않는다."""
    try:
        raw = _deriv_fetch_raw()
    except Exception:
        return {}, {"ok": False, "ok_count": 0, "total": len(TOP10_ASSETS)}
    fresh, ok_count = {}, 0
    for sym, _label in TOP10_ASSETS:
        entry = _deriv_entry(raw.get(sym) or {})
        old = prev_coins.get(sym) if isinstance(prev_coins, dict) else None
        fresh[sym] = _deriv_merge(old, entry)
        if (entry.get("state") is not None
                or (entry.get("retail") or {}).get("long_pct") is not None
                or (entry.get("whale") or {}).get("long_pct") is not None):
            ok_count += 1
    return fresh, {"ok": ok_count == len(TOP10_ASSETS), "ok_count": ok_count,
                   "total": len(TOP10_ASSETS)}


def deriv_flow_cached():
    """Top 10 파생 지표 3종 — 120초 디스크 캐시 + 파일 잠금(동시 요청 중복 조회 방지).
    어떤 실패도 예외를 밖으로 내지 않는다 → 코인별 None이면 화면이 '—'로 그린다."""
    syms = [s for s, _l in TOP10_ASSETS]
    cached = _read_json(DERIV_CACHE, {})
    if not isinstance(cached, dict):
        cached = {}
    c_cache = cached.get("coins") if isinstance(cached.get("coins"), dict) else {}
    try:
        age = time.time() - float(cached.get("ts") or 0)
    except (TypeError, ValueError):
        age = None
    if c_cache and age is not None and 0 <= age < DERIV_TTL_SEC:
        return {"ok": True, "source": cached.get("source") or "okx", "cache": "fresh",
                "coins": {s: c_cache.get(s) for s in syms}}

    lock_f = None
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        import fcntl
        lock_f = open(DERIV_LOCK, "w")
        fcntl.flock(lock_f.fileno(), fcntl.LOCK_EX)
    except Exception:
        lock_f = None
    try:
        # 잠금을 잡는 사이 다른 요청이 캐시를 채웠으면 그대로 쓴다.
        cached = _read_json(DERIV_CACHE, {}) or {}
        c_cache = cached.get("coins") if isinstance(cached.get("coins"), dict) else {}
        try:
            age = time.time() - float(cached.get("ts") or 0)
        except (TypeError, ValueError):
            age = None
        if c_cache and age is not None and 0 <= age < DERIV_TTL_SEC:
            return {"ok": True, "source": cached.get("source") or "okx", "cache": "fresh",
                    "coins": {s: c_cache.get(s) for s in syms}}

        fresh, meta = _deriv_refresh(c_cache)
        if fresh and meta.get("ok_count"):
            _write_json(DERIV_CACHE, {"ts": time.time(), "source": "okx", "coins": fresh})
            return {"ok": bool(meta.get("ok")), "source": "okx",
                    "cache": "refreshed" if meta.get("ok") else "partial", "coins": fresh}
        if c_cache:
            # 전부 실패 — 직전 캐시를 그대로 보여 주고 120초 뒤에 다시 시도한다.
            _write_json(DERIV_CACHE, {"ts": time.time(), "source": "okx", "coins": c_cache})
            return {"ok": False, "source": cached.get("source") or "okx", "cache": "stale",
                    "coins": {s: c_cache.get(s) for s in syms}}
        return {"ok": False, "source": "unavailable", "cache": "none", "coins": {}}
    except Exception:
        if c_cache:
            return {"ok": False, "source": "okx", "cache": "stale",
                    "coins": {s: c_cache.get(s) for s in syms}}
        return {"ok": False, "source": "unavailable", "cache": "none", "coins": {}}
    finally:
        if lock_f is not None:
            try:
                import fcntl
                fcntl.flock(lock_f.fileno(), fcntl.LOCK_UN)
            except Exception:
                pass
            try:
                lock_f.close()
            except Exception:
                pass


# --------------------------------------------- CoinBoss 청산벽(liq-maxpain) — 참고 표시 전용
# CoinBoss 무료 API 1회 GET(Top 100 전체·API 키 불필요)으로 Top 10 종목의 7일(d7)·1일(d1)
# 기준 '가장 두꺼운' 롱(아래)·숏(위) 청산 벽을 받는다. 참고용 표시이며 V7·V8-D 신호 계산에는
# 쓰지 않는다. 180초 디스크 캐시 + 파일 잠금, 타임아웃 5초. 실패하면 직전 캐시 또는 None으로
# 폴백해 /api/live·/api/load 응답이 느려지거나 깨지지 않게 한다.
LIQ_URL = "https://www.coinboss.com/api/liq-maxpain"
LIQ_TTL_SEC = 180
LIQ_TIMEOUT = 5.0
LIQ_CACHE = os.path.join(DATA_DIR, "liq_wall_cache.json")
LIQ_LOCK = os.path.join(DATA_DIR, "liq_wall_cache.lock")


def _liq_price(v):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(x) or x <= 0:
        return None
    if x >= 1:
        return round(x, 4)
    return float("%.6g" % x)


def _liq_usd(v):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(x) or x < 0:
        return None
    return round(x)


def _liq_side(node):
    """{price, usd, dist_pct} — 가장 두꺼운 롱(아래·음수 거리) 또는 숏(위·양수 거리) 청산 벽."""
    if not isinstance(node, dict):
        return None
    price = _liq_price(node.get("price"))
    usd = _liq_usd(node.get("usd"))
    try:
        dist = float(node.get("distPct"))
        dist = round(dist, 2) if math.isfinite(dist) else None
    except (TypeError, ValueError):
        dist = None
    if price is None or usd is None:
        return None
    return {"price": price, "usd": usd, "dist_pct": dist}


def _liq_bucket(node):
    if not isinstance(node, dict):
        return None
    long_side = _liq_side(node.get("long"))
    short_side = _liq_side(node.get("short"))
    if long_side is None and short_side is None:
        return None
    return {
        "long": long_side,
        "short": short_side,
        "total_long_usd": _liq_usd(node.get("totalLong")),
        "total_short_usd": _liq_usd(node.get("totalShort")),
    }


def _liq_ts_iso(ms):
    try:
        return (datetime.fromtimestamp(float(ms) / 1000.0, timezone.utc)
                + timedelta(hours=9)).strftime("%Y-%m-%dT%H:%M+09:00")
    except Exception:
        return None


def _liq_fetch():
    """CoinBoss liq-maxpain 1회 GET → Top 10 종목 liq_wall dict. 실패는 예외로 올린다."""
    req = urllib.request.Request(LIQ_URL, headers={"User-Agent": "pickle-miniapp/1.0",
                                                   "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=LIQ_TIMEOUT) as resp:
        raw = json.loads(resp.read().decode("utf-8"))
    rows = (raw or {}).get("data") if isinstance(raw, dict) else None
    by_sym = {}
    for r in rows or []:
        if isinstance(r, dict) and r.get("symbol"):
            by_sym[str(r["symbol"]).upper()] = r
    coins = {}
    for sym, _label in TOP10_ASSETS:
        r = by_sym.get(sym)
        if not r:
            continue
        d7 = _liq_bucket(r.get("d7"))
        d1 = _liq_bucket(r.get("d1"))
        if d7 is None and d1 is None:
            continue
        coins[sym] = {
            "d7": d7,
            "d1": d1,
            "price": _liq_price(r.get("price")),
            "updated_at": _liq_ts_iso(r.get("updatedAt")),
            "source": "coinboss",
        }
    return coins


def liq_wall_cached():
    """Top 10 청산벽 — 180초 디스크 캐시 + 파일 잠금(동시 요청 중복 조회 방지).
    어떤 실패도 예외를 밖으로 내지 않는다 → 종목별 None이면 화면이 청산벽 줄을 숨긴다."""
    syms = [s for s, _l in TOP10_ASSETS]

    def _from_cache(c):
        return {"ok": bool(c.get("ok", True)) and not c.get("stale"),
                "source": "coinboss", "cache": "fresh",
                "coins": {s: (c.get("coins") or {}).get(s) for s in syms},
                "updated_at": c.get("updated_at")}

    cached = _read_json(LIQ_CACHE, {})
    if not isinstance(cached, dict):
        cached = {}
    c_coins = cached.get("coins") if isinstance(cached.get("coins"), dict) else {}
    try:
        age = time.time() - float(cached.get("ts") or 0)
    except (TypeError, ValueError):
        age = None
    if c_coins and age is not None and 0 <= age < LIQ_TTL_SEC:
        return _from_cache(cached)

    lock_f = None
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        import fcntl
        lock_f = open(LIQ_LOCK, "w")
        fcntl.flock(lock_f.fileno(), fcntl.LOCK_EX)
    except Exception:
        lock_f = None
    try:
        # 잠금을 잡는 사이 다른 요청이 캐시를 채웠으면 그대로 쓴다.
        cached = _read_json(LIQ_CACHE, {}) or {}
        c_coins = cached.get("coins") if isinstance(cached.get("coins"), dict) else {}
        try:
            age = time.time() - float(cached.get("ts") or 0)
        except (TypeError, ValueError):
            age = None
        if c_coins and age is not None and 0 <= age < LIQ_TTL_SEC:
            return _from_cache(cached)

        try:
            fresh = _liq_fetch()
        except Exception:
            fresh = {}
        if fresh:
            # 이번 조회에서 빠진 종목만 직전 캐시값으로 메운다.
            merged = {s: (fresh.get(s) or c_coins.get(s)) for s in syms}
            merged = {k: v for k, v in merged.items() if v is not None}
            updated = max((v.get("updated_at") or "" for v in fresh.values()), default="") or None
            _write_json(LIQ_CACHE, {"ts": time.time(), "source": "coinboss", "ok": True,
                                    "updated_at": updated, "coins": merged})
            full = all(merged.get(s) for s in syms)
            return {"ok": full, "source": "coinboss",
                    "cache": "refreshed" if full else "partial",
                    "coins": {s: merged.get(s) for s in syms}, "updated_at": updated}
        if c_coins:
            # 전부 실패 — 직전 캐시로 폴백하고 180초 뒤에 다시 시도한다(매 요청 5초 대기 방지).
            _write_json(LIQ_CACHE, {"ts": time.time(), "source": "coinboss", "ok": False,
                                    "stale": True, "coins": c_coins,
                                    "updated_at": cached.get("updated_at")})
            return {"ok": False, "source": "coinboss", "cache": "stale",
                    "coins": {s: c_coins.get(s) for s in syms},
                    "updated_at": cached.get("updated_at")}
        return {"ok": False, "source": "unavailable", "cache": "none", "coins": {}}
    except Exception:
        if c_coins:
            return {"ok": False, "source": "coinboss", "cache": "stale",
                    "coins": {s: c_coins.get(s) for s in syms},
                    "updated_at": cached.get("updated_at")}
        return {"ok": False, "source": "unavailable", "cache": "none", "coins": {}}
    finally:
        if lock_f is not None:
            try:
                import fcntl
                fcntl.flock(lock_f.fileno(), fcntl.LOCK_UN)
            except Exception:
                pass
            try:
                lock_f.close()
            except Exception:
                pass


# --------------------------------------------- 실시간 USD/KRW 환율 (청산벽 원화 환산용)
# 무료 공개 API(open.er-api.com → Coinbase 순)로 1달러당 원화를 받아 30분 디스크 캐시한다.
# 실패하면 직전 캐시(최대 5분 뒤 재시도) → 그래도 없으면 안전 폴백 1450.0원. 어떤 실패도 예외를
# 밖으로 내지 않는다. 참고 표시(청산벽 원화 환산) 전용이며 V7·V8-D 신호 계산에는 쓰지 않는다.
FX_URLS = ("https://open.er-api.com/v6/latest/USD",
           "https://api.coinbase.com/v2/exchange-rates?currency=USD")
FX_TTL_SEC = 1800
FX_RETRY_SEC = 300          # 직전 캐시/폴백으로 버틴 뒤 다시 조회하기까지
FX_TIMEOUT = 4.0
FX_FALLBACK = 1450.0
FX_CACHE = os.path.join(DATA_DIR, "fx_usd_krw_cache.json")
FX_LOCK = os.path.join(DATA_DIR, "fx_usd_krw.lock")


def _fx_source_of(url):
    return "er-api" if "er-api" in url else "coinbase"


def _fx_parse(url, raw):
    """응답 JSON에서 1달러당 원화(USD/KRW)를 꺼낸다. 범위를 벗어나면 None."""
    try:
        if _fx_source_of(url) == "er-api":
            v = ((raw or {}).get("rates") or {}).get("KRW") if raw.get("result") == "success" else None
        else:
            v = (((raw or {}).get("data") or {}).get("rates") or {}).get("KRW")
        x = float(v)
    except (AttributeError, TypeError, ValueError):
        return None
    if not math.isfinite(x) or x < 500 or x > 5000:
        return None
    return round(x, 2)


def _fx_fetch():
    """공개 환율 API 1회 조회 → (usd_krw, source). 모두 실패하면 예외를 올린다."""
    last_err = None
    for url in FX_URLS:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "pickle-miniapp/1.0",
                                                       "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=FX_TIMEOUT) as resp:
                raw = json.loads(resp.read().decode("utf-8"))
            rate = _fx_parse(url, raw)
            if rate:
                return rate, _fx_source_of(url)
            last_err = ValueError("no KRW rate: " + url)
        except Exception as e:
            last_err = e
    raise last_err or RuntimeError("fx unavailable")


def _fx_cache_rate(cached):
    try:
        x = float(cached.get("usd_krw"))
    except (AttributeError, TypeError, ValueError):
        return None
    if not math.isfinite(x) or x < 500 or x > 5000:
        return None
    return x


def _fx_cache_view(cached, rate):
    ok = bool(cached.get("ok", True)) and not cached.get("stale")
    src = cached.get("source") or "er-api"
    return {"ok": ok, "usd_krw": rate, "source": src,
            "cache": ("fresh" if ok else ("fallback" if src == "fallback" else "stale")),
            "updated_at": cached.get("updated_at")}


def usd_krw_cached(allow_fetch=True):
    """USD/KRW — 1800초 디스크 캐시 + 파일 잠금. 실패 시 직전 캐시 → 1450.0 폴백."""
    def _fresh(c):
        rate = _fx_cache_rate(c)
        if not rate:
            return None
        try:
            age = time.time() - float(c.get("ts") or 0)
        except (TypeError, ValueError):
            return None
        ok = bool(c.get("ok", True)) and not c.get("stale")
        ttl = FX_TTL_SEC if ok else FX_RETRY_SEC
        if 0 <= age < ttl:
            return _fx_cache_view(c, rate)
        return None

    cached = _read_json(FX_CACHE, {})
    if not isinstance(cached, dict):
        cached = {}
    hit = _fresh(cached)
    if hit:
        return hit
    if not allow_fetch:
        rate = _fx_cache_rate(cached)
        if rate:
            return _fx_cache_view(cached, rate)
        return {"ok": False, "usd_krw": FX_FALLBACK, "source": "fallback",
                "cache": "fallback", "updated_at": None}

    lock_f = None
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        import fcntl
        lock_f = open(FX_LOCK, "w")
        fcntl.flock(lock_f.fileno(), fcntl.LOCK_EX)
    except Exception:
        lock_f = None
    try:
        # 잠금을 잡는 사이 다른 요청이 캐시를 채웠으면 그대로 쓴다.
        cached = _read_json(FX_CACHE, {}) or {}
        if not isinstance(cached, dict):
            cached = {}
        hit = _fresh(cached)
        if hit:
            return hit
        try:
            rate, src = _fx_fetch()
            updated = (datetime.now(timezone.utc)
                       + timedelta(hours=9)).strftime("%Y-%m-%dT%H:%M+09:00")
            _write_json(FX_CACHE, {"ts": time.time(), "usd_krw": rate, "source": src,
                                   "ok": True, "updated_at": updated})
            return {"ok": True, "usd_krw": rate, "source": src, "cache": "refreshed",
                    "updated_at": updated}
        except Exception:
            rate = _fx_cache_rate(cached)
            if rate:
                # 직전 캐시로 폴백 — 바로 다시 4초씩 기다리지 않도록 시각을 갱신해 둔다.
                src = cached.get("source") or "cache"
                _write_json(FX_CACHE, {"ts": time.time(), "usd_krw": rate, "source": src,
                                       "ok": False, "stale": True,
                                       "updated_at": cached.get("updated_at")})
                return {"ok": False, "usd_krw": rate, "source": src, "cache": "stale",
                        "updated_at": cached.get("updated_at")}
            _write_json(FX_CACHE, {"ts": time.time(), "usd_krw": FX_FALLBACK,
                                   "source": "fallback", "ok": False, "stale": True,
                                   "updated_at": None})
            return {"ok": False, "usd_krw": FX_FALLBACK, "source": "fallback",
                    "cache": "fallback", "updated_at": None}
    except Exception:
        rate = _fx_cache_rate(cached)
        if rate:
            return _fx_cache_view(cached, rate)
        return {"ok": False, "usd_krw": FX_FALLBACK, "source": "fallback",
                "cache": "fallback", "updated_at": None}
    finally:
        if lock_f is not None:
            try:
                import fcntl
                fcntl.flock(lock_f.fileno(), fcntl.LOCK_UN)
            except Exception:
                pass
            try:
                lock_f.close()
            except Exception:
                pass


# --------------------------------------------- CoinBoss 큰 청산맵 (liq-map + liq-heatmap)
# 종목 카드의 '청산벽 7D' 행 → 큰 청산맵 모달. CoinBoss 공개 API 두 개(가격대별 청산 막대·누적선
# + 핵심 클러스터 8곳)를 60초 메모리/디스크 캐시로 묶어 내려준다. 참고용 표시이며 V7·V8-D
# 신호 계산에는 쓰지 않는다.
LQMAP_URL = "https://www.coinboss.com/api/liq-map"
LQHEAT_URL = "https://www.coinboss.com/api/liq-heatmap"
LQ_TTL_SEC = 60
LQ_TIMEOUT = 5.0
LQ_CACHE = os.path.join(DATA_DIR, "liq_map_cache.json")
LQ_LOCK = os.path.join(DATA_DIR, "liq_map_cache.lock")
LQ_RANGES = ("24h", "3d", "7d", "1M")
LQ_RANGE_LABEL = {"24h": "24시간", "3d": "3일", "7d": "7일", "1M": "1개월", "1d": "1일"}
LQ_MEM = {}                  # 프로세스 안 메모리 캐시(같은 프로세스가 이어질 때만 쓰임)
LQ_MEM_LOCK = threading.Lock()


def _lq_unwrap(raw):
    """CoinBoss 응답 방어 파싱 — {"success":true,"data":{...}} 또는 바로 dict."""
    if not isinstance(raw, dict):
        return None
    if raw.get("success") is False:
        return None
    inner = raw.get("data")
    if isinstance(inner, dict) and inner:
        return inner
    return raw


def _lq_get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "pickle-miniapp/1.0",
                                               "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=LQ_TIMEOUT) as resp:
        raw = json.loads(resp.read().decode("utf-8"))
    d = _lq_unwrap(raw)
    if not isinstance(d, dict) or not d:
        raise ValueError("CoinBoss 응답 형식이 올바르지 않습니다")
    return d


def _lq_cum_from_bins(bins):
    """cum 배열이 없거나 길이가 다를 때: 롱은 현재가 쪽(위)부터의 누적, 숏은 현재가 쪽(아래)부터 누적."""
    n = len(bins)
    cum = [0] * n
    run = 0
    for i in range(n - 1, -1, -1):
        if bins[i]["side"] == "long":
            run += bins[i]["total"]
            cum[i] = run
        else:
            run = 0
    run = 0
    for i in range(n):
        if bins[i]["side"] == "short":
            run += bins[i]["total"]
            cum[i] = run
        else:
            run = 0
    return cum


def _lq_parse_map(d):
    """liq-map 응답 → bins/cum/현재가 등 정규화. bins가 비면 None."""
    bins = []
    for b in (d.get("bins") or []):
        if not isinstance(b, dict):
            continue
        price = _liq_price(b.get("price"))
        total = _liq_usd(b.get("total"))
        side = str(b.get("side") or "").strip().lower()
        if price is None or total is None or side not in ("long", "short"):
            continue
        bins.append({"price": price, "side": side, "total": total})
    if not bins:
        return None
    cum_raw = d.get("cum") if isinstance(d.get("cum"), list) else []
    if len(cum_raw) == len(bins):
        cum = []
        for v in cum_raw:
            x = _liq_usd(v)
            cum.append(x if x is not None else 0)
    else:
        cum = _lq_cum_from_bins(bins)
    for i, b in enumerate(bins):
        b["cum"] = cum[i]
    cur = _liq_price(d.get("currentPrice"))
    if cur is None:
        cur = bins[0]["price"]
    total_long = _liq_usd(d.get("totalLong"))
    total_short = _liq_usd(d.get("totalShort"))
    if total_long is None:
        total_long = sum(b["total"] for b in bins if b["side"] == "long")
    if total_short is None:
        total_short = sum(b["total"] for b in bins if b["side"] == "short")
    max_bin = _liq_usd(d.get("maxBin"))
    if not max_bin:
        max_bin = max(b["total"] for b in bins)
    return {
        "currentPrice": cur,
        "binWidth": _liq_price(d.get("binWidth")),
        "bins": bins,
        "cum": cum,
        "maxBin": max_bin,
        "totalLong": total_long,
        "totalShort": total_short,
        "actualLiq24h": _liq_usd(d.get("actualLiq24h")),
        "mapRange": (str(d.get("range")).strip() if d.get("range") else None),
        "updatedAt": _liq_ts_iso(d.get("updatedAt")),
    }


def _lq_parse_heat(d):
    """liq-heatmap(model=2) 응답 → 핵심 클러스터 최대 8곳(규모순)."""
    max_notional = _liq_usd(d.get("maxNotional")) or 0
    clusters = []
    for c in (d.get("clusters") or []):
        if not isinstance(c, dict):
            continue
        price = _liq_price(c.get("price"))
        usd = _liq_usd(c.get("usd"))
        if price is None or usd is None:
            continue
        try:
            strength = float(c.get("strength"))
        except (TypeError, ValueError):
            strength = None
        if strength is None or not math.isfinite(strength):
            strength = (usd / max_notional) if max_notional else 0.0
        clusters.append({"price": price, "usd": usd,
                         "strength": round(max(0.0, min(1.0, strength)), 4)})
    clusters.sort(key=lambda x: x["usd"], reverse=True)
    return {"clusters": clusters[:8],
            "currentPrice": _liq_price(d.get("currentPrice")),
            "updatedAt": _liq_ts_iso(d.get("updatedAt"))}


def _lq_fetch_pair(sym, rng):
    """liq-map + liq-heatmap 병렬 GET. 각 결과(또는 예외)를 dict로 돌려준다."""
    urls = {
        "map": LQMAP_URL + "?symbol=" + sym + "&range=" + rng,
        "heat": LQHEAT_URL + "?symbol=" + sym + "&range=" + rng + "&model=2",
    }
    out = {}

    def _one(k, url):
        try:
            out[k] = _lq_get(url)
        except Exception as e:
            out[k + "_err"] = e

    with ThreadPoolExecutor(max_workers=2) as pool:
        futs = [pool.submit(_one, k, u) for k, u in urls.items()]
        for f in futs:
            f.result()
    return out


def _lq_err_text(err):
    if err is None:
        return "응답 없음"
    s = str(err).strip()
    if isinstance(err, ValueError) and s:
        return s[:160]
    return (type(err).__name__ + ((": " + s) if s else ""))[:160]


def _lq_cache_entries():
    raw = _read_json(LQ_CACHE, {})
    entries = raw.get("entries") if isinstance(raw, dict) else None
    return entries if isinstance(entries, dict) else {}


def _lq_cache_put(key, entry):
    """파일 잠금 안에서 호출 — 항목 하나만 갱신하고 3일 넘은 항목은 정리한다."""
    entries = _lq_cache_entries()
    entries[key] = entry
    now = time.time()
    kept = {}
    for k, v in entries.items():
        if not isinstance(v, dict):
            continue
        try:
            age = now - float(v.get("ts") or 0)
        except (TypeError, ValueError):
            continue
        if 0 <= age < 3 * 86400:
            kept[k] = v
    _write_json(LQ_CACHE, {"ts": now, "entries": kept})


def _lq_result(sym, rng, entry, cache, warnings=None, warning=None):
    m = entry.get("map") or {}
    h = entry.get("heat") or {}
    map_rng = m.get("mapRange")
    range_note = None
    if map_rng and map_rng != rng and not (rng == "24h" and map_rng == "1d"):
        range_note = ("CoinBoss 청산맵 막대·누적선은 " + LQ_RANGE_LABEL.get(map_rng, map_rng) +
                      " 기준으로만 제공돼, 위·아래 핵심 청산벽(" + LQ_RANGE_LABEL.get(rng, rng) +
                      " 기준)과 기간이 다릅니다")
    out = {
        "ok": True,
        "symbol": sym,
        "range": rng,
        "rangeLabel": LQ_RANGE_LABEL.get(rng, rng),
        "mapRange": map_rng,
        "mapRangeLabel": LQ_RANGE_LABEL.get(map_rng, map_rng) if map_rng else None,
        "rangeNote": range_note,
        "source": "coinboss",
        "cache": cache,
        "fetchedAt": _kst_now_iso(),
        "updatedAt": m.get("updatedAt") or h.get("updatedAt"),
        "mapUpdatedAt": m.get("updatedAt"),
        "clustersUpdatedAt": h.get("updatedAt"),
        "currentPrice": m.get("currentPrice"),
        "binWidth": m.get("binWidth"),
        "bins": m.get("bins") or [],
        "cum": m.get("cum") or [],
        "maxBin": m.get("maxBin"),
        "totalLong": m.get("totalLong"),
        "totalShort": m.get("totalShort"),
        "actualLiq24h": m.get("actualLiq24h"),
        "clusters": h.get("clusters") or [],
        "warnings": list(warnings or []),
        "rule": ("CoinBoss 공개 API(liq-map·liq-heatmap model=2) · 30개 거래소 모델 추정 · "
                 "참고용, V7·V8-D 신호 미반영"),
    }
    if warning:
        out["warning"] = warning
    return out


def liq_map_cached(sym, rng):
    """종목·기간별 큰 청산맵 — 60초 메모리/디스크 캐시 + 파일 잠금. 예외를 밖으로 내지 않는다."""
    key = sym + "|" + rng
    now = time.time()

    def _mem_fresh():
        with LQ_MEM_LOCK:
            m = LQ_MEM.get(key)
        if not isinstance(m, dict):
            return None
        try:
            age = now - float(m.get("ts") or 0)
        except (TypeError, ValueError):
            return None
        return m if 0 <= age < LQ_TTL_SEC else None

    hit = _mem_fresh()
    if hit:
        return _lq_result(sym, rng, hit, "memory")

    cached = None
    lock_f = None
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        import fcntl
        lock_f = open(LQ_LOCK, "w")
        fcntl.flock(lock_f.fileno(), fcntl.LOCK_EX)
    except Exception:
        lock_f = None
    try:
        # 잠금을 잡는 사이 다른 요청이 캐시를 채웠으면 그대로 쓴다.
        hit = _mem_fresh()
        if hit:
            return _lq_result(sym, rng, hit, "memory")
        cached = _lq_cache_entries().get(key)
        if not isinstance(cached, dict) or not isinstance(cached.get("map"), dict):
            cached = None
        if cached:
            try:
                age = now - float(cached.get("ts") or 0)
            except (TypeError, ValueError):
                age = None
            if age is not None and 0 <= age < LQ_TTL_SEC:
                with LQ_MEM_LOCK:
                    LQ_MEM[key] = cached
                return _lq_result(sym, rng, cached, "fresh")

        raw = _lq_fetch_pair(sym, rng)
        map_data = _lq_parse_map(raw.get("map")) if isinstance(raw.get("map"), dict) else None
        heat_data = _lq_parse_heat(raw.get("heat")) if isinstance(raw.get("heat"), dict) else None
        if map_data is None:
            if cached:
                with LQ_MEM_LOCK:
                    LQ_MEM[key] = cached
                return _lq_result(sym, rng, cached, "stale",
                                  warning="CoinBoss 실시간 갱신 실패 — 직전 캐시(" +
                                          (cached["map"].get("updatedAt") or "이전") + ") 표시")
            return {"ok": False, "symbol": sym, "range": rng,
                    "rangeLabel": LQ_RANGE_LABEL.get(rng, rng),
                    "source": "coinboss", "cache": "none",
                    "error": "CoinBoss 청산맵을 불러오지 못했습니다: " +
                             _lq_err_text(raw.get("map_err"))}

        warnings = []
        if heat_data is None:
            warnings.append("핵심 청산벽(클러스터)을 불러오지 못했습니다: " +
                            _lq_err_text(raw.get("heat_err")))
        entry = {"ts": time.time(), "map": map_data,
                 "heat": heat_data or {"clusters": [], "updatedAt": None}}
        _lq_cache_put(key, entry)
        with LQ_MEM_LOCK:
            LQ_MEM[key] = entry
        return _lq_result(sym, rng, entry, "refreshed", warnings=warnings)
    except Exception as e:
        if cached:
            return _lq_result(sym, rng, cached, "stale",
                              warning="청산맵 갱신 중 오류 — 직전 캐시 표시")
        return {"ok": False, "symbol": sym, "range": rng,
                "rangeLabel": LQ_RANGE_LABEL.get(rng, rng),
                "source": "coinboss", "cache": "none",
                "error": "CoinBoss 청산맵을 불러오지 못했습니다: " + _lq_err_text(e)}
    finally:
        if lock_f is not None:
            try:
                import fcntl
                fcntl.flock(lock_f.fileno(), fcntl.LOCK_UN)
            except Exception:
                pass
            try:
                lock_f.close()
            except Exception:
                pass


def _liq_krw_price(price, usd_krw):
    """달러 가격 → 원화: 1,000원 이상은 원 단위 정수, 10원 이상은 소수 1자리, 그 아래는 2자리."""
    try:
        x = float(price) * float(usd_krw)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(x) or x <= 0:
        return None
    if x >= 1000:
        return int(round(x))
    if x >= 10:
        return round(x, 1)
    return round(x, 2)


def _liq_bucket_with_krw(bucket, usd_krw):
    if not isinstance(bucket, dict):
        return bucket
    out = dict(bucket)
    for side in ("long", "short"):
        node = out.get(side)
        if isinstance(node, dict):
            n2 = dict(node)
            n2["krw_price"] = _liq_krw_price(node.get("price"), usd_krw)
            out[side] = n2
    return out


def _liq_with_krw(entry, usd_krw):
    """청산벽 종목 dict에 usd_krw와 d7/d1 각 벽의 krw_price를 붙인 사본."""
    if not isinstance(entry, dict):
        return entry
    out = dict(entry)
    out["usd_krw"] = usd_krw
    out["d7"] = _liq_bucket_with_krw(entry.get("d7"), usd_krw)
    out["d1"] = _liq_bucket_with_krw(entry.get("d1"), usd_krw)
    return out


def top10_payload(tickers=None, with_deriv=True, deriv_override=None,
                  with_liq=True, liq_override=None, fx_override=None):
    """10종목 카드 + 상단 요약 — 보유 → 돌파 임박 순으로 세워서 내려준다."""
    # fx_override: dict(이미 조회한 환율) / None(여기서 조회) / False(캐시만 읽고 조회는 안 함)
    coins, meta = top10_cached()
    ordered, live_map, dist_map = top10_ranked(coins, tickers or {})
    try:
        funding = funding_rates()
    except Exception:
        funding = {"rates": {}, "source": "unavailable", "ok": False, "stale": False}
    frates = funding.get("rates") or {}
    deriv = None
    if with_deriv:
        if isinstance(deriv_override, dict):
            deriv = deriv_override
        else:
            try:
                deriv = deriv_flow_cached()
            except Exception:
                deriv = {"ok": False, "source": "unavailable", "cache": "none", "coins": {}}
    dcoins = (deriv or {}).get("coins") or {}
    liq = None
    if with_liq:
        if isinstance(liq_override, dict):
            liq = liq_override
        else:
            try:
                liq = liq_wall_cached()
            except Exception:
                liq = {"ok": False, "source": "unavailable", "cache": "none", "coins": {}}
    lcoins = (liq or {}).get("coins") or {}
    fx = None
    usd_krw = None
    if with_liq:
        if isinstance(fx_override, dict):
            fx = fx_override
        else:
            try:
                fx = usd_krw_cached(allow_fetch=(fx_override is None))
            except Exception:
                fx = None
        try:
            v = float((fx or {}).get("usd_krw"))
            usd_krw = round(v, 2) if math.isfinite(v) and v > 0 else None
        except (TypeError, ValueError):
            usd_krw = None
        if usd_krw is None:
            usd_krw = FX_FALLBACK
            fx = {"ok": False, "usd_krw": FX_FALLBACK, "source": "fallback",
                  "cache": "fallback", "updated_at": None}
    out_coins = {}
    for rank, (sym, _label) in enumerate(ordered, 1):
        raw_coin = coins.get(sym) or {"symbol": sym}
        c = dict(raw_coin)
        c.pop("closes_60", None)          # 실시간 재계산용 워밍업 값은 화면에 내보내지 않는다
        c.pop("closes_hist", None)        # 모델 레이어(V8-D/FZ2027-1)용 종가 이력도 내보내지 않는다
        c.pop("signal_hist", None)        # 모델 레이어(FZ2027-1 상태머신)용 신호 이력도 내보내지 않는다
        c.update(live_map.get(sym) or {})
        c["rank"] = rank
        c["breakout_distance"] = dist_map.get(sym)
        tier = top10_tier(sym)
        c["tier"] = tier
        c["tier_label"] = (TOP10_TIER_META.get(tier) or {}).get("label")
        c["overheat"] = overheat_info(raw_coin, frates.get(sym))
        if with_deriv:
            c["deriv_flow"] = dcoins.get(sym)
        if with_liq:
            lw = lcoins.get(sym)
            c["liq_wall"] = _liq_with_krw(lw, usd_krw) if lw is not None else None
        out_coins[sym] = c
    longs = [s for s, _l in ordered if out_coins[s].get("signal") == "LONG"]
    cashes = [s for s, _l in ordered if out_coins[s].get("signal") == "CASH"]
    days = sorted({out_coins[s].get("as_of") for s, _l in ordered if out_coins[s].get("as_of")})
    live_used = any((live_map.get(s) or {}).get("live_price") for s, _l in ordered)
    hot_syms = [s for s, _l in ordered if (out_coins[s].get("overheat") or {}).get("active")]
    surge_syms = [s for s, _l in ordered if (out_coins[s].get("overheat") or {}).get("surge")]
    funding_syms = [s for s, _l in ordered if (out_coins[s].get("overheat") or {}).get("funding")]
    return {
        "assets": [[s, l] for s, l in ordered],
        "coins": out_coins,
        "summary": {
            "total": len(TOP10_ASSETS),
            "long": len(longs),
            "cash": len(cashes),
            "long_symbols": longs,
            "cash_symbols": cashes,
            "order": [s for s, _l in ordered],
            "first": ordered[0][0] if ordered else None,
            "as_of": days[-1] if days else None,
            "close_hours": {s: TOP10_CLOSE_HOUR.get(s) for s, _l in ordered},
            "per_coin_close": True,
            "overheat": {
                "count": len(hot_syms),
                "symbols": hot_syms,
                "surge_symbols": surge_syms,
                "funding_symbols": funding_syms,
                "threshold_surge_30d_pct": OVERHEAT_SURGE_PCT,
                "threshold_funding_pct": round(OVERHEAT_FUNDING_RATE * 100.0, 4),
                "funding_basis": "latest_8h",
                "funding_note": "최신 1회(8h) 펀딩비 > +0.03% (참고용 · 연구 기준 3일 평균과 상이)",
                "funding_ok": bool(funding.get("ok")),
                "funding_source": funding.get("source") or "unavailable",
            },
            "deriv": ({"ok": bool(deriv.get("ok")), "source": deriv.get("source")}
                      if deriv is not None else None),
            "liq": ({"ok": bool(liq.get("ok")), "source": liq.get("source"),
                     "updated_at": liq.get("updated_at"),
                     "usd_krw": usd_krw,
                     "usd_krw_source": (fx or {}).get("source"),
                     "usd_krw_cache": (fx or {}).get("cache"),
                     "usd_krw_updated_at": (fx or {}).get("updated_at")}
                    if liq is not None else None),
        },
        "rule": "Close > SMA20 and RSI14 > 50 · 빗썸 KRW 1시간봉 → 종목별 마감 시각 일봉",
        "order_rule": "보유(LONG) 먼저 → 돌파 임박 순(종목별 마감 시각 종가 기준 20일선 이격 + RSI14)",
        "switch_rule": ("전환가 = 다음 일봉(종목별 마감 시각 마감) 종가가 넘어야 할 V7 경계 = max(SMA20 경계, RSI14=50 경계) "
                        "· 초과면 보유, 이하면 현금"),
        "close_rule": ("종목별 최적 마감 시각(KST) — 빗썸 1시간봉을 마감 시각 기준 24시간 일봉으로 재구성해 "
                       "V7(E1) 계산 · BTC 20시 · ETH 17시 · XRP 22시 · SOL 17시 · DOGE 14시 · ADA 6시 · "
                       "AVAX 23시 · LINK 0시 · TRX 20시 · BCH 22시"),
        "live_rule": "현재가와 24시간 거래량 배수만 실시간(빗썸 acc_trade_volume_24h ÷ 종목 마감 일봉 20일 평균)", 
        "deriv_rule": ("파생수급 = OKX USDT 무기한 24h 가격변화 × 24h OI 변화율 → 4상태 라벨 "
                       "(가격↑·OI↑ 신규 롱 유입 / 가격↑·OI↓ 숏 커버링 반등 / 가격↓·OI↑ 신규 숏 유입 / "
                       "가격↓·OI↓ 롱 청산 투매) · 개미 쏠림 = OKX 전체 계좌 롱숏 비율(1H) · "
                       "고래 쏠림 = OKX 상위 트레이더 포지션 비율(1H) · 참고용, V7·V8-D 신호 미반영"),
        "liq_rule": ("청산벽 = CoinBoss 30개 거래소 모델 추정 · 7일(d7)/1일(d1) 기준 가장 두꺼운 "
                     "롱(아래)·숏(위) 청산 벽 · 원화 가격은 실시간 USD/KRW 환율 환산(30분 캐시) · "
                     "참고용, V7·V8-D 신호 미반영"),
        "tiers": {str(k): v for k, v in TOP10_TIER_META.items()},
        "tier_rule": "1군 = 5.5년 V7 연복리 +30~63%, 2군 = +13~23%",
        "volume_rule": ("거래량 배수 = 그날 거래량 ÷ 직전 20일 평균(당일 제외). "
                        "장중 실시간 배수 = 빗썸 최근 24시간 누적 거래량 ÷ 같은 20일 평균(24시간 기준). "
                        "1.2배↑: Top 10 907건 중 342건 승률 33.6%·건당 +6.26% "
                        "vs 1.2배 미만 565건 22.8%·+1.07%"),
        "volume_hot": VOL_RATIO_HOT,
        "tier_counts": {"1": sum(1 for s, _l in ordered if top10_tier(s) == 1),
                        "2": sum(1 for s, _l in ordered if top10_tier(s) == 2)},
        "live": live_used,
        "meta": meta,
    }


def _bucket_of(days):
    for key, _label, lo, hi in CASH_BUCKETS:
        if lo <= days <= hi:
            return key
    return None


def v7_cash_bucket_stats(days, closes):
    """V7 진입 매매를 '직전 현금 관망 길이'로 나눈 실측 통계.

    entry = 신호가 켜진 날 종가, exit = 신호가 꺼진 날 종가, 수익률에서 왕복 0.08% 차감.
    아직 청산되지 않은 매매는 통계에서 뺀다(끝난 매매만).
    """
    m20 = sma_series(closes, 20)
    r14 = rsi_series(closes, 14)
    sig = [("LONG" if m20[i] is not None and r14[i] is not None
            and closes[i] > m20[i] and r14[i] > 50 else "CASH") for i in range(len(closes))]
    trades, open_trade = [], None
    in_pos, entry_i, last_exit = False, 0, 20
    cash_run = 0
    for i in range(20, len(closes)):
        s = sig[i]
        if not in_pos and s == "LONG":
            in_pos, entry_i = True, i
            open_trade = {"cash_days": i - last_exit, "entry_day": days[i]}
        elif in_pos and s == "CASH":
            in_pos, last_exit = False, i
            open_trade.update(ret=(closes[i] / closes[entry_i] - 1) * 100 - V7_FEE_PCT,
                              exit_day=days[i], hold=i - entry_i)
            trades.append(open_trade)
            open_trade = None
    for s in reversed(sig):
        if s == "CASH":
            cash_run += 1
        else:
            break

    stats = {}
    for key, label, lo, hi in CASH_BUCKETS:
        sub = [t for t in trades if lo <= t["cash_days"] <= hi]
        wins = [t for t in sub if t["ret"] > 0]
        stats[key] = {
            "label": label,
            "trades": len(sub),
            "win_rate_pct": round(100.0 * len(wins) / len(sub), 1) if sub else None,
            "avg_ret_pct": round(sum(t["ret"] for t in sub) / len(sub), 2) if sub else None,
            "avg_win_pct": (round(sum(t["ret"] for t in wins) / len(wins), 1)
                            if wins else None),
        }
    return {
        "signal": sig[-1],
        "cash_run_days": cash_run if sig[-1] == "CASH" else 0,
        "prev_cash_days": (open_trade or {}).get("cash_days") if in_pos else None,
        "since_date": days[len(days) - cash_run] if cash_run and cash_run < len(days) else None,
        "closed_trades": len(trades),
        "stats": stats,
    }


def _z_curve(vals):
    n = len(vals)
    mu = sum(vals) / n
    sd = math.sqrt(sum((v - mu) ** 2 for v in vals) / n)
    return [(v - mu) / sd if sd else 0.0 for v in vals]


def _norm100(vals, base):
    if not base:
        return []
    return [round(v / base * 100, 2) for v in vals]


def fractal_chart_series(days, closes, p1_start, w=FRACTAL_WINDOW, fwd=FRACTAL_CHART_FWD):
    """미니 차트용 정규화 시계열 — 현재 60일 · 1위 프랙탈의 과거 60일 · 그 이후 60일.

    세 선 모두 '지금(0일차)'을 100으로 맞춘다. 그래서 과거 60일 선은 끝점이, 이후 경로는
    시작점이 100에서 현재 선의 끝과 만나고, 오른쪽으로 남은 60일은 그때 실제로 벌어진 일이 된다.
    """
    n = len(closes)
    if p1_start is None or p1_start < 0 or p1_start + w + fwd > n:
        return None
    cur = closes[n - w:]
    base = closes[p1_start + w - 1]
    return {
        "cur_60": _norm100(cur, cur[-1]),
        "p1_60": _norm100(closes[p1_start:p1_start + w], base),
        "p1_fwd_60": _norm100(closes[p1_start + w:p1_start + w + fwd], base),
        "cur_ret_pct": round((cur[-1] / cur[0] - 1) * 100, 1),
        "p1_fwd_ret_pct": round((closes[p1_start + w + fwd - 1] / base - 1) * 100, 1),
        "cur_from": days[n - w], "cur_to": days[n - 1],
        "p1_from": days[p1_start], "p1_to": days[p1_start + w - 1],
        "p1_fwd_to": days[p1_start + w + fwd - 1],
        "window_days": w, "fwd_days": fwd,
    }


def _fwd_returns(closes, end, horizons=(7, 14, 30, 60)):
    p0 = closes[end]
    out = {}
    for h in horizons:
        out["fwd%d_pct" % h] = (round((closes[end + h] / p0 - 1) * 100, 1)
                                if end + h < len(closes) else None)
    return out


def _corr(a, b):
    n = len(a)
    if n < 3:
        return 0.0
    ma = sum(a) / n
    mb = sum(b) / n
    va = sum((x - ma) ** 2 for x in a)
    vb = sum((y - mb) ** 2 for y in b)
    if va <= 0 or vb <= 0:
        return 0.0
    return sum((x - ma) * (y - mb) for x, y in zip(a, b)) / math.sqrt(va * vb)


def _vol_ratio_series(vols, k=20):
    """거래량 / 직전 k봉 평균거래량 — 1.0이면 평소 수준, 2.0이면 두 배."""
    out, run = [], 0.0
    for i, v in enumerate(vols):
        run += v
        if i >= k:
            run -= vols[i - k]
        out.append(v / (run / min(i + 1, k)) if run > 0 else None)
    return out


def _joint_coin_prep(bars, w):
    """코인 하나를 4지표 비교에 필요한 시계열로 미리 펼쳐 둔다."""
    closes = [r[2] for r in bars]
    vols = [r[5] if len(r) >= 6 else None for r in bars]
    rsi = rsi_series(closes, 14)
    m20 = sma_series(closes, 20)
    vols_ok = all(v is not None and math.isfinite(v) and v > 0 for v in vols)
    vr = _vol_ratio_series(vols, 20) if vols_ok else None
    return {
        "closes": closes, "z": _z_curve(closes[-w:]),
        "rsi": rsi, "rsi_win": rsi[-w:], "rsi_last": rsi[-1],
        "m20": m20,
        "dev_last": (closes[-1] / m20[-1] - 1) * 100 if m20[-1] else 0.0,
        "dd_last": (closes[-1] / max(closes[-w:]) - 1) * 100,
        "vr": vr, "vr_win": (vr[-w:] if vr else None), "vr_last": (vr[-1] if vr else None),
    }


def _joint_coin_window(P, i, w):
    """후보 60봉 하나에 대한 코인별 4지표 유사도(0~1)와 그 당시 값."""
    closes, rsi, m20, vr = P["closes"], P["rsi"], P["m20"], P["vr"]
    end = i + w - 1
    win = closes[i:i + w]

    # 1) 가격 모양: 60일 종가 z-곡선 피어슨 상관계수 (r=-1~1 → 0~1)
    r = sum(a * b for a, b in zip(P["z"], _z_curve(win))) / w
    price_sim = (r + 1) / 2

    # 2) 낙폭 깊이: 60일 고점 대비 낙폭 차이 + 20일선 이격도 차이
    dd = (win[-1] / max(win) - 1) * 100
    dev = (closes[end] / m20[end] - 1) * 100 if m20[end] else 0.0
    dd_sim = (0.65 * math.exp(-abs(dd - P["dd_last"]) / JOINT_DD_SCALE)
              + 0.35 * math.exp(-abs(dev - P["dev_last"]) / JOINT_DEV_SCALE))

    # 3) RSI14 흐름: 60일 RSI 시계열 상관 + 끝점 수치 근접도
    rsi_end = rsi[end]
    end_sim = (math.exp(-abs(rsi_end - P["rsi_last"]) / JOINT_RSI_SCALE)
               if rsi_end is not None and P["rsi_last"] is not None else 0.5)
    pairs = [(a, b) for a, b in zip(P["rsi_win"], rsi[i:i + w]) if a is not None and b is not None]
    if len(pairs) >= 30:
        rsi_sim = 0.5 * ((_corr([p[0] for p in pairs], [p[1] for p in pairs]) + 1) / 2) + 0.5 * end_sim
    else:
        rsi_sim = end_sim

    # 4) 거래량 변화: 20일 평균 대비 거래량 배율 시계열 상관 + 끝점 근접도
    vol_sim = vol_ratio = None
    if vr is not None:
        seg = vr[i:i + w]
        if all(v is not None for v in seg):
            vol_ratio = seg[-1]
            vp = [(a, b) for a, b in zip(P["vr_win"], seg) if a is not None and b is not None]
            if len(vp) >= 30:
                v_corr = (_corr([p[0] for p in vp], [p[1] for p in vp]) + 1) / 2
                v_end = (math.exp(-abs(vol_ratio - P["vr_last"]) / JOINT_VOL_SCALE)
                         if P["vr_last"] else 0.5)
                vol_sim = 0.7 * v_corr + 0.3 * v_end
            else:
                vol_sim = 0.5
    return {"price_sim": price_sim, "price_r": r, "dd_sim": dd_sim, "dd_pct": dd, "dev_pct": dev,
            "rsi_sim": rsi_sim, "rsi_value": rsi_end, "vol_sim": vol_sim, "vol_ratio": vol_ratio}


def _joint_combine(btc_m, eth_m):
    """두 코인의 4지표 유사도를 가중 합산 → 종합 점수(0~100)와 항목별 기여 점수.

    거래량이 없는 코인이면 그 항만 빼고 나머지 가중치를 다시 나눠 쓴다.
    """
    sims = {}
    for key, _w in JOINT_WEIGHTS:
        vals = [m[key + "_sim"] for m in (btc_m, eth_m) if m.get(key + "_sim") is not None]
        sims[key] = (sum(vals) / len(vals)) if vals else None
    base = sum(wt for key, wt in JOINT_WEIGHTS if sims[key] is not None)
    if base <= 0:
        return 0.0, {}, {}, {}
    score = 100.0 * sum(wt * sims[key] for key, wt in JOINT_WEIGHTS if sims[key] is not None) / base
    parts = {key: (round(100.0 * wt * sims[key] / base, 1) if sims[key] is not None else None)
             for key, wt in JOINT_WEIGHTS}
    maxes = {key: (round(100.0 * wt / base, 1) if sims[key] is not None else 0.0)
             for key, wt in JOINT_WEIGHTS}
    return score, parts, maxes, {k: (round(v, 3) if v is not None else None) for k, v in sims.items()}


# ------------------------------- TOP 3 예상 경로 (점수 가중 평균 · 날짜 · 원화 범위)
# 고른 TOP 3 구간이 끝난 뒤 실제로 지나간 60일을 'day 0 = 100'으로 맞춰 두고, 종합 점수에
# 비례한 가중치(w_k = score_k / Σscore)로 평균 경로와 범위 밴드를 만든다. 지금 가격(빗썸
# 마지막 마감 종가)에 그 상대 경로를 곱하면 원화 예상 범위가 된다 — 확정 예측이 아니라
# 과거 실제 경로를 현재가에 대입한 참고 범위다.

def _proj_pct(v):
    return round(v - 100.0, 1)


def _proj_krw(cur_krw, v):
    return int(round(cur_krw * v / 100.0))


def _mmdd(base_day, offset):
    return (base_day + timedelta(days=int(offset))).strftime("%m.%d")


def _iso_offset(base_day, offset):
    return (base_day + timedelta(days=int(offset))).isoformat()


def _proj_extreme(paths, wts, cur_krw, as_of, span, pick):
    """1~span일 안의 저점(trough) 또는 고점(peak) — 후보별 도달일과 그때 가격."""
    days_k, vals_k, per = [], [], []
    for k, path in enumerate(paths):
        seg = path[:span]
        target = min(seg) if pick == "min" else max(seg)
        d = seg.index(target) + 1          # 같은 값이면 가장 이른 날
        days_k.append(d)
        vals_k.append(target)
        per.append({"rank": k + 1, "day": d, "pct": _proj_pct(target),
                    "price_krw": _proj_krw(cur_krw, target)})
    w_mean = sum(wt * v for wt, v in zip(wts, vals_k))
    lo_d, hi_d = min(days_k), max(days_k)
    return {
        "days": span, "day_min": lo_d, "day_max": hi_d,
        "avg_day": int(round(sum(wt * d for wt, d in zip(wts, days_k)))),
        "date_min": _mmdd(as_of, lo_d), "date_max": _mmdd(as_of, hi_d),
        "date_from": _iso_offset(as_of, lo_d), "date_to": _iso_offset(as_of, hi_d),
        "w_mean_pct": _proj_pct(w_mean),
        "min_pct": _proj_pct(min(vals_k)), "max_pct": _proj_pct(max(vals_k)),
        "w_mean_krw": _proj_krw(cur_krw, w_mean),
        "min_krw": _proj_krw(cur_krw, min(vals_k)),
        "max_krw": _proj_krw(cur_krw, max(vals_k)),
        "candidates": per,
    }


def fractal_projection(days, closes, picked, wts, w=FRACTAL_WINDOW, fwd=JOINT_FWD):
    """선정된 TOP 3의 실제 향후 60일 경로 → 가중 평균 경로·범위 밴드·구간별 예상 날짜.

    모든 금액은 빗썸 마지막 마감 종가(cur_price_krw)에 상대 경로를 곱해 산출하고,
    날짜는 as_of(KST 마감일) + timedelta(days=D)로 정확히 센다.
    """
    cur_krw = closes[-1]
    as_of = date.fromisoformat(days[-1])
    paths = []
    for c in picked:
        i = c["_i"]
        base = closes[i + w - 1]                  # day 0 = 그 구간의 마지막 종가
        paths.append([closes[i + w - 1 + d] / base * 100.0 for d in range(1, fwd + 1)])

    series = []
    for d in range(1, fwd + 1):
        vals = [p[d - 1] for p in paths]
        series.append({
            "d": d,
            "w_mean": round(sum(wt * v for wt, v in zip(wts, vals)), 2),
            "band_min": round(min(vals), 2),
            "band_max": round(max(vals), 2),
        })

    ends = [p[fwd - 1] for p in paths]
    w_end = sum(wt * v for wt, v in zip(wts, ends))
    horizon = {
        "days": fwd, "date": _mmdd(as_of, fwd), "date_iso": _iso_offset(as_of, fwd),
        "w_mean_pct": _proj_pct(w_end),
        "min_pct": _proj_pct(min(ends)), "max_pct": _proj_pct(max(ends)),
        "w_mean_krw": _proj_krw(cur_krw, w_end),
        "min_krw": _proj_krw(cur_krw, min(ends)),
        "max_krw": _proj_krw(cur_krw, max(ends)),
        "candidates": [{"rank": k + 1, "pct": _proj_pct(v), "price_krw": _proj_krw(cur_krw, v)}
                       for k, v in enumerate(ends)],
    }
    return {
        "as_of": days[-1],
        "cur_price_krw": int(round(cur_krw)),
        "horizon_days": fwd,
        "weights": [{"rank": k + 1, "score": picked[k]["score"], "weight": round(wt, 4)}
                    for k, wt in enumerate(wts)],
        "series": series,
        "trough_30d": _proj_extreme(paths, wts, cur_krw, as_of, 30, "min"),
        "horizon_60d": horizon,
        "peak_60d": _proj_extreme(paths, wts, cur_krw, as_of, fwd, "max"),
    }


def joint_fractals(btc_bars, eth_bars, top_n=3):
    """BTC·ETH를 같은 날짜에 겹쳐 놓고, 두 코인 모두와 닮은 60일 구간 상위 3개.

    후보마다 코인별로 4지표를 각각 구해 0~1 유사도로 바꾸고 — ① 60일 종가 z-곡선
    상관계수(가격 모양) ② 60일 고점 대비 낙폭·20일선 이격도(낙폭 깊이) ③ 60일 RSI14
    시계열 상관+끝점 근접(RSI 흐름) ④ 20일 평균 대비 거래량 배율 시계열(거래량 변화) —
    가중치 45/25/20/10으로 합산한 종합 점수(0~100)로 줄을 세운다. BTC·ETH 각각의
    점수를 평균해 한 코인만 닮은 구간은 밀려난다. 두 코인의 공통 날짜만 쓰되,
    후보 구간은 2021-01-01 이후에 시작하는 것만 찾는다(지표 계산은 그 앞 전 역사 봉으로
    워밍업하고, 현재 60일 구간 판정은 그대로 전 역사를 쓴다).
    """
    bmap = {r[0]: r for r in btc_bars}
    emap = {r[0]: r for r in eth_bars}
    days = sorted(set(bmap) & set(emap))
    n = len(days)
    w = FRACTAL_WINDOW
    fwd = JOINT_FWD
    if n < w + FRACTAL_SKIP + 10:
        raise RuntimeError("joint: not enough common bars")
    i_min = next((k for k, d in enumerate(days) if d >= FRACTAL_FROM), n)
    if i_min >= n - w - FRACTAL_SKIP + 1:
        raise RuntimeError("joint: not enough candidate bars since %s" % FRACTAL_FROM)
    bp = _joint_coin_prep([bmap[d] for d in days], w)
    ep = _joint_coin_prep([emap[d] for d in days], w)
    cands = []
    for i in range(i_min, n - w - FRACTAL_SKIP + 1):
        end = i + w - 1
        if end + fwd > n - 1:
            break
        bm = _joint_coin_window(bp, i, w)
        em = _joint_coin_window(ep, i, w)
        score, parts, maxes, sims = _joint_combine(bm, em)
        cands.append({
            "score": round(score, 1),
            "parts": parts, "parts_max": maxes, "sim": sims,
            "avg_r": round((bm["price_r"] + em["price_r"]) / 2, 3),
            "r_btc": round(bm["price_r"], 3), "r_eth": round(em["price_r"], 3),
            "start": days[i], "end": days[end],
            "btc_dd_pct": round(bm["dd_pct"], 1), "eth_dd_pct": round(em["dd_pct"], 1),
            "btc_dev_pct": round(bm["dev_pct"], 1), "eth_dev_pct": round(em["dev_pct"], 1),
            "btc_rsi": round(bm["rsi_value"], 1) if bm["rsi_value"] is not None else None,
            "eth_rsi": round(em["rsi_value"], 1) if em["rsi_value"] is not None else None,
            "btc_vol": round(bm["vol_ratio"], 2) if bm["vol_ratio"] is not None else None,
            "eth_vol": round(em["vol_ratio"], 2) if em["vol_ratio"] is not None else None,
            "_i": i,
        })
    if not cands:
        raise RuntimeError("joint: no candidate windows")
    cands.sort(key=lambda c: c["score"], reverse=True)
    picked = []
    for c in cands:
        if all(abs(c["_i"] - p["_i"]) >= FRACTAL_GAP for p in picked):
            picked.append(c)
        if len(picked) >= top_n:
            break

    bc = bp["closes"]
    ec = ep["closes"]
    series = None
    if picked:
        i0 = picked[0]["_i"]
        sb = fractal_chart_series(days, bc, i0)
        se = fractal_chart_series(days, ec, i0)
        if sb and se:
            series = {"BTC": sb, "ETH": se}
    projection = None
    if picked:
        scores = [float(c["score"]) for c in picked]
        total = sum(scores)
        if total > 0:
            wts = [s / total for s in scores]
            projection = {"BTC": fractal_projection(days, bc, picked, wts),
                          "ETH": fractal_projection(days, ec, picked, wts)}
    for c in picked:
        end = c["_i"] + w - 1
        c["btc"] = _fwd_returns(bc, end)
        c["eth"] = _fwd_returns(ec, end)
        c.pop("_i", None)
    return {
        "history": {"from": days[i_min], "to": days[-1], "bars": n - i_min, "gap": FRACTAL_GAP,
                    "search_from": FRACTAL_FROM, "total_bars": n},
        "window": {
            "start": days[-w], "end": days[-1], "bars": n,
            "btc_dd_pct": round(bp["dd_last"], 1),
            "eth_dd_pct": round(ep["dd_last"], 1),
            "btc_rsi": round(bp["rsi_last"], 1) if bp["rsi_last"] is not None else None,
            "eth_rsi": round(ep["rsi_last"], 1) if ep["rsi_last"] is not None else None,
            "btc_vol": round(bp["vr_last"], 2) if bp["vr_last"] is not None else None,
            "eth_vol": round(ep["vr_last"], 2) if ep["vr_last"] is not None else None,
        },
        "weights": {k: wt for k, wt in JOINT_WEIGHTS},
        "volume": {"BTC": bp["vr"] is not None, "ETH": ep["vr"] is not None},
        "candidates": len(cands),
        "top": picked,
        "series": series,
        "projection": projection,
    }


def similar_fractals(days, closes, top_n=3):
    """최근 60봉 종가 z-곡선과 과거 구간의 피어슨 상관계수 상위 구간.

    후보는 미래 30봉이 이미 마감된 구간이고, 현재 60봉과 겹치지 않도록 끝이 90봉 전 이전인
    구간만 쓴다. 고른 구간끼리는 시작이 60봉 이상 떨어지게 한다.
    """
    n = len(closes)
    w = FRACTAL_WINDOW
    if n < w + FRACTAL_FWD + 10:
        raise RuntimeError("fractal: not enough bars")
    cur = closes[-w:]
    cz = _z_curve(cur)
    cands = []
    for i in range(0, n - w - FRACTAL_SKIP + 1):
        end = i + w - 1
        win = closes[i:i + w]
        wz = _z_curve(win)
        r = sum(a * b for a, b in zip(cz, wz)) / w
        p0 = closes[end]
        cands.append({
            "r": round(r, 3), "start": days[i], "end": days[end],
            "dd_pct": round((win[-1] / max(win) - 1) * 100, 1),
            "fwd7_pct": round((closes[end + 7] / p0 - 1) * 100, 1),
            "fwd14_pct": round((closes[end + 14] / p0 - 1) * 100, 1),
            "fwd30_pct": round((closes[end + 30] / p0 - 1) * 100, 1),
            "fwd60_pct": round((closes[end + 60] / p0 - 1) * 100, 1),
            "_i": i,
        })
    cands.sort(key=lambda c: c["r"], reverse=True)
    picked = []
    for c in cands:
        if all(abs(c["_i"] - p["_i"]) >= FRACTAL_GAP for p in picked):
            picked.append(c)
        if len(picked) >= top_n:
            break
    series = fractal_chart_series(days, closes, picked[0]["_i"]) if picked else None
    for c in picked:
        c.pop("_i", None)
    return {
        "history": {"from": days[0], "to": days[-1], "bars": n, "gap": FRACTAL_GAP},
        "window": {"start": days[-w], "end": days[-1],
                   "dd_pct": round((cur[-1] / max(cur) - 1) * 100, 1)},
        "candidates": len(cands),
        "top": picked,
        "series": series,
    }


# ------------------------------------- 200일 장기 바닥 경보 (전 역사 빗썸 일봉)
# BTC: 200일선 대비 종가 괴리율 -35% 이하 / ETH: 200일 볼린저밴드 하단(MA200 - 2σ200) 이하.
# 경보일 종가 진입 가정으로 전 역사를 30일 쿨다운으로 추려 이후 60일 실제 승률·건수·평균을 낸다.

def _sma200_series(closes):
    n = len(closes)
    out = [None] * n
    run = 0.0
    for i, c in enumerate(closes):
        run += c
        if i >= 200:
            run -= closes[i - 200]
        if i >= 199:
            out[i] = run / 200.0
    return out


def long_bottom_stats(days, closes, trig_idx, cooldown=LONG_BOTTOM_COOLDOWN, fwd=LONG_BOTTOM_FWD):
    """경보가 켜진 날을 쿨다운으로 추려 이후 fwd일 종가 수익률을 실측한다.

    경보일 종가로 진입했다고 보고 fwd일 뒤 종가와 비교한다. fwd일 뒤 봉이 아직 없는
    최근 경보는 건수에서 뺀다. 한 번 잡은 날부터 cooldown일 안의 경보는 같은 바닥
    구간으로 보고 건너뛴다.
    """
    events, last = [], None
    for i in trig_idx:
        if last is not None and i - last < cooldown:
            continue
        last = i
        if i + fwd < len(closes):
            events.append((days[i], (closes[i + fwd] / closes[i] - 1.0) * 100.0))
    rets = [r for _d, r in events]
    wins = [r for r in rets if r > 0]
    return {
        "horizon_days": fwd,
        "cooldown_days": cooldown,
        "events": len(rets),
        "wins": len(wins),
        "win_rate_pct": round(100.0 * len(wins) / len(rets), 1) if rets else None,
        "avg_ret_pct": round(sum(rets) / len(rets), 2) if rets else None,
        "last_event": events[-1][0] if events else None,
        "event_days": [d for d, _r in events],
    }


def btc_long_bottom(days, closes):
    """BTC: 200일선 대비 종가 괴리율이 -35% 이하일 때 경보."""
    ma200 = _sma200_series(closes)
    if ma200[-1] is None:
        raise RuntimeError("long_bottom: not enough bars")
    dev = [((c / m - 1.0) * 100.0 if m else None) for c, m in zip(closes, ma200)]
    trig = [i for i, d in enumerate(dev) if d is not None and d <= BTC_LONG_BOTTOM_PCT]
    return {
        "kind": "ma200",
        "threshold_pct": BTC_LONG_BOTTOM_PCT,
        "close": round(closes[-1], 1),
        "ma200": round(ma200[-1], 1),
        "dev_ma200_pct": round(dev[-1], 2),
        "triggered": bool(dev[-1] <= BTC_LONG_BOTTOM_PCT),
        "stats": long_bottom_stats(days, closes, trig),
    }


def eth_long_bottom(days, closes):
    """ETH: 200일 볼린저밴드 하단(MA200 - 2σ200, 표본표준편차 n-1) 이하일 때 경보."""
    n = len(closes)
    ma200 = _sma200_series(closes)
    if ma200[-1] is None:
        raise RuntimeError("long_bottom: not enough bars")
    lower = [None] * n
    for i in range(199, n):
        m = ma200[i]
        seg = closes[i - 199:i + 1]
        sd = math.sqrt(sum((x - m) ** 2 for x in seg) / 199.0)
        lower[i] = m - ETH_BB200_MULT * sd
    dev = [((c / b - 1.0) * 100.0 if b else None) for c, b in zip(closes, lower)]
    trig = [i for i in range(n) if lower[i] is not None and closes[i] <= lower[i]]
    return {
        "kind": "bb200",
        "close": round(closes[-1], 1),
        "ma200": round(ma200[-1], 1),
        "bb200_lower": round(lower[-1], 1),
        "dev_bb200_pct": round(dev[-1], 2),
        "triggered": bool(closes[-1] <= lower[-1]),
        "stats": long_bottom_stats(days, closes, trig),
    }


def coin_insights(coin, bars):
    days = [r[0] for r in bars]
    closes = [r[2] for r in bars]
    out = {"coin": coin, "bars": len(bars), "from": days[0], "to": days[-1]}
    try:
        out.update(v7_cash_bucket_stats(days, closes))
        out["bucket"] = _bucket_of(out.get("cash_run_days") or 0) if out["signal"] == "CASH" else None
        if out["signal"] == "LONG" and out.get("prev_cash_days"):
            out["bucket"] = _bucket_of(out["prev_cash_days"])
    except Exception as exc:
        out["stats_error"] = type(exc).__name__
    try:
        out["fractal"] = similar_fractals(days, closes)
    except Exception as exc:
        out["fractal_error"] = type(exc).__name__
    try:
        out["long_bottom"] = (btc_long_bottom(days, closes) if coin == "BTC"
                              else eth_long_bottom(days, closes))
    except Exception as exc:
        out["long_bottom_error"] = type(exc).__name__
    return out


def insights_payload():
    """빗썸 일봉 캐시가 새로 바뀔 때만 다시 계산한다(하루 1회 + 1시간 TTL 안전장치)."""
    cached = _read_json(INSIGHTS_CACHE, {})
    coins, meta = {}, {"source": "bithumb_daily", "bars_target": BITHUMB_BARS}
    fresh_days, bars_by_coin = {}, {}
    for coin in ("BTC", "ETH"):
        try:
            bars, fetch_meta = bithumb_daily_bars(coin)
            fresh_days[coin] = bars[-1][0] if bars else None
            meta.setdefault("fetch", {})[coin] = fetch_meta
            if len(bars) < BITHUMB_MIN_BARS:
                coins[coin] = {"coin": coin, "source": "unavailable",
                               "bars": len(bars), "error": "not_enough_bars"}
                continue
            bars_by_coin[coin] = bars
            coins[coin] = coin_insights(coin, bars)
        except Exception as exc:
            coins[coin] = {"coin": coin, "source": "unavailable", "error": type(exc).__name__}

    joint = None
    if len(bars_by_coin) == 2:
        try:
            joint = joint_fractals(bars_by_coin["BTC"], bars_by_coin["ETH"])
        except Exception as exc:
            joint = {"error": type(exc).__name__}

    computed_day = min([d for d in fresh_days.values() if d] or [""]) or ""
    have = cached.get("computed_day") or ""
    age = None
    try:
        at = datetime.fromisoformat(cached.get("computed_at"))
        if at.tzinfo is None:
            at = at.replace(tzinfo=timezone.utc)
        age = (datetime.now(timezone.utc) - at).total_seconds()
    except Exception:
        age = None
    if (cached.get("schema") == INSIGHTS_SCHEMA and have == computed_day
            and cached.get("coins") and cached.get("joint")
            and age is not None and 0 <= age < INSIGHTS_TTL_SEC):
        coins = cached["coins"]
        joint = cached["joint"]
        meta["cache"] = "fresh"
    else:
        meta["cache"] = "recomputed"
        if (computed_day and joint and not joint.get("error")
                and not any(c.get("source") == "unavailable" for c in coins.values())):
            _write_json(INSIGHTS_CACHE, {"schema": INSIGHTS_SCHEMA, "computed_day": computed_day,
                                         "coins": coins, "joint": joint,
                                         "computed_at": datetime.now(timezone.utc).isoformat(timespec="seconds")})

    as_of = min([d for d in fresh_days.values() if d] or [""])
    return {"ok": True, "as_of": as_of or None, "first_day": (coins.get("BTC") or {}).get("from"),
            "bars": (coins.get("BTC") or {}).get("bars"), "coins": coins, "joint": joint,
            "meta": meta, "schema": INSIGHTS_SCHEMA,
            "rule": "Close > SMA20 and RSI14 > 50 · 빗썸 일봉 · 수수료 왕복 0.08%"}


# --------------------------------- 참고용 외부 게이트 (ETF 순유입 · 공포탐욕 지수)
# V7 매매 신호(LONG/CASH) 계산에는 전혀 쓰지 않는다. 화면 상단에 참고로만 보여 주는
# 전진검증 후보 2종이다:
#   1) 미국 현물 BTC·ETH ETF 일간 순유입(Farside) — 마지막 25·30개 일간 관측치 누적 합
#   2) Alternative.me 공포·탐욕 지수(FNG) — 기준 FNG > 15 (≤15 극단 공포면 진입 차단 후보)
# 외부 조회가 느리거나 실패해도 대시보드가 그대로 뜨도록 1시간 디스크 캐시를 두고,
# 실패 시에는 작업 폴더 CSV 최신치 → 내장 시드(2026-12-19 시점) 순으로 떨어진다.
EG_CACHE = os.path.join(DATA_DIR, "external_gates_cache.json")
EG_TTL_SEC = 3600
EG_NOTE = "※ 참고용 (전진검증 후보 — V7 매매 신호에는 미반영)"
EG_FARSIDE_URL = {"btc": "https://farside.co.uk/btc/", "eth": "https://farside.co.uk/eth/"}
EG_FNG_URL = "https://api.alternative.me/fng/?limit=5"
# 폴백 CSV 경로도 __file__ 기준 상대경로로 찾는다(배포 위치가 바뀌어도 깨지지 않게).
#   워크스페이스 연구 폴더 → (저장소 사본에서) 워크스페이스 연구 폴더 → 저장소 동결 데이터(research/final-synthesis/data)
EG_ETF_DIR = os.environ.get("EG_ETF_DIR") or _pick_existing(
    ["../../work_research/v7-external-filters/data/etf",
     "../../../../../work_research/v7-external-filters/data/etf",
     "../../../final-synthesis/data"],
    "../../work_research/v7-external-filters/data/etf")
EG_FNG_DIR = os.environ.get("EG_FNG_DIR") or _pick_existing(
    ["../../work_research/v7-external-filters/data/stable_fng",
     "../../../../../work_research/v7-external-filters/data/stable_fng",
     "../../../final-synthesis/data"],
    "../../work_research/v7-external-filters/data/stable_fng")
EG_ETF_CSV = os.path.join(EG_ETF_DIR, "etf_flows_%s.csv")
EG_FNG_CSV = os.path.join(EG_FNG_DIR, "fng_daily.csv")
EG_FNG_MAX_AGE_DAYS = 7     # FNG 폴백(CSV·시드) 최신 관측일이 오늘(KST)보다 이보다 오래되면 미가용(stale)
EG_ETF_MAX_AGE_DAYS = 10    # ETF 폴백 최신 관측일(영업일, 주말·휴장 감안) 기준
EG_FNG_THRESHOLD = 15
# CSV를 읽지 못하고 외부 조회도 실패할 때만 쓰는 최후 fallback (2026-12-19 CSV 마지막 45·12개)
EG_ETF_SEED = {
    "btc": "2026-10-16,-82.4;2026-10-19,526.7;2026-10-20,23.2;2026-10-21,524.8;2026-10-22,-635.6;2026-10-23,-137.9;2026-10-26,110.3;2026-10-27,176;2026-10-28,137.3;2026-10-29,17.2;2026-10-30,-643.2;2026-11-02,-398.6;2026-11-03,-115.6;2026-11-04,74.6;2026-11-05,-430.2;2026-11-06,-411.9;2026-11-09,-201;2026-11-10,-95;2026-11-11,-299.8;2026-11-12,-284.1;2026-11-13,-185.4;2026-11-16,7.9;2026-11-17,-239.9;2026-11-18,-306.5;2026-11-19,-582.3;2026-11-20,-669.2;2026-11-23,-569.7;2026-11-24,-231.4;2026-11-25,-453;2026-11-27,-389;2026-11-30,-423.5;2026-12-01,-314.4;2026-12-02,190.2;2026-12-03,-715.6;2026-12-04,-535.7;2026-12-07,214;2026-12-08,418.2;2026-12-09,177.1;2026-12-10,-40.8;2026-12-11,-197.2;2026-12-14,-293.2;2026-12-15,-250.8;2026-12-16,-281.6;2026-12-17,-89.4;2026-12-18,12.6",
    "eth": "2026-10-16,-69.7;2026-10-19,-103.3;2026-10-20,-26.1;2026-10-21,14.9;2026-10-22,-110.6;2026-10-23,4.4;2026-10-26,-88.6;2026-10-27,-60.2;2026-10-28,-21.4;2026-10-29,-105.5;2026-10-30,-155.7;2026-11-02,-139.7;2026-11-03,-85.3;2026-11-04,53;2026-11-05,-99.9;2026-11-06,-93.3;2026-11-09,-184.6;2026-11-10,-1.3;2026-11-11,-144.8;2026-11-12,-70.5;2026-11-13,2.3;2026-11-16,-8.4;2026-11-17,-29.1;2026-11-18,-39.8;2026-11-19,-131.2;2026-11-20,-97.3;2026-11-23,-84.9;2026-11-24,-64.1;2026-11-25,-68.5;2026-11-27,-69.4;2026-11-30,-130.7;2026-12-01,-0.5;2026-12-02,-8.2;2026-12-03,-155.3;2026-12-04,-70;2026-12-07,-33.6;2026-12-08,-10.3;2026-12-09,6.1;2026-12-10,19.1;2026-12-11,-3;2026-12-14,-46.5;2026-12-15,14;2026-12-16,-12;2026-12-17,49.2;2026-12-18,43",
}
EG_FNG_SEED = "2026-12-08,7,Extreme Fear;2026-12-09,5,Extreme Fear;2026-12-10,5,Extreme Fear;2026-12-11,5,Extreme Fear;2026-12-12,7,Extreme Fear;2026-12-13,7,Extreme Fear;2026-12-14,6,Extreme Fear;2026-12-15,5,Extreme Fear;2026-12-16,6,Extreme Fear;2026-12-17,8,Extreme Fear;2026-12-18,10,Extreme Fear;2026-12-19,12,Extreme Fear"
EG_FNG_KR = {"Extreme Fear": "극단 공포", "Fear": "공포", "Neutral": "중립",
             "Greed": "탐욕", "Extreme Greed": "극단 탐욕"}
EG_MONTHS = {m: i + 1 for i, m in enumerate(
    ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"])}


def _eg_get_text(url, timeout=4):
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36",
        "Accept": "text/html,application/json;q=0.9,*/*;q=0.8",
    })
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", "replace")


def _eg_farside_num(s):
    s = (s or "").strip().replace(",", "").replace("*", "")
    if s in ("", "-", "N/A"):
        return None
    neg = s.startswith("(") and s.endswith(")")
    if neg:
        s = s[1:-1]
    try:
        v = float(s)
    except ValueError:
        return None
    return -v if neg else v


def eg_parse_farside(text):
    """Farside ETF 표(날짜 · 발행사별 · 맨 끝 Total)에서 {날짜: 그날 순유입(백만 달러)}."""
    try:
        m = re.search(r'<table[^>]*class="[^"]*etf[^"]*"[^>]*>.*?</table>', text or "", flags=re.S | re.I)
        if not m:
            return {}
        out = {}
        for tr in re.findall(r"<tr[^>]*>.*?</tr>", m.group(0), flags=re.S | re.I):
            cells = re.findall(r"<t[dh][^>]*>.*?</t[dh]>", tr, flags=re.S | re.I)
            if len(cells) < 2:
                continue
            first = html.unescape(" ".join(re.sub(r"<[^>]+>", " ", cells[0]).split()))
            mm = re.match(r"^(\d{1,2})\s+([A-Za-z]{3})\s+(\d{4})$", first)
            if not mm:
                continue
            mon = EG_MONTHS.get(mm.group(2)[:1].upper() + mm.group(2)[1:].lower())
            if not mon:
                continue
            try:
                iso = date(int(mm.group(3)), mon, int(mm.group(1))).isoformat()
            except ValueError:
                continue
            last = html.unescape(" ".join(re.sub(r"<[^>]+>", " ", cells[-1]).split()))
            v = _eg_farside_num(last)
            if v is not None:
                out[iso] = v
        return out
    except Exception:
        return {}


def _eg_etf_csv(name):
    out = {}
    try:
        with open(EG_ETF_CSV % name, "r", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                d = (row.get("date") or "").strip()
                v = (row.get("total_net_flow_musd") or "").strip()
                if not d or not v:
                    continue
                try:
                    out[d] = float(v)
                except ValueError:
                    continue
    except Exception:
        return {}
    return out


def _eg_etf_seed(name):
    out = {}
    for part in (EG_ETF_SEED.get(name) or "").split(";"):
        if "," in part:
            d, v = part.split(",", 1)
            try:
                out[d.strip()] = float(v)
            except ValueError:
                continue
    return out


def _eg_fng_live(text):
    try:
        payload = json.loads(text or "")
        rows = []
        for r in (payload.get("data") or []):
            try:
                d = datetime.fromtimestamp(int(r["timestamp"]), timezone.utc).date().isoformat()
                rows.append({"date": d, "value": int(float(r["value"])),
                             "classification": r.get("value_classification") or ""})
            except Exception:
                continue
        if not rows:
            return None
        rows.sort(key=lambda x: x["date"])
        return rows[-1]
    except Exception:
        return None


def _eg_fng_csv():
    last = None
    try:
        with open(EG_FNG_CSV, "r", encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                d = (row.get("date") or "").strip()
                if not d:
                    continue
                try:
                    last = {"date": d, "value": int(float(row.get("value"))),
                            "classification": (row.get("classification") or "").strip()}
                except (TypeError, ValueError):
                    continue
    except Exception:
        return None
    return last


def _eg_fng_seed():
    last = None
    for part in EG_FNG_SEED.split(";"):
        bits = part.split(",")
        if len(bits) >= 2:
            try:
                last = {"date": bits[0].strip(), "value": int(bits[1]),
                        "classification": bits[2].strip() if len(bits) > 2 else ""}
            except ValueError:
                continue
    return last


EG_FZ_ETF_N = 25          # FZ2027-1 게이트①: ETH 현물 ETF 25일 누적 순유입
EG_FZ_ETF_LAG = 2          # 관측일 u <= 봉 b - 2일 (달력일)
EG_FZ_FNG_LAG = 1          # FNG: 관측일 u <= 봉 b - 1일


def _iso_minus_days(day, n):
    try:
        d = datetime.strptime(str(day)[:10], "%Y-%m-%d").date()
    except Exception:
        return None
    return (d - timedelta(days=n)).isoformat()


def _eg_age_days(day_iso, ref_day=None):
    """관측일(YYYY-MM-DD)에서 기준일(기본 오늘 KST)까지 지난 달력일 수. 파싱 불가 → None."""
    try:
        d = datetime.strptime(str(day_iso)[:10], "%Y-%m-%d").date()
    except Exception:
        return None
    try:
        ref = (datetime.strptime(str(ref_day)[:10], "%Y-%m-%d").date() if ref_day
               else datetime.strptime(_kst_today(), "%Y-%m-%d").date())
    except Exception:
        return None
    return (ref - d).days


def _eg_fng_rows_from_text(text):
    """Alternative.me 응답(최근 5일 등)의 모든 행 → {date: value}."""
    out = {}
    try:
        payload = json.loads(text or "")
        for r in (payload.get("data") or []):
            try:
                d = datetime.fromtimestamp(int(r["timestamp"]), timezone.utc).date().isoformat()
                out[d] = float(r["value"])
            except Exception:
                continue
    except Exception:
        return {}
    return out


def _eg_fng_series_full(live_text=None):
    """FNG 전체 시계열 {date: value}: CSV → 임베드 시드 → 라이브 API(최근 5일) 순으로 덮어쓴다."""
    out = {}
    try:
        with open(EG_FNG_CSV, "r", encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                d = (row.get("date") or "").strip()
                if not d:
                    continue
                try:
                    out[d] = float(row.get("value"))
                except (TypeError, ValueError):
                    continue
    except Exception:
        pass
    for part in EG_FNG_SEED.split(";"):
        bits = part.split(",")
        if len(bits) >= 2:
            try:
                out[bits[0].strip()] = float(bits[1])
            except ValueError:
                continue
    for d, v in (_eg_fng_rows_from_text(live_text) or {}).items():
        out[d] = v
    return out


def _eg_etf_series_side(name, live_text):
    """한쪽(BTC/ETH) ETF 순유입 시계열 — CSV(30개 이상) → 내장 시드, 라이브(Farside)가 있으면 덮어쓴다.

    라이브가 없고 최신 관측일이 오늘(KST)보다 EG_ETF_MAX_AGE_DAYS일보다 오래된 CSV·시드는
    현재 값처럼 쓰지 않는다 — 빈 시계열(미가용)로 돌려주고 meta['stale']=True로 표시한다.
    """
    csv_s = _eg_etf_csv(name)
    if len(csv_s) >= 30:
        s, base = dict(csv_s), "workspace_csv"
    else:
        s, base = _eg_etf_seed(name), "embedded_seed"
    got = eg_parse_farside(live_text or "")
    if got:
        s.update(got)
    side_live = bool(got)
    last = max(s) if s else None
    age = _eg_age_days(last) if last else None
    stale = bool((not side_live) and (not last or age is None or age > EG_ETF_MAX_AGE_DAYS))
    meta = {"base": base, "live": side_live, "stale": stale, "latest_date": last, "age_days": age,
            "source": (("farside_live+" + base) if got else base) + ("_stale" if stale else "")}
    return ({} if stale else s), meta


def _fz_gate_for_bar(bar, etf_series, fng_series):
    """FZ2027-1 게이트 상태(신호봉 bar 종가 확정 시점).

    ① ETH 현물 ETF: 관측일 u <= bar-2 인 마지막 25개 순유입 합 > 0 (관측 25개 미만 → 미가용=통과)
    ② FNG: 관측일 u <= bar-1 인 마지막 값 > 15 (미가용 → 통과)
    폴백 시드·CSV처럼 기준일보다 EG_ETF_MAX_AGE_DAYS / EG_FNG_MAX_AGE_DAYS일보다 오래된
    관측치밖에 없으면 '현재 값'처럼 쓰지 않고 미가용(stale=True, pass=True)으로 둔다.
    """
    out = {"bar": bar}
    cut = _iso_minus_days(bar, EG_FZ_ETF_LAG)
    days = sorted(d for d in etf_series if cut and d <= cut)
    age_e = _eg_age_days(days[-1], cut) if days else None
    etf_stale = bool(days and (age_e is None or age_e > EG_ETF_MAX_AGE_DAYS))
    if len(days) >= EG_FZ_ETF_N and not etf_stale:
        tail = days[-EG_FZ_ETF_N:]
        flow = sum(etf_series[d] for d in tail)
        out["etf"] = {"available": True, "pass": bool(flow > 0), "flow_25d_musd": round(flow, 1),
                      "from": tail[0], "to": tail[-1], "cutoff": cut}
    else:
        out["etf"] = {"available": False, "pass": True, "flow_25d_musd": None,
                      "from": None, "to": None, "cutoff": cut,
                      "stale": etf_stale, "latest_date": days[-1] if days else None}
    cut2 = _iso_minus_days(bar, EG_FZ_FNG_LAG)
    days2 = sorted(d for d in fng_series if cut2 and d <= cut2)
    age_f = _eg_age_days(days2[-1], cut2) if days2 else None
    fng_stale = bool(days2 and (age_f is None or age_f > EG_FNG_MAX_AGE_DAYS))
    if days2 and not fng_stale:
        d = days2[-1]
        v = fng_series[d]
        out["fng"] = {"available": True, "pass": bool(v > EG_FNG_THRESHOLD),
                      "value": int(v) if float(v).is_integer() else v, "date": d, "cutoff": cut2}
    else:
        out["fng"] = {"available": False, "pass": True, "value": None, "date": None, "cutoff": cut2,
                      "stale": fng_stale, "latest_date": days2[-1] if days2 else None}
    return out


def _eg_live_texts():
    """Farside BTC·ETH 최근 표와 Alternative.me FNG를 동시에 읽는다(실패는 None)."""
    jobs = (("etf_btc", EG_FARSIDE_URL["btc"]), ("etf_eth", EG_FARSIDE_URL["eth"]), ("fng", EG_FNG_URL))

    def one(job):
        key, url = job
        try:
            return key, _eg_get_text(url, timeout=4)
        except Exception:
            return key, None

    out = {}
    try:
        with ThreadPoolExecutor(max_workers=3) as ex:
            for key, text in ex.map(one, jobs):
                out[key] = text
    except Exception:
        pass
    return out


def _eg_sum_last(series, n):
    days = sorted(series)
    if len(days) < n:
        return None
    tail = days[-n:]
    return round(sum(series[d] for d in tail), 1), tail[0], tail[-1]


def _eg_flow_status(v):
    if v is None:
        return None
    return "유입(+)" if v > 0 else "유출(-)"


# ETF 25일 누적 '추세' — 최근 5거래일 전 시점의 25일 누적과 비교한다.
#   flow_25d_prev5_musd = 5거래일 전에 끝나는 25거래일 누적
#   trend_5d_diff_musd  = flow_25d_musd - flow_25d_prev5_musd (플러스=유출 감소/유입 증가 방향)
EG_ETF_TREND_N = 5
EG_ETF_TREND_THR = {"btc": 50.0, "eth": 10.0, "combined": 50.0}   # 보합으로 보는 변화폭 기준(백만 달러)


def _eg_flow_trend(flow25, diff):
    """25일 누적 부호 + 5거래일 새 변화량 → (라벨, 톤).
    톤: good = 유출 감소·유입 확대(개선) / bad = 유출 확대·유입 둔화(악화) / flat = 보합."""
    if flow25 is None or diff is None:
        return None, None
    if flow25 < 0:
        if diff > 0:
            return "유출 감소 ↘", "good"
        if diff < 0:
            return "유출 확대 ↗", "bad"
        return "보합 →", "flat"
    if diff > 0:
        return "유입 확대 ↗", "good"
    if diff < 0:
        return "유입 둔화 ↘", "bad"
    return "보합 →", "flat"


def _eg_etf_side(series, trend_thr=50.0):
    days = sorted(series)
    rec = {"latest_date": days[-1] if days else None,
           "latest_flow_musd": round(series[days[-1]], 1) if days else None,
           "to": days[-1] if days else None}
    for n in (25, 30):
        w = _eg_sum_last(series, n)
        rec["flow_%dd_musd" % n] = w[0] if w else None
        rec["from_%dd" % n] = w[1] if w else None
        rec["status_%dd" % n] = _eg_flow_status(w[0]) if w else None
    # 5거래일 전 시점의 25일 누적(거래일 기준)과 그 변화 — 유출이 줄고 있는지 늘고 있는지
    f25 = rec.get("flow_25d_musd")
    prev5 = None
    if len(days) >= 25 + EG_ETF_TREND_N:
        win_p = days[-(25 + EG_ETF_TREND_N):-EG_ETF_TREND_N]
        prev5 = round(sum(series[d] for d in win_p), 1)
        rec["from_25d_prev5"] = win_p[0]
        rec["to_25d_prev5"] = win_p[-1]
    rec["flow_25d_prev5_musd"] = prev5
    if f25 is not None and prev5 is not None:
        diff = round(f25 - prev5, 1)
        rec["trend_5d_diff_musd"] = diff
        rec["trend_5d_diff_pct"] = round(diff / abs(prev5) * 100.0, 1) if prev5 else None
        if abs(diff) <= trend_thr:
            rec["trend_label"], rec["trend_tone"] = "보합 →", "flat"
        else:
            rec["trend_label"], rec["trend_tone"] = _eg_flow_trend(f25, diff)
    else:
        rec["trend_5d_diff_musd"] = None
        rec["trend_5d_diff_pct"] = None
        rec["trend_label"], rec["trend_tone"] = None, None
    return rec


EG_SCHEMA = 4   # 4 = fz_gate.history(봉별 게이트 이력, FZ2027-1 보유 상태머신용) · 3 = stale 가드 + 펀딩비 배지 '최신 1회 기준' 명시


def eg_build(live_texts=None, fz_bar=None):
    """참고용 외부 게이트 2종을 계산한다. live_texts가 없으면 네트워크 없이 CSV/시드만."""
    out = {"note": EG_NOTE, "schema": EG_SCHEMA}
    live_texts = live_texts or {}
    stale_detail = {}
    # ── 1) 미국 현물 ETF 순유입 ──
    try:
        series, src, live = {}, {}, {}
        for name in ("btc", "eth"):
            s, emeta = _eg_etf_series_side(name, live_texts.get("etf_" + name) or "")
            series[name] = s
            src[name] = emeta["source"]
            live[name] = bool(emeta["live"]) and not emeta["stale"]
            if emeta["stale"]:
                stale_detail[name] = {"base": emeta["base"], "latest_date": emeta["latest_date"],
                                      "age_days": emeta["age_days"], "max_age_days": EG_ETF_MAX_AGE_DAYS}
        btc_rec = _eg_etf_side(series["btc"], EG_ETF_TREND_THR["btc"])
        eth_rec = _eg_etf_side(series["eth"], EG_ETF_TREND_THR["eth"])
        both = sorted(set(series["btc"]) & set(series["eth"]))
        comb = {d: series["btc"][d] + series["eth"][d] for d in both}
        comb_rec = _eg_etf_side(comb, EG_ETF_TREND_THR["combined"])
        latest = [x for x in (eth_rec["latest_date"], btc_rec["latest_date"]) if x]
        out["etf"] = {
            "ok": bool(series["eth"] and series["btc"]),
            "live": bool(live["eth"] or live["btc"]),
            "stale": bool(stale_detail),
            "stale_detail": stale_detail or None,
            "source": src["eth"],
            "latest_date": max(latest) if latest else None,
            "eth": eth_rec, "btc": btc_rec, "combined": comb_rec,
        }
    except Exception as exc:
        out["etf"] = {"ok": False, "error": type(exc).__name__}
    eth_series = None
    try:
        eth_series = dict(series["eth"])
    except Exception:
        eth_series = None
    # ── 2) 공포·탐욕 지수 (FNG) ──
    try:
        fng, fsrc, flive = _eg_fng_live(live_texts.get("fng") or ""), "alternative.me", False
        if fng:
            flive = True
        if not fng:
            fng = _eg_fng_csv()
            if fng:
                fsrc = "csv_fallback"
        if not fng:
            fng = _eg_fng_seed()
            if fng:
                fsrc = "embedded_seed"
        if fng:
            v = int(fng["value"])
            age = _eg_age_days(fng.get("date"))
            # 라이브가 아닌 폴백(CSV·내장 시드)이 오래되면 현재 값처럼 내보내지 않는다(미가용)
            stale = bool((not flive) and (age is None or age > EG_FNG_MAX_AGE_DAYS))
            if stale:
                out["fng"] = {
                    "ok": False, "live": False, "stale": True, "source": fsrc + "_stale",
                    "value": v, "date": fng["date"], "age_days": age,
                    "max_age_days": EG_FNG_MAX_AGE_DAYS,
                    "threshold": EG_FNG_THRESHOLD, "pass": True,
                    "status": "오래된 데이터(미가용 · %s일 전)" % age,
                }
            else:
                passed = v > EG_FNG_THRESHOLD
                out["fng"] = {
                    "ok": True, "live": flive, "stale": False, "source": fsrc,
                    "value": v, "classification": fng.get("classification") or "",
                    "classification_kr": EG_FNG_KR.get(fng.get("classification") or "", fng.get("classification") or ""),
                    "date": fng["date"], "age_days": age, "threshold": EG_FNG_THRESHOLD,
                    "pass": passed, "status": "통과(>15)" if passed else "극단공포(≤15)",
                }
        else:
            out["fng"] = {"ok": False, "source": "unavailable"}
    except Exception as exc:
        out["fng"] = {"ok": False, "error": type(exc).__name__}
    # ── 3) FZ2027-1 게이트 상태 (신호봉 = ETH의 마지막 마감 일봉 라벨 — ETH 17시 KST 마감) ──
    try:
        fng_series = _eg_fng_series_full(live_texts.get("fng"))
        bar = fz_bar or top10_expected_closed_day(TOP10_CLOSE_HOUR.get("ETH", 0))
        if eth_series is None:
            eth_series, _em = _eg_etf_series_side("eth", live_texts.get("etf_eth") or "")
        g0 = _fz_gate_for_bar(bar, eth_series, fng_series)
        g1 = _fz_gate_for_bar(_iso_minus_days(bar, 1), eth_series, fng_series)
        g2 = _fz_gate_for_bar(_iso_minus_days(bar, 2), eth_series, fng_series)
        for g in (g0, g1, g2):
            if (stale_detail or {}).get("eth"):
                g["etf"] = dict(g["etf"], stale=True, latest_date=stale_detail["eth"].get("latest_date"))
        g0["prev"] = g1
        g0["prev2"] = g2
        g0["ok"] = True
        g0["source"] = {"etf": out.get("etf", {}).get("source"), "fng": out.get("fng", {}).get("source")}
        # FZ2027-1 보유 상태머신용 봉별 게이트 이력(과거 → 현재, MODEL_HIST_BARS봉).
        #   각 봉 d는 _fz_gate_for_bar(d) 그대로 — 관측일 u ≤ d-lag만 쓰므로 미래참조가 없다.
        #   미가용·오래된 관측치는 동결 스펙대로 pass=True. 종목별 V7 신호 이력(signal_hist)과
        #   끝(현재 봉)을 맞춰 읽는다(마감 시각이 달라 라벨이 하루 어긋나는 종목도 같은 '최근 봉' 기준).
        lo = _iso_minus_days(bar, MODEL_HIST_BARS - 1 + 40)   # 첫 봉의 ETF 25거래일 창까지 확보
        etf_hist_series = {d: v for d, v in (eth_series or {}).items() if lo and d >= lo}
        fng_hist_series = {d: v for d, v in fng_series.items() if lo and d >= lo}
        hist_rows = []
        for k in range(MODEL_HIST_BARS - 1, 0, -1):
            d = _iso_minus_days(bar, k)
            gk = _fz_gate_for_bar(d, etf_hist_series, fng_hist_series)
            if (stale_detail or {}).get("eth"):
                gk["etf"] = dict(gk["etf"], stale=True)
            hist_rows.append({"bar": d, "etf": bool(gk["etf"]["pass"]), "fng": bool(gk["fng"]["pass"])})
        hist_rows.append({"bar": bar, "etf": bool(g0["etf"]["pass"]), "fng": bool(g0["fng"]["pass"])})
        g0["history"] = hist_rows
        out["fz_gate"] = g0
    except Exception as exc:
        out["fz_gate"] = {"ok": False, "error": type(exc).__name__}
    return out


def _eg_block_age_ok(key, block):
    """직전 캐시 블록(etf/fng)을 폴백으로 쓸 수 있는지 — ok이고 최신 관측일이 stale 기준 안인지.

    오래된 시드·CSV로 만들었던 옛 external_gates_cache.json을 현재 값처럼 다시 내보내지 않기 위한 검사.
    """
    if not isinstance(block, dict) or not block.get("ok"):
        return False
    if key == "etf":
        age = _eg_age_days(block.get("latest_date"))
        return age is not None and age <= EG_ETF_MAX_AGE_DAYS
    age = _eg_age_days(block.get("date"))
    return age is not None and age <= EG_FNG_MAX_AGE_DAYS


def external_gates_payload():
    """1시간 디스크 캐시. 어떤 경우에도 예외를 밖으로 내지 않는다(대시보드는 항상 뜬다)."""
    cached = _eg_cache_read()
    fz_bar = top10_expected_closed_day(TOP10_CLOSE_HOUR.get("ETH", 0))
    try:
        cdata = (cached or {}).get("data") or {}
        # fz_gate(모델 레이어용 FZ2027-1 게이트)가 없거나, 기준봉이 ETH 마감 봉과 어긋난 예전 캐시는
        # 한 번 새로 계산한다
        if (cached and time.time() - float(cached.get("ts") or 0) < EG_TTL_SEC
                and cdata.get("schema") == EG_SCHEMA
                and isinstance(cdata.get("fz_gate"), dict)
                and (cdata.get("fz_gate") or {}).get("bar") == fz_bar):
            return cached["data"]
    except Exception:
        pass
    prev = (cached or {}).get("data") or {}
    try:
        fresh = eg_build(_eg_live_texts(), fz_bar=fz_bar)
    except Exception:
        fresh = {"note": EG_NOTE, "schema": EG_SCHEMA, "etf": {"ok": False}, "fng": {"ok": False}}
    # 라이브 조회가 실패했을 때만 직전 캐시를 쓰되, 그 캐시의 최신 관측일이 기준 안(ETF 10일·FNG 7일)일 때만 쓴다.
    # 오래된 시드·CSV로 만든 옛 캐시는 현재 값처럼 내보내지 않는다(stale 가드).
    for key in ("etf", "fng"):
        if not (fresh.get(key) or {}).get("ok") and _eg_block_age_ok(key, prev.get(key)):
            fresh[key] = dict(prev[key], stale=True)
    if any((fresh.get(k) or {}).get("ok") for k in ("etf", "fng")):
        _eg_cache_write(fresh)
    return fresh


def _eg_cache_read():
    c = _read_json(EG_CACHE, {})
    if isinstance(c, dict) and isinstance(c.get("data"), dict):
        return c
    return None


def _eg_cache_write(data):
    _write_json(EG_CACHE, {"ts": time.time(), "data": data})


# ============================================ 모델 레이어 (V7 / FZ2027-1 / V8-D)
# 기존 V7(메인 운영)은 손대지 않고, 그 옆에 FZ2027-1(2027 전진검증 후보)과
# V8-D(2026-12-20 독립 재현 검증 통과 · 연구 후보)를 나란히 보여준다.
# 두 후보는 어디까지나 '검증 중인 연구 후보 · 자동 실거래 미적용'이다.
V7_SLOT_PCT = 10.0           # V7/FZ2027-1: 종목당 10% 고정 슬롯 (비중 재분배 없음)
V8D_WINDOW = 20               # 하방 RMS 계산에 쓰는 최근 로그수익률 수
V8D_ANN_DAYS = 365.0          # 연율화 √365
V8D_VOL_FLOOR = 0.15          # 연율 하방변동성 최소값
V8D_GATE_FACTOR = 0.5         # BTC 종가 < SMA200 이면 전체 목표 50% 감액
V8D_BTC_SMA_LEN = 200         # BTC 200일 단순이동평균
V8D_FORWARD_START = "2026-12-20"   # 전진검증 원장 시작일 (KST)
V8D_LEDGER = os.path.join(DATA_DIR, "v8d_ledger.json")
V8D_LEDGER_SCHEMA = 1
# 원장 버전 경계 — 2026-12-25 종목별 마감 시각 결정(사용자 결정 · 검증된 엣지 아님) 전후를 나눈다.
#   v1: as_of < 2026-12-25 (단일 00:00 KST 마감 era) / v2: as_of >= 2026-12-25 (종목별 마감 시각 era)
V8D_LEDGER_BOUNDARY = "2026-12-25"
V8D_LEDGER_VERSION = 2
V8D_CLOSE_HOUR_MODE = "per_symbol_kst"
V8D_LEDGER_SHOW = 24
V8D_MODEL_IDS = ("v7", "fz2027", "v8d")
V8D_MODEL_META = {
    "v7": {"name": "V7", "status": "main", "status_label": "메인 운영 · 그대로 유지",
           "badge": "운영",
           "rule": "V7: Close > SMA20 AND Wilder RSI14 > 50 → 보유, 아니면 현금 · 종목당 10% 고정 슬롯"},
    "fz2027": {"name": "FZ2027-1", "status": "research_candidate",
               "status_label": "검증 중인 연구 후보 · 자동 실거래 미적용",
               "badge": "전진검증 후보",
               "rule": "FZ2027-1: V7 유지 + 미국 현물 ETH ETF 25일 누적 순유입 > 0 (lag 2일, 보유 중 ≤0이면 청산) + FNG > 15 (lag 1일, 신규 진입만)"},
    "v8d": {"name": "V8-D", "status": "research_candidate",
            "status_label": "검증 중인 연구 후보 · 자동 실거래 미적용",
            "badge": "연구 후보",
            "rule": "V8-D: V7 신호 × 최근 20일 로그수익률 하방 RMS 변동성 역수(연율 √365, 최소 0.15) → 10종목 전체 정규화 → 무신호 현금 유지 · BTC 종가 < SMA200 이면 전체 50% 감액 · 일간 리밸런싱"},
}
# 동일 기간·비용·체결·리밸런싱으로 맞춘 모델 비교표 (research/v8d-independent/v8d_repro.py 산출)
V8D_COMPARISON = json.loads(r'''{"generated_at": "2026-12-20T09:54:19", "period": ["2022-10-01", "2026-12-18"], "cost": "편도 9bp (수수료 4bp + 슬리피지 5bp)", "execution": "신호봉 종가 확정 → 다음 봉 시가 체결", "rebalancing": "일간 목표 비중 리밸런싱 (매도 먼저 · 현금 한도 매수 · 비중 재분배 없음)", "valuation": "일봉 종가 평가", "rows": [{"id": "v7", "name": "V7 (동일가중 10% 슬롯)", "total_return_pct": 395.36, "cagr_pct": 46.193, "mdd_pct": -32.951, "sharpe": 1.4236, "calmar": 1.402, "y2526_cum_pct": -5.68, "y2526_mdd_pct": -32.951, "cagr_50bp": 25.749, "cagr_25bp": 37.851, "annual": {"2023": 133.012, "2024": 137.21, "2025": -2.562, "2026": -3.201}}, {"id": "fz2027", "name": "FZ2027-1 (같은 프레임 + 동결 게이트)", "total_return_pct": 571.23, "cagr_pct": 57.123, "mdd_pct": -21.121, "sharpe": 1.717, "calmar": 2.705, "y2526_cum_pct": 25.32, "y2526_mdd_pct": -17.474, "cagr_50bp": 39.081, "cagr_25bp": 49.823, "annual": {"2023": 133.012, "2024": 141.917, "2025": 7.979, "2026": 16.058}}, {"id": "v8d", "name": "V8-D", "total_return_pct": 393.82, "cagr_pct": 46.084, "mdd_pct": -24.806, "sharpe": 1.6032, "calmar": 1.858, "y2526_cum_pct": 1.4, "y2526_mdd_pct": -21.964, "cagr_50bp": 26.578, "cagr_25bp": 38.141, "annual": {"2023": 108.608, "2024": 136.254, "2025": 1.949, "2026": -0.538}}], "reference": {"book_a_note": "동결 규격(FZ2027-1)·운영 규격(V7)의 원 포트폴리오는 Book A(10% 고정 슬롯·보유 중 리밸런싱 없음). 아래 book_a 값은 2024-09-01~2026-12-18 공통 구간의 원 규격 수치다.", "book_a": {"common_2024-09-01": {"v7": {"got": [90.52, 32.437, -33.969, 1.0223], "expected": [90.52, 32.44, -33.97, 1.022]}, "fz": {"got": [160.23, 51.718, -22.517, 1.5047], "expected": [160.23, 51.72, -22.52, 1.505]}}, "oos_2025-01-01": {"v7": {"got": [-7.6, -3.953, -33.969, -0.033], "expected": [-7.6, -3.95, -33.97, -0.033]}, "fz": {"got": [23.72, 11.468, -18.195, 0.5815], "expected": [23.72, 11.47, -18.19, 0.581]}}}}}''')

V7_ACTION_KR = {
    "ENTER_LONG": ("BUY", "매수"), "EXIT_TO_CASH": ("SELL", "매도"),
    "HOLD_LONG": ("HOLD", "보유 유지"), "STAY_CASH": ("WATCH", "관망"),
    "INIT_LONG": ("BUY", "매수"), "INIT_CASH": ("WATCH", "관망"),
}


def _kst_now_iso():
    return (datetime.now(timezone.utc) + timedelta(hours=9)).strftime("%Y-%m-%dT%H:%M:%S+09:00")


def v8d_downvol(closes):
    """최근 20개 로그수익률의 하방 RMS × √365 (연율), 최소 0.15.

    하방 RMS = sqrt(mean(min(r, 0)^2)) — 양의 수익률은 0으로 두고 20개 전체 평균.
    """
    if not closes or len(closes) < V8D_WINDOW + 1:
        return None
    n = V8D_WINDOW
    s = 0.0
    for k in range(n):
        a = closes[len(closes) - 1 - k]
        b = closes[len(closes) - 2 - k]
        if not (a > 0 and b > 0):
            return None
        r = math.log(a / b)
        if r < 0:
            s += r * r
    return max(V8D_VOL_FLOOR, math.sqrt(s / n) * math.sqrt(V8D_ANN_DAYS))


def btc200_state(coins):
    """BTC 종가 vs SMA200. V8-D의 50% 감액 게이트 판정에 쓴다."""
    c = coins.get("BTC") or {}
    hist = [float(x) for x in (c.get("closes_hist") or []) if x is not None]
    out = {"applies": True, "sma_len": V8D_BTC_SMA_LEN, "btc_close": None, "sma200": None,
           "below": None, "cut": None, "factor": 1.0, "gap_pct": None,
           "as_of": c.get("close_date") or c.get("as_of")}
    if len(hist) >= V8D_BTC_SMA_LEN:
        sma200 = sum(hist[-V8D_BTC_SMA_LEN:]) / V8D_BTC_SMA_LEN
        close = hist[-1]
        below = close < sma200 - 1e-9 * max(1.0, sma200)   # 동률이면 '<' 아님
        out.update({"btc_close": round(close, 4), "sma200": round(sma200, 4),
                    "below": bool(below), "cut": bool(below),
                    "factor": V8D_GATE_FACTOR if below else 1.0,
                    "gap_pct": round((close / sma200 - 1.0) * 100.0, 2)})
    return out


def model_states(coins, eg):
    """V7 / FZ2027-1 / V8-D의 현재 신호·권장 비중·게이트 상태를 만든다."""
    errors = []
    dates = sorted({(coins.get(s) or {}).get("close_date") or (coins.get(s) or {}).get("as_of")
                    for s, _l in TOP10_ASSETS} - {None})
    as_of = dates[-1] if dates else None
    per_coin_close = all((coins.get(s) or {}).get("close_hour_kst") is not None for s, _l in TOP10_ASSETS)
    if len(dates) > 1 and not per_coin_close:
        # 종목별 마감 시각이 다르면 기준일이 다른 게 정상 — 예전 일괄 00시 마감 때만 불일치로 본다
        errors.append("종목별 기준일 불일치: " + ", ".join(dates))
    missing = [s for s, _l in TOP10_ASSETS if (coins.get(s) or {}).get("signal") not in ("LONG", "CASH")]
    if missing:
        errors.append("신호 없는 종목: " + ", ".join(missing))

    btc200 = btc200_state(coins)

    # ── V8-D 역변동성 원비중(10종목 전체 합으로 정규화 — 신호 마스킹 전) ──
    vols, inv = {}, {}
    for sym, _label in TOP10_ASSETS:
        dv = v8d_downvol((coins.get(sym) or {}).get("closes_hist") or [])
        vols[sym] = dv
        inv[sym] = (1.0 / dv) if dv else 0.0
    tot_inv = sum(inv.values())
    base_w = {sym: (inv[sym] / tot_inv if tot_inv > 0 else 0.0) for sym, _l in TOP10_ASSETS}
    if tot_inv <= 0:
        errors.append("V8-D 변동성 계산 불가 (종가 이력 부족)")

    # ── FZ2027-1 게이트 상태 (신호봉 기준, 게이트 데이터 없으면 미가용=통과) ──
    fz = (eg or {}).get("fz_gate") or {}
    fz_ok = bool(fz.get("ok")) and isinstance(fz.get("etf"), dict) and isinstance(fz.get("fng"), dict)
    eth_bar = (coins.get("ETH") or {}).get("close_date") or as_of
    if fz_ok and fz.get("bar") != eth_bar:
        errors.append("FZ 게이트 기준봉(%s)과 ETH 종가 기준일(%s) 불일치" % (fz.get("bar"), eth_bar))
    def _gate_pair(node):
        """게이트 노드 1봉 → (etf 통과, fng 통과). 없거나 비면 미가용=통과."""
        if not isinstance(node, dict) or not node:
            return (True, True)
        return (bool((node.get("etf") or {}).get("pass", True)),
                bool((node.get("fng") or {}).get("pass", True)))
    cur_etf = bool(((fz.get("etf") or {}) if fz_ok else {}).get("pass", True))
    cur_fng = bool(((fz.get("fng") or {}) if fz_ok else {}).get("pass", True))
    # 봉별 게이트 이력(과거 → 현재). eg_build의 fz_gate["history"]가 정본이고,
    # 구형 캐시·합성 게이트처럼 이력이 없으면 cur/prev/prev2 3봉으로 폴백한다.
    gate_hist = []
    if fz_ok and isinstance(fz.get("history"), list):
        for row in fz.get("history"):
            if isinstance(row, dict) and "etf" in row and "fng" in row:
                gate_hist.append((bool(row.get("etf")), bool(row.get("fng"))))
    if fz_ok and not gate_hist:
        gate_hist = [_gate_pair(fz.get("prev2")), _gate_pair(fz.get("prev")), (cur_etf, cur_fng)]
    if gate_hist:
        gate_hist[-1] = (cur_etf, cur_fng)      # 현재 봉 게이트는 표시 게이트와 같은 값으로 고정

    v7_assets, fz_assets, v8d_assets = [], [], []
    for sym, label in TOP10_ASSETS:
        c = coins.get(sym) or {}
        sig = c.get("signal")
        long_now = sig == "LONG"
        prev_sig = c.get("prev_signal")
        base = {
            "symbol": sym, "label": label, "signal": sig, "prev_signal": prev_sig,
            "close_krw": c.get("close_krw"), "close_date": c.get("close_date") or c.get("as_of"),
            "close_hour_kst": c.get("close_hour_kst"),
            "gap_pct": c.get("gap_pct"), "rsi14": c.get("rsi14"),
        }
        # V7
        code, kr = V7_ACTION_KR.get(c.get("action") or "", ("WATCH", "관망"))
        w_v7 = V7_SLOT_PCT if long_now else 0.0
        v7_assets.append(dict(base, action=code, action_label=kr, weight_pct=round(w_v7, 2)))

        # FZ2027-1 동결 규격(FREEZE_2027 §2-5): entry_ok = etf25 & fng, hold_ok = etf25.
        #   직전 1~2봉만 보던 lookback 대신, 이용 가능한 신호 이력(signal_hist, 없으면 recent_30d)의
        #   과거 봉부터 현재 봉까지 시간순 전진 상태머신으로 보유 여부를 판정한다:
        #       if 봉 V7 LONG and ETF 통과:  held = held or FNG 통과   (이미 보유면 FNG≤15여도 계속 보유)
        #       else (V7 CASH 또는 ETF≤0):   held = False               (청산)
        #   → 보유 중 FNG≤15가 며칠 이어져도 HOLD(가짜 매도 없음), 진입한 적 없이 LONG·ETF·FNG≤15만
        #     이어지는 봉도 WATCH(유령 HOLD 없음). 각 봉 게이트는 그 봉 기준(_fz_gate_for_bar, 미가용=통과).
        #   이력이 1봉뿐인 종목은 held=False에서 시작하므로 보유를 지어내지 않는다.
        sig_hist = c.get("signal_hist") or c.get("recent_30d") or []
        bars_long = [row.get("signal") == "LONG" for row in sig_hist
                     if isinstance(row, dict) and row.get("signal") in ("LONG", "CASH")]
        if not bars_long or bars_long[-1] != long_now:
            bars_long.append(long_now)          # 현재 봉 신호는 항상 마지막 봉
        n_bars = len(bars_long)
        gseq = list(gate_hist[-n_bars:]) if gate_hist else []
        if len(gseq) < n_bars:                  # 게이트 이력이 더 짧으면(구형 폴백·데이터 없음) 앞은 미가용=통과
            gseq = [(True, True)] * (n_bars - len(gseq)) + gseq
        held_before = False
        for is_long, (g_etf, g_fng) in zip(bars_long[:-1], gseq[:-1]):
            if is_long and g_etf:
                held_before = bool(held_before or g_fng)
            else:
                held_before = False
        g_etf, g_fng = gseq[-1]
        if long_now and g_etf:
            held_now = bool(held_before or g_fng)
        else:
            held_now = False
        allowed_now = held_now
        if allowed_now and not held_before:
            fz_code, fz_kr = "BUY", "매수"
        elif (not allowed_now) and held_before:
            fz_code, fz_kr = "SELL", "매도"
        elif allowed_now:
            fz_code, fz_kr = "HOLD", "보유 유지"
        else:
            fz_code, fz_kr = "WATCH", "관망"
        w_fz = V7_SLOT_PCT if allowed_now else 0.0
        fz_assets.append(dict(base, action=fz_code, action_label=fz_kr, weight_pct=round(w_fz, 2),
                              v7_signal=sig, gate_etf=cur_etf, gate_fng=cur_fng))

        # V8-D: V7 신호에 역변동성 비중, BTC 게이트면 50% 감액
        w8 = base_w.get(sym, 0.0) if long_now else 0.0
        if btc200.get("below"):
            w8 = w8 * V8D_GATE_FACTOR
        v8d_assets.append(dict(base, action=code, action_label=kr,
                               weight_pct=round(w8 * 100.0, 2),
                               base_weight_pct=round(base_w.get(sym, 0.0) * 100.0, 2),
                               downvol_pct=(round(vols[sym] * 100.0, 2) if vols.get(sym) else None)))

    def _wrap(mid, assets, extra=None):
        inv_pct = round(sum(a["weight_pct"] for a in assets), 2)
        m = dict(V8D_MODEL_META[mid])
        m.update({"id": mid, "assets": assets,
                  "total_invested_pct": inv_pct, "cash_pct": round(100.0 - inv_pct, 2),
                  "as_of": as_of})
        if extra:
            m.update(extra)
        return m

    v7 = _wrap("v7", v7_assets, {
        "btc200": dict(btc200, applies=False, note="V7 규칙에는 미적용 · 참고 표시"),
        "gates": None})
    fz_gate_out = None
    if fz_ok:
        fz_gate_out = {
            "bar": fz.get("bar"),
            "etf": fz.get("etf"), "fng": fz.get("fng"),
            "source": fz.get("source"),
            "etf_rule": "미국 현물 ETH ETF 25일 누적 순유입 > 0 (관측일 ≤ 봉−2일, 보유 중 ≤0이면 다음 봉 시가 청산 · 25개 미만·오래된 데이터 미가용=통과)",
            "fng_rule": "FNG > 15 (관측일 ≤ 봉−1일, 신규 진입만 · 보유 중 청산 없음)",
            "hold_rule": "보유 유지 = V7 LONG & ETF 통과 (FNG는 보유에 영향 없음 · hold_ok = etf25)",
        }
    fz_m = _wrap("fz2027", fz_assets, {
        "btc200": dict(btc200, applies=False, note="FZ2027-1 규칙에는 미적용 · 참고 표시"),
        "gates": fz_gate_out})
    v8d = _wrap("v8d", v8d_assets, {
        "btc200": btc200,
        "params": {"window": V8D_WINDOW, "ann_days": V8D_ANN_DAYS, "vol_floor": V8D_VOL_FLOOR,
                   "gate_factor": V8D_GATE_FACTOR, "sma_len": V8D_BTC_SMA_LEN,
                   "rebalance": "일간 목표 비중 리밸런싱 · 매도 먼저 · 현금 한도 매수 · 비중 재분배 없음"},
        "gates": None})

    return {"as_of": as_of, "errors": errors, "btc200": btc200,
            "models": {"v7": v7, "fz2027": fz_m, "v8d": v8d}}


# ---------------------------------------------------------------- 전진검증 원장
def _ledger_read():
    d = _read_json(V8D_LEDGER, {})
    if isinstance(d, dict) and isinstance(d.get("entries"), list):
        return d
    return {"schema": V8D_LEDGER_SCHEMA, "start": V8D_FORWARD_START, "entries": []}


def _ledger_record(models, as_of, coins):
    """같은 (모델, 기준일)이 없을 때만 스냅샷을 1건씩 남긴다. 2026-12-20부터 기록."""
    led = _ledger_read()
    entries = list(led.get("entries") or [])
    have = {(e.get("model"), e.get("as_of")) for e in entries}
    now_iso = _kst_now_iso()
    closes = {sym: (coins.get(sym) or {}).get("close_krw") for sym, _l in TOP10_ASSETS}
    added = 0
    for mid in V8D_MODEL_IDS:
        if (mid, as_of) in have:
            continue
        m = (models.get("models") or {}).get(mid) or {}
        bt = m.get("btc200") or {}
        entries.append({
            "recorded_at": now_iso, "record_day": _kst_today(), "as_of": as_of, "model": mid,
            "ledger_version": V8D_LEDGER_VERSION,
            "close_hour_mode": V8D_CLOSE_HOUR_MODE,
            "weights_pct": {a["symbol"]: a["weight_pct"] for a in m.get("assets", [])},
            "actions": {a["symbol"]: a.get("action") for a in m.get("assets", [])},
            "total_invested_pct": m.get("total_invested_pct"),
            "cash_pct": m.get("cash_pct"),
            "btc_below200": bt.get("below"),
            "closes_krw": closes,
        })
        added += 1
    if added:
        entries.sort(key=lambda e: (e.get("as_of") or "", e.get("model") or ""))
        entries = entries[-900:]
        led = {"schema": V8D_LEDGER_SCHEMA, "start": V8D_FORWARD_START, "entries": entries}
        _write_json(V8D_LEDGER, led)
    return led, added


def _ledger_view(led):
    entries = led.get("entries") or []
    by_model = {}
    for e in entries:
        by_model.setdefault(e.get("model"), []).append(e)
    summary = {}
    for mid in V8D_MODEL_IDS:
        es = sorted(by_model.get(mid) or [], key=lambda x: x.get("as_of") or "")
        idx = peak = 1.0
        mdd = 0.0
        prev = None
        for e in es:
            if prev is not None:
                w = prev.get("weights_pct") or {}
                c0 = prev.get("closes_krw") or {}
                c1 = e.get("closes_krw") or {}
                g = 0.0
                for sym, ww in w.items():
                    if ww and c0.get(sym) and c1.get(sym):
                        g += (ww / 100.0) * (c1[sym] / c0[sym] - 1.0)
                idx *= (1.0 + g)
                peak = max(peak, idx)
                mdd = min(mdd, idx / peak - 1.0)
            prev = e
        summary[mid] = {"entries": len(es),
                        "first_as_of": es[0].get("as_of") if es else None,
                        "last_as_of": es[-1].get("as_of") if es else None,
                        "cum_pct": round((idx - 1.0) * 100.0, 2) if len(es) > 1 else None,
                        "mdd_pct": round(mdd * 100.0, 2) if len(es) > 1 else None}
    tail = entries[-V8D_LEDGER_SHOW:]
    # 버전 표기 없는 기존 레코드는 as_of 경계(2026-12-25)로 버전을 추정한다(기존 줄은 고치지 않는다).
    ver_count = {}
    for e in entries:
        vv = e.get("ledger_version") or (2 if str(e.get("as_of") or "") >= V8D_LEDGER_BOUNDARY else 1)
        ver_count[str(vv)] = ver_count.get(str(vv), 0) + 1
    return {"start": led.get("start") or V8D_FORWARD_START, "total": len(entries),
            "entries": tail, "summary": summary,
            "ledger_boundary": V8D_LEDGER_BOUNDARY, "ledger_version": V8D_LEDGER_VERSION,
            "close_hour_mode": V8D_CLOSE_HOUR_MODE, "entries_by_version": ver_count,
            "version_note": "원장 버전 경계 data_asof 2026-12-25: v1 = 단일 00:00 KST 마감 era, v2 = 종목별 마감 시각 era(사용자 결정 2026-12-25 · 검증된 엣지 아님). 새 레코드는 ledger_version·close_hour_mode를 함께 남깁니다.",
            "note": "원장은 페이지에서 모델 상태를 확인할 때 하루 1회 자동 기록됩니다. 누적 수익률은 기록 간 종가 변화로 계산한 참고값(비용·시가 체결 미반영)입니다."}


def models_payload(tickers=None):
    """미니앱 모델 레이어 응답: 모델 3종 상태 + 동일조건 비교표 + 전진검증 원장."""
    errors = []
    coins, meta = top10_cached()
    try:
        eg = external_gates_payload()
    except Exception as exc:
        eg = {}
        errors.append("external_gates: " + type(exc).__name__)
    try:
        st = model_states(coins, eg)
    except Exception as exc:
        return {"ok": False, "error": type(exc).__name__,
                "collected_at": _kst_now_iso(), "comparison": V8D_COMPARISON,
                "ledger": _ledger_view(_ledger_read())}
    as_of = st.get("as_of")
    errors.extend(st.get("errors") or [])
    if meta.get("errors"):
        errors.append("종목 수집 오류: " + ", ".join(sorted(meta.get("errors").keys())))
    if meta.get("cache") == "stale":
        errors.append("시세 캐시가 이전 날짜 기준입니다: " + str(meta.get("day")))
    elif meta.get("cache") == "partial":
        errors.append("일부 종목만 새로 수집됨: " + ", ".join(sorted((meta.get("errors") or {}).keys())))

    today = _kst_today()
    added = 0
    if today >= V8D_FORWARD_START and as_of:
        try:
            led, added = _ledger_record(st, as_of, coins)
        except Exception as exc:
            errors.append("ledger_record: " + type(exc).__name__)
            led = _ledger_read()
    else:
        led = _ledger_read()

    eg_etf = ((eg or {}).get("etf") or {})
    eg_fng = ((eg or {}).get("fng") or {})
    fz_gate = ((eg or {}).get("fz_gate") or {})
    data_status = {
        "price_source": "빗썸 KRW 1시간봉 → 종목별 마감 시각(KST) 일봉",
        "price_cache": meta.get("cache"), "price_cache_day": meta.get("day"),
        "etf_source": eg_etf.get("source"), "etf_latest": eg_etf.get("latest_date"),
        "etf_live": bool(eg_etf.get("live")), "etf_stale": bool(eg_etf.get("stale")),
        "fng_source": eg_fng.get("source"), "fng_date": eg_fng.get("date"),
        "fng_live": bool(eg_fng.get("live")), "fng_stale": bool(eg_fng.get("stale")),
        "fz_gate_ok": bool(fz_gate.get("ok")), "fz_gate_bar": fz_gate.get("bar"),
        "stale_assets": [s for s, _l in TOP10_ASSETS if (coins.get(s) or {}).get("stale")],
    }
    return {
        "ok": True,
        "as_of": as_of,
        "collected_at": _kst_now_iso(),
        "errors": errors,
        "meta": meta,
        "data_status": data_status,
        "btc200": st.get("btc200"),
        "models": st.get("models"),
        "model_order": list(V8D_MODEL_IDS),
        "comparison": V8D_COMPARISON,
        "ledger": _ledger_view(led),
        "ledger_added": added,
    }


# ------------------------------------- 빗썸 5분봉 급락 줍기 봇 모의 매매 (bots/bithumb-5m-bot 동일 룰)
# bots/bithumb-5m-bot/bithumb_bot/{config,signals,tick,engine}.py 의 shadow(모의) 규칙을 그대로 옮겨
# 빗썸 공개 5분봉으로 최근 7일을 페이퍼 리플레이한다:
#   신호 v1   직전 3봉(15분) 수익률 <= -3%  그리고  거래량 >= 최근 288봉(24h) 중앙값의 2.0배
#   진입      신호봉 종가를 호가단위로 반올림(round_tick)한 지정가 매수 · 다음 3봉(15분) 유효
#   익절      체결 다음 봉부터 고가가 ceil_tick(진입가 x 1.01) 에 닿으면 지정가 매도
#   타임컷    체결봉 포함 24봉(2시간)째 봉 종가 청산
#   자금      1회 자산 10% · 공유 현금 풀 · 최대 3슬롯(미체결 포함) · 30분(6봉) 내 신규 2건 · 급락폭 큰 순
#   수수료    편도 0.04% (왕복 0.08%) · 최소 주문 5,000원 · 일 -3% / 주 -6% 손실 서킷 브레이커(KST 래치)
# api/load 는 느려지지 않도록 별도 엔드포인트(GET /api/bot-paper)로만 낸다.
BOT_SYMBOLS = ("BTC", "ETH", "SOL", "XRP", "LINK", "ADA")
BOT_UNIT_MS = 300_000
BOT_RET3_LOOKBACK = 3
BOT_RET3_THRESHOLD = -0.03
BOT_VOL_MULT = 2.0
BOT_VOL_MEDIAN_BARS = 288
BOT_VOL_MIN_PERIODS = 96
BOT_ALLOC_FRAC = 0.10
BOT_MAX_SLOTS = 3
BOT_WINDOW_LIMIT = 2
BOT_WINDOW_BARS = 6
BOT_ENTRY_EXPIRY_BARS = 3
BOT_TP_PCT = 1.0
BOT_TIMECUT_BARS = 24
BOT_FEE_PCT = 0.04
BOT_MIN_ORDER_KRW = 5000.0
BOT_MIN_ORDER_FRAC = 0.005
BOT_START_EQ = 1_000_000.0
BOT_DAILY_LOSS_PCT = 3.0
BOT_WEEKLY_LOSS_PCT = 6.0
BOT_LOSS_CONFIRM = 2
BOT_PAGE = 200
BOT_WINDOW_DAYS = 7
BOT_WINDOW_BARS_MAX = BOT_WINDOW_DAYS * 288
BOT_WARMUP_BARS = 288
BOT_KEEP_BARS = BOT_WINDOW_BARS_MAX + BOT_WARMUP_BARS + 12
BOT_CACHE_SCHEMA = 1
BOT_CACHE_TTL_SEC = 120
BOT_REFRESH_BUDGET_SEC = 5.0
BOT_RECENT_TRADES = 20
BOT_5M_API = "https://api.bithumb.com/v1/candles/minutes/5"
BOT_TICKER_API = "https://api.bithumb.com/v1/ticker"
BOT_PAPER_CACHE = os.path.join(DATA_DIR, "bot_paper_cache.json")
BOT_PAPER_LOCK = os.path.join(DATA_DIR, "bot_paper_cache.lock")
_BOT_QTY_QUANT = Decimal("0.00000001")
_BOT_EPS_D = Decimal("1e-9")
_BOT_KST = timezone(timedelta(hours=9))


# ---- 호가단위 · 가격/수량 반올림 (bithumb_bot/tick.py 와 같은 표)
def bot_tick_size(price):
    p = price if isinstance(price, Decimal) else Decimal(str(price))
    if p < 1:
        return Decimal("0.0001")
    if p < 10:
        return Decimal("0.001")
    if p < 100:
        return Decimal("0.01")
    if p < 5000:
        return Decimal("1")
    if p < 10000:
        return Decimal("5")
    if p < 50000:
        return Decimal("10")
    if p < 100000:
        return Decimal("50")
    if p < 500000:
        return Decimal("100")
    if p < 1000000:
        return Decimal("500")
    return Decimal("1000")


def bot_round_tick(price):
    p = price if isinstance(price, Decimal) else Decimal(str(price))
    tk = bot_tick_size(p)
    return (p / tk).to_integral_value(rounding=ROUND_HALF_UP) * tk


def bot_ceil_tick(price):
    p = price if isinstance(price, Decimal) else Decimal(str(price))
    tk = bot_tick_size(p)
    n = (p / tk - _BOT_EPS_D).to_integral_value(rounding=ROUND_CEILING)
    return n * tk


def bot_floor_qty(qty):
    q = qty if isinstance(qty, Decimal) else Decimal(str(qty))
    return q.quantize(_BOT_QTY_QUANT, rounding=ROUND_DOWN)


# ---- 신호 v1 (bithumb_bot/signals.py evaluate 와 같은 정의)
def bot_eval_signal(bars, t, need_ratio=True):
    """bars: {open_ms: [open, high, low, close, volume]}, t = 마감된 5분봉의 시작 시각(ms).

    ret3 = close[t] / close[t-3] - 1 <= -3%  AND  volume[t] / median(volume[t-287..t]) >= 2.0
    중앙값은 빈 봉(거래 없음)을 건너뛰고, 유효 봉이 96개 미만이면 신호 없음. 신호봉 자체를 포함한다.
    """
    b = bars.get(t)
    out = {"signal": False, "ret3": None, "vol_ratio": None, "close": None, "reason": ""}
    if b is None:
        out["reason"] = "signal_bar_missing"
        return out
    out["close"] = float(b[3])
    prev = bars.get(t - BOT_RET3_LOOKBACK * BOT_UNIT_MS)
    if prev is None:
        out["reason"] = "ret3_gap"
        return out
    ret3 = float(b[3]) / float(prev[3]) - 1.0
    out["ret3"] = ret3
    if not need_ratio and ret3 > BOT_RET3_THRESHOLD:
        out["reason"] = "ret3_not_triggered"
        return out
    vols = []
    for k in range(BOT_VOL_MEDIAN_BARS):
        bb = bars.get(t - k * BOT_UNIT_MS)
        if bb is not None:
            v = float(bb[4])
            if math.isfinite(v):
                vols.append(v)
    if len(vols) < BOT_VOL_MIN_PERIODS:
        out["reason"] = "vol_window_insufficient"
        return out
    med = float(statistics.median(vols))
    if med <= 0:
        out["reason"] = "vol_median_zero"
        return out
    ratio = float(b[4]) / med
    out["vol_ratio"] = ratio
    if ret3 > BOT_RET3_THRESHOLD:
        out["reason"] = "ret3_not_triggered"
        return out
    if ratio < BOT_VOL_MULT:
        out["reason"] = "vol_not_triggered"
        return out
    out["signal"] = True
    out["reason"] = "signal"
    return out


def _bot_kst(ms):
    return datetime.fromtimestamp(ms / 1000.0, _BOT_KST)


def _bot_kst_date(ms):
    return _bot_kst(ms).date().isoformat()


def _bot_kst_week(ms):
    d = _bot_kst(ms).date()
    return (d - timedelta(days=d.weekday())).isoformat()


def _bot_fmt_kst(ms, with_date=True):
    d = _bot_kst(ms)
    return d.strftime("%m-%d %H:%M") if with_date else d.strftime("%H:%M")


def bot_replay(bars_by_sym, start_ms, end_ms):
    """마감된 5분봉만으로 봇 shadow 엔진의 매매를 재현한다 (스쳐 지나간 봉 없음 · 룩어헤드 없음).

    engine.py process_shadow_bar() + decide_orders() + update_loss_breakers() 그대로.
    반환: trades(청산 완료) · open(미청산) · cash_krw · equity_krw · realized_pnl_krw · counts.
    """
    U = BOT_UNIT_MS
    fee = BOT_FEE_PCT / 100.0
    cash = BOT_START_EQ
    positions = []        # pending / open
    trades = []           # closed
    entry_sig_bars = []   # 신규 진입 주문의 신호봉 시각 (30분 창 제한용 — 만료 주문도 포함)
    cooldown = {}
    day_start, week_start = {}, {}
    loss_streak = {"daily_loss": 0, "weekly_loss": 0}
    loss_latch = {"daily_loss": None, "weekly_loss": None}
    loss_block = {"daily_loss": False, "weekly_loss": False}
    last_close = {}
    order_idx = {s: i for i, s in enumerate(BOT_SYMBOLS)}
    counts = {"signals": 0, "expired": 0, "filled": 0, "skipped_window": 0, "skipped_slot": 0,
              "blocked_loss": 0, "skipped_busy": 0, "skipped_cooldown": 0, "rejected_cash": 0}

    for s in BOT_SYMBOLS:
        keys = [k for k in bars_by_sym[s] if k <= start_ms - U]
        if keys:
            last_close[s] = float(bars_by_sym[s][max(keys)][3])

    def equity():
        eq = cash
        for p in positions:
            if p["status"] == "pending":
                eq += p["reserved"]
            else:
                eq += p["qty"] * last_close.get(p["symbol"], p["entry_price"])
        return eq

    def exit_position(p, px, reason, bo):
        nonlocal cash
        qty = p["qty"]
        entry_px = p["entry_price"]
        proceeds = qty * px * (1.0 - fee)
        cash += proceeds
        gross_bp = (px / entry_px - 1.0) * 1e4
        net_bp = gross_bp - 2.0 * BOT_FEE_PCT * 100.0
        pnl = qty * (px - entry_px) - fee * (qty * entry_px + qty * px)
        p["status"] = "closed"
        p["exit_price"] = px
        p["exit_bar"] = bo
        p["exit_ms"] = bo + U
        p["exit_reason"] = reason
        p["gross_bp"] = gross_bp
        p["net_bp"] = net_bp
        p["pnl_krw"] = pnl
        trades.append(p)
        return proceeds

    bo = start_ms
    while bo <= end_ms:
        for s in BOT_SYMBOLS:
            b = bars_by_sym[s].get(bo)
            if b is not None:
                last_close[s] = float(b[3])

        # ---- 가드: 자산 스냅샷 + 일/주 손실 서킷 브레이커 (경계 시각 = 이 봉의 마감 시각)
        now_boundary = bo + U
        dkey, wkey = _bot_kst_date(now_boundary), _bot_kst_week(now_boundary)
        for key, period in (("daily_loss", dkey), ("weekly_loss", wkey)):
            if loss_latch[key] is not None and loss_latch[key] != period:
                loss_latch[key] = None
                loss_streak[key] = 0
            loss_block[key] = loss_latch[key] is not None
        eq = equity()
        if dkey not in day_start:
            day_start[dkey] = eq
        if wkey not in week_start:
            week_start[wkey] = eq
        for key, limit, base in (("daily_loss", BOT_DAILY_LOSS_PCT, day_start[dkey]),
                                 ("weekly_loss", BOT_WEEKLY_LOSS_PCT, week_start[wkey])):
            if loss_block[key]:
                continue
            if base > 0 and eq <= base * (1.0 - limit / 100.0) + 1e-9:
                loss_streak[key] += 1
                if loss_streak[key] >= BOT_LOSS_CONFIRM:
                    loss_latch[key] = dkey if key == "daily_loss" else wkey
                    loss_block[key] = True
            else:
                loss_streak[key] = 0

        # ---- process_shadow_bar(bo)
        released_slots, released_cash = 0, 0.0

        # (0) 빈 봉 때문에 미뤄 둔 타임컷 → 다음 유효 봉 시가에 청산
        for p in positions:
            if p["status"] == "open" and p.get("pending_timecut") and p["entry_bar"] is not None \
                    and p["entry_bar"] < bo:
                b = bars_by_sym[p["symbol"]].get(bo)
                if b is not None:
                    px = float(b[0]) if float(b[0]) > 0 else float(b[3])
                    proceeds = exit_position(p, px, "timecut", bo)
                    released_slots += 1
                    released_cash += proceeds
                    cooldown[p["symbol"]] = bo
                    p["pending_timecut"] = False

        # (1) 봉 안 익절 — 체결봉 다음 봉부터 고가가 익절가에 닿으면 체결
        for p in positions:
            if p["status"] != "open" or p.get("pending_timecut"):
                continue
            eb = p["entry_bar"]
            if eb is None or eb >= bo:
                continue
            b = bars_by_sym[p["symbol"]].get(bo)
            if b is None:
                continue
            tp = p["tp_price"]
            if tp > 0 and float(b[1]) >= tp:
                px = float(b[0]) if float(b[0]) >= tp else tp
                exit_position(p, px, "tp", bo)

        # (1b) 대기 주문 체결 — 저가가 지정가에 닿으면 체결
        for p in positions:
            if p["status"] != "pending":
                continue
            if p["sig_bar"] >= bo:
                continue
            b = bars_by_sym[p["symbol"]].get(bo)
            if b is None:
                continue
            if float(b[2]) <= p["entry_price"] + 1e-12:
                p["status"] = "open"
                p["entry_bar"] = bo
                p["entry_ms"] = bo
                p["reserved"] = 0.0
                counts["filled"] += 1

        # (2) 봉 마감: 타임컷 · 15분 미체결 만료
        for p in positions:
            if p["status"] != "open" or p.get("pending_timecut"):
                continue
            eb = p["entry_bar"]
            if eb is not None and bo == eb + (BOT_TIMECUT_BARS - 1) * U:
                b = bars_by_sym[p["symbol"]].get(bo)
                if b is not None:
                    proceeds = exit_position(p, float(b[3]), "timecut", bo)
                    released_slots += 1
                    released_cash += proceeds
                    cooldown[p["symbol"]] = bo
                else:
                    p["pending_timecut"] = True
        for p in positions:
            if p["status"] == "pending" and bo == p["sig_bar"] + BOT_ENTRY_EXPIRY_BARS * U:
                cash += p["reserved"]
                released_slots += 1
                released_cash += p["reserved"]
                p["status"] = "cancelled"
                cooldown[p["symbol"]] = bo
                counts["expired"] += 1
        positions = [p for p in positions if p["status"] in ("pending", "open")]

        # ---- 마감봉 신호 평가 + 주문 결정 (decide_orders)
        trig = []
        for s in BOT_SYMBOLS:
            ev = bot_eval_signal(bars_by_sym[s], bo, need_ratio=False)
            if ev["signal"]:
                trig.append((s, ev))
        trig.sort(key=lambda x: (x[1]["ret3"], order_idx[x[0]]))
        counts["signals"] += len(trig)
        busy = {p["symbol"] for p in positions}
        active_slots = len(positions)
        win_from = bo - (BOT_WINDOW_BARS - 1) * U

        for s, ev in trig:
            if s in busy:
                counts["skipped_busy"] += 1
                continue
            if cooldown.get(s) == bo:
                counts["skipped_cooldown"] += 1
                continue
            if loss_block["daily_loss"] or loss_block["weekly_loss"]:
                counts["blocked_loss"] += 1
                continue
            if active_slots + released_slots >= BOT_MAX_SLOTS:
                counts["skipped_slot"] += 1
                continue
            if sum(1 for t in entry_sig_bars if win_from <= t <= bo) >= BOT_WINDOW_LIMIT:
                counts["skipped_window"] += 1
                continue
            eq2 = equity()
            free = cash - released_cash        # 같은 봉 마감에 풀린 현금은 다음 봉부터
            if eq2 <= 0 or free <= 0:
                counts["rejected_cash"] += 1
                continue
            desired = BOT_ALLOC_FRAC * eq2
            max_n = free / (1.0 + fee)
            notional = min(desired, max_n)
            min_req = max(BOT_MIN_ORDER_KRW, BOT_MIN_ORDER_FRAC * eq2)
            if notional < min_req:
                counts["rejected_cash"] += 1
                continue
            limit_dec = bot_round_tick(ev["close"])
            tp_dec = bot_ceil_tick(limit_dec * (Decimal("1") + Decimal(str(BOT_TP_PCT)) / Decimal("100")))
            qty_dec = bot_floor_qty(Decimal(str(notional)) / limit_dec)
            notional2 = float(qty_dec) * float(limit_dec)
            if qty_dec <= 0 or notional2 < min_req:
                counts["rejected_cash"] += 1
                continue
            reserve = notional2 * (1.0 + fee)
            if reserve > free + 1e-6:
                counts["rejected_cash"] += 1
                continue
            cash -= reserve
            positions.append({
                "symbol": s, "sig_bar": bo, "status": "pending",
                "entry_price": float(limit_dec), "tp_price": float(tp_dec),
                "qty": float(qty_dec), "notional_krw": notional2, "reserved": reserve,
                "entry_bar": None, "entry_ms": None, "exit_bar": None, "exit_ms": None,
                "exit_price": None, "exit_reason": None, "pnl_krw": None, "net_bp": None,
                "gross_bp": None, "ret3": ev["ret3"], "vol_ratio": ev["vol_ratio"],
                "pending_timecut": False,
            })
            entry_sig_bars.append(bo)
            busy.add(s)
            active_slots += 1

        bo += U

    return {
        "trades": trades,
        "open": [p for p in positions if p["status"] in ("pending", "open")],
        "cash_krw": cash,
        "equity_krw": equity(),
        "realized_pnl_krw": sum(t["pnl_krw"] for t in trades),
        "counts": counts,
        "loss_block": dict(loss_block),
    }


# ---- 빗썸 5분봉 캐시 (200봉 페이지네이션 · 6종목 병렬)
def bot_parse_5m(raw):
    """빗썸 /v1/candles/minutes/5 응답 → {open_ms(UTC): [시가, 고가, 저가, 종가, 거래량]}."""
    out = {}
    for c in raw or []:
        try:
            ts = str(c.get("candle_date_time_utc") or "")[:19]
            open_ms = calendar.timegm(time.strptime(ts, "%Y-%m-%dT%H:%M:%S")) * 1000
            if open_ms % BOT_UNIT_MS:
                continue
            op, hi, lo, cl = (float(c["opening_price"]), float(c["high_price"]),
                              float(c["low_price"]), float(c["trade_price"]))
            if not all(math.isfinite(x) and x > 0 for x in (op, hi, lo, cl)):
                continue
            vol = float(c.get("candle_acc_trade_volume") or 0.0)
            if not math.isfinite(vol) or vol < 0:
                vol = 0.0
            out[open_ms] = [op, hi, lo, cl, vol]
        except Exception:
            continue
    return out


def bot_page_5m(coin, to_kst=None, count=BOT_PAGE, timeout=4):
    url = "%s?market=KRW-%s&count=%d" % (BOT_5M_API, coin, count)
    if to_kst:
        url += "&to=" + to_kst
    raw = fetch_json(url, timeout=timeout)
    if not isinstance(raw, list):
        raise RuntimeError("bithumb_5m_error")
    return raw


def _bot_kst_str(ms):
    return datetime.fromtimestamp(ms / 1000.0, _BOT_KST).strftime("%Y-%m-%dT%H:%M:%S")


def _bot_coin_refresh(coin, entry, boundary, deadline):
    """종목 하나: 최신 페이지부터 받고(증분), 캐시가 얕으면 오래된 쪽으로 이어 받는다.

    deadline(monotonic) 안에서만 빗썸을 호출하며, 시간이 모자라면 다음 호출이 이어 받는다.
    진행 중인 봉(open_time >= boundary)은 버린다. 반환 (entry, 받은 페이지 수, depth_done).
    """
    entry = dict(entry or {})
    bars = {}
    for b in (entry.get("bars") or []):
        try:
            bars[int(b[0])] = [float(x) for x in b[1:6]]
        except Exception:
            continue
    prev_newest = max(bars) if bars else None
    target_oldest = boundary - BOT_KEEP_BARS * BOT_UNIT_MS
    depth_done = bool(entry.get("depth_done")) or bool(bars and min(bars) <= target_oldest)
    need_newest = prev_newest is None or prev_newest < boundary - BOT_UNIT_MS
    to_kst = None if (need_newest or depth_done) else _bot_kst_str(min(bars))
    pages = 0
    while True:
        if pages and time.monotonic() >= deadline:
            break
        prev_len = len(bars)
        try:
            raw = bot_page_5m(coin, to_kst, timeout=4)
        except Exception:
            break
        pages += 1
        if not raw:
            depth_done = True
            break
        closed = {k: v for k, v in bot_parse_5m(raw).items() if k < boundary}
        bars.update(closed)
        if len(raw) < BOT_PAGE:
            depth_done = True
        if need_newest and prev_newest is not None and closed and min(closed) <= prev_newest:
            need_newest = False
        if need_newest and prev_newest is None and closed:
            need_newest = False
        if not bars:
            break
        if min(bars) <= target_oldest or len(bars) >= BOT_KEEP_BARS:
            depth_done = True
        if depth_done and not need_newest:
            break
        if pages > 1 and not need_newest and len(bars) == prev_len:
            break                      # 더 오래된 봉이 없음 — 무한 반복 방지
        to_kst = _bot_kst_str(min(bars))
    if pages and bars:
        keys = sorted(bars)[-BOT_KEEP_BARS:]
        entry["bars"] = [[k] + bars[k] for k in keys]
    entry.setdefault("bars", [])
    entry["depth_done"] = bool(depth_done or len(entry["bars"]) >= BOT_KEEP_BARS)
    return entry, pages, entry["depth_done"]


def bot_refresh_cache(now_ms=None, budget_sec=BOT_REFRESH_BUDGET_SEC, force=False):
    """6종목 5분봉 캐시를 갱신한다 (파일 캐시 TTL 120초, 콜드 스타트는 두 번의 호출로 7일을 채운다)."""
    now_ms = int(now_ms if now_ms is not None else time.time() * 1000)
    boundary = (now_ms // BOT_UNIT_MS) * BOT_UNIT_MS
    lock_f, lock_ok = None, True
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        import fcntl
        lock_f = open(BOT_PAPER_LOCK, "w")
        lock_deadline = time.monotonic() + 6.5
        while True:
            try:
                fcntl.flock(lock_f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= lock_deadline:
                    lock_ok = False
                    break
                time.sleep(0.15)
            except Exception:
                break                      # flock 미지원 → 잠금 없이 진행
    except Exception:
        lock_f, lock_ok = None, True
    try:
        cache = _read_json(BOT_PAPER_CACHE, {})
        if not isinstance(cache, dict) or cache.get("schema") != BOT_CACHE_SCHEMA:
            cache = {"schema": BOT_CACHE_SCHEMA, "coins": {}}
        coins = dict(cache.get("coins") or {})
        ttl_ok = False
        try:
            age = now_ms - int(cache.get("refreshed_ms") or 0)
            ttl_ok = 0 <= age < BOT_CACHE_TTL_SEC * 1000 and bool(cache.get("done"))
        except Exception:
            ttl_ok = False
        if ttl_ok and not force:
            return coins, boundary, {"cache": "fresh", "pages": 0, "done": True}
        if not lock_ok:
            return coins, boundary, {"cache": "busy", "pages": 0, "done": bool(cache.get("done"))}

        deadline = time.monotonic() + max(0.3, float(budget_sec))
        results = {}
        rlock = threading.Lock()

        def _work(sym):
            try:
                ent, pages, done = _bot_coin_refresh(sym, coins.get(sym) or {}, boundary, deadline)
                with rlock:
                    results[sym] = (ent, pages, done, None)
            except Exception as exc:
                with rlock:
                    results[sym] = (None, 0, False, type(exc).__name__)

        threads = [threading.Thread(target=_work, args=(s,), daemon=True) for s in BOT_SYMBOLS]
        for t in threads:
            t.start()
        wait_until = deadline + 0.8
        for t in threads:
            t.join(timeout=max(0.0, wait_until - time.monotonic()))
        with rlock:
            snap = dict(results)

        fresh, pages_total, errors, done_all = {}, 0, {}, True
        for sym in BOT_SYMBOLS:
            got = snap.get(sym)
            if got and got[0] is not None and got[1] > 0:
                fresh[sym] = got[0]
                pages_total += got[1]
                if not got[2]:
                    done_all = False
            elif got and got[0] is not None:
                if not got[2]:
                    done_all = False
            else:
                errors[sym] = got[3] if got else "timeout"
                done_all = False
        if not fresh:
            done_all = bool(cache.get("done")) and not errors
        for sym, ent in fresh.items():
            coins[sym] = ent
        if fresh:
            try:
                tmp = BOT_PAPER_CACHE + ".tmp.%d" % os.getpid()
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump({"schema": BOT_CACHE_SCHEMA, "coins": coins, "refreshed_ms": now_ms,
                               "boundary": boundary, "done": bool(done_all)}, f)
                os.replace(tmp, BOT_PAPER_CACHE)
            except Exception:
                pass
        meta = {"cache": ("refreshed" if fresh and not errors else ("partial" if fresh else "failed")),
                "pages": pages_total, "done": bool(done_all)}
        if errors:
            meta["errors"] = errors
        return coins, boundary, meta
    finally:
        if lock_f is not None:
            try:
                import fcntl
                fcntl.flock(lock_f.fileno(), fcntl.LOCK_UN)
            except Exception:
                pass
            try:
                lock_f.close()
            except Exception:
                pass


def _bot_last_close(bars_by_sym, sym, end_ms):
    m = bars_by_sym.get(sym) or {}
    ks = [k for k in m if k <= end_ms]
    return float(m[max(ks)][3]) if ks else None


def bot_paper_payload(now_ms=None, budget_sec=BOT_REFRESH_BUDGET_SEC, force=False, fetch_ticker=True):
    """GET /api/bot-paper 응답 — 최근 7일 모의 매매 요약 · 6종목 레이더 · 최근 체결."""
    now_ms = int(now_ms if now_ms is not None else time.time() * 1000)
    coins, boundary, meta = bot_refresh_cache(now_ms=now_ms, budget_sec=budget_sec, force=force)
    end_ms = boundary - BOT_UNIT_MS
    bars_by_sym = {}
    for s in BOT_SYMBOLS:
        ent = coins.get(s) or {}
        m = {}
        for b in (ent.get("bars") or []):
            try:
                t = int(b[0])
                if t < boundary:
                    m[t] = [float(x) for x in b[1:6]]
            except Exception:
                continue
        bars_by_sym[s] = m

    missing = [s for s in BOT_SYMBOLS if not bars_by_sym[s]]
    oldest = [min(bars_by_sym[s]) for s in BOT_SYMBOLS if bars_by_sym[s]]
    target_start = end_ms - (BOT_WINDOW_BARS_MAX - 1) * BOT_UNIT_MS
    warm_floor = max(oldest) + BOT_WARMUP_BARS * BOT_UNIT_MS if oldest else end_ms
    start_ms = max(target_start, warm_floor)
    start_ms = (start_ms // BOT_UNIT_MS) * BOT_UNIT_MS

    tickers = {}
    if fetch_ticker:
        try:
            mk = ",".join("KRW-" + s for s in BOT_SYMBOLS)
            raw = fetch_json("%s?markets=%s" % (BOT_TICKER_API, mk), timeout=3)
            for r in raw or []:
                sym = str(r.get("market") or "").replace("KRW-", "")
                if sym in BOT_SYMBOLS:
                    tickers[sym] = {"price": float(r.get("trade_price") or 0.0),
                                    "change_24h_pct": float(r.get("signed_change_rate") or 0.0) * 100.0}
        except Exception:
            tickers = {}

    radar = []
    for s in BOT_SYMBOLS:
        ks = [k for k in bars_by_sym[s] if k <= end_ms]
        t_sym = max(ks) if ks else None
        ev = (bot_eval_signal(bars_by_sym[s], t_sym, need_ratio=True) if t_sym is not None
              else {"signal": False, "ret3": None, "vol_ratio": None, "reason": "no_data"})
        b = bars_by_sym[s].get(t_sym) if t_sym is not None else None
        px = tickers.get(s, {}).get("price") or (float(b[3]) if b else None)
        ret3 = ev.get("ret3")
        ratio = ev.get("vol_ratio")
        radar.append({
            "symbol": s,
            "price": px,
            "change_24h_pct": round(tickers[s]["change_24h_pct"], 2) if s in tickers else None,
            "ret_15m_pct": round(ret3 * 100, 2) if ret3 is not None else None,
            "vol_mult": round(ratio, 2) if ratio is not None else None,
            "signal": bool(ev.get("signal")),
            "bar_time": _bot_fmt_kst(t_sym) if t_sym is not None else None,
            "status": ("signal" if ev.get("signal") else
                       ("ret3" if (ret3 is not None and ret3 > BOT_RET3_THRESHOLD) else
                        ("vol" if (ratio is not None and ratio < BOT_VOL_MULT) else (ev.get("reason") or "none")))),
        })

    base = {"ok": True, "bot_symbols": list(BOT_SYMBOLS), "radar": radar, "meta": meta,
            "updated_at": _bot_kst(now_ms).strftime("%Y-%m-%d %H:%M:%S")}
    if start_ms > end_ms or missing:
        base.update({"ready": False, "loading": True, "window_days": 0,
                     "from": None, "to": _bot_fmt_kst(end_ms, False),
                     "error": None if not missing else "빗썸 5분봉을 아직 받지 못했습니다"})
        return base

    sim = bot_replay(bars_by_sym, start_ms, end_ms)
    trades = sorted(sim["trades"], key=lambda t: (t["exit_ms"], t["symbol"]), reverse=True)
    n = len(trades)
    wins = sum(1 for t in trades if (t["pnl_krw"] or 0) > 0)

    eq = sim["cash_krw"]
    opn = []
    for p in sim["open"]:
        if p["status"] == "pending":
            eq += p["reserved"]
            el = max(0, int((now_ms - (p["sig_bar"] + BOT_UNIT_MS)) // 60000))
            opn.append({"symbol": p["symbol"], "state": "pending", "entry_price": p["entry_price"],
                        "tp_price": p["tp_price"], "qty": p["qty"], "notional_krw": p["notional_krw"],
                        "entered_ms": p["sig_bar"] + BOT_UNIT_MS, "elapsed_min": el,
                        "remain_min": max(0, BOT_ENTRY_EXPIRY_BARS * 5 - el),
                        "unreal_pct": None, "mark_price": None})
        else:
            mark = (tickers.get(p["symbol"], {}).get("price")
                    or _bot_last_close(bars_by_sym, p["symbol"], end_ms) or p["entry_price"])
            eq += p["qty"] * mark
            el = max(0, int((now_ms - p["entry_ms"]) // 60000))
            opn.append({"symbol": p["symbol"], "state": "open", "entry_price": p["entry_price"],
                        "tp_price": p["tp_price"], "qty": p["qty"], "notional_krw": p["notional_krw"],
                        "entered_ms": p["entry_ms"], "elapsed_min": el,
                        "remain_min": max(0, BOT_TIMECUT_BARS * 5 - el),
                        "unreal_pct": round((mark / p["entry_price"] - 1.0) * 100, 2),
                        "mark_price": mark})
    if not opn:
        status_text, status_kind = "현금 대기", "cash"
    else:
        parts = []
        for o in opn:
            if o["state"] == "open":
                parts.append("%s 보유 중 · 진입 %s원 · %d분 경과 (타임컷까지 %d분)" % (
                    o["symbol"], format(int(round(o["entry_price"])), ","), o["elapsed_min"], o["remain_min"]))
            else:
                parts.append("%s 지정가 매수 대기 · %s원 · %d분 경과" % (
                    o["symbol"], format(int(round(o["entry_price"])), ","), o["elapsed_min"]))
        status_text = " / ".join(parts)
        status_kind = "holding" if any(o["state"] == "open" for o in opn) else "pending"

    recent = []
    for t in trades[:BOT_RECENT_TRADES]:
        recent.append({
            "symbol": t["symbol"],
            "signal_time": _bot_fmt_kst(t["sig_bar"]),
            "entry_time": _bot_fmt_kst(t["entry_ms"]),
            "exit_time": _bot_fmt_kst(t["exit_ms"]),
            "entry_ms": t["entry_ms"], "exit_ms": t["exit_ms"],
            "entry_price": t["entry_price"], "exit_price": t["exit_price"],
            "qty": t["qty"], "notional_krw": round(t["notional_krw"]),
            "hold_min": int((t["exit_ms"] - t["entry_ms"]) // 60000),
            "gross_pct": round(t["gross_bp"] / 100.0, 2),
            "net_pct": round(t["net_bp"] / 100.0, 2),
            "pnl_krw": round(t["pnl_krw"]),
            "reason": t["exit_reason"],
            "reason_label": ("익절" if t["exit_reason"] == "tp"
                             else ("타임컷" if t["exit_reason"] == "timecut" else t["exit_reason"])),
            "ret3": round(t["ret3"] * 100, 2) if t["ret3"] is not None else None,
            "vol_ratio": round(t["vol_ratio"], 2) if t["vol_ratio"] is not None else None,
        })
    for r in radar:
        r["held"] = any(o["symbol"] == r["symbol"] for o in opn)

    from_ms = start_ms
    to_ms = end_ms + BOT_UNIT_MS
    base.update({
        "ready": True, "loading": not bool(meta.get("done")),
        "window_days": round((to_ms - from_ms) / 86400000.0, 2),
        "from": _bot_fmt_kst(from_ms), "to": _bot_fmt_kst(to_ms),
        "from_ms": from_ms, "to_ms": to_ms,
        "summary": {
            "trades": n, "wins": wins,
            "win_rate": round(100.0 * wins / n, 1) if n else None,
            "net_return_pct": round((eq / BOT_START_EQ - 1.0) * 100, 2),
            "realized_pnl_krw": round(sim["realized_pnl_krw"]),
            "equity_krw": round(eq), "start_equity_krw": BOT_START_EQ,
            "status": status_text, "status_kind": status_kind,
            "positions": opn,
            "counts": sim["counts"], "loss_block": sim["loss_block"],
        },
        "recent_trades": recent,
        "trades_total": n,
        "params": {"alloc_frac": BOT_ALLOC_FRAC, "max_slots": BOT_MAX_SLOTS,
                   "window_limit": BOT_WINDOW_LIMIT, "tp_pct": BOT_TP_PCT,
                   "timecut_bars": BOT_TIMECUT_BARS, "fee_pct": BOT_FEE_PCT,
                   "symbols": list(BOT_SYMBOLS), "ret3_threshold_pct": BOT_RET3_THRESHOLD * 100,
                   "vol_mult": BOT_VOL_MULT},
    })
    return base


@app.get("/api/bot-paper")
def bot_paper_endpoint():
    # 빗썸 5분봉 급락 줍기 봇 모의 매매 — 최근 7일 페이퍼 리플레이 + 6종목 레이더 + 최근 체결
    force = str(request.args.get("force") or "").lower() in ("1", "true", "yes")
    try:
        return jsonify(bot_paper_payload(force=force))
    except Exception as exc:
        return jsonify(ok=False, ready=False, loading=False,
                       error="%s: %s" % (type(exc).__name__, str(exc)[:160]))


@app.get("/api/liq-map")
def liq_map_endpoint():
    # 종목 큰 청산맵 모달 — CoinBoss liq-map + liq-heatmap(model=2) 통합 + 실시간 USD/KRW.
    sym = str(request.args.get("symbol") or "").strip().upper()
    rng = str(request.args.get("range") or "7d").strip()
    if not re.match(r"^[A-Z0-9]{2,12}$", sym):
        return jsonify(ok=False, symbol=sym or None, range=rng,
                       error="symbol 파라미터가 필요합니다 (예: symbol=ETH)")
    if rng not in LQ_RANGES:
        return jsonify(ok=False, symbol=sym, range=rng,
                       error="range는 24h, 3d, 7d, 1M 중 하나여야 합니다")
    pool = ThreadPoolExecutor(max_workers=2)
    try:
        lq_fut = pool.submit(liq_map_cached, sym, rng)
        fx_fut = pool.submit(usd_krw_cached)
        try:
            data = lq_fut.result(timeout=8.0)
        except Exception as e:
            data = {"ok": False, "symbol": sym, "range": rng,
                    "error": "CoinBoss 청산맵을 불러오지 못했습니다: " + _lq_err_text(e)}
        if not isinstance(data, dict):
            data = {"ok": False, "symbol": sym, "range": rng,
                    "error": "청산맵 응답을 만들지 못했습니다"}
        if data.get("ok"):
            rate, src, fcache, fupd = FX_FALLBACK, "fallback", "fallback", None
            try:
                fx = fx_fut.result(timeout=3.0)
            except Exception:
                fx = None
            try:
                v = float((fx or {}).get("usd_krw"))
                if math.isfinite(v) and v > 0:
                    rate = round(v, 2)
                    src = (fx or {}).get("source") or "er-api"
                    fcache = (fx or {}).get("cache")
                    fupd = (fx or {}).get("updated_at")
            except (TypeError, ValueError):
                pass
            data["fxRate"] = rate
            data["fxSource"] = src
            data["fxCache"] = fcache
            data["fxUpdatedAt"] = fupd
        else:
            try:
                fx_fut.cancel()
            except Exception:
                pass
        return jsonify(data)
    finally:
        try:
            pool.shutdown(wait=False)
        except Exception:
            pass


@app.get("/api/v8d")
def v8d_endpoint():
    return jsonify(models_payload())


@app.get("/api/insights")
def insights():
    return jsonify(insights_payload())


@app.get("/api/load")
def load():
    # 파생 지표(OKX 조회는 페이싱 때문에 최대 ~4.5초)와 청산벽(CoinBoss 1회 GET, 캐시 180초)은
    # 나머지 수집과 동시에 시작해 기다리는 시간을 겹친다.
    deriv_pool, deriv_fut = None, None
    liq_fut = None
    fx_fut = None
    try:
        deriv_pool = ThreadPoolExecutor(max_workers=3)
        deriv_fut = deriv_pool.submit(deriv_flow_cached)
        liq_fut = deriv_pool.submit(liq_wall_cached)
        fx_fut = deriv_pool.submit(usd_krw_cached)
    except Exception:
        deriv_pool, deriv_fut, liq_fut, fx_fut = None, None, None, None
    try:
        latest_raw, src = load_repo_json("confluence_latest.json")
        bt_raw, _ = load_repo_json("confluence_backtest_v50.json")
        sh_raw, _ = load_repo_json("shadow_v6_usdt_latest.json")
        coins = {}
        if latest_raw:
            for k in ("BTC", "ETH"):
                if k in latest_raw:
                    coins[k] = summarize_coin(latest_raw[k])
        attach_bear_alarm(coins)
        # api/load은 열려 있는 화면이 계속 새로고침을 제안하지 않도록 안정적인 응답을 유지한다:
        # top10은 마감된 빗썸 일봉만 쓰고 한 KST 일에 한 번만 새로 읽으며, 실시간 현재가는
        # /api/live가 맡는다. 파생 지표는 120초 캐시라 한 주기 안에서는 같은 값이 내려간다.
        deriv_pre, deriv_ok = None, False
        if deriv_fut is not None:
            try:
                deriv_pre = deriv_fut.result(timeout=8.0)
                deriv_ok = True
            except Exception:
                deriv_ok = False                  # 8초 안에 안 오면 이번 응답에는 빠지고, 다음 요청이 캐시를 쓴다
        liq_pre, liq_ok = None, False
        if liq_fut is not None:
            try:
                liq_pre = liq_fut.result(timeout=5.5)
                liq_ok = True
            except Exception:
                liq_ok = False                    # 5초 타임아웃을 넘겨도 나머지 응답은 그대로 내려간다
        fx_pre, fx_ok = None, False
        if fx_fut is not None:
            try:
                fx_pre = fx_fut.result(timeout=4.5)
                fx_ok = True
            except Exception:
                fx_ok = False                     # 환율이 늦으면 직전 캐시/폴백으로 내려간다
        return jsonify(
            source=src,
            coins=coins,
            backtest=summarize_backtest(bt_raw),
            shadow=summarize_shadow(sh_raw),
            v7_e1=v7_payload(sh_raw),
            eth_funding_90d=summarize_funding((sh_raw or {}).get("eth_funding_90d")),
            top10=top10_payload(with_deriv=deriv_ok, deriv_override=deriv_pre,
                                with_liq=liq_ok, liq_override=liq_pre,
                                fx_override=(fx_pre if fx_ok else False)),
            external_gates=external_gates_payload(),
        )
    finally:
        if deriv_pool is not None:
            try:
                deriv_pool.shutdown(wait=False)
            except Exception:
                pass


@app.get("/api/live")
def live():
    # 파생 지표(OKX)와 청산벽(CoinBoss)은 동시에 시작해 티커 조회와 기다리는 시간을 겹친다.
    live_pool, deriv_fut, liq_fut, fx_fut = None, None, None, None
    try:
        live_pool = ThreadPoolExecutor(max_workers=3)
        deriv_fut = live_pool.submit(deriv_flow_cached)
        liq_fut = live_pool.submit(liq_wall_cached)
        fx_fut = live_pool.submit(usd_krw_cached)
    except Exception:
        live_pool, deriv_fut, liq_fut, fx_fut = None, None, None, None
    tickers = {}
    try:
        markets = ",".join("KRW-" + c for c, _l in TOP10_ASSETS)
        rows = fetch_json(f"https://api.bithumb.com/v1/ticker?markets={markets}", timeout=3)
        for r in rows:
            sym = r.get("market", "").replace("KRW-", "")
            tickers[sym] = {
                "price": round(float(r["trade_price"])),
                "change_rate": round(float(r.get("signed_change_rate", 0)) * 100, 2),
                # acc_trade_volume = KST 달력일(00:00~) 누적 거래량(폴백 전용),
                # acc_trade_volume_24h = 최근 24시간 누적 거래량 — 종목 마감 시각 일봉 평균과 같은 기준
                "acc_volume": _num(r.get("acc_trade_volume"), 4),
                "acc_volume_24h": _num(r.get("acc_trade_volume_24h"), 4),
            }
    except Exception:
        pass

    latest_raw, src = load_repo_json("confluence_latest.json")
    sh_raw, _ = load_repo_json("shadow_v6_usdt_latest.json")
    coins = {}
    if latest_raw:
        for k in ("BTC", "ETH"):
            if k in latest_raw:
                coins[k] = summarize_coin(latest_raw[k])
    attach_bear_alarm(coins)

    try:
        deriv_pre, deriv_ok = None, False
        if deriv_fut is not None:
            try:
                deriv_pre = deriv_fut.result(timeout=8.0)
                deriv_ok = True
            except Exception:
                deriv_ok = False
        liq_pre, liq_ok = None, False
        if liq_fut is not None:
            try:
                liq_pre = liq_fut.result(timeout=5.5)
                liq_ok = True
            except Exception:
                liq_ok = False
        fx_pre, fx_ok = None, False
        if fx_fut is not None:
            try:
                fx_pre = fx_fut.result(timeout=4.5)
                fx_ok = True
            except Exception:
                fx_ok = False
        top10 = (top10_payload(tickers, with_deriv=deriv_ok, deriv_override=deriv_pre,
                               with_liq=liq_ok, liq_override=liq_pre,
                               fx_override=(fx_pre if fx_ok else False))
                 if live_pool is not None else top10_payload(tickers))
        return jsonify(
            source=src,
            tickers=tickers,
            coins=coins,
            shadow=summarize_shadow(sh_raw),
            v7_e1=v7_payload(sh_raw),
            eth_funding_90d=summarize_funding((sh_raw or {}).get("eth_funding_90d")),
            top10=top10,
            external_gates=external_gates_payload(),
        )
    finally:
        if live_pool is not None:
            try:
                live_pool.shutdown(wait=False)
            except Exception:
                pass
