"""돈치안 채널 하단 매수 · 중앙/상단 매도 (지지·저항 역추세) 백테스트.

규칙
----
* 채널(일봉 17:00 KST): lower[t] = min(low[t-N..t-1]), upper[t] = max(high[t-N..t-1]),
  mid[t] = (lower+upper)/2. (t 시점까지 확정된 과거 N일; N일 미만 초기 구간은 있는 만큼)
* 진입(무포지션): 종가 t <= lower[t]*(1+tol)  ->  t+1 시가 매수 (편도 9bp)
  - tol=0(하단 종가 이하) / tol=0.02(하단+2% 이내)
  - entry_mode='touch': t일 저가가 limit=lower[t]*(1+tol) 이하로 닿으면 그 가격에 지정가 체결(4bp)
* 청산: 종가 t >= exit_level[t] (exit='mid' 또는 'upper') -> t+1 시가 매도 (9bp)
* 손절(stop): 진입가*(1-stop). 보유 중 시간봉 저가가 손절가에 닿으면 손절가(시가 갭이면 시가) 체결, 9bp.
* 청산한 당일 재진입 금지. 롱온리·현금.
"""
from __future__ import annotations

import numpy as np

from common import COST, COST_LIMIT, START, Data, slice_metrics, trade_stats


def channel(D: Data, N: int):
    """t 시점의 채널 (과거 N일, t 불포함; 초기에는 있는 만큼)."""
    n = D.n
    lower = np.full(n, np.nan)
    upper = np.full(n, np.nan)
    for t in range(1, n):
        a = max(0, t - N)
        lower[t] = D.l[a:t].min()
        upper[t] = D.h[a:t].max()
    return lower, upper


def run_reversion(D: Data, N: int = 20, tol: float = 0.0, exit_level: str = "mid",
                  stop: float | None = None, entry_mode: str = "close",
                  cost: float = COST, cost_limit: float = COST_LIMIT) -> dict:
    n = D.n
    lower, upper = channel(D, N)
    mid = (lower + upper) / 2.0
    lvl = {"mid": mid, "upper": upper}[exit_level]

    cash = 1.0
    qty = 0.0
    open_tr = None
    trades = []
    equity = np.ones(n)
    pending_buy = False
    pending_sell = False
    blocked = False

    for t in range(START, n):
        # ---- 1) 시가 체결 (전날 종가 신호)
        if qty > 0 and pending_sell:
            px = D.o[t]
            cash = qty * px * (1 - cost)
            qty = 0.0
            open_tr.update(exit_idx=t, exit_px=px, held=t - open_tr["entry_idx"], reason="target",
                           ret_pct=(px * (1 - cost) / (open_tr["entry_px"] * (1 + cost)) - 1) * 100)
            trades.append(open_tr)
            open_tr = None
            pending_sell = False
            blocked = True
        elif qty == 0 and pending_buy and not blocked:
            px = D.o[t]
            qty = cash * (1 - cost) / px
            cash = 0.0
            open_tr = dict(entry_idx=t, exit_idx=n, entry_px=px, exit_px=np.nan, ret_pct=np.nan,
                           held=0, reason="open", stop=stop, N=N, tol=tol,
                           exit_level=exit_level, entry_mode=entry_mode)
            pending_buy = False

        # ---- 2) 터치 진입 (지정가)
        if (qty == 0 and entry_mode == "touch" and not blocked and not pending_buy
                and np.isfinite(lower[t])):
            lim = lower[t] * (1 + tol)
            if D.l[t] <= lim:
                fill = min(D.o[t], lim)  # 시가가 이미 아래면 시가 체결
                qty = cash * (1 - cost_limit) / fill
                cash = 0.0
                open_tr = dict(entry_idx=t, exit_idx=n, entry_px=fill, exit_px=np.nan, ret_pct=np.nan,
                               held=0, reason="open", stop=stop, N=N, tol=tol,
                               exit_level=exit_level, entry_mode=entry_mode)

        # ---- 3) 당일 손절 (시간봉 저가)
        stopped_today = False
        if qty > 0 and stop is not None:
            stop_px = open_tr["entry_px"] * (1 - stop)
            for k in range(24):
                if D.hl[t, k] <= stop_px:
                    fill = stop_px if D.ho[t, k] > stop_px else D.ho[t, k]
                    cash = qty * fill * (1 - cost)
                    qty = 0.0
                    sgn = 1 if entry_mode == "touch" else 1
                    c_in = cost_limit if entry_mode == "touch" else cost
                    open_tr.update(exit_idx=t, exit_px=fill, held=t - open_tr["entry_idx"],
                                   reason="stop",
                                   ret_pct=(fill * (1 - cost) / (open_tr["entry_px"] * (1 + c_in)) - 1) * 100)
                    trades.append(open_tr)
                    open_tr = None
                    pending_sell = False
                    blocked = True
                    stopped_today = True
                    break

        # ---- 4) 종가 → 다음날 신호
        if qty > 0:
            equity[t] = qty * D.c[t]
            if (not stopped_today) and np.isfinite(lvl[t]) and D.c[t] >= lvl[t]:
                pending_sell = True
        else:
            equity[t] = cash
            if (not blocked) and (not pending_buy) and np.isfinite(lower[t]):
                if entry_mode == "close" and D.c[t] <= lower[t] * (1 + tol):
                    pending_buy = True
        blocked = False

    if qty > 0 and open_tr is not None:
        px = D.c[-1]
        c_in = cost_limit if entry_mode == "touch" else cost
        open_tr.update(exit_idx=n - 1, exit_px=px, held=n - 1 - open_tr["entry_idx"], reason="period_end",
                       ret_pct=(px * (1 - cost) / (open_tr["entry_px"] * (1 + c_in)) - 1) * 100)
        trades.append(open_tr)

    r = np.zeros(n)
    r[START:] = equity[START:] / np.concatenate([[1.0], equity[START:-1]]) - 1.0
    return dict(equity=equity, r=r, trades=trades)


def summarize_rev(res: dict, D: Data) -> dict:
    tr = res["trades"]
    rets = [t["ret_pct"] for t in tr if np.isfinite(t["ret_pct"])]
    holds = [t["held"] for t in tr]
    out = trade_stats(rets, holds)
    out.pop("avg_hold_days", None)
    out["avg_hold_days"] = round(float(np.mean(holds)), 1) if holds else None
    out["stop_exits"] = sum(1 for t in tr if t["reason"] == "stop")
    out["target_exits"] = sum(1 for t in tr if t["reason"] == "target")
    out["stop_exits_per_year"] = round(out["stop_exits"] / D.years, 2)
    return out


if __name__ == "__main__":
    D = Data()
    for stop in (None, 0.05):
        res = run_reversion(D, N=20, tol=0.02, exit_level="mid", stop=stop)
        m, _ = slice_metrics(res["r"], D)
        print("stop", stop, {k: m[k] for k in ("cagr_pct", "mdd_pct", "calmar", "sharpe", "is_cagr_pct", "oos_cagr_pct")})
        print(summarize_rev(res, D))
    res = run_reversion(D, N=20, tol=0.02, exit_level="mid", stop=None, entry_mode="touch")
    m, _ = slice_metrics(res["r"], D)
    print("touch", {k: m[k] for k in ("cagr_pct", "mdd_pct", "calmar", "sharpe")})
    print(summarize_rev(res, D))
