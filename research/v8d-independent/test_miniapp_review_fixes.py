#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""2026-12-31 뮤즈 리뷰 수정분 회귀 검증 (미니앱 `crypto-v50` 버그 1~5).

  Bug 1  FZ2027-1 보유 판정: hold_ok = etf25 (보유 중 FNG로 청산하지 않음) · entry_ok = etf25 & fng
         — 봉별 게이트 이력(fz_gate.history)·V7 신호 이력(signal_hist) 위의 전진 상태머신
           (진입한 적 없이 LONG·ETF ok·FNG≤15만 이어지는 유령 HOLD도 없음)
  Bug 2  ETF/FNG 폴백(내장 시드·CSV)이 오래되면 미가용(stale) — 현재 값처럼 쓰지 않음
  Bug 3  `/workspace/...` 절대경로 제거 — __file__ 기준 상대 경로 해석
  Bug 4  펀딩비 과열 배지는 '최신 1회(8h)' 기준임을 코드·문구에 명시 (연구 기준 3일 평균과 상이)
  Bug 5  장중 거래량 배수는 24시간 누적(acc_trade_volume_24h) ÷ 24시간 일봉 평균 — 같은 기준

실행:
  python3 test_miniapp_review_fixes.py                       # 저장소 사본 mini_app/crypto-v50
  MINI_APP_DIR=/workspace/mini-apps/crypto-v50 python3 test_miniapp_review_fixes.py   # 실배포본
