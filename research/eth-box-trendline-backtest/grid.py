"""박스권 그리드 봇 백테스트 (1시간봉 체결 시뮬레이션).

모델 (문서용 요약)
------------------
* 박스: 최근 N일(14/30/60) 고·저점. 두 가지 재설정 정책을 모두 테스트한다.
  - policy="daily"    : 매일 17:00 KST 종가에 최근 N일 박스로 재설정(자동 재설정).
  - policy="breakout" : 박스를 고정해 두고, 일봉 종가가 박스 밖으로 나가면
                        그날 종가에 최근 N일 박스로 재설정.
  - mode="wide365"    : 최근 365일 고·저점을 로그 등간격으로 나눈 넓은 그리드(매일 재설정)
  - mode="expand"     : 상장 이후 전체(확장) 고·저점 로그 등간격 그리드(재설정 없음)
* K칸 그리드 -> K+1개 라인 L[0..K]. K개 '페어': i에서 매수 -> i+1에서 매도.
  상태 h = 보유 유닛 수(0..K). h를 가진 상태에서
      다음 매수선 = L[K-h-1], 다음 매도선 = L[K-h+1].
* 박스 재설정 시 목표 보유 h* = K-1-j (j = 종가가 속한 칸; 종가가 박스 위면 0, 아래면 K)
  로 리밸런싱(시장가 9bp): 가격 아래 매수선 L[0..j], 위 매도 유닛 K-1-j개.
  일중 체결은 지정가 4bp(기본)/9bp 병기. 유닛 크기 = 재설정 시점 자본/K.
* 시간봉 경로 가정: 양봉(종가>=시가) O->L->H->C, 음봉 O->H->L->C.
  전날 종가 -> 당일 시가 갭은 단조 이동으로 처리.
* 손절형(stop_pct): 시간봉 저가가 box_low*(1-stop_pct)에 닿으면 전량 손절
  (스톱가 체결, 시장가 9bp) 후 정지. 이후 일봉 종가가 '손절 당시 박스 하단'을
  다시 회복하면 재가동(그날 종가에 새 박스로 리밸런싱).
* 매도 손익은 평균단가 기준(평균 매입단가 대비 수익률, 왕복 비용 차감).
"""
from __future__ import annotations

from bisect import bisect_left, bisect_right

import numpy as np

from common import COST, COST_LIMIT, START, Data


def _box_series(D: Data, N: int, mode: str):
    """t 시점까지(포함)의 박스 lo/hi. roll/wide: 최근 N일(초기 부족분은 있는 만큼)."""
    n = D.n
    if mode == "expand":
        return np.minimum.accumulate(D.l), np.maximum.accumulate(D.h)
    lo = np.empty(n)
    hi = np.empty(n)
    for t in range(n):
        a = max(0, t - N + 1)
        lo[t] = D.l[a:t + 1].min()
        hi[t] = D.h[a:t + 1].max()
    return lo, hi


def _levels(lo, hi, K, log):
    if log:
        return np.exp(np.linspace(np.log(lo), np.log(hi), K + 1))
    return np.linspace(lo, hi, K + 1)


def _target_h(L, K, price):
    j = bisect_right(L, price) - 1  # -1 .. K
    return max(0, min(K, K - 1 - j))


