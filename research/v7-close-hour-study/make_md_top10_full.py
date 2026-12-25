"""Generate results/top10_full_history_hours.md from results/top10_full_history_hours.json."""
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
RES = HERE / "results"
J = json.load(open(RES / "top10_full_history_hours.json"))
M = J["meta"]
S = J["symbols"]
SM = J["summary"]
CB = J["combined_10_equal_weight"]
TOP10 = M["symbols"]
L = []
a = L.append


def f2(x):
    return f"{x:.2f}"


def pct(x):
    return f"{x:.2f}%"


# ---------------- header ----------------
a("# 📊 Top 10 전 종목 · 전 역사 V7(E1) 24개 마감 시간대 성적표 (상장 첫 봉 ~ 2026-12-23)\n")
a("- 작성: 2026-12-24")
a("- 대상: 미니앱 `자산 추세 시그널`(`mini-apps/crypto-v50/app.py` `TOP10_ASSETS`) 10종목 — "
  "BTC · ETH · XRP · SOL · DOGE · ADA · AVAX · LINK · TRX · BCH (바이낸스 현물 USDT 1시간봉)")
a("- 평가 기간: **종목별 상장 첫 봉 ~ 2026-12-23 (KST)** — 종목마다 시작일이 다르다(2017-08 ~ 2020-09 상장, 평가 6.19 ~ 9.28년)")
a("- 산출물: `results/top10_full_history_hours.json`, `results/top10_full_history_hours.md`")
a("- 데이터: 신규 5종목 `data/{SYM}_full_1h.csv.gz` (`collect_full5.py`), 기존 5종목 `data/{SYM}_1h.csv.gz`")
a("- 코드: `collect_full5.py` → `top10_full_history.py` → `make_md_top10_full.py`")
a("- 방법: `core.py`와 동일 — 24개 KST 마감 시각 일봉 재구성 + 24개 시각 공통 완전일 필터 + "
  "V7(E1)(`Close>SMA20 & RSI14>50`) + 편도 9bp + 워밍업 20일\n")

# ---------------- 0. summary ----------------
a("---\n\n## 0. 결론 요약 (먼저)\n")

# gather facts
bh = {s: S[s]["best_hour"] for s in TOP10}
h1 = SM["hour1_symbols"]
dist_txt = " · ".join(f"{int(h):02d}시 {', '.join(S[s]['name'] for s in v)}" for h, v in h1.items())
a(f"1. **10종목 전 역사 1등 시간대는 여전히 제각각이다 — 10종목이 7개의 서로 다른 시간대에 흩어졌다.** {dist_txt} "
  f"(17·20·22시는 2종목씩, 나머지 4개 시간대는 1종목씩). 10종목 모두 다른 시간대였던 것도 아니고, 한 시간대로 모인 것도 아니다. "
  f"10종목이 24개 시간대 중 1등을 무작위로 고르면 서로 다른 시간대 수 기대값은 {SM['random_distinct_expectation']}개(관측 {SM['distinct_best_hours']}개 이하일 확률 p={SM['distinct_le_7_random_p']})라 "
  f"겹침 정도도 우연 범위다.")
a(f"2. **현행 00시는 10종목 중 LINK 1종목에서만 1위**이고, 나머지는 SOL·DOGE 3위 · AVAX 4위 · BCH 6위 · XRP 7위 · ETH 9위 · TRX 11위 · ADA 14위 · BTC 18위다. "
  f"**09시는 BTC 2위·SOL 5위 말고는 중하위** — 10종목 평균 순위 {SM['mean_rank_by_hour']['9']}/24(24개 중 17번째). "
  f"**14시는 DOGE 1위·ADA 4위·ETH 8위·TRX 8위**로 중상위지만 BTC·SOL·AVAX는 16~17위, 평균 순위 {SM['mean_rank_by_hour']['14']}/24(10번째).")
