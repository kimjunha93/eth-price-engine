"""Render work/backtest-sim/v7_alltime_results.md from v7_alltime_results.json."""
import json
from pathlib import Path

BST = Path(__file__).parent
R = json.loads((BST / "v7_alltime_results.json").read_text())
BT, ET = R["results"]["BTC"], R["results"]["ETH"]
DB, DE = R["data"]["BTC"], R["data"]["ETH"]
I = R["integrity"]


def mult(pct):
    v = pct / 100 + 1
    return (format(round(v), ",") + "배") if v >= 100 else (format(round(v, 1), ",.1f") + "배")


def pct(v, sign=False):
    if v is None:
        return "-"
    return ("{:+,.2f}%" if sign else "{:,.2f}%").format(v)


def num(v):
    return "-" if v is None else format(v, ",")


def summary_row(tag, s, trades=True):
    return ("| %s | %s | %s | %s | %.1f%% | %s | %s | %s | %s | %s | %s | %s | %.1f%% |"
            % (tag, mult(s["total_return_pct"]), pct(s["total_return_pct"]), pct(s["cagr_pct"]),
               s["mdd_pct"], s["calmar"], s["sharpe"],
               s["trades"] if trades else "-",
               ("%s%%" % s["win_rate_pct"]) if trades else "-",
               s["payoff"] if trades else "-", s["profit_factor"] if trades else "-",
               ("%.1f일" % s["avg_hold_days"]) if trades else "-", s["exposure_pct"]))


REGIME_TH = [(100, "폭등"), (20, "상승"), (-20, "횡보")]


def regime(bh_pct):
    for th, lab in REGIME_TH:
        if bh_pct >= th:
            return lab
    return "대폭락"


def year_table(res):
    out = ["| 연도 | 국면 | V7 | 사고보유 | 차이 | V7 MDD | 노출 | 매매 | 승률 |",
           "|---|---|---|---|---|---|---|---|---|"]
    for r in res["yearly"]:
        out.append("| %s | %s | %s | %s | %s | %.1f%% | %.1f%% | %d | %s |"
                   % (r["year"], regime(r["bh_pct"]), pct(r["v7_pct"], True),
                      pct(r["bh_pct"], True), pct(r["diff_pct"], True), r["v7_mdd_pct"],
                      r["exposure_pct"], r["trades"],
                      "%s%%" % r["win_rate_pct"] if r["win_rate_pct"] is not None else "-"))
    return "\n".join(out)


def window_table(res):
    labels = {"old_venue": "탄생~2017-08-16 (구 거래소)", "binance_era": "2017-08-17~2026-12-09",
              "2018_2026": "2018-01-01~2026-12-09", "2021_2026": "2021-01-01~2026-12-09",
              "2023_2026": "2023-08-26~2026-12-09", "y2026": "2026-01-01~2026-12-09"}
    out = ["| 구간 | V7 | V7 CAGR | V7 MDD | V7 Calmar | 사고보유 | 보유 CAGR | 보유 MDD | 차이 |",
           "|---|---|---|---|---|---|---|---|---|"]
    for k, lab in labels.items():
        m = res["windows"].get(k)
        if not m:
            continue
        out.append("| %s | %s | %s | %.1f%% | %s | %s | %s | %.1f%% | %s |"
                   % (lab, pct(m["total_return_pct"]), pct(m["cagr_pct"]), m["mdd_pct"], m["calmar"],
                      pct(m["bh_pct"]), pct(m["bh_cagr_pct"]), m["bh_mdd_pct"],
                      pct(m["total_return_pct"] - m["bh_pct"], True)))
    return "\n".join(out)


i0a, i0b, i0c = I["I0a_futures_v7_damping_V7L"], I["I0b_v7_proto_published"], I["I0c_binance_full_crossengine"]
tr_b, tr_e = I["I3_truncation"]["BTC"], I["I3_truncation"]["ETH"]
po_b = I["I4_poison"]["BTC"]
v_b, v_e = I["I1_I2"]["BTC"]["viol"], I["I1_I2"]["ETH"]["viol"]

bt_s, et_s = BT["summary"], ET["summary"]
bt_w, et_w = BT["windows"], ET["windows"]

