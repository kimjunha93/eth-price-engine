# research/v10-audit-pickle — Dgate·Hybrid 독립 정량 감사 (2026-12-20)

`research/portfolio-audit-20261220` 의 `research/v10-audit/`(ChatGPT) 결과를
**원본 코드를 import 하지 않은 독립 구현**으로 다시 계산해 검증한 감사 폴더입니다.

- 브랜치: `pickle/v10-v11-independent-audit-20261220`
- 기준 커밋(감사 대상): `2268449cda97e43c718aa4ab388d18132f64e0a5` (`research/portfolio-audit-20261220`)
- 보고서: [`REPORT.md`](REPORT.md)
- 기존 `main`·운영 모델·ChatGPT `research/v10-audit/` 파일은 변경하지 않았습니다.

## 재현

```bash
python3 research/v10-audit-pickle/run_audit.py     # 약 70초, out/ 전체 생성
python3 research/v10-audit/check.py > /tmp/repro_check.txt && diff /tmp/repro_check.txt research/v10-audit/results.txt   # 원본 재현(별도 작업트리에서)
```

`run_audit.py` 는 저장소 루트를 `__file__` 기준으로 찾으므로 어디서 실행해도 됩니다.
입력 3개 CSV 의 Git blob sha1 이 `check.py` 가 검증하는 값과 같은지 먼저 확인합니다.

## 파일

| 파일 | 내용 |
|---|---|
| `audit_engine.py` | 독립 백테스트 엔진(데이터·지표·게이트·11개 모델 시뮬레이터·성과지표) |
| `run_audit.py` | 감사 전체 실행 스크립트 → `out/` |
| `REPORT.md` | 감사 보고서(핵심 결론·A~D 검증·7문항 답변) |
| `out/results.json` | 전 계산 결과 |
| `out/comparison_chatgpt_vs_audit.csv` | ChatGPT results.txt 대조표 |
| `out/metrics_repro.csv` / `out/metrics_identical_start.csv` | 재현 모드 / 동일 시작(flat) 지표 |
| `out/ledgers/` | 11개 모델 일별 자산 원장, 종목 기여도, 라운드트립/주문 원장 |
| 그 외 `out/*.csv` | 대형수익 보존율, 게이트 기여도, 스트레스, 부트스트랩, 다중검정, 노출/회귀, 워크포워드 등 |

## 주의

- 2025-01 이후는 **미사용 표본외(OOS)가 아닙니다**(연구에 이미 사용). 진정한 OOS 는 2027년 이후뿐입니다.
- V9·V10 원본 규칙은 저장소·git 이력·워크스페이스 어디에도 없어, `T9`·`T10` 은 ChatGPT 가 가정한 재구성입니다.
- 점수 기준(82/85/85/86)은 복원할 수 없어 이 감사는 **임의 점수를 부여하지 않습니다**.
