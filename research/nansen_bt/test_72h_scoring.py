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

# ---------- 2. daily fallback (1H unavailable) ----------
def daily(o, c, h):
    return (o, c, h, min(o, c))

sl.get_okx_1h_bars = lambda sym, date, hold_h=72: []
# (a) entry-day (d) high >= SL -> SL on day d (old logger ignored d)
sl.get_okx_candles = lambda sym, limit=30: {
    "2027-01-01": daily(100.0, 102.0, 116.0),
    "2027-01-02": daily(102.0, 103.0, 104.0),
    "2027-01-03": daily(103.0, 104.0, 105.0),
    "2027-01-04": daily(104.0, 50.0, 50.5),   # d+3: must NOT be used
}
out = sl.score_open_row_72h(row, NOW)
assert out["hit_sl"] is True and out["exit_date"] == "2027-01-01" and out["exit_price"] == 115.0, out
assert out["exit_h"] == 0 and out["exit_source"] == "okx_1dutc_fallback" and out["pnl_pct"] == -15.2, out

# (b) no SL in d..d+2 -> exit at d+2 close (= d+3 00:00 UTC = exactly 72h), NOT d+3 close
sl.get_okx_candles = lambda sym, limit=30: {
    "2027-01-01": daily(100.0, 102.0, 110.0),
    "2027-01-02": daily(102.0, 96.0, 112.0),
    "2027-01-03": daily(96.0, 90.0, 114.9),
    "2027-01-04": daily(90.0, 10.0, 10.5),    # d+3 crash -> old 96h logger would have used 10.0
}
out = sl.score_open_row_72h(row, NOW)
assert out["hit_sl"] is False and out["exit_h"] == 72 and out["exit_price"] == 90.0, out
assert out["exit_date"] == "2027-01-04" and out["pnl_pct"] == 9.8, out

# (c) SL on d+1 and d+2
sl.get_okx_candles = lambda sym, limit=30: {
    "2027-01-01": daily(100.0, 102.0, 110.0),
    "2027-01-02": daily(102.0, 103.0, 115.0),
    "2027-01-03": daily(103.0, 104.0, 105.0),
}
out = sl.score_open_row_72h(row, NOW)
assert out["hit_sl"] is True and out["exit_date"] == "2027-01-02" and out["exit_h"] == 24, out

# (d) gap day open above SL -> open fill
sl.get_okx_candles = lambda sym, limit=30: {
    "2027-01-01": daily(100.0, 102.0, 110.0),
    "2027-01-02": daily(117.0, 118.0, 119.0),
    "2027-01-03": daily(118.0, 119.0, 120.0),
}
out = sl.score_open_row_72h(row, NOW)
assert out["hit_sl"] is True and out["exit_price"] == 117.0 and out["exit_date"] == "2027-01-02", out

