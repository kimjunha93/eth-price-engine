#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""미니앱 모델 레이어(app.py: model_states / v8d_downvol / btc200_state)를
연구 스크립트(v8d_repro.py)의 백테스트 계산과 같은 날짜에서 대조하는 단위 검증.

실행: DATA_DIR=/tmp/... python3 test_miniapp_model.py   (bithumb_daily.csv 불필요 — git의 research 데이터 사용)
"""
import copy
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.normpath(os.path.join(HERE, "..", ".."))
MINI = os.environ.get("MINI_APP_DIR") or "/workspace/mini-apps/crypto-v50"
sys.path.insert(0, HERE)
sys.path.insert(0, MINI)

import v8d_repro as R

os.environ.setdefault("DATA_DIR", "/tmp/v8d_test_data")
os.makedirs(os.environ["DATA_DIR"], exist_ok=True)
import app as A  # noqa: E402  (미니앱 백엔드)

TEST_DATES = ["2023-06-15", "2024-03-01", "2024-11-20", "2025-01-06", "2025-07-15", "2026-05-20"]


def build_coins(raw, day):
    """연구 데이터(bithumb_daily.csv)에서 미니앱 top10 coins 형태의 스냅샷을 만든다."""
    coins = {}
    for sym, label in A.TOP10_ASSETS:
        d = raw[sym]
        if day not in d["date"]:
            return None
        i = d["date"].index(day)
        closes = d["close"]
        sig = R.v7_signal(closes)
        if i < 25:
            return None
        recent = [{"date": d["date"][k], "signal": "LONG" if sig[k] else "CASH"} for k in range(i - 29, i + 1)]
        coins[sym] = {
            "symbol": sym, "label": label,
            "signal": "LONG" if sig[i] else "CASH",
            "prev_signal": ("LONG" if sig[i - 1] else "CASH"),
            "close_krw": closes[i], "close_date": day,
            "gap_pct": round((closes[i] / (sum(closes[i - 19:i + 1]) / 20) - 1) * 100, 2),
            "rsi14": round(R.rsi_wilder(closes[:i + 1])[i], 1),
            "recent_30d": recent,
            "closes_hist": [round(c, 4) for c in closes[max(0, i - 259):i + 1]],
            "action": A.v7_action("LONG" if sig[i - 1] else "CASH", "LONG" if sig[i] else "CASH"),
        }
    return coins


def main():
    raw = R.load_bithumb(R.DEFAULT_DATA)
    fails = 0
    for day in TEST_DATES:
        coins = build_coins(raw, day)
        if coins is None:
            print("skip", day); continue
        # 연구 엔진으로 해당 일의 신호·V8-D 비중 재현
        st = A.model_states(coins, {})   # 게이트 데이터 없음(FZ는 참고)
        btc200 = st["btc200"]
        # 들어오는 날의 목표 비중은 '직전 봉(day)' 종가 신호로 다음 날 시가에 세팅된다.
        nxt = raw["BTC"]["date"][raw["BTC"]["date"].index(day) + 1]
        sec = R.simulate(raw, "v8d", *R.COST_9BP, start=day, end=nxt)
        w_research = sec["weights"][nxt]
        w_app = {a["symbol"]: round(a["weight_pct"] / 100.0, 6) for a in st["models"]["v8d"]["assets"]}
        # 연구: 소수 6자리 반올림 vs 앱: 퍼센트 2자리 반올림 → 0.0001(0.01%p) 이내 비교
        diffs = {s: abs(w_research[s] - w_app[s]) for s in R.SYMBOLS}
        bad = {s: (w_research[s], w_app[s]) for s, d in diffs.items() if d > 0.00011}
        # BTC200 게이트 일치 확인
        btc_c = raw["BTC"]["close"]; bi = raw["BTC"]["date"].index(day)
        exp_below = bool(len(btc_c) > bi >= 199 and btc_c[bi] < sum(btc_c[bi - 199:bi + 1]) / 200)
        gate_ok = (btc200["below"] == exp_below)
        # V7 비중: LONG 10% / CASH 0
        v7_bad = [a["symbol"] for a in st["models"]["v7"]["assets"]
                  if abs(a["weight_pct"] - (10.0 if a["signal"] == "LONG" else 0.0)) > 1e-9]
        total_w = sum(w_app.values())
        ok = not bad and gate_ok and not v7_bad
        if not ok:
            fails += 1
        print(f"{day}: long={sum(1 for a in st['models']['v8d']['assets'] if a['signal']=='LONG'):2d} "
              f"invested={st['models']['v8d']['total_invested_pct']:6.2f}% gate_below={btc200['below']} "
              f"research_sum={round(sum(w_research.values())*100,2):6.2f}%  "
              f"{'OK' if ok else 'FAIL ' + json.dumps(bad)} {'' if gate_ok else 'GATE_MISMATCH'} {'' if not v7_bad else 'V7_BAD ' + str(v7_bad)}")
        # FZ 게이트가 있을 때: ETF/FNG 통과 여부에 따라 10%/0%가 되는지 확인(합성 게이트)
        eg_pass = {"fz_gate": {"ok": True, "bar": day,
                               "etf": {"available": True, "pass": True, "flow_25d_musd": 1.0},
                               "fng": {"available": True, "pass": True, "value": 30},
                               "prev": {"etf": {"pass": True}, "fng": {"pass": True}},
                               "prev2": {"etf": {"pass": True}, "fng": {"pass": True}}}}
        st2 = A.model_states(coins, eg_pass)
        exp_fz = sum(10.0 for a in st2["models"]["v7"]["assets"] if a["signal"] == "LONG")
        got_fz = st2["models"]["fz2027"]["total_invested_pct"]
        if abs(exp_fz - got_fz) > 1e-9:
            fails += 1
            print("   FZ all-pass mismatch", exp_fz, got_fz)
        eg_block = copy.deepcopy(eg_pass)
        eg_block["fz_gate"]["etf"]["pass"] = False
        st3 = A.model_states(coins, eg_block)
        if st3["models"]["fz2027"]["total_invested_pct"] != 0.0:
            fails += 1
            print("   FZ etf-block should be 0%:", st3["models"]["fz2027"]["total_invested_pct"])
    print("\nALL OK" if fails == 0 else f"\n{fails} FAILURES")
    return 0 if fails == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
