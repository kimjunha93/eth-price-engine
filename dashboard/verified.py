"""Isolated V7 dashboard. Run from dashboard/ with flask --app verified run."""

import json
import logging
import math
import os
import statistics
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode

from flask import Flask, jsonify, send_from_directory
import app as v7

app = Flask(__name__, static_folder=None)
KST = timezone(timedelta(hours=9))
DAY = timedelta(days=1)
LOCK = threading.Lock()
CACHE = Path(os.getenv("DATA_DIR", app.instance_path)) / "verified-v1"
ASSETS = dict(v7.TOP10_ASSETS)


def boundary(c):
    """Next close must strictly exceed both cutoffs. Wilder RSI > 50 iff G > L."""
    delta = [b - a for a, b in zip(c, c[1:])]
    diff = sum(delta[:14]) / 14
    for d in delta[14:]:
        diff = (13 * diff + d) / 14
    return max(sum(c[-19:]) / 19, c[-1] - 13 * diff)


def ratio(entry, exit_price, fee, slip):
    if not (0 <= fee < 1 and 0 <= slip < 1):
        raise ValueError("invalid costs")
    return exit_price * (1 - slip) * (1 - fee) / (entry * (1 + slip) * (1 + fee))


def rate(rets):
    n = len(rets)
    wins = sum(x > 0 for x in rets)
    result = dict(n=n, wins=wins, pct=None, interval=None)
    if n:
        p, z = wins / n, 1.959964
        mid = p + z * z / (2 * n)
        half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
        result.update(
            pct=round(100 * p, 1),
            interval=[
                round(100 * x / (1 + z * z / n), 1) for x in (mid - half, mid + half)
            ],
        )
    return result


def distress(sym, bars):
    c = [r[2] for r in bars]
    hits = []
    for i in range(199, len(c)):
        window = c[i - 199 : i + 1]
        mean = sum(window) / 200
        limit = (
            mean * 0.65
            if sym == "BTC"
            else mean - 2 * math.sqrt(sum((x - mean) ** 2 for x in window) / 199)
        )
        if c[i] <= limit:
            hits.append(i)
    chosen, prev = [], -2
    for i in hits:
        if i > prev + 1 and (not chosen or i - chosen[-1] > 60):
            chosen.append(i)
        prev = i
    changes = [c[i + 60] / c[i] - 1 for i in chosen if i + 60 < len(c)]
    return dict(
        active=len(c) - 1 in hits, pending=len(chosen) - len(changes), **rate(changes)
    )


def analogs(btc, eth):
    if [r[0] for r in btc] != [r[0] for r in eth]:
        raise ValueError("calendar mismatch")
    prep = [v7._joint_coin_prep(b, 60) for b in (btc, eth)]
    candidates = []
    # 20 warm-up bars, 60 features, 60 outcomes, then the current 60.
    for i in range(20, len(btc) - 180 + 1):
        if btc[i][0] < v7.FRACTAL_FROM:
            continue
        metrics = [v7._joint_coin_window(p, i, 60) for p in prep]
        if any(m["vol_sim"] is None for m in metrics):
            continue
        score = v7._joint_combine(*metrics)[0]
        candidates.append((score, i))
    selected = []
    for score, i in sorted(candidates, reverse=True):
        if all(abs(i - j) >= 120 for _, j in selected):
            selected.append((score, i))
        if len(selected) == 3:
            break
    return [
        dict(
            start=btc[i][0],
            end=btc[i + 59][0],
            similarity=round(score, 1),
            **{
                s: round(100 * (b[i + 119][2] / b[i + 59][2] - 1), 2)
                for s, b in zip(("BTC", "ETH"), (btc, eth))
            }
        )
        for score, i in selected
    ]


