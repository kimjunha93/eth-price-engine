#!/usr/bin/env python3
"""Daily shadow logger for the validated Nansen exchange-inflow short strategy.
Rule: BTC < 50MA (free OKX BTC-USDT daily check) -> scan 52 tokens via Nansen historical-token-flow-summary
      -> log entries where exchange_net_flow_usd > +$100k AND exchange_net_flow_usd / avg > 2.0x
      -> auto-score matured 3-day positions (1x short, SL +20%, fee 0.20%).
All prices are OKX USDT (free public API, no key, 0 Nansen credits):
  - BTC regime: OKX BTC-USDT 1Dutc daily candles (last close vs 50MA)
  - per-symbol price: OKX SWAP bulk ticker (SYM-USDT-SWAP last / open24h)
  - 3-day scoring: OKX SYM-USDT-SWAP 1Dutc candles (high >= SL price, else close)
Also writes shadow_snapshot.json with every scanned token's raw result (all 52: swap_only 43 + eth_major 9)
so the '온체인 입금 숏' mini-app can show a full 52-token signal board.
"""
import json, os, sys, time, statistics, urllib.request, urllib.error
from datetime import datetime, timezone, timedelta
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

# Run from anywhere: files resolve relative to this script.
ROOT = Path(__file__).resolve().parent
BASE = os.environ.get("ONCHAIN_DATA_DIR") or str(ROOT / "data")
UNIVERSE_PATH = os.environ.get("ONCHAIN_UNIVERSE_PATH") or str(ROOT / "universe.json")
LOG_PATH = os.path.join(BASE, "shadow_log.jsonl")
SUMMARY_PATH = os.path.join(BASE, "shadow_summary.json")
SNAPSHOT_PATH = os.path.join(BASE, "shadow_snapshot.json")

# ---------- OKX 공개 API (키 불필요 · 0 Nansen 크레딧) ----------
OKX_BASE = "https://www.okx.com/api/v5/market"
OKX_TICKERS_URL = f"{OKX_BASE}/tickers?instType=SWAP"
OKX_CANDLES_URL = f"{OKX_BASE}/candles?instId={{inst}}&bar=1Dutc&limit={{limit}}"
OKX_BTC_INST = "BTC-USDT"   # 50일선 레짐 기준: OKX BTC-USDT 현물 일봉(UTC)
CURRENCY = "USDT"

ETH_MAJORS = [
    ("AAVE", "ethereum", "0x7fc66500c84a76ad7e9c93437bfc5ac33e2ddae9"),
    ("LINK", "ethereum", "0x514910771af9ca656af840dff83e8264ecf986ca"),
    ("UNI",  "ethereum", "0x1f9840a85d5af5bf1d1762f925bdaddc4201f984"),
    ("ARB",  "ethereum", "0xb50721bcf8d664c30412cfbc6cf7a15145234ad1"),
    ("ONDO", "ethereum", "0xfaba6f8e4a5e8ab82f62fe7c39859fa577269be3"),
    ("ENA",  "ethereum", "0x57e114b691db790c35207b2e685d4a43181e6061"),
    ("LDO",  "ethereum", "0x5a98fcbea516cf06857215779fd812ca3bef1b32"),
    ("CRV",  "ethereum", "0xd533a949740bb3306d119cc777fa900ba034cd52"),
    ("PEPE", "ethereum", "0x6982508145454ce325ddbe47a25d4ec3d2311933"),
]

FEE_PCT = 0.20
SL_PCT = 20.0
MIN_INFLOW_USD = 100_000.0
MIN_RATIO = 2.0
HOLD_DAYS = 3
# WATCH(진입 대기) = 확정 직전 관찰 구간
WATCH_INFLOW_USD = 50_000.0
WATCH_RATIO = 1.5
MIN_SCAN_CREDITS = 260

def get_json(url, timeout=12):
    req = urllib.request.Request(url, headers={"User-Agent": "onchain-short-shadow/1.0"})
    return json.loads(urllib.request.urlopen(req, timeout=timeout).read().decode())

