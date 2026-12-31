# 온체인 입금 숏 (onchain-short)

거래소로의 **온체인 대량 입금(= 매도 압력)** 을 Nansen 데이터로 잡아, **하락장에서만** 52종 알트를 1배 숏으로 3일 보유하는 시그널 보드 + 섀도우 로거 + 6개월 백테스트 데이터 묶음이다.

- 미니앱(Flask + 단일 HTML): 52종 전 종목 시그널 보드 (`SHORT` / `WATCH` / `IDLE`) + 실시간 모의 기록 + OKX 실시간 USDT 시세·미실현 손익
- 일일 섀도우 로거: 매일 09:10 KST에 OKX BTC-USDT 50일선 스위치 확인 → 하락장일 때만 Nansen 52종 스캔 → 진입 신호 기록 → 3일 만기 자동 채점
- 가격·레짐 기준: **OKX 공개 API(키 불필요 · 0 Nansen 크레딧) USDT** — BTC 레짐은 OKX `BTC-USDT` 1Dutc 일봉, 종목 가격·24h 변동률은 OKX `SYM-USDT-SWAP` 벌크 티커
- 백테스트 원본 데이터: 6개월치 4개 그룹 (`data/backtest/`)
- 첫 실시간 스캔 스냅샷: 2026-12-31 09:14 KST (`data/shadow_*.json`, USDT 환산 백필 완료)

> 100% 모의(섀도우) 기록이다. 실주문 코드는 포함하지 않는다.

---

## 1. 전략 규칙

| 항목 | 규칙 |
|---|---|
| 레짐 스위치 | OKX `BTC-USDT` 1Dutc 일봉 종가 **< 50일선** 이면 ON(하락장만), **≥ 50일선** 이면 OFF (스캔조차 안 함, 크레딧 0) |
| 유니버스 | **52종** = 빗썸 KRW 상장 ∩ Nansen 지원 체인 **선물전용 43종** (`universe.json`) + **ETH 메인넷 정품 9종** (`AAVE, LINK, UNI, ARB, ONDO, ENA, LDO, CRV, PEPE`, `shadow_logger.py`의 `ETH_MAJORS`) |
| 신호 데이터 | Nansen `POST /api/v1/tgm/historical-token-flow-summary` (chain, token_address, 최근 3일 `date_range`) |
| 진입 조건 | `exchange_net_flow_usd > +$100,000` **AND** `exchange_net_flow_usd / exchange_avg_flow_usd > 2.0x` |
| 진입 | 신호 발생일 **OKX `SYM-USDT-SWAP` 현재가(USDT)에 1배 숏** (`entry_price`, `price_currency: "USDT"`). 2026-12-31 기존 2건은 KRW→USDT 백필 시 당일 1Dutc 시가(00:00 UTC = 09:00 KST)로 환산했고 원래 KRW 값은 `entry_price_krw_legacy`에 보존 |
| 보유 | **3일** (`exit_due` = 신호일 + 3일) |
| 손절 | **SL +20%** (진입가 × 1.20 도달 시 그 가격에 청산 — 숏이므로 손실) |
| 비용 | 왕복 수수료 **0.20%** 차감 |
| 만기 청산 | 진입일 +3일 종가. 단 3일 중 OKX `SYM-USDT-SWAP` 1Dutc 일봉 고가가 SL가를 먼저 터치하면 SL가로 청산 |
| **모의 배분 규칙** | **최대 3종목 균등 (상한 50%)** — 진입일(`date`)별로 `ex_ratio` 내림차순 상위 **최대 3종목** 선정 후 `weight = min(0.50, 1/선정 수)`. 1종목 → **50%**, 2종목 → **50%·50%**, 3종목 이상 → 상위 3종목 **33.33%씩**, 나머지는 0% |
| 진입 대기 (`WATCH`) | `(+$50k & 1.5x↑)` 또는 `+$50k 초과` 또는 `1.5x 초과` 중 하나 이상 충족. **관찰용이며 진입 신호가 아니다** |
| 관망 (`IDLE`) | 그 외 |

