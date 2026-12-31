# eth-price-engine
ETH Automated Data Collection

---

## 저장소의 코인 대시보드 3종 (2026-12-31 동기화)

| 대시보드 | 저장소 폴더 | 실행 | 가격·신호 데이터 |
|---|---|---|---|
| **롱 — `자산 추세 시그널`** (V8-D 단일 화면) | `research/v8d-independent/mini_app/crypto-v50/` (`app.py` · `index.html`) — 실배포 `mini-apps/crypto-v50/`과 바이트 동일. `dashboard/`는 2026-12-18 동결 백업·명세 스냅샷(구버전) | Flask `app.py` 6개 GET 라우트 + 호스트가 `index.html` 서빙 | 빗썸 KRW 일봉·현재가, 바이낸스·업비트 공개 |
| **숏 — `온체인 입금 숏`** | `onchain-short/` (`app.py` · `index.html` · `shadow_logger.py` · `data/`) | `python app.py` → `GET /` · `/api/load` · `/api/live` | Nansen 거래소 순유입 + OKX USDT 공개 시세 |
| **펀딩 — `펀딩비 델타중립`** | `funding-delta/` (`app.py` · `index.html`) | `python app.py` → `GET /` · `/api/load` · `POST /api/scan` · `/api/scan_cross` | 바이낸스·OKX·Gate·Hyperliquid 공개 펀딩비 |

---

## 현재 운영 기준 (2026-12-12 정리 · 2026-12-31 미니앱 동기화 · 저장소를 처음 여는 AI·개발자는 이 섹션부터 읽으세요)

### 0) 지금 화면에 보이는 것 — `crypto-v50` 미니앱 (2026-12-31 기준)

| 항목 | 현재 미니앱 `crypto-v50` |
|---|---|
| 거래소·데이터 | 빗썸 KRW 10종목(BTC·ETH·XRP·SOL·DOGE·ADA·AVAX·LINK·TRX·BCH), 1시간봉 → 종목별 마감 시각 일봉 재구성 |
| 마감 시각 | **종목별 마감 시각(KST) — 사용자 결정(2026-12-25)**. BTC 20 · ETH 17 · XRP 22 · SOL 17 · DOGE 14 · ADA 6 · AVAX 23 · LINK 0 · TRX 20 · BCH 22 ※ 검증된 엣지 아님(아래 주의) |
| 매매 규칙 | V7(E1) 그대로: 일봉 종가 `Close > SMA20` 그리고 `RSI14 > 50` → 롱, 아니면 현금. 종목당 10% 고정 슬롯 |
| 화면 | **V8-D 단일 화면 — 사용자 명시 승인(2026-12-20 "그럼 V8만 남기자")**. V7 탭·비교표 없음. V8-D도 같은 V7 신호 위에 역변동성 비중·BTC 200일선 50% 게이트만 얹은 표현 |
| 비용 기준 | 편도 **9bp** = 수수료 4bp + 슬리피지 5bp (연구·동결 규격과 동일) |
| 참고 게이트 | FZ2027-1(`research/final-synthesis/FREEZE_2027.md`) — ETH 현물 ETF 25일 누적 순유입(lag 2일) · FNG > 15(신규 진입만, lag 1일). **참고 표시 전용 — 매매 신호·자동 실거래 미적용** |
| 파일 | 실배포 `mini-apps/crypto-v50/` = 저장소 사본 `research/v8d-independent/mini_app/crypto-v50/` (`app.py` · `index.html`) |

**주의 — 종목별 마감 시각은 검증된 엣지가 아니라 사용자 결정이다.** 근거 연구 `v7-close-hour-study`의 권고는
"엣지 없음 · 00:00 유지"였고(다중검정 보정 p = 0.28~0.88, 워크포워드는 무작위보다 못함), 사용자가 2026-12-25
직접 확정해서 적용 중이다. 전진검증 원장은 2026-12-25 경계로 버전을 나눠 읽는다(`research/shadow_logs/README.md`).
V8-D 단일 화면도 같은 성격이다 — 연구 결론은 "shadow research only, 우위 없음(p=.998)"이며 사용자 결정으로 유지한다.
자세한 개정 기록은 `research/final-synthesis/FREEZE_2027.md` §7.

**이 아래 §1~§5는 `eth-price-engine` 운영 엔진(바이낸스 USDT 일봉 · 09:00 KST 마감 · 편도 0.10%)의 레거시 기준이다.**
현재 `crypto-v50` 미니앱과는 거래소·마감 시각·비용 기준·화면이 다르다 — 서로 다른 V7이 아니라
같은 V7 규칙을 다른 시장 기준(빗썸 KRW 종목별 마감 · 9bp vs 바이낸스 USDT 09:00 KST · 0.10%)으로 구현한 것이다.

