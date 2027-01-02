#!/usr/bin/env python3
"""Tests for the 72h scoring standardisation of shadow_logger.py (2027-01-02).

Standard = bear3y_oos_validation.py / bear3y_study.compute_trade / run_2022_stress.score_h1:
  - 1x isolated short, entry = signal-day (d) 00:00 UTC
  - hold EXACTLY 72h: 72 x 1H bars (indices 0..71), entry-day (d) high INCLUDED
  - SL +15%: first 1H high >= entry*1.15 -> exit at max(open, SL) (conservative gap fill)
  - else exit at 72h close = bars[71].close (= d+3 00:00 UTC)
  - daily fallback when 1H is unavailable: d, d+1, d+2 highs checked, else d+2 close (= exactly 72h)
  - fee 0.20% round trip

Covers:
  1. Pure 1H scoring: entry-day high >= entry*1.15 triggers SL; expiry at 72h (not 96h); gap fill.
  2. Daily fallback: entry-day (d) high triggers SL; exit at d+2 close (not d+3 close); missing day -> None.
  3. Maturity: 71h59m -> not scored; exactly 72h -> scored. Currency guard.
  4. Cross-check vs bear3y_results.json (263 trades · cached OKX 1H bars): 0 mismatches.
  5. Mocked main() end-to-end: matured open rows scored with 72h standard, existing fields intact.
  6. Optional live OKX history-candles 1H sanity check (--live).

No Nansen credits. No network unless --live is passed.
"""
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import contextlib
import io
from datetime import datetime, timedelta, timezone

LIVE = "--live" in sys.argv
HERE = os.path.dirname(os.path.abspath(__file__))
SPEC_PATH = os.path.join(HERE, "shadow_logger.py")


def load_logger():
    spec = importlib.util.spec_from_file_location("shadow_logger", SPEC_PATH)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def ms(dt):
    return int(dt.timestamp() * 1000)


def make_1h_bars(day_dt, closes=None, highs=None, opens=None):
    """72 x 1H bars starting at day_dt 00:00 UTC. [ts, o, hi, lo, c]."""
    start = ms(day_dt)
    bars = []
    for h in range(72):
        o = opens[h] if opens and opens[h] is not None else 100.0
        c = closes[h] if closes and closes[h] is not None else o
        hi = highs[h] if highs and highs[h] is not None else max(o, c)
        lo = min(o, c)
        bars.append([start + h * 3600 * 1000, o, hi, lo, c])
    return bars


sl = load_logger()
D0 = datetime(2027, 1, 1, tzinfo=timezone.utc)
NOW = D0 + timedelta(hours=100)
# 2027-01-02 v1.0: 펀딩 이력 기본 스텁(테스트는 네트워크 없이 · 개별 펀딩 테스트에서 덮어씀)
sl.get_okx_funding_events = lambda sym, start_ms, end_ms: None

# ---------- 1. pure 1H scoring ----------
# (a) entry-day high >= entry*1.15 triggers SL (old logger skipped day d entirely)
bar_hi = [None] * 72
bar_hi[3] = 115.0                         # exactly SL price on entry-day hour 3
bars = make_1h_bars(D0, highs=bar_hi)
sl.get_okx_1h_bars = lambda sym, date, hold_h=72: bars
row = {"date": "2027-01-01", "sym": "AAA", "entry_price": 100.0, "price_currency": "USDT", "status": "open"}
out = sl.score_open_row_72h(row, NOW)
assert out["status"] == "closed" and out["hit_sl"] is True and out["exit_h"] == 3, out
assert out["exit_price"] == 115.0 and out["exit_reason"] == "SL" and out["exit_source"] == "okx_1h", out
assert out["pnl_pct"] == -15.2 and out["exit_date"] == "2027-01-01", out

# entry-day high 114.99 (< SL) must NOT trigger; expiry at 72h close (bars[71].close), exit_date = d+3
bar_hi = [None] * 72
bar_hi[0] = 114.99
closes = [None] * 72
closes[71] = 90.0                        # 72h close -> short pnl +10% - 0.20
bars = make_1h_bars(D0, highs=bar_hi, closes=closes)
sl.get_okx_1h_bars = lambda sym, date, hold_h=72: bars
out = sl.score_open_row_72h(row, NOW)
assert out["hit_sl"] is False and out["exit_h"] == 72 and out["exit_reason"] == "EXPIRY", out
assert out["exit_price"] == 90.0 and out["exit_date"] == "2027-01-04", out     # 72h = d+3 00:00 UTC
assert out["pnl_pct"] == 9.8, out

# (b) exit occurs at 72h, not 96h: make d+3 (hours 72..95) crash hard — must be ignored
bars96 = bars + [[ms(D0) + h * 3600 * 1000, 80.0, 81.0, 10.0, 10.0] for h in range(72, 96)]
sl.get_okx_1h_bars = lambda sym, date, hold_h=72: bars96[:72]
out = sl.score_open_row_72h(row, NOW)
assert out["exit_h"] == 72 and out["exit_price"] == 90.0 and out["pnl_pct"] == 9.8, out

# (c) gap: bar opens above SL -> exit at open (conservative), not at SL price
opens = [100.0] * 72
opens[10], bar_hi = 118.0, [None] * 72
bars = make_1h_bars(D0, opens=opens, highs=[118.5 if h == 10 else None for h in range(72)])
sl.get_okx_1h_bars = lambda sym, date, hold_h=72: bars
out = sl.score_open_row_72h(row, NOW)
assert out["hit_sl"] is True and out["exit_h"] == 10 and out["exit_price"] == 118.0, out
assert out["pnl_pct"] == round((1 - 118.0 / 100.0) * 100 - 0.20, 2), out

# SL hit in the last 1H bar (h=71) -> exit_h 71, still SL
bars = make_1h_bars(D0, highs=[115.5 if h == 71 else None for h in range(72)])
sl.get_okx_1h_bars = lambda sym, date, hold_h=72: bars
out = sl.score_open_row_72h(row, NOW)
assert out["hit_sl"] is True and out["exit_h"] == 71 and out["exit_price"] == 115.0, out
print("1H SCORING OK: entry-day SL hit, expiry at 72h (96h ignored), gap fill, last-bar SL")

# ---------- 1b. real funding integration (OKX funding-rate-history · short side: +rate = received) ----------
closes = [None] * 72
closes[71] = 90.0
exp_bars = make_1h_bars(D0, highs=[None] * 72, closes=closes)     # expiry at 90.0 -> net_ex = 9.8
sl.get_okx_1h_bars = lambda sym, date, hold_h=72: exp_bars
sl.get_okx_funding_events = lambda sym, start_ms, end_ms: [
    {"t": start_ms + 8 * 3600 * 1000, "rate": 0.0001},
    {"t": start_ms + 16 * 3600 * 1000, "rate": 0.0002},
]
out = sl.score_open_row_72h(row, NOW)
assert out["funding_source"] == "okx_public" and out["funding_events"] == 2, out
assert out["funding_pct"] == 0.03, out                                       # 0.0003 * 100
assert out["net_ex_funding_pct"] == 9.8, out
assert out["net_with_funding_pct"] == 9.83 and out["pnl_pct"] == 9.83, out   # funding included in pnl_pct
assert out["score_status"] == "SCORED", out
# negative funding rate = short pays -> subtracted
sl.get_okx_funding_events = lambda sym, start_ms, end_ms: [{"t": start_ms + 3600 * 1000, "rate": -0.0005}]
out = sl.score_open_row_72h(row, NOW)
assert out["funding_pct"] == -0.05 and out["pnl_pct"] == 9.75 and out["net_with_funding_pct"] == 9.75, out
# SL exit: funding window is [entry, exit_h) — events after the exit are not charged
sl_hit_bars = make_1h_bars(D0, highs=[115.0 if h == 3 else None for h in range(72)])
sl.get_okx_1h_bars = lambda sym, date, hold_h=72: sl_hit_bars
cap = {}
def fake_funding(sym, start_ms, end_ms):
    cap.update(sym=sym, start=start_ms, end=end_ms)
    return [{"t": start_ms, "rate": 0.0001}]
sl.get_okx_funding_events = fake_funding
out = sl.score_open_row_72h(row, NOW)
assert out["hit_sl"] is True and out["exit_h"] == 3, out
assert cap == {"sym": "AAA", "start": ms(D0), "end": ms(D0) + 3 * 3600 * 1000}, cap
assert out["funding_pct"] == 0.01 and out["pnl_pct"] == -15.19, out          # -15.2 + 0.01
# unavailable -> no fake fallback: net_with None, pnl_pct stays fee-only net
sl.get_okx_1h_bars = lambda sym, date, hold_h=72: exp_bars
sl.get_okx_funding_events = lambda sym, start_ms, end_ms: None
out = sl.score_open_row_72h(row, NOW)
assert out["funding_source"] == "unavailable" and out["funding_pct"] is None and out["funding_events"] == 0, out
assert out["net_with_funding_pct"] is None and out["pnl_pct"] == out["net_ex_funding_pct"] == 9.8, out
# empty list on a non-empty window -> unavailable (never assume 0 funding)
sl.get_okx_funding_events = lambda sym, start_ms, end_ms: []
out = sl.score_open_row_72h(row, NOW)
assert out["funding_source"] == "unavailable" and out["net_with_funding_pct"] is None, out
# fetch_okx_funding_events unit test (mocked get_json · pagination · window filter · failure modes)
slf = load_logger()
start = ms(D0); end = start + 72 * 3600 * 1000; step = 8 * 3600 * 1000
all_ev = [{"fundingTime": str(start + k * step), "fundingRate": "0.0001"} for k in range(-2, 12)]
pages = []
def fake_get_f(url, timeout=12):
    pages.append(url)
    assert "funding-rate-history" in url and "instId=AAA-USDT-SWAP" in url, url
    after = int(url.split("after=")[1].split("&")[0])
    avail = [e for e in all_ev if int(e["fundingTime"]) < after]
    avail.sort(key=lambda e: -int(e["fundingTime"]))
    return {"code": "0", "data": avail[:3]}        # tiny pages force pagination
slf.get_json = fake_get_f
ev = slf.fetch_okx_funding_events("AAA-USDT-SWAP", start, end)
assert [e["t"] for e in ev] == [start + k * step for k in range(0, 9)], [e["t"] for e in ev]   # [start, end) only
assert len(pages) >= 3 and all(e["rate"] == 0.0001 for e in ev)
slf.get_json = lambda url, timeout=12: {"code": "500", "msg": "err"}
assert slf.fetch_okx_funding_events("AAA-USDT-SWAP", start, end) is None
def _raise_get(url, timeout=12):
    raise OSError("down")
slf.get_json = _raise_get
assert slf.fetch_okx_funding_events("AAA-USDT-SWAP", start, end) is None
slf.get_json = lambda url, timeout=12: {"code": "0", "data": []}
assert slf.fetch_okx_funding_events("AAA-USDT-SWAP", start, end) == []
sl.get_okx_funding_events = lambda sym, start_ms, end_ms: None
print("FUNDING OK: real OKX funding-rate-history summed into funding_pct/pnl_pct (short +received), window=[entry,exit), unavailable != 0")

# ---------- 2. missing/gapped 1H -> DATA_MISSING (daily fallback removed 2027-01-02 v1.0) ----------
sl.get_okx_funding_events = lambda sym, start_ms, end_ms: None
sl.get_okx_1h_bars = lambda sym, date, hold_h=72: []
def _no_daily(*a, **k):
    raise AssertionError("daily-candle fallback must never be used for scoring (pre-entry/post-expiry mixing)")
