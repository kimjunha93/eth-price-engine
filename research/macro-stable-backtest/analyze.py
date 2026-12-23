#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
analyze.py — V7(E1) 기준선 + 스테이블코인 / DXY·금리 / ETH-BTC 순환매 결합 백테스트

규칙
  * 평가 구간: 2018-09-01 ~ 2026-12-23 (UTC 일봉, Binance USDT)
  * IS(전반기): 2018-09-01 ~ 2022-10-31 / OOS(후반기): 2022-11-01 ~ 2026-12-23
  * 체결: t일 종가에 계산한 신호 → t+1일 시가 전량 진입/청산
  * 비용: 왕복 0.1% (매수 0.05% + 매도 0.05%), 스위칭 전략은 매도+매수 0.1%
  * V7(E1): close > SMA20 AND Wilder RSI14 > 50 → 롱, 둘 중 하나라도 이탈 시 다음 날 시가 청산
  * 게이트: V7 신호 AND 게이트(전일 종가 시점 값) → 다음 날 시가 진입; V7 또는 게이트가 깨지면 청산
  * 단독: 게이트만으로 롱/현금
  * 부트스트랩: 원형 블록 부트스트랩(B=2000, 블록 21일, 고정 시드) — 모든 변형이 같은 인덱스를 공유
  * 다중검정: BH-FDR, Bonferroni, White Reality Check(최대통계량)
