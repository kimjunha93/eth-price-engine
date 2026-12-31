# 자산 추세 시그널 — 설계 명세서 (dashboard)

> ⚠️ **이 폴더는 2026-12-18/19 시점의 동결된 백업·명세 스냅샷이다.**
> 이후 앱은 V8-D 단일 화면·종목별 마감 시각·FZ2027-1 등으로 바뀌었고, **현재 최신 사본**은
> `research/v8d-independent/mini_app/crypto-v50/` (`app.py` · `index.html`, 실배포 `mini-apps/crypto-v50/`과 바이트 동일)에 있다.
> 아래 명세와 해시(부록 B)는 이 폴더의 2026-12-18 버전 기준으로만 유효하다 — 최신 동작은 해당 폴더 코드와 루트 `README.md` §0을 본다.

> 이 문서만 읽고 `dashboard/app.py` + `dashboard/index.html`을 열면, 지금 서비스 중인
> Pickle 미니앱 **「자산 추세 시그널」(Daily Trend Signal · Top 10)** 을 같은 화면·같은 숫자로
> 다시 세우고, 고칠 수 있게 하는 것이 목적입니다.
> 다른 AI(ChatGPT 등)나 개발자가 **추측 없이** 재현할 수 있도록, 모든 수치는 현재 코드에서
> 읽은 실제 값입니다. 코드에 없는 것은 "없다"고 적었습니다.
>
> - 기준 파일: `dashboard/app.py` (99,345 bytes · MD5 `83c3fe1f2aa76aab573b8ea9afd9ad7e`),
>   `dashboard/index.html` (70,023 bytes · MD5 `2990bde914024016368e8b9799f6ea65`)
> - 이 두 파일은 운영 소스 `mini-apps/crypto-v50/`과 **바이트 단위로 동일**합니다(부록 B).
> - 문서 작성일: 2026-12-18 (KST). 기준 데이터: 2026-12-17 마감봉.
> - 2026-12-19 갱신: 참고용 외부 게이트(`external_gates`, 9.5) 추가 — ETF 순유입 · 공포탐욕 지수,
>   V7 매매 신호에는 미반영. 헤더의 파일 크기·MD5도 이번 파일 기준으로 맞췄습니다.

---

## 0. 3분 요약

- 이 앱은 **예측 대시보드가 아니라 규칙 대시보드**입니다. 코인별로 하나의 규칙
  `종가 > 20일선 AND RSI14 > 50`(V7(E1))을 빗썸 KRW 일봉에 적용해 **보유(LONG) / 현금(CASH)** 만
  표시하고, 오늘 무엇이 바뀌었는지·얼마나 지났는지·어디를 넘으면 바뀌는지를 한 화면에 모읍니다.
- 화면의 세로 순서: ① 상단 요약 바(보유 n · 현금 m + 하락장 경보 한 줄) → ①-2 참고 카드
  `시장 참고 게이트`(미국 현물 ETF 순유입 · 공포·탐욕 지수, **V7 매매 신호 미반영**) → ② 종목 카드 10장
  (보유 → 돌파 임박 순) → ③ 최근 30일 판단 흐름 → ④ BTC·ETH 동시 유사 프랙탈(미니차트 +
  예상 날짜·원화 범위) → ⑤ 하락장 경보 표(10종목).
- 백엔드는 Flask 3개 GET 라우트(`/api/live`, `/api/load`, `/api/insights`)뿐이고 쓰기 API는
  없습니다. 외부는 빗썸 공개 일봉·시세, 바이낸스 일봉, 업비트 일봉/시세, Farside(ETF 순유입),
  Alternative.me(FNG)만 읽습니다.
- `external_gates`(9.5)는 전진검증 후보 2종(ETF 25·30일 누적 순유입, FNG>15)을 참고로만 보여 주는
  필드입니다. 1시간 디스크 캐시(`external_gates_cache.json`)와 CSV/내장 시드 fallback으로 응답이
  막히지 않고, V7 `LONG/CASH`·전환가 계산에는 쓰지 않습니다.
- 모든 판단 값은 **마지막 마감 일봉**으로 계산하고, 실시간(장중)은 **현재가와 오늘 거래량
  페이스 두 가지에만** 씁니다. 이 분리가 이 앱의 설계 핵심입니다.
- 상태 파일은 전부 JSON 캐시이고, `DATA_DIR` 아래에서 `.tmp` → `os.replace` 원자적 쓰기로
  갱신합니다. 캐시가 깨져도 화면은 마지막 스냅샷(`SNAP_ROWS`)으로 비지 않습니다.

---

## 1. 위치·실행 환경

### 1.1 파일 구성

| 파일 | 역할 |
|---|---|
| `app.py` | Flask 백엔드. 데이터 수집(빗썸·바이낸스·업비트) → 지표 계산 → JSON 캐시 → API 응답. HTML을 서빙하지 않는다(`/` 라우트 없음). |
| `index.html` | 단일 파일 프런트(HTML+CSS+JS, 빌드 없음, 외부 라이브러리 0). `window.initialData`를 받아 그리고, 이후 `api/live`·`api/insights`를 상대경로로 호출한다. |

### 1.2 실제 서비스 경로

- 앱 id: `981aae71-769f-4f85-8d3b-3c2483e4a497` (Pickle 미니앱)
- 소스: `mini-apps/crypto-v50/` — `app.py`, `index.html`, 그리고 런타임에 생기는 `*_cache.json`
- 호스트가 `index.html`을 서빙하고 같은 오리진에 Flask 라우트를 마운트합니다. 그래서 프런트의
  호출 경로가 **`/api/live`가 아니라 `api/live`(선행 슬래시 없음)** 입니다. 다른 경로에 올릴 때
  이 상대경로 규칙을 깨면 API가 404가 되고 화면은 스냅샷 폴백으로만 뜹니다.
- ⚠️ **이 디렉터리(`dashboard/`)는 백업·명세용 사본입니다. 여기서 고쳐도 서비스는 바뀌지
  않습니다.** 실제 운영 소스는 `mini-apps/crypto-v50/`이고, 변경은 그쪽에서 한 뒤 이 사본을
  같은 내용으로 맞춰 커밋합니다(두 파일이 동일해야 문서의 해시도 유효).

### 1.3 로컬 실행

```bash
pip install flask                 # 유일한 외부 의존성 (나머지는 표준 라이브러리)
DATA_DIR=./data flask --app app run --port 8787
# API 확인
curl -s localhost:8787/api/live | head -c 300
```

- `app.py`에는 `if __name__ == "__main__"` 블록이 없습니다. `flask --app app run` 또는
  `python -c "from app import app; app.run()"`으로 띄웁니다.
- `index.html`을 프런트 없이 열려면 정적 서버로 띄우면 됩니다(`python -m http.server`).
  이때 `api/*` 404 → JS가 내장 스냅샷으로 화면을 채웁니다(읽기 전용, 2026-12-16 값).
- 환경변수는 `DATA_DIR` 하나뿐입니다. 없으면 `app.py`가 있는 디렉터리를 씁니다.
  API 키·비밀값은 없습니다(전부 공개 엔드포인트).

### 1.4 외부 데이터 소스

| 상수 | URL | 용도 |
|---|---|---|
| `BITHUMB_DAYS_API` | `https://api.bithumb.com/v1/candles/days` | 빗썸 KRW 일봉(종목 10개·전 역사 통계) |
| — (인라인) | `https://api.bithumb.com/v1/ticker` | 10종목 현재가·등락률·당일 누적 거래량 |
| `BINANCE_KLINES` | `https://data-api.binance.vision/api/v3/klines?interval=1d` | USDT 일봉(레거시 v7_e1, streak/catchup, BTC·ETH 경보 캐시) |
| `UPBIT_CANDLES` | `https://api.upbit.com/v1/candles/days` | KRW/USDT 일별 환율(레거시 v7_e1 원화 환산) |
| `GITHUB_BASE` | `raw.githubusercontent.com/kimjunha93/eth-price-engine/main/market-data-v42` | V5.0·V6 그림자 JSON(레거시 필드) |
| `EG_FARSIDE_URL["btc"/"eth"]` | `https://farside.co.uk/btc/`, `https://farside.co.uk/eth/` | 미국 현물 BTC·ETH ETF 최근 일간 순유입 표(15거래일) — 참고 게이트(9.5) |
| `EG_FNG_URL` | `https://api.alternative.me/fng/?limit=5` | 공포·탐욕 지수 최신 5일 — 참고 게이트(9.5) |
| `EG_ETF_CSV` / `EG_FNG_CSV` | `/workspace/work_research/v7-external-filters/data/{etf/etf_flows_%s.csv, stable_fng/fng_daily.csv}` | 참고 게이트 이력 CSV(없으면 내장 시드). 둘 다 없어도 대시보드는 뜸 |

---

## 2. 데이터 파이프라인

```
빗썸 일봉(최근 400봉) ──► top10_one() ──► top10_v7_cache.json (KST 하루 1회)
   └ 신호·연속일·20일선 이격·RSI14·거래량 배수·하락장 경보(200일선)
빗썸 일봉(전 역사) ─────► bithumb_daily_bars() ──► bithumb_daily_cache.json
   └ 현금 구간 통계 / BTC·ETH·결합 프랙탈 / 200일 바닥 ──► insights_cache.json (TTL 1h)
빗썸 시세(ticker) ──────► /api/live 요청 때마다 ──► 현재가·등락률·당일 누적거래량
Farside ETF · Alt.me FNG ─► eg_build() ──► external_gates_cache.json (TTL 1h) ──► external_gates (참고용)
                                    │
                        /api/live ──┴──► index.html (state.top10, state.tickers, state.external_gates)
                        /api/insights ──► index.html (state.insights)
```

- **캐시가 1차 방어선**입니다. 마감된 일봉은 다시 바뀌지 않으므로 "KST 하루 1회"만 새로 읽고,
  실패하면 직전 값을 `stale: true`로 유지합니다.
- 응답 조립은 매 요청마다 하지만, 네트워크 호출은 위 캐시 규칙을 따릅니다.