mr = SM["mean_rank_by_hour"]
order = SM["mean_rank_order"]
a(f"3. **10종목 평균 순위(1등=1) 기준 상위 4개는 01시({mr['1']}) · 00시({mr['0']}) · 23시({mr['23']}) · 20시({mr['20']})**, "
  f"하위는 10시({mr['10']}) · 11시({mr['11']}) · 02시({mr['2']}) · 12시({mr['12']}) · 05시({mr['5']}). "
  f"종목 간 순위 일치도는 약하다: Kendall's W = {SM['kendall_w']} (p={SM['kendall_w_p']}, 'slight agreement'), "
  f"평균 pairwise Spearman {SM['pairwise_spearman_mean']} (45쌍 중 {SM['pairwise_spearman_pos']}쌍 양).")
a(f"4. **참고 — 10종목 1/10 균등 결합(공통 기간 {CB['hours']['0']['start']} ~ 2026-12-23, {CB['hours']['0']['years']}년)**: "
  f"1위 23시 {pct(CB['hours']['23']['cagr_pct'])}, 2위 14시 {pct(CB['hours']['14']['cagr_pct'])}, "
  f"3위 00시 {pct(CB['hours']['0']['cagr_pct'])} (MDD {pct(CB['hours']['0']['mdd_pct'])}·Calmar {CB['hours']['0']['calmar']} — 24개 중 최고), "
  f"09시 18위 {pct(CB['hours']['9']['cagr_pct'])}. "
  f"부트스트랩(30일 블록 5,000회): 23시 vs 00시 +{CB['bootstrap']['tests_vs_00']['23']['obs_diff_pp']}%p p={CB['bootstrap']['tests_vs_00']['23']['p_two_sided']} · "
  f"14시 vs 00시 +{CB['bootstrap']['tests_vs_00']['14']['obs_diff_pp']}%p p={CB['bootstrap']['tests_vs_00']['14']['p_two_sided']} · "
  f"09시 vs 00시 {CB['bootstrap']['tests_vs_00']['9']['obs_diff_pp']}%p p={CB['bootstrap']['tests_vs_00']['9']['p_two_sided']} · "
  f"사후 최고 시간대 White's Reality Check p={CB['bootstrap']['reality_check_p']} · "
  f"spread(최고−최저 CAGR) {CB['bootstrap']['spread_obs_pp']}%p vs 부트스트랩 중앙값 {CB['bootstrap']['spread_boot_median_pp']}%p (p={CB['bootstrap']['spread_p']}) → **전부 비유의**.")
a("5. **실전 결론: 현행 00시(KST) 유지.** 종목별로 1등 시간대가 7개로 갈리고, 평균 순위 1위인 01시조차 00시와 차이가 작으며, "
  "결합 1위 23시도 사후 선택 기준 비유의(Reality Check p=0.87)다. 24개 시간대 격차 자체가 표본변동 범위 안이다.\n")

# ---------------- 1. data & method ----------------
a("---\n\n## 1. 데이터와 방법\n")
a("### 1.1 유니버스와 데이터 (종목별 상장 첫 봉 ~ 2026-12-23 23:00 UTC)\n")
a("| 종목 | 1h 봉 수 | 데이터 시작(UTC) | 끝(UTC) | 구멍(결측시간) | 24시각 공통 완전일 | 평가 시작(KST) | 평가년수 |")
a("|---|---|---|---|---|---|---|---|")
for s in TOP10:
    d = S[s]
    a(f"| {d['name']} ({d['ko']}) | {d['n_bars']:,} | {d['data_start'][:16]} | {d['data_end'][:16]} | "
      f"{d['gaps']}개 ({d['missing_hours']}h) | {d['n_days']:,}일 ({d['first_day']}~{d['last_day']}) | "
      f"{d['eval_start']} | {d['years']:.2f}년 |")
a("")
a("- 기존 5종목(BTC·ETH·XRP·SOL·ADA)은 `data/{SYM}_1h.csv.gz` 전 역사 캐시 그대로. "
  "신규 5종목(DOGE·AVAX·LINK·TRX·BCH)은 `collect_full5.py`로 `data-api.binance.vision/api/v3/klines`에서 "
  "**`startTime=0`(상장 첫 봉)부터 2026-12-23 23:00 UTC까지** 1시간봉을 전 역사 수집해 `data/{SYM}_full_1h.csv.gz`에 저장.")
