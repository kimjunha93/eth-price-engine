"""Peak-day / give-back analysis of ETH V7(E1) winning trades (v6exp ETHUSDT daily).

Outputs: research/eth-v7-peak-exit/peak_analysis.json
         research/eth-v7-peak-exit/peak_analysis.md

Universe (reproduced from the brief's file + frozen V7 rules):
  all V7(E1) trades on 2018-08-01..2026-12-08 = 138 trades
  after the 200-day SMA warm-up (signal day has SMA200) = 131 trades
  gross-profitable (exit_px > entry_px, before fees) = 38 ; of them entered below SMA200 = 15
  (= the brief's "132회 / 익절 38건 / 200일선 아래 15건")
"""
import json, math, pathlib, statistics as st
import v7lib as L

OUT = pathlib.Path(__file__).resolve().parent
days, bars = L.load_bars()
F = L.features(days, bars)
ST = L.state_series(days, F)
IDX = {d: i for i, d in enumerate(days)}
RES = L.run_v7(days, bars, ST, F)
TRADES = RES["trades"]


def has200(d): return F[d]["sma200"] is not None
def below200(t): return has200(t["signal_day"]) and F[t["signal_day"]]["c"] < F[t["signal_day"]]["sma200"]
def entry_idx(t): return IDX[t["entry_day"]]
def exit_idx(t): return IDX[t["exit_day"]]
def peak_idx(t):
    a, b = entry_idx(t), exit_idx(t)
    return max(range(a, b), key=lambda i: bars[days[i]]["h"])


WINS = [t for t in TRADES if t["ret_pct"] > 0 or t["gross_pct"] > 0]
WINS_GROSS = [t for t in TRADES if t["gross_pct"] > 0 and has200(t["signal_day"])]
WINS_NET = [t for t in TRADES if t["ret_pct"] > 0 and has200(t["signal_day"])]
BELOW_WINS = [t for t in WINS_GROSS if below200(t)]


def indicator(d):
    f = F[d]
    return dict(
        rsi=f["rsi14"],
        rsi70=f["rsi14"] >= 70, rsi75=f["rsi14"] >= 75, rsi80=f["rsi14"] >= 80,
        hi20=f["hi_sma20"] * 100 if f["hi_sma20"] is not None else None,
        cl20=f["cl_sma20"] * 100 if f["cl_sma20"] is not None else None,
        hi200=f["hi_sma200"] * 100 if f["hi_sma200"] is not None else None,
        cl200=f["cl_sma200"] * 100 if f["cl_sma200"] is not None else None,
        hi_bb=(f["hi_bb_up"] * 100 if f["hi_bb_up"] is not None else None),
        cl_bb=(f["cl_bb_up"] * 100 if f["cl_bb_up"] is not None else None),
        r5=f["ret5"] * 100 if f["ret5"] is not None else None,
        r14=f["ret14"] * 100 if f["ret14"] is not None else None,
        r30=f["ret30"] * 100 if f["ret30"] is not None else None,
        vol=f["vol_rel"], wick=f["wick_up"] * 100,
        touch200=(f["sma200"] is not None and f["h"] >= f["sma200"]),
    )


