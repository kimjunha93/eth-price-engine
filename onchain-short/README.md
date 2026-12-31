# 온체인 입금 숏 (onchain-short)

거래소로의 **온체인 대량 입금(= 매도 압력)** 을 Nansen 데이터로 잡아, **하락장에서만** 52종 알트를 1배 숏으로 3일 보유하는 시그널 보드 + 섀도우 로거 + 6개월 백테스트 데이터 묶음이다.

- 미니앱(Flask + 단일 HTML): 52종 전 종목 시그널 보드 (`SHORT` / `WATCH` / `IDLE`)
- 일일 섀도우 로거: 매일 09:10 KST에 BTC 50일선 스위치 확인 → 하락장일 때만 Nansen 52종 스캔 → 진입 신호 기록 → 3일 만기 자동 채점
- 백테스트 원본 데이터: 6개월치 4개 그룹 (`data/backtest/`)
- 첫 실시간 스캔 스냅샷: 2026-12-31 09:14 KST (`data/shadow_*.json`)

> 100% 모의(섀도우) 기록이다. 실주문 코드는 포함하지 않는다.

---

## 1. 전략 규칙

| 항목 | 규칙 |
|---|---|
| 레짐 스위치 | 빗썸 `BTC_KRW` 일봉 종가 **< 50일선** 이면 ON(하락장만), **≥ 50일선** 이면 OFF (스캔조차 안 함, 크레딧 0) |
| 유니버스 | **52종** = 빗썸 KRW 상장 ∩ Nansen 지원 체인 **선물전용 43종** (`universe.json`) + **ETH 메인넷 정품 9종** (`AAVE, LINK, UNI, ARB, ONDO, ENA, LDO, CRV, PEPE`, `shadow_logger.py`의 `ETH_MAJORS`) |
| 신호 데이터 | Nansen `POST /api/v1/tgm/historical-token-flow-summary` (chain, token_address, 최근 3일 `date_range`) |
| 진입 조건 | `exchange_net_flow_usd > +$100,000` **AND** `exchange_net_flow_usd / exchange_avg_flow_usd > 2.0x` |
| 진입 | 신호 발생일 종가에 **1배 숏** (빗썸 KRW 현재가) |
| 보유 | **3일** (`exit_due` = 신호일 + 3일) |
| 손절 | **SL +20%** (진입가 × 1.20 도달 시 그 가격에 청산 — 숏이므로 손실) |
| 비용 | 왕복 수수료 **0.20%** 차감 |
| 만기 청산 | 진입일 +3일 종가. 단 3일 중 일봉 고가가 SL가를 먼저 터치하면 SL가로 청산 |
| 진입 대기 (`WATCH`) | `(+$50k & 1.5x↑)` 또는 `+$50k 초과` 또는 `1.5x 초과` 중 하나 이상 충족. **관찰용이며 진입 신호가 아니다** |
| 관망 (`IDLE`) | 그 외 |

`shadow_logger.py`의 상수 (`FEE_PCT=0.20`, `SL_PCT=20.0`, `MIN_INFLOW_USD=100_000`, `MIN_RATIO=2.0`, `HOLD_DAYS=3`, `WATCH_INFLOW_USD=50_000`, `WATCH_RATIO=1.5`, `MIN_SCAN_CREDITS=260`) 이 규칙의 단일 소스다.

---

## 2. 6개월 백테스트 검증 요약

- 기간: **2026-07-05 ~ 2026-12-26**
- 레짐 기준: **OKX `BTC-USDT` 일봉 50일선** (2026-04-24~2026-12-30, **누락 0건**)
- 조건: 1배 숏 · 3일 보유 · 왕복 수수료 0.20% 차감 · 1,000만 원 시드 · 100% 균등분할 누적

| 레짐 | 그룹 | 건수 | 승률 | 건당 평균 | 누적 | MDD | 메모 |
|---|---|---:|---:|---:|---:|---:|---|
| 하락장 `BTC < 50일선` | **52종 합산 (손절 X)** | 30 | **76.7%** | **+6.28%** | **+83.6%** | -0.4% | 최악 -5.1% |
| 하락장 `BTC < 50일선` | **선물전용 43종 (SL +20%)** | 24 | 70.8% | +3.91% | +30.4% | -9.8% | 20% 분산 시 **+18.5%** (MDD -5.1%) |
| 상승장 `BTC ≥ 50일선` | 실전 규칙상 **OFF (0%)** | — | — | — | — | — | 스위치 OFF → 스캔/진입 없음 |
| 상승장 (억지로 켤 때) | 52종 합산 (손절 X) | 34 | 61.8% | **-1.01%** | +0.4% | **-41.3%** | 최악 -71.7% |

