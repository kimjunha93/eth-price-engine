"""Phase 3 — real-time shadow logger (append-only, self-scoring).

Contract: ../reports/phase3_prereg.md §7.  Writes
    research/shadow_logs/phase3_daily_log.jsonl
one JSON object per line, append-only. Existing lines are never edited or deleted.

Event kinds
  prediction     one per (coin, data_asof); frozen forecast for the next confirmed turn
  grade          appended once the predicted turn is confirmed; scores it
  amendment      a later correction of an earlier record (keeps the previous value hash)
  invalidation   a record that must not be counted (reason + time), history preserved
  noop           same (coin, data_asof) already present — idempotent daily run

    python3 phase3_shadow_logger.py                 # log today's closed bar for BTC, ETH
    python3 phase3_shadow_logger.py --asof 2026-12-09
    python3 phase3_shadow_logger.py --grade-only    # append missing grades only
    python3 phase3_shadow_logger.py --status        # counts, no writes
    python3 -m unittest phase3_shadow_logger_test -v
"""
import argparse
import hashlib
import json
import math
import pathlib
import sys
import time
from datetime import datetime, timedelta, timezone

import phase3_lib as P
import wave_prediction_lib as W

HERE = pathlib.Path(__file__).resolve().parent
LOG = HERE.parent / "shadow_logs" / "phase3_daily_log.jsonl"
MODEL_VERSION = "phase3-v2-integrity/ATR2.5"
PIVOT_DEF = "ATR2.5"


# ------------------------------------------------------------------ helpers
def sha(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False)
                          .encode()).hexdigest()[:32]


def append(rows, path=LOG):
    """Append rows as JSON lines. Never rewrites what is already on disk."""
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n")


def read_log(path=LOG):
    path = pathlib.Path(path)
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            out.append(json.loads(line))
    return out


def state(rows):
    """Latest prediction per pred_id, plus which ones are graded / amended / invalidated."""
    preds, grades, amendments, invalid = {}, {}, {}, set()
    for r in rows:
        ev = r.get("event")
        if ev == "prediction":
            preds[r["pred_id"]] = r
        elif ev == "grade":
            grades[r["pred_id"]] = r
        elif ev == "amendment":
            amendments.setdefault(r["pred_id"], []).append(r)
        elif ev == "invalidation":
            invalid.add(r["pred_id"])
    return preds, grades, amendments, invalid


def bars_window(coin, asof):
    """Closed daily bars up to and including `asof` (the research data source)."""
    bars, days = W.load_bars(coin)
    keep = [d for d in days if d <= asof]
    return {d: bars[d] for d in keep}, keep


# --------------------------------------------------------------- prediction
def previous_same_type(piv, k, s):
    want = 'high' if s > 0 else 'low'
    return next((piv[j]['price'] for j in range(k, -1, -1) if piv[j]['type'] == want), None)


def eligible_predictions(preds, invalid):
    return {pid: row for pid, row in preds.items()
            if pid not in invalid and row.get('model_version') == MODEL_VERSION}