sl.get_okx_candles = _no_daily
out = sl.score_open_row_72h(row, NOW)
assert out is not None and out.get("score_status") == "DATA_MISSING", out
assert "status" not in out and "exit_price" not in out and "hit_sl" not in out and "pnl_pct" not in out, out
assert out.get("score_checked_at") == NOW.isoformat(), out
# 71 contiguous bars -> DATA_MISSING (not scored on incomplete window)
sl.get_okx_1h_bars = lambda sym, date, hold_h=72: make_1h_bars(D0)[:71]
out = sl.score_open_row_72h(row, NOW)
assert out.get("score_status") == "DATA_MISSING", out
# interior gap (72 bars, hour 10 missing + hour 72 appended) -> DATA_MISSING
_contig73 = make_1h_bars(D0) + [[ms(D0) + 72 * 3600 * 1000, 100.0, 100.0, 100.0, 100.0]]
gappy = [b for i, b in enumerate(_contig73) if i != 10]
assert len(gappy) == 72
sl.get_okx_1h_bars = lambda sym, date, hold_h=72: gappy
out = sl.score_open_row_72h(row, NOW)
assert out.get("score_status") == "DATA_MISSING", out
print("1H MISSING/GAP -> DATA_MISSING OK: no daily fallback (pre-entry/post-expiry mixing blocked); row stays open for retry")

# ---------- 3. maturity / guards ----------
sl.get_okx_1h_bars = lambda sym, date, hold_h=72: make_1h_bars(D0)
sl.get_okx_candles = lambda sym, limit=30: {}
assert sl.score_open_row_72h(row, D0 + timedelta(hours=71, minutes=59)) is None      # < 72h
o72 = sl.score_open_row_72h(row, D0 + timedelta(hours=72))                            # exactly 72h
assert o72 is not None and o72["exit_h"] == 72 and o72["exit_date"] == "2027-01-04"
assert sl.score_open_row_72h(dict(row, price_currency="KRW"), NOW) is None            # legacy KRW row
assert sl.score_open_row_72h(dict(row, entry_price=None), NOW) is None
assert sl.score_open_row_72h(dict(row, date="bad-date"), NOW) is None
print("GUARDS OK: 72h maturity boundary, KRW legacy skip, bad rows -> None")

# ---------- 4. cross-check vs bear3y_results.json (108d validation trades) ----------
res_path = os.path.join(HERE, "bear3y_results.json")
lev_dir = os.path.join(HERE, "leverage_cache", "1h")
ok_dir = os.path.join(HERE, "bear3y_cache", "1h")
trades = json.load(open(res_path, encoding="utf-8"))["trades"] if os.path.exists(res_path) else []
bar_cache = {}
for t in trades:
    key = (t["sym"], t["date"])
    if key in bar_cache:
        continue
    for base in (lev_dir, ok_dir):
        p = os.path.join(base, f"{t['sym']}_{t['date']}.json")
        if os.path.exists(p):
            d = json.load(open(p, encoding="utf-8"))
            if d.get("bars"):
                bar_cache[key] = d["bars"]
                break
sl.get_okx_1h_bars = lambda sym, date, hold_h=72: bar_cache.get((sym, date), [])[:72]
sl.get_okx_funding_events = lambda sym, start_ms, end_ms: None      # funding unavailable -> pnl_pct == net_ex_funding_pct
checked = mism = 0
bars_with_data = sum(1 for t in trades if len(bar_cache.get((t["sym"], t["date"])) or []) >= 72)
for t in trades:
    bars = bar_cache.get((t["sym"], t["date"]))
    if not bars or len(bars) < 72:
        continue
    row_t = {"date": t["date"], "sym": t["sym"], "entry_price": t["entry"], "price_currency": "USDT", "status": "open"}
    out = sl.score_open_row_72h(row_t, datetime.strptime(t["date"], "%Y-%m-%d").replace(tzinfo=timezone.utc) + timedelta(days=30))
    if out is None or out.get("score_status") == "DATA_MISSING":
        mism += 1
        continue
    ok = (out["hit_sl"] == t["hit_sl"] and out["exit_h"] == t["exit_h"]
          and abs(out["exit_price"] - t["exit_price"]) <= max(1e-8, abs(t["exit_price"]) * 1e-7)
          and out["pnl_pct"] == round(t["net_ex_funding_pct"], 2))
    if not ok:
        mism += 1
        print("MISMATCH", t["sym"], t["date"], out, {k: t[k] for k in ("hit_sl", "exit_h", "exit_price", "net_ex_funding_pct")})
    checked += 1
assert checked == bars_with_data, (checked, bars_with_data)
if checked == 0:
    print("BEAR3Y CROSS-CHECK SKIPPED: bear3y_results.json or its 1H cache not present (research git checkout)")
else:
    assert mism == 0, mism
    sl_hits = sum(1 for t in trades if t["hit_sl"])
    print(f"BEAR3Y CROSS-CHECK OK: {checked}/{len(trades)} trades identical (hit_sl/exit_h/exit_price/pnl, SL hits={sl_hits}, mismatches={mism})")

# ---------- 5. mocked main() end-to-end ----------
tmp = tempfile.mkdtemp(prefix="shadow_72h_")
try:
    sl2 = load_logger()
    sl2.LOG_PATH = os.path.join(tmp, "shadow_log.jsonl")
    sl2.SUMMARY_PATH = os.path.join(tmp, "shadow_summary.json")
    sl2.SNAPSHOT_PATH = os.path.join(tmp, "shadow_snapshot.json")
    sl2.UNIVERSE_PATH = os.path.join(HERE, "universe.json")

    # three matured open rows (entry date = 4 days before today) + one immature (yesterday)
    today = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    d_m = today - timedelta(days=4)          # matured (72h passed)
    d_d = d_m.strftime("%Y-%m-%d")
    d_imm = (today - timedelta(days=1)).strftime("%Y-%m-%d")
    base_rows = [
        {"date": d_d, "sym": "AAA", "group": "swap_only", "chain": "ethereum",
         "ex_inflow_usd": 500000.0, "ex_avg_usd": 100000.0, "ex_ratio": 5.0,
         "entry_price": 100.0, "sl_price": 115.0, "sl_pct": 15.0, "price_currency": "USDT",
         "inst_id": "AAA-USDT-SWAP", "exit_due": (d_m + timedelta(days=3)).strftime("%Y-%m-%d"),
         "entry_basis": "test", "status": "open", "tier": "HYP_A", "hyp_a_pass": True,
         "r24_prior_pct": -1.0, "r24_source": "test", "is_repeat_open": False},
        {"date": d_d, "sym": "BBB", "group": "swap_only", "chain": "ethereum",
         "ex_inflow_usd": 150000.0, "ex_avg_usd": 50000.0, "ex_ratio": 3.0,
         "entry_price": 100.0, "sl_price": 115.0, "sl_pct": 15.0, "price_currency": "USDT",
         "inst_id": "BBB-USDT-SWAP", "exit_due": (d_m + timedelta(days=3)).strftime("%Y-%m-%d"),
         "entry_basis": "test", "status": "open", "tier": "LEGACY_ONLY", "hyp_a_pass": False,
         "r24_prior_pct": -8.0, "r24_source": "test", "is_repeat_open": False},
        {"date": d_imm, "sym": "CCC", "group": "swap_only", "chain": "ethereum",
         "ex_inflow_usd": 150000.0, "ex_avg_usd": 50000.0, "ex_ratio": 3.0,
         "entry_price": 100.0, "sl_price": 115.0, "sl_pct": 15.0, "price_currency": "USDT",
         "inst_id": "CCC-USDT-SWAP", "exit_due": today.strftime("%Y-%m-%d"),
         "entry_basis": "test", "status": "open", "tier": "LEGACY_ONLY", "hyp_a_pass": False,
         "r24_prior_pct": -8.0, "r24_source": "test", "is_repeat_open": False},
        {"date": d_d, "sym": "DDD", "group": "swap_only", "chain": "ethereum",
         "ex_inflow_usd": 150000.0, "ex_avg_usd": 50000.0, "ex_ratio": 3.0,
         "entry_price": 100.0, "sl_price": 115.0, "sl_pct": 15.0, "price_currency": "USDT",
         "inst_id": "DDD-USDT-SWAP", "exit_due": (d_m + timedelta(days=3)).strftime("%Y-%m-%d"),
         "entry_basis": "test", "status": "open", "tier": "LEGACY_ONLY", "hyp_a_pass": False,
         "r24_prior_pct": -1.0, "r24_source": "test", "is_repeat_open": False},
    ]
    with open(sl2.LOG_PATH, "w", encoding="utf-8") as f:
        for r in base_rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    # AAA: 1H path, SL hit on entry day hour 5 (high 116)
    aaa_bars = make_1h_bars(d_m, highs=[116.0 if h == 5 else None for h in range(72)])
    # BBB: 1H path, no SL, expiry at 72h close 92.0 (net_ex 7.8)
    bbb_closes = [None] * 72
    bbb_closes[71] = 92.0
    bbb_bars = make_1h_bars(d_m, closes=bbb_closes, highs=[114.0 if h == 40 else None for h in range(72)])
    # DDD: no 1H bars on first run -> DATA_MISSING retry; available on second run (expiry close 95.0)
    ddd_closes = [None] * 72
    ddd_closes[71] = 95.0
    ddd_bars = make_1h_bars(d_m, closes=ddd_closes, highs=[None] * 72)

    def bars_first(sym, date, hold_h=72):
        if date != d_d:
            return []
        return aaa_bars if sym == "AAA" else (bbb_bars if sym == "BBB" else [])

    sl2.get_okx_1h_bars = bars_first
    sl2.get_okx_funding_events = lambda sym, start_ms, end_ms: None      # no network; pnl_pct = fee-only net
    sl2.get_btc_regime = lambda: (today.strftime("%Y-%m-%d"), 50000.0, 55000.0, False)   # BULL_OFF -> no scan
    sl2.nansen_req = lambda method, path, body=None: (200, {"credits_remaining": 4000})
    os.environ.pop("NANSEN_API_KEY", None)
    sys.argv = ["shadow_logger.py"]
    sl2._now_utc = lambda: today + timedelta(hours=1)   # deterministic >= 00:05 UTC (passes execution-time guard)
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        sl2.main()

    log2 = [json.loads(l) for l in open(sl2.LOG_PATH, encoding="utf-8") if l.strip()]
    summ2 = json.load(open(sl2.SUMMARY_PATH, encoding="utf-8"))
    by = {(r["date"], r["sym"]): r for r in log2}

    a = by[(d_d, "AAA")]
    assert a["status"] == "closed" and a["hit_sl"] is True and a["exit_h"] == 5 and a["exit_reason"] == "SL", a
    assert a["exit_price"] == 115.0 and a["pnl_pct"] == -15.2 and a["exit_source"] == "okx_1h", a
    assert a["exit_date"] == d_d and a["score_status"] == "SCORED", a
    assert a["funding_source"] == "unavailable" and a["net_with_funding_pct"] is None, a
    for k in ("ex_inflow_usd", "ex_avg_usd", "ex_ratio", "sl_price", "tier", "hyp_a_pass", "r24_prior_pct",
              "is_repeat_open", "entry_basis", "entry_price", "inst_id", "exit_due"):
        assert a[k] == base_rows[0][k], (k, a[k])

    b_ = by[(d_d, "BBB")]
    assert b_["status"] == "closed" and b_["hit_sl"] is False and b_["exit_h"] == 72, b_
    assert b_["exit_price"] == 92.0 and b_["exit_source"] == "okx_1h", b_
    assert b_["exit_date"] == (d_m + timedelta(days=3)).strftime("%Y-%m-%d"), b_      # 72h mark = d+3 00:00 UTC
    assert b_["pnl_pct"] == 7.8, b_                                                 # (1-92/100)*100 - 0.2

    c = by[(d_imm, "CCC")]
    assert c["status"] == "open" and "exit_price" not in c, c                        # not matured -> untouched

    d_row = by[(d_d, "DDD")]
    assert d_row["status"] == "open" and "exit_price" not in d_row and "hit_sl" not in d_row, d_row
    assert d_row["score_status"] == "DATA_MISSING" and "score_note" in d_row, d_row
    assert d_row["score_checked_at"] == (today + timedelta(hours=1)).isoformat(), d_row

    assert summ2["scored_today"] == 2 and summ2["open_count"] == 2 and summ2["closed_count"] == 2, summ2
    assert {r["sym"] for r in summ2["closed_rows"]} == {"AAA", "BBB"}
    assert summ2["win_rate_pct"] == 50.0 and summ2["avg_pnl_pct"] == round((-15.2 + 7.8) / 2, 2), summ2
    assert summ2["score_data_missing_today"] == 1, summ2
    assert [r["sym"] for r in summ2["score_data_missing_rows"]] == ["DDD"], summ2

    # next run: DDD 1H candles now available -> DATA_MISSING is retried and scored
    def bars_second(sym, date, hold_h=72):
        if date != d_d:
            return []
        return aaa_bars if sym == "AAA" else (bbb_bars if sym == "BBB" else (ddd_bars if sym == "DDD" else []))
    sl2.get_okx_1h_bars = bars_second
    sl2._now_utc = lambda: today + timedelta(hours=2)
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        sl2.main()
    log3 = [json.loads(l) for l in open(sl2.LOG_PATH, encoding="utf-8") if l.strip()]
    summ3 = json.load(open(sl2.SUMMARY_PATH, encoding="utf-8"))
    d3 = {(r["date"], r["sym"]): r for r in log3}[(d_d, "DDD")]
    assert d3["status"] == "closed" and d3["hit_sl"] is False and d3["exit_h"] == 72, d3
    assert d3["exit_price"] == 95.0 and d3["pnl_pct"] == 4.8 and d3["score_status"] == "SCORED", d3
    assert "score_note" not in d3, d3
    assert summ3["scored_today"] == 1 and summ3["open_count"] == 1 and summ3["score_data_missing_today"] == 0, summ3
    print("MOCKED MAIN OK: 1H SL/expiry scored, 1 immature untouched, 1H-missing -> DATA_MISSING kept open and retried/scored next run")