### 1) 레거시 운영 엔진의 메인 전략: `V7(E1)` — 바이낸스 USDT · 09:00 KST 마감 · 편도 0.10%

- **진입/유지 조건**: 일봉 종가 기준 `Close_USDT > SMA20_USDT` **그리고** `RSI14_USDT > 50`.
- **청산**: 두 조건 중 하나라도 깨진 날의 다음 날 시가에 전량 청산.
- **포지션**: 롱 온리. 조건 불충족 시 현금(USDT) 관망. **숏·레버리지·선물은 쓰지 않는다.**
- **신호 시점**: 바이낸스 일봉 00:00 UTC 마감 = **매일 09:00 KST**. 신호는 마감봉 종가로 계산하고 체결은 다음 봉 시가(`T close → T+1 open`)로 본다.
- **비용 가정**: 편도 0.10%(왕복 0.20%). 왕복 1.0%까지 올리면 2018년 이후 BTC는 단순보유 대비 우위를 잃는다.
- **검증 이력**: 전 역사(BTC 2011-08~, ETH 2015-08~)와 2018+ 구간 모두 백테스트 완료. 파라미터는 사후 최적 1등이 아니라 인접 평탄 구간(SMA15~30 · RSI>50~55) 안에 있다. 2026-12-09 확정 이후는 **실시간 그림자 로그**로만 검증이 쌓인다(미사용 홀드아웃 구간은 존재하지 않는다).
- **확정일**: 2026-12-10. 이후 "V7을 이기는" 후보는 전부 기각됐고, 바꾸지 않는 것이 결론이다.

### 2) Phase 1~3 독립 연구 요약 (모두 `V7(E1)` 유지로 귀결)

| 단계 | 커밋 | 무엇을 했나 | 결론 |
|---|---|---|---|
| **Phase 1** 교차검증 감사 | `f8fea56` | ChatGPT가 제기한 5대 항목(백테스트 계산 오류, 장기 수익률 신뢰성, 과최적화, V5/V6 수학적 가격 예측, 최종 알고리즘·한계)을 방어 없이 재계산. 독립 스크립트 `audit_crosscheck.py`가 136개 셀 중 **135개 재현**(불일치 1건은 ETH 45조합 8위→9위 반올림 동률) | 일별 평가액 1일 시차 버그는 실재했으나 수익률·CAGR·MDD 결론 불변. **순수 미사용 홀드아웃은 없음** → 진짜 전진 OOS는 2026-12-09 이후 섀도우 로그뿐 |
| **Phase 2** 독립 파동 전환점 예측 | `b03ec3e` | 15개 계산법 × 파동정의 4개 × 2코인, 워크포워드(최소 730일·180일 재학습) + BH FDR q=0.05, 사전등록 후 실행 | 가격: 기준선(진행 극점) 대비 **유의한 MAE 개선 0/112건** → **기각**. 방향: 확정 피벗 구조상 결정적(정보 없음), 실제 불확실한 "전고점 갱신"은 보정된 극점규칙 `d_run`이 BTC 70.5%·ETH 73.7%로 1위. 전환가 ±3% 적중률은 31~47% |
| **Phase 3** 국면별 심화 연구 | `b7625fe` | 5국면 분류(R1) × 11계산법 × 4파동정의, 방향(`d_abs`/`d_ext`)·가격 분리, ablation 5종, 블록 부트스트랩 1,200회, 현물 후보 12개 × 3비용 수준, 사전등록 | **방향 모델 없음**(모든 계산법이 `d_run` 이하). 가격은 풀링 시 BTC만 `m_atr` −4.7%(q=0.0073, 정의 2/4에서만 재현), **국면을 조건으로 걸면 하락 국면(④⑤)에서만 유의**(BTC −8~−21%, ETH 강한 하락 `m_ens` −19.7%·`m_atr` −12.7%). 현물 매매 12개 후보 전부 채택 기준 미달 → **`V7(E1)` 유지** |