---

## 3. 시간 기준 — 시계가 셋이다

| 시계 | 봉 경계 | 쓰는 곳 |
|---|---|---|
| **빗썸 KRW 일봉** | 매일 **00:00 KST** 마감, 당일 진행봉은 버림(`day >= today_kst` 제외) | 종목 카드 10장 전부, 정렬, 30일 흐름, 하락장 경보(10종목), 200일 바닥, 프랙탈·현금 통계 |
| **바이낸스 USDT 일봉** | **00:00 UTC = 09:00 KST** 마감 | v7_e1(레거시), streak/catchup 검증, BTC·ETH 경보 캐시(`attach_bear_alarm`, 레거시) |
| **업비트 KRW** | 일별 종가 | v7_e1의 원화 환산(레거시) |

> ⚠️ 재현 시 반드시 알아야 할 것: V7 규칙의 표준 시각은 바이낸스 00:00 UTC 마감 = 09:00 KST라,
> 레거시 경로(`v7_e1`, `summarize_v7`, `v7_streak_cache`)는 그대로 바이낸스 09:00 KST 봉을 씁니다.
> Top10 카드의 숫자는 **빗썸 KST 일봉(00:00 KST 마감)**에서 나오므로, Top10 문구는 `order_rule`·
> 카드 주석 모두 "00시 마감 종가"로 통일했습니다(2026-12-19 수정. 그 전에는 "09시 마감 종가"라고
> 잘못 적혀 있었습니다). 두 봉 모두 "마지막으로 마감된 일봉"이라는 규칙은 같고, 표시되는
> `close_date`(예: 오늘 12-18 → 카드 12-17)는 빗썸 기준입니다.

KST 계산은 서버 시간대와 무관하게 `datetime.now(timezone.utc) + 9h`로 고정합니다
(`_kst_now()`, `_kst_today()`). 장중 거래량 환산 비율 `_kst_day_fraction()`도 같은 식입니다.

---

## 4. 종목 구성 — 빗썸 KRW 메이저 Top 10

```python
TOP10_ASSETS = (
    ("BTC","비트코인"), ("ETH","이더리움"), ("XRP","리플"), ("SOL","솔라나"),
    ("DOGE","도지코인"), ("ADA","에이다"), ("AVAX","아발란체"), ("LINK","체인링크"),
    ("TRX","트론"), ("BCH","비트코인캐시"),
)
```

### 4.1 1군 / 2군 (tier)

같은 V7 규칙을 **상장 이후 5.5년** 돌린 종목별 연복리(CAGR) 실측으로 나눈 등급입니다.
**판단(보유/현금)이 아니라 종목의 등급**이라, 신호 칩과 다른 색(1군 골드 / 2군 슬레이트)으로
표시합니다.

| 등급 | 종목 | 5.5년 V7 연복리 | 화면 문구 |
|---|---|---|---|
| 1군 | `SOL` `ETH` `AVAX` `BTC` `XRP` `DOGE` | +30~63% (SOL +62.8 · ETH +52.1 · AVAX +39.1 · BTC +35.8 · XRP +34.0 · DOGE +30.6) | `1군` · tooltip `1군 · 5.5년 V7 연복리 +30~63%` |
| 2군 | `TRX` `ADA` `BCH` `LINK` | +13~23% (TRX +22.7) | `2군` · tooltip `2군 · 5.5년 V7 연복리 +13~23%` |

- `top10_tier(sym)`은 1군이면 1, 2군이면 2, 어디에도 없으면 `None`.
- 프런트는 서버의 `coins[].tier`를 우선하고, 없으면 `TIER_FALLBACK` 사본을 씁니다.
- 서버 응답 `tiers`, `tier_rule`, `tier_counts`가 같은 정보를 문자열로도 제공합니다.

### 4.2 캐시 스키마

`TOP10_SCHEMA = 5` — 4에 V7 전환가(`switch_krw` 등)가 추가된 버전. 스키마나 `day`(KST)가
캐시와 다르거나 10종목 중 `signal`이 비어 있으면 새로 수집합니다.

---

## 5. V7(E1) 신호 규칙

### 5.1 지표 정의 (엔진과 동일)

```python
SMA20  = 최근 20봉 종가 단순평균
RSI14  = Wilder RSI, 첫 14개 변화량의 단순평균으로 시드 → 이후 (k-1)/k 가중
         ag=al=0 이면 50, al=0 & ag>0 이면 100
신호   = "LONG" if (종가 > SMA20 and RSI14 > 50) else "CASH"
```

- `sma_series(vals, 20)`, `rsi_series(vals, 14)`가 그대로 구현입니다. 20봉·14봉이 모자란 앞
  구간은 `None`이라 `LONG` 조건이 성립하지 않고 `CASH`로 남습니다(집계 대기와는 다른 상태).
- 롱온리·현금관망. 숏·레버리지·선물 없음.

### 5.2 신호 → 행동

`v7_action(prev_signal, signal)` — 카드에는 직접 표시하지 않지만 API에 실립니다.

| 이전 | 오늘 | action |
|---|---|---|
| 없음 | LONG / CASH | `INIT_LONG` / `INIT_CASH` |
| CASH | LONG | `ENTER_LONG` |
| LONG | LONG | `HOLD_LONG` |
| LONG | CASH | `EXIT_TO_CASH` |
| CASH | CASH | `STAY_CASH` |

### 5.3 카드에 쓰는 값 (모두 마감 종가 기준)

`top10_one()`이 빗썸 일봉 **최근 400봉**으로 계산합니다.

| 필드 | 계산 |
|---|---|
| `close_krw` | `int(round(closes[-1]))` 마지막 마감봉 종가 |
| `close_date` / `as_of` | 그 봉의 일자(KST) |
| `sma20_krw` | `int(round(SMA20[-1]))` |
| `switch_krw` | `round(max(SMA20 경계, RSI14=50 경계), 4)` — **V7 전환가**(5.4) |
| `switch_sma_krw` / `switch_rsi_krw` | `round(sum(c[-19:])/19, 4)` / `round(c[-1] − 13·diff, 4)` — 두 경계값 |
| `switch_binding` | `"sma20"` \| `"rsi50"` — 둘 중 큰 쪽(실제로 LONG을 가르는 조건) |
| `gap_pct` | `round((close/SMA20 - 1)*100, 2)` — **20일선 대비** |
| `rsi14` | `round(RSI14[-1], 1)` |
| `streak_days` | 현재 신호가 연속된 봉 수(현재 봉 포함) |
| `since_date` | `days[len-streak]` — 그 연속이 시작된 날 |
| `streak_exact` | `streak < len(days) - 25` (400봉을 다 써도 안 잘렸는지) |
| `prev_signal` | `sig[-2]` |
| `long_share_pct` | 400봉 중 LONG 비율(%) |
| `recent_30d` | 최근 30봉 `[{date, signal}]` |
| `bars` | 사용한 봉 수(≈400) |

### 5.4 상승 전환가 / 현금 전환가

카드의 큰 한 줄 `상승 전환가`(CASH) / `현금 전환가`(LONG)는 **V7 전환가 `switch_krw`** 입니다
(`v7_switch_price(closes)`, `verified.py` `boundary`와 같은 식). 다음 일봉(00시 마감) 종가 P가
`종가 > SMA20`과 `RSI14 > 50`을 **동시에** 넘어야 LONG이므로, P가 넘어야 할 경계는 두 경계 중 큰 값입니다.

- SMA20 경계: `(sum(c[-19:]) + P)/20 < P` ⟺ `P > sum(c[-19:])/19` (c[-19:]는 오늘 종가 포함 19개)
- RSI14=50 경계: Wilder `diff = 평균상승 − 평균하락`이면 다음 `diff' = (13·diff + (P − c[-1]))/14`,
  `RSI14 > 50` ⟺ `diff' > 0` ⟺ `P > c[-1] − 13·diff`
- 전환가 `switch_krw = max(SMA20 경계, RSI14=50 경계)` — **이 값 초과면 보유, 이하면 현금**.
  현재 LONG인 종목도 같은 경계 이하로 내려오면 CASH로 바뀝니다(진입·청산이 같은 경계 하나).
  그래서 이미 LONG인데 상승 중인 20일선(`c[-20]`이 빠지며 올라가는 경우) 때문에 경계가 현재가보다
  높을 수도 있습니다. 반대로 `min`을 쓰면 틀립니다(1102개 LONG 상태 중 91개에서 다음 날 신호가 어긋남).
- 경계는 `closes`(빗썸 KRW 일봉 400봉)로 계산합니다. `verified.py`는 BTC·ETH 2200봉·기타 399봉이라
  Wilder RSI 초기 시드가 미세하게 다를 수 있지만, 화면의 RSI14·신호와 같은 봉을 쓰기 위해 여기서는 400봉.
- 화면 표시는 `switchWon()`으로 표시 단위(100원 이상 1원, 그 아래 0.01원)까지 **내림** —
  표시된 숫자 `초과`면 보유·`이하`면 현금이 실제 V7 판정과 같은 호가에서 정확히 맞는다
  (1000.4 → ₩1,000, 63.299 → ₩63.29). 툴팁에 두 경계값을 함께 보여줍니다.
- `trigger_basis`는 `summarize_v7`(레거시 경로)에서 `sma20_usdt` 또는 갭 역산
  `derived_from_gap`으로 표기합니다. Top10 카드는 `switch_krw`를 씁니다.

### 5.5 정렬 — "보유 → 돌파 임박 순"

`top10_ranked()`의 정렬 키(작을수록 위). 지표도 정렬도 **같은 마감 종가**를 써서 화면 숫자와
순서가 어긋나지 않게 했습니다.

