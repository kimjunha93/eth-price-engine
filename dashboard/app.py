import json
import os
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from flask import Flask, jsonify

app = Flask(__name__)

GITHUB_BASE = "https://raw.githubusercontent.com/kimjunha93/eth-price-engine/main/market-data-v42"
LOCAL_BASE = "/workspace/eth-price-engine/market-data-v42"
BINANCE_KLINES = "https://data-api.binance.vision/api/v3/klines"
UPBIT_CANDLES = "https://api.upbit.com/v1/candles/days"
DATA_DIR = os.environ.get("DATA_DIR") or os.path.dirname(os.path.abspath(__file__))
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
    now_ms = datetime.now(timezone.utc).timestamp() * 1000
    rows = []
    for k in raw:
        if int(k[6]) >= now_ms:
            continue  # bar still forming, the engine drops it too
        day = datetime.fromtimestamp(int(k[0]) / 1000, timezone.utc).date().isoformat()
        rows.append((day, float(k[4])))
    return rows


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


# ------------------------------------------- 분산 자산 시그널 (나스닥 100 · 금)
# 코인과 같은 V7 규칙(종가 > 20일선 그리고 RSI14 > 50 → 보유, 하나라도 깨지면 현금)을
# 미국 ETF QQQ(나스닥 100)·GLD(금)에 그대로 적용한다. 데이터는 Yahoo Finance 공개 chart
# API의 일봉 종가(분할 조정, 배당 미반영)이고, 아직 끝나지 않은 장중 봉은 버린다.

TRADFI_CACHE = os.path.join(DATA_DIR, "tradfi_v7_cache.json")
TRADFI_LIVE_CACHE = os.path.join(DATA_DIR, "tradfi_live_cache.json")
TRADFI_SCHEMA = 2          # 2 = 2y bars, SMA50/200 + 하락경보 + 30거래일 흐름 + 실시간 현재가
TRADFI_TTL_SEC = 3600
TRADFI_LIVE_TTL_SEC = 45   # 실시간 현재가만 따로, 새로고침이 반복돼도 야후는 45초에 한 번
TRADFI_DAYS = 760          # 약 2년 (≥500거래일) — SMA200과 30거래일 리본에 필요
TRADFI_MIN_BARS = 60
TRADFI_ASSETS = (("QQQ", "나스닥 100"), ("GLD", "금"))
YAHOO_CHART = ("https://query1.finance.yahoo.com/v8/finance/chart/%s"
               "?period1=%d&period2=%d&interval=1d")


def yahoo_daily_closes(symbol, days=TRADFI_DAYS, timeout=4):
    """Yahoo 일봉 종가 중 마감이 끝난 봉만 [(YYYY-MM-DD, close)] 로 돌려준다.

    마지막 봉이 오늘 장중 봉이면(세션 종료 시각이 아직 지나지 않았으면) 버린다.
    Yahoo가 marketState를 비워 두는 경우가 있어 시각 비교를 기본으로 하고,
    currentTradingPeriod.regular.end가 그 봉의 세션이면 그 종료 시각(조기 마감 포함)을 쓴다.
    """
    t2 = int(datetime.now(timezone.utc).timestamp())
    t1 = t2 - days * 86400
    chart = fetch_json(YAHOO_CHART % (symbol, t1, t2), timeout=timeout)["chart"]["result"][0]
    meta = chart.get("meta") or {}
    off = int(meta.get("gmtoffset") or 0)
    reg_end = ((meta.get("currentTradingPeriod") or {}).get("regular") or {}).get("end")
    quotes = ((chart.get("indicators") or {}).get("quote") or [{}])[0]
    closes = quotes.get("close") or []
    now = datetime.now(timezone.utc).timestamp()
    rows = []
    for i, t in enumerate(chart.get("timestamp") or []):
        if i >= len(closes) or closes[i] is None:
            continue
        day = datetime.fromtimestamp(t + off, timezone.utc).date()
        if reg_end and datetime.fromtimestamp(reg_end + off, timezone.utc).date() == day:
            session_end = int(reg_end)
        else:
            session_end = int(datetime.combine(day, datetime.min.time())
                              .replace(tzinfo=timezone.utc).timestamp()) + 16 * 3600 - off
        if now < session_end:
            continue  # 장중 미마감 봉 → 마감된 전일 봉까지만
        rows.append((day.isoformat(), float(closes[i])))
    return rows, meta