def nansen_req(method, path, body=None):
    key = os.environ.get("NANSEN_API_KEY", "")
    if not key:
        return 0, None
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        f"https://api.nansen.ai{path}", data=data,
        headers={"apikey": key, "Content-Type": "application/json", "User-Agent": "onchain-short-shadow/1.0"},
        method=method,
    )
    for _ in range(2):
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.status, json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            if e.code == 429:
                time.sleep(1.5)
                continue
            return e.code, None
        except Exception:
            time.sleep(0.5)
    return 0, None

def load_log():
    if not os.path.exists(LOG_PATH):
        return []
    out = []
    with open(LOG_PATH, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out

def save_log(rows):
    with open(LOG_PATH, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default

def okx_inst_id(sym):
    return f"{sym}-{CURRENCY}-SWAP"

def get_okx_tickers(timeout=15):
    """OKX SWAP 벌크 티커 1회 호출 → {SYM: {inst_id, price_usd, open24h, change_24h_pct, ts}}."""
    try:
        j = get_json(OKX_TICKERS_URL, timeout=timeout)
        if str(j.get("code")) != "0":
            return {}
    except Exception:
        return {}
    out = {}
    for t in j.get("data") or []:
        iid = t.get("instId") or ""
        suffix = f"-{CURRENCY}-SWAP"
        if not iid.endswith(suffix):
            continue
        try:
            last = float(t.get("last") or 0)
            o24 = float(t.get("open24h") or 0)
        except Exception:
            continue
        if last <= 0:
            continue
        sym = iid[:-len(suffix)]
        out[sym] = {
            "inst_id": iid,
            "price_usd": last,
            "open24h": o24,
            "change_24h_pct": round((last / o24 - 1.0) * 100.0, 2) if o24 > 0 else None,
            "ts": t.get("ts"),
        }
    return out

def okx_daily_candles(inst, limit=60, timeout=15):
    """OKX 1Dutc 일봉 → {'YYYY-MM-DD': (open, close, high, low)} (USDT). 최근/당일 미완성 봉 포함."""
    j = get_json(OKX_CANDLES_URL.format(inst=inst, limit=limit), timeout=timeout)
    if str(j.get("code")) != "0":
        return {}
    out = {}
    for r in j.get("data") or []:
        d = datetime.fromtimestamp(int(r[0]) / 1000, tz=timezone.utc).strftime("%Y-%m-%d")
        # OKX 일봉: [ts, open, high, low, close, vol, ...]
        out[d] = (float(r[1]), float(r[4]), float(r[2]), float(r[3]))
    return out

def get_okx_candles(sym, limit=30):
    try:
        return okx_daily_candles(okx_inst_id(sym), limit=limit)
    except Exception:
        return {}

def get_btc_regime():
    """OKX BTC-USDT 1Dutc 일봉: 마지막 종가(당일 진행 중 봉이면 현재가) vs 50일선 (USDT)."""
    candles = okx_daily_candles(OKX_BTC_INST, limit=60)
    rows = sorted(candles.items())
    if len(rows) < 50:
        raise RuntimeError("OKX BTC candles unavailable")
    closes = [c[1] for _, c in rows]
    last_date, last_close = rows[-1][0], closes[-1]
    ma50 = statistics.mean(closes[-50:])
    return last_date, last_close, ma50, (last_close < ma50)

# ---------- 52종 시그널 보드용 분류 로직 (0 크레딧, 순수 계산) ----------

def classify_tier(ex_inflow_usd, ex_ratio):
    """SHORT: +$100k 초과 & 2.0배 초과 / WATCH: 확정 직전 관찰 / IDLE: 그 외."""
    ex = float(ex_inflow_usd or 0.0)
    r = float(ex_ratio or 0.0)
    if ex > MIN_INFLOW_USD and r > MIN_RATIO:
        return "SHORT"
    if (ex > WATCH_INFLOW_USD and r > WATCH_RATIO) or ex > MIN_INFLOW_USD or r > MIN_RATIO:
        return "WATCH"
    return "IDLE"

def proximity_score(ex_inflow_usd, ex_ratio):
    """유입($100k 기준) 50점 + 배수(2.0x 기준) 50점, 0~100 캡."""
    ex = max(0.0, float(ex_inflow_usd or 0.0))
    r = max(0.0, float(ex_ratio or 0.0))
    score = min(1.0, ex / MIN_INFLOW_USD) * 50.0 + min(1.0, r / MIN_RATIO) * 50.0
    return round(min(100.0, score), 1)

def _fmt_short_usd(v):
    v = float(v or 0.0)
    if v >= 1000:
        return f"+${round(v / 1000):.0f}k"
    return f"+${max(0, round(v)):.0f}"

def missing_hint(ex_inflow_usd, ex_ratio):
    """WATCH 종목이 확정(+$100k & 2.0x↑)까지 얼마나 부족한지 한 줄 힌트."""
    ex = float(ex_inflow_usd or 0.0)
    r = float(ex_ratio or 0.0)
    d_in = max(0.0, MIN_INFLOW_USD - ex)
    d_r = max(0.0, MIN_RATIO - r)
    if d_in > 0 and d_r > 0:
        if d_in <= 25_000 and d_r <= 0.25:
            return "둘 다 턱밑"
        return f"유입 {_fmt_short_usd(d_in)} · 배수 {d_r:.1f}x 부족"
    if d_in > 0:
        return f"유입 {_fmt_short_usd(d_in)} 부족"
    if d_r > 0:
        return f"배수 {d_r:.1f}x 부족"
    return ""

def make_token(sym, chain, group, price_usd=None, change_24h_pct=None, ex_inflow_usd=None, ex_avg_usd=None,
               ex_ratio=None, entry_price=None, sl_price=None, exit_due=None,
               failed=False):
    has_data = ex_inflow_usd is not None
    tier = classify_tier(ex_inflow_usd, ex_ratio) if has_data else "IDLE"
    tok = {
        "sym": sym,
        "group": group,
        "chain": chain,
        "inst_id": okx_inst_id(sym),
        "price_usd": round(float(price_usd), 8) if price_usd else None,
        "change_24h_pct": round(float(change_24h_pct), 2) if change_24h_pct is not None else None,
        "ex_inflow_usd": round(float(ex_inflow_usd), 0) if has_data else None,
        "ex_avg_usd": round(float(ex_avg_usd), 0) if ex_avg_usd is not None else None,
        "ex_ratio": round(float(ex_ratio), 2) if ex_ratio is not None else None,
        "tier": tier,
        "score": proximity_score(ex_inflow_usd, ex_ratio) if has_data else 0.0,
        "missing_hint": None,
    }
    if tier == "SHORT":
        px = entry_price if entry_price is not None else price_usd
        if px:
            tok["entry_price"] = round(float(px), 8)
            tok["price_currency"] = CURRENCY
        if sl_price is None and px:
            sl_price = float(px) * (1.0 + SL_PCT / 100.0)
        tok["sl_price"] = round(float(sl_price), 8) if sl_price else None
        tok["exit_due"] = exit_due
    if tier == "WATCH":
        tok["missing_hint"] = missing_hint(ex_inflow_usd, ex_ratio)
    if failed:
        tok["failed"] = True
        tok["pending_first_scan"] = False
    return tok

def load_universe():
    with open(UNIVERSE_PATH, encoding="utf-8") as f:
        swap_only = json.load(f)
    return [(s, c, a, "swap_only") for s, c, a in swap_only] + [(s, c, a, "eth_major") for s, c, a in ETH_MAJORS]

def seeded_tokens():
    """첫 스캔 전 초기 스냅샷: 52종 전부 IDLE + 스캔 대기."""
    return [{
        "sym": s, "group": g, "chain": c, "inst_id": okx_inst_id(s),
        "price_usd": None, "change_24h_pct": None,
        "ex_inflow_usd": None, "ex_avg_usd": None, "ex_ratio": None,
        "tier": "IDLE", "score": 0.0, "missing_hint": None, "pending_first_scan": True,
    } for s, c, a, g in load_universe()]

def counts_of(tokens):
    return {
        "short": sum(1 for t in tokens if t.get("tier") == "SHORT"),
        "watch": sum(1 for t in tokens if t.get("tier") == "WATCH"),
        "idle": sum(1 for t in tokens if t.get("tier") not in ("SHORT", "WATCH")),
    }

def read_snapshot():
    snap = load_json(SNAPSHOT_PATH, None)
    return snap if isinstance(snap, dict) else {}

def seed_snapshot_if_missing():
    """shadow_snapshot.json 이 없을 때만 우주(52종)에서 초기 스냅샷을 심는다. Nansen 호출 0."""
    if os.path.exists(SNAPSHOT_PATH):
        return False
    tokens = seeded_tokens()
    snap = {
        "updated_at": None,
        "currency": CURRENCY,
        "price_source": "OKX",
        "btc_inst": OKX_BTC_INST,
        "btc_date": None,
        "btc_close_usd": None,
        "btc_ma50_usd": None,
        "regime": None,
        "credits_remaining": None,
        "scanned_today": 0,
        "pending_first_scan": True,
        "counts": counts_of(tokens),
        "tokens": tokens,
    }
    with open(SNAPSHOT_PATH, "w", encoding="utf-8") as f:
        json.dump(snap, f, ensure_ascii=False, indent=2)
    return True

def main():
    dry_run = "--dry-run" in sys.argv
    if not dry_run:
        os.makedirs(BASE, exist_ok=True)

    # 초기 스냅샷 시드 전용 모드 (Nansen 호출 없음, 로그/요약 건드리지 않음)
    if "--seed-snapshot" in sys.argv:
        created = False if dry_run else seed_snapshot_if_missing()
        snap = read_snapshot() or {"tokens": seeded_tokens(), "counts": counts_of(seeded_tokens())}
        print(json.dumps({
            "seeded": created,
            "snapshot_path": SNAPSHOT_PATH,
            "token_count": len(snap.get("tokens") or []),
            "counts": snap.get("counts"),
            "pending_first_scan": snap.get("pending_first_scan"),
            "dry_run": dry_run,
        }, ensure_ascii=False, indent=2))
        return

    now_utc = datetime.now(timezone.utc)
    today_utc = now_utc.strftime("%Y-%m-%d")
    frm = (now_utc - timedelta(days=3)).strftime("%Y-%m-%dT00:00:00Z")
    to  = now_utc.strftime("%Y-%m-%dT00:00:00Z")

    btc_date, btc_close, btc_ma50, is_bear = get_btc_regime()
    st_acct, acct = nansen_req("GET", "/api/v1/account")
    credits_before = (acct or {}).get("credits_remaining") if st_acct == 200 else None
    has_key = bool(os.environ.get("NANSEN_API_KEY", ""))

    log_rows = load_log()
    existing_keys = {(r["date"], r["sym"]) for r in log_rows}
    existing_by_key = {(r["date"], r["sym"]): r for r in log_rows}

    # 1. Score matured open shadow trades (0 Nansen credits!)
    scored_now = []
    for r in log_rows:
        if r.get("status") != "open":
            continue
        entry_dt = datetime.strptime(r["date"], "%Y-%m-%d").replace(tzinfo=timezone.utc)
        age_days = (now_utc - entry_dt).days
        if age_days < HOLD_DAYS:
            continue
        if (r.get("price_currency") or CURRENCY) != CURRENCY:
            continue  # 통화 단위가 다른(레거시 KRW) 기록은 USDT 캔들로 채점하지 않는다
        bd = get_okx_candles(r["sym"])
        p0 = r["entry_price"]
        exit_p, hit_sl, exit_date = None, False, None
        for k in range(1, HOLD_DAYS + 1):
            dk = (entry_dt + timedelta(days=k)).strftime("%Y-%m-%d")
            if dk not in bd:
                continue
            _, ck, hk, _ = bd[dk]
            if (hk / p0 - 1.0) * 100.0 >= SL_PCT:
                exit_p = p0 * (1.0 + SL_PCT / 100.0)
                hit_sl = True
                exit_date = dk
                break
            exit_p = ck
            exit_date = dk
        if exit_p is None:
            continue
        pnl_pct = (1.0 - exit_p / p0) * 100.0 - FEE_PCT
        r["status"] = "closed"
        r["exit_date"] = exit_date
        r["exit_price"] = round(exit_p, 8)
        r["hit_sl"] = hit_sl
        r["pnl_pct"] = round(pnl_pct, 2)
        scored_now.append(r)

    # 기존 스냅샷(또는 첫 시드) 확보 — 09:14 첫 스캔 전에도 52종이 보이도록.
    if not dry_run:
        seed_snapshot_if_missing()
    prev_snapshot = read_snapshot()

    # 2. Scan Nansen ONLY when BTC < 50MA (0 credits during bull regime!)
    new_hits = []
    scanned = 0
    scan_status = "dry_run"
    scan_tokens = None
    if dry_run:
        scan_status = "dry_run"
    elif not is_bear:
        scan_status = "bull_off"
    elif not has_key:
        scan_status = "no_api_key"
    elif credits_before is not None and credits_before < MIN_SCAN_CREDITS:
        scan_status = "low_credits"
    else:
        scan_status = "scanned"
        universe = load_universe()
        okx_tickers = get_okx_tickers()

        def scan_one(item):
            sym, ch, addr, grp = item
            tk = okx_tickers.get(sym) or {}
            px = float(tk.get("price_usd") or 0.0)
            chg = tk.get("change_24h_pct")
            # 이미 오늘 숏으로 기록된 종목은 Nansen 재호출 없이 로그 값 재사용(크레딧 절약)
            if (today_utc, sym) in existing_keys:
                return ("existing", {"sym": sym, "chain": ch, "group": grp, "px": px, "chg": chg})
            st, j = nansen_req("POST", "/api/v1/tgm/historical-token-flow-summary", {
                "chain": ch, "token_address": addr,
                "date_range": {"from": frm, "to": to},
            })
            if st != 200 or not isinstance(j, dict) or not j.get("data"):
                return ("failed", {"sym": sym, "chain": ch, "group": grp, "px": px, "chg": chg, "status": st})
            x = j["data"][0]
            ex = x.get("exchange_net_flow_usd") or 0.0
            ea = x.get("exchange_avg_flow_usd") or 0.0
            ratio = (ex / ea) if ea and ea > 0 else 0.0
            return ("ok", {"sym": sym, "chain": ch, "group": grp, "px": px, "chg": chg, "ex": ex, "ea": ea, "ratio": ratio})

        scanned = len(universe)
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(scan_one, universe))

        exit_due = (now_utc + timedelta(days=HOLD_DAYS)).strftime("%Y-%m-%d")
        tokens = []
        for kind, d in results:
            sym, ch, grp, px, chg = d["sym"], d["chain"], d["group"], d["px"], d.get("chg")
            if kind == "existing":
                row = existing_by_key[(today_utc, sym)]
                tokens.append(make_token(
                    sym, ch, grp, price_usd=px, change_24h_pct=chg,
                    ex_inflow_usd=row.get("ex_inflow_usd"), ex_avg_usd=row.get("ex_avg_usd"),
                    ex_ratio=row.get("ex_ratio"), entry_price=row.get("entry_price"),
                    sl_price=row.get("sl_price"), exit_due=row.get("exit_due"),
                ))
                continue
            if kind == "failed":
                tokens.append(make_token(sym, ch, grp, price_usd=px, change_24h_pct=chg, failed=True))
                continue
            ex, ea, ratio = d["ex"], d["ea"], d["ratio"]
            tier = classify_tier(ex, ratio)
            if tier == "SHORT" and px > 0:
                hit = {
                    "date": today_utc, "sym": sym, "group": grp, "chain": ch,
                    "ex_inflow_usd": round(ex, 0), "ex_avg_usd": round(ea, 0),
                    "ex_ratio": round(ratio, 2),
                    "entry_price": round(px, 8), "sl_price": round(px * (1 + SL_PCT / 100.0), 8),
                    "price_currency": CURRENCY, "inst_id": okx_inst_id(sym),
                    "exit_due": exit_due,
                    "status": "open",
                }
                log_rows.append(hit)
                new_hits.append(hit)
                existing_keys.add((today_utc, sym))
                tokens.append(make_token(
                    sym, ch, grp, price_usd=px, change_24h_pct=chg, ex_inflow_usd=ex, ex_avg_usd=ea, ex_ratio=ratio,
                    entry_price=px, sl_price=hit["sl_price"], exit_due=exit_due,
                ))
            else:
                tokens.append(make_token(
                    sym, ch, grp, price_usd=px, change_24h_pct=chg, ex_inflow_usd=ex, ex_avg_usd=ea, ex_ratio=ratio,
                    entry_price=px if tier == "SHORT" else None,
                    exit_due=exit_due if tier == "SHORT" else None,
                ))
        scan_tokens = tokens

    if not dry_run:
        save_log(log_rows)

    st_a2, acct2 = nansen_req("GET", "/api/v1/account")
    credits_after = (acct2 or {}).get("credits_remaining") if st_a2 == 200 else credits_before

    # 3. shadow_snapshot.json (52종 전 종목)
    if scan_tokens is not None:
        snap_tokens = scan_tokens
    else:
        snap_tokens = prev_snapshot.get("tokens") or seeded_tokens()

    snapshot = {
        "updated_at": now_utc.isoformat(),
        "currency": CURRENCY,
        "price_source": "OKX",
        "btc_inst": OKX_BTC_INST,
        "btc_date": btc_date,
        "btc_close_usd": round(btc_close, 2),
        "btc_ma50_usd": round(btc_ma50, 2),
        "btc_gap_pct": round((btc_close / btc_ma50 - 1.0) * 100.0, 2) if btc_ma50 else 0.0,
        "regime": "BEAR_SHORT_ON" if is_bear else "BULL_OFF",
        "credits_remaining": credits_after,
        "scanned_today": scanned,
        "scan_status": scan_status,
        "pending_first_scan": all(bool(t.get("pending_first_scan")) for t in snap_tokens) if snap_tokens else True,
        "counts": counts_of(snap_tokens),
        "tokens": snap_tokens,
    }
    if not dry_run:
        with open(SNAPSHOT_PATH, "w", encoding="utf-8") as f:
            json.dump(snapshot, f, ensure_ascii=False, indent=2)

    closed = [r for r in log_rows if r.get("status") == "closed"]
    open_pos = [r for r in log_rows if r.get("status") == "open"]
    wr = (sum(1 for r in closed if r["pnl_pct"] > 0) / len(closed) * 100.0) if closed else 0.0
    avg_pnl = statistics.mean(r["pnl_pct"] for r in closed) if closed else 0.0

    watch_tokens = [t for t in snap_tokens if t.get("tier") == "WATCH"]
    watch_tokens.sort(key=lambda t: (-float(t.get("score") or 0.0), -float(t.get("ex_inflow_usd") or 0.0), t.get("sym") or ""))

    summary = {
        "updated_at": now_utc.isoformat(),
        "currency": CURRENCY,
        "price_source": "OKX",
        "btc_inst": OKX_BTC_INST,
        "btc_date": btc_date,
        "btc_close_usd": round(btc_close, 2),
        "btc_ma50_usd": round(btc_ma50, 2),
        "btc_gap_pct": round((btc_close / btc_ma50 - 1.0) * 100.0, 2) if btc_ma50 else 0.0,
        "regime": "BEAR_SHORT_ON" if is_bear else "BULL_OFF",
        "credits_remaining": credits_after,
        "scanned_today": scanned,
        "scan_status": scan_status,
        "new_hits_today": len(new_hits),
        "scored_today": len(scored_now),
        "open_count": len(open_pos),
        "closed_count": len(closed),
        "win_rate_pct": round(wr, 1),
        "avg_pnl_pct": round(avg_pnl, 2),
        "counts": counts_of(snap_tokens),
        "watch_count": len(watch_tokens),
        "top_watch": watch_tokens[:5],
        "new_hits": new_hits,
        "scored_now": scored_now,
    }
    if not dry_run:
        with open(SUMMARY_PATH, "w", encoding="utf-8") as f:
            json.dump(summary, f, ensure_ascii=False, indent=2)
    print(json.dumps(summary, ensure_ascii=False, indent=2))

if __name__ == "__main__":
    main()