| 순위 | 조건 | key |
|---|---|---|
| 0 | `signal == "LONG"` | `(0, 0, -gap, idx)` → 20일선 위 이격이 큰 순 |
| 1 | `CASH`인데 종가 기준 `gap >= 0 and rsi >= 50` (지표상 이미 조건 충족, 집계만 CASH) | `(1, 0, -gap, idx)` |
| 2 | 그 외 `CASH` | `(2, dist, 0, idx)` → 남은 거리 짧은 순 |
| 3 | `CASH`인데 gap/rsi 없음 | `(3, 0, 0, idx)` |
| 4 | `signal is None` (집계 대기) | `(4, 0, 0, idx)` |

```python
dist = max(0, -gap) + max(0, 50 - rsi) * 0.05      # RSI_TO_PCT = 0.05
# 예: gap -1.70, rsi 43.0 → 1.70 + 7*0.05 = 2.05  (20일선까지 1.70% + RSI 7p≈0.35%)
```

`dist`는 응답의 `breakout_distance`(소수 3자리)로 실립니다.

---

## 6. 거래량 배수 — 3칸 구조

카드 하단의 `어제 | 오늘 | 기준` 3칸은 **모두 "20일 평균 대비 배수"** 로 눈금을 맞췄습니다.

### 6.1 어제 = 마지막 마감봉 배수 `volume_ratio`

```python
window = vols[-(k+1):-1]        # 그날 봉은 평균에서 제외, k=20
avg    = sum(window)/20
ratio  = vols[-1] / avg         # len(vols) >= 21, None 없음, avg > 0 필요
```

### 6.2 오늘 = 장중 누적거래량의 하루 환산 페이스 `volume_live_pace`

```python
raw  = acc_volume / vol_avg20            # 당일(KST) 누적 거래량 ÷ 20일 평균(원값)
frac = max(_kst_day_fraction(), 1/12)    # 0~2시는 표본이 얇아 2시간 경과로 고정
pace = raw / frac
```

- `VOL_PACE_MIN_FRAC = 1/12` — 자정 직후 페이스가 수십 배로 폭주하는 것을 막는 하한.
- `acc_volume`은 빗썸 ticker의 `acc_trade_volume`(당일 KST 누적). 현재가가 없어도 거래량만
  있으면 계산합니다.
- `volume_live_raw`(환산 전)도 응답에 함께 실립니다.

### 6.3 기준 = 1.2배↑ 강조

`VOL_RATIO_HOT = 1.2`. 두 칸 중 **해당 값이 1.2 이상이면** 그 칸만 에메랄드 배경 + 🔥 로
강조합니다(서버 `top10.volume_hot` 값이 있으면 그걸 사용).

근거(코드 주석의 실측): Top 10 **907건** V7 진입일 중 1.2배↑ **342건 승률 33.6%·건당 +6.26%**
vs 1.2배 미만 **565건 22.8%·+1.07%**. 즉 "거래량이 실린 돌파"만 성과가 갈렸습니다.

### 6.4 화면 매핑

| 칸 | 라벨 | 서버 필드 | 비었을 때 |
|---|---|---|---|
| 1 | `어제` | `volume_ratio` | `—` |
| 2 | `오늘` | `volume_live_pace` | `—` |
| 3 | `기준` | `volume_hot` (기본 1.2) → `1.2배↑` | 항상 표시 |

두 값이 모두 없으면 3칸 줄 자체를 그리지 않습니다. tooltip은
`20일 평균 대비 배수 — 어제 x.xx배 · 오늘 x.xx배(경과 시간만큼 하루치 환산) · 기준 1.2배↑`.

---

## 7. 경보 두 종류 (성격이 다르다)

### 7.1 하락장 경보 — 10종목 전부, "화재경보기"

`bear_alarm_from_rows()` — 종목 카드와 **같은 빗썸 400봉**으로 계산합니다(별도 수집 없음).

```python
SMA20/50/200, RSI14 (마지막 마감봉)
dead_cross = SMA50 < SMA200
below      = close < SMA200
level = "ACTIVE" if (dead_cross and close < SMA20 and RSI14 < 50)   # 하락장 진입
        "WATCH"  elif below                                          # 200일선 아래
        "OFF"    else                                                # 평상시
```

- 300봉(BTC·ETH 캐시 경로)과 400봉(Top10) 모두 `BEAR_MIN_BARS = 210` 이상이어야 계산합니다.
- 응답 필드: `as_of, close, sma20, sma50, sma200, rsi14, dist_sma200_pct, dead_cross,
  below_sma200, bear_alarm_level, sh1_active, bars, source`.
  `sh1_active` = `below and close < sma50 and close < sma20 and rsi < 45` (보조 플래그, 화면 미사용).
- 실패 시 `{as_of, close, bear_alarm_level: None, source: "unavailable", error}`.

화면 규칙:
- 요약 바 한 줄: 10종목 중 **가장 높은 단계**(ACTIVE > WATCH > OFF)를 대표로. `경보 켜짐 n자산` /
  `주의 n자산` / `꺼짐`. ACTIVE면 점이 2.4초 주기로 깜빡입니다.
- 표(하락장 경보 카드): `종목 | 200일선 대비 | 데드크로스 | RSI14 | 상태` 5열.
  정렬은 **단계 높은 순 → 200일선에서 더 멀어진 순**(`dist_sma200_pct` 오름차순).
  칩 문구: ACTIVE `경보`(로즈 채움), WATCH `주의`(앰버), OFF `꺼짐`(회색), 없음 `확인 중`.
- 데드크로스가 `true`면 `발생`, RSI < 50이면 로즈색.
- 카드 우상단 `M.DD 종가` = 10종목 `bear_alarm.as_of` 중 가장 최근.

### 7.2 200일 장기 바닥 경보 — BTC·ETH 전용, "매수 참고"

`insights.coins[BTC|ETH].long_bottom`. 빗썸 **전 역사** 일봉으로 계산합니다.

| 코인 | 조건(마지막 마감 종가) | 종류 |
|---|---|---|
| BTC | `(close / SMA200 - 1)*100 <= -35.0` (`BTC_LONG_BOTTOM_PCT`) | `kind: "ma200"` |
| ETH | `close <= MA200 - 2.0 × σ200` (`ETH_BB200_MULT`), σ200은 최근 200개 표본표준편차(÷199) | `kind: "bb200"` |

- 통계: 경보일 종가 진입 가정, **30일 쿨다운**(같은 바닥 구간 중복 제거)으로 추린 뒤
  **60일 뒤 종가** 수익률(`LONG_BOTTOM_FWD=60`, `LONG_BOTTOM_COOLDOWN=30`).
  아직 60일이 안 지난 최근 경보는 건수에서 제외.
  반환: `events, wins, win_rate_pct, avg_ret_pct, last_event, event_days[]`.
- 표시(카드 안, 현금 배지 아래 한 줄):
  - BTC 켜짐(2026-12-17 실측): `🟢 200일 장기 바닥권 · 200일선 대비 -35.7% (진입 -35%↓ · 과거 9건 60일 승률 89%)`
  - BTC 꺼짐: `200일선 대비 -12.3% (기준 -35%↓)`
  - ETH 켜짐: `🟢 200일 볼밴 하단 이탈 · 2,005,000 ≤ 하단 1,892,494 (과거 N건 60일 승률 X%)`
  - ETH 꺼짐(2026-12-17 실측): `200일 볼밴 하단 대비 +5.9%`
  - 켜짐은 에메랄드 배경 + 왼쪽 3px 인셋 라인. 표본이 없으면 `과거 표본 없음`.

---

## 8. 참고 통계 — 빗썸 일봉 전 역사 (`/api/insights`)

### 8.1 빗썸 일봉 수집 `bithumb_daily_bars()`

- `v1/candles/days?market=KRW-{coin}&count=200[&to=...]`를 `to` 페이지네이션으로 내려가며
  **빗썸이 주는 가장 오래된 봉까지** 백필. `len(raw) < 200`이면 마지막 페이지 → `history_complete=True`.
- 첫 백필은 요청 1건의 10초 제한 때문에 한 호출에 다 못 받을 수 있습니다. 그때는
  `history_complete=False`와 `oldest_utc`를 저장하고 **다음 호출이 그 지점부터 이어서** 받습니다.
- 완료 후에는 **하루 1회 첫 페이지만**(최신 200봉) 읽고, 그 페이지가 이미 아는 날과 겹치면 즉시 중단(증분).
- 예산: 기본 7초(`budget_sec`), 거래량이 없는 옛 캐시를 한 번 채울 때만 15초
  (`VOLUME_BACKFILL_SEC`), 최대 48페이지, 페이지 간 0.2초 대기.
- 저장 상한 `BITHUMB_BARS = 6000`. 통계 최소 `BITHUMB_MIN_BARS = 400`.
- 행 형식: `[일자(KST), 시가, 종가, 고가, 저가, 거래량]` — **종가는 index 2**.
- 실측(2026-12-17 캐시): BTC 3,799봉(2016-07-24~), ETH 3,599봉(2017-02-09~).

### 8.2 현금 구간 통계 `v7_cash_bucket_stats()`

- 매매 정의: 신호가 켜진 날 **종가 진입**, 꺼진 날 **종가 청산**, 수익률에서 **왕복 0.08%**
  (`V7_FEE_PCT`) 차감. 미청산 매매는 제외.
- 버킷 = **직전 현금 관망 길이**: `1-9` `10-19` `20-29` `30+`일(`CASH_BUCKETS`).
- 버킷별 `trades, win_rate_pct, avg_ret_pct, avg_win_pct` + 현재 `signal, cash_run_days,
  prev_cash_days, since_date, closed_trades, bucket`.
- 현재 화면에는 이 통계를 그리는 블록이 **없습니다**(API 전용). 2026-12-17 커밋(`493d684`)에서
  BTC·ETH 카드의 "현금 구간 실측 박스"가 제거되었습니다.

### 8.3 단일 코인 유사 프랙탈 `similar_fractals()` — API 전용

- 최근 60봉 종가 **z-곡선**과 과거 60봉 z-곡선의 피어슨 상관 `r` 상위 3구간.
- 후보: 미래 30봉이 마감된 구간, 끝이 90봉 전 이전(현재 구간 비겹침), 고른 구간끼리 시작
  60봉 이상 간격(`FRACTAL_GAP`).