`shadow_logger.py`의 상수 (`FEE_PCT=0.20`, `SL_PCT=20.0`, `MIN_INFLOW_USD=100_000`, `MIN_RATIO=2.0`, `HOLD_DAYS=3`, `WATCH_INFLOW_USD=50_000`, `WATCH_RATIO=1.5`, `MIN_SCAN_CREDITS=260`) 이 신호 규칙의 단일 소스다. 배분 규칙 상수(`ALLOC_MAX_N=3`, `ALLOC_CAP=0.50`, `ALLOC_RULE="최대 3종목 균등 (상한 50%)"`)는 미니앱 `app.py`에 있다(표시·모의 잔고 계산용).

### 실시간 시세 (OKX 공개 API · 무료 · 0 크레딧)

- `GET /api/load`, `GET /api/live` 모두 OKX SWAP 벌크 티커(`/api/v5/market/tickers?instType=SWAP`)와 OKX `BTC-USDT` 일봉(`bar=1Dutc`)을 호출해 **지금의 USDT 가격**을 붙인다. `/api/load`는 타임아웃 3초, `/api/live`는 5초. 호출 실패 시 저장된 스냅샷 값으로 폴백한다(`live_prices: false`).
- 52종 토큰: `price_usd`(OKX 실시간 `last`) · `change_24h_pct`(전일 대비) · `price_live` · `inst_id`.
- 진행 중(open) 행: `live_price_usd` · `change_24h_pct` · `live_gross_pct = (진입가 − 현재가) / 진입가 × 100` · `live_pnl_pct = live_gross_pct − 0.20` · `sl_dist_pct = (SL가 − 현재가) / 현재가 × 100`.

---

## 2. 화면 구성 (위에서부터)

1. **BTC 50일선 레짐 카드** — 레짐 뱃지(ON/OFF), OKX BTC-USDT 종가·50일선·갭, 남은 Nansen 크레딧, 진행 중 건수, 3칸 카운터(🔴 숏 진입 / 🟡 진입 대기 / ⚪ 관망)
2. **누적 모의 성적표** — 1,000만 원 시드 모의 잔고·승률·평균 순손익, 배분 규칙 `최대 3종목 균등 (상한 50%)`
3. **실시간 모의 기록** — 진행 중 / 채점 완료 탭. **52종 시그널 보드 위로 이동**한 섹션. 진행 중 행에는 OKX 실시간 가격·미실현 손익·SL까지 거리 표시
4. **52종 전 종목 시그널 보드** — 필터: 전체(52) · 숏·대기 · 선물전용(43) · ETH정품(9). 가격·24h 변동률은 OKX USDT-SWAP 실시간 시세
5. **6개월 검증 기준선(백테스트)** — 초기 3그룹 합산 `n=45, 승률 80.0%, 건당 +6.26%`

---

## 3. 6개월 백테스트 검증 요약

- 기간: **2026-07-05 ~ 2026-12-26**
- 레짐 기준: **OKX `BTC-USDT` 일봉 50일선** (2026-04-24~2026-12-30, **누락 0건**)
- 조건: 1배 숏 · 3일 보유 · 왕복 수수료 0.20% 차감 · 1,000만 원 시드. 수익률(%)은 당시 빗썸 KRW 캔들 기준

| 레짐 | 그룹 | 건수 | 승률 | 건당 평균 | 누적 | MDD | 메모 |
|---|---|---:|---:|---:|---:|---:|---|
| 하락장 `BTC < 50일선` | **52종 합산 (손절 X)** | 30 | **76.7%** | **+6.28%** | **+83.6%** | -0.4% | 최악 -5.1% |
| 하락장 `BTC < 50일선` | **선물전용 43종 (SL +20%)** | 24 | 70.8% | +3.91% | +30.4% | -9.8% | 20% 분산 시 **+18.5%** (MDD -5.1%) |
| 상승장 `BTC ≥ 50일선` | 실전 규칙상 **OFF (0%)** | — | — | — | — | — | 스위치 OFF → 스캔/진입 없음 |
| 상승장 (억지로 켤 때) | 52종 합산 (손절 X) | 34 | 61.8% | **-1.01%** | +0.4% | **-41.3%** | 최악 -71.7% |

