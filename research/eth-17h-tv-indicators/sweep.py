"""Tier A/B/C 대규모 탐색.

Tier A (core 모드 전수): 가족당 core 모드 2개 → k=1,2,3,4 (가족 중복 없이) 전수 조합.
   전략: 진입 = 선택한 모드들의 E AND, 청산 = 선택한 모드들의 X OR.
Tier B (전체 모드 확장): k=1 은 같은 가족 내 (E_i, X_j) 모든 쌍, k=2 는 두 가족의 모든 모드 쌍.
Tier C (ATR 트레일링 스탑 비대칭): 진입 = 모드 E(1~2개 AND), 청산 = 종가 < 진입 후 최고 종가 − mult×ATR.
"""
from __future__ import annotations

import hashlib
import itertools
import json
import pickle
import time
from pathlib import Path

import numpy as np
import pandas as pd

import common as C
import modes as M

HERE = Path(__file__).resolve().parent
RES = HERE / "results"

_G = {}


def _init_globals():
    if "_D" not in _G:
        D = C.Data()
        modes = M.build_all_modes(D)
        _G["_D"] = D
        _G["_modes"] = modes
        _G["_atr14"] = C.atr(D.h, D.l, D.c, 14)
        _G["_atr10"] = C.atr(D.h, D.l, D.c, 10)


def _find_modes():
    _init_globals()
    return _G["_modes"]


def _eval_static_combo(ent_idx, exi_idx):
    """진입 = AND(E[ent_idx]), 청산 = OR(X[exi_idx])."""
    _init_globals()
    D = _G["_D"]
    modes = _G["_modes"]
    E = modes[ent_idx[0]]["E"].copy()
    for i in ent_idx[1:]:
        E &= modes[i]["E"]
    X = modes[exi_idx[0]]["X"].copy()
    for i in exi_idx[1:]:
        X |= modes[i]["X"]
    pos = C.pos_from_signals(E, X, D.start)
    r = C.daily_returns(pos, D)
    return _pack(pos, r, D)


def _pack(pos, r, D):
    out = {}
    for key in ("full", "is", "oos", "etf"):
        a, b = D.slices[key]
        yrs = D.slice_years[key]
        m = C.metrics_from_returns(r[a:b], yrs)
        out[f"{key}_cagr"] = float(m["cagr"] * 100)
        out[f"{key}_mdd"] = float(m["mdd"] * 100)
        out[f"{key}_calmar"] = float(m["calmar"])
        out[f"{key}_sharpe"] = float(m["sharpe"])
    out["final"] = float(np.exp(np.sum(np.log1p(r[D.start:]))) )
    # 거래 통계
    n = D.n
    d = np.diff(np.concatenate([[0], pos.astype(np.int8), [0]]))
    en = np.flatnonzero(d == 1)
    ex = np.flatnonzero(d == -1)
    nt = len(en)
    out["trades"] = int(nt)
    out["exposure"] = float(pos[D.start:].mean() * 100)
    if nt:
        cum = np.concatenate([[1.0], np.cumprod(1.0 + r[D.start:])])
        start_i = en - D.start
        end_i = np.minimum(ex, n - 1) - D.start + 1
        tret = cum[end_i] / cum[start_i] - 1.0
        out["win_rate"] = float((tret > 0).mean() * 100)
        out["avg_hold"] = float(np.mean(np.minimum(ex, n - 1) - en))
        gp = tret[tret > 0].sum()
        gl = -tret[tret <= 0].sum()
        out["profit_factor"] = float(gp / gl) if gl > 0 else float("nan")
        out["best_trade"] = float(tret.max() * 100)
        out["worst_trade"] = float(tret.min() * 100)
    else:
        out["win_rate"] = float("nan")
        out["avg_hold"] = float("nan")
        out["profit_factor"] = float("nan")
        out["best_trade"] = float("nan")
        out["worst_trade"] = float("nan")
    return out


def _eval_trailing(args):
    ent_idx, mult, atr_key = args
    _init_globals()
    D = _G["_D"]
    modes = _G["_modes"]
    E = modes[ent_idx[0]]["E"].copy()
    for i in ent_idx[1:]:
        E &= modes[i]["E"]
    atr_arr = _G["_" + atr_key]
    pos, trades = C.run_trailing(E, atr_arr, mult, D)
    r = C.daily_returns(pos, D)
    return _pack(pos, r, D)


def _task_static(arg):
    return _eval_static_combo(arg[0], arg[1])


