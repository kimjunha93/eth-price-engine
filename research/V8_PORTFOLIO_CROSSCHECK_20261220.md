# V8 portfolio research crosscheck — 2026-12-20
Research only. V7 and FZ2027-1 unchanged. No live promotion.
Inputs: bithumb_daily.csv at 872519e923c2704ea1dceb5e241026054e3d1979 blob 25c3689888d6b92d495c45bba762368061ce7353; final-synthesis/data/etf_flows_eth.csv blob 1c895fcdda9800b9f2f4defcb659688fd42c7e82; fng_daily.csv blob 39087355df72c47bd1e32798b35bbcb5253cff29.
Common 2022-10-01–2026-12-18, ten fixed assets, previous available common close signal, next open, daily target rebalancing, sells first, cash-capped buys, 9bp per side, close mark. V7 signal close>SMA20 and Wilder RSI14>50. V8-D weights inverse max(0.15, annualized downside RMS of 20 log returns), normalized across all ten before masking signals, BTC below SMA200 halves all targets. No redistribution of inactive weights.
| Model | CAGR % | MDD % | Sharpe |
|---|---:|---:|---:|
| Equal |46.156|-32.951|1.424|
| V8-D |46.047|-24.806|1.604|
| HRP |39.523|-22.633|1.572|
| HRP + BTC gate |36.545|-22.475|1.569|
HRP: 60 common-day log return covariance, single linkage correlation distance, cluster leaf ordering, recursive bisection inverse cluster variance. No library crosscheck.
Annual reset V7 / D: 2023 133.02/108.60; 2024 137.07/136.14; 2025 -2.56/1.95; 2026 -3.19/-0.53 percent. Retrospective fixed rule, not untouched walk-forward.
Top 3% completed signal episodes 22/22 matched; entry-weight times gross episode return ratio 86.57%, not realized contribution. 50bp CAGR 25.73/26.56. Paired circular 20-day blocks 100000 draws seed42 LCG, rounded up to full blocks: Sharpe difference percentile CI [-0.0689,0.4362], positive 92.287%; cumulative loss 1.849/0.788%; CAGR<10% 6.498/4.048%. No pathwise bootstrap MDD. Prior 21-variant max-centered log return test D adjusted p=.998; no superiority.
ETF gate: 25 trading observations sum positive, dates strictly before prior signal date, additional 0/1/2 observations withheld (lag labels 1/2/3), FNG prior signal date >15 only entry, ETF gate ongoing, missing gate closed. Date-only data, no publication vintage guarantee. Not exact reproduction of frozen FZ.
2025–2026 cumulative return % / MDD %:
| Model | lag1 | lag2 | lag3 |
|---|---|---|---|
| V7 | -5.68/-32.95 | same | same |
| D | 1.40/-21.96 | same | same |
| V7+ETF+FNG |16.59/-20.47|23.27/-18.27|19.99/-20.32|
| D+ETF+FNG |16.14/-18.66|19.57/-18.05|16.38/-20.07|
25bp recent cumulative filtered V7 8.24/14.72/11.74; filtered D 7.66/11.00/8.08.
Conclusion: retain V7, retain FZ2027-1 frozen, D shadow research only. No incremental filter combination advantage established. No score promotion. Remaining limitations: true prospective data, full original 30 research categories, exact exposure match, point-in-time universe/vintages, pathwise bootstrap MDD, actual trade contribution, independent code replication. This is a results memo, not executable reproducibility package.