- 1,000만 원 환산: 하락장만 ON → 52종 손절X **1,836만 원**, 선물전용43 `SL+20%` **1,304만 원**(20% 분산 1,185만 원). 상승장 억지 ON → 52종 1,004만 원(중간 587만 원대).
- **초기 3그룹 합산 검증 수치** `n=45, 승률 80.0%, 건당 +6.26%`(선물전용 43종 n=30·76.7%·+6.01% + 중·대형 16종 n=9·88.9%·+6.21% + ETH 정품 9종 n=6·83.3%·+7.55%) 는 **빗썸 `BTC_KRW` 일봉 50일선 기준**이다. 위 표의 OKX BTC 일봉 재계산과 기준이 다르므로 구분해서 본다. 미니앱의 `bt_ref`(기준선 카드)는 이 초기 3그룹 수치를 표시한다.

---

## 3. 파일 구조

```
onchain-short/
├── README.md
├── requirements.txt
├── .env.example                 # NANSEN_API_KEY 자리표시자만
├── .gitignore
├── app.py                       # Flask: GET /, /api/load, /api/live
├── index.html                   # 단일 파일 프론트엔드(시그널 보드)
├── shadow_logger.py             # 일일 섀도우 로거 + 52종 스냅샷 생성
├── universe.json                # 선물전용 43종 [sym, chain, token_address]
└── data/
    ├── shadow_snapshot.json     # 52종 최신 스캔 원시값 (보드 데이터)
    ├── shadow_summary.json      # 요약 + top_watch + new_hits
    ├── shadow_log.jsonl         # 진입 기록(open) / 청산 기록(closed) 한 줄 1건
    └── backtest/
        ├── results_90d.json             # 2026-10-03~12-26, 591건, 43종
        ├── results_jul_sep_oos.json     # 2026-07-05~09-27, 502건, 35종 (미개봉 OOS)
        ├── results_eth_canonical_6m.json# 2026-07-05~12-17, 108건, ETH 정품 9종
        └── results_majors_6m.json       # 2026-07-05~12-17, 192건, 중·대형 16종
```

### 백테스트 데이터 스키마

`results_90d.json` / `results_jul_sep_oos.json` (배열, 이벤트 1건 = 종목×날짜):

| 필드 | 의미 |
|---|---|
| `sym`, `chain`, `date` | 심볼 / 체인 / UTC 날짜 |
| `ex`, `ea`, `ex_ratio` | `exchange_net_flow_usd` / `exchange_avg_flow_usd` / `ex / ea` |
| `fw`, `fa`, `fw_ratio` | fresh-wallet 순유입 USD / 평균 / 배수 (기각된 보조 지표) |
| `wh`, `sm`, `tp` | whale / smart-trader / top-PNL 지갑 순유입 USD |
| `r24`, `r72`, `max72` | 신호일 종가 대비 +24h / +72h / 72h 내 최대 등락률(%) — 숏 수익률은 부호 반대 |

`results_eth_canonical_6m.json` / `results_majors_6m.json`:

| 필드 | 의미 |
|---|---|
| `sym`, (`chain`), `date` | 심볼 / 체인 / 날짜 |
| `ex`, `ea`, `ex_ratio` | 거래소 순유입 USD / 평균 / 배수 |
| `r72`, (`max72`) | +72h 수익률(%) / 72h 내 최대 등락률(%) |
| `btc_lt50` | 그 날 BTC 종가 < 50일선 여부 (레짐 플래그) |

---

## 4. 실행 방법

요구 사항: Python 3.9+ (로거는 표준 라이브러리만, 앱은 `flask`).

```bash
pip install -r requirements.txt
cp .env.example .env              # NANSEN_API_KEY=발급키 로 채운 뒤
export NANSEN_API_KEY="..."       # 셸 환경변수로 전달 (코드에 키 하드코딩 없음)
```

### 로거

```bash
python shadow_logger.py --dry-run        # 크레딧 0: BTC 레짐만 확인, 파일 저장 안 함
python shadow_logger.py --seed-snapshot  # 크레딧 0: 스냅샷 없을 때 52종 IDLE로 시드
python shadow_logger.py                  # 하락장이면 52종 스캔, 상승장이면 0크레딧
```