a("- 상장(첫 1h 봉) 날짜: BTC·ETH 2017-08-17 · XRP 2018-05-04 · TRX 2018-06-11 · ADA 2018-04-17 · LINK 2019-01-16 · "
  "DOGE 2019-07-05 · BCH 2019-11-28 · SOL 2020-08-11 · AVAX 2020-09-22 (바이낸스 현물 USDT 페어 기준; BCH는 BCHABC 폐지 후 재상장된 BCHUSDT 2019-11-28부터).")
a("- **완전일 공통 날짜 필터**: 각 종목에서 24개 마감 시각 모두 24봉이 다 있는 날짜의 교집합만 사용(바이낸스 점검 구멍이 있는 날 제외). "
  "지표는 `core.build_daily` → `core.features_from_daily` → `core.run_v7` → `core.metrics`를 그대로 호출.")
a("- **워밍업**: `core.run_v7` 기본값 `start=20` → 20일봉 이후 첫 거래일부터 평가(`eval_start`). 평가년수는 그 첫 평가일 ~ 2026-12-23.")
a(f"- **순위**: 전 역사 CAGR 내림차순 1~24위(동률이면 Calmar). Calmar 순위는 별도 열(`calmar_rank`)로 병기.\n")

a("### 1.2 검증\n")
a("- **기존 5종목 재현**: 같은 코드로 다시 계산한 BTC·ETH·XRP·SOL·ADA 24개 시간대의 CAGR·MDD·Calmar·총수익·거래수·승률·Sharpe가 "
  "`results/results.json` `scorecard`와 **120개(5종목×24시각) 전부 일치(불일치 0건)**.")
a("- **신규 5종목 데이터 정합성**: 1시간봉으로 복원한 09시 KST 일봉(UTC 00:00 마감)의 시가·고가·저가·종가가 "
  "바이낸스 공식 일봉(`interval=1d`) OHLC와 겹치는 모든 날짜에서 **100% 일치**: "
  "DOGE 2,710/2,710일 · AVAX 2,273/2,273일 · LINK 2,878/2,878일 · TRX 3,092/3,092일 · BCH 2,567/2,567일.")
a("- 데이터 끝은 10종목 모두 2026-12-23 23:00 UTC(1h 봉)로 동일.\n")

a("### 1.3 규칙 (기존 `core.py` 그대로)\n")
a("- 마감 시각 `H`(KST 00~23시)의 일봉 `D` = KST `(D−1) H:00` ~ `D H:00`의 24개 1시간봉. 종가 = `D H:00`에 마감한 봉의 종가, 신호 판정은 이 종가, 체결은 `D H:00`에 시작하는 봉의 시가.")
a("- **V7(E1)**: `state = Close > SMA20 AND RSI14(Wilder) > 50`. 직전 날 state가 참이고 무포지션이면 시가 전액 매수, 직전 날 state가 거짓이면 시가 전액 매도, 당일 재진입 금지, 마지막 날 종가 청산.")
a("- **비용**: 편도 9bp.\n")

# ---------------- 2. per-symbol best vs key hours ----------------
a("---\n\n## 2. 종목별 전 역사 1등 시간대 vs 00시 · 09시 · 14시\n")
a("| 종목 | 평가 시작일 (년수) | **1등 시각** | 1등 CAGR | 1등 MDD | 1등 Calmar | 00시 순위 · CAGR | 09시 순위 · CAGR | 14시 순위 · CAGR |")
a("|---|---|---|---|---|---|---|---|---|")
for s in TOP10:
    d = S[s]
    b = str(d["best_hour"])
    hb = d["hours"][b]
    def cell(k):
        h = d["hours"][k]
        return f"{h['rank']}위 · {pct(h['cagr_pct'])}"
    a(f"| {d['name']} ({d['ko']}) | {d['eval_start']} ({d['years']:.2f}년) | **{int(b):02d}시** | {pct(hb['cagr_pct'])} | {pct(hb['mdd_pct'])} | {hb['calmar']} | "
      f"{cell('0')} | {cell('9')} | {cell('14')} |")
