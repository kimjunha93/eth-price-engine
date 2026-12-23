# deriv-30d-backtest

Top 10 OKX USDT 무기한 선물(`BTC, ETH, XRP, SOL, DOGE, ADA, AVAX, LINK, TRX, BCH`)의 최근 30일(1H)
파생수급 데이터로 `개미(계좌) L/S × 고래(상위 트레이더) L/S × OI 4상태 × 펀딩비` 조합별
4h / 24h 전방 수익률을 백테스트한다.

## 재현

```bash
cd research/deriv-30d-backtest
python3 collect.py        # OKX 공개 API -> data/raw/*.json (캐시 있으면 유지, --refresh 로 재수집)
python3 build_panel.py    # data/raw -> data/panel.csv (룩어헤드 0 규칙 + assert)
python3 analyze.py        # results/tables/*.csv, results/summary.json (약 60초, SEED 고정)
```

요구: Python 3.12, pandas, numpy, scipy, requests.

## 파일

| 파일 | 내용 |
|---|---|
| `collect.py` | OKX `market/candles`, `rubik/.../open-interest-volume`, `rubik/.../long-short-account-ratio`, `rubik/.../long-short-position-ratio-contract-top-trader`, `public/funding-rate-history` 수집 (rubik 0.42s 간격·429 재시도) |
| `build_panel.py` | 확정봉(confirm=1)만 사용, ts+1h 의사결정 규칙, 펀딩 as-of(≤ 의사결정 시각) 매핑, 전방수익 `ret_4h=C_{t+4}/C_t−1`, `ret_24h=C_{t+24}/C_t−1` |
| `analyze.py` | 4분면(50% 절대 / 7일 상대)·극단 필터·조합(4×4×3)·주변 분해, 타임스탬프 24h 블록부트스트랩(B=2000), 코인별 원형 시프트 무작위화(B=2000)+Bonferroni, 폭락 72h 제외 민감도 |
| `data/panel.csv` | 6,950행 × 17열 시간봉 패널 |
| `results/tables/*.csv` | 모든 표(검증 통계 포함) |
| `report.md` | 최종 보고서(표·해석·결론) |

## 핵심 규칙 (룩어헤드 0)

- 봉 t의 timestamp = 봉 시작(UTC). 종가 `C_t` 는 `ts+1h` 에 확정.
- rubik 지표 버킷 `ts` 도 보수적으로 `ts+1h` 시점에만 반영.
- 진입 = `C_t` (의사결정 ts+1h) → 청산 = `C_{t+4}` (ts+5h) / `C_{t+24}` (ts+25h).
- 펀딩비는 의사결정 시각까지 **정산된** 최근 펀딩(`fundingTime ≤ ts+1h`)만 매핑.
- 미확정 봉(`confirm="0"`) 제외.
