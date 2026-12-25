"""자동 빗각(추세선) 작도 + 전략 (A) 저항 빗각 돌파 매수 / (B) 지지 빗각 터치 반등 매수.

* 스윙 피벗: 고점 i = high[i]가 [i-w, i+w] 창의 최대(좌측에 동일값 없음),
  저점 i = low[i]가 창의 최소. 피벗은 i+w 시점에 '확정' → t시점에는 i <= t-w 인 피벗만 사용(룩어헤드 0).
* 빗각(추세선) 후보: 최근 M개 확정 피벗 중 두 개 (a<b)를 이은 직선.
  - 저항 빗각: 고점 피벗 두 개, 우하향(slope<0), a 이후 t-1일까지 어떤 고가도 선을 상방 0.2% 넘게
    뚫지 않음(위반 없음).
  - 지지 빗각: 저점 피벗 두 개, 우상향(slope>0), a 이후 t-1일까지 어떤 저가도 선을 하방 0.2% 넘게
    뚫지 않음.
  - 여러 후보가 유효하면 가장 최근 피벗(b가 큰) 쌍을 선택. 선은 t일 종가 시점까지 연장.
* 신호는 t일 종가, 체결은 t+1일 시가(편도 9bp). 롱온리·현금, 손절은 시간봉 저가 기준.
"""
from __future__ import annotations

from bisect import bisect_right

import numpy as np

from common import COST, START, Data, slice_metrics, trade_stats


def find_pivots(D: Data, w: int):
    n = D.n
    ph = np.zeros(n, bool)
    pl = np.zeros(n, bool)
    h, l = D.h, D.l
    for i in range(w, n - w):
        if h[i] == h[i - w:i + w + 1].max() and h[i] > h[i - w:i].max():
            ph[i] = True
        if l[i] == l[i - w:i + w + 1].min() and l[i] < l[i - w:i].min():
            pl[i] = True
    return ph, pl


class Lines:
    """(w, M) 별 자동 빗각: t일 종가 시점의 저항/지지 선 값과 메타."""

    def __init__(self, D: Data, w: int = 3, M: int = 6, viol_tol: float = 0.002):
        self.D = D
        self.w = w
        self.M = M
        self.viol_tol = viol_tol
        n = D.n
        self.ph, self.pl = find_pivots(D, w)
        self.rline = np.full(n, np.nan)
        self.sline = np.full(n, np.nan)
        self.rmeta = [None] * n   # (a, b, slope)
        self.smeta = [None] * n
        h, l = D.h, D.l
        ph_idx = np.flatnonzero(self.ph)
        pl_idx = np.flatnonzero(self.pl)

        for t in range(w, n):
            # --- 저항 (하락 빗각)
            k = bisect_right(ph_idx, t - w)
            cand = ph_idx[max(0, k - M):k]
            for yi in range(len(cand) - 1, 0, -1):
                b = int(cand[yi])
                found = False
                for xi in range(yi - 1, -1, -1):
                    a = int(cand[xi])
                    if h[b] >= h[a]:
                        continue
                    slope = (h[b] - h[a]) / (b - a)
                    if t - 1 > a:
                        j = np.arange(a + 1, t)
                        lv = h[a] + slope * (j - a)
                        if not np.all(h[j] <= lv * (1 + viol_tol)):
                            continue
                    self.rline[t] = h[a] + slope * (t - a)
                    self.rmeta[t] = (a, b, slope)
                    found = True
                    break
                if found:
                    break
            # --- 지지 (상승 빗각)
            k = bisect_right(pl_idx, t - w)
            cand = pl_idx[max(0, k - M):k]
            for yi in range(len(cand) - 1, 0, -1):
                b = int(cand[yi])
                found = False
                for xi in range(yi - 1, -1, -1):
                    a = int(cand[xi])
                    if l[b] <= l[a]:
                        continue
                    slope = (l[b] - l[a]) / (b - a)
                    if t - 1 > a:
                        j = np.arange(a + 1, t)
                        lv = l[a] + slope * (j - a)
                        if not np.all(l[j] >= lv * (1 - viol_tol)):
                            continue
                    self.sline[t] = l[a] + slope * (t - a)
                    self.smeta[t] = (a, b, slope)
                    found = True
                    break
                if found:
                    break

    def line_value(self, meta, t: float) -> float:
        a, b, slope = meta
        return self.D.h[a] + slope * (t - a) if meta in self._h_meta() else self.D.l[a] + slope * (t - a)

    def _h_meta(self):
        return set(m for m in self.rmeta if m is not None)


