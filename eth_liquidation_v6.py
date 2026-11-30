"""Prospective Binance liquidation snapshots, not complete liquidation totals.
Requires websocket-client. No historical backfill."""
import datetime as dt
import json
import pathlib
import websocket

URL = "wss://fstream.binance.com/ws/ethusdt@forceOrder"

def main():
    path = pathlib.Path("eth_data/v6_liquidation_raw")
    path.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    with (path / (stamp + ".jsonl")).open("x", encoding="utf-8") as f:
        ws = websocket.create_connection(URL, timeout=60)
        try:
            while True:
                raw = json.loads(ws.recv())
                record = {"received_at": dt.datetime.now(dt.timezone.utc).isoformat(),
                          "venue": "Binance", "coverage": "sampled_force_order_stream",
                          "raw": raw}
                f.write(json.dumps(record) + "\n")
                f.flush()
        finally:
            ws.close()

if __name__ == "__main__":
    main()