a("")
a("### 2.1 같은 표 — MDD까지 (00·09·14시)\n")
a("| 종목 | 1등 시각 · CAGR / MDD / Calmar | 00시 CAGR / MDD / 순위 | 09시 CAGR / MDD / 순위 | 14시 CAGR / MDD / 순위 |")
a("|---|---|---|---|---|")
for s in TOP10:
    d = S[s]
    b = str(d["best_hour"]); hb = d["hours"][b]
    def cell2(k):
        h = d["hours"][k]
        return f"{pct(h['cagr_pct'])} / {pct(h['mdd_pct'])} / {h['rank']}위"
    a(f"| {d['name']} | {int(b):02d}시 · {pct(hb['cagr_pct'])} / {pct(hb['mdd_pct'])} / {hb['calmar']} | {cell2('0')} | {cell2('9')} | {cell2('14')} |")
a("")
a("### 2.2 참고: Calmar 1위 시간대는 CAGR 1위와 대체로 다르다\n")
a("| 종목 | CAGR 1위 | Calmar 1위 | 일치? |")
a("|---|---|---|---|")
for s in TOP10:
    d = S[s]
    b = str(d["best_hour"])
    bc = max(d["hours"], key=lambda h: d["hours"][h]["calmar"])
    a(f"| {d['name']} | {int(b):02d}시 (Calmar {d['hours'][b]['calmar']}) | {int(bc):02d}시 (Calmar {d['hours'][bc]['calmar']}, CAGR {pct(d['hours'][bc]['cagr_pct'])}) | {'일치' if b == bc else '다름'} |")
a("")

# ---------------- 3. distribution ----------------
a("---\n\n## 3. 10종목 전 역사 1등 시간대 분포 — 제각각인가, 겹치는가?\n")
a("| 1등 시간대(KST) | 1등 종목 | 종목 수 |")
a("|---|---|---|")
for h, v in h1.items():
    a(f"| {int(h):02d}시 | {', '.join(S[s]['name'] for s in v)} | {len(v)} |")
a("")
a(f"- 서로 다른 1등 시간대: **{SM['distinct_best_hours']}개** (24개 중). 최대 겹침은 2종목(17시 ETH·SOL, 20시 BTC·TRX, 22시 XRP·BCH). 3종목 이상이 같은 시간대를 1위로 뽑은 경우는 없다.")
a(f"- 무작위 기대: 10종목이 24개 시간대 중 1등을 균등 무작위로 고르면 서로 다른 시간대 수 기대 **{SM['random_distinct_expectation']}개**, "
  f"관측처럼 7개 이하일 확률 **p={SM['distinct_le_7_random_p']}** (시뮬레이션 100,000회) → 겹침은 우연 범위.\n")

a("### 3.1 24개 시간대별 — 1등 수 · Top3 수 · Top5 수 · 평균 순위\n")
a("| 시간대(KST) | 1등 수 | Top3 수 | Top5 수 | 10종목 평균 순위 | 중앙 순위 | 10종목 평균 CAGR |")
a("|---|---|---|---|---|---|---|")
for H in range(24):
    k = str(H)
    a(f"| {H:02d}시 | {len(h1.get(k, []))} | {SM['top3_counts'].get(k, 0)} | {SM['top5_counts'].get(k, 0)} | "
      f"{SM['mean_rank_by_hour'][k]} | {SM['median_rank_by_hour'][k]:.1f} | {SM['hour_cagr_profile'][k]['mean_cagr']:.2f}% |")
a("")
a("### 3.2 평균 순위 정렬 (1등=1, 낮을수록 좋음)\n")
a("| 순위 | 시간대(KST) | 평균 순위 |")
a("|---|---|---|")
for i, H in enumerate(order):
    a(f"| {i + 1} | {int(H):02d}시 | {mr[str(int(H))]} |")
