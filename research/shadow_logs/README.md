# research/shadow_logs — 전진검증 섀도우 원장

## 파일

- `phase3_daily_log.jsonl` — Phase 3 파동 전환점 예측의 **실시간 전진검증 로그** (2026-12-09부터).
  `research/scripts/phase3_shadow_logger.py`가 매일 1회 append한다.
  **append-only: 기존 줄은 고치거나 지우지 않는다.**

## 레코드 종류 (`event`)

| event | 의미 |
|---|---|
| `prediction` | (coin, data_asof)별 동결 규격 예측 1건. `model_version = phase3-v1/ATR2.5` |
| `grade` | 예측한 다음 전환점이 확정됐을 때 붙는 채점 1건 |
| `noop` | 같은 (coin, data_asof) 예측이 이미 있어 아무것도 추가하지 않았다는 표시 |
| `amendment` / `invalidation` | 이전 레코드의 정정·무효 선언(원 레코드는 보존) |
| `ledger_version` | 원장 버전 경계 선언(2026-12-31 append · 아래 §버전 경계) |

## 버전 경계 — `data_asof` 2026-12-25 (2026-12-31 문서 동기화)

사용자가 **2026-12-25** 미니앱 `crypto-v50`의 종목별 마감 시각(`TOP10_CLOSE_HOUR`) 적용을 직접 확정했다
("걍 각자시간으로 적용하자"). 이것은 **검증된 엣지가 아니라 사용자 결정**이다 —
근거 연구 `v7-close-hour-study`: 다중검정 보정 p = 0.28~0.88, 워크포워드는 무작위 선택보다 못했고,
권고는 "엣지 없음 · 00:00 유지"였다.

그래서 이 원장은 변경 전후를 섞어 해석하지 않도록 **`data_asof` 2026-12-25를 경계로 버전을 나눈다.**

| 버전 | `data_asof` | era | `close_hour_mode` |
|---|---|---|---|
| **v1** | `< 2026-12-25` | 단일 00:00 KST 마감 | `single_00kst` |
| **v2** | `>= 2026-12-25` | 종목별 마감 시각 (사용자 결정) | `per_symbol_kst` |

- **기존 줄은 수정하지 않았다.** 2026-12-25 ~ 2026-12-29 레코드는 `ledger_version` 필드가 없으므로
  버전은 레코드 필드가 아니라 **`data_asof` 경계**로 판정한다.
  ```python
  v2 = [r for r in rows if r["event"] == "prediction" and r["data_asof"] >= "2026-12-25"]
  v1 = [r for r in rows if r["event"] == "prediction" and r["data_asof"] <  "2026-12-25"]
  ```
- **새 `prediction` 레코드**(2026-12-31 이후 append)는 `ledger_version`(2)과 `close_hour_mode`(`per_symbol_kst`)를
  함께 남긴다 — `phase3_shadow_logger.py`의 `ledger_version_of()`.
- 파일 끝의 `{"event": "ledger_version", ...}` 레코드가 이 경계를 선언한다(append-only, 채점에 영향 없음 —
  `state()`는 prediction/grade/amendment/invalidation만 읽는다).
- `python3 phase3_shadow_logger.py --status`가 `ledger_versions: {"1": 30, "2": 10}`처럼 버전별 예측 수를 보여준다
  (2026-12-31 기준: v1 30건 = 12-09~12-24, v2 10건 = 12-25~12-29).
- 참고: Phase 3 예측 입력은 Binance/CMC 일봉(`research data/alltime`)이라 종목별 마감 시각 변경의 직접 영향은 없다.
  버전 경계는 **기간 경계 기록**용이며, 미니앱 전진 원장(`v8d_ledger.json`, 런타임)도 새 레코드에 같은
  `ledger_version: 2` · `close_hour_mode: "per_symbol_kst"`를 남긴다.