finally:
    shutil.rmtree(tmp, ignore_errors=True)

# ---------- 6. optional live OKX 1H check ----------
if LIVE:
    live = load_logger()
    d = (datetime.now(timezone.utc) - timedelta(days=4)).strftime("%Y-%m-%d")
    bars = live.get_okx_1h_bars("AAVE", d)
    assert len(bars) == 72, len(bars)
    start_ms = ms(datetime.strptime(d, "%Y-%m-%d").replace(tzinfo=timezone.utc))
    assert bars[0][0] == start_ms and bars[-1][0] == start_ms + 71 * 3600 * 1000
    print(f"LIVE OKX 1H OK: AAVE {d} -> {len(bars)} bars, first={bars[0][0]} last={bars[-1][0]}")


# ============================================================================
# 7. Bug-fix regression tests for the 2027-01-02 audit (5 production fixes)
#    7A. confirmed prior-day regime (today's in-progress candle excluded)
#    7B. is_repeat_open enforcement: excluded from summary / active portfolio
#    7C. missing prior-day r24 -> DATA_MISSING (no rolling change_24h_pct lookahead)
#    7D. all-API-fail guard -> scan_status="FAILED" (+ warning)
#    7E. 1H interior gap -> clean daily d, d+1, d+2 fallback
#    7F. atomic writes + flock + pre-00:05 UTC guard + same-day rerun dedupe
# ============================================================================
import contextlib
import io
import statistics
import unittest.mock as _mock

# ---------- 7A. confirmed prior-day regime ----------
def _daily_map(end_day, closes):
    """consecutive UTC days ending at end_day (inclusive) -> {'YYYY-MM-DD': (o,c,h,l)}."""
    out = {}
    n = len(closes)
    for i, c in enumerate(closes):
        d = (end_day - timedelta(days=n - 1 - i)).strftime("%Y-%m-%d")
        out[d] = (float(c), float(c), float(c), float(c))
    return out

_today = datetime(2027, 1, 2, 2, 0, tzinfo=timezone.utc)
_yday = datetime(2027, 1, 1, tzinfo=timezone.utc)
# (a) 49 prior days at 100, confirmed 2027-01-01 close 90 -> MA50 99.8 -> BEAR.
#     today's in-progress candle prints 500 -> if wrongly included it would look like BULL.
m_bear = _daily_map(_yday, [100.0] * 49 + [90.0])
m_bear[_today.strftime("%Y-%m-%d")] = (90.0, 500.0, 510.0, 88.0)
r = sl.regime_from_daily(m_bear, _today)
assert r == ("2027-01-01", 90.0, 99.8, True), r
# naive (old, buggy) calculation including today's candle would say BULL -> prove the difference
_closes_naive = [100.0] * 49 + [90.0, 500.0]
assert not (500.0 < statistics.mean(_closes_naive[-50:])), "naive include-today would flip regime"
# (b) confirmed 2027-01-01 close 110 -> MA50 100.2 -> BULL; today's in-progress crash 50 must NOT flip it
m_bull = _daily_map(_yday, [100.0] * 49 + [110.0])
m_bull[_today.strftime("%Y-%m-%d")] = (110.0, 50.0, 112.0, 49.0)
r = sl.regime_from_daily(m_bull, _today)
assert r == ("2027-01-01", 110.0, 100.2, False), r
# this time the naive include-today calc flips to BEAR, proving the exclusion matters
_closes_naive = [100.0] * 49 + [110.0, 50.0]
assert 50.0 < statistics.mean(_closes_naive[-50:])
# (c) fewer than 50 CONFIRMED days -> RuntimeError (today's candle must not make up the shortfall)
m_short = _daily_map(_yday, [100.0] * 49)
m_short[_today.strftime("%Y-%m-%d")] = (100.0, 100.0, 100.0, 100.0)
assert len(m_short) == 50
try:
    sl.regime_from_daily(m_short, _today)
    raise AssertionError("expected RuntimeError for <50 confirmed days")
except RuntimeError:
    pass
# (d) get_btc_regime uses okx_daily_candles + regime_from_daily with _now_utc
sl3r = load_logger()
sl3r.okx_daily_candles = lambda inst, limit=60, timeout=15: m_bear
sl3r._now_utc = lambda: _today
assert sl3r.get_btc_regime() == ("2027-01-01", 90.0, 99.8, True)
print("FIX 1 REGIME OK: confirmed prior-day close vs prior-day MA50 only (today's candle excluded)")

# ---------- 7B. is_repeat_open enforcement: excluded from summary / active portfolio ----------
rows_b = [
    {"date": "2026-12-30", "sym": "AAA", "status": "open", "tier": "LEGACY_ONLY", "is_repeat_open": False, "counted_in_portfolio": True},
    {"date": "2026-12-31", "sym": "AAA", "status": "open", "tier": "LEGACY_ONLY", "hyp_a_pass": True, "is_repeat_open": True, "counted_in_portfolio": False},
    {"date": "2026-12-31", "sym": "BBB", "status": "open", "tier": "HYP_A", "hyp_a_pass": True, "is_repeat_open": False, "counted_in_portfolio": True},
    {"date": "2026-12-31", "sym": "CCC", "status": "closed", "tier": "HYP_A", "is_repeat_open": True, "counted_in_portfolio": False, "pnl_pct": 50.0},
    {"date": "2026-12-30", "sym": "DDD", "status": "closed", "tier": "HYP_A", "is_repeat_open": False, "counted_in_portfolio": True, "pnl_pct": -10.0},
]
summ_b = sl.build_summary({"updated_at": "2026-12-31T00:17:00+00:00"}, [], rows_b, new_hits=[rows_b[1], rows_b[2]], scored_now=[])
assert summ_b["open_count"] == 2 and summ_b["open_count_incl_repeat"] == 3, summ_b["open_count"]
assert summ_b["repeat_open_open_count"] == 1
assert summ_b["hyp_a_open_count"] == 1 and summ_b["legacy_only_open_count"] == 1
assert [x["sym"] for x in summ_b["open_rows"]] == ["BBB", "AAA"], [x["sym"] for x in summ_b["open_rows"]]
assert all(x.get("counted_in_portfolio") is not False for x in summ_b["open_rows"])
assert summ_b["closed_count"] == 1 and summ_b["repeat_open_closed_count"] == 1
assert summ_b["win_rate_pct"] == 0.0 and summ_b["avg_pnl_pct"] == -10.0      # repeat closed (+50) excluded
assert summ_b["new_hits_today"] == 2 and summ_b["new_hits_today_counted"] == 1
assert summ_b["hyp_a_hits_today"] == 1 and summ_b["repeat_open_today"] == 1
assert [x["sym"] for x in summ_b["new_hits_counted"]] == ["BBB"]
# raw repeat record keeps is_repeat_open=True, counted_in_portfolio=False (audit trail)
assert rows_b[1]["is_repeat_open"] is True and rows_b[1]["counted_in_portfolio"] is False
# repeat-open rows are NOT positions and must not block a later entry once the real position closed
rows_dup = [
    {"date": "2026-12-29", "sym": "XXX", "status": "closed", "is_repeat_open": False, "counted_in_portfolio": True},
    {"date": "2027-01-01", "sym": "XXX", "status": "open", "is_repeat_open": True, "counted_in_portfolio": False},
]
assert sl.is_repeat_open(rows_dup, "XXX", "2027-01-02") is False
rows_real = [{"date": "2027-01-01", "sym": "XXX", "status": "open", "is_repeat_open": False, "counted_in_portfolio": True}]
assert sl.is_repeat_open(rows_real, "XXX", "2027-01-02") is True
# counts_of: repeat-open excluded from hyp_a / legacy_only, separated into repeat_open_* / data_missing
toks_b = [
    {"sym": "A", "tier": "HYP_A", "is_repeat_open": False},
    {"sym": "B", "tier": "HYP_A", "is_repeat_open": True},
    {"sym": "C", "tier": "LEGACY_ONLY", "is_repeat_open": False},
    {"sym": "D", "tier": "LEGACY_ONLY", "is_repeat_open": True},
    {"sym": "E", "tier": "DATA_MISSING", "is_repeat_open": False},
    {"sym": "F", "tier": "WATCH", "is_repeat_open": False},
    {"sym": "G", "tier": "NONE", "is_repeat_open": False},
]
cnt = sl.counts_of(toks_b)
assert cnt["hyp_a"] == 1 and cnt["legacy_only"] == 1 and cnt["data_missing"] == 1 and cnt["watch"] == 1 and cnt["none"] == 1, cnt
assert cnt["repeat_open_hyp_a"] == 1 and cnt["repeat_open_legacy_only"] == 1 and cnt["hyp_a_incl_repeat"] == 2, cnt
# tag_log_row defaults counted_in_portfolio from is_repeat_open and never rewrites DATA_MISSING with a proxy
r_dm = {"date": "2027-01-02", "sym": "AAA", "tier": "DATA_MISSING", "r24_prior_pct": None,
        "ex_inflow_usd": 500000.0, "ex_ratio": 5.0, "status": "open"}
snap_proxy = {"updated_at": "2027-01-02T00:17:00+00:00", "tokens": [{"sym": "AAA", "change_24h_pct": -1.0}]}
sl.tag_log_rows([r_dm], snap_proxy)
assert r_dm["tier"] == "DATA_MISSING" and r_dm["r24_prior_pct"] is None and r_dm["r24_source"] is None, r_dm
assert r_dm["counted_in_portfolio"] is True and r_dm["is_repeat_open"] is False
print("FIX 2 REPEAT-OPEN OK: duplicates excluded from active portfolio / HYP_A counts, raw record kept with flags")