a("")
a(f"- Kendall's W = **{SM['kendall_w']}** (p={SM['kendall_w_p']}) — 10종목 24개 시간대 순위를 하나의 완전순위로 본 일치도. 0이 아니지만 'slight agreement' 수준.")
a(f"- 종목 간 순위 상관(pairwise Spearman, 24개 시간대 CAGR): 평균 **{SM['pairwise_spearman_mean']}**, 45쌍 중 {SM['pairwise_spearman_pos']}쌍 양.\n")

# 3.3 comparison with the 2024~2026 ETF-era study
try:
    ETF = json.load(open(RES / "top10_2024_etf_era.json"))["summary"]["per_symbol_full"]
    a("### 3.3 직전 2024~2026(ETF 이후 3년) 연구와 비교\n")
    a("| 종목 | 2024~2026 1등 시간대 (CAGR) | 전 역사 1등 시간대 (CAGR) | 같은가 |")
    a("|---|---|---|---|")
    same = 0
    for s in TOP10:
        e = ETF[s]; b = S[s]["best_hour"]
        ok = int(e["best_hour"]) == b
        same += ok
        a(f"| {S[s]['name']} | {int(e['best_hour']):02d}시 ({e['best_cagr']:.2f}%) | {b:02d}시 ({S[s]['hours'][str(b)]['cagr_pct']:.2f}%) | {'일치' if ok else '다름'} |")
    a("")
    a(f"- 10종목 중 1등 시간대가 그대로인 종목은 **{same}종목**(ETH·SOL 17시, DOGE 14시)뿐이고 7종목은 바뀐다. "
      "2024~2026 결합 1위였던 14시는 전 역사 결합에서도 2위(1위 23시)다. "
      "3년 창에서 '오후 15시 전후'가 상위였던 결과(`top10_2024_etf_era.md`)는 전 역사에서는 종목별로 갈린다 — "
      f"BTC 14시 {S['BTCUSDT']['hours']['14']['rank']}위·15시 {S['BTCUSDT']['hours']['15']['rank']}위, ETH 14시 {S['ETHUSDT']['hours']['14']['rank']}위·15시 {S['ETHUSDT']['hours']['15']['rank']}위, "
      f"DOGE 14시 1위·15시 {S['DOGEUSDT']['hours']['15']['rank']}위.\n")
except Exception as exc:  # noqa
    print("skip etf comparison:", exc)

# ---------------- 4. full tables ----------------
a("---\n\n## 4. 종목별 24개 시간대 전체 성적표 (전 역사)\n")
a("각 표: 시간대(KST) · CAGR · 총수익 · MDD · Calmar · CAGR 순위 · Calmar 순위 · 거래 수 · 승률 · 노출(보유일 비율). 1등 시간대는 **굵게**.\n")
for s in TOP10:
    d = S[s]
    a(f"### {d['name']} ({d['ko']}) — {d['eval_start']}~{d['eval_end']} ({d['years']:.2f}년, {d['n_days']:,}일)\n")
    a("| 시각(KST) | CAGR | 총수익 | MDD | Calmar | 순위 | Calmar 순위 | 거래 | 승률 | 노출 |")
    a("|---|---|---|---|---|---|---|---|---|---|")
    for H in range(24):
        h = d["hours"][str(H)]
        nm = f"**{H:02d}시**" if str(H) == str(d["best_hour"]) else f"{H:02d}시"
        row = (f"| {nm} | {pct(h['cagr_pct'])} | {pct(h['total_return_pct'])} | {pct(h['mdd_pct'])} | {h['calmar']} | "
               f"{'**' + str(h['rank']) + '**' if str(H) == str(d['best_hour']) else h['rank']} | {h['calmar_rank']} | "
               f"{h['trades']} | {h['win_rate_pct']}% | {h['exposure_pct']}% |")
        a(row)
    a("")