- 1,000만 원 환산: 하락장만 ON → 52종 손절X **1,836만 원**, 선물전용43 `SL+20%` **1,304만 원**(20% 분산 1,185만 원). 상승장 억지 ON → 52종 1,004만 원(중간 587만 원대).
- **초기 3그룹 합산 검증 수치** `n=45, 승률 80.0%, 건당 +6.26%`(선물전용 43종 n=30·76.7%·+6.01% + 중·대형 16종 n=9·88.9%·+6.21% + ETH 정품 9종 n=6·83.3%·+7.55%) 는 **빗썸 `BTC_KRW` 일봉 50일선 기준**이다. 위 표의 OKX BTC 일봉 재계산과 기준이 다르므로 구분해서 본다. 미니앱의 `bt_ref`(기준선 카드)는 이 초기 3그룹 수치를 표시한다.

---

## 4. 파일 구조

```
onchain-short/
├── README.md
├── requirements.txt             # flask
├── .env.example                 # NANSEN_API_KEY 자리표시자만
├── .gitignore
├── app.py                       # Flask: GET /, /api/load, /api/live
├── index.html                   # 단일 파일 프론트엔드(시그널 보드 + 실시간 기록)
├── shadow_logger.py             # 일일 섀도우 로거 + 52종 스냅샷 생성 (OKX USDT 가격)
├── backfill_okx_usd.py          # (감사용) 2026-12-31 KRW 기록·스냅샷·요약 → OKX USDT 일괄 환산 스크립트
├── universe.json                # 선물전용 43종 [sym, chain, token_address]
└── data/
    ├── shadow_snapshot.json     # 52종 최신 스캔 원시값 (보드 데이터, USDT)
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

## 5. 실행 방법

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
- 경로: 기본값은 스크립트 옆 `./data`, `./universe.json` (`ROOT = Path(__file__).resolve().parent`). 필요하면 `ONCHAIN_DATA_DIR`, `ONCHAIN_UNIVERSE_PATH` 환경변수로 덮어쓴다.
- 가격·레짐은 전부 OKX 공개 API다(무료, 키 불필요).

### 웹앱

```bash
python app.py                      # http://127.0.0.1:5000  (PORT 환경변수로 포트 변경)
# 또는
flask --app app run --port 5000
```

- `index.html`은 루트(`/`)에서 서빙한다. `api/load`, `api/live` 가 상대 경로라 루트 마운트가 필요하다.
- `GET http://127.0.0.1:5000/api/load` 로 JSON 응답 확인.
- 외부 OKX 호출이 안 되면 저장된 스냅샷 값으로 폴백하므로 오프라인에서도 화면이 뜬다.

### (선택) backfill_okx_usd.py

2026-12-31 최초 스캔은 빗썸 KRW 가격으로 기록됐던 것을 OKX USDT로 일괄 환산한 1회성 감사 스크립트다. `shadow_logger.py`를 모듈로 불러 같은 OKX API를 사용하며, 이미 USDT로 환산된 행은 건드리지 않는다. 새로 돌릴 필요는 없다.

---

## 6. API 스펙

### `GET /api/load`
저장된 `data/shadow_snapshot.json` · `shadow_summary.json` · `shadow_log.jsonl` 을 읽고 **OKX 실시간 시세(타임아웃 3초)** 를 붙여 응답. OKX 실패 시 저장값으로 폴백.

### `GET /api/live`
같은 응답을 **OKX 실시간 시세(타임아웃 5초)** 로 다시 계산해 반환. OKX `BTC-USDT` 1Dutc 50개 봉으로 지금의 BTC 종가/50일선/갭/regime 을 실시간 계산해 덮어쓴다. 실패 시 저장값 폴백.

### 응답 필드