"""
import copy
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_APP = os.path.join(HERE, "mini_app", "crypto-v50")
MINI = os.environ.get("MINI_APP_DIR") or REPO_APP
sys.path.insert(0, MINI)

os.environ["DATA_DIR"] = os.environ.get("DATA_DIR") or tempfile.mkdtemp(prefix="c50_review_")
import app as A  # noqa: E402

FAILS = []


def check(cond, msg):
    print(("  PASS  " if cond else "  FAIL  ") + msg)
    if not cond:
        FAILS.append(msg)


# ------------------------------------------------------------------ fixtures
def _dates(n, last="2026-12-30"):
    d0 = datetime.strptime(last, "%Y-%m-%d").date()
    return [(d0 - timedelta(days=k)).isoformat() for k in range(n - 1, -1, -1)]


def make_case(seq, with_history=True):
    """seq: [(V7 신호, ETF 통과, FNG 통과), ...] 과거 → 현재 (모든 종목 공통).

    fz_gate["history"] = 봉별 게이트 이력(eg_build가 _fz_gate_for_bar로 만드는 것과 같은 모양),
    coins[sym]["signal_hist"] = 봉별 V7 신호 이력(top10_one이 만드는 것과 같은 모양).
    """
    days = _dates(len(seq))
    closes = [100.0 + 0.1 * i for i in range(60)]
    sigs = [s for s, _e, _f in seq]
    coins = {}
    for sym, label in A.TOP10_ASSETS:
        row = lambda i: {"date": days[i], "signal": sigs[i]}
        coins[sym] = {
            "symbol": sym, "label": label, "signal": sigs[-1],
            "prev_signal": sigs[-2] if len(sigs) > 1 else None,
            "close_krw": 1000, "close_date": days[-1],
            "close_hour_kst": A.TOP10_CLOSE_HOUR.get(sym),
            "gap_pct": 2.0, "rsi14": 60.0,
            "recent_30d": [row(i) for i in range(max(0, len(seq) - 30), len(seq))],
            "signal_hist": [row(i) for i in range(len(seq))],
            "closes_hist": closes,
            "action": A.v7_action(sigs[-2] if len(sigs) > 1 else None, sigs[-1]),
        }

    def node(i):
        if i < 0:
            return {"etf": {"available": True, "pass": True}, "fng": {"available": True, "pass": True}}
        return {"etf": {"available": True, "pass": bool(seq[i][1])},
                "fng": {"available": True, "pass": bool(seq[i][2])}}

    g = {"ok": True, "bar": days[-1],
         "etf": {"available": True, "pass": bool(seq[-1][1])},
         "fng": {"available": True, "pass": bool(seq[-1][2])},
         "prev": node(len(seq) - 2), "prev2": node(len(seq) - 3)}
    if with_history:
        g["history"] = [{"bar": days[i], "etf": bool(seq[i][1]), "fng": bool(seq[i][2])}
                         for i in range(len(seq))]
    return coins, {"fz_gate": g}


def fz_assets(coins, eg):
    st = A.model_states(coins, eg)
    return {a["symbol"]: a for a in st["models"]["fz2027"]["assets"]}


def fz_of(seq, sym="ETH", with_history=True):
    coins, eg = make_case(seq, with_history)
    return fz_assets(coins, eg)[sym]


# ------------------------------------------------------------------ Bug 1
def test_bug1():
    print("\n[Bug 1] FZ2027-1 보유 판정 — hold_ok = etf25, entry_ok = etf25 & fng (전진 상태머신)")
    T, F = True, False

    # ① FNG>15에 진입 → 이후 LONG & ETF ok & FNG<=15가 3일 이상 이어져도 HOLD (가짜 매도 없음)
    seq1 = [("CASH", T, T), ("LONG", T, T), ("LONG", T, F), ("LONG", T, F), ("LONG", T, F)]
    a = fz_of(seq1[:2])
    check(a["action"] == "BUY" and a["weight_pct"] == 10.0,
          "1a) entry bar (LONG & ETF ok & FNG>15) -> BUY 10%% (got %s %.1f)" % (a["action"], a["weight_pct"]))
    for cut in (3, 4, 5):
        a = fz_of(seq1[:cut])
        check(a["action"] == "HOLD" and a["weight_pct"] == 10.0,
              "1b) entered, then FNG<=15 for %d day(s) while LONG & ETF ok -> HOLD 10%% (got %s %.1f)"
              % (cut - 2, a["action"], a["weight_pct"]))

    # ② 진입 이력 없이 LONG & ETF ok & FNG<=15만 2일 이상 이어지면 WATCH (유령 HOLD 없음 — Muse 지적)
    a = fz_of([("LONG", T, F), ("LONG", T, F)])
    check(a["action"] == "WATCH" and a["weight_pct"] == 0.0,
          "2a) never entered, LONG & ETF ok & FNG<=15 two days -> WATCH 0%% (got %s %.1f)"
          % (a["action"], a["weight_pct"]))
    a = fz_of([("CASH", T, T), ("CASH", T, T), ("LONG", T, F), ("LONG", T, F), ("LONG", T, F)])
    check(a["action"] == "WATCH" and a["weight_pct"] == 0.0,
          "2b) CASH then LONG & ETF ok & FNG<=15 three days -> WATCH 0%% (got %s %.1f)"
          % (a["action"], a["weight_pct"]))
    a = fz_of([("LONG", F, T), ("LONG", T, F), ("LONG", T, F)])
    check(a["action"] == "WATCH" and a["weight_pct"] == 0.0,
          "2c) ETF fail (no entry) then LONG & ETF ok & FNG<=15 -> WATCH 0%% (got %s %.1f)"
          % (a["action"], a["weight_pct"]))

    # ③ 보유 중 ETF가 <=0으로 뒤집히면 FNG>15여도 SELL (exit 모드)
    a = fz_of([("LONG", T, T), ("LONG", T, T), ("LONG", F, T)])
    check(a["action"] == "SELL" and a["weight_pct"] == 0.0,
          "3a) held + ETF flips <=0 while FNG>15 -> SELL 0%% (got %s %.1f)"
          % (a["action"], a["weight_pct"]))
    a = fz_of([("LONG", T, T), ("LONG", F, F)])
    check(a["action"] == "SELL" and a["weight_pct"] == 0.0,
          "3b) held + ETF flips <=0 while FNG<=15 -> SELL 0%% (got %s %.1f)"
          % (a["action"], a["weight_pct"]))

    # ④ 진입 없이 LONG & ETF ok & FNG<=15(1일차) → 다음 날 FNG>15 → 그날 BUY
    a = fz_of([("CASH", T, T), ("LONG", T, F), ("LONG", T, T)])
    check(a["action"] == "BUY" and a["weight_pct"] == 10.0,
          "4a) blocked day 1 (FNG<=15) then FNG>15 day 2 -> BUY 10%% (got %s %.1f)"
          % (a["action"], a["weight_pct"]))
    a = fz_of([("LONG", T, F), ("LONG", T, T)])
    check(a["action"] == "BUY" and a["weight_pct"] == 10.0,
          "4b) 2-bar history LONG(FNG<=15) -> LONG(FNG>15) -> BUY 10%% (got %s %.1f)"
          % (a["action"], a["weight_pct"]))

    # 보유 중 FNG가 통과로 바뀌어도 그대로 HOLD · V7 CASH 전환은 청산
    a = fz_of([("LONG", T, T), ("LONG", T, F), ("LONG", T, T)])
    check(a["action"] == "HOLD" and a["weight_pct"] == 10.0,
          "held + FNG now pass -> HOLD 10%% (got %s %.1f)" % (a["action"], a["weight_pct"]))
    a = fz_of([("LONG", T, T), ("CASH", T, T)])
    check(a["action"] == "SELL" and a["weight_pct"] == 0.0,
          "V7 turns CASH while held -> SELL 0%% (got %s %.1f)" % (a["action"], a["weight_pct"]))

    # 1봉 이력뿐인 종목: held=False에서 시작 — 보유를 지어내지 않는다
    a = fz_of([("LONG", T, F)])
    check(a["action"] == "WATCH" and a["weight_pct"] == 0.0,
          "single-bar history LONG & FNG<=15 -> WATCH 0%% (got %s %.1f)" % (a["action"], a["weight_pct"]))
    a = fz_of([("LONG", T, T)])
    check(a["action"] == "BUY" and a["weight_pct"] == 10.0,
          "single-bar history LONG & FNG>15 -> BUY 10%% (got %s %.1f)" % (a["action"], a["weight_pct"]))
    a = fz_of([("CASH", T, T)])
    check(a["action"] == "WATCH" and a["weight_pct"] == 0.0,
          "single-bar history CASH -> WATCH 0%% (got %s %.1f)" % (a["action"], a["weight_pct"]))

    # signal_hist가 30봉(recent_30d)보다 길면 이력 전체를 걷는다: 40봉 전 진입 + 이후 40봉 FNG<=15 -> HOLD
    seq_long = [("CASH", T, T), ("LONG", T, T)] + [("LONG", T, F)] * 40
    a = fz_of(seq_long)
    check(a["action"] == "HOLD" and a["weight_pct"] == 10.0,
          "40-bar-old entry + 40 bars FNG<=15 (signal_hist 260-bar walk) -> HOLD 10%% (got %s %.1f)"
          % (a["action"], a["weight_pct"]))
    coins, eg = make_case(seq_long)
    for c in coins.values():
        c.pop("signal_hist", None)          # recent_30d(30봉)만 남으면 진입 봉이 창 밖으로 빠진다
    a = fz_assets(coins, eg)["ETH"]
    check(a["action"] == "WATCH" and a["weight_pct"] == 0.0,
          "same sequence with only recent_30d (no signal_hist) -> WATCH 0%% (window limit) (got %s %.1f)"
          % (a["action"], a["weight_pct"]))

    # 구형 게이트(history 없이 cur/prev/prev2만) 폴백에서도 유령 HOLD 없음·보유 유지 동작
    a = fz_of([("LONG", T, F), ("LONG", T, F)], with_history=False)
    check(a["action"] == "WATCH" and a["weight_pct"] == 0.0,
          "legacy gate (no history) never entered -> WATCH 0%% (got %s %.1f)" % (a["action"], a["weight_pct"]))
    a = fz_of([("CASH", T, T), ("LONG", T, T), ("LONG", T, F), ("LONG", T, F)], with_history=False)
    check(a["action"] == "HOLD" and a["weight_pct"] == 10.0,
          "legacy gate (no history) entered then FNG<=15 -> HOLD 10%% (got %s %.1f)" % (a["action"], a["weight_pct"]))


# ------------------------------------------------------------------ Bug 2
def test_bug2():
    print("\n[Bug 2] ETF/FNG 오래된 시드·CSV fallback 은 stale(미가용) 처리")
    orig_today = A._kst_today
    A._kst_today = lambda: "2026-12-31"          # 날짜 고정(시드 2026-12-18/19 기준 12~13일 경과)
    try:
        eg = A.eg_build(None, fz_bar="2026-12-30")
        etf, fng = eg["etf"], eg["fng"]
        check(etf["ok"] is False and etf.get("stale") is True and etf["live"] is False,
              "old ETF csv/seed -> ok False, stale True (ok=%s stale=%s)" % (etf.get("ok"), etf.get("stale")))
        dd = (etf.get("stale_detail") or {}).get("eth") or {}
        check(dd.get("age_days", 0) > A.EG_ETF_MAX_AGE_DAYS,
              "ETF stale_detail age_days %s > %d" % (dd.get("age_days"), A.EG_ETF_MAX_AGE_DAYS))
        check(etf["eth"].get("flow_25d_musd") is None and etf["btc"].get("flow_25d_musd") is None,
              "stale ETF not presented as current flow25")
        check(fng["ok"] is False and fng.get("stale") is True and fng["live"] is False,
              "old FNG csv/seed -> ok False, stale True (ok=%s stale=%s)" % (fng.get("ok"), fng.get("stale")))
        check((fng.get("age_days") or 0) > A.EG_FNG_MAX_AGE_DAYS,
              "FNG age_days %s > %d" % (fng.get("age_days"), A.EG_FNG_MAX_AGE_DAYS))
        g = eg["fz_gate"]
        check(g["etf"]["available"] is False and g["etf"]["pass"] is True and g["etf"].get("stale") is True,
              "stale ETF gate -> available False, pass True (unavailable=pass)")
        check(g["fng"]["available"] is False and g["fng"]["pass"] is True and g["fng"].get("stale") is True,
              "stale FNG gate -> available False, pass True (unavailable=pass)")

        # 라이브 FNG(최근 2일: 12-29·12-30) — bar 2026-12-30 은 lag 1일이라 12-29 관측치를 쓴다
        ts29 = int(datetime(2026, 12, 29, tzinfo=timezone.utc).timestamp())
        ts30 = int(datetime(2026, 12, 30, tzinfo=timezone.utc).timestamp())

        def fng_live(v29):
            return json.dumps({"name": "Fear and Greed Index", "data": [
                {"value": str(v29), "value_classification": "Extreme Fear", "timestamp": str(ts29)},
                {"value": "20", "value_classification": "Extreme Fear", "timestamp": str(ts30)}]})

        eg2 = A.eg_build({"fng": fng_live(12)}, fz_bar="2026-12-30")
        check(eg2["fng"]["ok"] is True and eg2["fng"]["live"] is True and eg2["fng"]["stale"] is False,
              "fresh live FNG -> ok True, live True, stale False")
        check(eg2["fz_gate"]["fng"]["available"] is True and eg2["fz_gate"]["fng"]["pass"] is False,
              "fresh FNG=12 (<=15) gate available True, pass False (got %s)" % eg2["fz_gate"]["fng"])
        eg3 = A.eg_build({"fng": fng_live(24)}, fz_bar="2026-12-30")
        check(eg3["fz_gate"]["fng"]["available"] is True and eg3["fz_gate"]["fng"]["pass"] is True,
              "fresh FNG=24 (>15) gate available True, pass True (got %s)" % eg3["fz_gate"]["fng"])

        # 라이브 전부 실패 + 옛 시드 기반 캐시: 캐시조차 오래됐으면 현재 값처럼 내보내지 않는다
        orig_live = A._eg_live_texts
        try:
            old_block = {"note": A.EG_NOTE, "schema": A.EG_SCHEMA - 1,
                         "etf": {"ok": True, "latest_date": "2026-12-18",
                                 "eth": {"latest_date": "2026-12-18", "flow_25d_musd": -100.0},
                                 "btc": {"latest_date": "2026-12-18", "flow_25d_musd": 50.0},
                                 "combined": {"latest_date": "2026-12-18", "flow_25d_musd": -50.0}},
                         "fng": {"ok": True, "date": "2026-12-19", "value": 12, "pass": False,
                                 "threshold": 15}}
            A._eg_cache_write(old_block)
            A._eg_live_texts = lambda: {}
            out = A.external_gates_payload()
            check(out["etf"].get("ok") is False and out["etf"].get("stale") is True,
                  "old cached block not reused when live fails (etf stale)")
            check(out["fng"].get("ok") is False and out["fng"].get("stale") is True,
                  "old cached block not reused when live fails (fng stale)")
            # 반대로 기준 안의 최근 캐시는 폴백으로 쓴다(stale 표시)
            recent = json.loads(json.dumps(old_block))
            recent["schema"] = A.EG_SCHEMA
            recent["etf"]["latest_date"] = "2026-12-30"
            recent["etf"]["eth"]["latest_date"] = "2026-12-30"
            recent["etf"]["btc"]["latest_date"] = "2026-12-30"
            recent["fng"]["date"] = "2026-12-30"
            A._eg_cache_write(recent)
            out2 = A.external_gates_payload()
            check(out2["etf"].get("ok") is True and out2["etf"].get("stale") is True,
                  "recent cache block reused as stale fallback when live fails")
        finally:
            A._eg_live_texts = orig_live
    finally:
        A._kst_today = orig_today

    # 게이트 단독: 오래된 관측치(bar 대비)는 미가용
    etf_old = {"2026-11-15": 1.0}     # 25개도 안 됨 + 오래됨
    fng_old = {"2026-12-19": 30.0}
    g_old = A._fz_gate_for_bar("2026-12-30", etf_old, fng_old)
    check(g_old["fng"]["available"] is False and g_old["fng"].get("stale") is True,
          "_fz_gate_for_bar: FNG observed 11 days before bar -> stale unavailable")
    fng_new = {"2026-12-29": 18.0}
    g_new = A._fz_gate_for_bar("2026-12-30", {}, fng_new)
    check(g_new["fng"]["available"] is True and g_new["fng"]["pass"] is True,
          "_fz_gate_for_bar: fresh FNG 18 -> available True, pass True")


# ------------------------------------------------------------------ Bug 3
def test_bug3():
    print("\n[Bug 3] 절대경로(/workspace/...) 제거 — __file__ 기준 상대 경로 해석")
    src = open(A.__file__, "r", encoding="utf-8").read()
    check("/workspace/" not in src, "no '/workspace/' literal in app.py")
    check("APP_DIR" in src and "_pick_existing" in src, "relative path helper present")
    check(os.path.isdir(A.LOCAL_BASE), "LOCAL_BASE resolves to an existing dir: %s" % A.LOCAL_BASE)
    check(os.path.exists(A.EG_ETF_CSV % "eth"), "EG_ETF_CSV resolves: %s" % (A.EG_ETF_CSV % "eth"))
    check(os.path.exists(A.EG_FNG_CSV), "EG_FNG_CSV resolves: %s" % A.EG_FNG_CSV)
    check(A.LOCAL_BASE == os.path.normpath(os.path.join(A.APP_DIR, os.path.relpath(A.LOCAL_BASE, A.APP_DIR))),
          "LOCAL_BASE derived from APP_DIR")
    idx = open(os.path.join(os.path.dirname(A.__file__), "index.html"), "r", encoding="utf-8").read()
    check("/workspace/" not in idx, "no '/workspace/' literal in index.html")


# ------------------------------------------------------------------ Bug 4
def test_bug4():
    print("\n[Bug 4] 펀딩비 과열 배지 — 최신 1회(8h) 기준임을 명시(연구 3일 평균과 상이)")
    hist = [100.0] * 31
    oh = A.overheat_info({"closes_hist": hist}, 0.0004)
    check(oh["funding"] is True and oh.get("funding_basis") == "latest_8h",
          "funding hot (0.0004 > 0.0003) with basis latest_8h")
    check("3일 평균" in (oh.get("funding_note") or ""), "funding_note mentions 3-day-average difference")
    oh2 = A.overheat_info({"closes_hist": hist}, 0.0002)
    check(oh2["funding"] is False, "funding 0.0002 not hot")
    idx = open(os.path.join(os.path.dirname(A.__file__), "index.html"), "r", encoding="utf-8").read()
    check("연구 기준 3일 평균과 상이" in idx, "index.html label: 연구 기준 3일 평균과 상이")
    check("최신 1회" in idx, "index.html label: 최신 1회")


# ------------------------------------------------------------------ Bug 5
def test_bug5():
    print("\n[Bug 5] 장중 거래량 배수 — 24시간 누적 ÷ 24시간 일봉 평균 (같은 기준)")
    orig_frac = A._kst_day_fraction
    try:
        A._kst_day_fraction = lambda: 0.5
        r = A.volume_live(1000.0, 100.0, 1200.0)
        check(r["volume_live_pace"] == 1.2 and r["volume_live_raw"] == 1.2
              and r["volume_live_basis"] == "24h",
              "24h basis: 1200/1000 = 1.20, elapsed fraction not used (got %s)" % r)
        A._kst_day_fraction = lambda: 0.1
        r2 = A.volume_live(1000.0, 100.0, 1200.0)
        check(r2["volume_live_pace"] == 1.2, "result independent of KST day fraction")
        # 24h 값이 없을 때만 달력일 누적 ÷ 경과 비율 폴백(기준 다름 표시)
        A._kst_day_fraction = lambda: 0.5
        r3 = A.volume_live(1000.0, 100.0, None)
        check(r3["volume_live_basis"] == "calendar_day_scaled" and r3["volume_live_pace"] == 0.2,
              "fallback basis calendar_day_scaled (got %s)" % r3)
    finally:
        A._kst_day_fraction = orig_frac
    src = open(A.__file__, "r", encoding="utf-8").read()
    check("acc_trade_volume_24h" in src, "/api/live ticker reads acc_trade_volume_24h")


def main():
    print("mini-app dir:", MINI)
    test_bug1()
    test_bug2()
    test_bug3()
    test_bug4()
    test_bug5()
    print("\n" + ("ALL OK" if not FAILS else "%d FAILURES: %s" % (len(FAILS), FAILS)))
    return 0 if not FAILS else 1


if __name__ == "__main__":
    sys.exit(main())