def build_prediction(coin, asof, bars=None, days=None):
    """Frozen forecast from data up to `asof`. Returns a prediction record dict."""
    if bars is None:
        bars, days = bars_window(coin, asof)
    days = [d for d in days if d <= asof]
    bars = {d: bars[d] for d in days}
    mkt = P.Market3(coin, bars, days)
    i = mkt.idx[asof]
    feat = P.Features3(mkt, PIVOT_DEF)
    ctx_row = feat.at(i)
    if ctx_row is None:
        raise SystemExit("no pivot context at %s %s" % (coin, asof))
    k = feat.last_pivot(i)
    if k is None:
        raise SystemExit("no confirmed pivot at %s %s" % (coin, asof))
    piv = feat.piv
    # the target is the NEXT turn, which by construction is not in the data yet
    s = 1 if piv[k]["type"] == "low" else -1
    last_same = previous_same_type(piv, k, s)
    tr = P.trainer3_for(mkt, feat, i)
    levels = {}
    for m in P.METHODS:
        if m == "m_ens":
            continue
        lv, why = P.predict_live(P.LIB_NAME[m], i, mkt, feat, tr)
        levels[m] = lv if P.ok_level(lv) else None
    levels["m_ens"] = P.ensemble_level(levels)
    kn = (tr.knn_variants(s, ctx_row, {"base": (tuple(W.FEATS), None)}).get("base")
          if tr else None)
    base = tr.base_rates(s) if tr else dict(p_abs=0.999 if s > 0 else 0.001, p_ext=0.5)
    run_ext = ctx_row.get("run_ext")
    broke = None
    if last_same is not None and run_ext is not None:
        broke = (run_ext > last_same) if s > 0 else (run_ext < last_same)
    p_run = (tr.run_rule_rate(s, broke) if (tr and broke is not None) else None)
    asof_rows = [dict(day=d, o=bars[d]["o"], h=bars[d]["h"], l=bars[d]["l"],
                      c=bars[d]["c"], v=bars[d].get("v", 0.0)) for d in days]
    pred = dict(
        event="prediction", pred_id="%s-%s-%s" % (MODEL_VERSION.replace("/", "_"), coin, asof),
        model_version=MODEL_VERSION, coin=coin,
        run_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        data_asof=asof, source="Binance/CMC stitched daily (research data/alltime)",
        price=mkt.c[i], regime=P.REGIMES.get(mkt.regime[i], "NA"), regime_rule="R1",
        leg="up" if s > 0 else "down",
        confirmed_pivot_day=mkt.days[piv[k]["ci"]], confirmed_pivot_price=piv[k]["price"],
        run_extremum=run_ext, last_same_type_price=last_same,
        p_up_d_state=round(base["p_abs"], 4),
        p_ext_d_state=round(base["p_ext"], 4),
        p_up_d_knn=(round(kn[1], 4) if kn else None),
        p_ext_d_knn=(round(kn[2], 4) if kn else None),
        p_ext_d_run=(round(p_run, 4) if p_run is not None else None),
        target_b_run=run_ext,
        target_m_atr=levels.get("m_atr"),
        target_m_knn=(mkt.c[i] * math.exp(kn[0]) if kn else None),
        target_m_ens=levels.get("m_ens"),
        atr=mkt.atr[i],
        data_hash=sha(dict(ohlcv=P.data_hash(coin, asof_rows, asof),
                           mvrv={d: v for d, v in mkt.mvrv.items() if d < asof},
                           ratio={d: v for d, v in W.ratio_series().items() if d <= asof},
                           model=MODEL_VERSION)),
        bars_used=len(days),
    )
    return pred


