import json
import os
import statistics
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from flask import Flask, jsonify, send_from_directory

ROOT = Path(__file__).resolve().parent
app = Flask(__name__)

# Data files live in ./data next to this file; override with env vars if mounted elsewhere.
BASE = os.environ.get("ONCHAIN_DATA_DIR") or str(ROOT / "data")
LOG_PATH = os.path.join(BASE, "shadow_log.jsonl")
SUMMARY_PATH = os.path.join(BASE, "shadow_summary.json")
SNAPSHOT_PATH = os.path.join(BASE, "shadow_snapshot.json")
UNIVERSE_PATH = os.environ.get("ONCHAIN_UNIVERSE_PATH") or str(ROOT / "universe.json")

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

TIER_ORDER = {"SHORT": 0, "WATCH": 1, "IDLE": 2}

# 확정된 모의 배분 규칙: 진입일(date)별 ex_ratio 상위 최대 3종목 균등, 1종목 상한 50%
ALLOC_MAX_N = 3
ALLOC_CAP = 0.50
ALLOC_RULE = "최대 3종목 균등 (상한 50%)"

# OKX 공개 API (키 불필요 · 0 Nansen 크레딧) — 가격 기준 통화 USDT
CURRENCY = "USDT"
OKX_BASE = "https://www.okx.com/api/v5/market"
OKX_TICKERS_URL = f"{OKX_BASE}/tickers?instType=SWAP"
OKX_CANDLES_URL = f"{OKX_BASE}/candles?instId={{inst}}&bar=1Dutc&limit={{limit}}"
OKX_BTC_INST = "BTC-USDT"          # 50일선 레짐: OKX BTC-USDT 현물 일봉(UTC)
FEE_PCT = 0.20                     # 1배 숏 · 왕복 수수료 0.20%

PRICE_SOURCE = "OKX"


def compute_allocations(rows, max_n=ALLOC_MAX_N, cap=ALLOC_CAP):
    """진입일(date)별로 ex_ratio 내림차순 상위 max_n종목 선정 후 weight = min(cap, 1/len(chosen)).

    1종목 -> 50% / 2종목 -> 50%·50% / 3종목 이상 -> 상위 3종목 33.33%씩, 나머지는 0%.
    반환: rows와 같은 순서의 weight(0~1) 리스트.
    """
    weights = [0.0] * len(rows)
    by_date = {}
    for i, r in enumerate(rows):
        by_date.setdefault(r.get("date") or "", []).append((i, r))
    for group in by_date.values():
        ranked = sorted(group, key=lambda ir: (
            -float(ir[1].get("ex_ratio") or 0.0),
            ir[1].get("sym") or "",
            ir[0],
        ))
        chosen = ranked[:max_n]
        if not chosen:
            continue
        w = min(cap, 1.0 / len(chosen))
        for i, _ in chosen:
            weights[i] = w
    return weights


def pct_of_weight(w):
    return round(float(w) * 100.0, 2)


def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def load_jsonl(path):
    if not os.path.exists(path):
        return []
    out = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    out.append(json.loads(line))
    except Exception:
        pass
    return out


def fallback_tokens():
    """shadow_snapshot.json 이 아직 없을 때: 우주 52종(선물전용 43 + ETH 정품 9)을 스캔 대기로."""
    tokens = []
    swap_only = load_json(UNIVERSE_PATH, [])
    for s, c, a in swap_only:
        tokens.append({"sym": s, "group": "swap_only", "chain": c, "tier": "IDLE", "score": 0.0,
                       "ex_inflow_usd": None, "ex_ratio": None, "pending_first_scan": True})
    for s, c, a in ETH_MAJORS:
        tokens.append({"sym": s, "group": "eth_major", "chain": c, "tier": "IDLE", "score": 0.0,
                       "ex_inflow_usd": None, "ex_ratio": None, "pending_first_scan": True})
    return tokens


def sort_tokens(tokens):
    return sorted(tokens, key=lambda t: (
        TIER_ORDER.get(t.get("tier") or "IDLE", 2),
        -float(t.get("score") or 0.0),
        -float(t.get("ex_inflow_usd") or 0.0),
        t.get("sym") or "",
    ))


def count_tiers(tokens):
    return {
        "short": sum(1 for t in tokens if t.get("tier") == "SHORT"),
        "watch": sum(1 for t in tokens if t.get("tier") == "WATCH"),
        "idle": sum(1 for t in tokens if t.get("tier") not in ("SHORT", "WATCH")),
    }


# ---------- OKX 공개 API (1회 벌크 호출 · 무료) ----------

def _okx_get(url, timeout):
    req = urllib.request.Request(url, headers={"User-Agent": "onchain-short-dash/1.0"})
    return json.loads(urllib.request.urlopen(req, timeout=timeout).read().decode())


