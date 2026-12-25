"""results.json + REPORT.md 생성."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from common import COST, COST_LIMIT, START, Data

HERE = Path(__file__).resolve().parent
OUT = HERE / "results"

A = json.load(open(OUT / "analysis.json"))
GRID = json.load(open(OUT / "grid_sweep.json"))
REV = json.load(open(OUT / "reversion_sweep.json"))
TL = json.load(open(OUT / "trendline_sweep.json"))
FB = json.load(open(OUT / "fake_breakout.json"))

D = Data()

# ------------------------------------------------------------------ helpers
def fnum(x, d=2):
    if x is None:
        return "—"
    if isinstance(x, str):
        return x
    return f"{x:,.{d}f}"


def pct(x, d=2):
    if x is None:
        return "—"
    return f"{x:,.{d}f}%"


def get_row(rows, vid):
    for r in rows:
        if r["id"] == vid:
            return r
    return None


g_lim = {r["id"]: r for r in GRID["lim4"]}
g_mkt = {r["id"]: r for r in GRID["mkt9"]}
rev_rows = {r["id"]: r for r in REV}
tl_rows = {r["id"]: r for r in TL}
feat = {f["id"]: f for f in A["featured"]}

BASE = A["baselines"]
V7 = BASE["v7"]
BH = BASE["buy_hold"]

# ------------------------------------------------------------------ results.json
results = {
    "meta": {
        "title": "ETH 전 역사 박스권·그리드·빗각(자동 추세선) 백테스트",
        "generated": "2026-12-25",
        "data": "research/v7-close-hour-study/data/ETHUSDT_1h.csv.gz (Binance spot 1h, 2017-08-17 ~ 2026-12-23, 81,852봉)",
        "daily_bars": "17:00 KST 마감 일봉 (24개 시간대 공통 완전일 3,357일, 2017-08-19 ~ 2026-12-23)",
        "eval_period": {"start": D.date(START), "end": D.date(D.n - 1), "days": int(D.n - START), "years": round(D.years, 2)},
        "slices": {"is": "2017-09-10 ~ 2021-12-31", "oos": "2022-01-01 ~ 2026-12-23", "etf": "2024-01-01 ~ 2026-12-23"},
        "cost": {"market_per_side_bp": 9, "grid_limit_per_side_bp": 4},
        "fills": "일봉 종가 신호 -> 다음날 17:00 KST 시가 체결(9bp); 그리드·터치 진입은 1시간봉 OHLC 경로로 지정가 체결(4bp); 손절은 1시간봉 저가 도달 시 스톱가(갭이면 시가) 9bp",
        "variants_tested": {"grid": len(GRID["lim4"]) + len(GRID["mkt9"]), "reversion": len(REV), "trendline": len(TL),
                            "total": len(GRID["lim4"]) + len(GRID["mkt9"]) + len(REV) + len(TL)},
    },
    "baselines": BASE,
    "sweep_summary": A["sweep_summary"],
    "featured": A["featured"],
    "validation": A["validation"],
    "neighbours": A["neighbours"],
    "fake_breakout": FB,
    "catastrophic": {
        "eth_worst_days": A["eth_worst_days"],
        "eth_worst_drawdowns": A["eth_worst_drawdowns"],
        "stop_events": A["stop_events"],
        "nostop_worst_days": A["nostop_worst_days"],
    },
    "grid_variants": GRID["lim4"],
    "grid_variants_mkt9": GRID["mkt9"],
    "reversion_variants": REV,
    "trendline_variants": TL,
    "files": {
        "report": "research/eth-box-trendline-backtest/REPORT.md",
        "chart": "research/eth-box-trendline-backtest/chart_box_vs_v7.png",
        "results": "research/eth-box-trendline-backtest/results.json",
        "code": ["common.py", "grid.py", "reversion.py", "trendline.py", "fake_breakout.py",
                 "run_grid_sweep.py", "run_reversion_sweep.py", "run_trendline_sweep.py",
                 "analysis.py", "make_chart.py", "build_report.py"],
        "results_dir": "research/eth-box-trendline-backtest/results/",
    },
}
json.dump(results, open(HERE / "results.json", "w"), ensure_ascii=False, indent=1, default=float)
print("saved results.json")

# ------------------------------------------------------------------ REPORT.md
L = []
w = L.append

w("# ETH 전 역사 박스권 · 그리드 · 자동 빗각(추세선) 백테스트 (2017-09-10 ~ 2026-12-23)")
w("")
w("- 작성: 2026-12-25")
w("- 데이터: `research/v7-close-hour-study/data/ETHUSDT_1h.csv.gz` — 바이낸스 현물 1시간봉 81,852봉(2017-08-17 ~ 2026-12-23) → **17:00 KST 마감 일봉** 재구성")
w("  (완전일 3,357일 2017-08-19~2026-12-23, 워밍업 20일 제외 평가 **3,337일 = 2017-09-10 ~ 2026-12-23, 9.28년**; V7 17시 연구와 같은 날짜 집합)")
w("- 산출물: `REPORT.md`, `results.json`, `chart_box_vs_v7.png`, `results/`(전수 스윕·검증·차트 원자료)")
w("- 코드: `common.py` → `grid.py` / `reversion.py` / `trendline.py` → `run_*_sweep.py` → `fake_breakout.py` → `analysis.py` → `make_chart.py` → `build_report.py`")
w("- 비용: **편도 9bp(시장가)** 기본, 그리드 지정가 체결은 **편도 4bp** 기본(9bp 감도 병기). 1시간봉 OHLC 경로로 체결 시뮬레이션.")
w("")
w("---")
w("")
w("## 0. 결론 요약")
w("")
w(f"**세 전략군(그리드·역추세·빗각) 전부, 전기간(2017~2026)과 후반기(2022~2026)에서 V7(E1) 17시 마감을 동시에 이긴 변형은 0개다.** "
  f"(총 {results['meta']['variants_tested']['total']}개 변형 탐색: 그리드 144 · 역추세 96 · 빗각 216)")
w("")
w("1. **① 전략군별 최고 성과** (전기간, 편도 9bp — 그리드는 지정가 4bp 기준):")
w("")
w("| 전략군 | 최고 변형 | CAGR | 누적수익 | MDD | Calmar | Sharpe | 거래수 | 승률 | 후반기(2022~26) CAGR |")
w("|---|---|---:|---:|---:|---:|---:|---:|---:|---:|")
w(f"| 그리드 | 365일 박스 K10 · 돌파시 재설정 · 손절없음 (Calmar 최고는 −3% 손절: 20.07%·MDD 45.97%·0.44) | **21.04%** | ×{feat['wide365_K10_breakout_nostop_lim4']['final']:.2f} | 51.60% | 0.41 | {feat['wide365_K10_breakout_nostop_lim4']['sharpe']} | 70 | 77.1% | 2.44% |")
w(f"| 그리드(롤링 박스 최고) | 60일 박스 K10 · 돌파시 재설정 · 손절없음 | 10.75% | ×{feat['roll60_K10_breakout_nostop_lim4']['final']:.2f} | 73.40% | 0.15 | {feat['roll60_K10_breakout_nostop_lim4']['sharpe']} | 510 | 67.5% | −3.47% |")
w(f"| 역추세 | 60일 돈치안 하단 터치 매수 · 중앙선 매도 · 손절3% | **14.90%** | ×{feat['donch60_tol0_mid_stop3_touch']['final']:.2f} | 44.20% | 0.34 | {feat['donch60_tol0_mid_stop3_touch']['sharpe']} | 90 | 15.6% | −0.42% |")
w(f"| 빗각 A | 저항 빗각 상향 돌파 매수 → 지지 빗각 이탈 매도 · 손절8% (w3·M8) | **65.73%** | ×{feat['tlA_support_w3_M8_stop8_buf0']['final']:.2f} | 53.38% | **1.23** | {feat['tlA_support_w3_M8_stop8_buf0']['sharpe']} | 48 | 39.6% | 20.61% |")
w(f"| 빗각 B | 지지 빗각 터치 반등 매수(1% 근접) · 지지 이탈/손절4% 매도 (w3·M6) | **59.35%** | ×{feat['tlB_line_break_w3_M6_stop4_buf10']['final']:.2f} | **42.47%** | **1.40** | {feat['tlB_line_break_w3_M6_stop4_buf10']['sharpe']} | 80 | 21.2% | 14.79% |")
w(f"| **V7(E1) 17시 기준선** | SMA20> & RSI14>50 | **67.92%** | ×{V7['final']:.2f} | 61.44% | 1.11 | {V7['sharpe']} | 144 | 31.9% | **32.79%** |")
w(f"| Buy & Hold 기준선 | 2017-09-10 시가 매수 후 보유 | 19.11% | ×{BH['final']:.2f} | 93.69% | 0.20 | {BH['sharpe']} | 1 | — | −16.38% |")
w("")
w("   - **그리드·역추세는 V7은커녕 Buy & Hold(19.1%)도 겨우 넘거나(그리드 72개 중 6개, 최고 21.0%) 못 넘었다(역추세 0개). 후반기에는 사실상 수익이 0에 가깝다.** 자동 재설정 롤링 그리드(14/30/60일)는 전부 강세장에서 덜 실리고 약세장에서 100% 물려 있는 구조라 CAGR 10% 이하·MDD 45~95%.")
w("   - **빗각(자동 추세선)이 유일하게 V7과 전기간 성과가 비슷한 수준**(A 65.7%·Calmar 1.23 / B 59.4%·Calmar 1.40)까지 왔다. 다만 후반기 CAGR은 15~21%로 V7(32.8%)의 절반~2/3이고, 최고 수익 거래 1건을 빼면 CAGR이 44.8%·37.2%로 떨어진다. 부트스트랩 p=0.56·0.66으로 V7과의 차이는 통계적으로 구분되지 않는다.")
w("   - 그리드 최고(365일 넓은 박스, 7.5회/년 매도)는 **거래가 적어 9bp 비용에도 거의 같다**(K10 21.04% vs 21.04%, K20 20.96% vs 20.97%) — 비용 문제가 아니라 전략 구조의 문제. 그리드·역추세의 후반기(2022~26) 최고 CAGR은 6.3%·0.3%.")
w("")
w("2. **② 가짜 돌파 비율(1시간봉 종가가 끝선을 1~2% 뚫은 뒤 24시간 내 복귀):**")
w("   - **박스 끝선(14/30/60일)**: 1% 기준 상단 48.7%(353건 중 172건)·하단 48.9%(270건 중 132건), 2% 기준 40.4%·44.8% — **약 절반이 24시간 안에 되돌아온다.**")
w("   - **빗각 끝선(w3·M6)**: 1% 기준 저항 상향 39.5%(38건 중 15건)·지지 하향 43.6%(55건 중 24건), 2% 기준 36.4%·37.5%.")
w("   - → 박스 하단 이탈에 −3/−5% 손절을 걸면 '가짜 이탈'에 먼저 털리고, 그리드 수익의 대부분(체결의 65~78%가 익절)이 작은 익절인데 반대쪽 꼬리 위험은 그대로 남는다.")
w("")
w("3. **③ 한 방에 박살 나는 실제 사례**:")
w("   - **그리드 물타기형(14일 박스 K10, 손절 없음)**: 2018-02-01 → 2020-03-16 **−93.9%** (거래를 다시 늘리느라 2년 넘게 회복 못 함; 2018-02-06 하루 **−28.8%**, 2020-03-13 −25.6%). K20은 2018-02-01 → 2026-12-05 **−95.4%**.")
w("   - **역추세(20일 돈치안 하단 매수·중앙선 매도, 손절 없음)**: 2022-04-19 진입 2,892 → 2022-07-06 1,158 **−60.0%** 한 방에; 전기간 MDD 89.5%.")
w("   - **빗각 A(손절 없음)**: 2018-01-26 1,079.6 → 2018-03-16 591.4 **−45.3%**; MDD 79.3%.")
w("   - **손절을 넣어도**: 그리드 14일·손절3%의 최악 단일 스톱은 2017-09-15 **−13.6%**, 2021-05-19 **−11.9%** — 갭데이에는 −3%에서 안 끊기고 −12~14%로 밀린다. 30일·손절5%는 2024-08-05 **−11.2%**.")
w("")
w("4. **판단: 세 전략군 모두 현행 `V7(E1)`을 대체할 근거 없음.** 빗각 A/B는 '관찰 후보'로만 남긴다(후반기 열위·단일 거래 의존·다중검정). 그리드·역추세는 백테스트 성적 자체가 기준선(B&H) 미달이므로 제외.")
w("")
w("---")
w("")
w("## 1. 데이터 · 방법론")
w("")
w("### 1.1 공통")
w("- 일봉: 17:00 KST 마감(UTC 08:00). 24개 시간대 공통 완전일 3,357일 → 워밍업 20일 제외 **3,337일(2017-09-10 ~ 2026-12-23)**. V7 기준선·B&H 기준선을 같은 날짜 집합으로 재현: V7 CAGR 67.92%·MDD 61.44%·Calmar 1.11·승률 31.9%·144거래 (기존 연구와 소수점까지 일치).")
w("- 구간: 전기간(2017-09-10~2026-12-23) / 전반기 IS(2017-09-10~2021-12-31) / 후반기 OOS(2022-01-01~2026-12-23) / ETF(2024-01-01~2026-12-23).")
w("- 평가: CAGR = 최종 자본^(1/연수)−1, MDD = 일별 종가 평가 자본 기준 최대 낙폭, Calmar = CAGR/MDD, Sharpe = 일별 수익률×√365. 일봉 신호는 t일 종가 → t+1일 시가 체결, 당일 재진입 금지, 롱온리·현금.")
w("- 그리드·터치 진입·손절은 1시간봉 OHLC로 체결: 양봉은 O→L→H→C, 음봉은 O→H→L→C 경로를 가정(시간 내 고·저 순서 불명에 대한 표준적 가정). 전날 종가→당일 시가 갭은 단조 이동으로 처리.")
w("- 거래 승률: ① 일봉 전략 = 진입~청산 1건의 순수익(비용 후)>0 비율, ② 그리드 = 매도 체결 1건의 평균단가 대비 순수익(왕복비용 차감)>0 비율.")
w("")
w("### 1.2 그리드 모델 (`grid.py`)")
w("- 박스: 최근 N일 고·저점. 재설정 정책 2종 — `daily`(매일 17시 종가에 최근 N일 박스로 재설정·목표 보유로 리밸런싱) / `breakout`(박스 고정, 일봉 종가가 박스를 벗어나면 그날 종가에 최근 N일 박스로 재설정·리밸런싱).")
w("  - `roll`(N=14/30/60, 선형 등간격) / `wide365`(최근 365일, 로그 등간격 10·20칸) / `expand`(상장 이후 확장 고·저점, 로그 등간격 10·20칸)")
w("- K칸 = K개 페어(매수선 L[i] → 매도선 L[i+1]). 보유 유닛 h(0..K) 상태에서 다음 매수선 L[K−h−1], 다음 매도선 L[K−h+1].")
w("- 박스 재설정 시 목표 보유 h* = K−1−j (j = 종가가 속한 칸; 박스 위면 0, 아래면 K) 로 종가 리밸런싱(시장가 9bp). 유닛 크기 = 재설정 시점 자본/K. 일중 지정가 체결 4bp.")
w("- 손절형: 시간봉 저가가 `박스 하단×(1−s)` (s=3%/5%/10%)에 닿으면 전량 손절(스톱가 체결, 시장가 9bp) 후 정지. 이후 일봉 종가가 '손절 당시 박스 하단'을 회복하면 그 종가에 새 박스로 재가동.")
w("- 거래수는 그리드 지정가 매도 왕복(+리밸런싱 매도) 건수. '익절 빈도(며칠에 한 번)' = 365.25×연수 ÷ (그리드 매도+리밸런싱 매도 중 수익 체결 건수).")
w("")
w("### 1.3 역추세 모델 (`reversion.py`)")
w("- t일 종가 기준 채널: `lower[t]=min(low[t−N..t−1])`, `upper[t]=max(high[t−N..t−1])`, `mid=(lower+upper)/2` (N=20/30/60; 초기 N일 미만은 있는 만큼).")
w("- 진입: 종가 ≤ lower×(1+tol) (tol=0 또는 +2%) → 다음날 시가 매수(9bp). `touch`형은 t일 저가가 lower×(1+tol)에 닿으면 지정가 4bp 체결.")
w("- 청산: 종가 ≥ mid 또는 upper → 다음날 시가 매도(9bp). 손절: 진입가×(1−3/5/8%), 시간봉 저가 도달 시 9bp. 청산 당일 재진입 금지.")
w("")
w("### 1.4 자동 빗각 모델 (`trendline.py`)")
w("- 스윙 피벗: 고점 i = high[i]가 [i−w, i+w] 창 최대(좌측에 같거나 큰 값 없음), 저점 동일. 피벗은 **i+w 시점에 확정** → t시점에는 i ≤ t−w 인 피벗만 사용(룩어헤드 0). w=3/5.")
w("- 빗각 후보: 최근 M개(4/6/8) 확정 피벗 중 두 개 (a<b)를 이은 직선. 저항 빗각 = 고점 2개·우하향·a 이후 t−1일까지 고가가 선을 0.2% 넘게 뚫은 적 없음. 지지 빗각 = 저점 2개·우상향·저가가 0.2% 넘게 뚫은 적 없음. 유효 후보 중 가장 최근 피벗 쌍 선택, t일 종가까지 연장.")
w("- (A) 저항 빗각 상향 돌파(종가 > 선×(1+buf)) 매수 → 지지 빗각 이탈(종가 < 선) 매도. `support_failed`형은 진입 시 뚫은 저항선 아래로 되돌아가면(가짜 돌파) 청산. 손절 −5/−8% 병기.")
w("- (B) 지지 빗각 터치 후 종가가 선 위(저가 ≤ 선×(1+buf) & 종가 > 선) 매수 → 저항 빗각 도달 매도(`resistance`) 또는 지지 빗각 이탈 매도(`line_break`), 손절 −2/−4%. buf=0/0.5/1%.")
w("- 빗각 유효 일수: w3·M6 기준 저항 49.6%·지지 62.7%의 날(오류 아님 — 추세선이 걸려 있는 시간 비율). 피벗 고점 320개·저점 354개(w3).")
w("")
w("---")
w("")
w("## 2. 기준선 (같은 3,337일)")
w("")
w("| 기준선 | CAGR | 누적수익 | MDD | Calmar | Sharpe | 거래수 | 승률 | 전반기 CAGR | 후반기 CAGR | ETF CAGR |")
w("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
w(f"| Buy & Hold | 19.11% | +407.22% | 93.69% | 0.20 | 0.65 | 1 | — | 79.27% | −16.38% | −12.77% |")
w(f"| **V7(E1) 17시** | **67.92%** | +12,200.13% | 61.44% | 1.11 | 1.22 | 144 | 31.9% | 120.30% | 32.79% | 43.66% |")
w("")
w("V7 연도별: " + " · ".join(f"{y} {v:+.1f}%" for y, v in V7["yearly"].items()))
w("")
w("B&H 연도별: " + " · ".join(f"{y} {v:+.1f}%" for y, v in BH["yearly"].items()))
w("")
w("---")
w("")
w("## 3. 그리드 (박스권 그리드 봇) — 144개 변형")
w("")
w("### 3.1 요약 통계")
w("")
s = A["sweep_summary"]
w("| 구분 | 변형 수 | 중앙 CAGR | 최고 CAGR | 최저 | V7 초과 | B&H 초과 | 최고 Calmar | 최고 후반기 CAGR |")
w("|---|---:|---:|---:|---:|---:|---:|---:|---:|")
for key, label in (("grid_lim4", "그리드 지정가 4bp"), ("grid_mkt9", "그리드 시장가 9bp")):
    x = s[key]
    w(f"| {label} | {x['n']} | {x['median_cagr_pct']}% | {x['max_cagr_pct']}% | {x['min_cagr_pct']}% | {x['n_beat_v7_full']} | {x['n_beat_bh_full']} | {x['max_calmar']} | {x['max_oos_cagr_pct']}% |")
w("")
w("- 지정가 4bp와 시장가 9bp의 최고 CAGR이 사실상 같다(K10 21.04% vs 21.04%, K20 20.97% vs 20.96%) — 거래가 적은 넓은 박스에서 비용 차이가 거의 영향 없음. 아래는 모두 지정가 4bp.")
w("")
w("### 3.2 대표 변형 (그리드, 지정가 4bp)")
w("")
w("| 변형 | CAGR | MDD | Calmar | 전반기 | 후반기 | 거래(매도) | 승률 | 익절 빈도(일/회) | 최악 단일 매도 | 스톱 횟수 | 최악 스톱 |")
w("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
grid_show = ["wide365_K10_breakout_stop3_lim4", "wide365_K10_breakout_nostop_lim4", "wide365_K20_breakout_nostop_lim4",
             "expand_K20_nostop_lim4", "expand_K10_nostop_lim4", "roll60_K10_breakout_nostop_lim4",
             "roll30_K10_breakout_stop5_lim4", "roll30_K10_breakout_nostop_lim4", "roll14_K10_daily_stop3_lim4",
             "roll14_K10_daily_nostop_lim4", "roll14_K20_daily_nostop_lim4", "roll30_K10_daily_nostop_lim4",
             "wide365_K10_daily_nostop_lim4"]
for vid in grid_show:
    r = g_lim[vid]
    w(f"| {vid.replace('_lim4','')} | {r['cagr_pct']:.2f}% | {r['mdd_pct']:.2f}% | {r['calmar']:.2f} | {r['is_cagr_pct']:.2f}% | {r['oos_cagr_pct']:.2f}% | "
      f"{r['grid_sells']} | {r['grid_sell_win_rate_pct']}% | {r['days_per_profit_take']} | {r['worst_sell_pct']}% | {r['stop_events']} | {r['stop_worst_pct'] if r['stop_worst_pct'] is not None else '—'}{'%' if r['stop_worst_pct'] is not None else ''} |")
w("")
w("- **몇 시에 몇 번 익절?**: 14일·10칸 daily은 3.3일에 한 번(그리드 매도 1,020회+리밸런싱 매도 439회 = 9.28년 약 145회/년), 30일·10칸 breakout은 5.0~7.5일에 한 번, 60일은 10일, 365일 넓은 박스는 **64일에 한 번**(68회, 평균단가 대비 평균 +49%). 20칸은 칸이 좁아 14일 기준 0.35일에 한 번(15,349회)으로 폭망 — \"칸을 잘게 쪼갤수록 승률은 높아 보이지만 비용·꼬리에 잠식\".")
w("- **익절 빈도는 높은데 CAGR이 낮다**: 매도 승률은 65~78%로 높지만, 한 번 크게 깨질 때(박스 하단 이탈 후 추세 하락) 그동안의 소액 익절을 전부 토해낸다.")
w("")
w("### 3.3 손절 없는 물타기형 vs 박스 하단 이탈 손절형")
w("")
w("| 박스·정책 (K=10) | 손절 없음 CAGR · MDD | −3% 손절 | −5% 손절 | −10% 손절 | 스톱 횟수(3/5/10%) |")
w("|---|---|---|---|---|---|")
for base in ["roll14_K10_daily", "roll14_K10_breakout", "roll30_K10_daily", "roll30_K10_breakout",
             "roll60_K10_daily", "roll60_K10_breakout", "wide365_K10_daily", "wide365_K10_breakout"]:
    cells = []
    for st in (None, 0.03, 0.05, 0.10):
        vid = f"{base}_{'nostop' if st is None else 'stop' + str(int(st*100))}_lim4"
        r = g_lim[vid]
        cells.append(f"{r['cagr_pct']:.2f}% · {r['mdd_pct']:.2f}%")
    sts = [g_lim[f"{base}_stop{int(x*100)}_lim4"]["stop_events"] for x in (0.03, 0.05, 0.10)]
    w(f"| {base} | " + " | ".join(cells) + f" | {sts[0]}/{sts[1]}/{sts[2]} |")
w("")
w("- **손절은 MDD를 크게 줄이지만 CAGR을 올리지는 못한다.** 예: 14일 daily 10칸은 손절 없음 CAGR −15.8%·MDD 93.9% → −3% 손절 시 CAGR 3.5%·MDD 45.2%(스톱 25회, 최악 −13.6%). 30일 breakout은 6.03%·79.6% → −5% 손절 4.88%·51.5%(스톱 13회, 최악 −11.2%).")
w("- **손절 없는 물타기형의 '한 방'**: 2018년 하락에서 14일 daily 그리드는 2018-02-01 고점 → 2020-03-16까지 **−93.9%** (2018-02-06 하루 −28.8%). 30일 daily −90.3%, 14일 K20 −95.4%. 그리드는 하락 중에 계속 매수해 100% 물린 뒤 계속 보유 — 사실상 '고점 대비 −90%'를 견디는 구조.")
w("- **손절이 잘 듣는 경우도 있다**: wide365 breakout은 스톱이 1회(2018-11-20, −1.9%)뿐이지만 MDD를 51.6→46.0%로 줄였다. 다만 CAGR 21.0→20.1%.")
w("")
w("### 3.4 왜 부진한가")
w("- 자동 재설정 박스(롤링 N일)는 **가격이 박스 위쪽이면 보유가 1/K(≈10%)까지 줄고, 아래쪽이면 K/K(100%)까지 늘어난다** — 상승 추세에서 덜 실리고 하락 추세에서 100% 물리는 비대칭. ETH 이력에서 추세가 길게 이어지는 구간(2017·2020~21·2025~26)에서 이 구조가 결정적으로 손해.")
w("- 2018년 −79%(14일 daily K10), 2022년 −60%, 2026년 −44% — ETH가 하락한 해에는 B&H보다 더 나빴고, 오른 해에는 1/3~1/2만 따라갔다.")
w("- 365일 넓은 박스(로그 등간격 10칸, breakout)는 9.28년간 재설정 7회·매도 70회의 '사실상 큰 박스 분할매수' — CAGR 21.0%·MDD 51.6%로 B&H(19.1%·93.7%)보다 위험은 낮지만 V7(67.9%)과는 격차.")
w("")
w("---")
w("")
w("## 4. 박스 하단 매수·상단 매도 (돈치안 역추세) — 96개 변형")
w("")
x = s["reversion"]
w(f"- 전수 96개: 중앙 CAGR {x['median_cagr_pct']}%, 최고 {x['max_cagr_pct']}%, 최저 {x['min_cagr_pct']}%, **V7 초과 0개 · B&H 초과 0개**, 최고 Calmar {x['max_calmar']}, 최고 후반기 CAGR {x['max_oos_cagr_pct']}%.")
w("")
w("| 변형 | CAGR | MDD | Calmar | 전반기 | 후반기 | 거래수 | 승률 | 평균 보유 | 손절 청산 | 최악 단일 거래 |")
w("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
rev_show = ["donch60_tol0_mid_stop3_touch", "donch60_tol0_mid_stop5_touch", "donch60_tol2_mid_stop5_touch",
            "donch60_tol0_mid_nostop_touch", "donch20_tol0_mid_stop8_close", "donch20_tol2_mid_nostop_close",
            "donch20_tol2_mid_stop5_close", "donch60_tol2_mid_nostop_close"]
for vid in rev_show:
    r = rev_rows[vid]
    w(f"| {vid} | {r['cagr_pct']:.2f}% | {r['mdd_pct']:.2f}% | {r['calmar']:.2f} | {r['is_cagr_pct']:.2f}% | {r['oos_cagr_pct']:.2f}% | "
      f"{r['trades']} | {r['win_rate_pct']}% | {r['avg_hold_days']}일 | {r['stop_exits']} | {r['worst_trade_pct']}% |")
w("")
w("- **최고는 60일·하한 정확 터치·중앙선 매도·−3% 손절(`touch`) 14.90%** — 전반기 35.6%의 수익이 전부이고 후반기 −0.4%. 승률 15.6%(−3% 손절 76회)로 '소액 손절 다수 + 가끔 큰 반등' 구조.")
w("- **손절 없는 역추세의 '한 방'**: 20일 돈치안 하단 매수·중앙선 매도(손절 없음)는 2022-04-19 2,892에 매수 → 2022-07-06 1,158에 청산 **−60.0%** (78일 보유). MDD 89.5%, 평균 손실 −18.5%·평균 이익 +10.1%로 손익비 0.55 — 승률 63.9%여도 PF 0.97로 돈을 못 번다. 2018-11-17→2018-12-22 −37.9%, 2018-03-08→2018-04-14 −35.1%.")
w("- 손절을 넣으면(3~8%) MDD는 44~58%로 줄지만 승률이 15~24%까지 떨어지고 후반기 성적이 더 나빠진다(최고 −0.4%). **역추세 자체가 ETH에서 엣지 없음** — V7 같은 추세추종과 정반대 성격.")
w("")
w("---")
w("")
w("## 5. 자동 빗각(추세선) 매매 — 216개 변형")
w("")
sA, sB = s["trendline_A"], s["trendline_B"]
w("| 구분 | 변형 수 | 중앙 CAGR | 최고 CAGR | 최저 | V7 초과 | B&H 초과 | 최고 Calmar | 최고 후반기 CAGR |")
w("|---|---:|---:|---:|---:|---:|---:|---:|---:|")
w(f"| 빗각 A (저항 돌파 매수) | {sA['n']} | {sA['median_cagr_pct']}% | {sA['max_cagr_pct']}% | {sA['min_cagr_pct']}% | {sA['n_beat_v7_full']} | {sA['n_beat_bh_full']} | {sA['max_calmar']} | {sA['max_oos_cagr_pct']}% |")
w(f"| 빗각 B (지지 터치 반등) | {sB['n']} | {sB['median_cagr_pct']}% | {sB['max_cagr_pct']}% | {sB['min_cagr_pct']}% | {sB['n_beat_v7_full']} | {sB['n_beat_bh_full']} | {sB['max_calmar']} | {sB['max_oos_cagr_pct']}% |")
w("")
w("### 5.1 상위 변형")
w("")
w("| 변형 | CAGR | MDD | Calmar | Sharpe | 전반기 | 후반기 | ETF | 거래수 | 승률 | 평균 보유 | PF | 최악 단일 거래 |")
w("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
tl_show = ["tlA_support_w3_M8_stop8_buf0", "tlA_support_w3_M6_stop8_buf0", "tlA_support_w3_M6_nostop_buf5",
           "tlA_support_failed_w3_M6_stop8_buf5", "tlB_line_break_w3_M6_stop4_buf10",
           "tlB_line_break_w3_M6_stop4_buf5", "tlB_line_break_w5_M8_stop4_buf5", "tlB_resistance_w3_M6_stop2_buf0"]
for vid in tl_show:
    r = tl_rows[vid]
    w(f"| {vid} | {r['cagr_pct']:.2f}% | {r['mdd_pct']:.2f}% | {r['calmar']:.2f} | {r['sharpe']:.2f} | {r['is_cagr_pct']:.2f}% | "
      f"{r['oos_cagr_pct']:.2f}% | {r['etf_cagr_pct']:.2f}% | {r['trades']} | {r['win_rate_pct']}% | {r['avg_hold_days']}일 | "
      f"{r['profit_factor']} | {r['worst_trade_pct']}% |")
w("")
w("- **빗각 A 최고: `tlA_support_w3_M8_stop8_buf0` — CAGR 65.73%, MDD 53.38%, Calmar 1.23, 48거래, 승률 39.6%, PF 4.94.** 저항 빗각 돌파 매수 → 지지 빗각 이탈 매도, −8% 손절(손절 23회·신호 청산 25회).")
w("- **빗각 B 최고: `tlB_line_break_w3_M6_stop4_buf10` — CAGR 59.35%, MDD 42.47%, Calmar 1.40, 80거래, 승률 21.2%, PF 4.03.** 지지 빗각 1% 근접 터치 후 반등 매수, 지지 이탈/손절 −4% 매도(손절 55회).")
w("- **손절 유무의 차이**: 빗각 A를 손절 없이 쓰면(`nostop`) CAGR 57.6%·MDD 79.3%·최악 −45.3%; −8% 손절을 걸면 65.7%·53.4%·최악 −8.2%로 위험만 크게 줄고 수익은 오히려 늘었다. 빗각 B는 −2% 손절이면 최고 38.9%(승률 14.1%)로 −4% 손절(59.4%)보다 수익이 낮다 — −4%가 최적.")
w("- **파라미터 이웃 안정성**: A 최고의 이웃 8개(w=3·support·stop 8% 고정, M·buf 변화) 중 V7 전기간 초과 0개, 중앙 CAGR 53.7%·중앙 Calmar 0.89. B 최고의 이웃 8개 중앙 CAGR 41.3%·중앙 Calmar 0.89. → '최고점'은 특정 파라미터의 절정이며 이웃도 V7에는 못 미친다.")
w("- B의 'resistance(저항 도달 매도)' 방식은 수익이 안 났다(최고 7.35%) — 상승 추세에서 저항선까지 오래 걸리고, −2% 손절에 계속 털림. **지지선 이탈(또는 손절)로 끊고 다시 거는 편이 낫다.**")
w("")
w("### 5.2 빗각 A/B vs V7 — 검증")
w("")
w("| 후보 | V7 대비 연율 로그수익 차이 | 95% CI | 블록 부트스트랩 p | 최고 거래 1건 제거 후 CAGR | MDD |")
w("|---|---:|---:|---:|---:|---:|")
val = A["validation"]
for vid in ["tlA_support_w3_M8_stop8_buf0", "tlA_support_w3_M6_nostop_buf5", "tlB_line_break_w3_M6_stop4_buf10", "tlB_line_break_w5_M8_stop4_buf5"]:
    b = val[vid]["bootstrap_vs_v7"]
    rm = val[vid]["remove_best_trade"]
    w(f"| {vid} | {b['ann_logret_diff_pct']:+.2f}%p | {b['ci95_low_pct']:+.1f} ~ {b['ci95_high_pct']:+.1f}%p | {b['p_value']:.2f} | {rm['cagr_without_best']:.2f}% (최고 거래 {rm['best_trade_pct']:+.1f}%) | {rm['mdd_without_best']:.2f}% |")
rmv7 = val["v7_remove_best_trade"]
w(f"| **V7(E1) 기준** | — | — | — | {rmv7['cagr_without_best']:.2f}% (최고 거래 {rmv7['best_trade_pct']:+.1f}%) | {rmv7['mdd_without_best']:.2f}% |")
w("")
w("- 빗각 A/B 최고 후보 모두 일평균 로그수익 차이는 V7 대비 음수이고, 30일 원형 블록 부트스트랩(3,000회)에서 p=0.56~0.70 — **V7과 통계적으로 구분되지 않는다(초과도 아니고, V7이 확실히 낫다고도 못 한다).**")
w("- **최고 수익 거래 1건 의존**: ① 빗각 A 최고는 2020-10-11 → 2021-02-02 **+250.6%** 한 거래를 빼면 CAGR 65.7→44.8%·MDD 53.4→73.7%. ② 빗각 B 최고는 2017-11-03 → 2018-01-17 **+302.7%** 한 거래를 빼면 59.4→37.2%·MDD 42.5→82.3%. V7도 최고 거래(+75.6%, 2020-12-28→2021-01-23) 제거 시 67.9→58.0%지만 MDD는 그대로다.")
w("- **빗각 후보는 '한 방'이 V7보다 훨씬 크다**(+250~303% vs +76%) — 엣지가 소수 대형 추세에 집중돼 있고, 그런 구간이 다시 오지 않으면 성적이 반토막 난다는 뜻.")
w("")
w("---")
w("")
w("## 6. 가짜 돌파 계측 (1시간봉)")
w("")
w("**정의**: 1시간봉 종가가 끝선을 p(1% 또는 2%) 이상 넘어 처음 마감(직전 시간봉 종가는 안쪽) → 이후 24개 시간봉 종가 중 하나라도 끝선 안쪽으로 복귀하면 '가짜'. 박스는 t일까지 최근 N일 고·저점을 t+1일 시간봉에 적용, 빗각은 t일 종가 시점의 선을 시간 단위로 연장.")
w("")
w("| 대상 | 기준 | 상향/상단 돌파 (건) | 그중 가짜 | 비율 | 24h 후 평균 수익 | 하향/하단 이탈 (건) | 그중 가짜 | 비율 | 24h 후 평균 수익 |")
w("|---|---|---:|---:|---:|---:|---:|---:|---:|---:|")
for N in (14, 30, 60):
    for p in (1, 2):
        r = FB["box"][f"N{N}_p{p}"]
        up, dn = r["up"], r["down"]
        w(f"| 박스 {N}일 | {p}% | {up['events']} | {up['fakes']} | **{up['fake_pct']}%** | {up['fwd24_mean_pct']:+.2f}% | {dn['events']} | {dn['fakes']} | **{dn['fake_pct']}%** | {dn['fwd24_mean_pct']:+.2f}% |")
for key, lab in (("w3_M6_p1", "빗각 w3·M6 · 1%"), ("w3_M6_p2", "빗각 w3·M6 · 2%"), ("w5_M6_p1", "빗각 w5·M6 · 1%"), ("w5_M6_p2", "빗각 w5·M6 · 2%")):
    r = FB["trendline"][key]
    up, dn = r["up"], r["down"]
    w(f"| {lab} | — | {up['events']} | {up['fakes']} | **{up['fake_pct']}%** | {up['fwd24_mean_pct']:+.2f}% | {dn['events']} | {dn['fakes']} | **{dn['fake_pct']}%** | {dn['fwd24_mean_pct']:+.2f}% |")
w("")
w("- **박스 끝선**: 1% 기준 상단 48.7%(353건 중 172건)·하단 48.9%(270건 중 132건)가 24시간 안에 되돌아온다. 2% 기준으로도 40.4%·44.8% — 기준을 높여도 5건 중 2건은 가짜.")
w("- **빗각 끝선**: 1% 기준 저항 상향 39.5%(38건)·지지 하향 43.6%(55건); 2% 기준 36.4%·37.5%.")
w("- 24시간 후 평균 수익은 상향 돌파 쪽이 +1.4~+2.4%로 양수 — 가짜가 절반이어도 추세 쪽 돌파는 평균적으로 약간 더 간다(분포가 오른쪽으로 꼬리). 그래서 '돌파 추세추종(빗각 A)'은 살아남고 '이탈에 손절 거는 그리드/역추세'는 가짜에 털린다.")
w("- 즉 **박스 하단 −3/−5/−10% 손절은 '박스 하단 이탈의 약 절반이 24시간 내 회복'이라는 사실 위에서 작동**한다 — 손절이 추세 하락은 줄이지만(14일·10칸: CAGR −15.8%·MDD 93.9% → 3.5%·45.2%), 잦은 가짜 이탈에 스톱 비용을 계속 낸다(14일·3% 손절 25회, 최악 −13.6%).")
w("")
w("---")
w("")
w("## 7. '한 방에 박살' 실제 사례")
w("")
w("### 7.1 ETH 급락일 (평가 구간, 일봉 종가 기준 — 백테스트 전략이 마주한 최악의 날)")
w("")
w("| 날짜 | 일일 하락 | 고가 → 저가 |")
w("|---|---:|---:|")
for x in A["eth_worst_days"][:10]:
    w(f"| {x['date']} | {x['daily_ret_pct']}% | {x['high']:,.0f} → {x['low']:,.0f} |")
w("")
w("### 7.2 전략별 최대 피해")
w("")
w("| 전략 | 최대 낙폭 사례 | 손실폭 | 비고 |")
w("|---|---|---:|---|")
for vid, lab in [("roll14_K10_daily_nostop_lim4", "그리드 14일·K10·손절없음(물타기)"),
                 ("roll14_K20_daily_nostop_lim4", "그리드 14일·K20·손절없음"),
                 ("roll30_K10_daily_nostop_lim4", "그리드 30일·K10·손절없음(daily)"),
                 ("roll30_K10_breakout_nostop_lim4", "그리드 30일·K10·손절없음(breakout)"),
                 ("roll14_K10_daily_stop3_lim4", "그리드 14일·K10·−3% 손절"),
                 ("roll30_K10_breakout_stop5_lim4", "그리드 30일·K10·−5% 손절(breakout)"),
                 ("donch20_tol2_mid_nostop_close", "역추세 20일·중앙선·손절없음"),
                 ("donch60_tol0_mid_stop3_touch", "역추세 60일·손절3%(최고)"),
                 ("tlA_support_w3_M6_nostop_buf5", "빗각 A·손절없음"),
                 ("tlA_support_w3_M8_stop8_buf0", "빗각 A 최고(−8% 손절)"),
                 ("tlB_line_break_w3_M6_stop4_buf10", "빗각 B 최고(−4% 손절)")]:
    f = feat.get(vid, {})
    dd = f.get("dd_episodes", [])
    if dd:
        d0 = dd[0]
        extra = f"회복 {d0['recovery']} (고점 후 {d0['days']}일)" if d0.get("recovery") else f"데이터 끝까지 미회복 ({d0['days']}일)"
        w(f"| {lab} | {d0['peak']} → {d0['trough']} | **−{d0['depth_pct']}%** | {extra} |")
w("")
w("**단일 사건·단일 거래 사례**:")
w("- **그리드 물타기(14일 daily, K10, 손절없음)**: 2018-02-06 하루 **−28.8%**; 2020-03-13 **−25.6%**; 2025-04-07 −18.4%; 2024-08-05 −18.4%; 2018-09-06 −16.9%. 전기간 −15.8% CAGR로 **원금의 1/5 수준까지 잠식**.")
w("- **역추세(20일, 손절없음)**: 2022-04-19 2,892 → 2022-07-06 1,158 **−60.0%**; 2018-11-17 → 2018-12-22 −37.9%; 2018-03-08 → 2018-04-14 −35.1%.")
w("- **빗각 A(손절없음)**: 2018-01-26 1,079.6 → 2018-03-16 591.4 **−45.3%**; 2019-01-03 → 2019-01-29 −25.6%; 2018-09-03 → 2018-09-07 −23.5%.")
w("- **손절형의 최악 단일 스톱**: 그리드 14일·−3% → 2017-09-15 **−13.6%** (당일 −18.8% 급락에 스톱가가 미끄러짐), 2021-05-19 **−11.9%**. 그리드 30일·−5% → 2024-08-05 **−11.2%**, 2025-02-03 −10.2%. → 스톱가보다 갭이 크면 −3%가 −12~14%로 체결.")
w("- **빗각 A 최고(−8% 손절)의 최악 거래**: 2019-01-03 → 2019-01-11 −8.17%; 2019-02-19 → 2019-03-04 −8.17%; 2019-09-09 → 2019-09-25 −8.17% (돌파 후 되꺾임 = 가짜 돌파 스톱).")
w("- **빗각 B 최고(−4% 손절)의 최악 거래**: 2019-08-12 → 2019-08-17 **−13.78%** (갭 하락으로 −4% 스톱을 건너뜀).")
w("")
w("---")
w("")
w("## 8. 과최적화·검증 정리")
w("")
w("- **탐색 규모 = 456개 변형**(그리드 144 = 지정가·시장가 각 72, 역추세 96, 빗각 216). 이 중 V7 전기간 CAGR(67.92%)을 넘은 것은 **0개**, V7 Calmar(1.11)를 넘은 것은 빗각 A 2개·빗각 B 4개뿐.")
w("- **후반기(2022~2026)**: V7 32.79%를 넘은 변형은 전 456개 중 **0개**. 최고 후반기 CAGR은 빗각 B `tlB_line_break_w5_M8_stop4_buf5`의 29.33%.")
w("- **IS→OOS 붕괴**: 빗각 A 최고 139.3% → 20.6%, 빗각 B 최고 132.8% → 14.8%. 그리드·역추세 최고도 전반기 35~47% → 후반기 −0.4~+2.4%. 전반기(2017~21)의 초고수익은 대부분 2017·2020·2021의 추세장에서 나왔다.")
w("- **블록 부트스트랩(30일 원형, 3,000회)**: 빗각 A 최고 vs V7 = −1.34%p/년 (CI −26.2~+20.9, p=0.56), 빗각 B 최고 = −5.32%p/년 (CI −32.2~+21.1, p=0.66), 그리드 최고 = −33.3%p/년 (p=0.98), 역추세 최고 = −38.6%p/년 (p=0.96). → 어떤 전략군도 V7을 통계적으로 이기지 못함.")
w("- **최고 거래 1건 제거**: 빗각 A 44.8%, 빗각 B 37.2%, V7 58.0%. 빗각 후보는 V7보다 단일 거래 의존도가 훨씬 높다.")
w("- **결론**: V7(E1) 17시 마감 유지. 빗각 A(저항 돌파+−8% 손절)·B(지지 터치+−4% 손절)는 '다른 성격의 후보'로 기록만 하고, 실전 교체·자금 배분 근거로는 부족하다(후반기 열위, 단일 거래 의존, 다중검정 456개 중 사후 선택).")
w("")
w("## 9. 방법론 한계")
w("- 일봉 신호는 17:00 KST 종가 → 다음날 시가 체결. 1시간봉 경로 가정(양봉 O→L→H→C, 음봉 O→H→L→C)은 같은 시간 안의 고·저 순서를 알 수 없어 표준적으로 쓰는 가정 — 그리드처럼 한 시간 안에 여러 칸을 오가는 경우 실제 체결과 차이가 날 수 있다(그리드 결과는 낙관적일 수 있음).")
w("- 그리드의 일별 리밸런싱(box 재설정 시 h*로 종가 리밸런싱, 시장가 9bp)과 유닛 크기(재설정 시점 자본/K 고정)는 하나의 모델링 선택이다. 다른 그리드 설계(고정 USDT 주문 크기, 무리밸런싱 등)에서는 수치가 달라질 수 있다.")
w("- 빗각 자동 작도는 피벗·위반 허용치(0.2%)·최근 M개 피벗 선택 등 구현 규칙에 의존한다. w=3/5·M=4/6/8·buf 3종으로 민감도를 확인했지만 다른 작도법(회귀선, 채널 등)은 다를 수 있다.")
w("- 데이터 구멍(2018~2023 바이낸스 점검) 때문에 빠진 날이 57일 있고, 그 사이 갭은 단조 이동으로 처리했다.")
w("")

open(HERE / "REPORT.md", "w").write("\n".join(L) + "\n")
print("saved REPORT.md", len(L), "lines")