# ------------------------------------------------------------------ trade rows
def trade_row(t):
    a, b = entry_idx(t), exit_idx(t)
    pi = peak_idx(t)
    pd = days[pi]
    seg = days[a:b]
    fpk = indicator(pd)
    fprev = indicator(days[pi - 1])
    fprev2 = indicator(days[pi - 2])
    fent = indicator(days[a])
    fexit = indicator(days[b - 1])  # last held bar (exit fills next open)
    pkh = bars[pd]["h"]
    rmax = max(F[d]["rsi14"] for d in seg)
    rmax_day = max(seg, key=lambda d: F[d]["rsi14"])
    # prior swing high at least 3 bars before peak
    prior = [d for d in seg if IDX[d] <= pi - 3]
    div = None
    if prior:
        phd = max(prior, key=lambda d: bars[d]["h"])
        div = bool(pkh > bars[phd]["h"] and F[pd]["rsi14"] < F[phd]["rsi14"])
    # did price ever close above SMA200 during the trade (below200 entries only)
    touch_any = any(F[d]["h"] >= F[d]["sma200"] for d in seg if F[d]["sma200"] is not None)
    close_above200_any = any(F[d]["c"] >= F[d]["sma200"] for d in seg if F[d]["sma200"] is not None)
    return dict(
        signal_day=t["signal_day"], entry_day=t["entry_day"], exit_day=t["exit_day"],
        held=b - a, peak_day=pd, days_peak_to_exit=b - pi,
        entry_px=t["entry_px"], exit_px=t["exit_px"], peak_high=pkh,
        ret_net_pct=round(t["ret_pct"], 2), ret_gross_pct=round(t["gross_pct"], 2),
        peak_gain_pct=round((pkh / t["entry_px"] - 1) * 100, 2),
        giveback_pct=round((pkh / t["exit_px"] - 1) * 100, 2),
        capture_ratio=round(((t["exit_px"] / t["entry_px"] - 1) / (pkh / t["entry_px"] - 1) * 100) if pkh > t["entry_px"] else None, 1),
        below200=below200(t), touch200_any=touch_any, close200_any=close_above200_any,
        rsi_peak=round(fpk["rsi"], 1), rsi_prev1=round(fprev["rsi"], 1), rsi_prev2=round(fprev2["rsi"], 1),
        rsi_trade_max=round(rmax, 1), rsi_max_day=rmax_day, rsi_peak_minus_max=round(fpk["rsi"] - rmax, 1),
        rsi_exit=round(fexit["rsi"], 1), rsi_peak_falling=bool(fpk["rsi"] < fprev["rsi"]),
        rsi_divergence=div,
        hi20_peak=fpk["hi20"], cl20_peak=fpk["cl20"], hi20_prev=fprev["hi20"], cl20_prev=fprev["cl20"],
        hi200_peak=fpk["hi200"], cl200_peak=fpk["cl200"],
        hi_bb_peak=fpk["hi_bb"], cl_bb_peak=fpk["cl_bb"], hi_bb_prev=fprev["hi_bb"], cl_bb_prev=fprev["cl_bb"],
        r5_peak=fpk["r5"], r14_peak=fpk["r14"], r30_peak=fpk["r30"],
        r5_prev=fprev["r5"], r14_prev=fprev["r14"], r30_prev=fprev["r30"],
        vol_peak=fpk["vol"], vol_prev=fprev["vol"],
        wick_peak=fpk["wick"], wick_prev=fprev["wick"],
        range_peak=round((bars[pd]["h"] - bars[pd]["l"]) / bars[pd]["c"] * 100, 2),
        touch200_peak=fpk["touch200"],
        close_peak=round(F[pd]["c"], 4), high_peak=pkh, prev_close=round(F[days[pi - 1]]["c"], 4),
        peak_down_day=bool(F[pd]["c"] < F[days[pi - 1]]["c"]),
        peak_close_below_prev=bool(F[pd]["c"] < F[days[pi - 1]]["c"]),
    )


WIN_ROWS = [trade_row(t) for t in WINS_GROSS]
BELOW_ROWS = [r for r in WIN_ROWS if r["below200"]]

# --------------------------------------------------------- base held-day table
HELD = []
for t in TRADES:
    a, b = entry_idx(t), exit_idx(t)
    pi = peak_idx(t)
    pkh = bars[days[pi]]["h"]
    win = t["gross_pct"] > 0
    gap = (pkh / t["exit_px"] - 1) * 100
    for i in range(a, b):
        d = days[i]
        nxt = bars[days[i + 1]]["o"] if i + 1 < len(days) else None
        HELD.append(dict(
            day=d, i=i, trade=t, win=win, is_peak=(i == pi),
            peak_prox=(bars[d]["h"] >= 0.9 * pkh),
            improve=(nxt / t["exit_px"] - 1) * 100 if nxt else None,
            below200=below200(t),
            ind=indicator(d),
        ))


def freq_cond(rows, key, cond):
    return sum(1 for r in rows if cond(r)) / len(rows) * 100 if rows else 0.0


