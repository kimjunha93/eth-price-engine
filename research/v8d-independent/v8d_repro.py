#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""V8-D 독립 재현 검증 스크립트 (표준 라이브러리만 사용, 2026-12-20).

목적
  GPT가 `research/V8_PORTFOLIO_CROSSCHECK_20261220.md` 에 남긴 V8-D(역변동성 가중
  포트폴리오) 결과를, 기존 엔진(`research/final-synthesis/src/common.py`)을 import 하지
  않은 독립 코드로 다시 구현해 수치를 대조한다.

규칙(메모 기준)
  * 데이터: 빗썸 KRW 일봉 10종목 (BTC·ETH·XRP·SOL·DOGE·ADA·AVAX·LINK·TRX·BCH)
  * 기간: 2022-10-01 ~ 2026-12-18 (공통 일봉 달력)
  * 신호: 봉 b 종가 확정 시점 close_b > SMA20_b AND Wilder RSI14_b > 50 → LONG
  * 체결: 신호봉 b → 다음 봉(b+1) 시가. 일간 목표 비중 리밸런싱, 매도 먼저·현금 한도 매수
  * 비용: 편도 9bp = 수수료 4bp + 슬리피지 5bp (매수 ×1.0009002, 매도 ×0.9991002)
  * 평가: 종가 평가(close mark)
  * V8-D 비중:
      1) 최근 20일 로그수익률의 하방 RMS = sqrt(mean(min(r,0)^2))
      2) 연율화(×√365), 최소 0.15
      3) 비중 원값 = 1 / max(0.15, 하방RMS×√365)
      4) 10종목 전체 합으로 정규화(신호 마스킹 전)
      5) 신호 LONG 종목만 적용, 무신호 종목은 현금(비중 재분배 없음)
      6) BTC 종가 < SMA200 이면 전체 목표 비중 × 0.5
  * 비교군: V7 = 동일 신호의 동일가중 10% 고정 슬롯(일간 목표 리밸런싱, 재분배 없음)

