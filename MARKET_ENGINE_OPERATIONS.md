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

Read the last successful workflow run before interpreting outputs. Failed collection, stale daily candles or stale ticker must not be interpreted as a new forecast. Do not substitute old prices as live prices. The historical daily and hourly data use Upbit KRW; current ticker uses Bithumb KRW. Cross-exchange differences remain a limitation.

## Change control

V4.4 is a shadow research challenger, not an automatic replacement for V4.3. Historical test performance has already been examined. At least 20 independently resolved prospective extrema are required before a review of a challenger; this is a minimum sample threshold, not a sufficient statistical guarantee. No automatic promotion. Keep the current forecast unless an explicitly recorded change condition is satisfied. The fixed V4.3 model is provisional and has not established reliable trading performance.

A successful Actions run confirms that the code executed and results were committed, not that its forecasts are accurate. Current implementation has synthetic lifecycle tests and historical comparisons; full live lifecycle verification requires future observations.

## Publication lock

Research model changes cannot alter the public target. A prospective candidate must have at least 20 independent resolved extrema, at least 70% target coverage, at least 50% target reach measured across all resolved extrema, direction accuracy above the incumbent and naive benchmarks, and lower absolute log error than the incumbent and no-change baseline. These are engineering release thresholds, not a statistical guarantee. Explicit model-key approval in `forecast_approval.json` is also required. No approval is supplied at deployment. The candidate hash binds both forecasting source files, the selected model and the frozen historical data. A changed model must be separately evaluated. Never promote a candidate merely because it returns a familiar price. Historical forecasts are preserved in research ledgers and are not relabeled as successful or validated.