# indicator catalogue: (key, label, predicate on row-dict with peak/prev fields)
PEAK_IND = [
    ("rsi70", "RSI14 ≥ 70", lambda d: d["rsi70"]),
    ("rsi75", "RSI14 ≥ 75", lambda d: d["rsi75"]),
    ("rsi80", "RSI14 ≥ 80", lambda d: d["rsi80"]),
    ("rsi_peak70", "RSI14 ≥ 70 & 전일보다 하락(꺾임)", lambda d: d["rsi"] >= 70 and d.get("rsi_prev") is not None and d["rsi"] < d["rsi_prev"]),
    ("rsi_peak75", "RSI14 ≥ 75 & 전일보다 하락(꺾임)", lambda d: d["rsi"] >= 75 and d.get("rsi_prev") is not None and d["rsi"] < d["rsi_prev"]),
    ("hi20_15", "20일선 이격(고가) ≥ +15%", lambda d: d["hi20"] is not None and d["hi20"] >= 15),
    ("hi20_20", "20일선 이격(고가) ≥ +20%", lambda d: d["hi20"] is not None and d["hi20"] >= 20),
    ("hi20_25", "20일선 이격(고가) ≥ +25%", lambda d: d["hi20"] is not None and d["hi20"] >= 25),
    ("cl20_15", "20일선 이격(종가) ≥ +15%", lambda d: d["cl20"] is not None and d["cl20"] >= 15),
    ("cl20_20", "20일선 이격(종가) ≥ +20%", lambda d: d["cl20"] is not None and d["cl20"] >= 20),
    ("bb_touch", "20일 볼밴 상단(+2σ) 장중 돌파", lambda d: d["hi_bb"] is not None and d["hi_bb"] > 0),
    ("bb_touch_return", "볼밴 상단 돌파 후 종가 복귀", lambda d: d["hi_bb"] is not None and d["hi_bb"] > 0 and d["cl_bb"] < 0),
    ("bb_close_return", "볼밴 상단 종가 돌파 후 복귀", lambda d: d["cl_bb_prev"] is not None and d["cl_bb_prev"] > 0 and d["cl_bb"] < 0),
    ("r5_10", "5일 수익률 ≥ +10%", lambda d: d["r5"] is not None and d["r5"] >= 10),
    ("r14_20", "14일 수익률 ≥ +20%", lambda d: d["r14"] is not None and d["r14"] >= 20),
    ("r30_30", "30일 수익률 ≥ +30%", lambda d: d["r30"] is not None and d["r30"] >= 30),
    ("r30_50", "30일 수익률 ≥ +50%", lambda d: d["r30"] is not None and d["r30"] >= 50),
    ("wick30", "윗꼬리 ≥ 당일 범위 30%", lambda d: d["wick"] >= 30),
    ("wick50", "윗꼬리 ≥ 당일 범위 50%", lambda d: d["wick"] >= 50),
    ("vol15", "거래량 ≥ 20일 평균 1.5배", lambda d: d["vol"] is not None and d["vol"] >= 1.5),
    ("vol15_wick30", "거래량 1.5배 & 윗꼬리 30%", lambda d: d["vol"] is not None and d["vol"] >= 1.5 and d["wick"] >= 30),
    ("touch200", "200일선 터치(고가 ≥ SMA200)", lambda d: d["touch200"]),
]


def day_rec(r, offset=0):
    """indicator dict of the held day shifted by offset, plus prev-day fields."""
    i = r["i"] + offset
    if i < 0 or i >= len(days):
        return None
    d = indicator(days[i])
    prev = indicator(days[i - 1]) if i > 0 else None
    d["rsi_prev"] = prev["rsi"] if prev else None
    d["cl_bb_prev"] = prev["cl_bb"] if prev else None
    d["down"] = bool(i > 0 and F[days[i]]["c"] < F[days[i - 1]]["c"])
    return d


# base frequency over all held days (day itself, and day before peak)
base_rates = {}
for key, lab, fn in PEAK_IND:
    hits = 0; n = 0
    for i, d in enumerate(days):
        pass
    rows = []
    for r in HELD:
        dd = day_rec(r, 0)
        if dd is None: continue
        rows.append(fn(dd))
    base_rates[key] = round(100 * sum(rows) / len(rows), 1)

