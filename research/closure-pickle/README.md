# closure-pickle — Closure 113개 모델·FZblend 독립 교차검증

`research/closure` (commit `64d046eef08e7818485d07838fa8af8a3ce5f136`, ChatGPT 2026-12-20)에 대한
**완전 독립 정량 교차검증** 결과다. ChatGPT 코드(`engine.py`·`sim.py`·`study.py`…)는 import하지 않았고,
문서에 적힌 규칙 명세와 원본 데이터만으로 새 엔진을 작성해 113개 모델 전부를 다시 계산했다.

- 전체 보고서: **[REPORT.md](REPORT.md)**
- 브랜치: `pickle/closure-independent-audit-20261220` (research/closure-20261220에서 분기)
- 원칙: main·운영 미니앱·기존 research/closure-20261220 및 ChatGPT 파일 무수정.

## 빠른 재현

저장소 루트에서 (환경 pin은 `research/closure/requirements.txt`와 동일: Python 3.12, numpy 2.3.5,
pandas 2.2.3, scipy 1.17.0, scikit-learn 1.8.0):

```bash
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
python3 research/closure-pickle/audit_repro.py     # 113개 재현·원장 재생·지표·점수·스트레스
python3 research/closure-pickle/audit_stats.py     # 무결성·룩어헤드·부트스트랩 재현
python3 research/closure-pickle/audit_stats2.py    # 쌍별 부트스트랩·DSR·CSCV·Secondary
python3 research/closure-pickle/audit_score.py     # 90.48점·가중치/문턱/시간 민감도
python3 research/closure-pickle/audit_rd.py        # 신규 후보 25개·138가족 통계
python3 research/closure-pickle/audit_decision.py  # FZorder(동결) vs FZblend 상세
python3 research/closure-pickle/audit_claims.py    # README·COVERAGE 주장 전산 대조
```

`out/`의 `*.npy`(일수익·주문 배열, 약 15MB)는 커밋하지 않았고 `audit_repro.py`가 생성한다.

## 파일

| 파일 | 내용 |
|---|---|
| `indep_engine.py` | 독립 엔진(해시검증·특징·게이트·시뮬레이터·지표·채점) |
| `models_indep.py` | 닫힌 공식 104개 모델 정의 |
| `models_exotic.py` | RP·HRP·Shrink·MinVar·MaxDiv·CVaR·Corr·HMM·ML 9개 독립 구현 |
| `audit_repro.py` | 113개 전수 재현·주문 557,643건 재생·지표/R·점수·스트레스·identical_order |
| `audit_stats.py` | 데이터 무결성, 게이트 시차, 절단/변조 룩어헤드, study.boot 재현 |
| `audit_stats2.py` | 쌍별 블록 부트스트랩, DSR/CSCV/Folds, 조건부표, 업비트·시차·혼합 |
| `audit_score.py` | 점수 재계산, leave-one-out·Dirichlet·문턱·시간 부트스트랩, 기간별 |
| `audit_rd.py` | 신규 후보 25개 백테스트, 138개 가족 보정 p, paired bootstrap |
| `audit_decision.py` | 동결 FZ2027-1 순서배분(FZorder) vs FZblend, 7기준, without3 |
| `audit_claims.py` | README·COVERAGE 수치·주장 45건 대조, paired.csv 재현 |
| `check_repro.py` | 113개 일수익 최대오차 스모크 테스트 |
| `out/` | 모든 계산 결과 CSV/JSON |

## 핵심 결론 (자세한 것은 REPORT.md)

1. **재현**: ChatGPT 스크립트 재실행 → 저장 결과와 바이트 일치. 독립 엔진으로 113개 전부 재현
   (일수익 최대차 9.8×10⁻¹⁰, 주문 557,643건 재생 최대상대오차 4.97×10⁻¹⁰, 최저 현금 −1.2×10⁻¹⁴).
2. **룩어헤드·회계 이상 없음** (절단 테스트 차 0.0, ETF/FNG 변조 시차 +3일/+2일 이상).
3. **90.48점**: 산술은 정확(FZblend 90.476988). ‘사전 확정’은 같은 세션 git 커밋 증거뿐이고,
   문턱 ±20%/시간 부트스트랩에서 90점 돌파(FZblend 중위 84.6, ≥90 확률 30%, 1위 확률 17%)는 견고하지 않다.
4. **통계**: 113개/138개 가족 보정 p 최소 0.83 → 유의 후보 0. FZblend−FZ ΔCAGR 95% [−14.44,+4.99]%p.
   동결 FZ2027-1(순서배분, 58.76%)과 비교해도 ΔCAGR [−11.4,+6.1]%p, 샤프·MDD만 개선 신호.
5. **실전성**: 주문 6,048 vs 1,172건, 25bp 50.95 vs 51.99(동결) 53.39(prop), 1일 지연 39.15 vs 39.54. FZ2027-1 우위.
6. **추가 R&D**: 25개 후보 중 밴드 3%(91.48)·Both 게이트(91.40) 등이 90.48을 소폭 넘지만
   가족 p 0.83, 7/7 0개, 교체 기준 0개 → 개선 입증 후보 없음.
7. **판정**: 동결 FZ2027-1 유지, 2027 전진검증 전환이 타당. FZblend는 연구 관찰용.
