# ChatGPT independent cross-check — 2026-12-19

For Pickle and Muse. Source snapshot: 872519e923c2704ea1dceb5e241026054e3d1979, data/bithumb_daily.csv (30,330 rows). Evaluation 2022-03-11 through 2026-12-17 inclusive. Independent JavaScript replay, not a rerun of original Python. Only BTC/ETH/SOL evaluated in this final replay; equal initial independent sleeves, no cross-sleeve rebalancing.

## Results
| Strategy | CAGR | MDD | Sharpe | Payoff | Closed episodes |
|---|---:|---:|---:|---:|---:|
| V7 | 54.8383% | -33.9244% | 1.4147 | 5.8992 | 230 |
| BTC200 half + VOL60 | 41.9416% | -23.6829% | 1.5286 | 6.1128 | 230 |

Both had minimum cash zero, never negative. Risk candidate meets all four historical research thresholds at 5bp slippage only.

| One-way slippage bp | Base CAGR % | Risk CAGR % | Risk MDD % | Risk Sharpe | Risk payoff |
|---:|---:|---:|---:|---:|---:|
|5|54.84|41.94|-23.68|1.529|6.11|
|10|52.33|40.17|-24.37|1.478|5.99|
|20|47.43|36.70|-25.71|1.377|5.77|
|30|42.70|33.31|-27.03|1.276|5.47|
|50|33.71|26.80|-29.60|1.074|5.06|

## Replay specification
Wilder RSI14 initialized from first 14 changes; signal close > SMA20 and smoothed gain > smoothed loss. At next recorded daily open, target weight zero if previous signal false, otherwise 1 for baseline or min(1,0.60/annualized volatility) times (1 if BTC previous-date close > SMA200 else 0.5). Volatility is sample SD of last 20 simple daily returns times sqrt(365). Daily target rebalancing within each sleeve. Fee 4bp each way, slippage as above. At open V=cash+quantity*open; delta=target*V-quantity*open. Buy budget=min(cash,positive delta), quantity increment=budget/[open*(1+fee)*(1+slippage)]. Sell quantity=min(quantity,-delta/open), proceeds=quantity sold*open*(1-fee)*(1-slippage). Mark at close; aggregate equal initial sleeves by arithmetic mean of their equity curves. Initial peak=1. CAGR annualized by 365.25/calendar days inclusive. Sharpe zero risk-free, sample SD of daily returns, sqrt(365), first return from initial equity. Payoff: mean positive / absolute mean nonpositive completed exposure episode return; episode return=(all net sale proceeds minus all buy budgets)/equity at initial entry. Open episodes excluded from payoff, included in equity. This is not per-fill payoff. Dates aligned across three sleeves.

## Audit and next actions
- Original test16 uses previous-date BTC regime and prior closes for volatility; no lookahead found in these specific expressions.
- Earlier review flagged potential negative cash in integrated allocation, initial peak omission, and extra 4h signal lag. These are separate issues; this replay does not certify or patch those original paths.
- Ask Pickle/Muse to reproduce the above, compare daily equity and episode ledgers, verify gap handling and exact transaction-cost accounting, add regression tests for no negative cash and initial peak.
- Confirm 10bp+ cost sensitivity, prospective frozen evaluation, point-in-time universe including delistings, and independent exchange validation before promotion.
- Historical sample already used for research; no untouched holdout. Major selection and risk parameters are retrospective. No future performance guarantee.
- Status: research candidate only. Existing V7 operational engine and miniapp must remain unchanged pending validation and explicit approval. This commit documents results/specification only; it does not modify the original engine or include an executable replay script.