# (e) missing daily day -> None (retry next run; never score on incomplete 72h)
sl.get_okx_candles = lambda sym, limit=30: {
    "2027-01-01": daily(100.0, 102.0, 110.0),
    "2027-01-03": daily(103.0, 104.0, 105.0),
}
assert sl.score_open_row_72h(row, NOW) is None
print("DAILY FALLBACK OK: entry-day SL, d+2 close = 72h (d+3 ignored), d+1 gap fill, missing day -> None")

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
checked = mism = 0
bars_with_data = sum(1 for t in trades if len(bar_cache.get((t["sym"], t["date"])) or []) >= 72)
for t in trades:
    bars = bar_cache.get((t["sym"], t["date"]))
    if not bars or len(bars) < 72:
        continue
    row_t = {"date": t["date"], "sym": t["sym"], "entry_price": t["entry"], "price_currency": "USDT", "status": "open"}
    out = sl.score_open_row_72h(row_t, datetime.strptime(t["date"], "%Y-%m-%d").replace(tzinfo=timezone.utc) + timedelta(days=30))
    if out is None:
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

    # two matured open rows (entry date = 4 days before today) + one immature (yesterday)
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
    ]
    with open(sl2.LOG_PATH, "w", encoding="utf-8") as f:
        for r in base_rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    # AAA: 1H path, SL hit on entry day hour 5 (high 116)
    aaa_bars = make_1h_bars(d_m, highs=[116.0 if h == 5 else None for h in range(72)])
    # BBB: no 1H -> daily fallback, no SL, exit at d+2 close 92.0; d+3 crash ignored
    def fake_daily(sym, limit=30):
        if sym != "BBB":
            return {}
        return {
            d_d: daily(100.0, 104.0, 110.0),
            (d_m + timedelta(days=1)).strftime("%Y-%m-%d"): daily(104.0, 98.0, 112.0),
            (d_m + timedelta(days=2)).strftime("%Y-%m-%d"): daily(98.0, 92.0, 114.0),
            (d_m + timedelta(days=3)).strftime("%Y-%m-%d"): daily(92.0, 10.0, 10.0),
        }
    sl2.get_okx_1h_bars = lambda sym, date, hold_h=72: aaa_bars if (sym == "AAA" and date == d_d) else []
    sl2.get_okx_candles = fake_daily
    sl2.get_btc_regime = lambda: (today.strftime("%Y-%m-%d"), 50000.0, 55000.0, False)   # BULL_OFF -> no scan
    sl2.nansen_req = lambda method, path, body=None: (200, {"credits_remaining": 4000})
    os.environ.pop("NANSEN_API_KEY", None)
    sys.argv = ["shadow_logger.py"]
    sl2._now_utc = lambda: today + timedelta(hours=1)   # deterministic >= 00:05 UTC (passes execution-time guard)
    sl2.main()

    log2 = [json.loads(l) for l in open(sl2.LOG_PATH, encoding="utf-8") if l.strip()]
    summ2 = json.load(open(sl2.SUMMARY_PATH, encoding="utf-8"))
    by = {(r["date"], r["sym"]): r for r in log2}

    a = by[(d_d, "AAA")]
    assert a["status"] == "closed" and a["hit_sl"] is True and a["exit_h"] == 5 and a["exit_reason"] == "SL", a
    assert a["exit_price"] == 115.0 and a["pnl_pct"] == -15.2 and a["exit_source"] == "okx_1h", a
    assert a["exit_date"] == d_d, a
    for k in ("ex_inflow_usd", "ex_avg_usd", "ex_ratio", "sl_price", "tier", "hyp_a_pass", "r24_prior_pct",
              "is_repeat_open", "entry_basis", "entry_price", "inst_id", "exit_due"):
        assert a[k] == base_rows[0][k], (k, a[k])

    b_ = by[(d_d, "BBB")]
    assert b_["status"] == "closed" and b_["hit_sl"] is False and b_["exit_h"] == 72, b_
    assert b_["exit_price"] == 92.0 and b_["exit_source"] == "okx_1dutc_fallback", b_
    assert b_["exit_date"] == (d_m + timedelta(days=3)).strftime("%Y-%m-%d"), b_      # 72h mark = d+3 00:00 UTC
    assert b_["pnl_pct"] == 7.8, b_                                                 # (1-92/100)*100 - 0.2

    c = by[(d_imm, "CCC")]
    assert c["status"] == "open" and "exit_price" not in c, c                        # not matured -> untouched

    assert summ2["scored_today"] == 2 and summ2["open_count"] == 1 and summ2["closed_count"] == 2, summ2
    assert {r["sym"] for r in summ2["closed_rows"]} == {"AAA", "BBB"}
    assert summ2["win_rate_pct"] == 50.0 and summ2["avg_pnl_pct"] == round((-15.2 + 7.8) / 2, 2), summ2
    print("MOCKED MAIN OK: 2 matured rows scored (1H SL entry-day, daily 72h expiry), 1 immature untouched, summary updated")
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
def _run_scan(now_utc, flows=None, fail_syms=(), r24=None, tickers_ok=True, seed_rows=None, extra_args=()):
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
        return {sym: {"inst_id": f"{sym}-USDT-SWAP", "price_usd": 1.0, "open24h": 1.0,
                      "change_24h_pct": -1.0, "ts": "0"} for sym, ch, a, grp in universe}

    s.nansen_req = fake_nansen
    s.get_btc_regime = lambda: ("2027-01-01", 50000.0, 55000.0, True)     # BEAR on -> scan runs
    s.get_okx_tickers = fake_tickers
    s._now_utc = lambda: now_utc
    s.okx_prev_day_return = lambda sym, du: r24.get(sym, None)
    s.okx_daily_open = lambda sym, du: 1.0
    s.get_okx_1h_bars = lambda sym, date, hold_h=72: []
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

# ---------- 7D. all-API-fail guard -> scan_status="FAILED" + warning ----------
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
    assert res_d["log"] == []
    fails = [t for t in res_d["snap"]["tokens"] if t.get("failed")]
    assert len(fails) == 52, len(fails)
finally:
    shutil.rmtree(res_d["dir"], ignore_errors=True)
# (b) 30/52 = 57.7% > 50% -> FAILED
res_d2 = _run_scan(_now, fail_syms=set(_syms[:30]))
try:
    assert res_d2["summ"]["scan_status"] == "FAILED" and res_d2["summ"]["scan_failed_count"] == 30, res_d2["summ"]["scan_status"]
    assert "WARNING scan_status=FAILED" in res_d2["stderr"]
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
    assert "WARNING scan_status=FAILED" in res_d4["stderr"]
finally:
    shutil.rmtree(res_d4["dir"], ignore_errors=True)
print("FIX 4a API-FAIL GUARD OK: >50% Nansen failures or 0 OKX prices -> scan_status=FAILED + warning (exactly 50% stays scanned)")

# ---------- 7E. 1H interior gap -> clean daily fallback (d, d+1, d+2) ----------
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
# (b) score_open_row_72h rejects gappy 1H (even if get_okx_1h_bars returns it) and uses daily d..d+2
def daily(o, c, h):
    return (o, c, h, min(o, c))
row_e = {"date": "2027-01-01", "sym": "AAA", "entry_price": 100.0, "price_currency": "USDT", "status": "open"}
sl.get_okx_candles = lambda sym, limit=30: {
    "2027-01-01": daily(100.0, 102.0, 110.0),
    "2027-01-02": daily(102.0, 96.0, 112.0),
    "2027-01-03": daily(96.0, 90.0, 114.9),
    "2027-01-04": daily(90.0, 10.0, 10.5),      # d+3: never used
}
for gb in (gappy_interior, gappy_tail):
    sl.get_okx_1h_bars = lambda sym, date, hold_h=72, _gb=gb: _gb
    out_e = sl.score_open_row_72h(row_e, NOW)
    assert out_e is not None and out_e["exit_source"] == "okx_1dutc_fallback", out_e
    assert out_e["hit_sl"] is False and out_e["exit_price"] == 90.0 and out_e["exit_h"] == 72 and out_e["pnl_pct"] == 9.8, out_e
# (c) get_okx_1h_bars: swap gappy -> try spot; both gappy -> [] (falls back to daily)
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
print("FIX 4b 1H GAP OK: interior/tail gaps rejected -> daily d, d+1, d+2 fallback; spot fallback only when contiguous")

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

print("ALL 72H SCORING TESTS PASSED")
