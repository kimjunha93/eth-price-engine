#!/usr/bin/env python3
"""
바이낸스 선물 공개 데이터(data.binance.vision 덤프; fapi.binance.com 은 451 차단) 수집.

1) funding   : USDT-M 무기한 선물 펀딩비 월별 덤프(2020-01~2026-11) → data/raw/funding/{SYM}.csv
2) okx_fund  : 2026-12 월 결측분 보충 (OKX funding-rate-history, 최근 ~40일만)
3) metrics   : 일별 metrics 덤프(OI·상위트레이더 L/S·계좌 L/S·테이커 비율, 5분 스냅샷 289행/일)
               → 일별 집계 → data/raw/metrics_daily/{SYM}.csv
4) muni      : metrics 대상 심볼 선정 (2026년 바이낸스 현물 거래대금 상위 40개, 선물 존재)

실행 예:
  python3 collect_futures.py funding 0 4
  python3 collect_futures.py okx_fund
  python3 collect_futures.py muni
  python3 collect_futures.py metrics 0 5
"""
import csv
import io
import json
import re
import sys
import time
import urllib.parse
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RAW = ROOT / "data" / "raw"
UA = {"User-Agent": "Mozilla/5.0 (research; alt-external-signals)"}
S3 = "https://s3-ap-northeast-1.amazonaws.com/data.binance.vision?"
BASE = "https://data.binance.vision/"
MET_START, MET_END = "2024-01-01", "2026-12-23"


def fetch_bytes(url, tries=4, timeout=40):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except Exception as e:  # noqa
            last = e
            time.sleep(1.0 * (i + 1))
    raise last


def load_universe():
    rows = list(csv.DictReader(open(RAW / "universe_common.csv")))
    return rows


def list_keys(prefix):
    keys, marker = [], ""
    while True:
        q = {"prefix": prefix, "max-keys": 1000}
        if marker:
            q["marker"] = marker
        xml = fetch_bytes(S3 + urllib.parse.urlencode(q)).decode()
        keys += re.findall(r"<Key>([^<]+)</Key>", xml)
        m = re.search(r"<NextMarker>([^<]+)</NextMarker>", xml)
        if "<IsTruncated>true</IsTruncated>" not in xml or not m:
            break
        marker = m.group(1)
    return keys


# ------------------------------------------------------------------ funding
def funding_symbols():
    rows = load_universe()
    syms = [r["futures_symbol"] for r in rows if r["futures_symbol"]]
    return sorted(set(syms))


def _parse_funding_zip(b):
    z = zipfile.ZipFile(io.BytesIO(b))
    out = []
    for n in z.namelist():
        txt = z.read(n).decode()
        lines = txt.splitlines()
        hdr = [h.strip() for h in lines[0].split(",")]
        ct_i = hdr.index("calc_time") if "calc_time" in hdr else hdr.index("fundingTime")
        in_i = hdr.index("funding_interval_hours") if "funding_interval_hours" in hdr else None
        rt_i = hdr.index("last_funding_rate") if "last_funding_rate" in hdr else hdr.index("fundingRate")
        for ln in lines[1:]:
            if not ln.strip():
                continue
            p = ln.split(",")
            ct = int(float(p[ct_i]))
            ih = float(p[in_i]) if in_i is not None and p[in_i] else 8.0
            rt = float(p[rt_i])
            out.append((ct, ih, rt))
    return out


def collect_funding(slice_i, slice_n):
    outdir = RAW / "funding"
    outdir.mkdir(parents=True, exist_ok=True)
    syms = funding_symbols()[slice_i::slice_n]
    for sym in syms:
        path = outdir / f"{sym}.csv"
        if path.exists() and path.stat().st_size > 50:
            continue
        keys = [k for k in list_keys(f"data/futures/um/monthly/fundingRate/{sym}/") if k.endswith(".zip")]
        if not keys:
            print("no keys", sym)
            continue
        urls = [BASE + k for k in keys]

        def dl(u):
            try:
                return _parse_funding_zip(fetch_bytes(u))
            except Exception as e:
                return []

        rows = []
        with ThreadPoolExecutor(12) as ex:
            for r in ex.map(dl, urls):
                rows += r
        rows = sorted({(a, b, c) for a, b, c in rows})
        with open(path, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["calc_time", "interval_h", "rate"])
            w.writerows(rows)
        print(f"funding {sym} months={len(keys)} rows={len(rows)}", flush=True)


def collect_okx_funding():
    """OKX funding-rate-history 로 2026-12 결측분만 보충(교차 확인용)."""
    outdir = RAW / "funding_okx_recent"
    outdir.mkdir(parents=True, exist_ok=True)
    inst = json.loads(fetch_bytes("https://www.okx.com/api/v5/public/instruments?instType=SWAP").decode())["data"]
    okx = {}
    for d in inst:
        if d.get("settleCcy") == "USDT":
            okx.setdefault(d["ctValCcy"].upper() if d.get("ctValCcy") else d["instId"].split("-")[0], d["instId"])
    rows_u = load_universe()
    need = []
    for r in rows_u:
        fs = r["futures_symbol"]
        if not fs:
            continue
        sym = r["symbol"]
        cand = okx.get(sym) or okx.get(fs[:-4]) or okx.get(sym.lower())
        if cand:
            need.append((fs[:-4], cand))
    # 1) 최신 100개 → 대략 2026-11 말~12월 전체
    for fs, instid in need:
        p = outdir / f"{fs}.csv"
        if p.exists() and p.stat().st_size > 20:
            continue
        try:
            j = json.loads(fetch_bytes(f"https://www.okx.com/api/v5/public/funding-rate-history?instId={instid}&limit=100").decode())
            data = j.get("data", [])
        except Exception as e:
            print("okx err", fs, e)
            continue
        rows = [(int(x["fundingTime"]), float(x["fundingRate"])) for x in data]
        with open(p, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["fundingTime", "fundingRate"])
            w.writerows(sorted(rows))
        time.sleep(0.12)
    print("okx recent files", len(list(outdir.glob('*.csv'))), "of", len(need))