# ---------- mocked live-scan harness (0 network, 0 Nansen credits) ----------
def _run_scan(now_utc, flows=None, fail_syms=(), r24=None, tickers_ok=True, seed_rows=None, extra_args=(), prices=None):
    tmpd = tempfile.mkdtemp(prefix="shadow_fix_")
    s = load_logger()
    s.LOG_PATH = os.path.join(tmpd, "shadow_log.jsonl")
    s.SUMMARY_PATH = os.path.join(tmpd, "shadow_summary.json")
    s.SNAPSHOT_PATH = os.path.join(tmpd, "shadow_snapshot.json")
    s.UNIVERSE_PATH = os.path.join(HERE, "universe.json")
    universe = s.load_universe()
    a2s = {a: sym for sym, ch, a, grp in universe}
    flows = flows or {}
    r24 = r24 or {}
    prices = prices or {}
    if seed_rows:
        with open(s.LOG_PATH, "w", encoding="utf-8") as f:
            for rr in seed_rows:
                f.write(json.dumps(rr, ensure_ascii=False) + "\n")

    def fake_nansen(method, path, body=None):
        if path == "/api/v1/account":
            return 200, {"credits_remaining": 5000}
        sym = a2s.get((body or {}).get("token_address"))
        if sym in fail_syms:
            return 500, None
        ex, ea = flows.get(sym, (1000.0, 1000.0))
        return 200, {"data": [{"exchange_net_flow_usd": ex, "exchange_avg_flow_usd": ea}]}

    def fake_tickers(timeout=15):
        if not tickers_ok:
            return {}
        return {sym: {"inst_id": f"{sym}-USDT-SWAP", "price_usd": float(prices.get(sym, 1.0)), "open24h": 1.0,
                      "change_24h_pct": -1.0, "ts": "0"} for sym, ch, a, grp in universe}

    def _forbidden_midnight_open(*a, **k):
        raise AssertionError("okx_daily_open (00:00 UTC open) must never be used as entry price")

    s.nansen_req = fake_nansen
    s.get_btc_regime = lambda: ("2027-01-01", 50000.0, 55000.0, True)     # BEAR on -> scan runs
    s.get_okx_tickers = fake_tickers
    s._now_utc = lambda: now_utc
    s.okx_prev_day_return = lambda sym, du: r24.get(sym, None)
    s.okx_daily_open = _forbidden_midnight_open      # removed from module; guard against any comeback
    s.get_okx_1h_bars = lambda sym, date, hold_h=72: []
    s.get_okx_funding_events = lambda sym, start_ms, end_ms: None
    s.get_okx_candles = lambda sym, limit=30: {}
    os.environ["NANSEN_API_KEY"] = "test-key"
    sys.argv = ["shadow_logger.py"] + list(extra_args)
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        s.main()
    log = [json.loads(l) for l in open(s.LOG_PATH, encoding="utf-8") if l.strip()] if os.path.exists(s.LOG_PATH) else []
    snap = json.load(open(s.SNAPSHOT_PATH, encoding="utf-8")) if os.path.exists(s.SNAPSHOT_PATH) else None
    summ = json.load(open(s.SUMMARY_PATH, encoding="utf-8")) if os.path.exists(s.SUMMARY_PATH) else None
    return {"dir": tmpd, "s": s, "log": log, "snap": snap, "summ": summ,
            "stderr": err.getvalue(), "stdout": out.getvalue(), "universe": universe}

# ---------- 7C. missing prior-day r24 -> DATA_MISSING (rolling ticker change_24h_pct never used) ----------
_now = datetime(2027, 1, 2, 2, 0, tzinfo=timezone.utc)
res_c = _run_scan(_now, flows={"AAVE": (500000.0, 100000.0), "LINK": (150000.0, 50000.0)}, r24={})
try:
    by_c = {(rr["date"], rr["sym"]): rr for rr in res_c["log"]}
    a = by_c[("2027-01-02", "AAVE")]
    assert a["tier"] == "DATA_MISSING" and a["r24_prior_pct"] is None and a["r24_source"] is None, a
    assert a["hyp_a_pass"] is None, a                 # ex>=300k & ratio>2 but r24 unknown -> None (not True/False)
    assert a["counted_in_portfolio"] is True and a["is_repeat_open"] is False, a
    # 2027-01-02 v1.0: entry = live scan ticker (entry_price_scan), raw Nansen values frozen at scan time
    assert a["entry_price"] == a["entry_price_scan"] == a["scan_price_usd"] == 1.0, a
    assert a["entry_gap_pct"] == 0.0, a
    assert a["scan_ts_utc"] == a["scan_at_utc"] == a["raw_netflow_frozen_at"], a
    datetime.fromisoformat(a["scan_ts_utc"])
    assert a["raw_ex_usd"] == 500000.0 and a["raw_ex_ratio"] == 5.0, a
    assert "scan completion" in a["entry_basis"] and "00:00 UTC open NOT used" in a["entry_basis"], a
    assert not hasattr(load_logger(), "okx_daily_open"), "okx_daily_open must be removed from shadow_logger"
    lk = by_c[("2027-01-02", "LINK")]
    assert lk["tier"] == "DATA_MISSING" and lk["r24_prior_pct"] is None and lk["hyp_a_pass"] is False, lk
    assert not any(rr.get("r24_source") == "okx_ticker_change_24h_fallback" for rr in res_c["log"])
    assert not any(rr.get("r24_prior_pct") is not None for rr in res_c["log"])
    sc = res_c["summ"]
    assert sc["scan_status"] == "scanned", sc["scan_status"]
    assert sc["hyp_a_hits_today"] == 0 and sc["legacy_only_hits_today"] == 0 and sc["data_missing_hits_today"] == 2, sc
    assert sc["new_hits_today"] == 2 and sc["new_hits_today_counted"] == 2
    tk = {t["sym"]: t for t in res_c["snap"]["tokens"]}
    assert tk["AAVE"]["tier"] == "DATA_MISSING" and tk["AAVE"]["r24_prior_pct"] is None and tk["AAVE"]["hyp_a_pass"] is None
    assert tk["AAVE"]["counted_in_portfolio"] is True and tk["AAVE"]["sl_price"] == 1.15
    assert tk["AAVE"]["entry_price"] == tk["AAVE"]["entry_price_scan"] == 1.0, tk["AAVE"]
    assert tk["AAVE"]["raw_ex_usd"] == 500000.0 and tk["AAVE"]["raw_netflow_frozen_at"] == a["raw_netflow_frozen_at"], tk["AAVE"]
    assert res_c["snap"]["counts"]["data_missing"] == 2 and res_c["snap"]["counts"]["hyp_a"] == 0, res_c["snap"]["counts"]
finally:
    shutil.rmtree(res_c["dir"], ignore_errors=True)

# control: with a confirmed prior-day r24 the same flow passes HYP_A (so DATA_MISSING was caused by missing r24 only)
res_c2 = _run_scan(_now, flows={"AAVE": (500000.0, 100000.0)}, r24={"AAVE": -2.0})
try:
    a2 = [rr for rr in res_c2["log"] if rr["sym"] == "AAVE"][0]
    assert a2["tier"] == "HYP_A" and a2["hyp_a_pass"] is True and a2["r24_prior_pct"] == -2.0, a2
    assert a2["r24_source"] == "okx_1dutc_prev_day_open_close"
    assert res_c2["summ"]["hyp_a_hits_today"] == 1
finally:
    shutil.rmtree(res_c2["dir"], ignore_errors=True)
print("FIX 3 R24 OK: missing confirmed prior-day candle -> r24=None, tier=DATA_MISSING (ticker change_24h_pct ignored)")

# ---------- 7B(2) live scan: repeat-open hit is logged raw but excluded from portfolio/summary; same-day rerun dedupes ----------
_yday_s = "2027-01-01"
seed = [{
    "date": _yday_s, "sym": "AAVE", "group": "eth_major", "chain": "ethereum",
    "ex_inflow_usd": 400000.0, "ex_avg_usd": 100000.0, "ex_ratio": 4.0,
    "entry_price": 1.0, "sl_price": 1.15, "sl_pct": 15.0, "price_currency": "USDT",
    "inst_id": "AAVE-USDT-SWAP", "exit_due": "2027-01-04", "status": "open",
    "tier": "HYP_A", "hyp_a_pass": True, "r24_prior_pct": -1.0, "r24_source": "okx_1dutc_prev_day_open_close",
    "is_repeat_open": False, "counted_in_portfolio": True,
}]
res_b2 = _run_scan(_now, flows={"AAVE": (500000.0, 100000.0), "AT": (300000.0, 100000.0)},
                   r24={"AAVE": -2.0, "AT": 1.0}, seed_rows=seed)
try:
    lg = res_b2["log"]
    assert len(lg) == 3, len(lg)
    keys = [(rr["date"], rr["sym"]) for rr in lg]
    assert len(keys) == len(set(keys)), keys                      # no duplicate (date, sym)
    a_today = [rr for rr in lg if rr["date"] == "2027-01-02" and rr["sym"] == "AAVE"][0]
    assert a_today["is_repeat_open"] is True and a_today["counted_in_portfolio"] is False and a_today["tier"] == "HYP_A", a_today
    at = [rr for rr in lg if rr["sym"] == "AT"][0]
    assert at["is_repeat_open"] is False and at["counted_in_portfolio"] is True and at["tier"] == "HYP_A", at
    sc = res_b2["summ"]
    assert sc["hyp_a_hits_today"] == 1 and sc["repeat_open_today"] == 1 and sc["new_hits_today"] == 2, sc
    assert sc["new_hits_today_counted"] == 1 and [h["sym"] for h in sc["new_hits_counted"]] == ["AT"]
    assert sc["open_count"] == 2 and sc["open_count_incl_repeat"] == 3 and sc["repeat_open_open_count"] == 1, sc
    assert sc["hyp_a_open_count"] == 2   # yesterday's AAVE + today's AT; today's repeat AAVE excluded
    assert sorted(x["sym"] for x in sc["open_rows"]) == ["AAVE", "AT"]   # yesterday's AAVE + today's AT only
    assert res_b2["snap"]["counts"]["hyp_a"] == 1 and res_b2["snap"]["counts"]["repeat_open_hyp_a"] == 1
    assert res_b2["snap"]["counts"]["hyp_a_incl_repeat"] == 2
    # second run the same day (rerun) -> no new rows, no duplicates, existing rows reused without re-calling Nansen
    s_rerun = res_b2["s"]
    sys.argv = ["shadow_logger.py"]
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        s_rerun.main()
    lg2 = [json.loads(l) for l in open(s_rerun.LOG_PATH, encoding="utf-8") if l.strip()]
    assert len(lg2) == 3 and [(r["date"], r["sym"]) for r in lg2] == keys, [r["sym"] for r in lg2]
    sc2 = json.load(open(s_rerun.SUMMARY_PATH, encoding="utf-8"))
    assert sc2["new_hits_today"] == 0 and sc2["open_count"] == 2 and sc2["hyp_a_open_count"] == 2, sc2
    assert sc2["scan_existing_count"] == 2 and sc2["scan_ok_count"] == 50 and sc2["scan_status"] == "scanned", sc2
finally:
    shutil.rmtree(res_b2["dir"], ignore_errors=True)
print("FIX 2b LIVE SCAN OK: repeat hit kept raw (is_repeat_open=True, counted_in_portfolio=False), excluded from summary; rerun dedupes")

# ---------- 7D. all-API-fail guard -> scan_status="FAILED" + warning · FAILED never appends partial rows ----------
sl.UNIVERSE_PATH = os.path.join(HERE, "universe.json")
_u = sl.load_universe()
_syms = [sym for sym, ch, a, grp in _u]
# (a) 100% Nansen failure
res_d = _run_scan(_now, fail_syms=set(_syms))
try:
    assert res_d["summ"]["scan_status"] == "FAILED", res_d["summ"]["scan_status"]
    assert res_d["snap"]["scan_status"] == "FAILED"
    assert res_d["summ"]["scan_failed_count"] == 52 and res_d["summ"]["scan_ok_count"] == 0
    assert len(res_d["summ"]["scan_warnings"]) >= 1 and "WARNING scan_status=FAILED" in res_d["stderr"], res_d["stderr"]
    assert res_d["log"] == [] and res_d["summ"]["new_hits_today"] == 0
    # FAILED scan keeps the previous (seeded) snapshot tokens — no partial scan board is committed
    toks_d = res_d["snap"]["tokens"]
    assert len(toks_d) == 52 and all(t.get("pending_first_scan") for t in toks_d), len(toks_d)
    assert res_d["snap"]["counts"]["none"] == 52
finally:
    shutil.rmtree(res_d["dir"], ignore_errors=True)