- 각 구간 `dd_pct, fwd7/14/30/60_pct` + `series`(1위 구간의 정규화 차트).
- **화면에는 결합 프랙탈만 표시**하고 이 블록은 그리지 않습니다.

### 8.4 BTC·ETH 동시 결합 프랙탈 `joint_fractals()`

BTC·ETH를 **같은 날짜에 겹쳐** 놓고, 두 코인 모두와 닮은 60일 구간을 찾습니다.

**후보 범위**
- 두 코인의 공통 날짜만 사용, `n = 공통 봉 수`, `w = FRACTAL_WINDOW = 60`, `fwd = JOINT_FWD = 60`.
- 후보 시작 `i`는 `2021-01-01` 이후 시작(`FRACTAL_FROM`) ~ `n - w - FRACTAL_SKIP(90) + 1` 미만,
  그리고 `end + fwd <= n - 1`을 만족하는 곳까지만.
- 지표 워밍업(SMA20·RSI14)은 2021년 이전 전 역사 봉으로 하고, **현재 60일 구간 판정**은 전 역사 사용.
- 실측: 공통 3,599봉, 후보 2,028개.

**4지표 유사도 (각 0~1)** — `_joint_coin_window()`

| 지표 | 가중 | 계산 |
|---|---|---|
| 가격 모양 `price_sim` | 0.45 | 60일 종가 z-곡선 상관 `r` → `(r+1)/2` |
| 낙폭 깊이 `dd_sim` | 0.25 | `0.65·exp(-|Δdd|/15) + 0.35·exp(-|Δdev|/12)` (dd=60일 고점 대비 낙폭%, dev=20일선 이격%) |
| RSI 흐름 `rsi_sim` | 0.20 | 쌍 30개 이상: `0.5·((corr+1)/2) + 0.5·exp(-|Δrsi|/15)`, 부족하면 끝값 근접도만 |
| 거래량 변화 `vol_sim` | 0.10 | 쌍 30개 이상: `0.7·((corr+1)/2) + 0.3·exp(-|Δvr|/0.8)`, 부족하면 0.5 |

`JOINT_DD_SCALE=15`, `JOINT_DEV_SCALE=12`, `JOINT_RSI_SCALE=15`, `JOINT_VOL_SCALE=0.8`.
거래량 시계열은 `v / 직전 20봉 평균`(`_vol_ratio_series`)이고, 거래량이 없는 코인은 그 항을 뺍니다.

**결합** — `_joint_combine()`
- 지표별로 BTC·ETH 유사도를 평균(계산 불가한 코인은 제외).
- `base = Σ (그 지표를 계산할 수 있는 가중치 합)` — 거래량이 없으면 0.90으로 재정규화.
- `score = 100 · Σ(w·sim) / base` (0~100), `parts = 100·w·sim/base`(기여 점수),
  `parts_max = 100·w/base`(그 지표의 만점).

**TOP 3 선정**
- `score` 내림차순 정렬 후, 이미 고른 구간과 **시작이 60봉 이상 떨어진**(`FRACTAL_GAP`) 것만
  차례로 3개. 한 코인만 닮은 구간은 두 코인 평균에서 밀려납니다.

**미니차트용 시계열 `series`** — `fractal_chart_series()`, 1위 구간 기준
- `cur_60`: 최근 60일 종가를 **현재 값=100**으로 정규화.
- `p1_60`: 1위 구간 60일을 **그 구간 마지막 종가=100**으로.
- `p1_fwd_60`: 1위 구간 이후 60일을 **같은 기준=100**으로(그때 실제로 벌어진 일).
- `cur_ret_pct`, `p1_fwd_ret_pct`, 각 구간 from/to 날짜.

### 8.5 예상 날짜·원화 범위 `fractal_projection()`

확정 예측이 아니라 **"과거 TOP 3가 실제로 지나간 길을 지금 가격에 대입한 참고 범위"** 입니다.

1. 후보 k의 경로: `path_k[d] = close[i+w-1+d] / close[i+w-1] × 100` (`d=1..60`).
2. 가중치: `w_k = score_k / Σscore` (TOP 3).
3. `series[d] = { d, w_mean = Σ w_k·path_k[d], band_min = min, band_max = max }` (60행).
4. `horizon_60d`: `w_mean_pct = Σw·path[60] - 100`, `min/max_pct`, `w_mean_krw = round(현재가 × w_mean / 100)`,
   날짜 = `as_of + 60일` (`MM.DD`, ISO 병기).
5. `trough_30d`: 후보별 **1~30일 중 최저값**과 도달일(동률이면 가장 이른 날),
   `day_min/day_max/avg_day(가중)`, `date_min/date_max`, `w_mean_pct`, `min/max_pct`, 원화 3종.
6. `peak_60d`: 같은 방식으로 **1~60일 중 최고값**.
7. 원화 기준가 `cur_price_krw` = **빗썸 마지막 마감 종가**(환율 아님).

### 8.6 캐시·TTL·스키마

- `INSIGHTS_SCHEMA = 7` (7 = 6 + 200일 장기 바닥). `computed_day`가 최신 빗썸 마감일과 같고,
  `computed_at` 경과가 `INSIGHTS_TTL_SEC = 3600`초 미만이면 `meta.cache = "fresh"`로 캐시 재사용.
- 재계산 조건이 안 되면 `meta.cache = "recomputed"`. BTC·ETH 중 하나라도 `unavailable`이거나
  joint 오류면 **캐시를 덮어쓰지 않습니다**(좋은 값을 나쁜 값으로 대체하지 않음).
- `INSIGHTS_SCHEMA`를 올리면 다음 요청에서 통계를 다시 계산합니다(캐시 무효화 스위치).

---

## 9. API 레퍼런스

공통: `GET`만, 인증 없음, 응답은 `application/json`. 실패해도 200 + 부분 데이터 + `error`/`source:
"unavailable"` 형태로 내려 화면이 깨지지 않게 합니다.

### 9.1 `GET /api/live` — 화면이 실제로 쓰는 것

요청마다 빗썸 ticker를 읽고(실패하면 이전 값 유지), 캐시된 Top10에 실시간 값만 얹습니다.
(아래는 **형태 예시** — 일부 값은 자리표시입니다.)

```jsonc
{
  "source": "github" | "local_cache" | "unavailable",
  "tickers": { "BTC": { "price": 62361000, "change_rate": -1.24, "acc_volume": 1234.5678 }, ... },
  "top10": { ... 9.1.1 ... },
  "coins": { ... 레거시(V5.0) ... },
  "shadow": { ... 레거시(V6-USDT) ... },
  "v7_e1": { ... 레거시(바이낸스 USDT) ... },
  "eth_funding_90d": { ... 레거시 ... },
  "external_gates": { ... 9.5 참고용 외부 게이트 ... }
}
```

#### 9.1.1 `top10` 페이로드

| 필드 | 형 | 설명 |
|---|---|---|
| `assets` | `[[sym,label], ...]` | **정렬된** 10종목. 화면 렌더 순서의 기준 |
| `coins[sym].symbol/label` | str | |
| `.signal` | `"LONG"\|"CASH"\|null` | null이면 카드가 `집계 대기` |
| `.close_krw` | int | 마감 종가(원) |
| `.close_date` / `.as_of` | `YYYY-MM-DD` | 마감봉 일자(KST) |
| `.sma20_krw` | int | 20일선(원) — '20일선 대비' %의 기준 |
| `.switch_krw` | float | **V7 전환가**(원) — 다음 일봉 종가가 이 값 초과면 보유, 이하면 현금 (5.4) |
| `.switch_sma_krw` / `.switch_rsi_krw` | float | 20일선 경계 / RSI14=50 경계 |
| `.switch_binding` | `"sma20"`\|"`rsi50`" | 더 높은(실제로 걸리는) 경계 |
| `.gap_pct` | float(2) | 20일선 대비 % |
| `.rsi14` | float(1) | |
| `.streak_days` / `.since_date` | int / date | 연속 일수·시작일 |
| `.streak_exact` | bool | 400봉 안에서 잘리지 않았는지 |
| `.prev_signal` / `.action` | str | 5.2 표 |
| `.bars` | int | 사용 봉 수 |
| `.long_share_pct` | float(1) | 400봉 중 LONG 비율 |
| `.recent_30d` | `[{date,signal}]` | 30일 흐름 |
| `.vol_last` / `.vol_avg20` / `.volume_ratio` / `.close_volume_ratio` | float | 6.1 |
| `.volume_live_raw` / `.volume_live_pace` | float\|null | 6.2 (ticker 없으면 null) |
| `.live_price` | int\|null | 현재가 |
| `.rank` | int | 1~10 |
| `.breakout_distance` | float(3) | 5.5 `dist` |
| `.tier` / `.tier_label` | 1\|2 / `1군`·`2군` | 4.1 |
| `.bear_alarm` | obj | 7.1 |
| `.stale` / `.error` | bool / str | 수집 실패 시 지난 값 유지 표시 |

`summary`: `total, long, cash, long_symbols[], cash_symbols[], order[], first, as_of`.
메타 문자열: `rule`, `order_rule`, `live_rule`, `switch_rule`, `tiers`, `tier_rule`, `volume_rule`,
`volume_hot`, `tier_counts{1,2}`, `live`(bool), `meta{cache,day}`.

주의: 서버는 `closes_60`(실시간 RSI 워밍업용)을 응답에서 **삭제**합니다.

### 9.2 `GET /api/load` — 초기 로드용(레거시 포함)

`source, coins, backtest, shadow, v7_e1, eth_funding_90d, top10, external_gates`를 모두 담아 돌려줍니다.
`top10`은 ticker 없이 조립되므로 `live_price`/`volume_live_pace`가 null입니다.
현재 프런트는 이 응답을 직접 호출하지 않고(호스트가 `window.initialData`로 주입), `top10`만 씁니다.

### 9.3 `GET /api/insights`