- **하루 크레딧 소모**: 하락장 ~**260**(52종 × 약 5크레딧 + 계정 조회 2회), **상승장 0**. 잔여 크레딧이 260 미만이면 스캔을 건너뛴다(`scan_status: low_credits`).
- 실행 시각: 매일 **09:10 KST** 권장 (00:00 UTC 일봉 마감 후 Nansen 집계 반영 + 10분 버퍼). 09:00 KST = 00:00 UTC.
- 경로: 기본값은 스크립트 옆 `./data`, `./universe.json`. 필요하면 `ONCHAIN_DATA_DIR`, `ONCHAIN_UNIVERSE_PATH` 환경변수로 덮어쓴다.

### 웹앱

```bash
python app.py                      # http://127.0.0.1:5000  (PORT 환경변수로 포트 변경)
# 또는
flask --app app run --port 5000
```

- `index.html`은 루트(`/`)에서 서빙한다. `api/load`, `api/live` 가 상대 경로라 루트 마운트가 필요하다.
- `GET http://127.0.0.1:5000/api/load` 로 JSON 응답 확인.

---

## 5. API 스펙

### `GET /api/load`
저장된 `data/shadow_snapshot.json` · `shadow_summary.json` · `shadow_log.jsonl` 로 즉시 응답. 외부 호출 없음(오프라인 동작).

### `GET /api/live`
`/api/load`와 같은 응답에 더해, 빗썸 `BTC_KRW` 24h 캔들로 **지금의 BTC 종가/50일선/갭/regime** 을 실시간 계산해 덮어쓴다. 빗썸 호출 실패 시 저장값으로 폴백.

### 응답 필드

| 필드 | 타입 | 설명 |
|---|---|---|
| `regime` | `"BEAR_SHORT_ON"` \| `"BULL_OFF"` | BTC < 50일선이면 ON |
| `btc_close_krw`, `btc_ma50_krw` | int | BTC 종가 / 50일선 (KRW) |
| `btc_gap_pct` | float | `(종가/50일선 - 1) × 100` |
| `btc_date` | string | 기준 일봉 날짜 (UTC) |
| `credits_remaining` | int \| null | Nansen 잔여 크레딧 |
| `last_scan` | string | 마지막 스캔 시각 (ISO UTC) |
| `snapshot_updated_at` | string | 스냅샷 갱신 시각 (ISO UTC) |
| `pending_first_scan` | bool | 첫 스캔 전(52종 전부 IDLE 대기) 여부 |
| `scanned_today` | int | 오늘 스캔한 종목 수 (0~52) |
| `token_count` | int | 52 |
| `counts` | `{short, watch, idle}` | 티어별 카운트 |
| `tokens[]` | array | 52종 보드. 정렬: SHORT → WATCH → IDLE, `score` 내림차순, `ex_inflow_usd` 내림차순, `sym` |
| `open_count`, `closed_count` | int | 진행 중 / 채점 완료 기록 수 |
| `win_rate_pct`, `avg_pnl_pct` | float | 청산 기록 승률(%) / 건당 평균 손익(%) |
| `shadow_equity_krw`, `shadow_ret_pct` | int, float | 1,000만 원 시드, 건당 20% 배분 복리 모의 잔고와 수익률 |
| `open_rows[]`, `closed_rows[]` | array | `shadow_log.jsonl` 레코드 (최대 30건) |
| `bt_ref` | object | 6개월 기준선 카드: `{n_total:45, wr_pct:80.0, avg_pct:6.26, groups:[{name,n,wr,avg,sl20}]}` |

### `tokens[]` 원소

| 필드 | 타입 | 설명 |
|---|---|---|
| `sym` | string | 심볼 (빗썸 KRW 마켓) |
| `group` | `"swap_only"` \| `"eth_major"` | 선물전용 43 / ETH 정품 9 |
| `chain` | string | `ethereum`, `bnb`, `solana`, `base` |
| `price_krw` | float \| null | 스캔 시점 빗썸 KRW 현재가 |
| `ex_inflow_usd` | float \| null | 거래소 순유입 USD (3일) |
| `ex_avg_usd` | float \| null | 거래소 평균 유입 USD |
| `ex_ratio` | float \| null | `ex_inflow / ex_avg` (배수) |
| `tier` | `"SHORT"` \| `"WATCH"` \| `"IDLE"` | 아래 티어 정의 |
| `score` | float 0~100 | 근접도 점수 |
| `missing_hint` | string \| null | WATCH 종목이 확정까지 얼마나 부족한지 (예: `유입 +$87 부족`, `배수 1.0x 부족`, `둘 다 턱밑`) |
| `entry_price` | float | **SHORT만.** 진입가(KRW) |
| `sl_price` | float | **SHORT만.** 손절가 = 진입가 × 1.20 |
| `exit_due` | string | **SHORT만.** 만기 청산일 `YYYY-MM-DD` |
| `failed` | bool | Nansen 조회 실패 종목에만 `true` |
| `pending_first_scan` | bool | 첫 스캔 전 시드 종목에만 `true` |