# (b) 30/52 = 57.7% > 50% -> FAILED
res_d2 = _run_scan(_now, fail_syms=set(_syms[:30]))
try:
    assert res_d2["summ"]["scan_status"] == "FAILED" and res_d2["summ"]["scan_failed_count"] == 30, res_d2["summ"]["scan_status"]
    assert "WARNING scan_status=FAILED" in res_d2["stderr"]
    assert res_d2["log"] == []
finally:
    shutil.rmtree(res_d2["dir"], ignore_errors=True)
# (c) 26/52 = exactly 50% -> NOT FAILED (strictly > 50%)
res_d3 = _run_scan(_now, fail_syms=set(_syms[:26]))
try:
    assert res_d3["summ"]["scan_status"] == "scanned", res_d3["summ"]["scan_status"]
    assert res_d3["summ"]["scan_warnings"] == [] and "WARNING scan_status=FAILED" not in res_d3["stderr"]
    assert res_d3["summ"]["scan_failed_count"] == 26 and res_d3["summ"]["scan_ok_count"] == 26
finally:
    shutil.rmtree(res_d3["dir"], ignore_errors=True)
# (d) OKX price call returns nothing (100% price failure) -> FAILED even when Nansen is fine
res_d4 = _run_scan(_now, tickers_ok=False)
try:
    assert res_d4["summ"]["scan_status"] == "FAILED", res_d4["summ"]["scan_status"]
    assert any("OKX ticker price call failed" in w for w in res_d4["summ"]["scan_warnings"]), res_d4["summ"]["scan_warnings"]
    assert "WARNING scan_status=FAILED" in res_d4["stderr"] and res_d4["log"] == []
finally:
    shutil.rmtree(res_d4["dir"], ignore_errors=True)
# (e) FAILED with some successful strong signals (30 fails · AAVE ok, HYP_A-grade flows) -> NO partial row appended
res_d5 = _run_scan(_now, fail_syms=set(_syms[:30]), flows={"AAVE": (500000.0, 100000.0)}, r24={"AAVE": -2.0})
try:
    assert res_d5["summ"]["scan_status"] == "FAILED" and res_d5["snap"]["scan_status"] == "FAILED"
    assert res_d5["log"] == [], res_d5["log"]                  # no partial live rows on a FAILED scan
    assert res_d5["summ"]["new_hits_today"] == 0 and res_d5["summ"]["hyp_a_hits_today"] == 0, res_d5["summ"]
    assert res_d5["summ"]["open_count"] == 0
finally:
    shutil.rmtree(res_d5["dir"], ignore_errors=True)
print("FIX 4a API-FAIL GUARD OK: >50% Nansen failures or 0 OKX prices -> FAILED + warning; FAILED never appends partial rows (exactly 50% stays scanned)")

# ---------- 7E. 1H interior gap -> score_status=DATA_MISSING (no daily fallback) ----------
D0 = datetime(2027, 1, 1, tzinfo=timezone.utc)
NOW = D0 + timedelta(hours=100)
_contig73 = make_1h_bars(D0) + [[ms(D0) + 72 * 3600 * 1000, 100.0, 100.0, 100.0, 100.0]]
# drop hour 10 -> 72 bars, first ts == t0, but a 2h jump between index 9 and 10 (interior gap)
gappy_interior = [b for i, b in enumerate(_contig73) if i != 10]
assert len(gappy_interior) == 72 and gappy_interior[0][0] == ms(D0)
assert any(gappy_interior[i + 1][0] - gappy_interior[i][0] != 3600000 for i in range(71))
# drop hour 71 and include hour 72 -> 72 bars, first ts ok, last ts = t0+72h (looks plausible, still a gap)
gappy_tail = [b for i, b in enumerate(_contig73) if i != 71]
assert len(gappy_tail) == 72 and gappy_tail[0][0] == ms(D0)
# (a) direct contiguity helper
assert sl.is_contiguous_1h(_contig73[:72], ms(D0), 72) is True
assert sl.is_contiguous_1h(gappy_interior, ms(D0), 72) is False
assert sl.is_contiguous_1h(gappy_tail, ms(D0), 72) is False
assert sl.is_contiguous_1h(_contig73[:72][1:], ms(D0), 72) is False     # wrong start
assert sl.is_contiguous_1h(_contig73[:71], ms(D0), 72) is False         # short
# (b) score_open_row_72h rejects gappy 1H (even if get_okx_1h_bars returns it) -> DATA_MISSING · daily candle NEVER called
sl.get_okx_funding_events = lambda sym, start_ms, end_ms: None
sl.get_okx_candles = _no_daily
row_e = {"date": "2027-01-01", "sym": "AAA", "entry_price": 100.0, "price_currency": "USDT", "status": "open"}
for gb in (gappy_interior, gappy_tail):
    sl.get_okx_1h_bars = lambda sym, date, hold_h=72, _gb=gb: _gb
    out_e = sl.score_open_row_72h(row_e, NOW)
    assert out_e is not None and out_e.get("score_status") == "DATA_MISSING", out_e
    assert "status" not in out_e and "exit_price" not in out_e and "pnl_pct" not in out_e, out_e
# (c) get_okx_1h_bars: swap gappy -> try spot; both gappy -> [] (-> DATA_MISSING)
sle = load_logger()
calls = []
def fake_fetch(inst, start_ms, hold_h=72, timeout=15):
    calls.append(inst)
    if inst.endswith("-SWAP"):
        return gappy_interior
    return _contig73[:72]
sle.fetch_okx_1h_window = fake_fetch
got = sle.get_okx_1h_bars("AAA", "2027-01-01", hold_h=72)
assert got == _contig73[:72] and calls == ["AAA-USDT-SWAP", "AAA-USDT"], (calls, len(got))
calls2 = []
sle.fetch_okx_1h_window = lambda inst, start_ms, hold_h=72, timeout=15: (calls2.append(inst) or gappy_tail)
assert sle.get_okx_1h_bars("AAA", "2027-01-01", hold_h=72) == [] and len(calls2) == 2
print("FIX 4b 1H GAP OK: interior/tail gaps rejected -> score_status=DATA_MISSING (open for retry); no daily fallback; spot fallback only when contiguous")

# ---------- 7F. atomic writes + flock + pre-00:05 UTC guard + dedupe ----------
_tmpf = tempfile.mkdtemp(prefix="shadow_fix_f_")
try:
    sf = load_logger()
    sf.LOG_PATH = os.path.join(_tmpf, "shadow_log.jsonl")
    sf.SNAPSHOT_PATH = os.path.join(_tmpf, "shadow_snapshot.json")
    sf.SUMMARY_PATH = os.path.join(_tmpf, "shadow_summary.json")
    # (a) atomic_write_text: writes, overwrites, leaves no temp files
    p = os.path.join(_tmpf, "t.txt")
    sf.atomic_write_text(p, "hello")
    assert open(p, encoding="utf-8").read() == "hello"
    sf.atomic_write_text(p, "world!")
    assert open(p, encoding="utf-8").read() == "world!"
    assert not [f for f in os.listdir(_tmpf) if f.startswith(".t.txt.")], os.listdir(_tmpf)
    # failure during os.replace leaves the ORIGINAL intact and cleans the temp file
    with _mock.patch("os.replace", side_effect=OSError("boom")):
        try:
            sf.atomic_write_text(p, "broken")
            raise AssertionError("expected OSError")
        except OSError:
            pass
    assert open(p, encoding="utf-8").read() == "world!"
    assert not [f for f in os.listdir(_tmpf) if f.startswith(".t.txt.")], os.listdir(_tmpf)
    # atomic_write_json round-trip
    jp = os.path.join(_tmpf, "j.json")
    sf.atomic_write_json(jp, {"a": 1, "한글": [1, 2]})
    assert json.load(open(jp, encoding="utf-8")) == {"a": 1, "한글": [1, 2]}
    # (b) save_log dedupes duplicate (date, sym) keeping the FIRST occurrence
    dropped = sf.save_log([
        {"date": "2027-01-01", "sym": "AAA", "v": 1},
        {"date": "2027-01-01", "sym": "BBB", "v": 2},
        {"date": "2027-01-01", "sym": "AAA", "v": 3},
        {"date": "2027-01-02", "sym": "AAA", "v": 4},
    ])
    out_log = sf.load_log()
    assert [(r["date"], r["sym"], r["v"]) for r in out_log] == [
        ("2027-01-01", "AAA", 1), ("2027-01-01", "BBB", 2), ("2027-01-02", "AAA", 4)], out_log
    assert dropped == [("2027-01-01", "AAA")], dropped
    # (c) flock: lock is exclusive while held, released afterwards
    import fcntl as _fcntl
    lockp = sf._shadow_lock_path()
    with sf.shadow_file_lock():
        assert os.path.exists(lockp)
        fd2 = os.open(lockp, os.O_RDWR)
        blocked = False
        try:
            _fcntl.flock(fd2, _fcntl.LOCK_EX | _fcntl.LOCK_NB)
        except BlockingIOError:
            blocked = True
        finally:
            os.close(fd2)
        assert blocked is True, "second flock must block while shadow_file_lock holds the lock"
    fd3 = os.open(lockp, os.O_RDWR)
    try:
        _fcntl.flock(fd3, _fcntl.LOCK_EX | _fcntl.LOCK_NB)     # succeeds once released
        _fcntl.flock(fd3, _fcntl.LOCK_UN)
    finally:
        os.close(fd3)
    # (d) execution-time guard
    assert sf.check_execution_time(datetime(2027, 1, 2, 0, 0, 0, tzinfo=timezone.utc))[0] is False
    assert sf.check_execution_time(datetime(2027, 1, 2, 0, 4, 59, tzinfo=timezone.utc))[0] is False
    assert sf.check_execution_time(datetime(2027, 1, 2, 0, 5, 0, tzinfo=timezone.utc))[0] is True
    assert sf.check_execution_time(datetime(2027, 1, 2, 23, 59, 0, tzinfo=timezone.utc))[0] is True
    assert sf.check_execution_time(datetime(2027, 1, 2, 0, 1, 0, tzinfo=timezone.utc), allow_early=True)[0] is True
    # pre-00:05 real run is refused (exit 2, nothing written, no network called)
    refused_dir = tempfile.mkdtemp(prefix="shadow_fix_refused_")
    try:
        sf2 = load_logger()
        sf2.LOG_PATH = os.path.join(refused_dir, "shadow_log.jsonl")
        sf2.SNAPSHOT_PATH = os.path.join(refused_dir, "shadow_snapshot.json")
        sf2.SUMMARY_PATH = os.path.join(refused_dir, "shadow_summary.json")
        sf2.UNIVERSE_PATH = os.path.join(HERE, "universe.json")
        sf2._now_utc = lambda: datetime(2027, 1, 2, 0, 2, 0, tzinfo=timezone.utc)
        def _boom(*a, **k):
            raise AssertionError("no network / no work expected when refusing a pre-00:05 run")
        sf2.okx_daily_candles = _boom
        sf2.get_json = _boom
        os.environ.pop("NANSEN_API_KEY", None)
        sys.argv = ["shadow_logger.py"]
        errbuf = io.StringIO()
        raised = False
        try:
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(errbuf):
                sf2.main()
        except SystemExit as e:
            raised = True
            assert e.code == 2, e.code
        assert raised and "REFUSED" in errbuf.getvalue(), errbuf.getvalue()
        assert not os.path.exists(sf2.LOG_PATH) and not os.path.exists(sf2.SNAPSHOT_PATH) and not os.path.exists(sf2.SUMMARY_PATH)
    finally:
        shutil.rmtree(refused_dir, ignore_errors=True)
finally:
    shutil.rmtree(_tmpf, ignore_errors=True)
# --allow-early overrides the guard (00:02 UTC run proceeds)
res_early = _run_scan(datetime(2027, 1, 2, 0, 2, tzinfo=timezone.utc), extra_args=("--allow-early",))
try:
    assert res_early["summ"]["scan_status"] == "scanned" and res_early["summ"]["updated_at"].startswith("2027-01-02T00:02"), res_early["summ"]["updated_at"]
