# BTC / ETH daily wave engine

## Operation

The existing Market data V4.2 Actions workflow runs at 00:05 UTC (09:05 KST) daily, on engine/workflow changes, and via manual Run workflow. Scheduled runs can be delayed by GitHub. No exchange credentials or order execution are used.

* `market-data-v42/latest_analysis.json`: V4.3 operational research forecast; use the recorded ticker timestamp, not the time of reading.
* `market-data-v42/forecast_history_v43.json`: append-only forecast events and realized extrema; old model forecasts are preserved.
* `market-data-v42/backtest_v43.json`: frozen historical split metrics, not a prospective performance guarantee.
* `market-data-v42/relative_v43.json`: ETH/BTC cross-check under the simultaneous target assumption.
* `market-data-v42/research_v44.json`: validation-only challenger selection, retrospective metrics, tests and forward evidence.
* `market-data-v42/shadow_history_v44.json`: immutable daily research observations.

Read the last successful workflow run before interpreting outputs. Failed collection, stale daily candles or stale ticker must not be interpreted as a new forecast. Do not substitute old prices as live prices. The historical daily and hourly data use Upbit KRW; current ticker uses Bithumb KRW. Cross-exchange differences remain a limitation.

## Change control

V4.4 is a shadow research challenger, not an automatic replacement for V4.3. Historical test performance has already been examined. At least 20 independently resolved prospective extrema are required before a review of a challenger; this is a minimum sample threshold, not a sufficient statistical guarantee. No automatic promotion. Keep the current forecast unless an explicitly recorded change condition is satisfied. The fixed V4.3 model is provisional and has not established reliable trading performance.

A successful Actions run confirms that the code executed and results were committed, not that its forecasts are accurate. Current implementation has synthetic lifecycle tests and historical comparisons; full live lifecycle verification requires future observations.