# ---------------- 5. combined ----------------
a("---\n\n## 5. 참고: 10종목 1/10 균등 결합 (공통 기간)\n")
a(f"- 10종목이 모두 평가에 들어온 공통 기간: **{CB['hours']['0']['start']} ~ {CB['hours']['0']['end']} ({CB['hours']['0']['years']}년, {CB['hours']['0']['n_days']:,}일)** — "
  "가장 늦은 AVAX(상장 2020-09-22) 워밍업 이후. 각 시간대 H에서 10종목 일별 단순수익률을 평균(매일 1/10 재조정)해 복리 누적. "
  "앞 절의 종목별 전 역사(상장~2026-12-23)와는 기간이 다르다.")
a(f"- **결합 1위 23시 {pct(CB['hours']['23']['cagr_pct'])}(MDD {pct(CB['hours']['23']['mdd_pct'])}), 2위 14시 {pct(CB['hours']['14']['cagr_pct'])}, "
  f"3위 00시 {pct(CB['hours']['0']['cagr_pct'])}(MDD {pct(CB['hours']['0']['mdd_pct'])}·Calmar {CB['hours']['0']['calmar']} — 24개 중 최고), 4위 22시, 5위 15시.** "
  f"09시는 18위 {pct(CB['hours']['9']['cagr_pct'])}, 최하위 10시 {pct(CB['hours']['10']['cagr_pct'])}.\n")
a("| 순위 | 시각(KST) | CAGR | MDD | Calmar | Sharpe |")
a("|---|---|---|---|---|---|")
for k in CB["ranked"]:
    h = CB["hours"][k]
    a(f"| {h['rank']} | {int(k):02d}시 | {pct(h['cagr_pct'])} | {pct(h['mdd_pct'])} | {h['calmar']} | {h['sharpe']} |")
a("")
B = CB["bootstrap"]
a(f"**블록 부트스트랩** (원형 블록 {B['block_days']}일, {B['reps']:,}회, 동일 블록을 24개 시간대에 공통 적용)\n")
a("| 비교 (vs 00시) | 관측 차이 | 95% CI | p (양측) |")
a("|---|---|---|---|")
for k in ["23", "14", "20", "9"]:
    t = B["tests_vs_00"][k]
    a(f"| {int(k):02d}시 − 00시 | {t['obs_diff_pp']:+.2f}%p | {t['ci95_pp'][0]:+.2f} ~ {t['ci95_pp'][1]:+.2f}%p | {t['p_two_sided']} |")
a("")
a(f"- 사후에 고른 최고 시간대(23시) vs 00시: **White's Reality Check p={B['reality_check_p']}**")
a(f"- 관측 spread(24개 시간대 최고−최저 CAGR) {B['spread_obs_pp']}%p vs 부트스트랩 중앙값 {B['spread_boot_median_pp']}%p (p_spread={B['spread_p']}) — 시간대 격차는 표본변동 범위 안")
a("")

# ---------------- 6. notes ----------------
a("---\n\n## 6. 읽는 법과 한계\n")
a("- 종목별 평가 기간이 다르다(6.19~9.28년, 시작 2017~2020년). 각 종목의 1등 시간대는 그 종목의 상장 이후 전체 역사에서 가장 좋았던 시각이다.")
a("- 24개 마감 시간대는 사실상 '같은 가격 경로에서 신호 경계만 한 시간씩 옮긴 24개 전략'이라 서로 강하게 겹친다. "
  "24개 중 1등을 뽑는 것은 사후 선택(post-selection)이므로 순위 차이만으로 마감 시각을 바꾸면 안 된다.")
a("- 전체 24개 시간대 성적은 4장 표에, 시간대 격차의 통계적 유의성은 5장 부트스트랩(결합 기준)에 있다.")
a("- 데이터 출처: `https://data-api.binance.vision/api/v3/klines` (바이낸스 공식 공개 시세 미러; `api.binance.com`은 이 작업 환경에서 지역 제한으로 차단).")

out = RES / "top10_full_history_hours.md"
out.write_text("\n".join(L) + "\n", encoding="utf-8")
print("wrote", out, len(L), "lines")