def fetch_okx_tickers(timeout=4.0):
    """OKX SWAP 벌크 티커 1회 호출 → {SYM: {inst_id, price_usd, change_24h_pct, ts}} (USDT)."""
    try:
        j = _okx_get(OKX_TICKERS_URL, timeout)
        if str(j.get("code")) != "0":
            return {}
        suffix = f"-{CURRENCY}-SWAP"
        out = {}
        for t in j.get("data") or []:
            iid = t.get("instId") or ""
            if not iid.endswith(suffix):
                continue
            try:
                last = float(t.get("last") or 0)
                o24 = float(t.get("open24h") or 0)
            except Exception:
                continue
            if last <= 0:
                continue
            out[iid[: -len(suffix)]] = {
                "inst_id": iid,
                "price_usd": last,
                "change_24h_pct": round((last / o24 - 1.0) * 100.0, 2) if o24 > 0 else None,
                "ts": t.get("ts"),
            }
        return out
    except Exception:
        return {}


def fetch_btc_live(timeout=4.0):
    """OKX BTC-USDT 1Dutc 일봉 50개 → 마지막 종가 vs 50일선 (USDT)."""
    try:
        j = _okx_get(OKX_CANDLES_URL.format(inst=OKX_BTC_INST, limit=60), timeout)
        if str(j.get("code")) != "0":
            return None
        rows = sorted(j.get("data") or [], key=lambda r: int(r[0]))
        closes = [float(r[4]) for r in rows][-50:]
        if len(closes) < 50:
            return None
        close = closes[-1]
        ma50 = statistics.mean(closes)
        last_date = datetime.fromtimestamp(int(rows[-1][0]) / 1000, tz=timezone.utc).strftime("%Y-%m-%d")
        return {
            "btc_date": last_date,
            "btc_close_usd": round(close, 2),
            "btc_ma50_usd": round(ma50, 2),
            "btc_gap_pct": round((close / ma50 - 1.0) * 100.0, 2),
            "regime": "BEAR_SHORT_ON" if close < ma50 else "BULL_OFF",
        }
    except Exception:
        return None


def enrich_open_row(row, tickers):
    """미결제 숏 행에 OKX 실시간 가격·미실현 손익(1배 숏, 수수료 0.20% 차감) 부착."""
    r = dict(row)
    sym = r.get("sym") or ""
    r["inst_id"] = r.get("inst_id") or f"{sym}-{CURRENCY}-SWAP"
    r["price_currency"] = r.get("price_currency") or CURRENCY
    tk = tickers.get(sym) or {}
    live_px = tk.get("price_usd")
    r["price_live"] = bool(live_px)
    if not live_px:
        r["live_price_usd"] = None
        r["live_pnl_pct"] = None
        r["live_gross_pct"] = None
        r["sl_dist_pct"] = None
        return r
    r["live_price_usd"] = live_px
    r["change_24h_pct"] = tk.get("change_24h_pct")
    entry = float(r.get("entry_price") or 0.0)
    sl = float(r.get("sl_price") or 0.0)
    if entry > 0:
        gross = (entry - live_px) / entry * 100.0  # 1배 숏: 진입가 - 현재가
        r["live_gross_pct"] = round(gross, 2)
        r["live_pnl_pct"] = round(gross - FEE_PCT, 2)
    else:
        r["live_gross_pct"] = None
        r["live_pnl_pct"] = None
    r["sl_dist_pct"] = round((sl - live_px) / live_px * 100.0, 2) if (sl > 0 and live_px > 0) else None
    return r


def enrich_token(tok, tickers):
    """52종 토큰에 OKX 실시간 $가격 / 24h 변동률 부착 (실패 시 스냅샷 저장값 유지)."""
    t = dict(tok)
    sym = t.get("sym") or ""
    t["inst_id"] = t.get("inst_id") or f"{sym}-{CURRENCY}-SWAP"
    tk = tickers.get(sym) or {}
    if tk.get("price_usd"):
        t["price_usd"] = tk["price_usd"]
        t["change_24h_pct"] = tk.get("change_24h_pct")
        t["price_live"] = True
    else:
        t["price_live"] = False
        t.setdefault("price_usd", None)
        t.setdefault("change_24h_pct", None)
    return t