def run_grid(D: Data, K: int = 10, N: int = 14, mode: str = "roll",
             policy: str = "daily", stop_pct: float | None = None,
             fee: float = COST_LIMIT, fee_rebal: float = COST) -> dict:
    n = D.n
    c = D.c
    hh, hl, hc, ho = D.hh, D.hl, D.hc, D.ho
    box_lo, box_hi = _box_series(D, N, mode)
    log = mode in ("wide365", "expand")

    cash = 1.0
    h = 0
    u = 0.0
    avg_cost = 0.0            # 보유 유닛 평균 매입단가 (비용 제외)
    L = None
    lo_cur = hi_cur = None
    paused = False
    stop_box_low = None
    grid_sells: list[dict] = []
    rebal_sells: list[dict] = []
    stops: list[dict] = []
    equity = np.ones(n)
    rebal_count = 0
    rebal_notional = 0.0
    fee_total = 0.0

    def buy_arrive(lo_idx: int, hi_idx: int):
        nonlocal cash, h, avg_cost
        for i in range(hi_idx, lo_idx - 1, -1):
            px = L[i]
            qty_old = h * u
            qty_new = qty_old + u
            avg_cost = (avg_cost * qty_old + px * u) / qty_new if qty_new > 0 else px
            cash -= u * px * (1 - fee)
            h += 1

    def sell_arrive(lo_idx: int, hi_idx: int, t: int):
        nonlocal cash, h
        for i in range(lo_idx, hi_idx):
            px = float(L[i])
            cash += u * px * (1 - fee)
            h -= 1
            if avg_cost > 0:
                ret = (px * (1 - fee) / (avg_cost * (1 + fee)) - 1) * 100
                grid_sells.append(dict(day=t, buy_px=float(avg_cost), sell_px=px, ret_pct=ret))

    def reset_box_at_close(t: int) -> float:
        """t일 종가에 새 박스(최근 N일, box[t])로 재설정 + 목표 h로 리밸런싱."""
        nonlocal cash, h, u, L, avg_cost, rebal_count, rebal_notional, fee_total, lo_cur, hi_cur
        E = cash + h * u * c[t]
        px = c[t]
        lo_new, hi_new = box_lo[t], box_hi[t]
        Lt = _levels(lo_new, hi_new, K, log)
        ht = _target_h(Lt, K, px) if lo_new < hi_new else 0
        unew = E / (K * px)
        qty_now = h * u
        qty_new = ht * unew
        dq = qty_new - qty_now
        fee_amt = abs(dq) * px * fee_rebal
        fee_total += fee_amt
        if abs(dq) > 1e-18:
            rebal_count += 1
            rebal_notional += abs(dq) * px / max(E, 1e-12)
            if dq > 0:
                avg_cost = ((avg_cost * qty_now + px * dq) / qty_new) if qty_new > 0 else px
            elif avg_cost > 0:
                ret = (px * (1 - fee_rebal) / (avg_cost * (1 + fee_rebal)) - 1) * 100
                rebal_sells.append(dict(day=t, buy_px=float(avg_cost), sell_px=float(px), ret_pct=ret))
        h = ht
        u = unew
        cash = E - fee_amt - h * u * px
        L = Lt
        lo_cur, hi_cur = float(lo_new), float(hi_new)
        return cash + h * u * px

    # ---------------- 초기 상태 (START-1 종가에 첫 박스로 리밸런싱)
    reset_box_at_close(START - 1)

    for t in range(START, n):
        prev_close = c[t - 1]
        stop_px = lo_cur * (1.0 - stop_pct) if (stop_pct is not None) else None
        stopped_today = False
        E_before = cash + h * u * prev_close

        if paused:
            # 손절 후 정지 중: 현금 보유, 종가가 손절 당시 박스 하단을 회복하면 재가동
            if stop_box_low is not None and c[t] > stop_box_low:
                paused = False
                equity[t] = reset_box_at_close(t)
            else:
                equity[t] = cash
            continue

        # --- 갭: 전날 종가 -> 당일 시가
        op = ho[t, 0]
        if op < prev_close and h > 0 and stop_px is not None and op <= stop_px:
            cash += h * u * op * (1 - COST)
            stops.append(dict(day=t, year=int(str(D.days[t])[:4]), stop_px=float(stop_px),
                              box_low=float(lo_cur), fill_px=float(op),
                              loss_vs_prev_close_pct=round((cash / E_before - 1) * 100, 2)))
            h = 0
            paused = True
            stop_box_low = float(lo_cur)
            stopped_today = True
        elif op < prev_close and 0 < h < K:
            hi_idx = K - h - 1
            li = bisect_left(L, op, 0, hi_idx + 1)
            if li <= hi_idx:
                buy_arrive(li, hi_idx)
        elif op > prev_close and h > 0:
            si = K - h + 1
            ri = bisect_right(L, op, si, K + 1)
            if ri > si:
                sell_arrive(si, ri, t)

        if not stopped_today:
            for k in range(24):
                h_open, h_high, h_low, h_close = ho[t, k], hh[t, k], hl[t, k], hc[t, k]
                if h_close >= h_open:
                    moves = ((h_open, h_low), (h_low, h_high), (h_high, h_close))
                else:
                    moves = ((h_open, h_high), (h_high, h_low), (h_low, h_close))
                for a, b in moves:
                    if b < a:  # 하락: 매수 -> 스톱
                        if h < K:
                            hi_idx = K - h - 1
                            li = bisect_left(L, b, 0, hi_idx + 1)
                            if li <= hi_idx:
                                buy_arrive(li, hi_idx)
                        if stop_px is not None and h > 0 and b <= stop_px:
                            fill = stop_px if stop_px < a else a
                            cash += h * u * fill * (1 - COST)
                            stops.append(dict(day=t, year=int(str(D.days[t])[:4]),
                                              stop_px=float(stop_px), box_low=float(lo_cur),
                                              fill_px=float(fill),
                                              loss_vs_prev_close_pct=round((cash / E_before - 1) * 100, 2)))
                            h = 0
                            paused = True
                            stop_box_low = float(lo_cur)
                            stopped_today = True
                            break
                    elif b > a:  # 상승: 매도
                        if h > 0:
                            si = K - h + 1
                            ri = bisect_right(L, b, si, K + 1)
                            if ri > si:
                                sell_arrive(si, ri, t)
                if stopped_today:
                    break

        E_close = cash + h * u * c[t]

        # --- 종가 처리
        if paused:
            # 오늘 손절됨: 현금 유지(재가동은 다음날 이후 종가가 stop_box_low 회복 시)
            pass
        elif policy == "daily":
            E_close = reset_box_at_close(t)
        elif policy == "breakout":
            if c[t] < lo_cur or c[t] > hi_cur:
                E_close = reset_box_at_close(t)

        equity[t] = E_close

    r = np.zeros(n)
    r[START:] = equity[START:] / np.concatenate([[1.0], equity[START:-1]]) - 1.0

    return dict(equity=equity, r=r, grid_sells=grid_sells, rebal_sells=rebal_sells,
                stops=stops, rebal_count=rebal_count,
                rebal_turnover=round(float(rebal_notional), 2), fee_total=round(float(fee_total), 4),
                K=K, N=N, mode=mode, policy=policy, stop_pct=stop_pct, fee=fee)