finally:
    shutil.rmtree(res_early["dir"], ignore_errors=True)
print("FIX 5 ATOMIC/FLOCK/GUARD OK: os.replace writes, flock exclusive, pre-00:05 UTC refused (--allow-early overrides), (date,sym) dedupe")

# ============================================================================
# 8. v1.0 final-freeze regression tests (2027-01-02)
#    8A. entry_price == entry_price_scan (live ticker), raw Nansen values frozen, midnight open never used
#    8B. late same-day rerun guard: new hits use the live rerun ticker, existing rows are not rewritten
#    8C. rolling r24 proxy removed from tag_log_rows / --reclassify -> missing r24 = DATA_MISSING
# ============================================================================
# ---------- 8A. scan entry price = live ticker (prices map), raw Nansen response frozen ----------
res_p = _run_scan(_now, flows={"AAVE": (500000.0, 100000.0)}, r24={"AAVE": -2.0}, prices={"AAVE": 3.21})
try:
    a_p = [rr for rr in res_p["log"] if rr["sym"] == "AAVE"][0]
    assert a_p["entry_price"] == a_p["entry_price_scan"] == a_p["scan_price_usd"] == 3.21, a_p
    assert a_p["sl_price"] == round(3.21 * 1.15, 8), a_p
    assert a_p["entry_gap_pct"] == 0.0 and a_p["price_currency"] == "USDT", a_p
    assert a_p["raw_ex_usd"] == 500000.0 and a_p["raw_ex_ratio"] == 5.0, a_p
    assert a_p["raw_netflow_frozen_at"] == a_p["scan_ts_utc"] == a_p["scan_at_utc"], a_p
    assert (res_p["summ"].get("entry_price_rule") or "").find("entry_price_scan") >= 0, res_p["summ"].get("entry_price_rule")
    assert res_p["summ"]["same_day_rerun"] is False
finally:
    shutil.rmtree(res_p["dir"], ignore_errors=True)
print("FIX 8A SCAN ENTRY OK: entry_price = entry_price_scan (live ticker 3.21, not 00:00 open), raw_ex_usd/raw_ex_ratio frozen at scan time")

# ---------- 8B. late same-day rerun guard ----------
run1 = _run_scan(datetime(2027, 1, 2, 0, 10, tzinfo=timezone.utc),
                 flows={"AAVE": (500000.0, 100000.0)}, r24={"AAVE": -2.0}, prices={"AAVE": 1.0})
try:
    s_rr = run1["s"]
    a1 = [rr for rr in run1["log"] if rr["sym"] == "AAVE"][0]
    assert a1["entry_price"] == 1.0 and run1["summ"]["same_day_rerun"] is False, a1
    # late same-day rerun at 15:00 UTC: AAVE row exists (reused verbatim), a NEW hit AT appears -> live rerun ticker 2.22
    def rerun_tickers(timeout=15):
        pm = {"AAVE": 9.9, "AT": 2.22}
        return {sym: {"inst_id": f"{sym}-USDT-SWAP", "price_usd": float(pm.get(sym, 2.0)), "open24h": 1.0,
                      "change_24h_pct": -3.0, "ts": "0"} for sym, ch, a, grp in s_rr.load_universe()}
    univ_rr = {a: sym for sym, ch, a, grp in s_rr.load_universe()}
    def rerun_nansen(method, path, body=None):
        if path == "/api/v1/account":
            return 200, {"credits_remaining": 5000}
        sym = univ_rr.get((body or {}).get("token_address"))
        if sym == "AT":
            return 200, {"data": [{"exchange_net_flow_usd": 500000.0, "exchange_avg_flow_usd": 100000.0}]}
        return 200, {"data": [{"exchange_net_flow_usd": 1000.0, "exchange_avg_flow_usd": 1000.0}]}
    s_rr.get_okx_tickers = rerun_tickers
    s_rr.nansen_req = rerun_nansen
    s_rr.okx_prev_day_return = lambda sym, du: {"AAVE": -2.0, "AT": 1.0}.get(sym)
    s_rr._now_utc = lambda: datetime(2027, 1, 2, 15, 0, tzinfo=timezone.utc)
    sys.argv = ["shadow_logger.py"]
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        s_rr.main()
    lg2 = [json.loads(l) for l in open(s_rr.LOG_PATH, encoding="utf-8") if l.strip()]
    assert sorted((r["date"], r["sym"]) for r in lg2) == [("2027-01-02", "AAVE"), ("2027-01-02", "AT")], lg2
    a_after = [r for r in lg2 if r["sym"] == "AAVE"][0]
    at = [r for r in lg2 if r["sym"] == "AT"][0]
    assert a_after["entry_price"] == 1.0 and a_after["scan_ts_utc"] == a1["scan_ts_utc"], a_after   # existing row untouched
    assert at["entry_price"] == at["entry_price_scan"] == at["scan_price_usd"] == 2.22, at             # live rerun ticker
    assert at["scan_ts_utc"] != a1["scan_ts_utc"]                                                       # frozen at rerun time
    assert at["raw_ex_usd"] == 500000.0 and at["raw_netflow_frozen_at"] == at["scan_ts_utc"], at
    summ_rr = json.load(open(s_rr.SUMMARY_PATH, encoding="utf-8"))
    assert summ_rr["same_day_rerun"] is True and summ_rr["new_hits_today"] == 1 and summ_rr["open_count"] == 2, summ_rr
    assert summ_rr["scan_existing_count"] == 1, summ_rr
finally:
    shutil.rmtree(run1["dir"], ignore_errors=True)
print("FIX 8B RERUN GUARD OK: late same-day rerun writes live scan price (2.22), not 00:00 open; existing rows untouched")

# ---------- 8C. rolling r24 proxy removed everywhere (tag_log_rows / --reclassify) ----------
r_nor24 = {"date": "2027-01-02", "sym": "AAA", "status": "open", "tier": "LEGACY_ONLY",
           "r24_prior_pct": None, "r24_source": None, "ex_inflow_usd": 500000.0, "ex_ratio": 5.0,
           "hyp_a_pass": True, "is_repeat_open": False}
snap_proxy2 = {"updated_at": "2027-01-02T00:17:00+00:00", "tokens": [{"sym": "AAA", "change_24h_pct": -1.0, "tier": "HYP_A"}]}
sl.tag_log_rows([r_nor24], snap_proxy2)
assert r_nor24["r24_prior_pct"] is None and r_nor24["r24_source"] is None, r_nor24
assert r_nor24["tier"] == "DATA_MISSING" and r_nor24["hyp_a_pass"] is None, r_nor24     # ex>=300k & ratio>2 & r24 unknown -> None
r_watch = {"date": "2027-01-02", "sym": "BBB", "status": "open", "tier": "WATCH", "r24_prior_pct": None,
           "ex_inflow_usd": 60000.0, "ex_ratio": 1.6, "is_repeat_open": False}
sl.tag_log_rows([r_watch], {"updated_at": "2027-01-02T00:17:00+00:00", "tokens": [{"sym": "BBB", "change_24h_pct": 12.3}]})
assert r_watch["r24_prior_pct"] is None and r_watch["tier"] == "WATCH", r_watch

rc_dir = tempfile.mkdtemp(prefix="shadow_reclass_")
try:
    rc = load_logger()
    rc.LOG_PATH = os.path.join(rc_dir, "shadow_log.jsonl")
    rc.SNAPSHOT_PATH = os.path.join(rc_dir, "shadow_snapshot.json")
    rc.SUMMARY_PATH = os.path.join(rc_dir, "shadow_summary.json")
    rc.UNIVERSE_PATH = os.path.join(HERE, "universe.json")
    # any network call during --reclassify would blow up
    def _no_net(*a, **k):
        raise AssertionError("--reclassify must be local-only (no network)")
    rc.get_json = _no_net
    rc.nansen_req = _no_net
    rows_rc = [
        {"date": "2027-01-01", "sym": "OLD", "status": "open", "tier": "LEGACY_ONLY", "r24_prior_pct": None,
         "ex_inflow_usd": 150000.0, "ex_ratio": 3.0, "is_repeat_open": False, "entry_price": 1.0},
        {"date": "2027-01-02", "sym": "NEWH", "status": "open", "tier": "HYP_A", "r24_prior_pct": -1.5,
         "r24_source": "okx_1dutc_prev_day_open_close", "ex_inflow_usd": 500000.0, "ex_ratio": 5.0,
         "is_repeat_open": False, "entry_price": 2.0},
    ]
    with open(rc.LOG_PATH, "w", encoding="utf-8") as f:
        for r in rows_rc:
            f.write(json.dumps(r) + "\n")
    snap_rc = {"updated_at": "2027-01-02T00:17:00+00:00", "tokens": [
        {"sym": "NEWH", "tier": "HYP_A", "ex_inflow_usd": 500000.0, "ex_ratio": 5.0, "r24_prior_pct": -1.5,
         "change_24h_pct": 99.0, "is_repeat_open": False},
        {"sym": "MISS", "tier": "LEGACY_ONLY", "ex_inflow_usd": 150000.0, "ex_ratio": 3.0, "r24_prior_pct": None,
         "change_24h_pct": -1.0, "is_repeat_open": False},
        {"sym": "WATCHY", "tier": "WATCH", "ex_inflow_usd": 60000.0, "ex_ratio": 1.6, "r24_prior_pct": None,
         "change_24h_pct": -9.9, "is_repeat_open": False},
    ]}
    json.dump(snap_rc, open(rc.SNAPSHOT_PATH, "w", encoding="utf-8"))
    json.dump({"updated_at": "2027-01-02T00:17:00+00:00", "scored_now": []}, open(rc.SUMMARY_PATH, "w", encoding="utf-8"))
    summ_rc = rc.reclassify_local()
    s2 = json.load(open(rc.SNAPSHOT_PATH, encoding="utf-8"))
    tk2 = {t["sym"]: t for t in s2["tokens"]}
    assert tk2["MISS"]["r24_prior_pct"] is None and tk2["MISS"]["r24_source"] is None, tk2["MISS"]
    assert tk2["MISS"]["tier"] == "DATA_MISSING" and tk2["MISS"]["hyp_a_pass"] is False, tk2["MISS"]   # never the change_24h_pct proxy
    assert tk2["NEWH"]["tier"] == "HYP_A" and tk2["NEWH"]["r24_prior_pct"] == -1.5, tk2["NEWH"]
    assert tk2["WATCHY"]["tier"] == "WATCH" and tk2["WATCHY"]["r24_prior_pct"] is None, tk2["WATCHY"]
    by_rc = {r["sym"]: r for r in (json.loads(l) for l in open(rc.LOG_PATH, encoding="utf-8") if l.strip())}
    assert by_rc["OLD"]["r24_prior_pct"] is None and by_rc["OLD"]["tier"] == "DATA_MISSING", by_rc["OLD"]
    assert by_rc["NEWH"]["tier"] == "HYP_A" and by_rc["NEWH"]["entry_price"] == 2.0, by_rc["NEWH"]
    assert by_rc["NEWH"]["counted_in_portfolio"] is True and by_rc["OLD"]["counted_in_portfolio"] is True
    assert summ_rc["open_count"] == 2 and summ_rc["hyp_a_open_count"] == 1, summ_rc
    assert s2["counts"]["hyp_a"] == 1 and s2["counts"]["data_missing"] == 1 and s2["counts"]["watch"] == 1, s2["counts"]
finally:
    shutil.rmtree(rc_dir, ignore_errors=True)
print("FIX 8C PROXY REMOVED OK: tag_log_rows/--reclassify never use change_24h_pct; missing r24 -> DATA_MISSING (no network)")