| 필드 | 타입 | 설명 |
|---|---|---|
| `currency` | `"USDT"` | 가격 기준 통화 |
| `price_source` | `"OKX"` | 시세 출처 |
| `btc_inst` | `"BTC-USDT"` | 레짐 기준 OKX 현물 일봉 |
| `live_prices` | bool | 이번 응답에 OKX 실시간 시세가 붙었는지 |
| `btc_live` | bool | 이번 응답에 OKX 실시간 BTC 레짐이 붙었는지 |
| `live_updated_at` | string \| null | OKX 실시간 시세 조회 시각 (ISO UTC) |
| `fee_pct` | float | 0.20 (왕복 수수료 %) |
| `regime` | `"BEAR_SHORT_ON"` \| `"BULL_OFF"` | BTC < 50일선이면 ON |
| `btc_close_usd`, `btc_ma50_usd` | float | BTC 종가 / 50일선 (USDT) |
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
| `shadow_equity_krw`, `shadow_ret_pct` | int, float | 1,000만 원 시드, **진입일별 상위 3종목 균등(상한 50%) 가중** 복리 모의 잔고와 수익률 |
| `alloc_rule`, `alloc_max_n`, `alloc_cap_pct` | string, int, float | `"최대 3종목 균등 (상한 50%)"`, 3, 50.0 |
| `open_rows[]`, `closed_rows[]` | array | `shadow_log.jsonl` 레코드 (최대 30건) + `alloc_pct`·`weight_pct`·`alloc_weight`, open 행에는 실시간 손익 필드 |
| `bt_ref` | object | 6개월 기준선 카드: `{n_total:45, wr_pct:80.0, avg_pct:6.26, groups:[{name,n,wr,avg,sl20}]}` |

### `tokens[]` 원소

| 필드 | 타입 | 설명 |
|---|---|---|
| `sym` | string | 심볼 (OKX `SYM-USDT-SWAP`) |
| `group` | `"swap_only"` \| `"eth_major"` | 선물전용 43 / ETH 정품 9 |
| `chain` | string | `ethereum`, `bnb`, `solana`, `base` |
| `inst_id` | string | OKX 인스트루먼트 ID (`SYM-USDT-SWAP`) |
| `price_usd` | float \| null | OKX 실시간 USDT 가격(실패 시 스냅샷 저장값) |
| `change_24h_pct` | float \| null | OKX 24h 변동률(%) (`last / open24h − 1`) |
| `price_live` | bool | 이번 응답 가격이 OKX 실시간인지 |
| `ex_inflow_usd` | float \| null | 거래소 순유입 USD (3일) |
| `ex_avg_usd` | float \| null | 거래소 평균 유입 USD |
| `ex_ratio` | float \| null | `ex_inflow / ex_avg` (배수) |
| `tier` | `"SHORT"` \| `"WATCH"` \| `"IDLE"` | 아래 티어 정의 |
| `score` | float 0~100 | 근접도 점수 |
| `missing_hint` | string \| null | WATCH 종목이 확정까지 얼마나 부족한지 (예: `유입 +$87 부족`, `배수 1.0x 부족`, `둘 다 턱밑`) |
| `entry_price` | float | **SHORT만.** 진입가(USDT) |
| `sl_price` | float | **SHORT만.** 손절가 = 진입가 × 1.20 (USDT) |
| `exit_due` | string | **SHORT만.** 만기 청산일 `YYYY-MM-DD` |
| `failed` | bool | Nansen 조회 실패 종목에만 `true` |
| `pending_first_scan` | bool | 첫 스캔 전 시드 종목에만 `true` |

### `open_rows[]` 실시간 손익 필드 (OKX)

| 필드 | 설명 |
|---|---|
| `alloc_pct`, `weight_pct` | 그 기록의 배분 비중(%) — 진입일별 상위 3종목 균등, 1종목 상한 50% |
| `inst_id`, `price_currency` | `SYM-USDT-SWAP`, `"USDT"` |
| `price_live` | OKX 티커에서 현재가를 받았는지 |
| `live_price_usd` | OKX 실시간 현재가(USDT) |
| `change_24h_pct` | OKX 24h 변동률(%) |
| `live_gross_pct` | 1배 숏 평가손익(%) = `(entry_price − live_price) / entry_price × 100` |
| `live_pnl_pct` | `live_gross_pct − 0.20` (왕복 수수료 차감) |
| `sl_dist_pct` | `(sl_price − live_price) / live_price × 100` (양수면 SL까지 남은 거리) |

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

## 7. 최신 실시간 스캔 결과 (2026-12-31 09:14 KST 스캔 · OKX USDT 환산)