def _yahoo_prev_close(closes, live):
    """실시간가의 전일 종가: 마지막 확정 봉이 지금 사는 세션이면 그 전 봉."""
    if not closes:
        return None
    if len(closes) >= 2 and live and abs(live / closes[-1] - 1) < 0.01:
        return closes[-2]
    return closes[-1]


def _yahoo_live_fields(meta, closes, source="yahoo_regularMarketPrice"):
    """Yahoo 메타의 실시간(최근 거래) 가격 → live_price / live_change_pct / live_as_of.

    meta.regularMarketPrice가 없으면 None을 돌려주고, 부르는 쪽이 마감 종가로 대신한다.
    """
    live = _num(meta.get("regularMarketPrice"), 2)
    if live is None:
        return {"live_price": None, "live_change_pct": None, "live_as_of": None,
                "live_source": "unavailable"}
    prev = _yahoo_prev_close(closes, live)
    stamps = meta.get("regularMarketTime")
    as_of = None
    try:
        if stamps:
            as_of = datetime.fromtimestamp(int(stamps), timezone.utc).isoformat(timespec="seconds")
    except Exception:
        as_of = None
    return {
        "live_price": round(live, 2),
        "live_change_pct": _num((live / prev - 1) * 100, 2) if prev else None,
        "live_as_of": as_of,
        "live_source": source,
    }


def tradfi_v7_one(symbol, label, timeout=4):
    """QQQ·GLD 한 종목: 확정 일봉 약 2년치로 V7 상태·30거래일 흐름·200일선 경보·현재가.

    모든 계산은 마감이 끝난 일봉만 쓰고(장중 미마감 봉 제외), 현재가는 따로 live_price로
    같이 내려보낸다. 신호·경보는 언제나 마감 종가 기준이다.
    """
    rows, meta = yahoo_daily_closes(symbol, timeout=timeout)
    if len(rows) < TRADFI_MIN_BARS:
        raise RuntimeError("only %d daily bars" % len(rows))
    days = [r[0] for r in rows]
    closes = [r[1] for r in rows]
    m20 = sma_series(closes, 20)
    r14 = rsi_series(closes, 14)
    if m20[-1] is None or r14[-1] is None:
        raise RuntimeError("not enough history for SMA20/RSI14")
    sig = [("LONG" if m20[i] is not None and r14[i] is not None
            and closes[i] > m20[i] and r14[i] > 50 else "CASH") for i in range(len(closes))]
    streak = 0
    for s in reversed(sig):
        if s == sig[-1]:
            streak += 1
        else:
            break
    longs = sum(1 for s in sig if s == "LONG")
    prev_signal = sig[-2] if len(sig) > 1 else None

    # 하락장 경보 — 코인과 같은 로직을 야후 일봉에 그대로 (SMA50·SMA200·데드크로스).
    try:
        bear = bear_alarm_from_rows(rows, source="yahoo_daily")
    except Exception as exc:
        bear = {"as_of": days[-1], "close": round(closes[-1], 2),
                "bear_alarm_level": None, "source": "unavailable",
                "error": type(exc).__name__}

    live = _yahoo_live_fields(meta, closes)
    out = {
        "symbol": symbol,
        "label": label,
        "close": round(closes[-1], 2),
        "close_date": days[-1],
        "sma20": round(m20[-1], 2),
        "dist_sma20_pct": round((closes[-1] / m20[-1] - 1) * 100, 2),
        "rsi14": round(r14[-1], 1),
        "signal": sig[-1],
        "streak_days": streak,
        "since_date": days[len(days) - streak] if 0 < streak < len(days) else None,
        "prev_signal": prev_signal,
        "action": v7_action(prev_signal, sig[-1]),
        "as_of": days[-1],
        "bars": len(days),
        "long_share_pct": round(100.0 * longs / len(days), 1),
        "long_name": meta.get("longName") or meta.get("shortName") or symbol,
        "currency": meta.get("currency") or "USD",
        "recent_30d": [{"date": days[i], "signal": sig[i]}
                       for i in range(max(0, len(days) - 30), len(days))],
        "bear_alarm": bear,
        "source": "yahoo_daily",
    }
    out.update(live)
    if out.get("live_price") is None:
        # 실시간가를 못 받았을 때는 화면이 비지 않도록 마감 종가로 대신한다.
        out["live_price"] = out["close"]
        out["live_change_pct"] = None
        out["live_source"] = "close_fallback"
    return out