# ---------- 9. scan_ts_utc time-axis (v1.1): zero pre-entry bars · funding from scan_ts · maturity = window_start+72h ----------
# 00:00 UTC start day. All bars 100 flat EXCEPT:
#   h=0  (00:00-01:00 UTC, BEFORE the 00:25 scan) high=120  -> +20% pre-entry spike (must NOT trigger SL)
#   h=72 (window bar 71, the last hour) close=90            -> expiry +10% - 0.20 fee = 9.8
#   h=73 (01:00 UTC d+3, AFTER the 72h window) high=200, close=10 -> post-expiry garbage (must be ignored)
W0 = datetime(2027, 1, 1, tzinfo=timezone.utc)          # 00:00 UTC
SCAN_DT = W0 + timedelta(minutes=25)                    # scan_ts_utc = 00:25 UTC
WIN_START = W0 + timedelta(hours=1)                     # first full 1H bar at/after scan = 01:00 UTC
WIN_END = WIN_START + timedelta(hours=72)               # 2027-01-04T01:00:00+00:00

def _synth_from_midnight(sl_idx=None):
    base = ms(W0)
    out = []
    for h in range(96):
        o, hi, c = 100.0, 100.0, 100.0
        if h == 0:
            hi = 120.0                 # pre-entry +20% spike (00:00-01:00 UTC)
        if h == 72:
            c = 90.0                   # last bar of the scan window closes 90 -> short +10%
        if h == 73:
            hi, c = 200.0, 10.0        # post-expiry bar: must never be scored
        if sl_idx is not None and h == sl_idx:
            hi = 115.0                 # SL +15% touch on that 1H bar
        out.append([base + h * 3600 * 1000, o, hi, min(o, c), c])
    return out

sl9 = load_logger()
def _fake_window(inst, start_ms, hold_h=72, timeout=15):
    allb = _synth_from_midnight()
    return [b for b in allb if start_ms <= b[0] <= start_ms + hold_h * 3600 * 1000]
sl9.fetch_okx_1h_window = _fake_window
def _flat5_9(inst, start_ms, end_ms, timeout=15):
    out, t = [], int(start_ms)
    while t < end_ms:
        out.append([t, 100.0, 100.0, 100.0, 100.0])
        t += 300000
    return out
sl9.fetch_okx_5m_window = _flat5_9      # v1.2: 5m pre-hour window flat (no SL) so older v1.1 assertions still hold
_FUND = []
_CAP9 = {}
def _fake_fund9(sym, start_ms, end_ms):
    _CAP9.update(sym=sym, start=start_ms, end=end_ms)
    return [{"t": start_ms + 20 * 60 * 1000, "rate": 0.0002}, {"t": start_ms + 4 * 3600 * 1000, "rate": 0.0001}]
sl9.get_okx_funding_events = _fake_fund9

scan_row = {"date": "2027-01-01", "sym": "AAA", "entry_price": 100.0, "price_currency": "USDT", "status": "open",
            "scan_ts_utc": SCAN_DT.isoformat(), "entry_price_scan": 100.0}

# (a)+(c) pre-entry +20% spike at 00:00 UTC is NOT scored; window = [01:00, +72h]; expiry at window_start + 72h
out9 = sl9.score_open_row_72h(scan_row, WIN_END + timedelta(days=1))
assert out9["score_status"] == "SCORED", out9
assert out9["hit_sl"] is False and out9["exit_h"] == 72 and out9["exit_reason"] == "EXPIRY", out9   # pre-entry spike ignored
assert out9["exit_price"] == 90.0 and out9["net_ex_funding_pct"] == 9.8, out9
assert out9["score_window_basis"] == "scan_ts_first_full_1h", out9
assert out9["score_window_start_utc"] == WIN_START.isoformat(), out9        # 01:00 UTC first full 1H bar
assert out9["score_window_end_utc"] == WIN_END.isoformat(), out9            # window_start + 72h
assert out9["exit_date"] == "2027-01-04" and out9["score_exit_ts_utc"] == WIN_END.isoformat(), out9
# maturity = now >= window_start + 72h (NOT midnight date + 72h)
assert sl9.score_open_row_72h(scan_row, WIN_END - timedelta(minutes=1)) is None, "must wait until window_start + 72h"
assert sl9.score_open_row_72h(scan_row, W0 + timedelta(hours=72)) is None, "00:00 d+3 is no longer mature for a 00:25 scan"
assert sl9.score_open_row_72h(scan_row, WIN_END) is not None
# (b) funding window starts at exact scan_ts_utc ms and ends at exit_ts_ms (window_start + 72h)
assert _CAP9["start"] == ms(SCAN_DT), _CAP9
assert _CAP9["end"] == ms(WIN_END), _CAP9
assert out9["score_funding_start_utc"] == SCAN_DT.isoformat(), out9
assert out9["funding_pct"] == 0.03 and out9["funding_events"] == 2, out9
assert out9["net_ex_funding_pct"] == 9.8 and out9["net_with_funding_pct"] == 9.83 and out9["pnl_pct"] == 9.83, out9

# SL inside the scan window: window bar index 5 (h=6 -> 06:00 UTC) -> exit_h 5, exit ts = window_start + 5h
sl9.fetch_okx_1h_window = lambda inst, start_ms, hold_h=72, timeout=15: [
    b for b in _synth_from_midnight(sl_idx=6) if start_ms <= b[0] <= start_ms + hold_h * 3600 * 1000]
out9s = sl9.score_open_row_72h(scan_row, WIN_END + timedelta(days=1))
assert out9s["hit_sl"] is True and out9s["exit_h"] == 5 and out9s["exit_price"] == 115.0, out9s
assert out9s["score_exit_ts_utc"] == (WIN_START + timedelta(hours=5)).isoformat(), out9s
assert _CAP9["start"] == ms(SCAN_DT) and _CAP9["end"] == ms(WIN_START) + 5 * 3600 * 1000, _CAP9
assert out9s["pnl_pct"] == round(-15.2 + 0.03, 2), out9s
sl9.fetch_okx_1h_window = _fake_window

# real fetch_okx_funding_events: a 00:00 UTC (pre-entry) funding event is EXCLUDED when start = scan_ts_utc
slf9 = load_logger()
_all_ev9 = [
    {"fundingTime": str(ms(W0)), "fundingRate": "0.0100"},                       # 00:00 UTC pre-entry -> exclude
    {"fundingTime": str(ms(SCAN_DT) - 60_000), "fundingRate": "0.0200"},          # 00:24 UTC pre-scan -> exclude
    {"fundingTime": str(ms(W0) + 3 * 3600 * 1000), "fundingRate": "0.0002"},      # 03:00 UTC post-scan -> include
    {"fundingTime": str(ms(W0) + 11 * 3600 * 1000), "fundingRate": "0.0001"},     # 11:00 UTC post-scan -> include
]
def _fake_get9(url, timeout=12):
    after = int(url.split("after=")[1].split("&")[0])
    avail = sorted([e for e in _all_ev9 if int(e["fundingTime"]) < after], key=lambda e: -int(e["fundingTime"]))
    return {"code": "0", "data": avail[:100]}
slf9.get_json = _fake_get9
ev9 = slf9.fetch_okx_funding_events("AAA-USDT-SWAP", ms(SCAN_DT), ms(WIN_END))
assert [e["t"] for e in ev9] == [ms(W0) + 3 * 3600 * 1000, ms(W0) + 11 * 3600 * 1000], ev9   # 00:00/00:24 excluded
assert round(sum(e["rate"] for e in ev9) * 100.0, 4) == 0.03, ev9

# (d) legacy row without scan_ts_utc keeps the 00:00 UTC window (historical rows unchanged & reproducible)
legacy_row = {"date": "2027-01-01", "sym": "AAA", "entry_price": 100.0, "price_currency": "USDT", "status": "open"}
sl9.fetch_okx_1h_window = _fake_window
assert sl9.score_open_row_72h(legacy_row, W0 + timedelta(hours=72) - timedelta(minutes=1)) is None
outL = sl9.score_open_row_72h(legacy_row, W0 + timedelta(hours=72))
assert outL["score_status"] == "SCORED", outL
assert outL["score_window_basis"] == "legacy_day_00utc", outL
assert outL["score_window_start_utc"] == W0.isoformat() and outL["score_window_end_utc"] == (W0 + timedelta(hours=72)).isoformat(), outL
assert outL["hit_sl"] is True and outL["exit_h"] == 0 and outL["exit_price"] == 115.0, outL    # legacy: 00:00 UTC bar high 120 IS seen
assert _CAP9["start"] == ms(W0), _CAP9                                                          # legacy funding window starts 00:00 UTC
assert outL["exit_date"] == "2027-01-01" and outL["score_exit_ts_utc"] == W0.isoformat(), outL
print("FIX 9 SCAN_TS WINDOW OK: pre-entry spike excluded (0 pre-entry bars), funding from scan_ts_utc, exit at window_start+72h, legacy 00:00 UTC kept")

# ---------- 10. v1.2 5m blind-spot elimination (scan_ts_utc 00:10 -> first full 1H bar 01:00 UTC) ----------
# OKX public 5m candles fill [ceil_5m(scan_ts_utc), window_start_ms) with exact 300000ms contiguity.
#   (a) +20% spike at 00:25 UTC (after scan 00:10, before first 1H bar 01:00) DOES trigger SL via 5m bar, checked FIRST
#   (b) pre-scan spike at 00:05 UTC (before scan_ts_utc 00:10) does NOT trigger SL
#   (c) missing/gapped 5m bar -> DATA_MISSING (never silently skipped)
#   (d) exact-hour scan_ts_utc (01:00:00) skips 5m fetch cleanly
from datetime import datetime as _dt10
D10 = datetime(2027, 1, 1, tzinfo=timezone.utc)              # 00:00 UTC
SCAN10 = D10 + timedelta(minutes=10)                        # 00:10 UTC
WS10 = D10 + timedelta(hours=1)                             # 01:00 UTC first full 1H bar
WE10 = WS10 + timedelta(hours=72)

sl10 = load_logger()

def _mk5(start, end, hi_ts=None):
    """5m bars [start,end) flat 100; hi_ts maps bar-open ts -> high."""
    hi_ts = hi_ts or {}
    out, t = [], int(start)
    while t < end:
        hi = float(hi_ts.get(t, 100.0))
        out.append([t, 100.0, hi, 100.0, 100.0])
        t += 300000
    return out

def _mk1h_from(ws, last_close=90.0, sl_h=None, hi_at=None, open_at=None):
    """72 x 1H bars from ws. 1H SL checks should never preempt a 5m SL."""
    out = []
    for h in range(72):
        o, c, hi = 100.0, 100.0, 100.0
        if h == 71:
            c = last_close
        if sl_h is not None and h == sl_h:
            hi = 115.0
        if hi_at and h in hi_at:
            hi = hi_at[h]
        if open_at and h in open_at:
            o = open_at[h]
        out.append([int(ws) + h * 3600 * 1000, o, hi, min(o, c), c])
    return out

_ST10 = {"calls5": None, "calls1h": None, "fund": None}
def _fake5_10(inst, start_ms, end_ms, timeout=15):
    _ST10["calls5"] = {"inst": inst, "start": int(start_ms), "end": int(end_ms)}
    return _mk5(start_ms, end_ms, _ST10.get("hi5"))
sl10.fetch_okx_5m_window = _fake5_10
sl10.fetch_okx_1h_window = lambda inst, start_ms, hold_h=72, timeout=15: _ST10.get("bars1h") or _mk1h_from(start_ms)

def _fake_fund10(sym, start_ms, end_ms):
    _ST10["fund"] = {"sym": sym, "start": int(start_ms), "end": int(end_ms)}
    return [{"t": int(start_ms) + 60_000, "rate": 0.0001}]
sl10.get_okx_funding_events = _fake_fund10

row10 = {"date": "2027-01-01", "sym": "AAA", "entry_price": 100.0, "price_currency": "USDT", "status": "open",
         "scan_ts_utc": SCAN10.isoformat(), "entry_price_scan": 100.0}

