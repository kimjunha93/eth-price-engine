# research/scripts

The Python backtests and integrity checks behind the write-ups in `../reports/`.

Everything here is plain `python3` + stdlib (no pandas/numpy). Each script writes its result
JSON next to itself and prints a console summary; the `*_report.py` / `vm2_tables.py` scripts
render Markdown from those JSONs. Raw data, result JSONs and charts are **not** committed.

## How to run

* `data/` must sit next to these scripts (`data/alltime`, `data/macro`, `data/funding`).
  It is fetched by `alltime_fetch.py`, `macro_fetch.py`, `vm2_fetch.py` and the Binance funding
  archive (`fetch_funding.py`, kept in the local workspace).
* Engine modules (`market_engine_v43.py`, `market_confluence_v50.py`, `market_research_v44.py`)
  are imported from the repository root, two levels up from this directory.
* Pre-registration files (`v7_prereg.md`, `*_prereg.md`) live in `../reports/`.
* Run one script at a time from this directory, in the order shown below.
* When these files were copied here (2026-12-11) the hard-coded `/workspace/...` paths were
  replaced with paths relative to the script (`BST`) and the repository root (`BST.parents[1]`).
  The JSON contents they record for file paths therefore differ from the local originals, but
  the numbers do not.

## 1. Volatility compression and macro liquidity (report: `volatility_macro_backtest.md`)

| script | what it does | output |
|---|---|---|
| `vm_lib.py` | shared frozen V7(E1) engine (Close>SMA20 & RSI14>50, T close → T+1 open, E1 exit, 0.10%/side), pluggable entry gate, DXY/QQQ/US10Y alignment at the 09:00 KST close, BBW/ATR compression indicators | — |
| `macro_fetch.py` | Yahoo chart API: DXY (`DX-Y.NYB`), `^TNX`, QQQ → `data/macro/` | `Yahoo_{DXY,TNX,QQQ}_1d.json` |
| `vm_vol.py` | Hypothesis 1 / 1-B: does volatility compression precede larger moves, and does entering only after compression help V7 (11 of 15 years, label-permutation p-values) | `vol_results.json` |
| `vm_macro.py` | Hypothesis 2: 16 macro gates × 2 coins × 4 windows = 128 cells, each compared with random gates blocking the same number of days | `macro_results.json` |
| `vm_extra.py` | gate used as position sizing instead of a block, KRW cost sensitivity, lead-lag table (3 indicators × 2 coins × 5 horizons × 5 lags) | `extra_results.json` |
| `vm_integrity.py` | I-1 truncation, I-2 poison (×3 after T), I-3 macro look-ahead (300 random days, 14 gates) | `integrity_results.json` |

## 2. V7(E1) maximization — three axes (report: `v7_maximization_backtest.md`)

| script | what it does | output |
|---|---|---|
| `vm2_lib.py` | daily weight engine `run_port()`: gap at the old weight + intraday at the new weight, cost on `\|Δw\|`, funding on `w−1`, liquidation check | — |
| `vm2_fetch.py` | TLT / QQQ / GLD daily prices **and cash dividends** (total-return sleeves) | `data/macro/Yahoo_{TLT,QQQ,GLD}_{1d,dividends}.json` |
| `vm2_axis1.py` | Axis 1 — multi-horizon ensemble (E3A/E3B/E3C/E2/E3W) vs the single V7(E1) baseline | `vm2_axis1_results.json` |
| `vm2_axis1_stats.py` | single-horizon sleeves at 100%, 2,000-draw circular block bootstrap (60-day blocks), 0.40% round-trip cost sensitivity | `vm2_axis1_stats.json` |
| `vm2_axis2.py` | Axis 2 — fixed leverage 0.75/1.0/1.25/1.5/2.0x and inverse-vol sizing (target 40/50/60%, cap 1.0/1.25/1.5x) | `vm2_axis2_results.json` |
| `vm2_axis2_diag.py` | deepest drawdown episodes, funding 5/10/20% per year, time under water | `vm2_axis2_diag.json` |
| `vm2_axis3.py` | Axis 3 — idle cash rotated into QQQ/GLD/TLT sleeves while V7 is flat (rules base/A/B/…) | `vm2_axis3_results.json` |
| `vm2_combo2.py` | 50/50 BTC·ETH book: P0–P3 combinations of ensemble / vol target | `vm2_combo.json` |
| `vm2_deployable.py` | spot-only (no-margin) final candidates: E3A with inverse-vol sizing capped at 1.0x | `vm2_deployable.json` |
| `vm2_integrity.py` | I-0 engine identity vs the published ledger, I-1 truncation, I-2 poison, I-3 ETF look-ahead, I-4 cost formula | `vm2_integrity.json` |
| `vm2_tables.py` | renders the Markdown tables of the maximization report straight from the JSONs (no hand-typed numbers) | `vm2_tables/*.md` |