def simulate(bars, start, fee=0.0004, slip=0.0005, same=False, signals=None):
    """Flat start. Execution quote at index i belongs to day i. Mark at close."""
    sig = (
        signals
        if signals is not None
        else v7.v7_signal_series([(r[0], r[2]) for r in bars])
    )
    cash, qty, peak, draw = 1.0, 0.0, 1.0, 0.0
    trades, last_exit, wait = [], None, None
    for i in range(start, len(bars)):
        _, price, close = bars[i][:3]
        target = sig[i if same else i - 1]
        if same:
            price = close
        if target == "LONG" and not qty:
            entry = price
            qty = cash / (price * (1 + slip) * (1 + fee))
            cash = 0.0
            wait = i - last_exit if last_exit is not None else None
        elif target == "CASH" and qty:
            cash = qty * price * (1 - slip) * (1 - fee)
            qty = 0.0
            last_exit = i
            trades.append((wait, ratio(entry, price, fee, slip) - 1))
        value = cash + qty * close
        peak = max(peak, value)
        draw = max(draw, 1 - value / peak)
    return dict(
        cagr=round(100 * (value ** (365.25 / (len(bars) - start)) - 1), 2),
        mdd=round(draw * 100, 2),
        trades=len(trades),
        open=bool(qty),
        buckets={
            label: rate([r for d, r in trades if d is not None and lo <= d <= hi])
            for _, label, lo, hi in v7.CASH_BUCKETS
        },
    )


def validate(rows, count, now):
    if len(rows) != count:
        raise ValueError("short history")
    end = datetime.fromisoformat(rows[-1][0])
    if (
        end.hour not in (0, 9)
        or end.tzinfo != KST
        or end != end.replace(minute=0, second=0, microsecond=0)
    ):
        raise ValueError("unexpected boundary")
    if not end + DAY <= now < end + 2 * DAY:
        raise ValueError("stale or unfinished")
    for i, (stamp, o, c, h, low, vol) in enumerate(rows):
        if datetime.fromisoformat(stamp) != end - (count - 1 - i) * DAY:
            raise ValueError("gap")
        if not all(math.isfinite(x) and x > 0 for x in (o, c, h, low, vol)):
            raise ValueError("invalid price or volume")
        if not low <= min(o, c) <= max(o, c) <= h:
            raise ValueError("invalid OHLC")
    return rows


def page(params):
    for attempt in range(3):
        try:
            data = v7.fetch_json(
                v7.BITHUMB_DAYS_API + "?" + urlencode(params), timeout=4
            )
            if not isinstance(data, list) or not data:
                raise ValueError("no candles")
            return data
        except (OSError, ValueError) as exc:
            if isinstance(exc, HTTPError) and exc.code < 500 and exc.code != 429:
                raise
            if attempt == 2:
                raise
            time.sleep(0.5 * 2**attempt)


