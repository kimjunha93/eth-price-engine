"""Consolidate key numbers into results.json"""
import json
from pathlib import Path
import pandas as pd

HERE = Path(__file__).resolve().parent
RES = HERE / "results"

sc = json.load(open(RES / "scorecard.json"))
an = json.load(open(RES / "analysis.json"))
a2 = json.load(open(RES / "analysis2.json"))

out = dict(
    meta=dict(
        source="Binance spot 1h klines via https://data-api.binance.vision/api/v3/klines "
               "(api.binance.com returned 'restricted location' from this workspace; data-api.binance.vision is Binance's official public market-data endpoint)",
        symbols=["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "ADAUSDT"],
        period_by_symbol={s: [sc[s]["first_day"], sc[s]["last_day"]] for s in sc},
        bars_per_symbol={s: int(sum(1 for _ in __import__("gzip").open(HERE / "data" / f"{s}_1h.csv.gz", "rt")) - 1) for s in sc},
        close_hours="24 KST clock hours 00..23; daily bar labelled D covers [D-1 H:00 KST, D H:00 KST); signal at close, fill at the next open (same instant)",
        day_filter="only days with all 24 hourly bars; identical day set across the 24 hours (common complete days)",
        n_days_used={s: sc[s]["hours"]["0"]["n_days"] for s in sc},
        trade_start=sc["BTCUSDT"]["hours"]["0"].get("trade_start", "2017-09-08"),
        cost="9bp per side (4bp round-trip commission + 5bp slippage per side, per the brief)",
        v7_rule="state = Close > SMA20 and RSI14(Wilder) > 50; buy next open when prev state true; sell next open when prev state false; no same-day re-entry; all-in",
        engine_validation="rebuilt 09 KST bars == Binance UTC daily OHLC on 3,051/3,052 days (1 gap day); V7 backtest on reference ETH daily file (2018-08-01~2026-12-08, 10bp/side) reproduces v7lib exactly: +2727.95%, 138 trades, win 26.1%, MDD 43.87%",
        three_year_replication="futures 1h 2023-12-02~2026-12-16: BTC top5 15(24.3),18(24.0),14(22.5),20(22.0),16(20.4); 00=12.0% rank17, 09=11.1% rank19; ETH top5 17(39.7),15(39.0),14(37.8),18(35.2),13(34.9); 00=30.0% rank7, 09=27.1% rank11 -> matches the earlier chat quick-check",
    ),
    scorecard=sc,
    combined_btc_eth=an["combined_btc_eth"],
    intraday_profile_kst=an["intraday_profile_kst"],
    close_hour_features=an["close_hour_features"],
    fake_breakout=an["fake_breakout"],
    consistency={s: {k: v for k, v in an["consistency"][s].items() if k not in ("yr_ret", "yr_rank")} for s in an["consistency"]},
    per_year_returns={s: an["consistency"][s]["per_year"] for s in an["consistency"]},
    cross_symbol_rank_corr=an["cross_symbol_rank_corr"],
    regime=an["regime"],
    year_bull_bear_split={s: {k: v for k, v in a2["year_bull_bear_split"][s].items() if not isinstance(v, dict)} for s in a2["year_bull_bear_split"]},
    btc_yearly_bh_return_pct=a2["btc_yearly_bh_return_pct"],
    bootstrap_tests=an["bootstrap_tests"],
    dispersion=a2["dispersion"],
    top_trade_sensitivity=an["top_trade_sensitivity"],
    walk_forward=an["walk_forward"],
    rolling_windows=a2["rolling_windows"],
    window_vs_full=a2["window_vs_full"],
    trade_overlap=a2["trade_overlap"],
    fresh_signal_forward=a2["fresh_signal_forward"],
)
with open(RES / "results.json", "w") as fh:
    json.dump(out, fh, indent=1, default=str)
print("written", RES / "results.json")
