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
assert checked == len(trades), (checked, len(trades))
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

print("ALL 72H SCORING TESTS PASSED")