### 티어 정의 (프론트엔드 로직)

```
classify_tier(ex_inflow_usd, ex_ratio):
  ex = ex_inflow_usd, r = ex_ratio
  SHORT : ex > 100000  AND r > 2.0
  WATCH : (ex > 50000 AND r > 1.5) OR ex > 100000 OR r > 2.0
  IDLE  : 그 외

proximity_score = min(1, ex / 100000) * 50 + min(1, r / 2.0) * 50   # 0~100, 100 = 두 문턱 모두 충족
```

- 데이터 없음(`ex_inflow_usd == null`) → `IDLE`, `score = 0`.
- UI 뱃지: 🔴 `숏 진입`(SHORT) / 🟡 `진입 대기`(WATCH + `missing_hint`) / ⚪ `관망`(IDLE), 첫 스캔 전엔 `PENDING`.
- 필터 탭: 전체(52) · 숏·대기 · 선물전용(43) · ETH정품(9).

---

## 6. 첫 실시간 스캔 결과 (2026-12-31 09:14 KST)

- `updated_at`: `2026-12-31T00:14:47Z` · `scan_status: scanned` · `scanned_today: 52` · `credits_remaining: 2,780`
- 레짐: **`BEAR_SHORT_ON`** — BTC 67,270,000 KRW < 50일선 73,005,080 KRW (`btc_gap_pct -7.86%`, 기준일 2026-12-30)
- 카운트: 🔴 **SHORT 2** · 🟡 **WATCH 7** · ⚪ **IDLE 43**

**숏 진입 (SHORT, 2종)** — 기록일 2026-12-31, 만기 2027-01-03

| 심볼 | 그룹·체인 | 순유입 | 배수 | 진입가 | 손절가(+20%) |
|---|---|---:|---:|---:|---:|
| `BTW` | swap_only · bnb | +$181,943 | 3.18x | 519 KRW | 622.8 |
| `LDO` | eth_major · ethereum | +$103,094 | 2.83x | 301 KRW | 361.2 |

**진입 대기 (WATCH, 상위)** — 진입 아님

| 심볼 | 체인 | 순유입 | 배수 | 점수 | 부족한 것 |
|---|---|---:|---:|---:|---|
| `PIEVERSE` | bnb | +$99,913 | 3.05x | 100.0 | 유입 +$87 부족 |
| `LINK` | ethereum | +$320,583 | 1.03x | 75.6 | 배수 1.0x 부족 |
| `BB` | solana | +$10,451 | 7.81x | 55.2 | 유입 +$90k 부족 |
| `ACU` | bnb | +$9,316 | 2.04x | 54.7 | 유입 +$91k 부족 |
| `HOME` | solana | +$4,661 | 3.73x | 52.3 | 유입 +$95k 부족 |

**진행 중 기록**: 2건 open (위 BTW·LDO), 0건 closed, 모의 잔고 1,000만 원.

---

## 7. 한계 / 주의사항

- **100% 섀도우 모의 기록**이다. 실주문 코드 없음. Nansen 조회와 빗썸 공개 시세만 사용한다.
- **레버리지 1배 필수.** 2배 이상은 검증하지 않았고 MDD·청산 위험이 커진다.
- **상승장(`BTC ≥ 50일선`) 스위치 OFF 필수.** 억지로 켜면 승률 61.8%·건당 -1.01%·MDD -41.3%·최악 -71.7%로 깨진다.
- 백테스트 가정: 신호일 종가 진입 → 3일 뒤 종가 청산, 3일 내 고가가 SL +20% 터치 시 SL가 청산, 왕복 비용 0.20%. 펀딩비는 미반영(별도 검증에서 평균 +0.10% 수취로 숏에 유리).
- 표본이 하락장 30건·상승장 34건으로 작다. 누적 +83.6%는 6개월·100% 균등분할 가정의 결과이고 미래 수익을 보장하지 않는다.
- `WATCH`는 진입 대기 관찰용이지 미리 진입하는 신호가 아니다.
- Nansen 데이터(historical-token-flow-summary) 의존. API 실패 종목은 `failed: true`, `IDLE`로 표시.
- 유니버스는 빗썸 KRW 상장 종목과 Nansen 지원 체인에 한정된다. 신규 상장·상폐 시 `universe.json` 갱신 필요.
- 실거래 전에는 소액·섀도우 병행으로 슬리피지와 체결을 별도 확인해야 한다.
