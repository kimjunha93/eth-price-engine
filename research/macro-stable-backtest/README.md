# macro-stable-backtest

스테이블코인 시총(DefiLlama) · DXY·미 10년물(FRED) · BTC 도미넌스/ETH·BTC 비율(CMC·Binance)을
V7(E1) 시그널과 결합/독립 백테스트한다. 결론 요약은 [report.md](report.md).

## 재현

```bash
cd research/macro-stable-backtest
python3 collect.py        # 원자료 → data/raw/* (이미 받아둠; --refresh 로 재수집)
python3 build_panel.py    # data/panel_daily.csv (3,066행 × 65열), data/coverage.json (룩어헤드 assert)
python3 analyze.py        # results/*.csv, summary.json, current_state.json (부트스트랩 B=2000)
```

요구: Python 3.12, pandas, numpy, scipy.

## 핵심 규칙

- 일봉 t = UTC 00:00~24:00 (Binance `BTCUSDT`/`ETHUSDT`, 2018-08-01~2026-12-22 완성봉).
  작성 시점(2026-12-24 01:00 KST)에 UTC 2026-12-23 봉은 진행 중이어서 제외.
- **신호 t일 종가 → t+1일 시가 체결**, 비용 왕복 0.1%(편도 5bp).
- V7(E1): 종가 > SMA20 AND Wilder RSI14 > 50 → 롱, 둘 중 하나 이탈 시 다음 날 시가 청산.
- as-of(보수적): 스테이블코인·도미넌스 라벨 ≤ t−1 / DGS10 ≤ t−2 / DTWEXBGS ≤ t−7 (H.10 주간 발표).
- 변형: AND 게이트 / 진입필터(entry-only) / 단독 / ETH·BTC 순환매, 총 81개 → BH-FDR·Bonferroni·White RC.

## 파일

| 파일 | 내용 |
|---|---|
| `collect.py` | DefiLlama `stablecoincharts/*`, FRED `DTWEXBGS`·`DGS10`, CMC `global-metrics/quotes/historical`, Binance 미러 `klines` 수집. FRED 는 커스텀 UA 를 거부해 기본 curl UA 사용 |
| `build_panel.py` | 가격·지표(V7, ETH/BTC, 스테이블코인 변화율, DXY/10Y 추세, 도미넌스) 패널 + 룩어헤드 assert + coverage.json |
| `analyze.py` | 81개 변형 백테스트, 블록 부트스트랩(B=2000, 21일), 다중검정, IS→OOS 선택, 연도별, 전방수익률 진단, DXY lag 민감도, 현재 상태 스냅샷 |
| `data/raw/*` | 원자료 JSON/CSV |
| `data/panel_daily.csv` | 최종 일별 패널 (3066 × 65) |
| `results/*` | `variants_results.csv`, `baselines.csv`, `bootstrap.csv`, `reality_check.csv`, `is_oos_selection.csv`, `is_oos_rank_corr.csv`, `rotation_vs_bh5050.csv`, `gate_forward_return_diagnostics.csv`, `sensitivity_dxy_lag.csv`, `yearly_returns.csv`, `summary.json`, `current_state.json` |
| `report.md` | 최종 보고서 |
