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


def fetch_btc_live():
    try:
        req = urllib.request.Request(
            "https://api.bithumb.com/public/candlestick/BTC_KRW/24h",
            headers={"User-Agent": "onchain-short-dash/1.0"},
        )
        data = json.loads(urllib.request.urlopen(req, timeout=5).read().decode())["data"]
        closes = [float(r[2]) for r in data[-50:]]
        close = closes[-1]
        ma50 = statistics.mean(closes)
        gap_pct = (close / ma50 - 1.0) * 100.0
        return {
            "btc_close_krw": round(close),
            "btc_ma50_krw": round(ma50),
            "btc_gap_pct": round(gap_pct, 2),
            "regime": "BEAR_SHORT_ON" if close < ma50 else "BULL_OFF",
        }
    except Exception:
        return None


def build_state(live_btc=False):
    summary = load_json(SUMMARY_PATH, {})
    snapshot = load_json(SNAPSHOT_PATH, {})
    rows = load_jsonl(LOG_PATH)

    btc = fetch_btc_live() if live_btc else None
    if not btc:
        c = summary.get("btc_close_krw") or snapshot.get("btc_close_krw") or 65532000
        m = summary.get("btc_ma50_krw") or snapshot.get("btc_ma50_krw") or 72970320
        btc = {
            "btc_close_krw": c,
            "btc_ma50_krw": m,
            "btc_gap_pct": round((c / m - 1.0) * 100.0, 2) if m else 0.0,
            "regime": summary.get("regime") or snapshot.get("regime") or ("BEAR_SHORT_ON" if c < m else "BULL_OFF"),
        }

    open_rows = [r for r in rows if r.get("status") == "open"]
    closed_rows = [r for r in rows if r.get("status") == "closed"]

    eq = 10_000_000.0
    wins = 0
    for r in sorted(closed_rows, key=lambda x: x.get("exit_date") or x.get("date") or ""):
        p = float(r.get("pnl_pct") or 0.0)
        if p > 0:
            wins += 1
        eq *= (1.0 + p * 0.20 / 100.0)  # 20% allocation per trade

    raw_tokens = snapshot.get("tokens") or fallback_tokens()
    tokens = sort_tokens(raw_tokens)
    counts = count_tiers(tokens)
    pending_first = snapshot.get("pending_first_scan")
    if pending_first is None:
        pending_first = all(bool(t.get("pending_first_scan")) for t in tokens) if tokens else True

    credits = summary.get("credits_remaining")
    if credits is None:
        credits = snapshot.get("credits_remaining")

    return {
        "regime": btc["regime"],
        "btc_close_krw": btc["btc_close_krw"],
        "btc_ma50_krw": btc["btc_ma50_krw"],
        "btc_gap_pct": btc["btc_gap_pct"],
        "btc_date": summary.get("btc_date") or snapshot.get("btc_date") or "",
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
    return jsonify(build_state(live_btc=False))


@app.get("/api/live")
def live():
    return jsonify(build_state(live_btc=True))


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5000"))
    app.run(host="127.0.0.1", port=port, debug=False)