# ------------------------------------------------------------------ grading
def grade_predictions(coin, bars, days, preds, grades, only_missing=True):
    """Append a grade row for every prediction whose next pivot has since been confirmed."""
    mkt = P.Market3(coin, bars, days)
    feat = P.Features3(mkt, PIVOT_DEF)
    piv = feat.piv
    out = []
    for pid, p in sorted(preds.items()):
        if p["coin"] != coin:
            continue
        if only_missing and pid in grades:
            continue
        if p["data_asof"] not in mkt.idx:
            continue
        i = mkt.idx[p["data_asof"]]
        tgt = next((q for q in piv if q["ci"] > i), None)
        if tgt is None:
            continue                                  # not confirmed yet
        actual = tgt["price"]
        y_abs = 1 if actual >= p["price"] else 0
        y_ext = None
        if p.get("last_same_type_price") is not None:
            ls = p["last_same_type_price"]
            y_ext = 1 if (actual > ls if p["leg"] == "up" else actual < ls) else 0
        levels = {k2: p.get(k2) for k2 in ("target_b_run", "target_m_atr", "target_m_knn",
                                          "target_m_ens")}
        err = {k2: (round(abs(v - actual), 4) if v else None) for k2, v in levels.items()}
        out.append(dict(
            event="grade", pred_id=pid, coin=coin,
            graded_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            actual_pivot_day=mkt.days[tgt["pi"]], actual_confirm_day=mkt.days[tgt["ci"]],
            actual_price=actual, y_up_abs=y_abs, y_up_ext=y_ext,
            dir_abs_hit={k2: (int((p[k3] >= 0.5) == bool(y_abs)) if p.get(k3) is not None else None)
                         for k2, k3 in (("d_state", "p_up_d_state"), ("d_knn", "p_up_d_knn"))},
            dir_ext_hit={"d_state": (int((p["p_ext_d_state"] >= 0.5) == bool(y_ext))
                                     if y_ext is not None else None),
                         "d_knn": (int((p["p_ext_d_knn"] >= 0.5) == bool(y_ext))
                                   if (y_ext is not None and p.get("p_ext_d_knn") is not None)
                                   else None),
                         "d_run": (int((p["p_ext_d_run"] >= 0.5) == bool(y_ext))
                                   if (y_ext is not None and p.get("p_ext_d_run") is not None)
                                   else None)},
            abs_err=err,
            pct_err={k2: (round(100.0 * v / actual, 3) if v is not None else None)
                     for k2, v in err.items()},
            atr_err={k2: (round(v / p["atr"], 3) if (v is not None and p.get("atr")) else None)
                     for k2, v in err.items()},
        ))
    return out


# --------------------------------------------------------------------- main
def run(coins=("BTC", "ETH"), asof=None, path=LOG, grade_only=False, status=False):
    rows = read_log(path)
    preds, grades, amendments, invalid = state(rows)
    if status:
        return dict(predictions=len(preds), graded=len(grades),
                    pending=len([p for p in eligible_predictions(preds, invalid) if p not in grades]),
                    invalid=len(invalid), amendments=sum(len(v) for v in amendments.values()) - 0,
                    lines=len(rows))
    new = []
    latest_closed = (datetime.now(timezone.utc).date() - timedelta(days=1)).isoformat()
    if asof is not None and asof > latest_closed:
        raise SystemExit("Requested candle is not closed")
    if asof is not None and not grade_only and pathlib.Path(path).resolve() == LOG.resolve():
        raise SystemExit("Historical replay requires a separate --log path")
    W.configure_live_end(asof or latest_closed)
    for coin in coins:
        bars, days = bars_window(coin, asof or latest_closed)
        if not days:
            continue
        last = days[-1]
        if last != (asof or latest_closed):
            raise SystemExit(f'Stale {coin} data: {last}; expected {asof or latest_closed}. Refresh data first.')
        if not grade_only:
            pid_guess = "%s-%s-%s" % (MODEL_VERSION.replace("/", "_"), coin, last)
            if pid_guess in preds:
                new.append(dict(event="noop", pred_id=pid_guess, coin=coin,
                                run_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                                reason="already logged"))
            else:
                pred = build_prediction(coin, last, bars, days)
                new.append(pred)
                preds[pred["pred_id"]] = pred
        new += grade_predictions(coin, bars, days, eligible_predictions(preds, invalid), grades)
    if new:
        append(new, path)
    return dict(appended=len(new),
                predictions=sum(1 for r in new if r["event"] == "prediction"),
                grades=sum(1 for r in new if r["event"] == "grade"),
                noop=sum(1 for r in new if r["event"] == "noop"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("coins", nargs="*", default=["BTC", "ETH"])
    ap.add_argument("--asof", default=None, help="YYYY-MM-DD (default: latest closed bar)")
    ap.add_argument("--log", default=str(LOG))
    ap.add_argument("--grade-only", action="store_true")
    ap.add_argument("--status", action="store_true")
    a = ap.parse_args()
    res = run(tuple(a.coins or ["BTC", "ETH"]), a.asof, pathlib.Path(a.log),
              grade_only=a.grade_only, status=a.status)
    print(json.dumps(res, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