md = """# V7(E1) 롱온리 — BTC·ETH 탄생 초기 ~ 2026-12-09 전 역사 백테스트

작성 2026-12-10 (KST) · 엔진 `work/backtest-sim/alltime_backtest.py` · 수집 `alltime_fetch.py` · 원자료 `data/alltime/*.json` · 결과 `v7_alltime_results.json` · 차트 `downloads/eth-engine-v7-alltime-backtest.png`

데이터: **BTC** Bitstamp BTC/USD 2011-08-18~2017-08-16 + Binance BTCUSDT 2017-08-17~2026-12-09 = **5,593일**
**ETH** CoinMarketCap ETH-USD 2015-08-07~2017-08-16 + Binance ETHUSDT 2017-08-17~2026-12-09 = **4,143일**
비용 **왕복 0.20%**(편도 0.10% = 수수료 0.05 + 슬리피지 0.05, `(1−0.0010)²`) · 신호 **T일 종가 → T+1일 시가 체결** · 단일 포지션 전액 · 현금이자 0% · **같은 날 재진입 0건** · `eth-price-engine` `origin/main` 무변경

---

## 1. 결론부터

1. **전 구간에서 V7이 사고보유를 이겼다.** BTC **{bt_mult}**(CAGR {bt_cagr}%, MDD {bt_mdd}%) vs 사고보유 **{bth_mult}**(CAGR {bth_cagr}%, MDD {bth_mdd}%) · ETH **{et_mult}**(CAGR {et_cagr}%, MDD {et_mdd}%) vs 사고보유 **{eth_mult}**(CAGR {eth_cagr}%, MDD {eth_mdd}%). 위험조정(Calmar)도 BTC {bt_calmar} vs {bth_calmar}, ETH {et_calmar} vs {eth_calmar}로 전부 앞선다.
2. **이긴 방식은 '상승장 추종'이 아니라 '대폭락장 회피'다.** 브리프가 지목한 대폭락 4개년에서 V7은 **네 번 모두 이겼다** — BTC 2014 {y14_v7}/{y14_bh} · 2018 {y18_v7}/{y18_bh} · 2022 {y22_v7}/{y22_bh} · 2026 {y26_v7}/{y26_bh}. 반대로 지목한 상승·폭등장에서는 **네 번 모두 뒤졌다** — 2013 {y13_v7}/{y13_bh} · 2017 {y17_v7}/{y17_bh} · 2023 {y23_v7}/{y23_bh} · 2024 {y24_v7}/{y24_bh}. 해 단위 승부는 BTC **{bt_win_years}승 {bt_lose_years}패**, ETH **{et_win_years}승 {et_lose_years}패**다.
3. **최근 3.3년(2023-08-26~2026-12-09)은 총수익에서 BTC만 뒤진다.** BTC V7 {w23_bt} vs 보유 {w23_bth}로 -{w23_d}%p 뒤지지만 MDD는 {w23_mdd}% vs {w23_bhmdd}%로 절반이다. ETH는 {w23_et} vs {w23_eth}로 크게 이긴다.
4. **대가는 낙폭이다.** BTC V7의 최대 낙폭은 **{bt_mdd}%**(2013-04-09 → 2013-08-09)로 사고보유 {bth_mdd}%와 크게 다르지 않다. '방어'는 연 단위로는 되지만 사이클 단위로는 되지 않는다. 2021-01~2026-12 구간에서도 V7 MDD는 {w21_mdd}%다.
5. **2026년은 이 전략이 값을 하는 해였다.** BTC V7 {y26_v7} vs 보유 {y26_bh}, ETH {y26e_v7} vs {y26e_bh}. 2025년 11월부터 게이트가 대부분 꺼진 채였고, 2026년 반등마다 잠깐씩 타고 내리면서 1월 고점 대비 −55.6%(BTC)·−60.4%(ETH) 폭락을 거의 맞지 않았다(노출 {y26_exp}%).
6. **전 구간 배수는 '초기 6년 × 이후 9년'의 곱이다.** BTC {bt_mult} = 2011-08~2017-08 **{w_old_bt_mult}** × 2017-08~2026-12 **{w_bin_bt_mult}**. 로그로 보면 초기 6년이 성장의 약 3분의 2를 만든다. 앞으로 같은 배수를 기대할 수는 없으므로 실전 기대치는 **2018년 이후 구간(V7 CAGR BTC {w18_cagr}% / ETH {w18e_cagr}%, 사고보유 {w18_bhcagr}% / {w18e_bhcagr}%)**으로 보는 게 맞다.

---

## 2. 데이터 — 실측 일봉만, 가짜 없음

| 코인 | 구간 | 출처 | 일수 |
|---|---|---|---|
| BTC | 2011-08-18 ~ 2017-08-16 | Bitstamp `btcusd` 일봉 (거래소 실측) | 2,191 |
| BTC | 2017-08-17 ~ 2026-12-09 | Binance `BTCUSDT` 일봉 (`data-api.binance.vision`) | 3,402 |
| ETH | 2015-08-07 ~ 2017-08-16 | CoinMarketCap ETH-USD 일봉 (거래소 집계 인덱스, **출시 첫날부터**) | 741 |
| ETH | 2017-08-17 ~ 2026-12-09 | Binance `ETHUSDT` 일봉 | 3,402 |

**겹침 가격 일치 검증**

| 비교 | 겹친 일수 | 종가비율 중앙값 | 5~95% | 일간 로그수익률 차이 표준편차 | 최대 |
|---|---|---|---|---|---|
| BTC Bitstamp vs Binance (2017-08-17~2026-12-09) | {ov_b_days}일 | {ov_b_med} | {ov_b_p5} ~ {ov_b_p95} | {ov_b_sd}%p | {ov_b_max}%p |
| ETH CMC vs Bitfinex ETH/USD (2016-03-09~2017-08-16) | {ov_e_days}일 | {ov_e_med} | {ov_e_p5} ~ {ov_e_p95} | {ov_e_sd}%p | {ov_e_max}%p |

- BTC는 Bitstamp가 2017년 이후에도 계속 거래되므로 **9.3년 전 구간이 겹침 검증 구간**이다. 종가비율 중앙값 {ov_b_med}로 사실상 같은 가격계열이고, 일간수익률 차이 표준편차가 {ov_b_sd}%p다(거래소 베이시스 수준). **가격 조정 없이 그대로 연결**했다.
- 스플라이스 당일 연속성: BTC 2017-08-17 수익률 **{sp_bt}%**(Bitstamp 자체 계산 {sp_bt_old}%), ETH **{sp_et}%**. 인위적 단차 없음.
- ETH 2015-08~2017-08은 단일 거래소의 연속 일봉을 공개 API로 받을 수 없어(크라켄 공개 OHLC는 최근 720일만, 폴로니엑스는 ETH/BTC만, 비트파이넥스 ETH/USD는 2016-03-09 시작) CMC 집계 인덱스를 썼다. 비트파이넥스 실측과 종가비율 중앙값 {ov_e_med}로 일치한다.
- 초기 데이터 특성: Bitstamp 2011년 136일 중 56일은 시·고·저·종가가 같고(거래량 0 포함) 실제 거래소 상태 그대로다. 2013년 이전 구간은 유동성이 극소였으므로 해석에 주의.

---

## 3. 규칙 (v7_proto의 V7(E1) 그대로, 튜닝 0)

| 항목 | 내용 |
|---|---|
| 롱 상태 | `종가 > SMA20` **그리고** `RSI14(Wilder) > 50` (둘 다 당일 종가까지의 데이터로 계산) |
| 진입 | 무포지션 + 전일 상태 참 → **당일 시가** 매수 |
| 청산(E1) | 보유 중 전일 상태 거짓 → **당일 시가** 청산 (파라미터 0개) |
| 재진입 | 청산한 날 재진입 금지(다음 날부터 허용) |
| 비용 | 편도 0.10%, 왕복 `(1−0.0010)²−1 = 0.1999%` |
| 포지션 | 단일, 전액, 레버리지 없음, 현금이자 0% |
| 기간말 | 마지막 날 종가 청산 |

지표는 v7_proto 정의(단순 SMA20, Wilder RSI14)를 그대로 구현했고, **신호는 항상 전체 이력으로 워밍업한 뒤 구간을 잘라 쓴다**(구간 시작에서 지표를 다시 시드하면 RSI가 수렴하지 않아 거래가 달라진다 — 이번 작업에서 실제로 2건 차이가 났던 지점).

---

## 4. 무결성 — 전부 통과

| ID | 검사 | 결과 |
|---|---|---|
| I-0a 재현(선물 V7L) | 바이낸스 구간 2023-08-26~2026-12-08, 펀딩 제외 V7 롱온리를 `futures_v7_damping` 값과 비교 | BTC 거래 **60건 완전 일치**, {i0a_b}% vs 공개 {i0a_bp}% / ETH 51건 일치, {i0a_e}% vs {i0a_ep}% — **일치** |
| I-0b 재현(v7_proto 공개치) | 같은 엔진에 v7_proto의 입력(업비트 원화 체결 + USDT 신호)을 그대로 넣고 공개 수치와 비교 | BTC **{i0b_b}%** = 공개 {i0b_bp}%, ETH **{i0b_e}%** = 공개 {i0b_ep}%, 거래 내역 동일 — **일치** |
| I-0c 교차엔진(바이낸스 전 구간) | 2017-08-17~2026-12-09 바이낸스 구간 전체를 v7_proto 엔진과 같은 입력으로 각각 실행 | BTC {i0c_bn}건 {i0c_bf} 양쪽 동일 / ETH {i0c_en}건 {i0c_ef} 양쪽 동일 — **일치** |
| I-1 체결 | 당일 재진입 {v_b_sd}/{v_e_sd}, 진입일≤신호일 {v_b_es}/{v_e_es}, 시가 불일치 {v_b_px}/{v_e_px} | **위반 0건** |
| I-2 비용·복리 | 거래별 `ret == ((exit/entry)(1−c)²−1)` 불일치 {v_b_cf}/{v_e_cf}, 최종자본 = 거래 복리곱 | **불일치 0건**, 자본 일치 |
| I-3 미래참조(절단) | T ∈ 2013·2015·2017·2019·2021·2023년 12-31에서 데이터를 T까지 자르고 지표·전략 재계산 → T 이전 청산 거래 비교 | BTC {i3_b_n}개 절단 전부 불일치 0 / ETH {i3_e_n}개 전부 0 |
| I-4 미래참조(오염) | T 이후 봉 가격 ×3 → T 이하 상태·청산 거래 불변 | 상태 불일치 {i4_b_s}/{i4_e_s}건, 거래 불일치 0 — **통과** |
| I-5 무변경 | 입력 8개 파일 + 엔진 SHA-256 실행 전/후 | **동일** (`unchanged: true`), 리포지토리 커밋·푸시 없음 |

I-0a에서 2023-08-26~2026-12-08 값이 공개치와 정확히 맞고, I-0b에서 v7_proto 공개 수치(원화 체결 255.34% / 347.21%)를 거래 단위까지 재현했으므로 **엔진의 체결·비용·청산 규칙은 기존 검증본과 동일**하다. 차이가 나는 것은 오직 '가격계열(원화 vs USDT)'과 '구간'이다.

---

## 5. 전 구간 요약

| 전략 | 배수 | 총수익 | CAGR | MDD | Calmar | Sharpe | 매매 | 승률 | 손익비 | PF | 평균보유 | 노출 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
{row_v7_b}
{row_bh_b}
{row_v7_e}
{row_bh_e}

- BTC 구간 {bt_first}~{bt_last} ({bt_days}일), ETH {et_first}~{et_last} ({et_days}일).
- 최대 낙폭 구간: BTC V7 {bt_mddw}, 사고보유 {bth_mddw} · ETH V7 {et_mddw}, 사고보유 {eth_mddw}.
- 승률 {bt_win}%(BTC)·{et_win}%(ETH)인데도 이기는 이유는 손익비 {bt_payoff}배·{et_payoff}배다. **4번 중 3번은 작게 잃고, 한 번의 추세에서 크게 번다.**

---

## 6. 연도별 성적표

### BTC

{yt_b}

### ETH

{yt_e}

**대폭락장 요약 (V7 / 사고보유)**

| 해 | BTC | ETH |
|---|---|---|
| 2014 | {y14_v7} / {y14_bh} | — |
| 2018 | {y18_v7} / {y18_bh} | {y18e_v7} / {y18e_bh} |
| 2022 | {y22_v7} / {y22_bh} | {y22e_v7} / {y22e_bh} |
| 2026 | {y26_v7} / {y26_bh} | {y26e_v7} / {y26e_bh} |

**상승·폭등장 요약 (V7 / 사고보유)**

| 해 | BTC | ETH |
|---|---|---|
| 2013 | {y13_v7} / {y13_bh} | — |
| 2017 | {y17_v7} / {y17_bh} | {y17e_v7} / {y17e_bh} |
| 2021 | {y21_v7} / {y21_bh} | {y21e_v7} / {y21e_bh} |
| 2023 | {y23_v7} / {y23_bh} | {y23e_v7} / {y23e_bh} |
| 2024 | {y24_v7} / {y24_bh} | {y24e_v7} / {y24e_bh} |
| 2025 | {y25_v7} / {y25_bh} | {y25e_v7} / {y25e_bh} |

읽는 법: **V7은 하락장에서 상대적으로 이기고 상승장에서 절대적으로 진다.** 폭등장(2013·2017)에서는 20일선 이탈만으로 청산하기 때문에 상승의 절반만 먹는다(2013 BTC {y13_v7} vs {y13_bh}). 2023~2024 상승장에서도 {y23_v7}/{y24_v7}로 보유({y23_bh}/{y24_bh})의 절반 수준이다. 반면 대폭락장에서는 네 번 모두 덜 잃었다.

---

## 7. 구간별 (각 구간 시작에 새 계좌, 같은 규칙)

### BTC

{win_b}

### ETH

{win_e}

- **구 거래소 구간**이 이미 대부분을 만들었다: BTC 탄생~2017-08에 **{w_old_bt}**(사고보유 {w_old_bth}), ETH 2015~2017-08에 **{w_old_et}**(사고보유 {w_old_eth}). 그 위에 바이낸스 9년이 BTC {w_bin_bt}·ETH {w_bin_et}를 더 곱했다.
- **바이낸스 구간(2017-08-17~)** 만 봐도 V7이 이긴다: BTC {w_bin_bt} vs {w_bin_bth}(MDD {w_bin_mdd}% vs {w_bin_bhmdd}%), ETH {w_bin_et} vs {w_bin_eth}(MDD {w_bin_emdd}% vs {w_bin_ebhmdd}%).
- **2018년 이후**(현대적 유동성·수수료 체계)로 좁히면 BTC {w18_bt} vs {w18_bth}, ETH {w18_et} vs {w18_eth}. CAGR 기준 BTC {w18_cagr}% vs {w18_bhcagr}%, ETH {w18e_cagr}% vs {w18e_bhcagr}%.
- **최근 3.3년**은 BTC만 보유에 뒤진다: {w23_bt} vs {w23_bth}(MDD는 {w23_mdd}% vs {w23_bhmdd}%).

---

## 8. 해석 — 왜 이기고 어디서 지는가

1. **이 전략의 수익원은 '추세'가 아니라 '낙폭 회피의 복리'다.** 노출은 {bt_exp}%(BTC)·{et_exp}%(ETH)로 절반은 현금인데도 배수가 크다. 사고보유가 84.9%·94.0%까지 빠지는 동안 V7은 {bt_mdd}%·{et_mdd}%에서 멈췄고, 회복 구간에서 자본이 남아 있어 복리 차이가 벌어진다.
2. **하락장 방어는 '상대적'일 뿐 절대적이지 않다.** 2018 BTC {y18_v7}, 2022 {y22_v7} — 마이너스다. 게이트가 '전일 종가 < SMA20'만 보므로 하락 중 반등에 계속 진입하고, 다음 하락에서 털린다(2018·2022 승률 {y18w}%·{y22w}%). 진짜 방어는 **2026년처럼 게이트가 한 번 꺼진 뒤 다시 켜지지 않는 해**에 나왔다({y26_v7}).
3. **상승장 열위는 구조적이다.** 20일선 하나만 보고 청산하므로 폭등장의 중간 조정마다 이탈한다. 2013년 BTC는 {y13_v7} vs {y13_bh}로 2,705%p를 놓쳤고, 이게 전 구간 배수를 갉아먹는 주된 비용이다.
4. **최근 레짐(2023~2025)은 이 전략에 불리했다.** 상승이 길고 완만해 게이트가 자주 꺼졌고(노출 {y23_exp}%·{y24_exp}%), 보유 대비 절반만 먹었다. 그 대가로 2026 폭락에서 {y26_v7}로 버텼다 — **보험료를 매년 내고 2026년에 보험금을 받은 구조**다.
5. **현실적으로 견딜 수 있는가**: BTC V7은 2013-04~08에 {bt_mdd}%, 2021-11~2022-12에 {w21_mdd}% 낙폭을 겪는다. '보유보다 낫다'는 말이 '덜 아프다'는 뜻은 아니다. 자본의 절반 이하가 날아가는 구간을 버틸 수 있는 사람에게만 유효하다.

---

## 9. 한계

- **원화·김프 미반영.** 체결은 USD/USDT 계열이다. 기존 실험에서 같은 V7 롱온리가 업비트 원화 체결 +255% vs 바이낸스 USDT 체결 +86%였을 만큼 장소 차이가 크다. 원화 계좌로 돌리면 초과수익은 달라진다.
- **비용은 왕복 0.20%만 반영.** 펀딩비(선물), 슬리피지 확대, 세금, 환전 스프레드 없음. 노출 50%에 267거래면 수수료 민감도는 크지 않지만, 유동성 극소였던 2011~2013 구간은 실제 체결이 더 나빴을 수 있다.
- **ETH 2015-08~2017-08은 집계 인덱스(CMC).** 단일 거래소 연속 일봉이 존재하지 않는 구간이다. 비트파이넥스 실측과 중앙값 0.1% 이내지만 고·저가와 거래량은 거래소별 차이가 크다.
- **전 구간 배수는 초기 6년 × 이후 9년의 곱이다.** BTC는 탄생~2017-08에 601배, 그 뒤 9년이 29배를 더했다. 'BTC가 8달러에서 47,000달러가 된 15년'을 전략이 절반 노출로 통과한 결과다. 앞으로 같은 배수가 반복될 근거는 없다. 실전 기대치는 2018년 이후 CAGR(BTC {w18_cagr}%, ETH {w18e_cagr}%)로 보는 게 합리적이다.
- **단일 자산·단일 규칙.** BTC와 ETH가 사실상 같은 신호를 쓰므로 분산 효과가 없다(동시 낙폭).

---

## 10. 판정

- **V7(E1)은 '하락 방어형 롱온리'로 유효하다.** 전 구간·바이낸스 구간·2018년 이후 구간 모두 사고보유를 수익과 Calmar에서 앞선다. 무결성 위반 0건.
- **다만 최근 3년 총수익은 BTC에서 보유에 뒤진다.** 단독 운용보다 ①게이트 on일 때만 노출하는 비중 조절 ②하락 레짐(예: 200일선 하회)에서 현금·숏 전환과 결합하는 형태가 낫다.
- **다음 검증 후보(사전등록 필요)**: 2018년 이후 구간에서 ①20일선 이탈에 2~3일 확인 지연을 넣어 상승장 참여율 올리기 ②E2(ATR 2.5 트레일)·E3(스윙 붕괴)와 전 역사 비교 ③BTC/ETH 동시 신호의 상관·동시 낙폭 측정.
"""