# peak-day frequencies (all 38 / below-200 15), peak-1 frequencies
below_held = [r for r in HELD if r["below200"]]
base_below = {}
for key, lab, fn in PEAK_IND:
    rows = []
    for r in below_held:
        dd = day_rec(r, 0)
        if dd is None: continue
        rows.append(fn(dd))
    base_below[key] = round(100 * sum(rows) / len(rows), 1) if rows else None

freq_tbl = []
for key, lab, fn in PEAK_IND:
    def at_peak(rows):
        return at_offset(rows, 0)
    def at_offset(rows, off):
        n = 0; c = 0
        for row in rows:
            pi = IDX[row["peak_day"]] + off
            if pi < 0: continue
            dd = indicator(days[pi])
            prev = indicator(days[pi - 1]) if pi > 0 else None
            dd["rsi_prev"] = prev["rsi"] if prev else None
            dd["cl_bb_prev"] = prev["cl_bb"] if prev else None
            n += 1; c += bool(fn(dd))
        return round(100 * c / n, 1) if n else None
    fp = at_peak(WIN_ROWS); fpb = at_peak(BELOW_ROWS)
    fm1 = at_offset(WIN_ROWS, -1); fm1b = at_offset(BELOW_ROWS, -1)
    base = base_rates[key]
    if key == "touch200":
        # meaningful only for trades entered below SMA200
        base = base_below[key]
        freq_tbl.append(dict(key=key, label="200일선 터치(200일선 아래 진입 거래만)", peak38=None, peak38_below15=fpb,
                             prev1_38=None, prev1_below15=fm1b, base_held=base,
                             lift=round(fpb / base, 2) if (base and fpb is not None) else None))
        continue
    freq_tbl.append(dict(key=key, label=lab, peak38=fp, peak38_below15=fpb,
                         prev1_38=fm1, prev1_below15=fm1b, base_held=base,
                         lift=round(fp / base, 2) if base else None))
freq_tbl.sort(key=lambda x: (-(x["peak38"] if x["peak38"] is not None else -1), -(x["lift"] or 0)))

# ----------------------------------------- day-level trigger precision / alarm
def trigger_table():
    out = []
    tests = [
        ("rsi70", "RSI14 ≥ 70", lambda x: x["rsi"] >= 70),
        ("rsi75", "RSI14 ≥ 75", lambda x: x["rsi"] >= 75),
        ("rsi80", "RSI14 ≥ 80", lambda x: x["rsi"] >= 80),
        ("rsi_peak70", "RSI14 ≥ 70 & 꺾임", lambda x: x["rsi"] >= 70 and x["rsi_prev"] is not None and x["rsi"] < x["rsi_prev"]),
        ("rsi_peak75", "RSI14 ≥ 75 & 꺾임", lambda x: x["rsi"] >= 75 and x["rsi_prev"] is not None and x["rsi"] < x["rsi_prev"]),
        ("hi20_20", "20일선 고가 이격 ≥ +20%", lambda x: x["hi20"] is not None and x["hi20"] >= 20),
        ("hi20_25", "20일선 고가 이격 ≥ +25%", lambda x: x["hi20"] is not None and x["hi20"] >= 25),
        ("cl20_15_down", "20일선 종가 이격 ≥ +15% & 하락일", lambda x: x["cl20"] is not None and x["cl20"] >= 15 and x["down"]),
        ("bb_touch", "볼밴 상단 장중 돌파", lambda x: x["hi_bb"] is not None and x["hi_bb"] > 0),
        ("bb_touch_return", "볼밴 상단 돌파 후 종가 복귀", lambda x: x["hi_bb"] is not None and x["hi_bb"] > 0 and x["cl_bb"] < 0),
        ("bb_close_return", "볼밴 상단 종가 돌파 후 복귀", lambda x: x["cl_bb_prev"] is not None and x["cl_bb_prev"] > 0 and x["cl_bb"] < 0),
        ("r5_10", "5일 수익률 ≥ +10%", lambda x: x["r5"] is not None and x["r5"] >= 10),
        ("r30_30", "30일 수익률 ≥ +30%", lambda x: x["r30"] is not None and x["r30"] >= 30),
        ("r30_50", "30일 수익률 ≥ +50%", lambda x: x["r30"] is not None and x["r30"] >= 50),
        ("r30_50_down", "30일 수익률 ≥ +50% & 하락일", lambda x: x["r30"] is not None and x["r30"] >= 50 and x["down"]),
        ("vol15", "거래량 ≥ 20일 평균 1.5배", lambda x: x["vol"] is not None and x["vol"] >= 1.5),
        ("wick30", "윗꼬리 ≥ 30%", lambda x: x["wick"] >= 30),
        ("wick50", "윗꼬리 ≥ 50%", lambda x: x["wick"] >= 50),
        ("vol15_wick30", "거래량 1.5배 & 윗꼬리 30%", lambda x: x["vol"] is not None and x["vol"] >= 1.5 and x["wick"] >= 30),
        ("touch200", "200일선 터치(200일선 아래 진입 거래만)", lambda x: x["touch200"]),
    ]
    ONLY_BELOW = {"touch200"}
    for key, lab, fn in tests:
        ev = []
        for r in HELD:
            if key in ONLY_BELOW and not r["below200"]:
                continue
            dd = day_rec(r, 0)
            if dd is None: continue
            if fn(dd):
                ev.append((r, dd))
        n = len(ev)
        if not n: continue
        wins = sum(1 for r, _ in ev if r["win"]) / n * 100
        prox = sum(1 for r, _ in ev if r["peak_prox"]) / n * 100
        good = sum(1 for r, _ in ev if r["improve"] is not None and r["improve"] >= 5)
        bad = sum(1 for r, _ in ev if r["improve"] is not None and r["improve"] <= -5)
        avg = st.mean(r["improve"] for r, _ in ev if r["improve"] is not None)
        out.append(dict(key=key, label=lab, events=n, trades=len({id(r["trade"]) for r, _ in ev}),
                        win_pct=round(wins, 1), peak_prox_pct=round(prox, 1),
                        good=good, bad=bad, precision_pct=round(100 * good / max(1, good + bad), 1),
                        false_alarm_pct=round(100 * bad / n, 1), avg_improve_pct=round(avg, 1)))
        out[-1]["_r"] = out[-1]["precision_pct"]
    return out