# helper checks
assert sl10._ceil_5m_ms(ms(D10 + timedelta(minutes=10))) == ms(D10 + timedelta(minutes=10))
assert sl10._ceil_5m_ms(ms(D10 + timedelta(minutes=10, seconds=1))) == ms(D10 + timedelta(minutes=15))
assert sl10._ceil_5m_ms(ms(D10 + timedelta(minutes=59, seconds=59))) == ms(WS10)
full5 = _mk5(ms(D10 + timedelta(minutes=10)), ms(WS10))
assert len(full5) == 10 and sl10.is_contiguous_5m(full5, ms(D10 + timedelta(minutes=10)), ms(WS10)) is True
assert sl10.is_contiguous_5m([b for i, b in enumerate(full5) if i != 3], ms(D10 + timedelta(minutes=10)), ms(WS10)) is False   # interior 5m gap
assert sl10.is_contiguous_5m(full5[:9], ms(D10 + timedelta(minutes=10)), ms(WS10)) is False                                       # short (tail missing)
assert sl10.is_contiguous_5m(full5, ms(D10 + timedelta(minutes=15)), ms(WS10)) is False                                           # wrong start

# (a) +20% spike at 00:25 UTC -> SL via 5m bar at exact ts, before any 1H bar (1H also has an earlier SL at hour 0 to prove 5m wins)
_ST10["hi5"] = {ms(D10 + timedelta(minutes=25)): 120.0}
_ST10["bars1h"] = _mk1h_from(ms(WS10), last_close=90.0, sl_h=0)
out10a = sl10.score_open_row_72h(row10, WE10 + timedelta(days=1))
assert out10a["score_status"] == "SCORED" and out10a["status"] == "closed", out10a
assert out10a["hit_sl"] is True and out10a["exit_reason"] == "SL" and out10a["exit_source"] == "okx_5m_then_1h", out10a
assert out10a["exit_price"] == 115.0 and out10a["exit_h"] == 0, out10a
assert out10a["score_exit_ts_utc"] == (D10 + timedelta(minutes=25)).isoformat(), out10a
assert out10a["exit_date"] == "2027-01-01" and out10a["score_window_basis"] == "scan_ts_first_full_1h", out10a
assert out10a["score_prehour_5m_bars"] == 10, out10a
assert _ST10["calls5"] == {"inst": "AAA-USDT-SWAP", "start": ms(D10 + timedelta(minutes=10)), "end": ms(WS10)}, _ST10["calls5"]
assert _ST10["fund"] == {"sym": "AAA", "start": ms(SCAN10), "end": ms(D10 + timedelta(minutes=25))}, _ST10["fund"]
assert out10a["funding_source"] == "okx_public" and out10a["funding_pct"] == 0.01, out10a
assert out10a["pnl_pct"] == round(-15.2 + 0.01, 2), out10a

# 5m gap fill: bar opens already above SL -> exit at open (conservative)
_ST10["hi5"] = {ms(D10 + timedelta(minutes=30)): 121.0}
_ST10["bars1h"] = _mk1h_from(ms(WS10), last_close=90.0)
def _fake5_gapfill(inst, start_ms, end_ms, timeout=15):
    bars = _mk5(start_ms, end_ms, _ST10["hi5"])
    for b in bars:
        if b[0] == ms(D10 + timedelta(minutes=30)):
            b[1] = 118.0      # open above SL
    return bars
sl10.fetch_okx_5m_window = _fake5_gapfill
out10a2 = sl10.score_open_row_72h(row10, WE10 + timedelta(days=1))
assert out10a2["hit_sl"] is True and out10a2["exit_price"] == 118.0 and out10a2["exit_source"] == "okx_5m_then_1h", out10a2
assert out10a2["score_exit_ts_utc"] == (D10 + timedelta(minutes=30)).isoformat(), out10a2
sl10.fetch_okx_5m_window = _fake5_10

# (b) pre-scan spike at 00:05 UTC (BEFORE scan_ts_utc 00:10) does NOT trigger SL; 5m fetch starts at ceil_5m(00:10) not 00:00
_ST10["calls5"] = None
_ST10["hi5"] = None
def _fake5_prescan(inst, start_ms, end_ms, timeout=15):
    _ST10["calls5"] = {"inst": inst, "start": int(start_ms), "end": int(end_ms)}
    allb = _mk5(ms(D10), ms(WS10))                    # 00:00..00:55 (includes pre-scan 00:00/00:05)
    for b in allb:
        if b[0] == ms(D10 + timedelta(minutes=5)):
            b[2] = 120.0                               # pre-scan +20% spike at 00:05
    return [b for b in allb if start_ms <= b[0] < end_ms]
sl10.fetch_okx_5m_window = _fake5_prescan
_ST10["bars1h"] = _mk1h_from(ms(WS10), last_close=90.0)
out10b = sl10.score_open_row_72h(row10, WE10 + timedelta(days=1))
assert out10b["score_status"] == "SCORED" and out10b["hit_sl"] is False and out10b["exit_reason"] == "EXPIRY", out10b
assert out10b["exit_source"] == "okx_1h" and out10b["exit_price"] == 90.0 and out10b["net_ex_funding_pct"] == 9.8, out10b
assert out10b["score_prehour_5m_bars"] == 10 and out10b["score_exit_ts_utc"] == WE10.isoformat(), out10b
assert _ST10["calls5"]["start"] == ms(D10 + timedelta(minutes=10)), _ST10["calls5"]        # 00:05 never fetched/used
assert _ST10["fund"]["start"] == ms(SCAN10) and _ST10["fund"]["end"] == ms(WE10), _ST10["fund"]
sl10.fetch_okx_5m_window = _fake5_10

# (c) missing / gapped 5m -> DATA_MISSING (no silent skip; row stays open for retry)
_ST10["hi5"] = None
sl10.fetch_okx_5m_window = lambda inst, start_ms, end_ms, timeout=15: []
out10c = sl10.score_open_row_72h(row10, WE10 + timedelta(days=1))
assert out10c is not None and out10c.get("score_status") == "DATA_MISSING", out10c
assert "status" not in out10c and "hit_sl" not in out10c and "pnl_pct" not in out10c and "exit_price" not in out10c, out10c
assert "5m" in out10c["score_note"], out10c
def _fake5_gap(inst, start_ms, end_ms, timeout=15):
    return [b for i, b in enumerate(_mk5(start_ms, end_ms)) if i != 4]     # one 5m bar missing (even with no SL)
sl10.fetch_okx_5m_window = _fake5_gap
out10c2 = sl10.score_open_row_72h(row10, WE10 + timedelta(days=1))
assert out10c2.get("score_status") == "DATA_MISSING" and "status" not in out10c2, out10c2
# gapped 5m even WITH a spike in it -> still DATA_MISSING (never score on an incomplete 5m path)
def _fake5_gap_spike(inst, start_ms, end_ms, timeout=15):
    bars = _mk5(start_ms, end_ms, {ms(D10 + timedelta(minutes=25)): 120.0})
    return [b for i, b in enumerate(bars) if i != 4]
sl10.fetch_okx_5m_window = _fake5_gap_spike
out10c3 = sl10.score_open_row_72h(row10, WE10 + timedelta(days=1))
assert out10c3.get("score_status") == "DATA_MISSING" and "hit_sl" not in out10c3, out10c3
# SWAP gapped -> spot fallback contiguous -> SCORED; both gapped -> [] -> DATA_MISSING
calls10c = []
def _fake5_swap_gap_spot_ok(inst, start_ms, end_ms, timeout=15):
    calls10c.append(inst)
    if inst.endswith("-SWAP"):
        return [b for i, b in enumerate(_mk5(start_ms, end_ms)) if i != 2]
    return _mk5(start_ms, end_ms)
sl10.fetch_okx_5m_window = _fake5_swap_gap_spot_ok
_ST10["bars1h"] = _mk1h_from(ms(WS10), last_close=90.0)
out10c4 = sl10.score_open_row_72h(row10, WE10 + timedelta(days=1))
assert out10c4["score_status"] == "SCORED" and out10c4["hit_sl"] is False, out10c4
assert calls10c == ["AAA-USDT-SWAP", "AAA-USDT"], calls10c
calls10d = []
sl10.fetch_okx_5m_window = lambda inst, start_ms, end_ms, timeout=15: (calls10d.append(inst) or [b for i, b in enumerate(_mk5(start_ms, end_ms)) if i != 2])
out10c5 = sl10.score_open_row_72h(row10, WE10 + timedelta(days=1))
assert out10c5.get("score_status") == "DATA_MISSING" and calls10d == ["AAA-USDT-SWAP", "AAA-USDT"], (out10c5, calls10d)

# (d) exact-hour scan_ts_utc (01:00:00) -> NO 5m fetch, clean 1H path
_ST10["calls5"] = None
def _boom5(*a, **k):
    raise AssertionError("5m fetch must not be called when scan_ts_utc is exactly on the hour")
sl10.fetch_okx_5m_window = _boom5
row10h = dict(row10, scan_ts_utc=WS10.isoformat())
_ST10["bars1h"] = _mk1h_from(ms(WS10), last_close=90.0)
out10d = sl10.score_open_row_72h(row10h, WE10 + timedelta(days=1))
assert out10d["score_status"] == "SCORED" and out10d["hit_sl"] is False and out10d["exit_reason"] == "EXPIRY", out10d
assert out10d["score_window_basis"] == "scan_ts_first_full_1h" and out10d["score_prehour_5m_bars"] == 0, out10d
assert _ST10["calls5"] is None
# scan at 00:58 -> ceil_5m(00:58)=01:00 == window_start -> no 5m bars needed (the in-progress 00:55 bar is pre-entry) -> no fetch
row10late = dict(row10, scan_ts_utc=(D10 + timedelta(minutes=58)).isoformat())
out10d2 = sl10.score_open_row_72h(row10late, WE10 + timedelta(days=1))
assert out10d2["score_status"] == "SCORED" and out10d2["score_prehour_5m_bars"] == 0, out10d2

# legacy row without scan_ts_utc -> no 5m fetch at all
_ST10["bars1h"] = _mk1h_from(ms(D10), last_close=90.0)
out10e = sl10.score_open_row_72h({"date": "2027-01-01", "sym": "AAA", "entry_price": 100.0, "price_currency": "USDT", "status": "open"}, W0 + timedelta(hours=72))
assert out10e["score_status"] == "SCORED" and out10e["score_window_basis"] == "legacy_day_00utc" and out10e["score_prehour_5m_bars"] == 0, out10e

# fetch_okx_5m_window unit test (mocked get_json · bar=5m · after=end_ms · window filter · failure modes)
slf10 = load_logger()
s5 = ms(D10 + timedelta(minutes=10)); e5 = ms(WS10)
_all5 = [[str(s5 - 300000 + k * 300000), "100", "100", "100", "100", "0", "0", "0", "0"] for k in range(13)]  # 00:05..01:05
_pages10 = []
def _fake_get10(url, timeout=12):
    _pages10.append(url)
    assert "bar=5m" in url and "history-candles" in url and "instId=AAA-USDT-SWAP" in url, url
    after = int(url.split("after=")[1].split("&")[0])
    avail = sorted([r for r in _all5 if int(r[0]) < after], key=lambda r: -int(r[0]))
    return {"code": "0", "data": avail[:4]}     # tiny pages force pagination
slf10.get_json = _fake_get10
bars5 = slf10.fetch_okx_5m_window("AAA-USDT-SWAP", s5, e5)
assert [b[0] for b in bars5] == [s5 + k * 300000 for k in range(10)], [b[0] for b in bars5]     # [00:10,01:00) only · 00:05 excluded
assert len(_pages10) >= 2 and "after=%d" % e5 in _pages10[0]
slf10.get_json = lambda url, timeout=12: {"code": "500", "msg": "err"}
assert slf10.fetch_okx_5m_window("AAA-USDT-SWAP", s5, e5) == []
def _raise10(url, timeout=12):
    raise OSError("down")
slf10.get_json = _raise10
assert slf10.fetch_okx_5m_window("AAA-USDT-SWAP", s5, e5) == []
print("FIX 10 5M BLIND-SPOT OK: +20% spike @00:25 in scan->1H gap -> SL via 5m (okx_5m_then_1h, exact 5m ts, funding [scan,exit)); pre-scan 00:05 spike ignored; 5m gap -> DATA_MISSING; exact-hour skips 5m fetch")

print("ALL 72H SCORING TESTS PASSED")
