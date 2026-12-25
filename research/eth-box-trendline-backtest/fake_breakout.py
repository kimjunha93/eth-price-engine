"""박스 끝선 / 자동 빗각 끝선의 가짜 돌파 계측 (1시간봉).

정의
----
* 돌파 사건: 1시간봉 종가가 끝선을 p(1% 또는 2%) 이상 넘어 처음 마감한 순간
  (직전 시간봉 종가는 끝선 안쪽).
* 가짜 돌파: 돌파 후 24시간(다음 24개 시간봉 종가) 안에 끝선 안쪽으로 다시 마감.
* 박스 끝선: N일(14/30/60) 고가/저가 — t일 17시 마감 시점까지 N일(롤링) 고·저점을
  t+1일 24개 시간봉에 적용.
* 빗각 끝선: trendline.Lines(w,M) 의 t일 종가 시점 저항/지지 선을 t+1일 시간봉에
  시간 단위로 연장(기울기/24)해 적용.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from common import START, Data
from trendline import Lines

HERE = Path(__file__).resolve().parent
OUT = HERE / "results"
OUT.mkdir(exist_ok=True)


def box_edge_scan(D: Data, N: int, p: float) -> dict:
    """박스 상단/하단 돌파 & 가짜 돌파."""
    n = D.n
    hc = D.hc  # [n,24]
    c_flat = hc.reshape(-1)
    T = c_flat.size
    box_hi = np.empty(n)
    box_lo = np.empty(n)
    for t in range(n):
        a = max(0, t - N + 1)
        box_hi[t] = D.h[a:t + 1].max()
        box_lo[t] = D.l[a:t + 1].min()

    res = {}
    for side in ("up", "down"):
        events = 0
        fakes = 0
        short = 0  # 24시간 관찰 불가
        fwd = []
        for t in range(START, n - 1):
            edge = box_hi[t] if side == "up" else box_lo[t]
            for k in range(24):
                i = (t + 1) * 24 + k  # day t+1 hour k
                cl = c_flat[i]
                prev = c_flat[i - 1]
                if side == "up":
                    cond = (cl >= edge * (1 + p)) and (prev < edge)
                else:
                    cond = (cl <= edge * (1 - p)) and (prev > edge)
                if not cond:
                    continue
                events += 1
                if i + 24 >= T:
                    short += 1
                    continue
                win = c_flat[i + 1:i + 25]
                back = (win < edge).any() if side == "up" else (win > edge).any()
                if back:
                    fakes += 1
                fwd.append((c_flat[i + 24] / cl - 1) * 100)
        res[side] = dict(events=events, fakes=fakes, short=short,
                         fake_pct=round(100 * fakes / max(events - short, 1), 1),
                         fwd24_mean_pct=round(float(np.mean(fwd)), 2) if fwd else None,
                         fwd24_median_pct=round(float(np.median(fwd)), 2) if fwd else None)
    return res


def trendline_scan(D: Data, L: Lines, p: float) -> dict:
    n = D.n
    hc = D.hc
    res = {}
    for side in ("up", "down"):
        line = L.rline if side == "up" else L.sline
        meta = L.rmeta if side == "up" else L.smeta
        base = D.h if side == "up" else D.l
        events = fakes = short = 0
        fwd = []
        for t in range(START, n - 1):
            if meta[t] is None or not np.isfinite(line[t]):
                continue
            a, b, slope = meta[t]
            # 시간봉 k (day t+1) 종가 시각 = t + (k+1)/24
            hrs = t + (np.arange(24) + 1) / 24.0
            lv = base[a] + slope * (hrs - a)
            cl = hc[t + 1]
            # 직전 시간봉 종가와 선: day t 종가(c[t]) 와 선(t)
            prev_cl = np.concatenate([[D.c[t]], cl[:-1]])
            prev_lv = np.concatenate([[line[t]], lv[:-1]])
            if side == "up":
                cond = (cl >= lv * (1 + p)) & (prev_cl < prev_lv)
                back_cond = cl < lv
            else:
                cond = (cl <= lv * (1 - p)) & (prev_cl > prev_lv)
                back_cond = cl > lv
            idx = np.flatnonzero(cond)
            if len(idx) == 0:
                continue
            # 24시간 앞 종가 시리즈 (같은 선을 연장)
            flat_h = t * 24  # day t+1 hour 0 index in flat array
            cf = hc.reshape(-1)
            for k in idx:
                events += 1
                i = (t + 1) * 24 + k
                if i + 24 >= cf.size:
                    short += 1
                    continue
                w_hrs = t + (np.arange(k + 1, k + 25) + 1) / 24.0
                w_lv = base[a] + slope * (w_hrs - a)
                win = cf[i + 1:i + 25]
                back = (win < w_lv).any() if side == "up" else (win > w_lv).any()
                if back:
                    fakes += 1
                fwd.append((win[-1] / cf[i] - 1) * 100)
        res[side] = dict(events=events, fakes=fakes, short=short,
                         fake_pct=round(100 * fakes / max(events - short, 1), 1),
                         fwd24_mean_pct=round(float(np.mean(fwd)), 2) if fwd else None,
                         fwd24_median_pct=round(float(np.median(fwd)), 2) if fwd else None)
    return res


def main():
    D = Data()
    out = {"box": {}, "trendline": {}}
    for N in (14, 30, 60):
        for p in (0.01, 0.02):
            out["box"][f"N{N}_p{int(p*100)}"] = box_edge_scan(D, N, p)
            r = out["box"][f"N{N}_p{int(p*100)}"]
            print(f"BOX N={N} p={int(p*100)}% | 상단: {r['up']} | 하단: {r['down']}")
    for w, M in ((3, 6), (5, 6)):
        L = Lines(D, w=w, M=M)
        for p in (0.01, 0.02):
            key = f"w{w}_M{M}_p{int(p*100)}"
            out["trendline"][key] = trendline_scan(D, L, p)
            r = out["trendline"][key]
            print(f"TL w={w} M={M} p={int(p*100)}% | 저항 상향: {r['up']} | 지지 하향: {r['down']}")
    json.dump(out, open(OUT / "fake_breakout.json", "w"), ensure_ascii=False, indent=1, default=float)


if __name__ == "__main__":
    main()
