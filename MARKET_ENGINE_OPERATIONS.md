# BTC / ETH daily wave engine

## Operation

The existing Market data V4.2 Actions workflow runs at 00:05 UTC (09:05 KST) daily, on engine/workflow changes, and via manual Run workflow. Scheduled runs can be delayed by GitHub. No exchange credentials or order execution are used.

* `market-data-v42/latest_analysis.json` and `public_forecast.json`: canonical publication output. A null target means no qualified forecast; never substitute a research target.
* `market-data-v42/research_operational_v43.json`: internal V4.3 research candidate, not a public target.
* `market-data-v42/publication_quality.json` and `prospective_comparison.json`: paired prospective quality checks.
* `market-data-v42/forecast_history_v43.json`: append-only forecast events and realized extrema; old model forecasts are preserved.
* `market-data-v42/backtest_v43.json`: frozen historical split metrics, not a prospective performance guarantee.
* `market-data-v42/relative_v43.json`: ETH/BTC cross-check under the simultaneous target assumption.
* `market-data-v42/research_v44.json`: validation-only challenger selection, retrospective metrics, tests and forward evidence.
* `market-data-v42/shadow_history_v44.json`: immutable daily research observations.
* `market-data-v42/shadow_v6_usdt_latest.json` and `shadow_v6_usdt_log.jsonl`: the V6-USDT challenger recorded beside the published V5.0 forecast, one line per `daily_utc` from `shadow_v6_usdt.py`. The log is an idempotent upsert, so a re-run replaces the day instead of adding a row. A `status` of `unavailable` records a failed Binance fetch and never fails the workflow. The V5.0 code path and its output files are only read.
* `eth_funding_90d` in the same shadow records: the ETHUSDT 8h perpetual funding rate against its own previous 90 days. `funding_3d_avg_bp` is the mean 8h rate over the bar day and the two days before it; `p80_threshold_bp`, `p90_threshold_bp` and `z_score` come from the same 3-day average measured on each of the previous 90 days, so no later bar is used and the value is compared with its own kind. `overheated_q80` marks funding above that P80, i.e. crowded longs; positive funding means longs pay shorts. The feeds are tried in order - Binance futures (`fapi.binance.com`, HTTP 451 outside its allowed regions), OKX ETH-USDT-SWAP, Bybit, Gate, then the Binance Vision monthly archive - and older gaps are filled from the next feed so the 90-day window stays 90 days. `sources_tried` records every attempt with its outcome, `source` names the feeds actually used. If nothing answers, the block is `status: "unavailable"` and the run still exits 0.

Read the last successful workflow run before interpreting outputs. Failed collection, stale daily candles or stale ticker must not be interpreted as a new forecast. Do not substitute old prices as live prices. The historical daily and hourly data use Upbit KRW; current ticker uses Bithumb KRW. Cross-exchange differences remain a limitation.

## Change control

V4.4 is a shadow research challenger, not an automatic replacement for V4.3. Historical test performance has already been examined. At least 20 independently resolved prospective extrema are required before a review of a challenger; this is a minimum sample threshold, not a sufficient statistical guarantee. No automatic promotion. Keep the current forecast unless an explicitly recorded change condition is satisfied. The fixed V4.3 model is provisional and has not established reliable trading performance.

V6-USDT is a second shadow challenger: the same confluence engine on Binance BTC/ETH-USDT daily closes with the calibration chosen on the validation split (fixed DAMPING=0.25, MIN_SUPPORT=2, no dynamic damping), MVRV shared with V5.0, and the USDT-space target converted to KRW at the issue-day KRW/USDT rate. The same minimum of 20 independent forward observations and the same no-automatic-promotion rule apply. Its experiment showed more issue days and better BTC direction accuracy but no reproducible point-target gain, so it is logged, not promoted. A preserved V5.0 target can be a forecast carried from an earlier session; compare the challenger to the fresh calculation, never to that carry-over.

A successful Actions run confirms that the code executed and results were committed, not that its forecasts are accurate. Current implementation has synthetic lifecycle tests and historical comparisons; full live lifecycle verification requires future observations.

## Publication lock

Research model changes cannot alter the public target. A prospective candidate must have at least 20 independent resolved extrema, at least 70% target coverage, at least 50% target reach measured across all resolved extrema, direction accuracy above the incumbent and naive benchmarks, and lower absolute log error than the incumbent and no-change baseline. These are engineering release thresholds, not a statistical guarantee. Explicit model-key approval in `forecast_approval.json` is also required. No approval is supplied at deployment. The candidate hash binds both forecasting source files, the selected model and the frozen historical data. A changed model must be separately evaluated. Never promote a candidate merely because it returns a familiar price. Historical forecasts are preserved in research ledgers and are not relabeled as successful or validated.
