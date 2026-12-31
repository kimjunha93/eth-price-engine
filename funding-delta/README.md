# 펀딩비 델타중립 (funding-delta)

Pickle 미니앱 **「펀딩비 델타중립」** 의 저장소 사본이다. Flask 백엔드 + 단일 HTML 프런트엔드로, 공개 API만 읽는 **읽기 전용 · API 키 없음** 앱이다. 실주문 코드는 없다.

두 가지 스캔을 한 화면의 탭으로 보여 준다.

1. **바이낸스 현물+선물 델타중립 레이더** (`진입 가능` / `전체` / `메이저` 탭)
   - 바이낸스 USDT-M 선물의 펀딩비(APR) + 바이낸스 현물 USDT 페어를 교집합으로 모아, **현물 매수 + 선물 1배 숏**을 같은 수량으로 동시에 열면 가격 등락은 상쇄되고 펀딩만 남는 구조의 진입 후보를 계산한다.
   - 진입/탈출 기준: **연 20%** (`MIN_APR = EXIT_APR = 20.0`). 왕복 비용 **0.40%**(수수료 0.3% + 슬리피지 0.1%).
   - 유동성 필터: 선물 24h 거래대금 **$5,000,000↑**, 현물 USDT 24h 거래대금 **$200,000↑** (현물 $2,000,000 미만은 `현물 얇음` 고위험 처리).
   - 진입 후보 최대 12종목의 최근 5회 정산 이력(`/fapi/v1/fundingRate`)을 병렬 조회해 지속성·3회 평균 APR·3일 기대수익(베이시스 합산)·품질 등급(**추천 / 단기 / 보류**)을 계산한다.
   - 위험도 3단계(**고위험 / 주의 / 안정**)와 현물 거래대금 기준 권장 투자 상한(`RISK_FRAC`, `RISK_MAX_USD`).
   - 매 스캔은 `data/funding_kimp_shadow/log.jsonl`(선택)과 `DATA_DIR/scan_log.jsonl`에 1줄씩 그림자 기록으로 남는다.
2. **선물↔선물 (거래소 간 펀딩 스프레드)** (`선물↔선물` 탭)
   - 바이낸스 · OKX · 게이트(Gate) · 하이퍼리퀴드(Hyperliquid) 4개 거래소의 선물 펀딩비를 병렬 수집해, 한 거래소 롱 + 다른 거래소 숏으로 펀딩 차이를 먹는 교집합 페어를 찾는다.
   - 양쪽 24h 거래대금 **$3,000,000↑**, 순 스프레드 연 **20%↑**, 4-leg 왕복 비용 **0.35%**. OKX 펀딩비는 후보 최대 35종목만 개별 조회한다.

---

## 파일 구조

```
funding-delta/
├── README.md
├── requirements.txt        # flask, requests
├── .gitignore
├── app.py                  # Flask 백엔드 (버전 mini-2.3 / cross-1)
└── index.html              # 단일 파일 프런트엔드 (HTML+CSS+JS, 빌드 없음)
```

런타임 산출물(커밋하지 않음): `DATA_DIR`(기본값 = `app.py`가 있는 폴더)에
`last_snapshot.json` · `cross_snapshot.json` · `scan_log.jsonl`이 생긴다.

---

## 실행 방법

```bash
pip install -r requirements.txt
python app.py                      # http://127.0.0.1:5000 (PORT 환경변수로 변경)
# 또는
flask --app app run --port 5000
```

- 첫 화면은 `GET /api/load`로 저장된 최신 스냅샷을 읽고, 5분이 지났거나 형식 버전이 다르면 자동으로 `POST /api/scan`(최대 10초 예산)을 실행한다.
- 외부 호출이 없으면 `{"ok": false, "error": "no_data"}`로 빈 화면이 뜬다. `새로고침` 버튼이 스캔을 다시 돌린다.
- 프런트는 `api/load` · `api/scan` · `api/scan_cross` 를 **상대 경로**로 호출하므로 `GET /`로 `index.html`을 같은 오리진에 서빙해야 한다(저장소 사본에는 단독 실행용 `GET /` 라우트를 추가했다).

### 환경변수

| 변수 | 기본값 | 설명 |
|---|---|---|
| `PORT` | `5000` | 웹 서버 포트 (`127.0.0.1` 바인딩) |
| `DATA_DIR` | `app.py` 폴더 | 캐시·앱 로그 저장 폴더 |
| `FUNDING_SHARED_ROOT` | 자동 탐색 | 선택적 공유 그림자 로그 루트. `<root>/data/funding_kimp_shadow/log.jsonl` 이 있으면 함께 읽고 쓴다. 없으면 앱 자체 로그만 남긴다. |

---

## API

| 메서드 | 경로 | 설명 |
|---|---|---|
| GET | `/` | `index.html` 서빙 (단독 실행용) |
| GET | `/api/load` | 마지막 스캔 스냅샷 + 교차거래소 스냅샷(`cross`). 파일만 읽어 빠름. 없으면 `ok:false, error:"no_data"` |
| POST | `/api/scan` | 실시간 바이낸스 현물+선물 스캔. 10초 요청 예산 안에 끝나고 `last_snapshot.json`/로그에 남긴다 |
| POST | `/api/scan_cross` | 선물↔선물 4거래소 스캔 (4~6초). `cross_snapshot.json`에 저장 |

---

## 데이터 소스 (전부 공개 · 인증 없음)

| 출처 | 용도 |
|---|---|
| Binance `fapi.binance.com` / `www.binance.com` `/fapi/v1/...` | 선물 펀딩비·프리미엄·24h 티커·fundingInfo·exchangeInfo·정산 이력 |
| Binance `/api/v3/ticker/24hr` (`data-api.binance.vision`, `api.binance.com` 폴백) | 현물 USDT 페어 가격·거래대금 |
| Gate `api.gateio.ws/api/v4/futures/usdt/...` | 선물↔선물 교차 스캔 |
| Hyperliquid `api.hyperliquid.xyz/info` | 선물↔선물 교차 스캔 |
| OKX `www.okx.com/api/v5/market/tickers?instType=SWAP`, `/public/funding-rate` | 선물↔선물 교차 스캔 |
| `open.er-api.com/v6/latest/USD`, `api.frankfurter.app/latest?from=USD&to=KRW` | USD/KRW 환율 표시 |

---

## 주의사항

- **읽기 전용 · 모의(섀도우) 기록**이다. 주문·입출금 API를 호출하지 않는다.
- 연 20% APR·왕복 0.40% 비용 가정은 코드 상수다. 실제 슬리피지·펀딩 변동·청산 리스크는 별도 검증이 필요하다.
- 스캔 응답은 거래소 호출 실패 시 `ok:false`와 `notes`를 함께 돌려주며, 일부 거래소만 실패하면 나머지로 계속 계산한다.