def yahoo_live_quote(symbol, timeout=4):
    """한 종목의 실시간(최근 거래) 가격만 가볍게 — 5~7일 일봉 + 메타."""
    t2 = int(datetime.now(timezone.utc).timestamp())
    t1 = t2 - 7 * 86400
    chart = fetch_json(YAHOO_CHART % (symbol, t1, t2), timeout=timeout)["chart"]["result"][0]
    meta = chart.get("meta") or {}
    quotes = ((chart.get("indicators") or {}).get("quote") or [{}])[0]
    closes = [float(c) for c in (quotes.get("close") or []) if c is not None]
    fields = _yahoo_live_fields(meta, closes, source="yahoo_live")
    if fields.get("live_price") is None:
        raise RuntimeError("no regularMarketPrice")
    fields["live_checked"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    return fields


def _read_tradfi_live_cache():
    try:
        with open(TRADFI_LIVE_CACHE, "r", encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:
        return {}


def tradfi_live_quotes():
    """QQQ·GLD 실시간 현재가 — 45초 캐시. 실패한 종목은 빼고 돌려준다(화면은 종가 유지)."""
    cached = _read_tradfi_live_cache()
    age = _tradfi_age_sec(cached)
    if age is not None and 0 <= age < TRADFI_LIVE_TTL_SEC and cached.get("quotes"):
        return cached["quotes"]

    fresh, got_any = {}, False
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = {sym: pool.submit(yahoo_live_quote, sym) for sym, _ in TRADFI_ASSETS}
        for sym, fut in futures.items():
            try:
                fresh[sym] = fut.result()
                got_any = True
            except Exception:
                prev = (cached.get("quotes") or {}).get(sym)
                if prev:
                    fresh[sym] = prev
    if got_any:
        try:
            os.makedirs(DATA_DIR, exist_ok=True)
            tmp = TRADFI_LIVE_CACHE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                           "quotes": fresh}, f)
            os.replace(tmp, TRADFI_LIVE_CACHE)
        except Exception:
            pass
    return fresh


def attach_tradfi_live(tradfi, tradfi_meta):
    """tradfi 세트에 실시간 현재가를 얹는다 — 실패한 종목은 마감 종가로 대신."""
    quotes = tradfi_live_quotes()
    merged = {}
    for sym, t in (tradfi or {}).items():
        row = dict(t)
        q = quotes.get(sym) or {}
        if q.get("live_price") is not None:
            row.update(q)
        if row.get("live_price") is None and row.get("close") is not None:
            row["live_price"] = row["close"]
            row["live_source"] = "close_fallback"
        merged[sym] = row
    meta = dict(tradfi_meta or {})
    if quotes:
        meta["live"] = "yahoo_live"
    return merged, meta


def _read_tradfi_cache():
    try:
        with open(TRADFI_CACHE, "r", encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:
        return {}


def _tradfi_age_sec(cached):
    try:
        at = datetime.fromisoformat(cached.get("fetched_at"))
        if at.tzinfo is None:
            at = at.replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - at).total_seconds()
    except Exception:
        return None


