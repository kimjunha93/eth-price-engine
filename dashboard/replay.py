"""Frozen hourly experiment. No network or parameter selection."""

import csv
import sys
from collections import defaultdict
from datetime import datetime, timedelta
from statistics import median
from verified import KST, DAY, v7, simulate, analogs, distress, validate


def daily(path, hour, delay):
    groups = defaultdict(list)
    with open(path) as f:
        for r in csv.reader(f):
            if r[0] == "date":
                continue
            dt = datetime.fromisoformat(r[0])
            if dt.tzinfo is None:
                raise ValueError("timezone required")
            dt = dt.astimezone(KST)
            start = (dt - timedelta(hours=hour)).replace(hour=hour, minute=0, second=0)
            if "2021-01-01" <= str(start.date()) <= "2026-12-17":
                groups[start].append((dt, *map(float, r[1:6])))
    rows, incomplete, delayed = [], 0, 0
    for start, g in sorted(groups.items()):
        g.sort()
        if len({x[0] for x in g}) != len(g):
            raise ValueError("duplicate hour")
        incomplete += len(g) != 24
        quote = next(
            x for x in g if x[0] >= start + timedelta(hours=delay) and x[5] > 0
        )
        delayed += quote[0] != start + timedelta(hours=delay)
        rows.append(
            [
                start.isoformat(),
                quote[1],
                g[-1][4],
                max(x[2] for x in g),
                min(x[3] for x in g),
                sum(x[5] for x in g),
            ]
        )
    first = datetime(2021, 1, 1, hour, tzinfo=KST)
    end = datetime(2026, 12, 18, hour, tzinfo=KST)
    return validate(rows, (end - first).days, end), incomplete, delayed


def evaluate(b, start, fee, slip, same=False):
    sig = v7.v7_signal_series([(r[0], r[2]) for r in b])
    result = simulate(b, start, fee, slip, same, sig)
    # Independent implementation of the decision using only past prices.
    from verified import boundary

    c = [r[2] for r in b]
    alt = ["LONG" if c[i] > boundary(c[:i]) else "CASH" for i in range(20, len(c))]
    if alt != sig[20:]:
        raise AssertionError("boundary disagrees with reference")
    assert result == simulate(b, start, fee, slip, same, sig[:20] + alt)
    return result


def run(paths):
    print(
        "|종목|마감 KST|체결|편도 수수료 / 슬립 bp|연복리 %|최대낙폭 %|완료 거래|불완전 일수 / 지연 시가 수|"
    )
    print("|---|---|---|---|---|---|---|---|")
    for hour in (0, 9):
        data = {}
        for sym, path in zip(("BTC", "ETH"), paths):
            b, partial, late = daily(path, hour, 0)
            data[sym] = b
            delayed, _, lag = daily(path, hour, 1)
            for label, bars, fee, slip in [
                ("종가 가정", b, 4, 0),
                ("다음 시가", b, 4, 0),
                ("다음 시가", b, 4, 5),
                ("1시간 후", delayed, 4, 5),
                ("1시간 후", delayed, 25, 10),
            ]:
                r = evaluate(bars, 365, fee / 10000, slip / 10000, label == "종가 가정")
                print(
                    f"|{sym}|{hour:02}:00|{label}|{fee} / {slip}|{r['cagr']}|{r['mdd']}|{r['trades']}|{partial} / {lag if bars is delayed else late}|"
                )
        print(
            "\n#### %02d시 기준 연도별 독립 재시작 · 1시간 후 4 / 5 bp · 연복리 / 최대낙폭 (%%)\n"
            % hour
        )
        for s, path in zip(("BTC", "ETH"), paths):
            b, _, _ = daily(path, hour, 1)
            values = []
            for y in range(2022, 2027):
                subset = [r for r in b if int(r[0][:4]) <= y]
                start = next(i for i, r in enumerate(b) if int(r[0][:4]) == y)
                r = simulate(subset, start)
                values.append(f"{y}년 {r['cagr']} / {r['mdd']}")
            print("- " + s + "  " + " · ".join(values))
        print("\n**60일 비중첩 순차 평가**\n")
        forecasts = []
        for n in range(1095, len(b) - 59, 60):
            matches = analogs(data["BTC"][:n], data["ETH"][:n])
            if len(matches) == 3:
                forecasts.append((n, matches))
        for s, bars in data.items():
            pairs = [
                (
                    median(m[s] for m in matches),
                    100 * (bars[n + 59][2] / bars[n - 1][2] - 1),
                )
                for n, matches in forecasts
            ]
            hits = sum((p > 0) == (a > 0) for p, a in pairs)
            pos = sum(a > 0 for _, a in pairs)
            err = sum(abs(p - a) for p, a in pairs) / len(pairs)
            base = sum(abs(a) for _, a in pairs) / len(pairs)
            d = distress(s, bars)
            print(
                f"- {s} 방향 {hits}/{len(pairs)} · 항상 상승 {pos}/{len(pairs)} · 평균 절대오차 {err:.2f}%p · 0% 기준 {base:.2f}%p · 과매도 후 상승 {d['wins']}/{d['n']} · 미결 {d['pending']}"
            )
        print()
        if hour == 0:
            print(
                "|종목|마감 KST|체결|편도 수수료 / 슬립 bp|연복리 %|최대낙폭 %|완료 거래|불완전 일수 / 지연 시가 수|"
            )
            print("|---|---|---|---|---|---|---|---|")


if __name__ == "__main__":
    run(sys.argv[1:3])