def summarize_grid(res: dict, D: Data) -> dict:
    gs = res["grid_sells"]
    rs = res["rebal_sells"]
    yrs = D.years
    rets = [x["ret_pct"] for x in gs]
    all_rets = rets + [x["ret_pct"] for x in rs]
    n_profit = sum(1 for x in all_rets if x > 0)
    n_sells = len(all_rets)
    out = dict(
        grid_sells=len(gs),
        grid_sell_win_rate_pct=round(100 * sum(1 for x in rets if x > 0) / len(rets), 1) if rets else None,
        grid_sell_mean_pct=round(float(np.mean(rets)), 3) if rets else None,
        grid_sells_per_year=round(len(gs) / yrs, 1),
        days_per_grid_sell=round(365.25 * yrs / len(gs), 2) if gs else None,
        rebal_sells=len(rs),
        total_sells=n_sells,
        total_sells_per_year=round(n_sells / yrs, 1),
        days_per_sell=round(365.25 * yrs / n_sells, 2) if n_sells else None,
        days_per_profit_take=round(365.25 * yrs / n_profit, 2) if n_profit else None,
        sell_win_rate_pct=round(100 * n_profit / n_sells, 1) if n_sells else None,
        worst_sell_pct=round(float(min(all_rets)), 2) if all_rets else None,
        stop_events=len(res["stops"]),
        stop_worst_pct=round(min([s["loss_vs_prev_close_pct"] for s in res["stops"]]), 2) if res["stops"] else None,
        rebal_count=res["rebal_count"],
        rebal_turnover=round(float(res["rebal_turnover"]), 1),
        fee_total_pct=round(float(res["fee_total"]) * 100, 1),
    )
    return out


if __name__ == "__main__":
    import time
    from common import slice_metrics
    D = Data()
    for pol in ("daily", "breakout"):
        for stop in (None, 0.05):
            t0 = time.time()
            res = run_grid(D, K=10, N=14, mode="roll", policy=pol, stop_pct=stop)
            m, _ = slice_metrics(res["r"], D)
            s = summarize_grid(res, D)
            print(f"[{pol} stop={stop}] {round(time.time()-t0,2)}s CAGR {m['cagr_pct']}% MDD {m['mdd_pct']}% "
                  f"Calmar {m['calmar']} Sharpe {m['sharpe']} IS {m['is_cagr_pct']} OOS {m['oos_cagr_pct']} "
                  f"trades {s['grid_sells']} win {s['grid_sell_win_rate_pct']} stops {s['stop_events']}")