def build_combos(modes):
    """전략 목록: list of dict(entry_idx tuple, exit_idx tuple, tier, k, ...)."""
    fams = M.FAMILY_ORDER
    core_by_fam = {f: [i for i, m in enumerate(modes) if m["family"] == f and m["core"]] for f in fams}
    all_by_fam = {f: [i for i, m in enumerate(modes) if m["family"] == f] for f in fams}
    strategies = []

    # --- Tier A: core exhaustive k=1..4
    for k in range(1, 5):
        for fams_sel in itertools.combinations(fams, k):
            for choice in itertools.product(*[core_by_fam[f] for f in fams_sel]):
                strategies.append(dict(entry_idx=tuple(choice), exit_idx=tuple(choice), tier="A", k=k))

    # --- Tier B: all modes, k=1 within-family (E_i, X_j) pairs, k=2 across families
    for f in fams:
        ms = all_by_fam[f]
        for a in ms:
            for b in ms:
                if a == b:
                    continue  # same-mode pair is already Tier A (core) or covered in k=1 single mode
                strategies.append(dict(entry_idx=(a,), exit_idx=(b,), tier="B", k=1))
    for fa, fb in itertools.combinations(fams, 2):
        for a in all_by_fam[fa]:
            for b in all_by_fam[fb]:
                strategies.append(dict(entry_idx=(a, b), exit_idx=(a, b), tier="B", k=2))

    # --- Tier C: trailing stop (ATR14×2,3,4 / ATR10×3), entry = 1~2 mode AND
    trail = [("atr14", 2.0), ("atr14", 3.0), ("atr14", 4.0), ("atr10", 3.0)]
    all_modes = list(range(len(modes)))
    entries = [(i,) for i in all_modes]
    core_indices = [i for i, m in enumerate(modes) if m["core"]]
    for a, b in itertools.combinations(core_indices, 2):
        if modes[a]["family"] != modes[b]["family"]:
            entries.append((a, b))
    for ent in entries:
        for atr_key, mult in trail:
            k = len(ent) + 1
            strategies.append(dict(entry_idx=tuple(ent), exit_idx=tuple(), tier="C", k=k,
                                   trail=(atr_key, mult)))
    return strategies


def combo_hash(E, X):
    h = hashlib.blake2b(digest_size=16)
    h.update(np.packbits(E).tobytes())
    h.update(np.packbits(X).tobytes())
    return h.digest()


def run_all(processes=4):
    _init_globals()
    D = _G["_D"]
    modes = _G["_modes"]
    fams = M.FAMILY_ORDER
    print(f"modes: {len(modes)} (core {sum(m['core'] for m in modes)}), families {len(fams)}")
    t0 = time.time()
    strategies = build_combos(modes)
    print("raw strategies:", len(strategies), f"({time.time() - t0:.1f}s)")

    # dedupe (static tiers)
    seen = {}
    unique = []
    n_dup = 0
    for s in strategies:
        if s["tier"] == "C":
            # 트레일링은 신호 해시 대신 (entry_idx, trail) 키로 중복 제거
            key = ("C", s["entry_idx"], s["trail"])
            if key in seen:
                n_dup += 1
                continue
            seen[key] = True
            unique.append(s)
            continue
        E = modes[s["entry_idx"][0]]["E"]
        if len(s["entry_idx"]) > 1:
            E = E.copy()
            for i in s["entry_idx"][1:]:
                E = E & modes[i]["E"]
        X = modes[s["exit_idx"][0]]["X"]
        if len(s["exit_idx"]) > 1:
            X = X.copy()
            for i in s["exit_idx"][1:]:
                X = X | modes[i]["X"]
        h = combo_hash(E, X)
        if h in seen:
            seen[h]["dups"].append(s)
            n_dup += 1
            continue
        s["dups"] = []
        seen[h] = s
        unique.append(s)
    print("unique strategies:", len(unique), "dups removed:", n_dup, f"({time.time() - t0:.1f}s)")

    # evaluate
    from multiprocessing import Pool
    static_tasks = [(s["entry_idx"], s["exit_idx"]) for s in unique if s["tier"] != "C"]
    static_pos = [i for i, s in enumerate(unique) if s["tier"] != "C"]
    trail_tasks = [(s["entry_idx"], s["trail"][1], s["trail"][0]) for s in unique if s["tier"] == "C"]
    trail_pos = [i for i, s in enumerate(unique) if s["tier"] == "C"]
    res = [None] * len(unique)
    with Pool(processes) as pool:
        t1 = time.time()
        out_static = pool.map(_task_static, static_tasks, chunksize=50)
        for i, o in zip(static_pos, out_static):
            res[i] = o
        print("static done", f"({time.time() - t1:.1f}s)")
        if trail_tasks:
            t1 = time.time()
            out_trail = pool.map(_eval_trailing, trail_tasks, chunksize=20)
            for i, o in zip(trail_pos, out_trail):
                res[i] = o
            print("trailing done", f"({time.time() - t1:.1f}s)")

    # flatten to table
    rows = []
    for s, m in zip(unique, res):
        ent = s["entry_idx"]
        # representative entry names (follow first entry mode chain; tiers A/B have same composition)
        names = "+".join(modes[i]["id"] for i in ent)
        famset = "+".join(dict.fromkeys(modes[i]["family"] for i in ent))
        row = dict(
            tier=s["tier"], k=s["k"], n_indicators=s["k"],
            entry_ids=names, families=famset,
            exit_ids="+".join(modes[i]["id"] for i in s["exit_idx"]) if s["exit_idx"] else "ATRTrail",
            n_dups=len(s.get("dups", [])),
            trail=(f"{s['trail'][0]}x{s['trail'][1]}" if s["tier"] == "C" else ""),
        )
        row.update(m)
        rows.append(row)
    df = pd.DataFrame(rows)
    print("table shape", df.shape, f"total {time.time() - t0:.1f}s")
    return df, unique, modes, D


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--proc", type=int, default=4)
    ap.add_argument("--quick", action="store_true")
    args = ap.parse_args()
    df, unique, modes, D = run_all(args.proc)
    df.to_csv(RES / "sweep_results.csv.gz", index=False, compression="gzip")
    with open(RES / "sweep_meta.pkl", "wb") as f:
        pickle.dump(dict(unique=unique, mode_ids=[m["id"] for m in modes],
                         mode_family=[m["family"] for m in modes],
                         mode_core=[m["core"] for m in modes],
                         days=[str(d.date()) for d in D.days]), f)
    print("saved")