# ------------------------------------------------------------------ strategies
def run_trendline(D: Data, L: Lines, strategy: str = "A", exit_mode: str = "support",
                  stop: float | None = None, buf: float = 0.0, cost: float = COST) -> dict:
    """strategy 'A' = 저항 빗각 돌파 매수 / 'B' = 지지 빗각 터치 반등 매수.
    exit_mode: A -> 'support' | 'support_failed' ; B -> 'resistance' | 'line_break'
    """
    n = D.n
    rline, sline = L.rline, L.sline
    rmeta, smeta = L.rmeta, L.smeta

    cash = 1.0
    qty = 0.0
    open_tr = None
    trades = []
    equity = np.ones(n)
    pending_buy = False
    pending_sell = False
    blocked = False
    entry_line = None  # (meta, kind) for failed-breakout exit
    signals = 0

    for t in range(START, n):
        # ---- 시가 체결
        if qty > 0 and pending_sell:
            px = D.o[t]
            cash = qty * px * (1 - cost)
            qty = 0.0
            open_tr.update(exit_idx=t, exit_px=px, held=t - open_tr["entry_idx"], reason="exit",
                           ret_pct=(px * (1 - cost) / (open_tr["entry_px"] * (1 + cost)) - 1) * 100)
            trades.append(open_tr)
            open_tr = None
            pending_sell = False
            blocked = True
            entry_line = None
        elif qty == 0 and pending_buy and not blocked:
            px = D.o[t]
            qty = cash * (1 - cost) / px
            cash = 0.0
            open_tr = dict(entry_idx=t, exit_idx=n, entry_px=px, exit_px=np.nan, ret_pct=np.nan,
                           held=0, reason="open", strategy=strategy, exit_mode=exit_mode,
                           stop=stop, buf=buf)
            pending_buy = False

        # ---- 당일 손절 (시간봉)
        stopped_today = False
        if qty > 0 and stop is not None:
            stop_px = open_tr["entry_px"] * (1 - stop)
            for k in range(24):
                if D.hl[t, k] <= stop_px:
                    fill = stop_px if D.ho[t, k] > stop_px else D.ho[t, k]
                    cash = qty * fill * (1 - cost)
                    qty = 0.0
                    open_tr.update(exit_idx=t, exit_px=fill, held=t - open_tr["entry_idx"],
                                   reason="stop",
                                   ret_pct=(fill * (1 - cost) / (open_tr["entry_px"] * (1 + cost)) - 1) * 100)
                    trades.append(open_tr)
                    open_tr = None
                    pending_sell = False
                    blocked = True
                    stopped_today = True
                    break
        if stopped_today:
            equity[t] = cash
            blocked = False
            continue

        # ---- 종가 신호
        if qty > 0:
            equity[t] = qty * D.c[t]
            c = D.c[t]
            if strategy == "A":
                hit = False
                if np.isfinite(sline[t]) and c < sline[t]:
                    hit = True
                if exit_mode == "support_failed" and entry_line is not None:
                    meta, kind = entry_line
                    if kind == "r":
                        a, b, slope = meta
                        lv = D.h[a] + slope * (t - a)
                        if c < lv:
                            hit = True
                if hit:
                    pending_sell = True
            else:  # B
                hit = False
                if exit_mode == "resistance":
                    if np.isfinite(rline[t]) and c >= rline[t]:
                        hit = True
                elif exit_mode == "line_break":
                    if np.isfinite(sline[t]) and c < sline[t]:
                        hit = True
                if hit:
                    pending_sell = True
        else:
            equity[t] = cash
            c = D.c[t]
            if (not blocked) and (not pending_buy):
                if strategy == "A":
                    if np.isfinite(rline[t]) and c > rline[t] * (1 + buf):
                        pending_buy = True
                        entry_line = (rmeta[t], "r")
                        signals += 1
                else:  # B: 지지 빗각 터치 후 종가가 선 위
                    if (np.isfinite(sline[t]) and D.l[t] <= sline[t] * (1 + buf)
                            and c > sline[t]):
                        pending_buy = True
                        entry_line = (smeta[t], "s")
                        signals += 1
        blocked = False

    if qty > 0 and open_tr is not None:
        px = D.c[-1]
        open_tr.update(exit_idx=n - 1, exit_px=px, held=n - 1 - open_tr["entry_idx"], reason="period_end",
                       ret_pct=(px * (1 - cost) / (open_tr["entry_px"] * (1 + cost)) - 1) * 100)
        trades.append(open_tr)

    r = np.zeros(n)
    r[START:] = equity[START:] / np.concatenate([[1.0], equity[START:-1]]) - 1.0
    return dict(equity=equity, r=r, trades=trades, signals=signals)