def history(sym, now):
    count = 2200 if sym in ("BTC", "ETH") else 399
    path = CACHE / (sym + ".json")
    try:
        cached = json.loads(path.read_text())
        if cached["market"] == "KRW-" + sym:
            return validate(cached["bars"], count, now)
    except (OSError, KeyError, TypeError, ValueError, IndexError, OverflowError):
        pass
    params = dict(market="KRW-" + sym, count=200)
    records = {}
    for _ in range(count // 199 + 2):
        raw = page(params)
        before = len(records)
        for row in raw:
            if row["market"] != params["market"]:
                raise ValueError("market mismatch")
            k = datetime.fromisoformat(row["candle_date_time_kst"])
            u = datetime.fromisoformat(row["candle_date_time_utc"])
            k = k.replace(tzinfo=KST) if k.tzinfo is None else k
            u = u.replace(tzinfo=timezone.utc) if u.tzinfo is None else u
            if k != u or k.tzinfo != KST:
                raise ValueError("clock mismatch")
            if k + DAY <= now:
                bar = [k.isoformat()] + [
                    float(row[key])
                    for key in (
                        "opening_price",
                        "trade_price",
                        "high_price",
                        "low_price",
                        "candle_acc_trade_volume",
                    )
                ]
                if records.setdefault(k, bar) != bar:
                    raise ValueError("inconsistent candles")
        if len(records) >= count:
            break
        if len(records) == before:
            raise ValueError("pagination stalled")
        params["to"] = min(records).strftime("%Y-%m-%dT%H:%M:%S")
        time.sleep(0.12)
    rows = validate([records[d] for d in sorted(records)[-count:]], count, now)
    tmp = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as f:
            tmp = Path(f.name)
            json.dump(dict(market=params["market"], bars=rows), f, allow_nan=False)
        os.replace(tmp, path)
    except OSError:
        logging.exception("cache write failed")
    finally:
        if tmp:
            tmp.unlink(missing_ok=True)
    return rows


def card(sym, bars):
    c = [r[2] for r in bars]
    signals = v7.v7_signal_series([(r[0], r[2]) for r in bars])
    end = datetime.fromisoformat(bars[-1][0]) + DAY
    item = dict(
        sym=sym,
        close=c[-1],
        signal=signals[-1],
        previous=signals[-2],
        cutoff=boundary(c),
        closed=end.isoformat(),
        expires=(end + DAY).isoformat(),
        bear=v7.bear_alarm_from_rows([(r[0][:10], r[2]) for r in bars], "bithumb"),
    )
    if sym in ("BTC", "ETH"):
        item.update(
            distress=distress(sym, bars),
            stats=simulate(bars, 200),
            first=bars[0][0][:10],
        )
    return item


@app.get("/")
def home():
    return send_from_directory(app.root_path, "verified.html")


@app.get("/api/verified")
def api():
    if not LOCK.acquire(blocking=False):
        return jsonify(error="busy"), 503
    try:
        rows, cards, failed, matches = {}, [], [], []
        now = datetime.now(KST)
        with ThreadPoolExecutor(max_workers=3) as pool:
            jobs = {s: pool.submit(history, s, now) for s in ASSETS}
            for s, job in jobs.items():
                try:
                    bars = job.result()
                    cards.append(card(s, bars))
                    rows[s] = bars
                except Exception:
                    logging.exception("data withheld %s", s)
                    failed.append(s)
        if "BTC" in rows and "ETH" in rows:
            try:
                matches = analogs(rows["BTC"], rows["ETH"])
            except Exception:
                logging.exception("analogs withheld")
        if len({c["closed"] for c in cards}) > 1 or any(
            datetime.fromisoformat(c["expires"]) <= datetime.now(KST) for c in cards
        ):
            return jsonify(error="mixed or expired sessions"), 503
        log_error = False
        if cards:
            try:
                record(cards, matches, datetime.now(KST))
            except Exception:
                logging.exception("snapshot unavailable")
                log_error = True
        return jsonify(
            cards=cards, failed=failed, matches=matches, log_error=log_error
        ), (200 if cards else 503)
    finally:
        LOCK.release()


@app.after_request
def prevent_stale(response):
    response.headers["Cache-Control"] = "no-store"
    return response


def record(cards, matches, now):
    """Archive the first observation per asset/session. Never backdate missed calls."""
    import sqlite3
    from contextlib import closing

    CACHE.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(CACHE / "forward.sqlite3")) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS observations (
        symbol TEXT, closed TEXT, observed TEXT, payload TEXT,
        PRIMARY KEY (symbol,closed))""")
        for item in cards:
            db.execute(
                "INSERT OR IGNORE INTO observations VALUES (?,?,?,?)",
                (
                    item["sym"],
                    item["closed"],
                    now.isoformat(),
                    json.dumps(item, allow_nan=False),
                ),
            )
        if matches:
            db.execute(
                "INSERT OR IGNORE INTO observations VALUES (?,?,?,?)",
                (
                    "PAIR",
                    cards[0]["closed"],
                    now.isoformat(),
                    json.dumps(matches, allow_nan=False),
                ),
            )


@app.cli.command("snapshot")
def snapshot():
    """Capture on demand or via an external timer."""
    with app.test_client() as client:
        response = client.get("/api/verified")
        if (
            response.status_code != 200
            or response.json["failed"]
            or response.json["log_error"]
        ):
            raise RuntimeError("incomplete snapshot")
        print(response.json["cards"][0]["closed"])