"""
import json
import os

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
PANEL = os.path.join(HERE, "data", "panel_daily.csv")
RES = os.path.join(HERE, "results")
os.makedirs(RES, exist_ok=True)

EVAL_START = "2018-09-01"
IS_END = "2022-10-31"
OOS_START = "2022-11-01"
FEE = 0.0005          # 한쪽 5bp = 왕복 0.1%
BLOCK = 21
B = 2000
SEED = 20261224

# ------------------------------------------------------------------ data
p_full = pd.read_csv(PANEL, parse_dates=["date"], index_col="date")
dates_all = p_full.index
k0 = int(np.where(dates_all == pd.Timestamp(EVAL_START))[0][0])
p = p_full.iloc[k0:]
dates = p.index
n = len(dates)
years = np.array([d.year for d in dates])
is_mask = dates <= pd.Timestamp(IS_END)
oos_mask = dates >= pd.Timestamp(OOS_START)
assert is_mask.sum() + oos_mask.sum() == n

o_btc, c_btc = p["btc_o"].values, p["btc_c"].values
o_eth, c_eth = p["eth_o"].values, p["eth_c"].values

print(f"eval window {dates[0].date()} ~ {dates[-1].date()}  n={n}")
print(f"IS {is_mask.sum()} days ({dates[0].date()}~{IS_END}) | OOS {oos_mask.sum()} days ({OOS_START}~{dates[-1].date()})")


# ------------------------------------------------------------------ engines
def run_binary(o, c, target, fee=FEE):
    """전량 롱/현금. target[i] = i일 시가에 목표 상태(전일 종가 신호)."""
    cash, sh, hold = 1.0, 0.0, False
    eq = np.empty(len(c))
    trades = []
    pos = np.empty(len(c), dtype=bool)
    ent_i, ent_fill = None, None
    for i in range(len(c)):
        if target[i] and not hold:
            ent_fill = o[i] * (1 + fee)
            sh = cash / ent_fill
            cash = 0.0
            hold = True
            ent_i = i
        elif (not target[i]) and hold:
            fill = o[i] * (1 - fee)
            cash = sh * fill
            sh = 0.0
            hold = False
            trades.append({"entry_date": dates[ent_i].date().isoformat(), "exit_date": dates[i].date().isoformat(),
                           "ret": fill / ent_fill - 1.0, "hold_days": i - ent_i})
        eq[i] = sh * c[i] if hold else cash
        pos[i] = hold
    open_trade = None
    if hold:
        open_trade = {"entry_date": dates[ent_i].date().isoformat(), "exit_date": None,
                      "ret": c[-1] / ent_fill - 1.0, "hold_days": len(c) - 1 - ent_i, "status": "open_mtm"}
    ret = np.empty(len(c))
    ret[0] = eq[0] - 1.0
    ret[1:] = eq[1:] / eq[:-1] - 1.0
    return {"eq": eq, "ret": ret, "pos": pos, "trades": trades, "open_trade": open_trade}


def run_entry_filter(o, c, v7_full, gate_full, fee=FEE):
    """진입 필터 전용: V7 종가신호 AND 게이트일 때만 신규 진입, 청산은 V7 이탈만.
    (보유 중 게이트가 꺼져도 유지 — AND 게이트와 구분되는 별도 설계)"""
    cash, sh, hold = 1.0, 0.0, False
    eq = np.empty(len(c))
    pos = np.empty(len(c), dtype=bool)
    trades = []
    ent_i, ent_fill = None, None
    for i in range(len(c)):
        j = k0 - 1 + i
        if (not hold) and v7_full[j] and gate_full[j]:
            ent_fill = o[i] * (1 + fee)
            sh = cash / ent_fill
            cash = 0.0
            hold = True
            ent_i = i
        elif hold and (not v7_full[j]):
            fill = o[i] * (1 - fee)
            cash = sh * fill
            sh = 0.0
            hold = False
            trades.append({"entry_date": dates[ent_i].date().isoformat(), "exit_date": dates[i].date().isoformat(),
                           "ret": fill / ent_fill - 1.0, "hold_days": i - ent_i})
        eq[i] = sh * c[i] if hold else cash
        pos[i] = hold
    ret = np.empty(len(c))
    ret[0] = eq[0] - 1.0
    ret[1:] = eq[1:] / eq[:-1] - 1.0
    open_trade = None
    if hold:
        open_trade = {"entry_date": dates[ent_i].date().isoformat(), "exit_date": None,
                      "ret": c[-1] / ent_fill - 1.0, "hold_days": len(c) - 1 - ent_i, "status": "open_mtm"}
    return {"eq": eq, "ret": ret, "pos": pos, "trades": trades, "open_trade": open_trade}


def run_switch(o1, c1, o2, c2, desired, fee=FEE):
    """한 계좌로 BTC(1)/ETH(2)/현금(0) 중 하나를 보유. desired[i] = i일 시가 목표 자산."""
    cash, units1, units2 = 1.0, 0.0, 0.0
    cur = 0
    eq = np.empty(len(desired))
    n_switches = 0
    pos = np.empty(len(desired), dtype=int)
    for i in range(len(desired)):
        d = int(desired[i])
        if d != cur:
            # sell current at open
            if cur == 1:
                cash = units1 * o1[i] * (1 - fee)
                units1 = 0.0
            elif cur == 2:
                cash = units2 * o2[i] * (1 - fee)
                units2 = 0.0
            # buy desired at open
            if d == 1:
                units1 = cash / (o1[i] * (1 + fee))
                cash = 0.0
            elif d == 2:
                units2 = cash / (o2[i] * (1 + fee))
                cash = 0.0
            n_switches += 1
            cur = d
        if cur == 1:
            eq[i] = units1 * c1[i]
        elif cur == 2:
            eq[i] = units2 * c2[i]
        else:
            eq[i] = cash
        pos[i] = cur
    ret = np.empty(len(desired))
    ret[0] = eq[0] - 1.0
    ret[1:] = eq[1:] / eq[:-1] - 1.0
    # round-trip trade count: switches + 1 if any position held
    return {"eq": eq, "ret": ret, "pos": pos, "n_switches": n_switches,
            "n_trades": n_switches + (1 if pos.sum() > 0 else 0)}


def exp_ret(desired_full):
    """전일 종가까지의 목표(자산/게이트) → 평가일 시가에 적용할 목표로 shift 1일."""
    return desired_full[k0 - 1:len(dates_all) - 1]


# ------------------------------------------------------------------ metrics
def max_dd(eq):
    e = np.r_[1.0, eq]
    cm = np.maximum.accumulate(e)
    return float((e / cm - 1.0).min())


def metrics(ret, mask=None, names=None):
    """ret: 평가일 일별 수익률. mask 로 IS/OOS 분리."""
    r = ret if mask is None else ret[mask]
    dd = dates if mask is None else dates[mask]
    if len(r) < 5:
        return {}
    e = np.cumprod(1.0 + r)
    days = (dd[-1] - dd[0]).days
    yrs = days / 365.25
    cagr = e[-1] ** (1.0 / yrs) - 1.0 if yrs > 0 else np.nan
    mdd = max_dd(e)
    sd = r.std(ddof=1)
    sharpe = (r.mean() / sd * np.sqrt(365)) if sd > 0 else np.nan
    downside = np.sqrt(np.mean(np.minimum(r, 0.0) ** 2))
    sortino = (r.mean() / downside * np.sqrt(365)) if downside > 0 else np.nan
    vol = sd * np.sqrt(365)
    return {"total_ret": float(e[-1] - 1), "cagr": float(cagr), "mdd": mdd, "sharpe": float(sharpe),
            "sortino": float(sortino), "vol": float(vol),
            "calmar": float(cagr / abs(mdd)) if mdd < 0 else np.nan}


def trade_stats(trades, open_trade=None):
    if not trades:
        return {"trades": 0, "win_rate": np.nan, "avg_trade": np.nan, "median_trade": np.nan,
                "best": np.nan, "worst": np.nan, "profit_factor": np.nan}
    tr = np.array([t["ret"] for t in trades])
    wins, losses = tr[tr > 0], tr[tr <= 0]
    pf = wins.sum() / abs(losses.sum()) if losses.sum() != 0 else np.inf
    return {"trades": len(tr), "win_rate": float((tr > 0).mean()), "avg_trade": float(tr.mean()),
            "median_trade": float(np.median(tr)), "best": float(tr.max()), "worst": float(tr.min()),
            "profit_factor": float(pf)}


def yearly_returns(ret):
    out = {}
    for y in sorted(set(years)):
        m = years == y
        out[int(y)] = float(np.prod(1.0 + ret[m]) - 1.0)
    return out


# ------------------------------------------------------------------ baselines
def bh_ret(o, c, fee=FEE):
    eq = np.empty(len(c))
    sh = 1.0 / (o[0] * (1 + fee))
    eq[:] = sh * c
    ret = np.empty(len(c))
    ret[0] = eq[0] - 1.0
    ret[1:] = eq[1:] / eq[:-1] - 1.0
    return {"eq": eq, "ret": ret, "pos": np.ones(len(c), dtype=bool),
            "trades": [{"entry_date": dates[0].date().isoformat(), "exit_date": dates[-1].date().isoformat(),
                        "ret": c[-1] / (o[0] * (1 + fee)) - 1.0, "hold_days": n - 1}], "open_trade": None}


def v7_target(asset):
    sig = (p_full[f"{asset}_v7"].fillna(0).values > 0)
    return exp_ret(sig).astype(bool)


bh = {"BTC": bh_ret(o_btc, c_btc), "ETH": bh_ret(o_eth, c_eth)}
v7 = {"BTC": run_binary(o_btc, c_btc, v7_target("btc")),
      "ETH": run_binary(o_eth, c_eth, v7_target("eth"))}

baselines = {}
for a in ("BTC", "ETH"):
    baselines[f"BH_{a}"] = bh[a]["ret"]
    baselines[f"V7_{a}"] = v7[a]["ret"]
baselines["BH_5050"] = 0.5 * bh["BTC"]["ret"] + 0.5 * bh["ETH"]["ret"]
baselines["V7_5050"] = 0.5 * v7["BTC"]["ret"] + 0.5 * v7["ETH"]["ret"]

# ------------------------------------------------------------------ variants
def col(name):
    return p_full[name].values


def gt(name, thr=0.0):
    return col(name) > thr


def lt(name, thr=0.0):
    return col(name) < thr


def bcol(name):
    return col(name) > 0.5


variants = []   # dict(id, family, kind, asset, desc, ret, ...)


def add_gate(vid, family, asset, gate_full, desc):
    """V7 AND 게이트 (게이트는 전일 종가 시점 값)."""
    a = asset.lower()
    v7sig = p_full[f"{a}_v7"].fillna(0).values > 0
    g = np.asarray(gate_full, dtype=bool)
    assert g.dtype == bool and len(g) == len(p_full)
    sig = v7sig & g
    tgt = exp_ret(sig).astype(bool)
    res = run_binary(o_btc if a == "btc" else o_eth, c_btc if a == "btc" else c_eth, tgt)
    ts = trade_stats(res["trades"], res["open_trade"])
    variants.append({"id": vid, "family": family, "kind": "gate", "asset": asset, "desc": desc,
                     "ret": res["ret"], "expo": float(res["pos"].mean()), "gate_pass": float(g[k0:].mean()),
                     **ts, "n_switches": np.nan})


def add_entry(vid, family, asset, gate_full, desc):
    """V7 진입에만 게이트(AND), 청산은 V7 이탈만."""
    a = asset.lower()
    v7sig = p_full[f"{a}_v7"].fillna(0).values > 0
    g = np.asarray(gate_full, dtype=bool)
    res = run_entry_filter(o_btc if a == "btc" else o_eth, c_btc if a == "btc" else c_eth, v7sig, g)
    ts = trade_stats(res["trades"], res["open_trade"])
    variants.append({"id": vid, "family": family, "kind": "gate_entry", "asset": asset, "desc": desc,
                     "ret": res["ret"], "expo": float(res["pos"].mean()), "gate_pass": float(g[k0:].mean()),
                     **ts, "n_switches": np.nan})


def add_solo(vid, family, asset, gate_full, desc):
    a = asset.lower()
    g = np.asarray(gate_full, dtype=bool)
    tgt = exp_ret(g).astype(bool)
    res = run_binary(o_btc if a == "btc" else o_eth, c_btc if a == "btc" else c_eth, tgt)
    ts = trade_stats(res["trades"], res["open_trade"])
    variants.append({"id": vid, "family": family, "kind": "solo", "asset": asset, "desc": desc,
                     "ret": res["ret"], "expo": float(res["pos"].mean()), "gate_pass": float(g[k0:].mean()),
                     **ts, "n_switches": np.nan})


def add_switch(vid, desc, desired_full, family="C"):
    desired = exp_ret(np.asarray(desired_full)).astype(int)
    res = run_switch(o_btc, c_btc, o_eth, c_eth, desired)
    expo = float((res["pos"] > 0).mean())
    variants.append({"id": vid, "family": family, "kind": "rotation", "asset": "SWITCH", "desc": desc,
                     "ret": res["ret"], "expo": expo, "gate_pass": float((desired == 2).mean()),
                     "trades": res["n_trades"], "n_switches": res["n_switches"],
                     "win_rate": np.nan, "avg_trade": np.nan, "median_trade": np.nan, "best": np.nan,
                     "worst": np.nan, "profit_factor": np.nan})


# ---- Family A: stablecoins
sc_gates = {
    "A1_sc_chg7": (gt("sc_chg7"), "스테이블코인 전체 시총 7일 변화 > 0"),
    "A2_sc_chg14": (gt("sc_chg14"), "스테이블코인 전체 시총 14일 변화 > 0"),
    "A3_sc_chg30": (gt("sc_chg30"), "스테이블코인 전체 시총 30일 변화 > 0"),
    "A4_sc_gt_sma30": (bcol("sc_gt_sma30"), "스테이블코인 시총 > SMA30"),
    "A5_usdt_chg7": (gt("usdt_chg7"), "USDT 시총 7일 변화 > 0"),
    "A6_usdc_chg30": (gt("usdc_chg30"), "USDC 시총 30일 변화 > 0"),
}
for a in ("BTC", "ETH"):
    for vid, (g, d) in sc_gates.items():
        add_gate(f"{vid}_{a}", "A_stable_gate", a, g, f"V7 AND {d}")
for a in ("BTC", "ETH"):
    for vid, (g, d) in sc_gates.items():
        add_entry(f"{vid}_E_{a}", "A_stable_entry", a, g, f"V7 진입필터: {d}")
solo_a = {
    "A7_solo_sc7": (gt("sc_chg7"), "단독: 스테이블코인 7일 변화 > 0"),
    "A8_solo_sc14": (gt("sc_chg14"), "단독: 스테이블코인 14일 변화 > 0"),
    "A9_solo_sc30": (gt("sc_chg30"), "단독: 스테이블코인 30일 변화 > 0"),
    "A10_solo_sc_gt_sma30": (bcol("sc_gt_sma30"), "단독: 스테이블코인 > SMA30"),
}
for a in ("BTC", "ETH"):
    for vid, (g, d) in solo_a.items():
        add_solo(f"{vid}_{a}", "A_stable_solo", a, g, d)

# ---- Family B: DXY / US10Y
b_gates = {
    "B1_dxy_chg20_neg": (lt("dxy_chg20"), "DXY 20일 변화 < 0 (달러 약세)"),
    "B2_dxy_chg60_neg": (lt("dxy_chg60"), "DXY 60일 변화 < 0"),
    "B3_dxy_lt_sma20": (col("dxy") < col("dxy_sma20"), "DXY < SMA20"),
    "B4_dxy_lt_sma60": (col("dxy") < col("dxy_sma60"), "DXY < SMA60"),
    "B5_us10y_chg20_neg": (lt("us10y_chg20"), "미 10년물 금리 20일 변화 < 0"),
    "B6_us10y_chg60_neg": (lt("us10y_chg60"), "미 10년물 금리 60일 변화 < 0"),
    "B7_dxy20_us10y20": (lt("dxy_chg20") & lt("us10y_chg20"), "DXY·10Y 모두 20일 하락"),
    "B8_dxy60_us10y60": (lt("dxy_chg60") & lt("us10y_chg60"), "DXY·10Y 모두 60일 하락"),
}
for a in ("BTC", "ETH"):
    for vid, (g, d) in b_gates.items():
        add_gate(f"{vid}_{a}", "B_macro_gate", a, g, f"V7 AND {d}")
for a in ("BTC", "ETH"):
    for vid, (g, d) in b_gates.items():
        add_entry(f"{vid}_E_{a}", "B_macro_entry", a, g, f"V7 진입필터: {d}")
solo_b = {
    "B9_solo_dxy_chg20": (lt("dxy_chg20"), "단독: DXY 20일 변화 < 0"),
    "B10_solo_dxy_lt_sma60": (col("dxy") < col("dxy_sma60"), "단독: DXY < SMA60"),
    "B11_solo_us10y_chg20": (lt("us10y_chg20"), "단독: 미 10년물 20일 변화 < 0"),
    "B12_solo_dxy20_us10y20": (lt("dxy_chg20") & lt("us10y_chg20"), "단독: DXY·10Y 모두 20일 하락"),
}
for a in ("BTC", "ETH"):
    for vid, (g, d) in solo_b.items():
        add_solo(f"{vid}_{a}", "B_macro_solo", a, g, d)

# ---- Family C: ETH/BTC rotation
ethbtc = col("ethbtc")
eb_sma20, eb_sma60 = col("ethbtc_sma20"), col("ethbtc_sma60")
eb_rsi, eb_chg20, eb_chg60 = col("ethbtc_rsi14"), col("ethbtc_chg20"), col("ethbtc_chg60")
dom, dom_sma20 = col("btc_dom"), col("btc_dom_sma20")
v7b = p_full["btc_v7"].fillna(0).values > 0
v7e = p_full["eth_v7"].fillna(0).values > 0


def rot(cond):
    """cond True → ETH, False → BTC."""
    return np.where(np.asarray(cond, dtype=bool), 2, 1)


add_switch("C1_rot_sma20", "ETH/BTC > SMA20 → ETH, 아니면 BTC", rot(ethbtc > eb_sma20))
add_switch("C2_rot_sma60", "ETH/BTC > SMA60 → ETH, 아니면 BTC", rot(ethbtc > eb_sma60))
add_switch("C3_rot_mom20", "ETH/BTC 20일 모멘텀 > 0 → ETH, 아니면 BTC", rot(eb_chg20 > 0))
add_switch("C4_rot_mom60", "ETH/BTC 60일 모멘텀 > 0 → ETH, 아니면 BTC", rot(eb_chg60 > 0))
add_switch("C5_rot_rsi50", "ETH/BTC RSI14 > 50 → ETH, 아니면 BTC", rot(eb_rsi > 50))
add_switch("C6_rot_dom20", "BTC 도미넌스 < SMA20 → ETH, 아니면 BTC", rot(dom < dom_sma20))
add_switch("C7_rot_sma20_rsi50", "ETH/BTC > SMA20 AND RSI14 > 50 → ETH, 아니면 BTC",
           rot((ethbtc > eb_sma20) & (eb_rsi > 50)))
# V7 + rotation
sel_eth = ethbtc > eb_sma20
c8 = np.where(sel_eth & v7e, 2, np.where((~sel_eth) & v7b, 1, 0))
add_switch("C8_v7rot_sma20", "ETH/BTC>SMA20 이면 ETH에 V7, 아니면 BTC에 V7 (무신호 현금)", c8)
c9 = np.where(v7e & (~v7b | sel_eth), 2, np.where(v7b, 1, 0))
add_switch("C9_v7both_rot", "둘 다 V7 신호면 ETH/BTC>SMA20으로 선택, 한쪽만 신호면 그쪽, 무신호 현금", c9)

print("variants:", len(variants))

# ------------------------------------------------------------------ results table
PRIMARY_BASE = {"BTC": "V7_BTC", "ETH": "V7_ETH", "SWITCH": "V7_5050"}
SECOND_BASE = {"BTC": "BH_BTC", "ETH": "BH_ETH", "SWITCH": "BH_5050"}

rows = []
for v in variants:
    r = v["ret"]
    base = baselines[PRIMARY_BASE[v["asset"]]]
    base2 = baselines[SECOND_BASE[v["asset"]]]
    m_all, m_is, m_oos = metrics(r), metrics(r, is_mask), metrics(r, oos_mask)
    bm_all, bm_is, bm_oos = metrics(base), metrics(base, is_mask), metrics(base, oos_mask)
    yr = yearly_returns(r)
    byr = yearly_returns(base)
    yr2 = yearly_returns(base2)
    yrs_beat = sum(1 for y in range(2019, 2027) if yr.get(y, -9) > byr.get(y, -9) + 1e-9)
    yrs_beat_2020 = sum(1 for y in range(2020, 2027) if yr.get(y, -9) > byr.get(y, -9) + 1e-9)
    rows.append({
        "id": v["id"], "family": v["family"], "kind": v["kind"], "asset": v["asset"], "desc": v["desc"],
        "cagr": m_all["cagr"], "mdd": m_all["mdd"], "sharpe": m_all["sharpe"], "sortino": m_all["sortino"],
        "vol": m_all["vol"], "calmar": m_all["calmar"], "total_ret": m_all["total_ret"],
        "is_cagr": m_is["cagr"], "is_mdd": m_is["mdd"], "is_sharpe": m_is["sharpe"],
        "oos_cagr": m_oos["cagr"], "oos_mdd": m_oos["mdd"], "oos_sharpe": m_oos["sharpe"],
        "base": PRIMARY_BASE[v["asset"]],
        "d_sharpe_all": m_all["sharpe"] - bm_all["sharpe"],
        "d_sharpe_is": m_is["sharpe"] - bm_is["sharpe"],
        "d_sharpe_oos": m_oos["sharpe"] - bm_oos["sharpe"],
        "d_cagr_all": m_all["cagr"] - bm_all["cagr"],
        "d_cagr_is": m_is["cagr"] - bm_is["cagr"],
        "d_cagr_oos": m_oos["cagr"] - bm_oos["cagr"],
        "d_mdd_all": m_all["mdd"] - bm_all["mdd"],
        "d_sharpe_vs_bh": m_all["sharpe"] - metrics(base2)["sharpe"],
        "d_cagr_vs_bh": m_all["cagr"] - metrics(base2)["cagr"],
        "expo": v["expo"], "gate_pass": v["gate_pass"],
        "trades": v["trades"], "win_rate": v["win_rate"], "avg_trade": v["avg_trade"],
        "best": v["best"], "worst": v["worst"], "profit_factor": v["profit_factor"],
        "n_switches": v["n_switches"],
        "yrs_beat_base": yrs_beat, "yrs_beat_base_2020": yrs_beat_2020,
    })
res_df = pd.DataFrame(rows)

# baselines table
brows = []
for name, r in baselines.items():
    m, mi, mo = metrics(r), metrics(r, is_mask), metrics(r, oos_mask)
    tstat = {"trades": np.nan, "win_rate": np.nan, "avg_trade": np.nan, "expo": np.nan}
    if name.startswith("V7_"):
        part = name.split("_")[1]
        if part in ("BTC", "ETH"):
            ts = trade_stats(v7[part]["trades"], v7[part]["open_trade"])
            tstat = {"trades": ts["trades"], "win_rate": ts["win_rate"], "avg_trade": ts["avg_trade"],
                     "expo": float(v7[part]["pos"].mean())}
    elif name.startswith("BH_"):
        tstat = {"trades": 1, "win_rate": np.nan, "avg_trade": np.nan, "expo": 1.0}
    brows.append({"id": name, **m, "is_cagr": mi["cagr"], "is_mdd": mi["mdd"], "is_sharpe": mi["sharpe"],
                  "oos_cagr": mo["cagr"], "oos_mdd": mo["mdd"], "oos_sharpe": mo["sharpe"], **tstat})
base_df = pd.DataFrame(brows)

# ------------------------------------------------------------------ bootstrap + multiple testing
rng = np.random.default_rng(SEED)
nblocks = int(np.ceil(n / BLOCK))
starts = rng.integers(0, n, size=(B, nblocks))
idx = ((starts[:, :, None] + np.arange(BLOCK)[None, None, :]) % n).reshape(B, -1)[:, :n]

boot_rows = []
dlog_store = {}
for v in variants:
    r = v["ret"]
    bname = PRIMARY_BASE[v["asset"]]
    rb = baselines[bname]
    dlog = np.log1p(r) - np.log1p(rb)
    dlog_store[v["id"]] = dlog
    obs_dsh = res_df.loc[res_df.id == v["id"], "d_sharpe_all"].iloc[0]
    obs_dlg = float(dlog.mean() * 365)
    # bootstrap
    rb_s = rb[idx]
    r_s = r[idx]
    sh_b = rb_s.mean(1) / rb_s.std(1) * np.sqrt(365)
    sh_v = r_s.mean(1) / r_s.std(1) * np.sqrt(365)
    dsh = sh_v - sh_b
    dlg = np.log1p(r_s).mean(1) * 365 - np.log1p(rb_s).mean(1) * 365
    p_sh = float((dsh <= 0).mean())
    p_lg = float((dlg <= 0).mean())
    boot_rows.append({
        "id": v["id"], "base": bname, "obs_d_sharpe": obs_dsh, "boot_mean_d_sharpe": float(dsh.mean()),
        "ci_lo_d_sharpe": float(np.percentile(dsh, 2.5)), "ci_hi_d_sharpe": float(np.percentile(dsh, 97.5)),
        "p_sharpe": p_sh, "obs_d_loggrowth": obs_dlg, "ci_lo_d_loggrowth": float(np.percentile(dlg, 2.5)),
        "ci_hi_d_loggrowth": float(np.percentile(dlg, 97.5)), "p_loggrowth": p_lg,
    })
boot_df = pd.DataFrame(boot_rows)

# BH-FDR across all tests (p_sharpe), and per family
def bh_q(pvals):
    pv = np.asarray(pvals, float)
    m = len(pv)
    order = np.argsort(pv)
    q = np.empty(m)
    prev = 1.0
    for rank in range(m, 0, -1):
        i = order[rank - 1]
        prev = min(prev, pv[i] * m / rank)
        q[i] = prev
    return q


res_df = res_df.merge(boot_df, on=["id", "base"], how="left")
res_df["q_sharpe_all"] = bh_q(res_df["p_sharpe"].values)
res_df["q_loggrowth_all"] = bh_q(res_df["p_loggrowth"].values)
for fam in res_df["family"].unique():
    m = res_df["family"] == fam
    res_df.loc[m, "q_sharpe_family"] = bh_q(res_df.loc[m, "p_sharpe"].values)
N_TESTS = len(res_df)
RES_DF = res_df.copy()

# White Reality Check (recentered max statistic) on log-growth difference, per family(+asset) and pooled gates
rc_rows = []


def rc_test(ids, label):
    D = np.vstack([dlog_store[i] for i in ids])  # K x n
    obs = D.mean(axis=1) * 365
    V = obs.max()
    K = D.shape[0]
    M = np.empty((B, K))
    for k in range(K):
        M[:, k] = D[k][idx].mean(axis=1)
    null = (M - D.mean(axis=1)[None, :]).max(axis=1) * 365
    p = float((null >= V).mean())
    rc_rows.append({"group": label, "k_variants": K, "max_d_loggrowth": float(V),
                    "best_variant": ids[int(np.argmax(obs))], "rc_p": p,
                    "bonferroni_threshold": 0.05 / K})


for fam in res_df["family"].unique():
    for a in ("BTC", "ETH", "SWITCH"):
        sub = res_df[(res_df.family == fam) & (res_df.asset == a)]
        if len(sub) > 0:
            rc_test(sub["id"].tolist(), f"{fam}|{a}")
gate_ids = res_df[res_df.kind == "gate"]["id"].tolist()
entry_ids = res_df[res_df.kind == "gate_entry"]["id"].tolist()
rc_test(gate_ids, "ALL_GATES_AND(BTC+ETH, baseline=해당 자산 V7)")
rc_test(entry_ids, "ALL_ENTRY_FILTERS(BTC+ETH, baseline=해당 자산 V7)")
rc_test(gate_ids + entry_ids, "ALL_GATE+ENTRY(BTC+ETH, baseline=해당 자산 V7)")
rc_test(res_df["id"].tolist(), "ALL_VARIANTS")
rc_df = pd.DataFrame(rc_rows)

# IS -> OOS selection protocol
sel_rows = []
for fam in res_df["family"].unique():
    for a in ("BTC", "ETH", "SWITCH"):
        sub = res_df[(res_df.family == fam) & (res_df.asset == a)]
        if len(sub) == 0:
            continue
        best = sub.sort_values("d_sharpe_is", ascending=False).iloc[0]
        sel_rows.append({"family": fam, "asset": a, "n_variants": len(sub), "picked_by_IS": best["id"],
                         "is_d_sharpe": best["d_sharpe_is"], "oos_d_sharpe": best["d_sharpe_oos"],
                         "is_d_cagr": best["d_cagr_is"], "oos_d_cagr": best["d_cagr_oos"],
                         "oos_sharpe": best["oos_sharpe"], "oos_cagr": best["oos_cagr"],
                         "oos_mdd": best["oos_mdd"], "full_sharpe": best["sharpe"],
                         "p_sharpe": best["p_sharpe"]})
sel_df = pd.DataFrame(sel_rows)

# rank correlation IS vs OOS delta sharpe
from scipy.stats import spearmanr
rho_rows = []
for fam in res_df["family"].unique():
    for a in ("BTC", "ETH", "SWITCH"):
        sub = res_df[(res_df.family == fam) & (res_df.asset == a)]
        if len(sub) >= 3 and sub["d_sharpe_is"].std() > 0 and sub["d_sharpe_oos"].std() > 0:
            rho, pv = spearmanr(sub["d_sharpe_is"], sub["d_sharpe_oos"])
            rho_rows.append({"family": fam, "asset": a, "n": len(sub), "spearman_is_oos_dsharpe": float(rho), "p": float(pv)})
rho_df = pd.DataFrame(rho_rows)

# yearly returns table for baselines + top/key variants
year_cols = sorted(set(years))
yv = {}
for name, r in baselines.items():
    yv[name] = [yearly_returns(r).get(int(y), np.nan) for y in year_cols]
for v in variants:
    yv[v["id"]] = [yearly_returns(v["ret"]).get(int(y), np.nan) for y in year_cols]
yearly_df = pd.DataFrame(yv, index=[int(y) for y in year_cols]).T
yearly_df.index.name = "id"

# ------------------------------------------------------------------ rotation vs passive (BH_5050) bootstrap
rot_ids = res_df.loc[res_df.kind == "rotation", "id"].tolist()
rot_rows = []
rb_bh = baselines["BH_5050"]
rb_bh_s = rb_bh[idx]
sh_bh = rb_bh_s.mean(1) / rb_bh_s.std(1) * np.sqrt(365)
for v in variants:
    if v["id"] not in rot_ids:
        continue
    r = v["ret"]
    r_s = r[idx]
    sh_v = r_s.mean(1) / r_s.std(1) * np.sqrt(365)
    d = sh_v - sh_bh
    obs = metrics(r)["sharpe"] - metrics(rb_bh)["sharpe"]
    rot_rows.append({"id": v["id"], "d_sharpe_vs_BH5050": obs, "p_sharpe_vs_BH5050": float((d <= 0).mean()),
                     "ci_lo": float(np.percentile(d, 2.5)), "ci_hi": float(np.percentile(d, 97.5)),
                     "d_sharpe_vs_BH5050_is": metrics(r, is_mask)["sharpe"] - metrics(rb_bh, is_mask)["sharpe"],
                     "d_sharpe_vs_BH5050_oos": metrics(r, oos_mask)["sharpe"] - metrics(rb_bh, oos_mask)["sharpe"],
                     "d_sharpe_vs_BH_BTC": metrics(r)["sharpe"] - metrics(baselines["BH_BTC"])["sharpe"],
                     "d_sharpe_vs_BH_ETH": metrics(r)["sharpe"] - metrics(baselines["BH_ETH"])["sharpe"]})
rot_df = pd.DataFrame(rot_rows)
rot_df["q_sharpe_vs_BH5050"] = bh_q(rot_df["p_sharpe_vs_BH5050"].values)
rot_df.to_csv(os.path.join(RES, "rotation_vs_bh5050.csv"), index=False)

# ------------------------------------------------------------------ gate diagnostics: forward returns conditioned on gate
c_full = p_full["btc_c"].values
c_eth_full = p_full["eth_c"].values
diag_features = {
    "sc_chg7>0": col("sc_chg7") > 0, "sc_chg14>0": col("sc_chg14") > 0, "sc_chg30>0": col("sc_chg30") > 0,
    "sc>SMA30": col("sc_gt_sma30") > 0.5, "usdt_chg7>0": col("usdt_chg7") > 0, "usdc_chg30>0": col("usdc_chg30") > 0,
    "dxy_chg20<0": col("dxy_chg20") < 0, "dxy_chg60<0": col("dxy_chg60") < 0,
    "dxy<SMA20": col("dxy") < col("dxy_sma20"), "dxy<SMA60": col("dxy") < col("dxy_sma60"),
    "us10y_chg20<0": col("us10y_chg20") < 0, "us10y_chg60<0": col("us10y_chg60") < 0,
    "ethbtc>SMA20": col("ethbtc") > col("ethbtc_sma20"), "ethbtc_chg20>0": col("ethbtc_chg20") > 0,
    "ethbtc_RSI>50": col("ethbtc_rsi14") > 50, "btcdom<SMA20": col("btc_dom") < col("btc_dom_sma20"),
}
from scipy.stats import ttest_ind
fwd_cache = {}
for a, cc in (("BTC", c_full), ("ETH", c_eth_full)):
    fwd_cache[a] = {h: pd.Series(cc, index=dates_all).shift(-h) / pd.Series(cc, index=dates_all) - 1.0 for h in (1, 20)}
v7_on = p_full["btc_v7"].fillna(0).values > 0
diag_rows = []
for fname, cond in diag_features.items():
    cond = np.asarray(cond, dtype=bool)
    for a in ("BTC", "ETH"):
        for subset_name, subset in (("all", np.ones(len(p_full), dtype=bool)), ("V7_on", v7_on)):
            for h in (1, 20):
                fw = fwd_cache[a][h].values
                valid = subset & ~np.isnan(fw)
                x1 = fw[valid & cond]
                x0 = fw[valid & ~cond]
                if len(x1) < 10 or len(x0) < 10:
                    continue
                t, pv = ttest_ind(x1, x0, equal_var=False)
                diag_rows.append({"feature": fname, "asset": a, "subset": subset_name, "horizon_d": h,
                                  "n_true": int(len(x1)), "n_false": int(len(x0)),
                                  "mean_true": float(x1.mean()), "mean_false": float(x0.mean()),
                                  "diff": float(x1.mean() - x0.mean()), "t": float(t), "p": float(pv)})
diag_df = pd.DataFrame(diag_rows)
diag_df.to_csv(os.path.join(RES, "gate_forward_return_diagnostics.csv"), index=False)

# ------------------------------------------------------------------ DXY lag sensitivity (lag 2일 vs 본 분석 lag 7일)
obs_dxy = pd.read_csv(os.path.join(HERE, "data", "raw", "fred_dxy.csv"), parse_dates=["observation_date"]).set_index("observation_date")["DTWEXBGS"]
obs_dxy = pd.to_numeric(obs_dxy, errors="coerce").dropna()
fd = pd.DataFrame({"dxy": obs_dxy, "chg20": obs_dxy / obs_dxy.shift(20) - 1, "chg60": obs_dxy / obs_dxy.shift(60) - 1,
                   "sma20": obs_dxy.rolling(20).mean(), "sma60": obs_dxy.rolling(60).mean()})
sens_rows = []
for lag in (7, 2):
    dd = fd.reindex(dates_all, method="ffill").shift(lag)
    gates_s = {"dxy_chg20_neg": dd["chg20"].values < 0, "dxy_chg60_neg": dd["chg60"].values < 0,
               "dxy_lt_sma20": dd["dxy"].values < dd["sma20"].values, "dxy_lt_sma60": dd["dxy"].values < dd["sma60"].values}
    for a in ("BTC", "ETH"):
        aa = a.lower()
        for gname, g in gates_s.items():
            sig = (p_full[f"{aa}_v7"].fillna(0).values > 0) & g
            res_s = run_binary(o_btc if aa == "btc" else o_eth, c_btc if aa == "btc" else c_eth,
                               exp_ret(sig).astype(bool))
            mm, mi, mo = metrics(res_s["ret"]), metrics(res_s["ret"], is_mask), metrics(res_s["ret"], oos_mask)
            bm, bi, bo = metrics(v7[a]["ret"]), metrics(v7[a]["ret"], is_mask), metrics(v7[a]["ret"], oos_mask)
            sens_rows.append({"dxy_lag_days": lag, "asset": a, "gate": gname,
                              "sharpe": mm["sharpe"], "d_sharpe": mm["sharpe"] - bm["sharpe"],
                              "d_sharpe_is": mi["sharpe"] - bi["sharpe"], "d_sharpe_oos": mo["sharpe"] - bo["sharpe"],
                              "cagr": mm["cagr"]})
sens_df = pd.DataFrame(sens_rows)
sens_df.to_csv(os.path.join(RES, "sensitivity_dxy_lag.csv"), index=False)

# ------------------------------------------------------------------ current state
last = p_full.index[-1]
cur = {}
cur["as_of"] = str(last.date())
cur["btc_close"] = float(p_full["btc_c"].iloc[-1])
cur["eth_close"] = float(p_full["eth_c"].iloc[-1])
cur["btc_sma20"] = float(p_full["btc_sma20"].iloc[-1])
cur["btc_rsi14"] = float(p_full["btc_rsi14"].iloc[-1])
cur["eth_sma20"] = float(p_full["eth_sma20"].iloc[-1])
cur["eth_rsi14"] = float(p_full["eth_rsi14"].iloc[-1])
cur["v7_btc"] = bool(p_full["btc_v7"].iloc[-1] > 0)
cur["v7_eth"] = bool(p_full["eth_v7"].iloc[-1] > 0)
cur["sc_total_snapshot"] = float(p_full["sc_total_raw"].iloc[-1])
cur["sc_total_snapshot_date"] = str(last.date())
cur["sc_chg7_sig"] = float(p_full["sc_chg7"].iloc[-1])
cur["sc_chg14_sig"] = float(p_full["sc_chg14"].iloc[-1])
cur["sc_chg30_sig"] = float(p_full["sc_chg30"].iloc[-1])
cur["sc_gt_sma30"] = bool(p_full["sc_gt_sma30"].iloc[-1] > 0.5)
cur["sc_sma30"] = float(p_full["sc_sma30"].iloc[-1])
cur["usdt_chg7"] = float(p_full["usdt_chg7"].iloc[-1])
cur["usdt_chg30"] = float(p_full["usdt_chg30"].iloc[-1])
cur["usdc_chg30"] = float(p_full["usdc_chg30"].iloc[-1])
# DXY as-of rule: value at t uses obs <= t-7 → last usable obs date = t-7
dxy_obs_dates = pd.read_csv(os.path.join(HERE, "data", "raw", "fred_dxy.csv"))
dxy_val = pd.to_numeric(dxy_obs_dates["DTWEXBGS"], errors="coerce")
dxy_obs_dates = dxy_obs_dates.assign(v=dxy_val).dropna()
last_dxy_date = dxy_obs_dates.iloc[-1]["observation_date"]
cur["dxy_latest_obs"] = {"date": str(last_dxy_date), "value": float(dxy_obs_dates.iloc[-1]["v"])}
cur["dxy_sig"] = float(p_full["dxy"].iloc[-1])
cur["dxy_sig_obs_upto"] = str((last - pd.Timedelta(days=7)).date())
cur["dxy_chg20"] = float(p_full["dxy_chg20"].iloc[-1])
cur["dxy_chg60"] = float(p_full["dxy_chg60"].iloc[-1])
cur["dxy_sma20"] = float(p_full["dxy_sma20"].iloc[-1])
cur["dxy_sma60"] = float(p_full["dxy_sma60"].iloc[-1])
u = pd.read_csv(os.path.join(HERE, "data", "raw", "fred_us10y.csv"))
u["v"] = pd.to_numeric(u["DGS10"], errors="coerce")
u = u.dropna(subset=["v"])
cur["us10y_latest_obs"] = {"date": str(u.iloc[-1]["observation_date"]), "value": float(u.iloc[-1]["v"])}
cur["us10y_sig"] = float(p_full["us10y"].iloc[-1])
cur["us10y_chg20"] = float(p_full["us10y_chg20"].iloc[-1])
cur["us10y_chg60"] = float(p_full["us10y_chg60"].iloc[-1])
cur["ethbtc"] = float(p_full["ethbtc"].iloc[-1])
cur["ethbtc_sma20"] = float(p_full["ethbtc_sma20"].iloc[-1])
cur["ethbtc_sma60"] = float(p_full["ethbtc_sma60"].iloc[-1])
cur["ethbtc_rsi14"] = float(p_full["ethbtc_rsi14"].iloc[-1])
cur["ethbtc_chg20"] = float(p_full["ethbtc_chg20"].iloc[-1])
cur["ethbtc_chg60"] = float(p_full["ethbtc_chg60"].iloc[-1])
cur["btc_dom_sig"] = float(p_full["btc_dom"].iloc[-1])
cur["btc_dom_sma20"] = float(p_full["btc_dom_sma20"].iloc[-1])
cur["btc_dom_sma60"] = float(p_full["btc_dom_sma60"].iloc[-1])
cur["btc_dom_chg20"] = float(p_full["btc_dom_chg20"].iloc[-1])
cur["btc_dom_chg60"] = float(p_full["btc_dom_chg60"].iloc[-1])

# historical percentile context for current values
cur["sc_chg30_percentile_all"] = float((p_full["sc_chg30"].dropna() <= cur["sc_chg30_sig"]).mean())
cur["dxy_chg20_percentile_all"] = float((p_full["dxy_chg20"].dropna() <= cur["dxy_chg20"]).mean())

# ---- latest raw snapshot (지연 없이 확보 가능한 최신 값; 참고용, 백테스트 신호 계산에는 미사용)
from datetime import datetime, timezone
cur["raw_latest"] = {}
scj = json.load(open(os.path.join(HERE, "data", "raw", "sc_all.json")))
scs = pd.Series({pd.Timestamp(datetime.fromtimestamp(int(x["date"]), timezone.utc).date()): x["totalCirculatingUSD"]["peggedUSD"] for x in scj})
scs = scs.sort_index()
cur["raw_latest"]["stablecoin"] = {
    "date": str(scs.index[-1].date()), "value_usd": float(scs.iloc[-1]),
    "chg7": float(scs.iloc[-1] / scs.iloc[-8] - 1), "chg14": float(scs.iloc[-1] / scs.iloc[-15] - 1),
    "chg30": float(scs.iloc[-1] / scs.iloc[-31] - 1), "sma30": float(scs.iloc[-30:].mean()),
    "gt_sma30": bool(scs.iloc[-1] > scs.iloc[-30:].mean()),
}
cmcj = json.load(open(os.path.join(HERE, "data", "raw", "cmc_global_daily.json")))
doms = pd.Series({pd.Timestamp(x["timestamp"][:10]): x["btcDominance"] for x in cmcj if x["btcDominance"] and x["btcDominance"] > 0}).sort_index()
cur["raw_latest"]["btc_dom"] = {"date": str(doms.index[-1].date()), "value": float(doms.iloc[-1]),
                                "sma20": float(doms.iloc[-20:].mean()), "sma60": float(doms.iloc[-60:].mean()),
                                "chg20": float(doms.iloc[-1] / doms.iloc[-21] - 1)}
obs_d = pd.Series(dxy_obs_dates["v"].values, index=pd.to_datetime(dxy_obs_dates["observation_date"]))
cur["raw_latest"]["dxy"] = {"date": str(obs_d.index[-1].date()), "value": float(obs_d.iloc[-1]),
                          "chg20": float(obs_d.iloc[-1] / obs_d.iloc[-21] - 1),
                          "chg60": float(obs_d.iloc[-1] / obs_d.iloc[-61] - 1),
                          "sma20": float(obs_d.iloc[-20:].mean()), "sma60": float(obs_d.iloc[-60:].mean())}
uobs = pd.Series(u["v"].values, index=pd.to_datetime(u["observation_date"]))
cur["raw_latest"]["us10y"] = {"date": str(uobs.index[-1].date()), "value": float(uobs.iloc[-1]),
                            "chg20": float(uobs.iloc[-1] / uobs.iloc[-21] - 1),
                            "chg60": float(uobs.iloc[-1] / uobs.iloc[-61] - 1)}

# ------------------------------------------------------------------ save
res_df.to_csv(os.path.join(RES, "variants_results.csv"), index=False)
base_df.to_csv(os.path.join(RES, "baselines.csv"), index=False)
boot_df.to_csv(os.path.join(RES, "bootstrap.csv"), index=False)
rc_df.to_csv(os.path.join(RES, "reality_check.csv"), index=False)
sel_df.to_csv(os.path.join(RES, "is_oos_selection.csv"), index=False)
rho_df.to_csv(os.path.join(RES, "is_oos_rank_corr.csv"), index=False)
yearly_df.to_csv(os.path.join(RES, "yearly_returns.csv"))
json.dump(cur, open(os.path.join(RES, "current_state.json"), "w"), indent=2, ensure_ascii=False)

summary = {
    "eval_window": [str(dates[0].date()), str(dates[-1].date())],
    "n_days": int(n), "is_days": int(is_mask.sum()), "oos_days": int(oos_mask.sum()),
    "is_window": [str(dates[0].date()), IS_END], "oos_window": [OOS_START, str(dates[-1].date())],
    "fee_roundtrip": 2 * FEE, "n_tests": int(N_TESTS),
    "bonferroni_threshold_all": 0.05 / N_TESTS,
    "n_tests_by_family": res_df.groupby("family").size().to_dict(),
    "n_pass_p<0.05_uncorrected": int((res_df["p_sharpe"] < 0.05).sum()),
    "n_pass_bonferroni": int((res_df["p_sharpe"] < 0.05 / N_TESTS).sum()),
    "n_pass_bh_q<0.05": int((res_df["q_sharpe_all"] < 0.05).sum()),
    "n_oos_dsharpe_pos": int((res_df["d_sharpe_oos"] > 0).sum()),
    "n_positive_both_halves": int(((res_df["d_sharpe_is"] > 0) & (res_df["d_sharpe_oos"] > 0)).sum()),
    "bootstrap": {"B": B, "block_days": BLOCK, "seed": SEED},
}
json.dump(summary, open(os.path.join(RES, "summary.json"), "w"), indent=2, ensure_ascii=False)

print(json.dumps(summary, indent=2, ensure_ascii=False))
print("\n--- baselines ---")
print(base_df[["id", "cagr", "mdd", "sharpe", "is_cagr", "is_sharpe", "oos_cagr", "oos_sharpe"]].round(3).to_string(index=False))
print("\n--- top 15 by d_sharpe_all ---")
cols = ["id", "asset", "cagr", "mdd", "sharpe", "d_sharpe_all", "d_sharpe_is", "d_sharpe_oos",
        "d_cagr_all", "trades", "expo", "p_sharpe", "q_sharpe_all"]
print(res_df.sort_values("d_sharpe_all", ascending=False)[cols].head(15).round(3).to_string(index=False))
print("\n--- reality check ---")
print(rc_df.round(4).to_string(index=False))
print("\n--- IS->OOS selection ---")
print(sel_df.round(3).to_string(index=False))
print("\n--- current state ---")
print(json.dumps(cur, indent=2, ensure_ascii=False))