핵심 판단 세 줄:
1. **방향은 예측 문제가 아니다.** ZigZag 구조상 다음 전환점의 고/저는 상태(파동 방향)로 100% 결정된다. 불확실한 것은 "직전 극점을 갱신하는가"뿐이고, 여기서는 모델 없이 계산되는 보정 극점규칙이 학습 모델을 이긴다.
2. **가격은 국면 조건화가 유일한 열쇠다.** 전 국면 풀링에서는 진행 극점 기준선을 이기지 못하고, 하락 국면에서만 ATR·로그수익률·중첩 계산법이 유의하게 앞선다. 상승 국면에서는 여전히 못 이긴다.
3. **매매 규칙은 그대로 두는 것이 최선이다.** 국면 필터·변동성 비중·방향 게이트를 포함한 12개 현물 후보가 전부 기각됐다.

### 3) 주요 실행 파일 및 경로

| 경로 | 내용 |
|---|---|
| `research/scripts/` | 연구·백테스트·감사 스크립트 (plain `python3` + stdlib, pandas/numpy 불필요). 실행 순서와 각 스크립트 설명은 `research/scripts/README.md` |
| `research/scripts/phase3_shadow_logger.py` | 실시간 섀도우 로거. `prediction` → 전환 확정 시 `grade`, append-only. `--status`, `--grade-only`, `--asof YYYY-MM-DD`. 새 레코드에 `ledger_version`·`close_hour_mode`를 남긴다 |
| `research/shadow_logs/README.md` | 섀도우 원장 계약과 **버전 경계(data_asof 2026-12-25)** — v1(단일 00:00 KST 마감) / v2(종목별 마감 시각 era) |
| `research/v8d-independent/mini_app/crypto-v50/` | `crypto-v50` 미니앱 사본(`app.py`·`index.html`). 실배포는 워크스페이스 `mini-apps/crypto-v50/` |
| `research/reports/` | 결과 보고서. `phase3_deep_research.md`(Phase 3) · `wave_turning_point_prediction.md`(Phase 2) · `chatgpt_crosscheck_audit.md`(Phase 1) · `v7_*.md`, `v71_*`, `vm2_*` 등 |
| `research/shadow_logs/phase3_daily_log.jsonl` | **살아 있는 전진 검증 로그**(2026-12-09부터). 수정·삭제하지 않는다. 채점 결과가 여기에만 쌓인다 |
| `research/scripts/alltime_fetch.py` | 연구용 일봉 원본 수집(Bitstamp/CMC/Binance) → `data/alltime`. 로거 실행 **전에** 갱신 |
| `market_engine_v43.py`, `market_confluence_v50.py`, `dashboard/`, `shadow_v6_usdt.py` | 운영 엔진·대시보드·V6 그림자 기록. Phase 1~3 연구는 이들을 건드리지 않았다 |
| `market-data-v42/` | GitHub Actions `Market data V4.2`가 갱신하는 운영 데이터(공개) |

### 4) 레거시 — V5.0 목표가 엔진 / V6-USDT (매매 신호로 쓰지 않음)

- **V5.0**(5계열 중첩 + `DAMPING=0.25`)은 이미 폐기된 매매 근거다. 감쇠 0.25는 목표 폭이 1일 ATR 안쪽(1.34%/1.63%)이라 78~82%가 진입 당일에 결판나고 1:1 승률 40.2%/36.7%(기대 −0.47%/−0.57%)로 비용을 이기지 못한다. 코드·로그 호환 때문에 원형 코드에만 남아 있다.
- 감쇠 없는 `DAMPING=1.00` 중첩가(1:1 승률 55.1%/54.2%)도 매매 신호가 아니라 **핵심가 참고치**다.
- V5/V6 관련 수치와 기각 사유는 `research/reports/confluence_first_touch.md`, `chatgpt_crosscheck_audit.md` §4 참조.
- V5 목표가 + V7 추세를 결합하면 수익이 오히려 줄었다(`v71_split_tp.py`: BTC +255.3% → +206.4%, ETH +347.2% → +290.1%).

### 5) 다시 꺼내지 말 것 (기각된 연구)

진입 필터 9종, 노출 배분, 펀딩비 규칙, Walk-Forward, 선물 숏(게이트 포함), 숏 전용 4종, 고승률 역추세(RSI·볼린저) 4종, 청산 지연(E1→E2/E3), 200일선 국면 게이트, 파동 전환점 예측(Phase 2), 국면 조건 매매 후보 12개(Phase 3) — 계열별 수치와 기각 사유는 `research/reports/`의 각 `*_results.md`에 있다.

---

문서 기준일: 2026-12-12 (2026-12-31 `crypto-v50` 미니앱 동기화·FREEZE_2027 §7 개정 반영). 이 요약과 본문이 어긋나면 `research/reports/`의 원문 수치를 우선한다.