```jsonc
{
  "ok": true, "as_of": "2026-12-17", "first_day": "2016-07-24", "bars": 3799,
  "coins": {
    "BTC": {
      "coin":"BTC","bars":3799,"from":"2016-07-24","to":"2026-12-17",
      "signal":"CASH","cash_run_days":72,"prev_cash_days":null,"since_date":"2026-10-07",   // 2026-12-17 실측
      "closed_trades":159,
      "stats": { "1-9":{...}, "10-19":{...}, "20-29":{...},
                 "30+":{"label":"30일 이상","trades":20,"win_rate_pct":20.0,
                         "avg_ret_pct":0.52,"avg_win_pct":12.4} },
      "bucket": "30+",
      "fractal": { "history":{...}, "window":{...}, "candidates":3650, "top":[...], "series":{...} },   // 단일 코인용, 화면 미표시
      "long_bottom": { "kind":"ma200","threshold_pct":-35,"close":...,"ma200":...,
                       "dev_ma200_pct":-35.71,"triggered":true,
                       "stats":{"horizon_days":60,"cooldown_days":30,"events":N,"wins":N,
                                "win_rate_pct":...,"avg_ret_pct":...,"last_event":"...","event_days":[...]} }
    },
    "ETH": { ... "long_bottom": {"kind":"bb200","bb200_lower":...,"dev_bb200_pct":..., ...} }
  },
  "joint": {
    "history": {"from":"2021-01-01","to":"2026-12-17","bars":2177,"gap":60,
                "search_from":"2021-01-01","total_bars":3599},
    "window": {"start":"2026-10-19","end":"2026-12-17","bars":3599,
               "btc_dd_pct":-44.6,"eth_dd_pct":-39.6,"btc_rsi":34.8,"eth_rsi":43.0,
               "btc_vol":0.85,"eth_vol":0.94},
    "weights": {"price":0.45,"dd":0.25,"rsi":0.2,"vol":0.1},
    "volume": {"BTC":true,"ETH":true},
    "candidates": 2028,
    "top": [ { "score": 83.7, "parts":{"price":43.8,"dd":17.1,"rsi":15.3,"vol":7.4},
               "parts_max":{"price":45.0,"dd":25.0,"rsi":20.0,"vol":10.0},
               "sim":{...}, "avg_r":0.949, "r_btc":0.958,"r_eth":0.94,
               "start":"2021-12-06","end":"2022-02-03",
               "btc_dd_pct":-29.2,"eth_dd_pct":-40.7,"btc_dev_pct":-4.9,"eth_dev_pct":-4.4,
               "btc_rsi":38.4,"eth_rsi":41.6,"btc_vol":1.18,"eth_vol":1.01,
               "btc":{"fwd7_pct":19.5,"fwd14_pct":13.5,"fwd30_pct":7.5,"fwd60_pct":24.9},
               "eth":{"fwd7_pct":19.5,"fwd14_pct":12.6,"fwd30_pct":1.4,"fwd60_pct":31.1} }, ...3개 ],
    "series": { "BTC": {"cur_60":[...60],"p1_60":[...60],"p1_fwd_60":[...60],
                        "cur_ret_pct":...,"p1_fwd_ret_pct":...,
                        "cur_from":"...","cur_to":"...","p1_from":"...","p1_to":"...","p1_fwd_to":"...",
                        "window_days":60,"fwd_days":60}, "ETH": {...} },
    "projection": { "BTC": { "as_of":"2026-12-17","cur_price_krw":62361000,"horizon_days":60,
                             "weights":[{"rank":1,"score":83.7,"weight":0.3386},
                                        {"rank":2,"score":82.8,"weight":0.335},
                                        {"rank":3,"score":80.7,"weight":0.3265}],
                             "series":[{"d":1,"w_mean":...,"band_min":...,"band_max":...} ×60],
                             "trough_30d":{...}, "horizon_60d":{...}, "peak_60d":{...} }, "ETH":{...} }
  },
  "meta": {"source":"bithumb_daily","bars_target":6000,"fetch":{...},"cache":"fresh|recomputed"},
  "schema": 7,
  "rule": "Close > SMA20 and RSI14 > 50 · 빗썸 일봉 · 수수료 왕복 0.08%"
}
```

`trough_30d`/`peak_60d` 필드: `days, day_min, day_max, avg_day, date_min, date_max, date_from,
date_to, w_mean_pct, min_pct, max_pct, w_mean_krw, min_krw, max_krw, candidates[{rank,day,pct,price_krw}]`.
`horizon_60d`: `days, date, date_iso, w_mean_pct, min_pct, max_pct, w_mean_krw, min_krw, max_krw,
candidates[{rank,pct,price_krw}]`.

### 9.4 레거시 필드 (응답에 남아 있고 화면은 그리지 않음)

| 키 | 내용 |
|---|---|
| `coins[BTC\|ETH]` | V5.0 목표가: `snapshot_price, close, target, direction, atr, rsi, support, status, invalidation, candidates[], mvrv_status, mvrv_value` + `bear_alarm`(바이낸스 300봉) |
| `backtest` | `{BTC:{val_dir_acc,val_hit,val_err,ret_hit}, ETH:{...}}` (0~100 %) |
| `shadow` | V6-USDT: `daily_utc, obs_count, obs_min, eligible_for_review, coins{sym:{target,direction,support,status,fx,cluster_names}}` |
| `v7_e1` | 바이낸스 USDT V7: `as_of, status, rule, coins{sym:{day, close_usdt, close_usd, close_krw, fx, sma20_usdt, gap_pct, rsi14, f2, f4, signal, action, prev_day, prev_signal, cash_streak, streak_days, since_date, streak_exact, trigger_basis, trigger_price_usd, trigger_price_krw}}, recent, long_share, data_source, catchup` |
| `eth_funding_90d` | `status, symbol, interval_hours(8), avg_bp, avg_bp_day, p80, p90, mean, stdev, z, overheated, signal, sample_days, as_of, source, errors[]` |

이 필드들은 `market-data-v42`(GitHub Actions) JSON이 있어야 채워지고, 없으면 `null`입니다.
**Top10 카드·경보·프랙탈은 이 필드에 전혀 의존하지 않습니다.** 확장 시 손대지 않아도 됩니다.

### 9.5 `external_gates` — 참고용 외부 게이트 (`/api/load`·`/api/live` 공통, 2026-12-19 추가)

`note` = `"※ 참고용 (전진검증 후보 — V7 매매 신호에는 미반영)"`. V7 `LONG/CASH`·전환가 계산에는
**전혀 쓰지 않고** 화면 상단 `시장 참고 게이트` 카드에만 그립니다(연구: `work_research/v7-external-filters/`).

```jsonc
{
  "note": "※ 참고용 (전진검증 후보 — V7 매매 신호에는 미반영)",
  "etf": {
    "ok": true, "live": true, "source": "farside_live+workspace_csv", "latest_date": "2026-12-18",
    "eth": { "latest_date": "2026-12-18", "latest_flow_musd": 43.0, "to": "2026-12-18",
             "flow_25d_musd": -929.1, "from_25d": "2026-11-13", "status_25d": "유출(-)",
             "flow_30d_musd": -1423.6, "from_30d": "2026-11-06", "status_30d": "유출(-)" },
    "btc": { ... 같은 키 ... },
    "combined": { ... 같은 키, BTC+ETH 합산 ... }   // 2024-07-23 이후 두 시리즈가 모두 있는 날짜만
  },
  "fng": { "ok": true, "live": true, "source": "alternative.me", "value": 12,
           "classification": "Extreme Fear", "classification_kr": "극단 공포",
           "date": "2026-12-19", "threshold": 15, "pass": false, "status": "극단공포(≤15)" }
}
```

- **ETF (`eg_parse_farside`)** — Farside `https://farside.co.uk/{btc,eth}/` 최근 표(15거래일, 맨 끝 `Total` 열 =
  그날 순유입 US$M)를 읽어, 작업 폴더 CSV `etf_flows_{btc,eth}.csv`(없으면 내장 시드 `EG_ETF_SEED`
  45개) 위에 날짜별로 덮어씁니다. **25일·30일 누적 = 마지막 25·30개 일간 관측치의 단순합**
  (Farside는 주말·휴장일 행이 없어 관측치 수 = 거래일 수. 연구 `ETFFlow.trail_asof_bar(n_obs)`와 같은 정의).
  단위는 백만 달러($M). `status_*`는 합 > 0 → `유입(+)`, ≤ 0 → `유출(-)`. `combined`는 두 시리즈가 모두
  있는 날짜(2024-07-23~)만 더한 값입니다.
- **FNG (`_eg_fng_live`)** — `limit=5` 응답의 최신 행 날짜를 UTC 기준 `YYYY-MM-DD`로 씁니다. `pass` = `value > 15`,
  `status` = `통과(>15)` / `극단공포(≤15)` (연구 후보 `FNG>15_entry`: FNG ≤ 15 극단 공포에서만 신규 진입 차단).
- 값은 **최신 확정치 그대로**(lag 없음, 화면 참고용). 시그널 백테스트의 lag 규칙은 이 필드에 적용하지 않았습니다.
- **캐시·fallback (`external_gates_payload`)** — `external_gates_cache.json` `{ts, data}`를 `ts`로부터
  `EG_TTL_SEC`(3600초) 동안 재사용합니다. 만료 시 Farside BTC·ETH·FNG를 `ThreadPoolExecutor(3)`로
  병렬 조회(각 4초 타임아웃)하고, 실패하면 작업 폴더 CSV → 내장 시드(`EG_ETF_SEED`, `EG_FNG_SEED`) 순으로
  떨어집니다. 한쪽만 실패하면 이전 캐시의 그 쪽 값을 `stale:true`로 유지하고, 실패해도 `ts`는 갱신해
  1시간에 한 번만 재시도합니다. `eg_build`·`external_gates_payload`는 예외를 밖으로 내지 않으므로
  이 필드 때문에 `/api/load`·`/api/live`가 실패하는 일은 없습니다.
