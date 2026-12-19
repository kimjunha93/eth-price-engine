#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Bithumb 1h candles, anchor-parallel fetch (resumable per coin cache)."""
import csv
import json
import os
import sys
import time
import urllib.request
import urllib.error
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(BASE, "data")
CACHE = os.path.join(DATA, "cache")
LAST_COMPLETE_DAY = "2026-12-18"
UA = {"User-Agent": "v7-deep-audit/1.0 (research; public market data)"}


def get_json(url, tries=5, timeout=15):
    for k in range(tries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code in (400, 404):
                return []
            time.sleep(1.0 * (k + 1))
        except Exception:
            time.sleep(0.8 * (k + 1))
    return None


def first_days():
    """first daily date per coin from the fetched bithumb daily csv."""
    out = {}
    with open(os.path.join(DATA, "bithumb_daily.csv"), encoding="utf-8") as f:
        for r in csv.DictReader(f):
            out.setdefault(r["coin"], r["date"])
    return out


def anchor_list(first_day):
    start = datetime.strptime(first_day, "%Y-%m-%d")
    end = datetime(2026, 12, 19, 9, 0)
    anchors = []
    t = start + timedelta(hours=8)  # first hourly candle page may trail the listing
    while t < end:
        anchors.append(t)
        t += timedelta(hours=195)
    # last page: from now backwards too
    anchors.append(end - timedelta(hours=1))
    return anchors


def worker(args):
    coin, anchor_kst = args
    to_utc = (anchor_kst - timedelta(hours=9)).strftime("%Y-%m-%dT%H:%M:%S")
    url = f"https://api.bithumb.com/v1/candles/minutes/60?market=KRW-{coin}&count=200&to={to_utc}"
    raw = get_json(url)
    if raw is None:
        return coin, None
    out = []
    for c in raw:
        ts = c["candle_date_time_kst"]
        if ts[:10] > LAST_COMPLETE_DAY:
            continue
        out.append([ts, float(c["opening_price"]), float(c["high_price"]), float(c["low_price"]),
                    float(c["trade_price"]), float(c.get("candle_acc_trade_volume") or 0),
                    float(c.get("candle_acc_trade_price") or 0)])
    return coin, out


def main():
    workers = int(sys.argv[1]) if len(sys.argv) > 1 else 10
    budget = float(sys.argv[2]) if len(sys.argv) > 2 else 260
    t0 = time.time()
    fd = first_days()
    coins = [c for c in ["BTC", "ETH", "XRP", "SOL", "DOGE", "ADA", "AVAX", "LINK", "TRX", "BCH"]]
    jobs = []
    state = {}
    for coin in coins:
        p = os.path.join(CACHE, f"1h_{coin}.json")
        if os.path.exists(p):
            st = json.load(open(p))
            if st.get("complete"):
                state[coin] = st
                continue
        else:
            st = {"rows": {}, "complete": False}
        state[coin] = st
        anchors = anchor_list(fd[coin])
        for a in anchors:
            s = a.strftime("%Y-%m-%dT%H:%M")
            if s not in st["rows"]:
                jobs.append((coin, a))
    # represent fetched anchors; store anchor markers in a temp keys dict under "_anchors"
    print(f"jobs={len(jobs)}", flush=True)
    done = 0
    failed = 0
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = []
        it = iter(jobs)
        # stream submission limited to 4*workers in flight
        pending = []

        def submit_more():
            nonlocal pending
            while len(pending) < workers * 4:
                try:
                    j = next(it)
                except StopIteration:
                    break
                pending.append(ex.submit(worker, j))

        submit_more()
        while pending:
            if time.time() - t0 > budget:
                break
            fut = pending.pop(0)
            try:
                coin, out = fut.result()
            except Exception as e:
                failed += 1
                continue
            submit_more()
            if out is None:
                failed += 1
                continue
            done += 1
            st = state[coin]
            for r in out:
                st["rows"][r[0]] = r
            if done % 150 == 0:
                for cn in coins:
                    json.dump(state[cn], open(os.path.join(CACHE, f"1h_{cn}.json"), "w"))
            # record covered range
            st.setdefault("ranges", []).append([out[0][0], out[-1][0]] if out else None)
        for f in pending:
            f.cancel()
    for coin in coins:
        st = state[coin]
        # completeness check: union of ranges covers [first_hour, last_hour] without gaps > 2h
        ts = sorted(st["rows"].keys())
        if ts:
            d0 = datetime.strptime(fd[coin], "%Y-%m-%d")
            have_first = datetime.strptime(ts[0][:16], "%Y-%m-%dT%H:%M")
            gaps = 0
            for i in range(1, len(ts)):
                a = datetime.strptime(ts[i - 1][:16], "%Y-%m-%dT%H:%M")
                b = datetime.strptime(ts[i][:16], "%Y-%m-%dT%H:%M")
                if (b - a) > timedelta(hours=2):
                    gaps += 1
            st["complete"] = (have_first - d0).total_seconds() < 36 * 3600 and ts[-1][:10] >= "2026-12-17" and gaps == 0
            st["gaps"] = gaps
        json.dump(st, open(os.path.join(CACHE, f"1h_{coin}.json"), "w"))
        print(coin, "rows", len(ts), "first", ts[0] if ts else None, "last", ts[-1] if ts else None,
              "complete", st.get("complete"), "gaps", st.get("gaps"), flush=True)
    print(f"done={done} failed={failed} elapsed={time.time()-t0:.0f}s", flush=True)


if __name__ == "__main__":
    main()