- `updated_at`: `2026-12-31T00:14:47Z` · `scan_status: scanned` · `scanned_today: 52` · `credits_remaining: 2,780`
- 레짐: **`BEAR_SHORT_ON`** — OKX BTC-USDT 종가 **51,069.10 USDT** < 50일선 **53,613.33 USDT** (`btc_gap_pct -4.75%`, 기준일 2026-12-31)
- 카운트: 🔴 **SHORT 2** · 🟡 **WATCH 7** · ⚪ **IDLE 43**

**숏 진입 (SHORT, 2종)** — 기록일 2026-12-31, 만기 2027-01-03 · 2종목이므로 배분 **각 50%**

| 심볼 | 그룹·체인 | 순유입 | 배수 | 진입가 (USDT) | 손절가(+20%) | 참고: 구 KRW 진입가 |
|---|---|---:|---:|---:|---:|---:|
| `BTW` | swap_only · bnb | +$181,943 | 3.18x | 0.373 | 0.4476 | 519 KRW |
| `LDO` | eth_major · ethereum | +$103,094 | 2.83x | 0.224 | 0.2688 | 301 KRW |

**진입 대기 (WATCH, 상위)** — 진입 아님

| 심볼 | 체인 | 순유입 | 배수 | 점수 | 부족한 것 | OKX 가격(USDT) | 24h |
|---|---|---:|---:|---:|---|---:|---:|
| `PIEVERSE` | bnb | +$99,913 | 3.05x | 100.0 | 유입 +$87 부족 | 4.3022 | -10.71% |
| `LINK` | ethereum | +$320,583 | 1.03x | 75.6 | 배수 1.0x 부족 | 7.836 | +6.22% |
| `BB` | solana | +$10,451 | 7.81x | 55.2 | 유입 +$90k 부족 | 14.71 | +12.97% |
| `ACU` | bnb | +$9,316 | 2.04x | 54.7 | 유입 +$91k 부족 | 0.11388 | +36.38% |
| `HOME` | solana | +$4,661 | 3.73x | 52.3 | 유입 +$95k 부족 | 0.012967 | -21.38% |

**진행 중 기록**: 2건 open (위 BTW·LDO), 0건 closed, 모의 잔고 1,000만 원.

---

## 8. 한계 / 주의사항

- **100% 섀도우 모의 기록**이다. 실주문 코드 없음. Nansen 조회와 OKX 공개 시세만 사용한다.
- **레버리지 1배 필수.** 2배 이상은 검증하지 않았고 MDD·청산 위험이 커진다.
- **상승장(`BTC ≥ 50일선`) 스위치 OFF 필수.** 억지로 켜면 승률 61.8%·건당 -1.01%·MDD -41.3%·최악 -71.7%로 깨진다.
- 백테스트 가정: 신호일 종가 진입 → 3일 뒤 종가 청산, 3일 내 고가가 SL +20% 터치 시 SL가 청산, 왕복 비용 0.20%. 백테스트 수익률(%)은 당시 빗썸 KRW 캔들 기준이고, 실시간 기록·가격은 OKX USDT 기준이다. 펀딩비는 미반영(별도 검증에서 평균 +0.10% 수취로 숏에 유리).
- 표본이 하락장 30건·상승장 34건으로 작다. 누적 +83.6%는 6개월·100% 균등분할 가정의 결과이고 미래 수익을 보장하지 않는다.
- `WATCH`는 진입 대기 관찰용이지 미리 진입하는 신호가 아니다.
- `최대 3종목 균등 (상한 50%)`은 모의 잔고 계산·표시에 적용한 배분 규칙이며, 6개월 백테스트 표의 100% 균등분할 수치와는 다른 가정이다.
- Nansen 데이터(historical-token-flow-summary) 의존. API 실패 종목은 `failed: true`, `IDLE`로 표시.
- 유니버스는 빗썸 KRW 상장 종목 ∩ Nansen 지원 체인에 한정된다. 신규 상장·상폐, OKX 선물 미상장 시 `universe.json` 갱신이 필요하다.
- 실거래 전에는 소액·섀도우 병행으로 슬리피지와 체결을 별도 확인해야 한다.