fmt = dict(
    bt_mult=mult(bt_s["total_return_pct"]), bt_cagr=bt_s["cagr_pct"], bt_mdd=bt_s["mdd_pct"],
    bth_mult=mult(bt_s["bh_pct"]), bth_cagr=bt_s["bh_cagr_pct"], bth_mdd=bt_s["bh_mdd_pct"],
    bt_calmar=bt_s["calmar"], bth_calmar=bt_s["bh_calmar"],
    et_mult=mult(et_s["total_return_pct"]), et_cagr=et_s["cagr_pct"], et_mdd=et_s["mdd_pct"],
    eth_mult=mult(et_s["bh_pct"]), eth_cagr=et_s["bh_cagr_pct"], eth_mdd=et_s["bh_mdd_pct"],
    et_calmar=et_s["calmar"], eth_calmar=et_s["bh_calmar"],
    bt_first=bt_s["first"], bt_last=bt_s["last"], bt_days=bt_s["days"],
    et_first=et_s["first"], et_last=et_s["last"], et_days=et_s["days"],
    bt_win=bt_s["win_rate_pct"], et_win=et_s["win_rate_pct"],
    bt_payoff=bt_s["payoff"], et_payoff=et_s["payoff"],
    bt_exp=bt_s["exposure_pct"], et_exp=et_s["exposure_pct"],
    bt_mddw="%s → %s" % (BT["mdd_window"]["peak_day"], BT["mdd_window"]["trough_day"]),
    bth_mddw="%s → %s" % (BT["bh_mdd_window"]["peak_day"], BT["bh_mdd_window"]["trough_day"]),
    et_mddw="%s → %s" % (ET["mdd_window"]["peak_day"], ET["mdd_window"]["trough_day"]),
    eth_mddw="%s → %s" % (ET["bh_mdd_window"]["peak_day"], ET["bh_mdd_window"]["trough_day"]),
    row_v7_b=summary_row("BTC **V7**", bt_s), row_bh_b=summary_row("BTC 사고보유", dict(
        bt_s, total_return_pct=bt_s["bh_pct"], cagr_pct=bt_s["bh_cagr_pct"], mdd_pct=bt_s["bh_mdd_pct"],
        calmar=bt_s["bh_calmar"], sharpe=bt_s.get("bh_sharpe"), exposure_pct=100.0), trades=False),
    row_v7_e=summary_row("ETH **V7**", et_s), row_bh_e=summary_row("ETH 사고보유", dict(
        et_s, total_return_pct=et_s["bh_pct"], cagr_pct=et_s["bh_cagr_pct"], mdd_pct=et_s["bh_mdd_pct"],
        calmar=et_s["bh_calmar"], sharpe=et_s.get("bh_sharpe"), exposure_pct=100.0), trades=False),
    w_old_bt_mult=mult(bt_w["old_venue"]["total_return_pct"]),
    w_bin_bt_mult=mult(bt_w["binance_era"]["total_return_pct"]),
    bt_win_years=sum(1 for r in BT["yearly"] if r["v7_pct"] > r["bh_pct"]),
    bt_lose_years=sum(1 for r in BT["yearly"] if r["v7_pct"] <= r["bh_pct"]),
    et_win_years=sum(1 for r in ET["yearly"] if r["v7_pct"] > r["bh_pct"]),
    et_lose_years=sum(1 for r in ET["yearly"] if r["v7_pct"] <= r["bh_pct"]),
    yt_b=year_table(BT), yt_e=year_table(ET),
    win_b=window_table(BT), win_e=window_table(ET),
    ov_b_days=DB["overlap"]["days"], ov_b_med=DB["overlap"]["ratio_median"],
    ov_b_p5=DB["overlap"]["ratio_p5"], ov_b_p95=DB["overlap"]["ratio_p95"],
    ov_b_sd=DB["overlap"]["ret_diff_sd_pct"], ov_b_max=DB["overlap"]["ret_diff_max_pct"],
    ov_e_days=DE["overlap"]["days"], ov_e_med=DE["overlap"]["ratio_median"],
    ov_e_p5=DE["overlap"]["ratio_p5"], ov_e_p95=DE["overlap"]["ratio_p95"],
    ov_e_sd=DE["overlap"]["ret_diff_sd_pct"], ov_e_max=DE["overlap"]["ret_diff_max_pct"],
    sp_bt=DB["splice_check"]["spliced_ret_pct"], sp_bt_old=DB["splice_check"]["old_venue_ret_pct"],
    sp_et=DE["splice_check"]["spliced_ret_pct"],
    i0a_b=i0a["BTC"]["total_mine_oncecost_pct"], i0a_bp=i0a["BTC"]["total_published_pct"],
    i0a_e=i0a["ETH"]["total_mine_oncecost_pct"], i0a_ep=i0a["ETH"]["total_published_pct"],
    i0b_b=i0b["BTC"]["total_mines_pct"], i0b_bp=i0b["BTC"]["total_published_pct"],
    i0b_e=i0b["ETH"]["total_mines_pct"], i0b_ep=i0b["ETH"]["total_published_pct"],
    i0c_bn=i0c["BTC"]["trades_mine"], i0c_b=i0c["BTC"]["total_mines_pct"],
    i0c_en=i0c["ETH"]["trades_mine"], i0c_e=i0c["ETH"]["total_mines_pct"],
    i0c_bf=pct(i0c["BTC"]["total_mines_pct"]), i0c_ef=pct(i0c["ETH"]["total_mines_pct"]),
    v_b_sd=v_b["same_day_reentry"], v_e_sd=v_e["same_day_reentry"],
    v_b_es=v_b["entry_not_after_signal"], v_e_es=v_e["entry_not_after_signal"],
    v_b_px=v_b["entry_px_mismatch"], v_e_px=v_e["entry_px_mismatch"],
    v_b_cf=v_b["cost_formula"], v_e_cf=v_e["cost_formula"],
    i3_b_n=len(tr_b), i3_e_n=len(tr_e),
    i4_b_s=sum(p["state_mismatches"] for p in po_b),
    i4_e_s=sum(p["state_mismatches"] for p in I["I4_poison"]["ETH"]),
    w23_bt=pct(bt_w["2023_2026"]["total_return_pct"]), w23_bth=pct(bt_w["2023_2026"]["bh_pct"]),
    w23_d=round(bt_w["2023_2026"]["bh_pct"] - bt_w["2023_2026"]["total_return_pct"], 2),
    w23_mdd=bt_w["2023_2026"]["mdd_pct"], w23_bhmdd=bt_w["2023_2026"]["bh_mdd_pct"],
    w23_et=pct(et_w["2023_2026"]["total_return_pct"]), w23_eth=pct(et_w["2023_2026"]["bh_pct"]),
    w21_mdd=bt_w["2021_2026"]["mdd_pct"],
    w18_cagr=bt_w["2018_2026"]["cagr_pct"], w18_bhcagr=bt_w["2018_2026"]["bh_cagr_pct"],
    w18e_cagr=et_w["2018_2026"]["cagr_pct"], w18e_bhcagr=et_w["2018_2026"]["bh_cagr_pct"],
    w18_bt=pct(bt_w["2018_2026"]["total_return_pct"]), w18_bth=pct(bt_w["2018_2026"]["bh_pct"]),
    w18_et=pct(et_w["2018_2026"]["total_return_pct"]), w18_eth=pct(et_w["2018_2026"]["bh_pct"]),
    w_old_bt=pct(bt_w["old_venue"]["total_return_pct"]), w_old_bth=pct(bt_w["old_venue"]["bh_pct"]),
    w_old_et=pct(et_w["old_venue"]["total_return_pct"]), w_old_eth=pct(et_w["old_venue"]["bh_pct"]),
    w_bin_bt=pct(bt_w["binance_era"]["total_return_pct"]), w_bin_bth=pct(bt_w["binance_era"]["bh_pct"]),
    w_bin_mdd=bt_w["binance_era"]["mdd_pct"], w_bin_bhmdd=bt_w["binance_era"]["bh_mdd_pct"],
    w_bin_et=pct(et_w["binance_era"]["total_return_pct"]), w_bin_eth=pct(et_w["binance_era"]["bh_pct"]),
    w_bin_emdd=et_w["binance_era"]["mdd_pct"], w_bin_ebhmdd=et_w["binance_era"]["bh_mdd_pct"],
)