## 3. V7(E1) core ledger and variants

| script | what it does | output → report |
|---|---|---|
| `alltime_fetch.py` | Bitstamp BTC/USD, CMC ETH-USD, Binance USDT daily history + splice validation | `data/alltime/*.json` |
| `alltime_backtest.py` | the frozen V7(E1) full-history ledger (BTC 5,593 days, ETH 4,143 days) with I-0a/I-0b/I-0c cross-checks against the published futures, KRW and Binance cells | `v7_alltime_results.json` → `../reports/v7_alltime_results.md` |
| `v7_alltime_report.py` | renders `v7_alltime_results.md` | `v7_alltime_results.md` |
| `v7_exit_delay.py` | E1 exit-delay variants (exit 1–3 days after the state turns false) | `v7_exit_delay_results.json` → `v7_exit_delay_results.md` (via `v7_exit_delay_report.py`) |
| `v7_regime_delay.py` | 200-day regime gate and entry/exit delay variants | `v7_regime_delay_results.json` → `v7_regime_delay_results.md` |
| `v7_regime_delay_diag.py` | per-window diagnostics for the regime-delay study | `v7_regime_delay_diag.json` |
| `v7_regime_delay_report.py` | renders `v7_regime_delay_results.md` | `v7_regime_delay_results.md` |
| `v7_proto.py` | the published V7(E1) engine on Upbit KRW bars (2023-08-26 … 2026-12-08) with ATR(14) trail reference, I-0…I-5 checks | `v7_results.json` → `../reports/v7_results.md` |
| `v7_confluence_target.py` | V5.0 confluence first-touch study (target hit before stop, 20-day horizon) | `confluence_first_touch.json` → `confluence_first_touch.md` |
| `futures_v7_damping.py` | futures long/short with damping and real Binance 8h funding charged every held day | `futures_v7_damping.json` → `futures_v7_damping.md` |
| `v71_split_tp.py` | V7.1 — 50% partial take-profit at +1R, additive half-notional exits | `v71_split_tp_results.json` → `v71_split_tp_results.md` |
| `backtest.py` | V5.0 / V6-USDT base engine on Upbit daily bars (imported by `trailing.py`, `filters.py`, `v7_proto.py`) | — |
| `trailing.py` | ATR(14) trailing-stop exit test on the calibrated engine | `trailing_results.json` → `trailing_results.md` |
| `filters.py` | V6-USDT entry-filter test (SMA/VOL/SUP filters) | `filter_results.json` → `filter_results.md` |

### Run order

1. `alltime_fetch.py`, `macro_fetch.py`, `vm2_fetch.py` (plus the funding archive) — data only.
2. `futures_v7_damping.py` → `alltime_backtest.py` (the ledger's I-0a block reads
   `futures_v7_damping.json`) → `v7_regime_delay.py` + `_diag.py` + `_report.py`,
   `v7_exit_delay.py` + `_report.py`.
3. `vm_vol.py`, `vm_macro.py`, `vm_extra.py`, `vm_integrity.py`.
4. `vm2_axis1.py` → `vm2_axis1_stats.py`; `vm2_axis2.py` → `vm2_axis2_diag.py`; `vm2_axis3.py`;
   `vm2_combo2.py`; `vm2_deployable.py`; `vm2_integrity.py`; `vm2_tables.py`.