TRIG = trigger_table()

# --------------------------------------------------------------- summary stats
def dist(vals):
    vals = [v for v in vals if v is not None]
    if not vals: return None
    return dict(n=len(vals), median=round(st.median(vals), 1), mean=round(st.mean(vals), 1),
                p25=round(sorted(vals)[len(vals) // 4], 1), p75=round(sorted(vals)[3 * len(vals) // 4], 1),
                min=round(min(vals), 1), max=round(max(vals), 1))


summary = dict(
    data=dict(file="v6exp/data_usdt/ethusdt_binance_1d.json", days=len(days), first=days[0], last=days[-1]),
    counts=dict(all_trades=len(TRADES), warmup_excluded=len(TRADES) - len([t for t in TRADES if has200(t["signal_day"])]),
                post_warmup_trades=len([t for t in TRADES if has200(t["signal_day"])]),
                net_wins=len([t for t in TRADES if t["ret_pct"] > 0]),
                gross_wins=len(WINS_GROSS), below200_gross_wins=len(BELOW_WINS),
                below200_share_of_gross_wins=round(100 * len(BELOW_WINS) / len(WINS_GROSS), 1)),
    peak_stats=dict(
        days_peak_to_exit=dist([r["days_peak_to_exit"] for r in WIN_ROWS]),
        giveback_pct=dist([r["giveback_pct"] for r in WIN_ROWS]),
        giveback_below200=dist([r["giveback_pct"] for r in BELOW_ROWS]),
        peak_gain_pct=dist([r["peak_gain_pct"] for r in WIN_ROWS]),
        ret_net_pct=dist([r["ret_net_pct"] for r in WIN_ROWS]),
        capture_ratio=dist([r["capture_ratio"] for r in WIN_ROWS]),
        giveback_ge10=sum(1 for r in WIN_ROWS if r["giveback_pct"] >= 10),
        giveback_ge15=sum(1 for r in WIN_ROWS if r["giveback_pct"] >= 15),
        giveback_ge20=sum(1 for r in WIN_ROWS if r["giveback_pct"] >= 20),
        rsi_peak=dist([r["rsi_peak"] for r in WIN_ROWS]),
        rsi_trade_max=dist([r["rsi_trade_max"] for r in WIN_ROWS]),
        rsi_divergence=sum(1 for r in WIN_ROWS if r["rsi_divergence"]),
        rsi_peak_minus_max=dist([r["rsi_peak_minus_max"] for r in WIN_ROWS]),
        rsi_peak_eq_trade_max=sum(1 for r in WIN_ROWS if abs(r["rsi_peak_minus_max"]) < 0.05),
        rsi_peak_falling=sum(1 for r in WIN_ROWS if r["rsi_peak_falling"]),
        hi20_peak=dist([r["hi20_peak"] for r in WIN_ROWS]),
        cl20_peak=dist([r["cl20_peak"] for r in WIN_ROWS]),
        hi200_peak_below=dist([r["hi200_peak"] for r in BELOW_ROWS]),
        touch200_any_below=sum(1 for r in BELOW_ROWS if r["touch200_any"]),
        close200_any_below=sum(1 for r in BELOW_ROWS if r["close200_any"]),
        touch200_peak_below=sum(1 for r in BELOW_ROWS if r["touch200_peak"]),
        peak_down_day=sum(1 for r in WIN_ROWS if r["peak_down_day"]),
        wick_peak=dist([r["wick_peak"] for r in WIN_ROWS]),
        vol_peak=dist([r["vol_peak"] for r in WIN_ROWS]),
        r30_peak=dist([r["r30_peak"] for r in WIN_ROWS]),
        r14_peak=dist([r["r14_peak"] for r in WIN_ROWS]),
        r5_peak=dist([r["r5_peak"] for r in WIN_ROWS]),
    ),
    freq_table=freq_tbl,
    trigger_table=TRIG,
    held_days_base=dict(n=len(HELD), peak_prox_pct=round(100 * sum(1 for r in HELD if r["peak_prox"]) / len(HELD), 1),
                        exact_peak_pct=round(100 * sum(1 for r in HELD if r["is_peak"]) / len(HELD), 1),
                        win_pct=round(100 * sum(1 for r in HELD if r["win"]) / len(HELD), 1)),
)

FOCUS_DATES = ["2020-01-05", "2022-07-15", "2024-11-06", "2025-04-22", "2026-08-17"]
focus = [r for d in FOCUS_DATES for r in WIN_ROWS if r["signal_day"] == d]
summary["focus_cases"] = focus
summary["top_gap_cases"] = sorted(WIN_ROWS, key=lambda r: -r["giveback_pct"])[:8]
summary["win_rows"] = WIN_ROWS

(OUT / "peak_analysis.json").write_text(json.dumps(summary, indent=1, ensure_ascii=False, default=str))

# ------------------------------------------------------------------ md report
def fnum(x, fmt="%.1f"):
    return "-" if x is None else fmt % x

lines = []
lines.append("# ETH V7(E1) 익절 거래 고점 지표 분석\n")
lines.append("데이터 `v6exp/data_usdt/ethusdt_binance_1d.json` (%d일, %s~%s) · 비용 왕복 0.20%% · V7(E1) 재현 거래 %d건(200일선 워밍업 후 %d건) · 비용 전 익절 %d건(200일선 아래 진입 %d건)\n"
             % (len(days), days[0], days[-1], summary["counts"]["all_trades"], summary["counts"]["post_warmup_trades"],
                summary["counts"]["gross_wins"], summary["counts"]["below200_gross_wins"]))
lines.append("## 1. 고점 되돌림(give-back) 요약\n")
ps = summary["peak_stats"]
lines.append("| 항목 | 중앙값 | 평균 | 25% | 75% |\n|---|---|---|---|---|")
for lab, k in [("장중 최고 도달까지(일)", "peak_gain_pct")]:
    pass
lines.append("| 피크일→청산일 (일) | %s | %s | %s | %s |" % (ps["days_peak_to_exit"]["median"], ps["days_peak_to_exit"]["mean"], ps["days_peak_to_exit"]["p25"], ps["days_peak_to_exit"]["p75"]))
lines.append("| 피크 대비 청산가 되돌림(%%p) | %s | %s | %s | %s |" % (ps["giveback_pct"]["median"], ps["giveback_pct"]["mean"], ps["giveback_pct"]["p25"], ps["giveback_pct"]["p75"]))
lines.append("| 최대 상승여력 대비 실제 확보(%%) | %s | %s | %s | %s |" % (ps["capture_ratio"]["median"], ps["capture_ratio"]["mean"], ps["capture_ratio"]["p25"], ps["capture_ratio"]["p75"]))
lines.append("\n되돌림 ≥10%%: %d/38 · ≥15%%: %d/38 · ≥20%%: %d/38\n" % (ps["giveback_ge10"], ps["giveback_ge15"], ps["giveback_ge20"]))
lines.append("## 2. 피크 당일·직전 지표 반복 빈도 (전체 38 / 200일선 아래 15)\n")
lines.append("| 지표 | 피크 당일(38) | 피크-1일(38) | 200일선↓ 피크(15) | 200일선↓ 피크-1(15) | 보유일 전체 기준선 | 배수(lift) |\n|---|---|---|---|---|---|---|")
for x in freq_tbl:
    lines.append("| %s | %s | %s | %s%% | %s%% | %s%% | %s× |" % (
        x["label"], (fnum(x["peak38"]) + "%") if x["peak38"] is not None else "-",
        (fnum(x["prev1_38"]) + "%") if x["prev1_38"] is not None else "-",
        fnum(x["peak38_below15"]), fnum(x["prev1_below15"]),
        fnum(x["base_held"]), fnum(x["lift"], "%.2f")))
lines.append("\n## 3. 트리거별 정밀도/거짓 경보 (보유일 %d일 전체 스캔)\n" % len(HELD))
lines.append("| 트리거 | 이벤트 수 | 관련 거래 | 승리 거래 내 % | 고점 근접(최고가의 90%↑) % | +5%p 이상 개선 | -5%p 이상 악화 | 정밀도 | 거짓경보율 | 평균 개선 |\n|---|---|---|---|---|---|---|---|---|---|")
for t in TRIG:
    lines.append("| %s | %d | %d | %s%% | %s%% | %d | %d | %s%% | %s%% | %+.1f%%p |" % (
        t["label"], t["events"], t["trades"], fnum(t["win_pct"]), fnum(t["peak_prox_pct"]),
        t["good"], t["bad"], fnum(t["precision_pct"]), fnum(t["false_alarm_pct"]), t["avg_improve_pct"]))
lines.append("\n보유일 기준선: 정확한 피크일 %s%% · 고점 근접(90%%↑) %s%% · 승리 거래 내 보유일 %s%%\n" % (
    fnum(summary["held_days_base"]["exact_peak_pct"]), fnum(summary["held_days_base"]["peak_prox_pct"]), fnum(summary["held_days_base"]["win_pct"])))

lines.append("## 4. 집중 케이스 (브리프 5건: 날짜는 진입 신호일)\n")
lines.append("| 신호일 | 진입일 | 피크일 | 청산일 | 보유 | 청산(순) | 청산(비용 전) | 피크 상승 | 되돌림 | 확보율 | RSI(피크/전일/거래최대) | RSI 꺾임 | 이격 high/close(/SMA20) | 볼밴 고점 터치 | 30일 % | 윗꼬리 % | 거래량배 | 200일선 아래 | 피크 200선 터치 |\n|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
for r in focus:
    lines.append("| %s | %s | %s | %s | %s일 | %.1f%% | %.1f%% | +%.1f%% | %.1f%% | %s%% | %.1f/%.1f/%.1f | %s | %+.1f / %+.1f | %s | %.1f | %.0f | %.2f | %s | %s |" % (
        r["signal_day"], r["entry_day"], r["peak_day"], r["exit_day"], r["held"], r["ret_net_pct"], r["ret_gross_pct"],
        r["peak_gain_pct"], r["giveback_pct"], fnum(r["capture_ratio"]), r["rsi_peak"], r["rsi_prev1"], r["rsi_trade_max"],
        "예" if r["rsi_peak_falling"] else "아니오", r["hi20_peak"] or 0, r["cl20_peak"] or 0,
        "예" if (r["hi_bb_peak"] or -1) > 0 else "아니오", r["r30_peak"] or 0, r["wick_peak"] or 0, r["vol_peak"] or 0,
        "예" if r["below200"] else "아니오", "예" if r["touch200_peak"] else "아니오"))

lines.append("\n## 5. 되돌림 상위 8건\n")
lines.append("| 신호일 | 피크일 | 청산일 | 청산(순) | 피크 상승 | 되돌림 | 확보율 | RSI 피크 | 20일 이격(고가) | 볼밴 상단 터치 | 30일 % | 윗꼬리 % | 200선↓ |\n|---|---|---|---|---|---|---|---|---|---|---|---|---|")
for r in summary["top_gap_cases"]:
    lines.append("| %s | %s | %s | %.1f%% | +%.1f%% | %.1f%% | %s%% | %.1f | %+.1f%% | %s | %.1f | %.0f | %s |" % (
        r["signal_day"], r["peak_day"], r["exit_day"], r["ret_net_pct"], r["peak_gain_pct"], r["giveback_pct"],
        fnum(r["capture_ratio"]), r["rsi_peak"], r["hi20_peak"] or 0, "예" if (r["hi_bb_peak"] or -1) > 0 else "아니오",
        r["r30_peak"] or 0, r["wick_peak"] or 0, "예" if r["below200"] else "아니오"))
lines.append("\n## 6. RSI 다이버전스·과열 소멸\n")
lines.append("- 피크일 RSI14 < 직전 스윙고점(3일 이상 전) RSI14이면서 가격은 신고가(약세 다이버전스): %d/38 (%.0f%%)" % (ps["rsi_divergence"], 100 * ps["rsi_divergence"] / 38))
lines.append("- 피크일 RSI14가 거래 중 최대 RSI14보다 낮음: %d/38 · 피크일 RSI가 전일보다 이미 하락: %d/38" % (sum(1 for r in WIN_ROWS if r["rsi_peak_minus_max"] < 0), ps["rsi_peak_falling"]))
lines.append("- 피크일 RSI14 분포: 중앙 %.1f, 25~75%% %.1f~%.1f, 최소 %.1f, 최대 %.1f" % (ps["rsi_peak"]["median"], ps["rsi_peak"]["p25"], ps["rsi_peak"]["p75"], ps["rsi_peak"]["min"], ps["rsi_peak"]["max"]))
lines.append("- 피크일 RSI14 - 거래 중 최대 RSI14: 중앙 %+.1f, 25~75%% %+.1f~%+.1f (피크일이 RSI 정점이었던 거래 %d/38)" % (ps["rsi_peak_minus_max"]["median"], ps["rsi_peak_minus_max"]["p25"], ps["rsi_peak_minus_max"]["p75"], ps["rsi_peak_eq_trade_max"]))
lines.append("- 거래 중 최대 RSI14 분포: 중앙 %.1f, 25~75%% %.1f~%.1f" % (ps["rsi_trade_max"]["median"], ps["rsi_trade_max"]["p25"], ps["rsi_trade_max"]["p75"]))
lines.append("\n## 7. 200일선 아래 진입 15건의 200일선 터치\n")
lines.append("- 거래 중 200일선(고가) 터치: %d/15 · 종가가 200일선 위: %d/15 · 피크 당일 터치: %d/15" % (ps["touch200_any_below"], ps["close200_any_below"], ps["touch200_peak_below"]))
lines.append("- 피크일 고가/SMA200-1: 중앙 %+.1f%%, 25~75%% %+.1f%%~%+.1f%%" % (ps["hi200_peak_below"]["median"], ps["hi200_peak_below"]["p25"], ps["hi200_peak_below"]["p75"]))
(OUT / "peak_analysis.md").write_text("\n".join(lines) + "\n")
print("wrote peak_analysis.json / peak_analysis.md")
print("counts", summary["counts"])
print("base held", summary["held_days_base"])
for x in freq_tbl[:8]:
    print("FREQ", x["label"], x["peak38"], x["prev1_38"], x["peak38_below15"], "base", x["base_held"], "lift", x["lift"])
for t in TRIG:
    print("TRIG %-30s n=%3d ut=%2d win%%=%5.1f prox%%=%5.1f prec=%4.1f false=%4.1f avg=%+5.1f" % (
        t["label"], t["events"], t["trades"], t["win_pct"], t["peak_prox_pct"], t["precision_pct"], t["false_alarm_pct"], t["avg_improve_pct"]))