# ------------------------------------------------------------------ metrics
def build_metrics_universe(top_n=40):
    """2026년 바이낸스 현물 USDT 거래대금(중앙값) 상위 N개 + 선물 존재."""
    import statistics
    rows = load_universe()
    out = []
    for r in rows:
        if not r["futures_symbol"]:
            continue
        p = RAW / "binance_daily" / f"{r['symbol']}.csv"
        if not p.exists():
            continue
        qv = []
        for c in csv.DictReader(open(p)):
            if c["date"] >= "2026-01-01" and c["date"] <= "2026-12-24":
                qv.append(float(c["quote_vol"]))
        if len(qv) < 30:
            continue
        out.append((statistics.median(qv), r["symbol"], r["futures_symbol"]))
    out.sort(reverse=True)
    sel = out[:top_n]
    with open(RAW / "metrics_universe.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["symbol", "futures_symbol", "median_quote_vol_2026"])
        for med, s, fs in sel:
            w.writerow([s, fs, int(med)])
    print("metrics universe:", ",".join(s for _, s, _ in sel))
    return sel


def _agg_metrics_zip(b):
    """하루치 metrics zip → 일별 집계 dict"""
    z = zipfile.ZipFile(io.BytesIO(b))
    n = z.namelist()[0]
    lines = z.read(n).decode().splitlines()
    hdr = lines[0].split(",")
    ix = {h: i for i, h in enumerate(hdr)}
    rows = [ln.split(",") for ln in lines[1:] if ln.strip()]
    if not rows:
        return None
    def f(r, k):
        v = r[ix[k]]
        return float(v) if v not in ("", "NaN") else float("nan")
    oi = [f(r, "sum_open_interest_value") for r in rows]
    oic = [f(r, "sum_open_interest") for r in rows]
    return {
        "n": len(rows),
        "oi_val_first": oi[0], "oi_val_last": oi[-1], "oi_val_max": max(oi), "oi_val_min": min(oi),
        "oi_coin_last": oic[-1],
        "top_sum_ls_last": f(rows[-1], "sum_toptrader_long_short_ratio"),
        "top_count_ls_last": f(rows[-1], "count_toptrader_long_short_ratio"),
        "count_ls_last": f(rows[-1], "count_long_short_ratio"),
        "taker_ratio_last": f(rows[-1], "sum_taker_long_short_vol_ratio"),
    }


def collect_metrics(slice_i, slice_n):
    import datetime as dt
    outdir = RAW / "metrics_daily"
    outdir.mkdir(parents=True, exist_ok=True)
    univ = list(csv.DictReader(open(RAW / "metrics_universe.csv")))
    univ = univ[slice_i::slice_n]
    days = []
    d = dt.date.fromisoformat(MET_START)
    end = dt.date.fromisoformat(MET_END)
    while d <= end:
        days.append(d.isoformat())
        d += dt.timedelta(days=1)
    for i, u in enumerate(univ):
        sym = u["symbol"]
        fs = u["futures_symbol"]
        path = outdir / f"{sym}.csv"
        cols = ["date", "n", "oi_val_first", "oi_val_last", "oi_val_max", "oi_val_min", "oi_coin_last",
                "top_sum_ls_last", "top_count_ls_last", "count_ls_last", "taker_ratio_last"]
        rows = {}
        if path.exists() and path.stat().st_size > 100:
            for r in csv.DictReader(open(path)):
                rows[r["date"]] = {k: (r[k] if k == "date" else float(r[k])) for k in cols}
        urls = [(d, f"{BASE}data/futures/um/daily/metrics/{fs}/{fs}-metrics-{d}.zip") for d in days if d not in rows]

        def dl(item):
            d_, url = item
            try:
                return d_, _agg_metrics_zip(fetch_bytes(url, tries=2))
            except Exception:
                return d_, None

        with ThreadPoolExecutor(16) as ex:
            for d_, agg in ex.map(dl, urls):
                if agg:
                    rows[d_] = agg
        with open(path, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(cols)
            for d_ in sorted(rows):
                w.writerow([d_] + [rows[d_][c] for c in cols[1:]])
        obs = sorted(rows)
        print(f"metrics [{slice_i}] {i+1}/{len(univ)} {sym} days={len(rows)} "
              f"{obs[0] if obs else None}~{obs[-1] if obs else None}", flush=True)


if __name__ == "__main__":
    task = sys.argv[1]
    if task == "funding":
        collect_funding(int(sys.argv[2]), int(sys.argv[3]))
    elif task == "okx_fund":
        collect_okx_funding()
    elif task == "muni":
        build_metrics_universe(int(sys.argv[2]) if len(sys.argv) > 2 else 40)
    elif task == "metrics":
        collect_metrics(int(sys.argv[2]), int(sys.argv[3]))