실행: python3 v8d_repro.py [--data <bithumb_daily.csv>] [--out v8d_results.json]
"""
import argparse
import csv
import datetime as dt
import json
import math
import os
from decimal import Decimal

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DATA = os.path.normpath(os.path.join(HERE, "..", "final-synthesis", "data", "bithumb_daily.csv"))

SYMBOLS = ["BTC", "ETH", "XRP", "SOL", "DOGE", "ADA", "AVAX", "LINK", "TRX", "BCH"]
START = "2022-10-01"
END = "2026-12-18"
OOS_START = "2025-01-01"
INITIAL = 1.0

FEE = 0.0004
SLIP = 0.0005
# (수수료, 슬리피지) — 9bp=4+5, 25bp=4+21, 50bp=4+46 (final-synthesis COST_LEVELS 규약)
COST_9BP = (0.0004, 0.0005)
COST_25BP = (0.0004, 0.0021)
COST_50BP = (0.0004, 0.0046)

# GPT 메모(V8_PORTFOLIO_CROSSCHECK_20261220.md)에 적힌 값
GPT_EXPECTED = {
    "equal": {"cagr": 46.156, "mdd": -32.951, "sharpe": 1.424,
              "annual": {"2023": 133.02, "2024": 137.07, "2025": -2.56, "2026": -3.19},
              "y2526_cum": -5.68, "y2526_mdd": -32.95, "cagr_50bp": 25.73},
    "v8d": {"cagr": 46.047, "mdd": -24.806, "sharpe": 1.604,
            "annual": {"2023": 108.60, "2024": 136.14, "2025": 1.95, "2026": -0.53},
            "y2526_cum": 1.40, "y2526_mdd": -21.96, "cagr_50bp": 26.56},
}


# ------------------------------------------------------------------ 데이터
def load_bithumb(path):
    """bithumb_daily.csv → {symbol: {'date':[], 'open':[], 'close':[]}} (오래된 순)."""
    raw = {}
    with open(path, encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        for r in reader:
            sym = r.get("symbol") or r.get("coin")
            if sym not in SYMBOLS:
                continue
            d = raw.setdefault(sym, {"date": [], "open": [], "close": []})
            d["date"].append(r["date"][:10])
            d["open"].append(float(r["open"]))
            d["close"].append(float(r["close"]))
    for sym in SYMBOLS:
        assert sym in raw, f"missing {sym}"
        ds = raw[sym]["date"]
        assert ds == sorted(ds), f"{sym} dates not sorted"
    return raw


# ------------------------------------------------------------------ 지표
def sma_series(vals, n):
    out = [None] * len(vals)
    for i in range(n - 1, len(vals)):
        out[i] = sum(vals[i - n + 1:i + 1]) / n
    return out


def sma_exact_compare(closes, n):
    """close > SMA_n 의 정확 비교(Decimal). 부동소수 누적오차로 인한 동률 판정 뒤집힘 방지."""
    dc = [Decimal(str(x)) for x in closes]
    out = [None] * len(closes)
    for i in range(n - 1, len(closes)):
        out[i] = dc[i] > (sum(dc[i - n + 1:i + 1]) / Decimal(n))
    return out


def rsi_wilder(closes, n=14):
    """Wilder RSI: 첫 n개 변화의 단순평균 시드 → Wilder 평활. 미정의 구간 None."""
    out = [None] * len(closes)
    if len(closes) <= n:
        return out
    deltas = [closes[i] - closes[i - 1] for i in range(1, len(closes))]
    gains = [d if d > 0 else 0.0 for d in deltas]
    losses = [-d if d < 0 else 0.0 for d in deltas]
    ag = sum(gains[:n]) / n
    al = sum(losses[:n]) / n

    def _val(g, l):
        if l == 0 and g == 0:
            return 50.0
        if l == 0:
            return 100.0
        return 100.0 - 100.0 / (1.0 + g / l)

    out[n] = _val(ag, al)
    for i in range(n + 1, len(closes)):
        ag = (ag * (n - 1) + gains[i - 1]) / n
        al = (al * (n - 1) + losses[i - 1]) / n
        out[i] = _val(ag, al)
    return out


def v7_signal(closes):
    """봉 i 종가 기준 V7 신호 (close > SMA20 AND Wilder RSI14 > 50)."""
    gt = sma_exact_compare(closes, 20)
    r = rsi_wilder(closes, 14)
    return [bool(gt[i] is True and r[i] is not None and r[i] > 50.0) for i in range(len(closes))]


def downside_rms20(closes, i, n=20):
    """봉 i 종가까지의 최근 n개 로그수익률의 하방 RMS: sqrt(mean(min(r,0)^2))."""
    s = 0.0
    for k in range(n):
        a, b = closes[i - k], closes[i - k - 1]
        r = math.log(a / b)
        if r < 0:
            s += r * r
    return math.sqrt(s / n)


# ------------------------------------------------------- 외부 게이트(FZ2027-1)
def _ord(d):
    return dt.date.fromisoformat(d[:10]).toordinal()


def etf25_pass_series(signal_dates, etf_csv):
    """FZ2027-1 게이트①: 관측일 u ≤ b−2 인 마지막 25개 관측치 합 > 0. 25개 미만이면 통과."""
    rows = []
    with open(etf_csv, encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            rows.append((r["date"][:10], float(r["total_net_flow_musd"])))
    rows.sort(key=lambda x: x[0])
    ords = [_ord(d) for d, _ in rows]
    flows = [v for _, v in rows]
    out = {}
    for d in signal_dates:
        cut = _ord(d) - 2
        hi = -1
        for k, o in enumerate(ords):
            if o <= cut:
                hi = k
            else:
                break
        if hi < 24:
            out[d] = (True, None)          # 미가용 → 통과(필터 비활성)
        else:
            s = sum(flows[hi - 24:hi + 1])
            out[d] = (s > 0, round(s, 1))
    return out


def fng_pass_series(signal_dates, fng_csv, thr=15.0):
    """FZ2027-1 게이트②: 관측일 u ≤ b−1 인 마지막 FNG > 15. 미가용이면 통과."""
    rows = []
    with open(fng_csv, encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            rows.append((r["date"][:10], float(r["value"])))
    rows.sort(key=lambda x: x[0])
    ords = [_ord(d) for d, _ in rows]
    vals = [v for _, v in rows]
    out = {}
    for d in signal_dates:
        cut = _ord(d) - 1
        hi = -1
        for k, o in enumerate(ords):
            if o <= cut:
                hi = k
            else:
                break
        if hi < 0:
            out[d] = (True, None)
        else:
            out[d] = (vals[hi] > thr, vals[hi])
    return out


# ------------------------------------------------------------------ 백테스트
def simulate(raw, model, fee=FEE, slip=SLIP, start=START, end=END,
             etf_csv=None, fng_csv=None):
    """일간 목표 비중 리밸런싱 백테스트.

    model: 'equal' (V7 동일가중 10% 슬롯) | 'v8d' | 'fz2027' (동일가중 + ETF/FNG 게이트)
    반환: dict(dates, equity, weights_log)
    """
    B = (1.0 + fee) * (1.0 + slip)
    S = (1.0 - fee) * (1.0 - slip)
    btc_dates = raw["BTC"]["date"]
    all_dates = sorted(set(btc_dates))
    pos = {s: {d: i for i, d in enumerate(raw[s]["date"])} for s in SYMBOLS}

    sig = {s: v7_signal(raw[s]["close"]) for s in SYMBOLS}
    # V8-D용 하방 변동성(연율, floor 0.15)
    downvol = {}
    if model == "v8d":
        for s in SYMBOLS:
            c = raw[s]["close"]
            dv = [None] * len(c)
            for i in range(20, len(c)):
                dv[i] = max(0.15, downside_rms20(c, i, 20) * math.sqrt(365.0))
            downvol[s] = dv
    # BTC SMA200 (게이트)
    btc_c = raw["BTC"]["close"]
    btc_gt200 = sma_exact_compare(btc_c, 200)

    # FZ2027-1 게이트 (신호일 기준 사전 계산)
    if model == "fz2027":
        assert etf_csv and fng_csv, "fz2027 needs etf_csv and fng_csv"
        dates_needed = [d for d in btc_dates if d >= "2021-01-01"]
        etf = etf25_pass_series(dates_needed, etf_csv)
        fng = fng_pass_series(dates_needed, fng_csv)

    i0, i1 = all_dates.index(start), all_dates.index(end)
    days = all_dates[i0:i1 + 1]

    cash = INITIAL
    qty = {s: 0.0 for s in SYMBOLS}
    held = {s: False for s in SYMBOLS}
    equity = []
    wlog = {}

    for d in days:
        g = all_dates.index(d)
        pd = all_dates[g - 1]           # 신호봉 = 직전 공통 종가일
        # --- 목표 비중 (직전 봉 종가 확정 신호 기준) ---
        if model == "equal":
            targets = {s: (0.10 if sig[s][pos[s][pd]] else 0.0) for s in SYMBOLS}
        elif model == "v8d":
            inv_all = {}
            for s in SYMBOLS:
                j = pos[s][pd]
                inv_all[s] = 1.0 / downvol[s][j]
            tot = sum(inv_all.values())            # 10종목 전체 정규화(마스킹 전)
            targets = {}
            for s in SYMBOLS:
                j = pos[s][pd]
                targets[s] = (inv_all[s] / tot) if sig[s][j] else 0.0
            bj = pos["BTC"][pd]
            if btc_gt200[bj] is False:             # BTC 종가 < SMA200 → 전 종목 50% 감액
                targets = {s: v * 0.5 for s, v in targets.items()}
        elif model == "fz2027":
            etf_ok, _ = etf[pd]
            fng_ok, _ = fng[pd]
            targets = {}
            for s in SYMBOLS:
                j = pos[s][pd]
                # 보유 유지: V7 & ETF(exit 게이트). 신규 진입: + FNG>15(entry 게이트).
                long_now = bool(sig[s][j] and etf_ok)
                if long_now and (held[s] or fng_ok):
                    targets[s] = 0.10
                else:
                    targets[s] = 0.0
        else:
            raise ValueError(model)

        # --- 시가 리밸런싱: 매도 먼저, 현금 한도 매수 ---
        op = {s: raw[s]["open"][pos[s][d]] for s in SYMBOLS}
        V = cash + sum(qty[s] * op[s] for s in SYMBOLS)
        for s in SYMBOLS:
            tv = targets[s] * V
            cur = qty[s] * op[s]
            if cur > tv + 1e-12:
                q = min(qty[s], (cur - tv) / op[s])
                cash += q * op[s] * S
                qty[s] -= q
        for s in SYMBOLS:
            tv = targets[s] * V
            cur = qty[s] * op[s]
            if tv > cur + 1e-12 and cash > 0:
                bv = min(tv - cur, cash)
                qty[s] += bv / op[s]
                cash -= bv * B
        cl = {s: raw[s]["close"][pos[s][d]] for s in SYMBOLS}
        equity.append(cash + sum(qty[s] * cl[s] for s in SYMBOLS))
        wlog[d] = {s: round(targets[s], 6) for s in SYMBOLS}
        for s in SYMBOLS:
            held[s] = targets[s] > 0.0

    return {"dates": days, "equity": equity, "weights": wlog}


# ------------------------------------------------------------------ 지표
def max_drawdown(curve):
    peak = -1e18
    mdd = 0.0
    for v in curve:
        if v > peak:
            peak = v
        dd = v / peak - 1.0
        if dd < mdd:
            mdd = dd
    return mdd


def metrics(sec):
    days, eq = sec["dates"], sec["equity"]
    e0 = 1.0
    n_days = (dt.date.fromisoformat(days[-1]) - dt.date.fromisoformat(days[0])).days
    total = eq[-1] / e0 - 1.0
    cagr = (eq[-1] / e0) ** (365.25 / n_days) - 1.0 if n_days > 0 else -1.0
    curve = [e0] + eq
    mdd = max_drawdown(curve)
    r = [curve[i] / curve[i - 1] - 1.0 for i in range(1, len(curve))]
    m = sum(r) / len(r)
    sd = math.sqrt(sum((x - m) ** 2 for x in r) / (len(r) - 1)) if len(r) > 1 else 0.0
    sharpe = (m / sd * math.sqrt(365.0)) if sd else 0.0
    return {
        "start": days[0], "end": days[-1], "days": n_days,
        "total_return_pct": round(total * 100, 2),
        "cagr_pct": round(cagr * 100, 3),
        "mdd_pct": round(mdd * 100, 3),
        "sharpe": round(sharpe, 4),
        "calmar": round((cagr / abs(mdd)), 3) if mdd else None,
    }


def slice_section(sec, start, end=END):
    days = sec["dates"]
    i0 = days.index(start) if start else 0
    i1 = days.index(end)
    prev = sec["equity"][i0 - 1] if i0 > 0 else 1.0
    eq = [v / prev for v in sec["equity"][i0:i1 + 1]]
    return metrics({"dates": days[i0:i1 + 1], "equity": eq})


def annual_returns(sec):
    days, eq = sec["dates"], sec["equity"]
    out = {}
    for y in (2023, 2024, 2025, 2026):
        def last_le(d):
            return max(i for i, dd in enumerate(days) if dd <= d)
        a = last_le(f"{y - 1}-12-31")
        b = last_le(f"{y}-12-31")
        out[str(y)] = round((eq[b] / eq[a] - 1.0) * 100, 3)
    return out


# --------------------------------------------------- FZ2027-1 원 규격(Book A) 검증
# 동결 문서(research/final-synthesis/FREEZE_2027.md)의 수치를 독립 구현으로 재현해
# FZ2027-1 게이트 구현(ETF flow25·lag2·exit / FNG>15·lag1·entry)이 규격과 같은지 확인한다.
FREEZE_EXPECTED = {
    "common_2024-09-01": {"v7": (90.52, 32.44, -33.97, 1.022), "fz": (160.23, 51.72, -22.52, 1.505)},
    "oos_2025-01-01": {"v7": (-7.60, -3.95, -33.97, -0.033), "fz": (23.72, 11.47, -18.19, 0.581)},
}


def simulate_book_a(raw, use_fz, fee=FEE, slip=SLIP, etf_csv=None, fng_csv=None):
    """동결 문서 2-2/2-5의 Book A 통합계좌: 종목당 10% 고정 슬롯, 보유 중 리밸런싱 없음,
    현금 부족 시 목록 순서(BTC→…→BCH) 배정. 신호봉 b → b+1 시가 체결."""
    B = (1.0 + fee) * (1.0 + slip)
    S = (1.0 - fee) * (1.0 - slip)
    dates = sorted(set(raw["BTC"]["date"]))
    pos = {s: {d: i for i, d in enumerate(raw[s]["date"])} for s in SYMBOLS}
    sig = {s: v7_signal(raw[s]["close"]) for s in SYMBOLS}
    # ff series (마지막 가용 종가/시가) — 날짜 결측 대비
    ff = {}
    for s in SYMBOLS:
        dd = raw[s]["date"]
        byd = dict(zip(dd, zip(raw[s]["open"], raw[s]["close"])))
        o = []; c = []; last_c = None; last_o = None
        for d in dates:
            if d in byd:
                last_o, last_c = byd[d]
            o.append(last_o if last_o is not None else 0.0)
            c.append(last_c if last_c is not None else 0.0)
        ff[s] = (o, c)

    if use_fz:
        etf = etf25_pass_series(dates, etf_csv)
        fng = fng_pass_series(dates, fng_csv)

    cash = INITIAL
    qty = {s: 0.0 for s in SYMBOLS}
    equity = []
    for g, d in enumerate(dates):
        # 1) 시가 청산: 신호 CASH(전일 봉) 또는 FZ 필터(보유 중 ETF 차단)
        for s in SYMBOLS:
            if qty[s] <= 0:
                continue
            i = pos[s].get(d, -1)
            if i < 1:
                continue
            pd_s = raw[s]["date"][i - 1]
            reason = None
            if not sig[s][i - 1]:
                reason = "signal"
            elif use_fz and not etf[pd_s][0]:
                reason = "filter"
            if reason:
                px = raw[s]["open"][i]
                cash += qty[s] * px * S
                qty[s] = 0.0
        # 2) 시가 신규 진입
        cands = []
        for s in SYMBOLS:
            if qty[s] > 0:
                continue
            i = pos[s].get(d, -1)
            if i < 1:
                continue
            pd_s = raw[s]["date"][i - 1]
            if not sig[s][i - 1]:
                continue
            if use_fz:
                if not etf[pd_s][0]:
                    continue
                if not fng[pd_s][0]:
                    continue
            cands.append(s)
        if cands:
            eq_open = cash + sum(qty[s] * ff[s][0][g] for s in SYMBOLS if qty[s] > 0)
            tgt = {s: 0.10 * eq_open for s in cands}
            need = sum(tgt.values())
            if cash >= need:
                alloc = dict(tgt)
            else:
                alloc, rem = {}, cash
                for s in cands:
                    a = min(tgt[s], rem)
                    alloc[s] = a
                    rem -= a
            for s in cands:
                a = alloc.get(s, 0.0)
                if a <= 0:
                    continue
                px = raw[s]["open"][pos[s][d]]
                qty[s] += a / (px * B)
                cash -= a
        equity.append(cash + sum(qty[s] * ff[s][1][g] for s in SYMBOLS if qty[s] > 0))
    return {"dates": dates, "equity": equity}


def book_a_check(raw, etf_csv, fng_csv):
    out = {}
    for label, use_fz in (("v7", False), ("fz", True)):
        sec = simulate_book_a(raw, use_fz, etf_csv=etf_csv, fng_csv=fng_csv)
        days = sec["dates"]
        for win, st in (("common_2024-09-01", "2024-09-01"), ("oos_2025-01-01", "2025-01-01")):
            i0 = days.index(st); i1 = days.index(END)
            prev = sec["equity"][i0 - 1]
            eq = [v / prev for v in sec["equity"][i0:i1 + 1]]
            m = metrics({"dates": days[i0:i1 + 1], "equity": eq})
            exp = FREEZE_EXPECTED[win][label]
            out.setdefault(win, {})[label] = {
                "got": [m["total_return_pct"], m["cagr_pct"], m["mdd_pct"], m["sharpe"]],
                "expected": list(exp),
            }
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=DEFAULT_DATA)
    ap.add_argument("--out", default=os.path.join(HERE, "v8d_results.json"))
    args = ap.parse_args()

    raw = load_bithumb(args.data)
    etf_csv = os.path.join(os.path.dirname(args.data), "etf_flows_eth.csv")
    fng_csv = os.path.join(os.path.dirname(args.data), "fng_daily.csv")

    res = {"generated_at": dt.datetime.now().isoformat(timespec="seconds"),
           "data": os.path.relpath(args.data, HERE), "period": [START, END],
           "cost": "9bp/side (fee 4bp + slippage 5bp), next-open, daily target rebalance, close mark",
           "models": {}}

    # 1) 본 검증: V7(Equal) vs V8-D (9bp)
    sec_equal = simulate(raw, "equal", *COST_9BP)
    sec_v8d = simulate(raw, "v8d", *COST_9BP)
    # 2) 스트레스: 50bp / 25bp
    sec_equal_50 = simulate(raw, "equal", *COST_50BP)
    sec_v8d_50 = simulate(raw, "v8d", *COST_50BP)
    sec_equal_25 = simulate(raw, "equal", *COST_25BP)
    sec_v8d_25 = simulate(raw, "v8d", *COST_25BP)
    # 3) FZ2027-1 (같은 일간 리밸런싱 프레임)
    sec_fz = simulate(raw, "fz2027", *COST_9BP, etf_csv=etf_csv, fng_csv=fng_csv)
    sec_fz_50 = simulate(raw, "fz2027", *COST_50BP, etf_csv=etf_csv, fng_csv=fng_csv)
    sec_fz_25 = simulate(raw, "fz2027", *COST_25BP, etf_csv=etf_csv, fng_csv=fng_csv)

    for name, sec, sec50, sec25 in (("equal", sec_equal, sec_equal_50, sec_equal_25),
                                    ("v8d", sec_v8d, sec_v8d_50, sec_v8d_25)):
        m = slice_section(sec, START, END)
        m["annual"] = annual_returns(sec)
        m["y2526"] = slice_section(sec, OOS_START, END)
        m["y2526_cum_pct"] = round(m["y2526"]["total_return_pct"], 2)
        m["y2526_mdd_pct"] = m["y2526"]["mdd_pct"]
        m["cagr_50bp"] = slice_section(sec50, START, END)["cagr_pct"]
        m["cagr_25bp"] = slice_section(sec25, START, END)["cagr_pct"]
        res["models"][name] = m

    mfz = slice_section(sec_fz, START, END)
    mfz["annual"] = annual_returns(sec_fz)
    mfz["y2526"] = slice_section(sec_fz, OOS_START, END)
    mfz["y2526_cum_pct"] = round(mfz["y2526"]["total_return_pct"], 2)
    mfz["y2526_mdd_pct"] = mfz["y2526"]["mdd_pct"]
    mfz["cagr_50bp"] = slice_section(sec_fz_50, START, END)["cagr_pct"]
    mfz["cagr_25bp"] = slice_section(sec_fz_25, START, END)["cagr_pct"]
    mfz["note"] = ("FZ2027-1(동결 규격: ETH ETF 25일 누적순유입>0 exit · FNG>15 entry)을 "
                   "V7/V8-D와 같은 일간 리밸런싱 프레임에 적용한 동일조건 비교값. "
                   "동결 문서의 원 규격은 Book A(보유 중 리밸런싱 없음).")
    res["models"]["fz2027_same_frame"] = mfz

    # 3b) FZ2027-1 동결 수치 검증(Book A 원 규격)
    res["fz2027_book_a_check"] = book_a_check(raw, etf_csv, fng_csv)

    # 4) GPT 메모 대조
    cmp = {}
    for name in ("equal", "v8d"):
        got = res["models"][name]
        exp = GPT_EXPECTED[name]
        cmp[name] = {
            "cagr": {"gpt": exp["cagr"], "pickle": got["cagr_pct"],
                     "diff": round(got["cagr_pct"] - exp["cagr"], 3)},
            "mdd": {"gpt": exp["mdd"], "pickle": got["mdd_pct"],
                    "diff": round(got["mdd_pct"] - exp["mdd"], 3)},
            "sharpe": {"gpt": exp["sharpe"], "pickle": got["sharpe"],
                       "diff": round(got["sharpe"] - exp["sharpe"], 4)},
            "annual": {y: {"gpt": exp["annual"][y], "pickle": got["annual"][y],
                           "diff": round(got["annual"][y] - exp["annual"][y], 2)}
                       for y in exp["annual"]},
            "y2526_cum": {"gpt": exp["y2526_cum"], "pickle": got["y2526_cum_pct"],
                          "diff": round(got["y2526_cum_pct"] - exp["y2526_cum"], 2)},
            "y2526_mdd": {"gpt": exp["y2526_mdd"], "pickle": got["y2526_mdd_pct"],
                          "diff": round(got["y2526_mdd_pct"] - exp["y2526_mdd"], 3)},
            "cagr_50bp": {"gpt": exp["cagr_50bp"], "pickle": got["cagr_50bp"],
                          "diff": round(got["cagr_50bp"] - exp["cagr_50bp"], 3)},
        }
    res["gpt_crosscheck"] = cmp

    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=2)

    # 미니앱 임베드용 동일조건 비교표 (동일 기간·비용·체결·리밸런싱)
    ref = {
        "generated_at": res["generated_at"],
        "period": [START, END],
        "cost": "편도 9bp (수수료 4bp + 슬리피지 5bp)",
        "execution": "신호봉 종가 확정 → 다음 봉 시가 체결",
        "rebalancing": "일간 목표 비중 리밸런싱 (매도 먼저 · 현금 한도 매수 · 비중 재분배 없음)",
        "valuation": "일봉 종가 평가",
        "rows": [],
        "reference": {
            "book_a_note": "동결 규격(FZ2027-1)·운영 규격(V7)의 원 포트폴리오는 Book A(10% 고정 슬롯·보유 중 리밸런싱 없음). 아래 book_a 값은 2024-09-01~2026-12-18 공통 구간의 원 규격 수치다.",
            "book_a": res["fz2027_book_a_check"],
        },
    }
    for key, mid, mname in (("equal", "v7", "V7 (동일가중 10% 슬롯)"),
                            ("fz2027_same_frame", "fz2027", "FZ2027-1 (같은 프레임 + 동결 게이트)"),
                            ("v8d", "v8d", "V8-D")):
        g = res["models"][key]
        ref["rows"].append({
            "id": mid, "name": mname,
            "total_return_pct": g["total_return_pct"], "cagr_pct": g["cagr_pct"],
            "mdd_pct": g["mdd_pct"], "sharpe": g["sharpe"], "calmar": g["calmar"],
            "y2526_cum_pct": g["y2526_cum_pct"], "y2526_mdd_pct": g["y2526_mdd_pct"],
            "cagr_50bp": g["cagr_50bp"], "cagr_25bp": g["cagr_25bp"],
            "annual": g["annual"],
        })
    with open(os.path.join(HERE, "v8d_reference.json"), "w", encoding="utf-8") as f:
        json.dump(ref, f, ensure_ascii=False, indent=2)

    print("=" * 78)
    print("V8-D 독립 재현 결과 (2022-10-01 ~ 2026-12-18, 9bp, 다음 시가, 일간 리밸런싱)")
    print("=" * 78)
    for name, label in (("equal", "V7 Equal"), ("v8d", "V8-D"), ("fz2027_same_frame", "FZ2027-1(동일 프레임)")):
        g = res["models"][name]
        print(f"{label:22s} total {g['total_return_pct']:8.2f}%  CAGR {g['cagr_pct']:6.3f}%  MDD {g['mdd_pct']:7.3f}%  "
              f"Sharpe {g['sharpe']:.4f}  Calmar {g['calmar']:.3f}  "
              f"yr {g['annual']}  25-26 {g['y2526_cum_pct']:.2f}%/{g['y2526_mdd_pct']:.2f}%"
              + (f"  50bp {g['cagr_50bp']:.2f}%  25bp {g['cagr_25bp']:.2f}%" if "cagr_50bp" in g else ""))
    print("\nGPT 메모 대비 차이(pickle − gpt):")
    for name in ("equal", "v8d"):
        c = cmp[name]
        print(f"  {name}: CAGR {c['cagr']['diff']:+.3f}  MDD {c['mdd']['diff']:+.3f}  Sharpe {c['sharpe']['diff']:+.4f}  "
              f"50bp {c['cagr_50bp']['diff']:+.3f}  yr " +
              " ".join(f"{y}:{v['diff']:+.2f}" for y, v in c["annual"].items()))
    print("\nFZ2027-1 원 규격(Book A) 동결 수치 대조 [누적%, CAGR%, MDD%, Sharpe]:")
    for win, v in res["fz2027_book_a_check"].items():
        for k in ("v7", "fz"):
            print(f"  {win:18s} {k:2s} got {v[k]['got']} expected {v[k]['expected']}")
    print("\nwrote", args.out)


if __name__ == "__main__":
    main()