- `source` 값: ETF `farside_live+workspace_csv` | `farside_live+embedded_seed` | `workspace_csv` | `embedded_seed`,
  FNG `alternative.me` | `csv_fallback` | `embedded_seed`.

---

## 10. 캐시 파일 사양

`DATA_DIR`(기본: `app.py` 옆) 아래. 쓰기는 모두 `.tmp` 파일 → `os.replace` 원자적 교체.

| 파일 | 구조 | 갱신 규칙 |
|---|---|---|
| `top10_v7_cache.json` | `{schema:5, day:"YYYY-MM-DD"(KST), coins{...}}` | KST 하루 1회. 스키마/일자 불일치 또는 신호 비면 재수집. 일부 실패 시 성공분+`stale` 병합 |
| `bithumb_daily_cache.json` | `{written_day(KST), coins{BTC:{bars[[d,o,c,h,l,v]], fetched_day, history_complete, oldest_utc}}}` | 백필 1회 → 이후 일 1회 증분. 예산 초과 시 이어받기 |
| `insights_cache.json` | `{schema:7, computed_day, coins{...}, joint{...}, computed_at}` | 마감일 변경 또는 TTL 3600초 초과 시 재계산, 성공 시에만 덮어씀 |
| `bear_alarm_cache.json` | `{written_day(UTC), coins{BTC,ETH}}` | UTC 하루 1회(바이낸스 300봉). 실패 시 지난 값 + `stale:true` |
| `v7_streak_cache.json` | `{as_of, coins{BTC,ETH}, checked_utc}` | `as_of`(공개 기록 마지막 봉)가 같으면 재사용. 바이낸스 재계산으로 연속일 검증 |
| `v7_catchup_cache.json` | `{written_day, checked_latest, block, streaks, fx, meta}` | UTC 하루 1회. 공개 기록을 새 마감봉까지 연장하되, 발행분 전부 재현이 맞을 때만 |
| `external_gates_cache.json` | `{ts(epoch), data:{note, etf{...}, fng{...}}}` | 참고 게이트. `ts`부터 TTL 3600초 재사용, 만료 시 재조회(실패해도 `ts` 갱신 → 1시간에 한 번만 시도). 성공 시에만 `data` 교체 |

- 캐시가 없거나 손상되면 `_read_json`이 `{}`를 돌려주고 다음 호출이 새로 계산합니다(예외 없음).
- **캐시에 거래량이 없는 옛 버전**은 `VOLUME_BACKFILL_SEC`(15초) 예산으로 한 번 채웁니다.

---

## 11. 프런트엔드 UI/UX 명세

### 11.1 기본 골격

```css
body { font-family: "Pretendard", -apple-system, BlinkMacSystemFont, "Apple SD Gothic Neo", sans-serif;
       padding: calc(16px + env(safe-area-inset-top)) 16px calc(28px + env(safe-area-inset-bottom)); }
.wrap { max-width: 780px; margin: 0 auto; display: flex; flex-direction: column; gap: 12px; }
.mono { font-family: "JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, monospace;
        font-variant-numeric: tabular-nums; letter-spacing: -0.02em; }
```

- 기준 폭 **390px**(아이폰 세로). 16px 좌우 여백 + safe-area, 카드 간 12px.
- 반응형 두 지점: `≥620px` 프랙탈 3장 그리드·차트 2열, `≥720px` 종목 카드 2열·`.crisis` 2열.
- 테마는 `prefers-color-scheme`만 사용(토글 없음). `<meta name="theme-color">`도 라이트/다크 2개.

### 11.2 색 토큰 (라이트 / 다크)

| 토큰 | 라이트 | 다크 |
|---|---|---|
| `--bg` | `#f4f4f1` | `#080a0d` |
| `--surface` / `--surface-2` | `#ffffff` / `#fafaf7` | `#101419` / `#141a20` |
| `--ink` / `--ink-2` / `--ink-3` | `#0d1116` / `#5a626d` / `#8a919b` | `#eef1f5` / `#98a1ac` / `#828b97` |
| `--hair` / `--hair-2` | `#e5e5de` / `#eef0ea` | `#1d232b` / `#171c22` |
| `--long` / `--long-bg` / `--long-fg` | `#0a8a5e` / `#0a8a5e` / `#ffffff` | `#2ed7a3` / `#23cf9c` / `#04150f` |
| `--long-soft` | `#e6f4ed` | `#0d2b22` |
| `--cash` / `--cash-ink` / `--cell-cash` | `#eceef1` / `#3a434f` / `#dcdfe4` | `#191e25` / `#b7c0cb` / `#272d35` |
| `--amber` / `--amber-soft` / `--amber-line` | `#8a5600` / `#fdf3e2` / `#efdcb6` | `#f2c26a` / `#221a0c` / `#3a2c12` |
| `--rose` / `--rose-soft` / `--rose-line` | `#b6402f` / `#fbecea` / `#f1d4cd` | `#ef7a6b` / `#24120f` / `#3d1c17` |
| `--board` / `--board-ink` / `--board-dim` / `--board-hair` | `#0e1318` / `#f3f6f5` / `rgba(255,255,255,.52)` / `rgba(255,255,255,.11)` | `#141a21` / `#f3f6f5` / `rgba(255,255,255,.48)` / `rgba(255,255,255,.09)` |
| `--b-long` / `--b-cash` / `--b-watch` / `--b-alarm` | `#4bdfa4` / `rgba(255,255,255,.8)` / `#f3c877` / `#ff9d89` | 동일 |
| `--shadow` | `0 1px 2px rgba(13,17,22,.045)` | `none` |

의미 고정: **에메랄드=보유/긍정**, **회색=현금**, **앰버=주의**, **로즈=경보/하락**. 등급 배지(1군 골드,
2군 슬레이트)는 신호와 다른 계열이라 혼동되지 않습니다.

### 11.3 화면 순서 (DOM)

1. `header.masthead` — kicker `Daily Trend Signal · Top 10`, `h1 자산 추세 시그널`, 원형 새로고침 버튼(↻, 32px)
2. `section.board` — 상단 요약 바(다크 보드, radius 22px)
3. `section#egCard.card` — `시장 참고 게이트`(참고 카드, `style="display:none"`로 시작 → `state.external_gates`가 있을 때만 표시)
4. `section#positions` — 캡션 `보유 → 돌파 임박 순` + `마감 종가 기준 · 현재가만 실시간`, 종목 카드 10장
5. `section.card` — `최근 30일 판단 흐름`
6. `section.card` — `최근 60일 BTC·ETH 동시 유사 프랙탈`
7. `section.card` — `하락장 경보`

`#egCard` 구성: 헤더 `시장 참고 게이트` + 오른쪽 `V7 신호 미반영` → 앰버 안내줄
`※ 참고용 (전진검증 후보 — V7 매매 신호에는 미반영)` → ① `🇺🇸 미국 현물 ETF 순유입`
(오른쪽 `YYYY-MM-DD 기준`, 3칸 `ETH 25일` · `ETH 30일` · `BTC+ETH 25일`, mono 값 `−$929.1M` +
아래 상태 태그 `유출(-)`/`유입(+)` 로즈/에메랄드) → ② `😨 공포·탐욕 지수 (FNG)`(오른쪽 `기준 FNG > 15`,
24px 점수 + 등급 `극단 공포` + 오른쪽 상태 태그 `극단공포(≤15)`/`통과(>15)`). `renderGates()`가 `render()`에서
그리며, `state.external_gates`가 없으면(스냅샷·구 응답) 카드를 숨깁니다.

### 11.4 상단 요약 바 `.board`

- 왼쪽 `보유 n`(31px, `--b-long`), 가운데 **10칸 스트립**, 오른쪽 `현금 m`(31px).
- 스트립: 종목 순서대로 1칸씩, 9px 높이·radius 2px. LONG은 `--b-long`, CASH는 흰색 알파
  `0.16 + 0.42·k`(`k = (10-1-i)/(10-1)`) → **1위 칸이 가장 밝고 아래로 갈수록 옅어짐**, 판정 전은 `unknown`.
  tooltip `n위 SYM · 보유/현금/대기 · 20일선 x.x%`.
- 스트립 아래 라벨 3분기:
  - LONG 없음 → `돌파 임박 순 · 1위 {SYM} 20일선 x.xx%`
  - CASH 없음 → `10종목 모두 상승 추세 · A · B · …`
  - 그 외 → `보유 A · B → 돌파 임박 순`
  - 데이터 없음 → `불러오는 중`
- 오른쪽 위 `M.DD 종가`(=`summary.as_of`), 아래 구분선 + `하락장 경보 · 10종목 … 경보 켜짐 9자산`.

### 11.5 종목 카드 `.q`

한 카드의 세로 순서(위→아래). 카드는 radius 16px, padding 11/13/10, gap 8px, LONG이면
왼쪽 3px 인셋 라인(`inset 3px 0 0 var(--long)`).

1. **상단 줄**: `[순위 배지] [심볼] [1군/2군] [한글명] … [신호 칩]`
   - 순위 배지: 16px 정사각, 8.5px 숫자. LONG이면 에메랄드 soft 배경.
   - 신호 칩: `보유 · 72일째` / `현금 · 72일째` / `대기`, 앞에 5px 점. `streak_exact === false`면 `일+`.
2. **숫자 3열**(`1.35fr : 1fr : 0.8fr`): 현재가(16.5px, mono) + 등락률(2자리, +/− 색) |
   `20일선 대비` x.x% | `RSI14` x.x.
   - 현재가는 `tickers[sym].price`가 있으면 그 값, 없으면 `close_krw`. 등락률이 없으면
     `현재가` 또는 `종가 기준`이라는 작은 글자.
3. **전환 기준선 줄**(`.q-trig-row`, surface-2 배경 radius 11px): 왼쪽 라벨 `상승 전환가`(CASH) /
   `현금 전환가`(LONG), 오른쪽 **16px 굵은 원화 값**(`switch_krw`, `switchWon()`으로 표시 단위 내림).
   툴팁에 20일선 경계·RSI14=50 경계·어느 쪽이 더 높은지(`switch_binding`)를 함께 적는다.