def build_state(live=True, timeout=3.5):
    summary = load_json(SUMMARY_PATH, {})
    snapshot = load_json(SNAPSHOT_PATH, {})
    rows = load_jsonl(LOG_PATH)

    live_btc = fetch_btc_live(timeout=timeout) if live else None
    tickers = fetch_okx_tickers(timeout=timeout) if live else {}
    live_ok = bool(tickers)

    if live_btc:
        btc = live_btc
    else:
        c = summary.get("btc_close_usd")
        if c is None:
            c = snapshot.get("btc_close_usd")
        m = summary.get("btc_ma50_usd")
        if m is None:
            m = snapshot.get("btc_ma50_usd")
        gap = summary.get("btc_gap_pct")
        if gap is None:
            gap = snapshot.get("btc_gap_pct")
        if gap is None:
            gap = round((c / m - 1.0) * 100.0, 2) if (c and m) else 0.0
        btc = {
            "btc_date": summary.get("btc_date") or snapshot.get("btc_date") or "",
            "btc_close_usd": c,
            "btc_ma50_usd": m,
            "btc_gap_pct": gap,
            "regime": summary.get("regime") or snapshot.get("regime") or "",
        }

    # 진입일별 배분(상위 3종목 · 상한 50%) — 모든 기록에 적용해 open/closed 행에 싣는다
    alloc_weights = compute_allocations(rows)
    annotated = []
    for i, r in enumerate(rows):
        row = dict(r)
        row["alloc_pct"] = pct_of_weight(alloc_weights[i])
        row["weight_pct"] = row["alloc_pct"]
        row["alloc_weight"] = alloc_weights[i]
        annotated.append(row)

    open_rows = [r for r in annotated if r.get("status") == "open"]
    closed_rows = [r for r in annotated if r.get("status") == "closed"]

    open_rows = [enrich_open_row(r, tickers) for r in open_rows]

    eq = 10_000_000.0
    wins = 0
    for r in sorted(closed_rows, key=lambda x: x.get("exit_date") or x.get("date") or ""):
        p = float(r.get("pnl_pct") or 0.0)
        if p > 0:
            wins += 1
        w = float(r.get("alloc_weight") or 0.0)
        eq *= (1.0 + p * w / 100.0)  # date별 최대 3종목 균등 · 1종목 상한 50%

    raw_tokens = snapshot.get("tokens") or fallback_tokens()
    tokens = [enrich_token(t, tickers) for t in sort_tokens(raw_tokens)]
    counts = count_tiers(tokens)
    pending_first = snapshot.get("pending_first_scan")
    if pending_first is None:
        pending_first = all(bool(t.get("pending_first_scan")) for t in tokens) if tokens else True

    credits = summary.get("credits_remaining")
    if credits is None:
        credits = snapshot.get("credits_remaining")

    return {
        "currency": CURRENCY,
        "price_source": PRICE_SOURCE,
        "btc_inst": OKX_BTC_INST,
        "live_prices": live_ok,
        "btc_live": bool(live_btc),
        "live_updated_at": datetime.now(timezone.utc).isoformat() if live_ok else None,
        "fee_pct": FEE_PCT,
        "regime": btc["regime"],
        "btc_close_usd": btc["btc_close_usd"],
        "btc_ma50_usd": btc["btc_ma50_usd"],
        "btc_gap_pct": btc["btc_gap_pct"],
        "btc_date": btc.get("btc_date") or summary.get("btc_date") or snapshot.get("btc_date") or "",
        "credits_remaining": credits,
        "last_scan": summary.get("updated_at") or snapshot.get("updated_at") or "",
        "snapshot_updated_at": snapshot.get("updated_at") or "",
        "pending_first_scan": bool(pending_first),
        "scanned_today": snapshot.get("scanned_today", 0),
        "token_count": len(tokens),
        "counts": counts,
        "tokens": tokens,
        "open_count": len(open_rows),
        "closed_count": len(closed_rows),
        "win_rate_pct": round(wins / len(closed_rows) * 100.0, 1) if closed_rows else 0.0,
        "avg_pnl_pct": round(statistics.mean(float(r.get("pnl_pct") or 0.0) for r in closed_rows), 2) if closed_rows else 0.0,
        "shadow_equity_krw": round(eq),
        "shadow_ret_pct": round((eq / 10_000_000.0 - 1.0) * 100.0, 2),
        "alloc_rule": ALLOC_RULE,
        "alloc_max_n": ALLOC_MAX_N,
        "alloc_cap_pct": round(ALLOC_CAP * 100.0, 2),
        "open_rows": sorted(open_rows, key=lambda x: (-float(x.get("ex_ratio") or 0), x.get("sym") or ""))[:30],
        "closed_rows": sorted(closed_rows, key=lambda x: (x.get("exit_date") or x.get("date") or ""), reverse=True)[:30],
        "bt_ref": {
            "n_total": 45,
            "wr_pct": 80.0,
            "avg_pct": 6.26,
            "groups": [
                {"name": "빗썸×OKX 선물전용 43종", "n": 30, "wr": 76.7, "avg": 6.01, "sl20": 4.36},
                {"name": "중·대형 브릿지 16종", "n": 9, "wr": 88.9, "avg": 6.21, "sl20": None},
                {"name": "ETH 메인넷 정품 9종", "n": 6, "wr": 83.3, "avg": 7.55, "sl20": None},
            ],
        },
    }


@app.get("/")
def index():
    return send_from_directory(str(ROOT), "index.html")


@app.get("/api/load")
def load():
    # 페이지 첫 로드용: OKX 실시간 시세 포함(짧은 타임아웃, 실패 시 스냅샷 저장값으로 폴백)
    return jsonify(build_state(live=True, timeout=3.0))


@app.get("/api/live")
def live():
    return jsonify(build_state(live=True, timeout=5.0))


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5000"))
    app.run(host="127.0.0.1", port=port, debug=False)