5. Wave study: `wave_prediction_run.py BTC`, `wave_prediction_run.py ETH` (each ~2–4 min),
   then `wave_prediction_run.py --merge` (BH FDR + verdict) and `wave_prediction_report.py`.
   `audit_crosscheck.py` is standalone (no data prep beyond `data/alltime`).

`v7_proto.py` / `v71_split_tp.py` / `v7_confluence_target.py` additionally expect the
point-in-time `signals.json` intermediate from the local workspace.

## 4. Cross-check audit (report: `chatgpt_crosscheck_audit.md`)

| script | what it does | output |
|---|---|---|
| `audit_crosscheck.py` | independent re-derivation of every number in the ChatGPT cross-check report: V7(E1) with the original (mark-before-entry, cost-on-exit) vs fixed (entry-day fee + same-day close) ordering for alltime BTC/ETH and Upbit KRW, the E2 entry-day stop/trail correction, 2018/2020/2023 start points vs buy & hold, round-trip cost 0.2/0.5/1.0%, and the 45-combination adjacent grid. Prints PASS/FAIL per reported cell (136 checks) | `audit_crosscheck_results.json` |

## 5. Wave turning-point prediction (report: `wave_turning_point_prediction.md`)

| script | what it does | output |
|---|---|---|
| `wave_prediction_lib.py` | causal ZigZag pivots (ATR 2.5/3.5, 10%/15%) with confirmation strictly after the pivot, causal feature matrix, walk-forward trainer (k̂, ẑ, ĥ, progress buckets, KNN set, MVRV medians), 15 predictors, block bootstrap / McNemar / BH FDR helpers | — |
| `wave_prediction_run.py` | runs every method on every pivot definition and coin: E1 (one origin per wave, independent) and E2 (weekly, overlapping), damping 1.00 vs 0.25, paired tests vs the running-extreme baseline, look-ahead truncation/poison checks. `--merge` combines the per-coin runs into the final JSON | `wave_prediction_results.json` |
| `wave_prediction_report.py` | renders the whole report (tables + every count in the prose) from that JSON | `../reports/wave_turning_point_prediction.md` |

## 6. Reproduction check (2026-12-11)

These copies were re-run in place against the same frozen data:

* `vm2_axis1_results.json`, `vm2_axis1_stats.json`, `vm2_axis2_results.json`,
  `vm2_axis2_diag.json`, `vm2_axis3_results.json`, `vm2_combo.json`, `vm2_deployable.json`,
  `vm2_integrity.json`, `vol_results.json`, `extra_results.json`, `integrity_results.json`,
  `v7_alltime_results.json` — **identical** to the local originals (BTC 17,658.73x / CAGR 89.39%,
  ETH 18,432.37x / 137.72%). The integrity runs report `all_pass: true` and 0 look-ahead
  mismatches.
* `macro_results.json` — identical except the QQQ coverage line: 6,276 days from 2002-01-02
  (current file, refreshed by `vm2_fetch.py` for the ETF axis) vs 4,513 days from 2009-01-02 in
  the volatility report's original run. No gate result cell changes.
* `futures_v7_damping.json`, `v7_regime_delay_results.json`, `v7_exit_delay_results.json` — all
  numbers identical; only the `integrity` hash block differs because those scripts hash their
  own file and record input paths, which this copy changes.


## 7. Phase 3 — regime-conditional study, direction/price split, shadow logger (2026-12-12)

Report `../reports/phase3_deep_research.md` · pre-registration `../reports/phase3_prereg.md` ·
results `../results/phase3_results.json` · live log `../shadow_logs/phase3_daily_log.jsonl`.
Frozen engine (`market_engine_v43.py`, `market_confluence_v50.py`, `dashboard/`) is untouched.