def _write_tradfi_cache(assets):
    fetched_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        tmp = TRADFI_CACHE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"schema": TRADFI_SCHEMA, "fetched_at": fetched_at, "assets": assets},
                      f, ensure_ascii=False)
        os.replace(tmp, TRADFI_CACHE)
        return fetched_at, True
    except Exception:
        return fetched_at, False


def tradfi_v7_cached():
    """QQQ·GLD V7 세트 — 한 시간 캐시, 읽기 실패 시 지난 값을 stale로 그대로.

    돌려주는 두 번째 값은 캐시 상태이고, 매번 바뀌는 값(경과 초)은 넣지 않는다
    (`api/load`의 응답이 매번 달라지면 열려 있는 화면이 새로고침을 계속 제안한다).
    """
    cached = _read_tradfi_cache()
    assets = dict(cached.get("assets") or {})
    age = _tradfi_age_sec(cached)
    if (cached.get("schema") == TRADFI_SCHEMA and age is not None
            and 0 <= age < TRADFI_TTL_SEC and assets.get("QQQ") and assets.get("GLD")):
        return assets, {"cache": "fresh", "fetched_at": cached.get("fetched_at")}

    fresh, errors = {}, {}
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = {sym: pool.submit(tradfi_v7_one, sym, label) for sym, label in TRADFI_ASSETS}
        for sym, fut in futures.items():
            try:
                fresh[sym] = fut.result()
            except Exception as exc:
                errors[sym] = type(exc).__name__

    if not errors:
        fetched_at, wrote = _write_tradfi_cache(fresh)
        return fresh, {"cache": "refreshed" if wrote else "refreshed_uncached",
                       "fetched_at": fetched_at}

    for sym, label in TRADFI_ASSETS:
        if sym in fresh:
            continue
        if assets.get(sym):
            fresh[sym] = dict(assets[sym], stale=True)
        else:
            fresh[sym] = {"symbol": sym, "label": label, "signal": None,
                          "source": "unavailable", "error": errors.get(sym)}
    return fresh, {"cache": "stale", "fetched_at": cached.get("fetched_at"), "errors": errors}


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


@app.get("/api/load")
def load():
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
    # tradfi의 live_price는 한 시간 캐시를 만들 때 읽은 값 그대로 싣고, 실시간 현재가의
    # 최신화는 /api/live가 맡는다.
    tradfi, tradfi_meta = tradfi_v7_cached()
    return jsonify(
        source=src,
        coins=coins,
        backtest=summarize_backtest(bt_raw),
        shadow=summarize_shadow(sh_raw),
        v7_e1=v7_payload(sh_raw),
        eth_funding_90d=summarize_funding((sh_raw or {}).get("eth_funding_90d")),
        tradfi=tradfi,
        tradfi_meta=tradfi_meta,
    )


@app.get("/api/live")
def live():
    tickers = {}
    try:
        rows = fetch_json("https://api.upbit.com/v1/ticker?markets=KRW-BTC,KRW-ETH", timeout=3)
        for r in rows:
            sym = r.get("market", "").replace("KRW-", "")
            tickers[sym] = {
                "price": round(float(r["trade_price"])),
                "change_rate": round(float(r.get("signed_change_rate", 0)) * 100, 2),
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
    tradfi_raw, tradfi_meta = tradfi_v7_cached()
    tradfi, tradfi_meta = attach_tradfi_live(tradfi_raw, tradfi_meta)

    return jsonify(
        source=src,
        tickers=tickers,
        coins=coins,
        shadow=summarize_shadow(sh_raw),
        v7_e1=v7_payload(sh_raw),
        eth_funding_90d=summarize_funding((sh_raw or {}).get("eth_funding_90d")),
        tradfi=tradfi,
        tradfi_meta=tradfi_meta,
    )