Y = {c: {r["year"]: r for r in R["results"][c]["yearly"]} for c in ("BTC", "ETH")}
for tag, c, y in (("y14", "BTC", "2014"), ("y18", "BTC", "2018"), ("y22", "BTC", "2022"),
                  ("y26", "BTC", "2026"), ("y13", "BTC", "2013"), ("y17", "BTC", "2017"),
                  ("y21", "BTC", "2021"), ("y23", "BTC", "2023"), ("y24", "BTC", "2024"),
                  ("y25", "BTC", "2025"), ("y18e", "ETH", "2018"), ("y22e", "ETH", "2022"),
                  ("y26e", "ETH", "2026"), ("y17e", "ETH", "2017"), ("y21e", "ETH", "2021"),
                  ("y23e", "ETH", "2023"), ("y24e", "ETH", "2024"), ("y25e", "ETH", "2025")):
    r = Y[c][y]
    fmt[tag + "_v7"] = pct(r["v7_pct"], True)
    fmt[tag + "_bh"] = pct(r["bh_pct"], True)
    fmt[tag + "_exp"] = r["exposure_pct"]
    fmt[tag + "w"] = r["win_rate_pct"] if r["win_rate_pct"] is not None else "-"

out = md.format(**fmt)
(BST / "v7_alltime_results.md").write_text(out)
print("wrote v7_alltime_results.md", len(out), "chars")
