#!/usr/bin/env python3
"""One-off backfill: switch the 2026-12-31 shadow rows / snapshot / summary from Bithumb KRW to OKX USDT.

0 Nansen credits (OKX public API only):
  1. shadow_log.jsonl: open rows -> entry_price = OKX SYM-USDT-SWAP 1Dutc open of the entry date (00:00 UTC = 09:00 KST),
     sl_price = entry * 1.20, price_currency "USDT", inst_id, legacy KRW kept as *_krw_legacy.
  2. shadow_snapshot.json: every token gets live price_usd / change_24h_pct / inst_id; KRW fields removed;
     BTC 50MA regime fields switched to OKX BTC-USDT USD.
  3. shadow_summary.json: new_hits + top_watch + BTC fields synced to the above.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import shadow_logger as L  # noqa: E402


def sync_row(row, candles_by_sym, tickers):
    sym = row["sym"]
    if (row.get("price_currency") or "") == L.CURRENCY and row.get("inst_id"):
        return row
    bd = candles_by_sym.get(sym) or {}
    day = bd.get(row["date"])
    if not day:
        raise RuntimeError(f"no OKX candle for {sym} on {row['date']}")
    o, _c, _h, _l = day
    prev_dates = sorted(d for d in bd if d < row["date"])
    prev_close = bd[prev_dates[-1]][1] if prev_dates else None
    krw_entry = row.get("entry_price")
    krw_sl = row.get("sl_price")
    row["entry_price_krw_legacy"] = krw_entry
    row["sl_price_krw_legacy"] = krw_sl
    row["entry_price"] = round(o, 8)
    row["sl_price"] = round(o * (1.0 + L.SL_PCT / 100.0), 8)
    row["price_currency"] = L.CURRENCY
    row["inst_id"] = L.okx_inst_id(sym)
    row["entry_basis"] = f"OKX {L.okx_inst_id(sym)} 1Dutc open @ {row['date']} 00:00 UTC (09:00 KST)"
    row["prev_close_usd_check"] = round(prev_close, 8) if prev_close is not None else None
    tk = tickers.get(sym) or {}
    if tk.get("price_usd"):
        row["price_usd_at_backfill"] = tk["price_usd"]
    return row


def main():
    print("1) OKX tickers + BTC regime ...")
    tickers = L.get_okx_tickers()
    btc_date, btc_close, btc_ma50, is_bear = L.get_btc_regime()
    print(f"   tickers: {len(tickers)} USDT swaps · BTC {btc_date} close={btc_close} ma50={btc_ma50:.2f} "
          f"gap={(btc_close / btc_ma50 - 1) * 100:.2f}% bear={is_bear}")

    # ---- log ----
    rows = L.load_log()
    candles_by_sym = {}
    for r in rows:
        if r.get("status") == "open" and (r.get("price_currency") or "") != L.CURRENCY and r["sym"] not in candles_by_sym:
            candles_by_sym[r["sym"]] = L.okx_daily_candles(L.okx_inst_id(r["sym"]), limit=30)
    for r in rows:
        if r.get("status") == "open":
            before = dict(r)
            sync_row(r, candles_by_sym, tickers)
            print(f"   row {r['date']} {r['sym']}: entry {before.get('entry_price')} KRW -> {r['entry_price']} USDT, "
                  f"SL {before.get('sl_price')} -> {r['sl_price']} (prev close {r.get('prev_close_usd_check')}, "
                  f"now {tickers.get(r['sym'], {}).get('price_usd')})")
    L.save_log(rows)

    # ---- snapshot ----
    snap = L.load_json(L.SNAPSHOT_PATH, {})
    rows_by_key = {(r["date"], r["sym"]): r for r in rows}
    tokens = []
    for t in snap.get("tokens") or []:
        tok = dict(t)
        sym = tok["sym"]
        tok.pop("price_krw", None)
        tok["inst_id"] = L.okx_inst_id(sym)
        tk = tickers.get(sym) or {}
        tok["price_usd"] = round(tk["price_usd"], 8) if tk.get("price_usd") else None
        tok["change_24h_pct"] = tk.get("change_24h_pct")
        if tok.get("tier") == "SHORT":
            row = rows_by_key.get((snap.get("btc_date") or "", sym))
            # find today's row for this token
            for r in rows:
                if r["sym"] == sym and r.get("status") == "open":
                    row = r
            if row:
                tok["entry_price"] = row["entry_price"]
                tok["sl_price"] = row["sl_price"]
                tok["price_currency"] = L.CURRENCY
        tokens.append(tok)
    snap.pop("btc_close_krw", None)
    snap.pop("btc_ma50_krw", None)
    snap["currency"] = L.CURRENCY
    snap["price_source"] = "OKX"
    snap["btc_inst"] = L.OKX_BTC_INST
    snap["btc_date"] = btc_date
    snap["btc_close_usd"] = round(btc_close, 2)
    snap["btc_ma50_usd"] = round(btc_ma50, 2)
    snap["btc_gap_pct"] = round((btc_close / btc_ma50 - 1.0) * 100.0, 2)
    snap["regime"] = "BEAR_SHORT_ON" if is_bear else "BULL_OFF"
    snap["tokens"] = tokens
    snap["counts"] = L.counts_of(tokens)
    with open(L.SNAPSHOT_PATH, "w", encoding="utf-8") as f:
        json.dump(snap, f, ensure_ascii=False, indent=2)

    # ---- summary ----
    summ = L.load_json(L.SUMMARY_PATH, {})
    summ.pop("btc_close_krw", None)
    summ.pop("btc_ma50_krw", None)
    summ["currency"] = L.CURRENCY
    summ["price_source"] = "OKX"
    summ["btc_inst"] = L.OKX_BTC_INST
    summ["btc_date"] = btc_date
    summ["btc_close_usd"] = round(btc_close, 2)
    summ["btc_ma50_usd"] = round(btc_ma50, 2)
    summ["btc_gap_pct"] = round((btc_close / btc_ma50 - 1.0) * 100.0, 2)
    summ["regime"] = "BEAR_SHORT_ON" if is_bear else "BULL_OFF"
    hit_keys = {(h["date"], h["sym"]) for h in summ.get("new_hits") or []}
    summ["new_hits"] = [rows_by_key[k] for k in sorted(hit_keys) if k in rows_by_key]
    watch = [t for t in tokens if t.get("tier") == "WATCH"]
    watch.sort(key=lambda t: (-float(t.get("score") or 0.0), -float(t.get("ex_inflow_usd") or 0.0), t.get("sym") or ""))
    summ["top_watch"] = watch[:5]
    summ["watch_count"] = len(watch)
    summ["counts"] = L.counts_of(tokens)
    with open(L.SUMMARY_PATH, "w", encoding="utf-8") as f:
        json.dump(summ, f, ensure_ascii=False, indent=2)

    missing = [t["sym"] for t in tokens if t.get("price_usd") is None]
    print("2) snapshot tokens:", len(tokens), "| no OKX price:", missing)
    print("3) summary new_hits:", [(h["sym"], h["entry_price"], h["sl_price"], h["price_currency"]) for h in summ["new_hits"]])
    print("   top_watch:", [(t["sym"], t["price_usd"], t["change_24h_pct"]) for t in summ["top_watch"]])
    print("   regime:", snap["regime"], "btc", snap["btc_close_usd"], "ma50", snap["btc_ma50_usd"], "gap", snap["btc_gap_pct"])


if __name__ == "__main__":
    main()
