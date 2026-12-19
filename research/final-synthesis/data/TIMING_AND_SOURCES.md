# 데이터 사본 · 출처 · 시차(look-ahead 금지) 정의

이 폴더의 CSV는 `work_research/final-synthesis/src/` 코드가 그대로 읽는 **원본 사본**이다.
(운영 코드·기존 `research/v7-deep-audit/` 등은 수정하지 않았다.)

## 1. 파일 목록

| 파일 | 내용 | 기간 | 행 수 | MD5 |
|---|---|---|---:|---|
| `bithumb_daily.csv` | 빗썸 KRW 일봉 10종목 (BTC·ETH·XRP·SOL·DOGE·ADA·AVAX·LINK·TRX·BCH) OHLCV·거래대금 | 2013-12-27 ~ 2026-12-18 | 30,329 | `c36a1d0698cde69e5f8793640cf9b110` |
| `etf_flows_eth.csv` | 미국 현물 ETH ETF 일별 순유입 합계(Farside, 백만달러) | 2024-07-23 ~ 2026-12-18 | 616 | `74fa931e0c3c98702c99bf938587b55c` |
| `etf_flows_btc.csv` | 미국 현물 BTC ETF 일별 순유입 합계(Farside, 백만달러) — 참고(미사용) | 2024-01-11 ~ 2026-12-18 | 754 | `e92da3746a052f298f61ad9cdb51db1b` |
| `fng_daily.csv` | Alternative.me 공포·탐욕 지수 일별 | 2018-02-01 ~ 2026-12-19 | 3,240 | `af1c57f4a85d718697f92f62eee84334` |

- `bithumb_daily.csv`는 선행 연구 `work_research/v7-external-filters/data/bithumb_daily.csv`와 **MD5 동일**(`c36a1d06…`),
  `research/v7-deep-audit/data/bithumb_daily.csv`(열 이름만 다름: coin/value_quote)와 값이 전부 일치(30,329행, close·open 100% 일치).
- `etf_flows_*.csv`, `fng_daily.csv`는 선행 연구 `work_research/v7-external-filters/data/`에서 그대로 복사.
- 원천: 빗썸 일봉 API(KST 00:00 마감) / Farside `bitcoin-etf-flow-all-data`·`ethereum-etf-flow-all-data` / Alternative.me FNG API.
- 시간대: 모든 날짜 라벨은 별도 표기가 없으면 **KST 달력일**. FNG·ETF·미국 지표는 원천 라벨의 시간대를 아래처럼 해석한다.

## 2. 미래참조 금지 — 데이터별 as-of 규칙 (구현 그대로)

빗썸 일봉 라벨 `b`는 KST `[b 00:00, b+1 00:00)` 봉이다. 종가는 **KST b+1 00:00 = UTC b 15:00**에 확정되고,
신호는 같은 시각의 다음 봉(= 라벨 b+1) 시가에 체결된다(일봉 라벨 `b+1`의 00:00 = 같은 시각).

| 데이터 | 원천 시각/라벨 | 봉 `b`의 신호에 허용되는 데이터 | 코드(구현) |
|---|---|---|---|
| 빗썸 가격·거래량 | 봉 b 종가 확정 = KST b+1 00:00 | 봉 b까지의 OHLCV (`≤ b`) | 봉 b 종가로 지표 계산 → b+1 시가 체결 |
| V7 신호 | — | `close_b > SMA20_b` AND `Wilder RSI14_b > 50` | `common.signal_v7` |
| Momentum 3D 신호 | — | `close_b > SMA20_b` AND `close_b/close_{b−1}−1 ≥ +5%` AND `close_b > open_b` | `part1.signal_momentum` |
| FNG (Alternative.me) | 일별 행 라벨 u = UTC u 00:00 | **`u ≤ b − 1`** (lag 1일) | `common.FNG.asof(lag=1)` |
| 미국 현물 ETH ETF 순유입 (Farside) | 미국 거래일 라벨 u, 장 마감 후 집계 | **`u ≤ b − 2`** (lag 2일; 발표 지연 포함) | `common.ETFFlow.trailing(..., lag=2)` |
| BTC 200일선 필터 (T16) | BTC 일봉 b 종가·SMA200 | **신호봉 b의 종가·SMA200** (실행 b+1 시가) | `common.risk_control_mult` |
| vol60 변동성 타게팅 (T16) | 봉 b까지 확정된 일간수익률 | **신호봉 b 기준 T16 코드 그대로: `c[k−21:k]/c[k−22:k−1]−1`(실행일 k=b+1) = 21개 일간수익률(종료일 b−20 … b)** 의 표본표준편차×√365 | `common.risk_control_mult` |

- ETF `flow{n}` = 관측일 `u ≤ b−2`인 마지막 n개 관측치의 순유입 합(백만달러). 값이 아직 없는 구간(관측 n개 미만)은 **통과(필터 비활성)** 로 둔다.
  - 가용 시작일(실측): `flow25` → 2024-08-28, `flow30` → 2024-09-04.
- FNG 는 값이 없는 구간(2018-02-02 이전)은 통과.
- `fng_daily.csv`의 마지막 행 2026-12-19는 진행 중 잠정치이며 어떤 봉에도 쓰이지 않는다(lag 1 → 마지막 봉 2026-12-18에는 2026-12-17 값 사용).
- `etf_flows_eth.csv` 마지막 행 2026-12-18은 봉 2026-12-18에 쓰이지 않는다(lag 2 → 2026-12-16 이하만 사용).
- 모든 체결은 봉 `b+1`의 시가(00:00 KST) — 신호 확정 시각과 동시. 00:00 시가 정확 체결 가정(체결 지연은 선행 연구에서 별도 검증·취약성 기록됨).

## 3. 비용 가정

- 기본(편도 **9bp**): 수수료 4bp + 슬리피지 5bp, 곱셈 반영
  - 매수 `open × (1.0004)(1.0005)` = `open × 1.0009002`
  - 매도 `open × (0.9996)(0.9995)` = `open × 0.9991002`
- 스트레스: 편도 15bp(수수료 4 + 슬리피지 11), 25bp(수수료 4 + 슬리피지 21 — 빗썸 기본 수수료 수준).
- 현금 이자 0%, 공매도·레버리지 없음, 초기자본 10,000,000원.

## 4. 평가창

| 창 | 시작 | 비고 |
|---|---|---|
| 전 역사 | 2013-12-27 | 참고 |
| 전 기간(2016) | 2016-01-01 | Part 1 |
| FNG 전 구간 | 2018-02-02 | FNG 첫 가용 |
| 공통10 | 2022-03-11 | AVAX 상장일, 10종목 전원 존재 |
| ETF+FNG 공통 | 2024-09-01 | brief 지정 |
| OOS | 2025-01-01 | brief 지정 |
| 종료 | 2026-12-18 | 완성 일봉 |