4. **거래량 3칸**(6장. 값이 둘 다 없으면 생략).
5. **발치 줄**: `12.17 종가 ₩62,361,000 · 10.07부터 현금`, 9px 회색. 구분점 `·`.
6. **200일 바닥 줄**: BTC·ETH 카드에만(insights 도착 후) — 7.2.

카드 하단의 "부가 문장형 설명"은 넣지 않습니다. 라벨+숫자만.

### 11.6 거래량 3칸 `1:1:1`

```css
.q-vol { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr));
         border: 1px solid var(--hair-2); border-radius: 9px; background: var(--surface-2); overflow: hidden; }
.q-vol > span { display: flex; align-items: baseline; justify-content: center; gap: 3px;
                padding: 4px 4px 5px; font-size: 8.5px; font-weight: 700; color: var(--ink-3); }
.q-vol > span + span { border-left: 1px solid var(--hair-2); }
.q-vol > span.is-hot { background: var(--long-soft); color: var(--long); }
.q-vol b { font: 800 10.5px "JetBrains Mono", monospace; }
```

- 정확히 **3등분(1:1:1)** — `minmax(0,1fr)` 3개. 값은 10.5px mono, 라벨은 8.5px.
- `is-hot`: 배경 `--long-soft`, 글자·값 `--long`, 값 뒤 `🔥`(8px).
- 세 번째 칸 `기준 1.2배↑`는 `v-base`(회색)로 항상 동일 폭.

### 11.7 최근 30일 판단 흐름

- 10행. 각 행 = `[심볼 30px] [30칸 그리드]`, 그 아래 `보유 N일 · 현금 M일 · P%`.
- 칸: 10px 높이, radius 2px, LONG `--long`, CASH `--cell-cash`, 기록 없음 `--hair-2`
  (기록 없으면 30칸 전부 unknown + `기록 준비 중`).
- tooltip `12월 17일 보유`. 헤더 우측 `M.DD – M.DD`.
- 하단 범례 **2개만**: `보유` / `현금 방어`. (설명 문장 없음)

### 11.8 유사 프랙탈 카드

구성: 헤더(`M.DD 종가`) → `fx-now` → **SVG 미니차트 2단**(BTC·ETH) → **예상 범위 표 2개** →
**TOP 3 카드**.

**`fx-now`**: `지금 모양 2026.10.19 ~ 2026.12.17` + 오른쪽 `고점 대비 BTC -44.6% · ETH -39.6%`.

**SVG 미니차트** (`fxSvg()`, viewBox `0 0 360 112`, 모바일에서 두 장 세로, ≥620px 좌우)
- 좌표계: `pl=9, pr=12, pt=20, pb=15`, 세로 여유 16%.
- 가로축 `X(d) = pl + (d+60)/120·pw` → 왼쪽 60일 과거·현재 구간, 중앙 수직선 `d=0`=`현재`,
  오른쪽 60일 앞.
- 세로 정규화는 **모든 선이 100에서 만나도록**: `cur_60`은 현재값, `p1_60`은 1위 구간 끝값,
  `p1_fwd_60`은 같은 기준값이 100.
- 그리는 순서: 100 기준선(점선 `2 3`) → 중앙 수직선 → **TOP 3 밴드 영역**(앰버 15% 채움,
  경계 34%) → 1위 과거(흰 알파 .5, 1.1px) → 1위 그 뒤 60일(점선 `1.9 2.6`, .45) →
  **가중 평균 경로**(앰버 `#f3c877`, 2.1px, 점선 `4.2 2.6`) → 현재 60일(흰색 `#f3f6f5`, 1.9px) →
  점(현재 2.2px, 가중 평균 끝 2.1px, 1위 끝 1.5px).
- 우측 끝 라벨 2개: 굵은 글씨 = 가중 평균 도달률(`w_mean_pct`, 값에 따라 색), 작은 글씨 = 1위 도달률.
  두 라벨이 9.5px 안에서 겹치면 위/아래로 밀어냅니다. 텍스트는 배경색 stroke(3px)로 뚫어 가독성 확보.
- 하단 텍스트: 좌 `cur_from`(M.DD), 중앙 `현재`, 우 `horizon_60d.date`.
- **범례는 ETH 패널에만** 붙습니다(현재 60일 / 1위 과거 모양 / 1위 그 뒤 60일 / TOP 3 범위 /
  TOP 3 가중 평균). 모바일에서 두 패널이 세로로 쌓이므로 한 번만 보이게 한 설계입니다.

**예상 범위 표** (`fjPanel()`, BTC·ETH 각 1개)
- 헤더: 심볼 · `빗썸 종가 x,xxx만` · `TOP 3 가중`.
- 3행: `단기 저점·눌림` / `60일 뒤 03.15` / `60일 내 고점` — 각 행은
  `날짜범위 · D+a~b` + `원화 범위(a~b만)` 오른쪽 정렬.
- 원화는 **만 단위 반올림**(`manwon`, 100만 이상은 정수, 그 아래는 소수 1자리).

**TOP 3 카드** (`fxListJoint()`)
- 1~3위: `종합 xx.x점`, 기간 `YYYY.MM.DD ~ YYYY.MM.DD`.
- 4지표 기여 줄: `가격 43/45 · 낙폭 22/25 · RSI 19/20 · 거래량 7/10`(계산 불가 항은 생략).
- 코인별 실제 값 줄: `r 0.97 · 낙폭 -21.5% · RSI 41.3 · 거래량 1.42×`.
- 미래 성과 2줄: `7일 뒤 / 14일 뒤 / 30일 뒤 / 60일 뒤` 수익률(BTC, ETH 각각).
- 빈 상태 문구: joint 에러 → `동시 결합 기록을 지금은 계산할 수 없어요`, 통계 실패 →
  `지금은 참고 통계를 불러올 수 없어요`, 그 외 → `계산 중…`.

### 11.9 하락장 경보 카드

- 히어로: 8px 램프(ACTIVE면 3px 글로우 + 2.4초 펄스) + `경보 켜짐 / 하락장 진입` +
  오른쪽 `{그 단계 종목 수}/{10}`. WATCH는 앰버 배경·글자, ACTIVE는 로즈 배경.
- 표 열 폭: `42px | minmax(0,1fr) | 56px | 38px | 48px` (= 종목 · 200일선대비(우측정렬) ·
  데드크로스(중앙) · RSI14(우측) · 상태칩(우측)).
- 헤더 행은 8px 회색 라벨.

### 11.10 숫자·날짜 포맷 (그대로 재현해야 하는 함수)

| 함수 | 규칙 | 예 |
|---|---|---|
| `won(n)` | 100 미만은 소수 2자리, 그 이상은 반올림 + `ko-KR` 자릿수 | `₩63.00`, `₩62,361,000` |
| `pctStr(n,d=1)` | 양수 `+`, 음수는 U+2212 `−`, 뒤 `%` | `+1.8%`, `−1.7%` |
| `dotLabel(iso)` | `M.DD` | `12.17` |
| `dayLabel(iso)` | `M월 D일` | `12월 17일` |
| `manKrw(n)` | 만 단위 정수 + `만` | `1,360만` |
| `manNum/manwon/manRange` | 100만 이상 정수, 그 아래 소수 1자리(`.0` 제거), `~`로 범위 | `6,236~6,900만` |
| `clsOf(v)` | `up`/`down`/`flat` | |
| `fmtMusd(v)` | 부호(`+` / U+2212 `−` / 없음) + `$` + 소수 1자리·천단위 쉼표 + `M` | `+$88.0M`, `−$1,423.6M` |
| `approxWon` | 정의되어 있으나 **현재 미사용** | |

### 11.11 폴백과 새로고침

- `window.initialData`가 없거나 `top10.coins`가 비면 **내장 스냅샷**(`SNAP_ROWS`, 2026-12-16 종가
  10행 + `SNAP_BEAR` 10행)으로 화면을 채웁니다. 공유 링크·백엔드 없이도 화면이 비지 않게 하는 장치입니다.
- 초기 실행: `render()` → `loadLive(null)` → `loadInsights(false)`.
- 새로고침 버튼: `api/live` + `api/insights(force=true)`. 버튼은 0.9초 회전 애니메이션, `aria-busy`.
- 탭 복귀(`visibilitychange === "visible"`): `api/live` + `api/insights`(60초 스로틀).
- 모든 fetch는 `{cache: "no-store"}`. 실패하면 **직전 값 유지**(화면에 에러 문구 없음).

### 11.12 의도적으로 넣지 않은 것

- **QQQ·GLD(나스닥·금)**: 2026-12-10에는 4자산으로 운영했으나 2026-12-18 기준 코드·화면에서 **완전히 제거**.
  `TOP10_ASSETS`에 없고, 스냅샷·폴백·경보 목록에도 없습니다. (`.crisis` CSS 규칙 한 줄만 잔여 — 죽은 스타일)