def summarize_tl(res: dict, D: Data) -> dict:
    tr = res["trades"]
    rets = [t["ret_pct"] for t in tr if np.isfinite(t["ret_pct"])]
    holds = [t["held"] for t in tr]
    out = trade_stats(rets, holds)
    out.pop("avg_hold_days", None)
    out["avg_hold_days"] = round(float(np.mean(holds)), 1) if holds else None
    out["stop_exits"] = sum(1 for t in tr if t["reason"] == "stop")
    out["exit_signals"] = sum(1 for t in tr if t["reason"] == "exit")
    out["signals"] = res["signals"]
    return out


def line_stats(L: Lines) -> dict:
    D = L.D
    valid_r = np.isfinite(L.rline[START:])
    valid_s = np.isfinite(L.sline[START:])

    def episodes(mask):
        # 유효 일수와 '연속 구간' 수
        m = mask.astype(int)
        starts = int(np.sum(np.diff(np.concatenate([[0], m])) == 1))
        return int(m.sum()), starts

    r_days, r_ep = episodes(valid_r)
    s_days, s_ep = episodes(valid_s)
    return dict(w=L.w, M=L.M, pivot_highs=int(L.ph.sum()), pivot_lows=int(L.pl.sum()),
                rline_days_pct=round(100 * r_days / len(valid_r), 1), rline_episodes=r_ep,
                sline_days_pct=round(100 * s_days / len(valid_s), 1), sline_episodes=s_ep)


if __name__ == "__main__":
    import time
    D = Data()
    t0 = time.time()
    L = Lines(D, w=3, M=6)
    print("lines built", round(time.time() - t0, 2), "s", line_stats(L))
    for strat, em, stops in (("A", "support", (None,)), ("A", "support_failed", (None, 0.05)),
                             ("B", "resistance", (0.02, 0.04)), ("B", "line_break", (None, 0.04))):
        for st in stops:
            res = run_trendline(D, L, strategy=strat, exit_mode=em, stop=st)
            m, _ = slice_metrics(res["r"], D)
            s = summarize_tl(res, D)
            print(f"{strat} {em:14s} stop={st} CAGR {m['cagr_pct']:7.2f} MDD {m['mdd_pct']:6.2f} "
                  f"Calmar {m['calmar']:5.2f} Sharpe {m['sharpe']:5.2f} IS {m['is_cagr_pct']:6.2f} "
                  f"OOS {m['oos_cagr_pct']:7.2f} tr {s['trades']:3d} win {s['win_rate_pct']} PF {s['profit_factor']} worst {s['worst_trade_pct']}")