| script | what it does | output |
|---|---|---|
| `phase3_lib.py` | 5-regime classifier R1/R2/R3 (causal, MA arrangement + ATR-normalised slope + ADX + confirmed pivot structure), ADX14/realised-vol, `Features3` (12 wave features + 7 regime features), `Trainer3` (base rates, subset-KNN for ablation, run-rule calibration), expanding gap→probability calibration, long-only spot engine, `predict_live()` for open waves, truncation/poison integrity checks | — |
| `phase3_run.py` | full grid: 2 coins × 4 pivot definitions × 5 regimes × 11 methods + 4 baselines on E1 (E2 secondary), direction targets `d_abs`/`d_ext` with Brier + 10-bin calibration, paired block bootstrap (1,200) + BH FDR per family, ablation (feature LOO, correlated groups, regime on/off, regime-separated training), two combination models, 12 spot-trading candidates × 3 cost levels on two samples | `../results/phase3_results.json` |
| `phase3_report.py` | renders every table and number of the report from that JSON | `../reports/phase3_deep_research.md` |
| `phase3_shadow_logger.py` | append-only daily shadow log: `prediction` (regime, `p_up`/`p_ext` for 3 direction models, 4 target prices, data hash) → `grade` once the next ZigZag turn is confirmed, plus `amendment`/`invalidation`/`noop` events; never rewrites a line | `../shadow_logs/phase3_daily_log.jsonl` |
| `phase3_shadow_logger_test.py` | 8 unit tests: append-only, idempotent rerun, grade-once, amendment/invalidation history, hash stability, causality (poisoned future bars) | — |

### Run

```
cd research/scripts
python3 phase3_run.py --integrity          # truncation + poison checks
python3 phase3_run.py                      # full study, ~2 min (pure stdlib)
python3 phase3_report.py --results ../results/phase3_results_v2.json --out ../reports/phase3_deep_research_v2.md
python3 phase3_shadow_logger.py            # log today's closed bar (idempotent)
python3 phase3_shadow_logger.py --grade-only
python3 phase3_shadow_logger.py --status
python3 -m unittest phase3_shadow_logger_test -v
```

Data comes from `data/alltime` (or `EPE_DATA_DIR`) plus `market-data-v42/*_mvrv_verified.json`.
Refresh it **before** the logger runs (`python3 alltime_fetch.py` pulls Bitstamp/CMC/Binance daily
history). The v2 logger rejects stale default runs instead of silently logging an old candle.
Research still defaults to the frozen 2026-12-09 cutoff; live runs explicitly extend it to the last closed UTC day.
Corrected Phase 3 results use `../results/phase3_results_v2.json`; the v1 report/JSON are preserved, not certified as v2.
V1 log records are preserved and excluded from v2 grading. Historical `--asof` runs must use a separate `--log` file for testing.

### Scheduling the shadow logger (no workflow file)

The Pickle GitHub App has no `workflows` permission, so `.github/workflows/` cannot be pushed.
Run it after the daily close (Binance 00:00 UTC bar closes at 09:00 KST) from any machine that has
the repo and a GitHub credential, e.g. via cron:

```
# 09:20 KST every day: append the prediction for yesterday's closed bar, then grade
20 0 * * *  cd /path/to/eth-price-engine/research/scripts && /usr/bin/python3 alltime_fetch.py && /usr/bin/python3 phase3_shadow_logger.py >> /var/log/p3_shadow.log 2>&1 && git -C /path/to/eth-price-engine add research/shadow_logs && git -C /path/to/eth-price-engine commit -m "phase3 shadow log" && git -C /path/to/eth-price-engine push
```

If the repo owner later grants the `workflows` scope, the same two commands can live in a
scheduled GitHub Actions job; nothing else changes. The logger is idempotent, so a missed day is
safe — rerunning it never duplicates a `prediction` row.

## 8. Not in this folder

`v61`, mean-reversion, short-side, expansion, factor-audit, walk-forward, ETH-adaptive and
tradfi studies also have reports in `../reports/`; their scripts stayed in the local workspace
and are not part of this backup. Chart-only scripts (`*_chart.py`, which render PNGs) are
excluded as well.