- **문장형 해설·면책 문구·"왜 이 시그널을 쓰나요?" 블록**: 2026-12-17 커밋(`d8e5b3b`, "부가설명·면책
  문구 전부 제거")에서 제거됨. 화면은 라벨+숫자만.
- **긴 범례**: 30일 흐름(2개)과 미니차트(5개, ETH 패널 1회)만.
- **매수/매도 추천·목표가 카드**: V5.0 목표가는 API에만 남고 화면에 없음.
- **자동 새로고침 타이머**: 없음(탭 복귀와 수동 버튼만).

---

## 12. 100% 동일 재현 체크리스트

1. `TOP10_ASSETS` 10종목·순서·한글 라벨이 같다.
2. `SMA20` 단순평균, `Wilder RSI14`(첫 14변화 시드), 판정 `close>SMA20 and RSI14>50`.
3. 카드 값이 **빗썸 KRW 마지막 마감봉**(당일 진행봉 제외)이고 `close_date`가 그 날짜다.
4. `streak_days`/`since_date`/`streak_exact`(400봉 - 25 규칙)가 같다.
5. 정렬 키 5단계와 `dist = max(0,-gap) + max(0,50-rsi)*0.05`.
6. 거래량: 마감 배수는 **당일 제외 20일 평균**, 오늘은 `누적/평균 ÷ max(경과비율, 1/12)`,
   기준 1.2배 이상만 🔥.
7. 하락장 경보 3단계 조건(데드크로스 & close<SMA20 & RSI<50 → ACTIVE, close<SMA200 → WATCH)과
   표 정렬(단계↓, 이격 오름차순).
8. 200일 바닥: BTC `-35%↓`, ETH `MA200-2σ(÷199)` + 30일 쿨다운·60일 승률.
9. 프랙탈: 공통 날짜, 2021-01-01 이후 시작, 60일 창, 60봉 비겹침, 4지표 가중 45/25/20/10,
   지표 결측 시 가중치 재정규화, TOP 3 점수 가중 평균.
10. 예상 범위: `day 0 = 100` 상대 경로, `as_of + D일` 날짜, 원화는 빗썸 마지막 종가 기준.
11. 캐시 갱신 규칙(빗썸·Top10은 KST 일 1회, 경보·catchup은 UTC 일 1회, insights TTL 1시간)
    과 원자적 쓰기.
12. 디자인 토큰·치수(390px, 16px 여백, 12px 간격, 카드 radius 16/20/22, 3칸 1:1:1,
    숫자 폰트 mono, 색 의미)와 폴백 스냅샷이 같다.
13. API 경로가 상대경로 `api/live`, `api/insights`이고 GET만 존재한다.
14. `external_gates`는 참고용이며 V7 신호·전환가·Top10·프랙탈·경보 계산에 들어가지 않는다(화면 카드만).
    외부 조회가 실패하면 CSV → 내장 시드로 떨어지고, 그래도 대시보드는 그대로 뜬다.

---

## 13. 확장 가이드

- **종목 추가**: `TOP10_ASSETS`에 `(심볼, 한글명)` 추가 → `TOP10_TIER1/2`와 `TOP10_TIER_META`
  등급 결정 → `TOP10_SCHEMA`를 **올려** 캐시를 무효화. 한글 라벨이 없으면 카드가 영문만 표시.
  하락장 경보는 자동으로 10→11종목이 되고, 200일 바닥은 `coin_insights`가 BTC/ETH만 분기하므로
  `TOP10_LONG_BOTTOM`과 `btc_long_bottom/eth_long_bottom` 분기를 함께 고쳐야 합니다.
- **지표 추가**: `top10_one()`에서 계산해 캐시에 넣고 `TOP10_SCHEMA++`. 프런트는 필드가 없으면
  `—`로 그리도록 방어되어 있으니 카드부터 고쳐도 안전합니다.
- **프랙탈 파라미터 변경**: `FRACTAL_WINDOW/FWD/GAP/SKIP/JOINT_FWD/JOINT_*_SCALE`은 서로
  물려 있습니다(창 60 + 스킵 90 + 전방 60). 바꾸면 `INSIGHTS_SCHEMA++`로 캐시를 버리고,
  `series` 배열 길이(60)와 SVG `X(d)`의 120 나눗셈도 같이 맞춰야 합니다.
- **비용 가정 변경**: `V7_FEE_PCT`만 바꾸면 현금 구간 통계가 따라 바뀝니다(프랙탈 통계는 미적용).
- **새 카드**: `state.top10`/`state.insights`만 의존하게 만들고, `render()`에 renderer를 추가.
  네트워크는 기존 두 엔드포인트를 재사용하는 편이 캐시·레이트리밋에 안전합니다.

---

## 14. 알려진 한계·주의

1. **"09시 마감" 문구**(3장)는 2026-12-19에 "00시 마감 종가"로 고쳤습니다(빗썸 KST 일봉 기준).
   레거시 `v7_e1` 경로만 바이낸스 09:00 KST 봉을 씁니다.
2. `volume_ratio`의 라벨 `어제`는 "마지막 마감봉"이라는 뜻입니다. 캐시가 오래되면 실제 어제가
   아닐 수 있습니다(카드 발치의 `close_date`로 확인).
3. 장중 페이스는 **경과 시간에 선형 비례**한다고 가정합니다. 실제 거래량은 시간대에 몰리므로
   오전에는 과대, 밤에는 과소 평가될 수 있습니다(그래서 `1/12` 하한만 둠).
4. `bithumb_daily_bars`는 요청당 약 10초 제한 때문에 첫 백필이 여러 호출에 걸칩니다. 그동안
   `/api/insights`는 `bars < 400`이면 `not_enough_bars`를 내고, 부분 캐시를 저장해 다음 호출이 이어받습니다.
5. 프랙탈 예상 범위는 **과거 유사 구간의 실제 경로를 현재가에 곱한 참고값**이며 확률·예측이
   아닙니다. 후보가 3개뿐이라 밴드는 표본 3개의 최소~최대입니다.
6. `top10` 400봉은 SMA200·RSI14·연속일에는 충분하지만, 200일 바닥·전 역사 통계는 별도
   `bithumb_daily_cache`(수천 봉)를 씁니다. 두 통계의 기준 봉 수가 다릅니다.
7. 외부 API가 모두 죽으면 화면은 스냅샷(2026-12-16)으로만 뜹니다. 스냅샷은 코드에 하드코딩되어
   있으므로 오래되면 `streak_days`가 실제와 어긋납니다.
8. 레거시 필드(`coins/backtest/shadow/v7_e1/eth_funding_90d`)는 GitHub raw 응답에 의존합니다.
   저장소가 비공개로 바뀌거나 파일명이 바뀌면 `null`이 되지만 Top10 화면은 영향받지 않습니다.
9. 쓰기 API·인증·사용자 데이터가 없습니다. 모든 계산은 공개 시세로만 이루어집니다.

---

## 부록 A. 상수 일람

| 상수 | 값 | 의미 |
|---|---|---|
| `V7_HISTORY_BARS` | 3000 | catchup 재계산에 쓰는 일봉 수 |
| `BEAR_BARS` / `BEAR_MIN_BARS` | 300 / 210 | 경보 캐시 봉 수 / 최소 |
| `TOP10_SCHEMA` | 5 | Top10 캐시 스키마 |
| `TOP10_PAGE` / `TOP10_PAGES` / `TOP10_BARS` / `TOP10_MIN_BARS` | 200 / 2 / 400 / 60 | 빗썸 페이지·수집량 |
| `TOP10_LIVE_BARS` | 60 | 실시간 재계산용 워밍업 봉 수(`closes_60`, 응답 전에 제거) |
| `RSI_TO_PCT` | 0.05 | RSI 1p ≈ 가격 0.05% |
| `VOL_RATIO_LOOKBACK` / `VOL_RATIO_HOT` | 20 / 1.2 | 거래량 평균 창 / 강조 기준 |
| `VOL_PACE_MIN_FRAC` | 1/12 | 장중 페이스 하한(2시간) |
| `BITHUMB_BARS` / `BITHUMB_MIN_BARS` | 6000 / 400 | 전 역사 저장 상한 / 통계 최소 |
| `FRACTAL_WINDOW` / `FRACTAL_FWD` / `FRACTAL_GAP` | 60 / 30 / 60 | 창 / 단일 프랙탈 지평 / 비겹침 |
| `FRACTAL_FROM` / `FRACTAL_SKIP` / `FRACTAL_CHART_FWD` | 2021-01-01 / 90 / 60 | 후보 시작 / 최근 제외 / 차트 지평 |
| `JOINT_FWD` | 60 | 결합 프랙탈 지평 |
| `JOINT_WEIGHTS` | 0.45 / 0.25 / 0.20 / 0.10 | 가격·낙폭·RSI·거래량 |
| `JOINT_DD_SCALE` / `JOINT_DEV_SCALE` / `JOINT_RSI_SCALE` / `JOINT_VOL_SCALE` | 15 / 12 / 15 / 0.8 | 유사도 감쇠 |
| `VOLUME_BACKFILL_SEC` | 15.0 | 거래량 백필 예산 |
| `INSIGHTS_SCHEMA` / `INSIGHTS_TTL_SEC` | 7 / 3600 | 스키마 / TTL |
| `LONG_BOTTOM_FWD` / `LONG_BOTTOM_COOLDOWN` | 60 / 30 | 바닥 경보 지평 / 쿨다운 |
| `BTC_LONG_BOTTOM_PCT` / `ETH_BB200_MULT` | -35.0 / 2.0 | 바닥 조건 |
| `V7_FEE_PCT` | 0.08 | 왕복 수수료(%) |
| `CASH_BUCKETS` | 1-9 / 10-19 / 20-29 / 30+ | 현금 관망 길이 버킷 |
| `EG_TTL_SEC` | 3600 | 참고 게이트 디스크 캐시 TTL(초) |
| `EG_FNG_THRESHOLD` | 15 | FNG 통과 기준(FNG > 15, 이하면 `극단공포(≤15)`) |
| `EG_NOTE` | `※ 참고용 (전진검증 후보 — V7 매매 신호에는 미반영)` | 참고 카드 안내 문구 |

## 부록 B. 파일 동일성 검증

운영 소스(`mini-apps/crypto-v50/`)와 이 디렉터리의 사본은 2026-12-19 확인 시 완전히 동일합니다.

```
83c3fe1f2aa76aab573b8ea9afd9ad7e  mini-apps/crypto-v50/app.py
83c3fe1f2aa76aab573b8ea9afd9ad7e  dashboard/app.py
2990bde914024016368e8b9799f6ea65  mini-apps/crypto-v50/index.html
2990bde914024016368e8b9799f6ea65  dashboard/index.html
```

`*_cache.json`은 런타임 산출물이라 저장소에 커밋하지 않습니다(운영 데이터는 앱 워크스페이스에 있음).
이 README가 코드와 어긋나면 **코드가 우선**입니다. 코드를 고치면 이 문서의 해당 절과
`부록 B`의 해시를 함께 갱신하세요.
