#!/usr/bin/env python3
"""Daily shadow logger for the validated Nansen exchange-inflow short strategy.
Rule: BTC < 50MA (free OKX BTC-USDT daily check) -> scan 52 tokens via Nansen historical-token-flow-summary
      -> log entries where exchange_net_flow_usd > +$100k AND exchange_net_flow_usd / avg > 2.0x (legacy baseline, kept for comparison)
      -> auto-score matured positions on the exact 72h standard (1x short, SL +15%, fee 0.20%).

2027-01-02 가설 A 반영 (규칙 동결 · 원규칙 기록은 그대로 유지):
  HYP_A       = ex >= $300,000 AND ex_ratio > 2.0 AND r24_prior_pct > -5.0%  (직전 UTC 일봉 open→close, 108일 검증)
  LEGACY_ONLY = 기존 기준선(ex > $100k & ex_ratio > 2.0)은 통과하지만 가설 A 는 아님 (소액 또는 이미 급락)
  WATCH       = 관찰 구간(기준선 직전) / NONE = 관망
  모든 shadow_log.jsonl 행 · shadow_snapshot.json 토큰에 hyp_a_pass / tier / r24_prior_pct / is_repeat_open 부착.
  `--reclassify`: 로컬 파일만으로 태그 소급 부착 + 스냅샷·요약 재생성 (네트워크 0 · Nansen 크레딧 0).

2027-01-02 감사 지적 5건 수정 (commit f59d626 감사 반영 · 규칙 동결):
  1. 레짐: OKX BTC-USDT 1Dutc 의 '확정 전일' 종가 < 전일까지 MA50 만 사용 (당일 진행 중 봉 제외 · regime_from_daily).
  2. is_repeat_open 집행: 중복 진입 행은 is_repeat_open=True · counted_in_portfolio=False 로 원본 보존하되
     활성 포트폴리오/요약 카운트(open_count·hyp_a_open_count·counts.hyp_a 등)에서 제외. 중복 행은 이후 판정에서도 포지션으로 치지 않음.
  3. r24 룩어헤드 제거: 스캔 시점 롤링 change_24h_pct 폴백 삭제. 마감된 전일 UTC 일봉을 못 구하면 r24_prior_pct=None ·
     tier="DATA_MISSING" (HYP_A 통과 판정 금지). DATA_MISSING 행에는 스냅샷 change_24h_pct 프록시도 되붙이지 않음.
  4. 스캔 실패 가드 + 1H 결측 검사: Nansen 호출 실패율 > 50% 또는 OKX 가격 호출 전부 실패 → scan_status="FAILED" + stderr 경고.
     1H 채점은 72봉 타임스탬프가 start+i*3600000 으로 연속(내부 결측 0)일 때만 사용, 한 봉이라도 비면 일봉 d·d+1·d+2 폴백.
  5. 원자적 쓰기 + flock + 실행 가드: shadow_log.jsonl/snapshot/summary 는 temp 파일+fsync+os.replace 로 쓰고,
     읽기→수정→쓰기 전체를 .shadow_logger.lock flock 으로 보호. 00:05 UTC 이전 실행은 거부(--allow-early 로만 우회),
     같은 (date, sym) 행은 재실행해도 두 번 append 되지 않음.
2027-01-02 최종 동결(v1.0) — Claude·Muse 감사 잔여 구멍 마감 (규칙 동결 · 0 Nansen 크레딧):
  A. 실현 가능 진입가·원본 스냅샷 동결: 신규 행은 entry_price = entry_price_scan (스캔 완료 시점 OKX SWAP 실시간 ticker last).
     00:00 UTC 일봉 시가는 진입가로 쓰지 않는다(당일 재실행 포함 · okx_daily_open 제거).
     scan_ts_utc · entry_price_scan · raw_ex_usd · raw_ex_ratio · raw_netflow_frozen_at 을 스캔 시점에 동결한다.
     기존 shadow_log.jsonl 과거 행의 기록값은 건드리지 않는다(신규 행에만 적용).
  B. 실제 펀딩비 반영: score_open_row_72h 가 OKX 공개 funding-rate-history(실제 정산 이력 · 0 크레딧)로
     보유 구간 [진입, 청산) 펀딩을 합산 — 숏 기준 양수=수취·음수=지불. funding_pct · funding_source("okx_public"/"unavailable") ·
     funding_events · net_ex_funding_pct · net_with_funding_pct 를 기록하고 pnl_pct 에 반영한다(가용 시).
     펀딩 이력을 못 구하면 funding_source="unavailable" · net_with_funding_pct=None · pnl_pct 는 수수료만 차감한 값(추정 금지).
  C. 감사 잔여 구멍 제거:
     - 롤링 r24 프록시 폴백 완전 삭제(tag_log_rows · --reclassify 포함). r24_prior_pct 가 없으면 기준선 통과 행은 DATA_MISSING.
     - scan_status == "FAILED" 이면 부분 시그널 행을 shadow_log.jsonl 에 append 하지 않는다(실패 상태만 snapshot/summary + stderr).
     - 1H 캔들이 결측/갭이면 일봉 폴백 없이 score_status="DATA_MISSING" 만 남기고 status="open" 유지(다음 실행 재시도).
       일봉 고가 폴백은 진입 전/만기 후 가격이 섞일 수 있어 제거.
     - 같은 날 늦은 재실행이 00:00 UTC 시가를 진입가로 쓰지 못하게 한다(신규 행은 항상 스캔 시점 실시간 ticker · same_day_rerun 기록).

2027-01-02 v1.1 — 마지막 시간축 구멍 마감 (scan_ts_utc 기준 72h 창 · 규칙 동결 · 0 Nansen 크레딧):
  score_open_row_72h 의 72h 1H SL/청산 창과 펀딩 창이 여전히 date 00:00 UTC 에서 시작해
  진입 전(00:00~스캔) 고가·펀딩이 전진 채점을 오염시킬 수 있던 문제 수정.
  - 신규 행(scan_ts_utc 보유): window_start_ms = scan_ts_utc 이상 첫 1H 봉 경계(UTC 정시, _ceil_1h_ms).
    예: 00:10 UTC 스캔 → 01:00 UTC 봉부터 SL/청산 판정(진입 전 봉 0개). 펀딩은 정확히 scan_ts_utc ms 부터 [scan_ms, exit_ts_ms).
    만기 = now_utc >= window_start + 72h (자정 date+72h 아님).
  - 레거시 행(scan_ts_utc 없음 · 2026-12-31~2027-01-02 기록): 기존 00:00 UTC 창 그대로 재현(과거 행 불변).
  - 채점 행에 score_window_start_utc · score_window_end_utc(= window_start + 72h) · score_window_basis ·
    score_funding_start_utc · score_exit_ts_utc 를 기록(감사 투명성).

2027-01-02 v1.2 (영구 동결) — 5분봉 SL 블라인드 스팟(약 50분) 제거 (규칙 동결 · 0 Nansen 크레딧):
  신규 행(scan_ts_utc 보유)이 정시 경계가 아니면(예: 00:10 UTC 스캔 → 첫 1H 봉 01:00 UTC) 스캔 직후부터 첫 1H 봉 경계까지의
  구간이 1H 채점에서 비어 SL 이 그 사이에 터져도 잡히지 않았다. OKX 공개 5m 봉(bar=5m · history-candles · SWAP → 현물 폴백)으로
  [ceil_5m(scan_ts_utc), window_start_ms) 구간을 정확히 300000ms 연속(갭 0)일 때만 사용해 72개 1H 봉보다 먼저 SL(+15%)을 검사한다.
  - 5m 봉에서 SL 발동: 그 5m 봉에서 max(open, SL) 체결 · exit_reason="SL" · exit_source="okx_5m_then_1h" · exit_h=0 ·
    score_exit_ts_utc = 그 5m 봉 시각 · 펀딩은 엄격히 [scan_ts_utc, exit_ts_ms).
  - 5m 봉이 결측/갭이면 채점하지 않고 score_status="DATA_MISSING" (다음 실행 재시도 · 갭을 조용히 건너뛰지 않는다).
  - scan_ts_utc 가 정시 정각이면 5m 봉 조회 없음(score_window_basis="scan_ts_first_full_1h").
  - 레거시 행(scan_ts_utc 없음)은 기존 00:00 UTC 창 그대로(5m 조회 없음).
  - 채점 행에 score_prehour_5m_bars(검사한 5m 봉 수 · 0=미사용) 기록.

All prices are OKX USDT (free public API, no key, 0 Nansen credits):
  - BTC regime: OKX BTC-USDT 1Dutc daily candles — confirmed prior-day close vs prior-day 50MA (today's in-progress candle excluded)
  - per-symbol price: OKX SWAP bulk ticker (SYM-USDT-SWAP last / open24h)
  - 72h scoring (2027-01-02 표준화 · bear3y_oos_validation / run_2022_stress 와 동일 규칙):
      OKX SYM-USDT-SWAP(현물 폴백) 1H 캔들 72봉. 신규 행은 scan_ts_utc 이상 첫 정시 봉부터, 레거시 행은 d 00:00 UTC 부터.
      high >= entry*1.15 이면 그 봉에서 max(open, SL) 체결(갭 보수), 아니면 72h 종가(bars[71] close).
      1H 가 72봉 연속이 아니면 채점하지 않고 score_status="DATA_MISSING" (다음 실행 재시도 · 일봉 폴백 없음).
  - funding: OKX public funding-rate-history, events in [entry, exit) summed (short: +rate = received).
      신규 행은 [scan_ts_utc, exit), 레거시 행은 [d 00:00 UTC, exit).
  - forward-integrity fields on new hits (rules frozen): entry_price = entry_price_scan (live OKX ticker at scan completion),
    scan_ts_utc / entry_price_scan / raw_ex_usd / raw_ex_ratio / raw_netflow_frozen_at frozen at scan time.
Also writes shadow_snapshot.json with every scanned token's raw result (all 52: swap_only 43 + eth_major 9)
so the '온체인 입금 숏' mini-app can show a full 52-token signal board.
"""
import json, os, sys, time, statistics, tempfile, urllib.request, urllib.error
from contextlib import contextmanager
from datetime import datetime, timezone, timedelta
from concurrent.futures import ThreadPoolExecutor

try:
    import fcntl
except Exception:   # non-POSIX fallback (lock becomes a no-op)
    fcntl = None

BASE = "research/nansen_bt"
UNIVERSE_PATH = os.path.join(BASE, "universe.json")
LOG_PATH = os.path.join(BASE, "shadow_log.jsonl")
SUMMARY_PATH = os.path.join(BASE, "shadow_summary.json")
SNAPSHOT_PATH = os.path.join(BASE, "shadow_snapshot.json")

# ---------- OKX 공개 API (키 불필요 · 0 Nansen 크레딧) ----------
OKX_BASE = "https://www.okx.com/api/v5/market"
OKX_TICKERS_URL = f"{OKX_BASE}/tickers?instType=SWAP"
OKX_CANDLES_URL = f"{OKX_BASE}/candles?instId={{inst}}&bar=1Dutc&limit={{limit}}"
OKX_HISTORY_CANDLES_1H_URL = f"{OKX_BASE}/history-candles?instId={{inst}}&bar=1H&after={{after}}&limit=100"
OKX_HISTORY_CANDLES_5M_URL = f"{OKX_BASE}/history-candles?instId={{inst}}&bar=5m&after={{after}}&limit=100"
BAR_5M_MS = 5 * 60 * 1000      # OKX 5m 봉 간격(연속성 검사 · v1.2 SL 블라인드 스팟 제거)
OKX_FUNDING_URL = "https://www.okx.com/api/v5/public/funding-rate-history?instId={inst}&after={after}&limit=100"
OKX_BTC_INST = "BTC-USDT"   # 50일선 레짐 기준: OKX BTC-USDT 현물 일봉(UTC)
CURRENCY = "USDT"

ETH_MAJORS = [
    ("AAVE", "ethereum", "0x7fc66500c84a76ad7e9c93437bfc5ac33e2ddae9"),
    ("LINK", "ethereum", "0x514910771af9ca656af840dff83e8264ecf986ca"),
    ("UNI",  "ethereum", "0x1f9840a85d5af5bf1d1762f925bdaddc4201f984"),
    ("ARB",  "ethereum", "0xb50721bcf8d664c30412cfbc6cf7a15145234ad1"),
    ("ONDO", "ethereum", "0xfaba6f8e4a5e8ab82f62fe7c39859fa577269be3"),
    ("ENA",  "ethereum", "0x57e114b691db790c35207b2e685d4a43181e6061"),
    ("LDO",  "ethereum", "0x5a98fcbea516cf06857215779fd812ca3bef1b32"),
    ("CRV",  "ethereum", "0xd533a949740bb3306d119cc777fa900ba034cd52"),
    ("PEPE", "ethereum", "0x6982508145454ce325ddbe47a25d4ec3d2311933"),
]

FEE_PCT = 0.20
SL_PCT = 15.0   # SL +15% (2026-12-31 기존 +20%에서 전환 · 6개월 1x 검증 칼마 1.68)
MIN_INFLOW_USD = 100_000.0
MIN_RATIO = 2.0
HOLD_DAYS = 3
HOLD_H = 72     # 검증 표준 보유 시간: 진입 d 00:00 UTC ~ d+72h (1H봉 72개)
# WATCH(진입 대기) = 확정 직전 관찰 구간
WATCH_INFLOW_USD = 50_000.0
WATCH_RATIO = 1.5
MIN_SCAN_CREDITS = 260
# 가설 A (2027-01-02 메인 기준): ex >= $300k AND ex_ratio > 2.0 AND 직전 24h 수익률 > -5.0%
HYP_A_INFLOW_USD = 300_000.0
HYP_A_R24_MIN_PCT = -5.0
REPEAT_OPEN_WINDOW_H = 72      # 같은 종목 open 보유가 이 시간 안에 있으면 is_repeat_open=True
TIER_RULE = "HYP_A_v1"
LOGGER_VERSION = "shadow_logger_v1.2_2027-01-02_frozen"
ENTRY_PRICE_RULE = "entry_price = entry_price_scan (OKX SWAP ticker last at scan completion; 00:00 UTC open NOT used)"
EXEC_GUARD_UTC_MINUTES = 5     # 00:05 UTC 이전 실행 거부 (UTC 일봉 00:00 미마감) · --allow-early 로 우회
SCAN_FAIL_RATIO = 0.5          # Nansen 호출 실패율이 50% 초과면 scan_status="FAILED"
TIER_DATA_MISSING = "DATA_MISSING"   # 직전 UTC 일봉(확정) 24h 수익률 미확보 → 추정하지 않고 별도 tier

def get_json(url, timeout=12):
    req = urllib.request.Request(url, headers={"User-Agent": "onchain-short-shadow/1.0"})
    return json.loads(urllib.request.urlopen(req, timeout=timeout).read().decode())

def nansen_req(method, path, body=None):
    key = os.environ.get("NANSEN_API_KEY", "")
    if not key:
        return 0, None
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        f"https://api.nansen.ai{path}", data=data,
        headers={"apikey": key, "Content-Type": "application/json", "User-Agent": "onchain-short-shadow/1.0"},
        method=method,
    )
    for _ in range(2):
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.status, json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            if e.code == 429:
                time.sleep(1.5)
                continue
            return e.code, None
        except Exception:
            time.sleep(0.5)
    return 0, None

def load_log():
    if not os.path.exists(LOG_PATH):
        return []
    out = []
    with open(LOG_PATH, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out

def dedupe_rows_by_key(rows):
    """같은 (date, sym) 행이 두 번 들어오면 첫 행만 남긴다(같은 날 재실행 중복 append 방지).
    반환: (kept_rows, dropped_keys)."""
    seen = set()
    kept = []
    dropped = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        key = (r.get("date"), r.get("sym"))
        if key in seen:
            dropped.append(key)
            continue
        seen.add(key)
        kept.append(r)
    return kept, dropped

def save_log(rows):
    kept, _dropped = dedupe_rows_by_key(rows)
    text = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in kept)
    atomic_write_text(LOG_PATH, text)
    return _dropped

def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default

# ---------- 원자적 쓰기 + 파일 락 (동시 실행/중단으로 인한 손실·손상 방지) ----------

def _shadow_lock_path():
    d = os.path.dirname(os.path.abspath(LOG_PATH)) or "."
    return os.path.join(d, ".shadow_logger.lock")

@contextmanager
def shadow_file_lock():
    """shadow_log/snapshot/summary 읽기→수정→쓰기 전체를 배타 락(flock)으로 감싼다."""
    path = _shadow_lock_path()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o644)
    try:
        if fcntl is not None:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX)
            except Exception:
                pass
        yield
    finally:
        if fcntl is not None:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            except Exception:
                pass
        os.close(fd)

def atomic_write_text(path, text):
    """temp 파일에 쓰고 fsync → os.replace 원자적 교체. 중간에 죽어도 기존 파일은 온전하다."""
    directory = os.path.dirname(os.path.abspath(path)) or "."
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="." + os.path.basename(path) + ".", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        try:
            dfd = os.open(directory, os.O_RDONLY)
            try:
                os.fsync(dfd)
            finally:
                os.close(dfd)
        except Exception:
            pass
    except Exception:
        try:
            os.unlink(tmp)
        except Exception:
            pass
        raise

def atomic_write_json(path, obj):
    atomic_write_text(path, json.dumps(obj, ensure_ascii=False, indent=2))

def _now_utc():
    return datetime.now(timezone.utc)

def check_execution_time(now_utc, allow_early=False):
    """00:05 UTC 이전 실행 거부(일봉 00:00 UTC 미마감 · 스캔 시점 부정확). --allow-early 로만 우회.
    반환: (ok, message)."""
    if allow_early:
        return True, None
    if (now_utc.hour, now_utc.minute) < (0, EXEC_GUARD_UTC_MINUTES):
        return False, ("refusing pre-00:%02d UTC run at %s (UTC daily candle / prior-day 24h return not settled; "
                       "pass --allow-early to override)" % (EXEC_GUARD_UTC_MINUTES, now_utc.isoformat()))
    return True, None

def okx_inst_id(sym):
    return f"{sym}-{CURRENCY}-SWAP"

def get_okx_tickers(timeout=15):
    """OKX SWAP 벌크 티커 1회 호출 → {SYM: {inst_id, price_usd, open24h, change_24h_pct, ts}}."""
    try:
        j = get_json(OKX_TICKERS_URL, timeout=timeout)
        if str(j.get("code")) != "0":
            return {}
    except Exception:
        return {}
    out = {}
    for t in j.get("data") or []:
        iid = t.get("instId") or ""
        suffix = f"-{CURRENCY}-SWAP"
        if not iid.endswith(suffix):
            continue
        try:
            last = float(t.get("last") or 0)
            o24 = float(t.get("open24h") or 0)
        except Exception:
            continue
        if last <= 0:
            continue
        sym = iid[:-len(suffix)]
        out[sym] = {
            "inst_id": iid,
            "price_usd": last,
            "open24h": o24,
            "change_24h_pct": round((last / o24 - 1.0) * 100.0, 2) if o24 > 0 else None,
            "ts": t.get("ts"),
        }
    return out

def okx_daily_candles(inst, limit=60, timeout=15):
    """OKX 1Dutc 일봉 → {'YYYY-MM-DD': (open, close, high, low)} (USDT). 최근/당일 미완성 봉 포함."""
    j = get_json(OKX_CANDLES_URL.format(inst=inst, limit=limit), timeout=timeout)
    if str(j.get("code")) != "0":
        return {}
    out = {}
    for r in j.get("data") or []:
        d = datetime.fromtimestamp(int(r[0]) / 1000, tz=timezone.utc).strftime("%Y-%m-%d")
        # OKX 일봉: [ts, open, high, low, close, vol, ...]
        out[d] = (float(r[1]), float(r[4]), float(r[2]), float(r[3]))
    return out

def get_okx_candles(sym, limit=30):
    try:
        return okx_daily_candles(okx_inst_id(sym), limit=limit)
    except Exception:
        return {}

# 2027-01-02 동결: okx_daily_open(신호일 00:00 UTC 시가)은 진입가로 쓰지 않는다 — 제거.
# 신규 진입가는 스캔 완료 시점 OKX SWAP 실시간 ticker(entry_price_scan)로만 기록한다.

def fetch_okx_1h_window(inst, start_ms, hold_h=HOLD_H, timeout=15):
    """OKX 공개 history-candles 1H → [start_ms, start_ms + hold_h*3600e3] 구간 봉 목록(오름차순 [ts,o,hi,lo,c]).
    무료·키 불필요·0 Nansen 크레딧. bear3y_study.fetch_1h_bars 와 같은 페이지네이션(after=구간 끝, 최대 5페이지)."""
    end_ms = start_ms + hold_h * 3600 * 1000
    after = end_ms + 3600 * 1000
    bars = {}
    for _ in range(5):
        j = get_json(OKX_HISTORY_CANDLES_1H_URL.format(inst=inst, after=after), timeout=timeout)
        if str(j.get("code")) != "0":
            break
        dd = j.get("data") or []
        if not dd:
            break
        for r in dd:
            t = int(r[0])
            if start_ms <= t <= end_ms:
                bars[t] = [t, float(r[1]), float(r[2]), float(r[3]), float(r[4])]
        oldest = min(int(r[0]) for r in dd)
        if oldest <= start_ms:
            break
        after = oldest
    return [bars[t] for t in sorted(bars)]

def fetch_okx_5m_window(inst, start_ms, end_ms, timeout=15):
    """OKX 공개 history-candles 5m → [start_ms, end_ms) 구간 봉 목록(오름차순 [ts,o,hi,lo,c]).
    무료·키 불필요·0 Nansen 크레딧. after=end_ms (OKX: records earlier than the requested ts) 부터 과거로 최대 3페이지.
    v1.2: 스캔 직후~첫 1H 봉 경계 사이(최대 55분)의 SL 블라인드 스팟을 메우는 용도."""
    start_ms, end_ms = int(start_ms), int(end_ms)
    after = end_ms
    bars = {}
    for _ in range(3):
        try:
            j = get_json(OKX_HISTORY_CANDLES_5M_URL.format(inst=inst, after=after), timeout=timeout)
        except Exception:
            break
        if str(j.get("code")) != "0":
            break
        dd = j.get("data") or []
        if not dd:
            break
        for r in dd:
            t = int(r[0])
            if start_ms <= t < end_ms:
                bars[t] = [t, float(r[1]), float(r[2]), float(r[3]), float(r[4])]
        oldest = min(int(r[0]) for r in dd)
        if oldest <= start_ms:
            break
        after = oldest
    return [bars[t] for t in sorted(bars)]

def is_contiguous_5m(bars, start_ms, end_ms):
    """bars 가 [start_ms, end_ms) 를 정확히 300000ms 간격으로 빈틈없이 덮는지(갭 0 · 첫 봉 start_ms · 마지막 봉 end_ms-300000)."""
    start_ms, end_ms = int(start_ms), int(end_ms)
    if end_ms <= start_ms or (end_ms - start_ms) % BAR_5M_MS != 0:
        return False
    n = (end_ms - start_ms) // BAR_5M_MS
    if not bars or len(bars) < n:
        return False
    try:
        if int(bars[0][0]) != start_ms:
            return False
        for i in range(n - 1):
            if int(bars[i + 1][0]) - int(bars[i][0]) != BAR_5M_MS:
                return False
        if int(bars[n - 1][0]) != end_ms - BAR_5M_MS:
            return False
    except Exception:
        return False
    return True

def get_okx_5m_bars_ms(sym, start_ms, end_ms):
    """[start_ms, end_ms) OKX 5m 봉(정확히 연속인 봉만). 선물(SWAP) 우선 · 현물 폴백.
    하나라도 비거나 갭이면 그 inst 결과를 버리고 [] → 채점 보류(DATA_MISSING · 다음 실행 재시도)."""
    start_ms, end_ms = int(start_ms), int(end_ms)
    if end_ms <= start_ms or (end_ms - start_ms) % BAR_5M_MS != 0:
        return []
    n = (end_ms - start_ms) // BAR_5M_MS
    for inst in (okx_inst_id(sym), f"{sym}-{CURRENCY}"):
        try:
            bars = fetch_okx_5m_window(inst, start_ms, end_ms)
        except Exception:
            bars = []
        if is_contiguous_5m(bars, start_ms, end_ms):
            return bars[:n]
    return []

def fetch_okx_funding_events(inst, start_ms, end_ms, timeout=15):
    """OKX 공개 funding-rate-history 로 [start_ms, end_ms) 에 '정산된' 펀딩 이벤트를 가져온다(오름차순).
    무료 · 키 불필요 · 0 Nansen 크레딧. 실패(예외·code!=0)면 None, 성공 시 리스트(구간 내 이벤트가 없으면 []).
    after=구간 끝+1분 부터 과거로 최대 4페이지(limit 100). bear3y_study.fetch_funding_events 와 같은 방식."""
    after = end_ms + 60_000
    events = []
    for _ in range(4):
        try:
            j = get_json(OKX_FUNDING_URL.format(inst=inst, after=after), timeout=timeout)
        except Exception:
            return None
        if str(j.get("code")) != "0":
            return None
        dd = j.get("data") or []
        if not dd:
            break
        for x in dd:
            try:
                t = int(x["fundingTime"])
                r = float(x["fundingRate"])
            except Exception:
                continue
            if start_ms <= t < end_ms:
                events.append({"t": t, "rate": r})
        try:
            oldest = min(int(x["fundingTime"]) for x in dd)
        except Exception:
            break
        if oldest <= start_ms:
            break
        after = oldest
    events.sort(key=lambda e: e["t"])
    return events

def get_okx_funding_events(sym, start_ms, end_ms, timeout=15):
    """심볼의 OKX SWAP 펀딩 정산 이벤트(숏 포지션 기준). 실패 시 None."""
    return fetch_okx_funding_events(okx_inst_id(sym), start_ms, end_ms, timeout=timeout)

def is_contiguous_1h(bars, start_ms, n=HOLD_H):
    """bars[0..n-1] 타임스탬프가 start_ms + i*3600000 으로 정확히 연속인지(내부 결측 0)."""
    if not bars or len(bars) < n:
        return False
    try:
        if int(bars[0][0]) != int(start_ms):
            return False
        for i in range(n - 1):
            if int(bars[i + 1][0]) - int(bars[i][0]) != 3600000:
                return False
    except Exception:
        return False
    return True

def get_okx_1h_bars_ms(sym, start_ms, hold_h=HOLD_H):
    """start_ms(1H 경계) 부터 hold_h시간 OKX 1H 봉(정확히 연속인 hold_h개만). 선물(SWAP) 우선 · 현물 폴백.
    중간 1H 봉이 하나라도 비면(타임스탬프 간격 != 3600000ms) 그 inst 결과를 버리고 [] → 채점 보류(DATA_MISSING)."""
    start_ms = int(start_ms)
    for inst in (okx_inst_id(sym), f"{sym}-{CURRENCY}"):
        try:
            bars = fetch_okx_1h_window(inst, start_ms, hold_h=hold_h)
        except Exception:
            bars = []
        if is_contiguous_1h(bars, start_ms, hold_h):
            return bars[:hold_h]
    return []

def get_okx_1h_bars(sym, date_utc, hold_h=HOLD_H):
    """신호일 d 00:00 UTC부터 hold_h시간 OKX 1H 봉(정확히 연속인 hold_h개만). 레거시 행(date 기준 창) 전용."""
    d = _parse_date(date_utc or "")
    if d is None:
        return []
    return get_okx_1h_bars_ms(sym, int(d.timestamp() * 1000), hold_h=hold_h)


def _parse_iso_utc(ts):
    """ISO-8601 UTC 문자열 → aware UTC datetime. 'Z' 허용 · naive 는 UTC 로 간주 · 실패 시 None."""
    if not ts or not isinstance(ts, str):
        return None
    try:
        s = ts.strip()
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def _ceil_1h_ms(ts_ms):
    """ts_ms 이상인 첫 1H 봉 경계(UTC 정시, ms). 스캔 시각이 정시 정각이면 그 봉부터."""
    step = 3600 * 1000
    return ((int(ts_ms) + step - 1) // step) * step


def _ceil_5m_ms(ts_ms):
    """ts_ms 이상인 첫 5m 봉 경계(UTC 5분 정각, ms). v1.2 5m SL 선검사 시작점."""
    step = BAR_5M_MS
    return ((int(ts_ms) + step - 1) // step) * step

def score_open_row_72h(row, now_utc):
    """미결제 open 행을 검증 표준(bear3y_oos_validation · run_2022_stress)과 같은 규칙으로 채점한다.
      1x 격리 숏 · 정확히 72h · SL +15% · 왕복 수수료 0.20% · 실제 펀딩비.
      [2027-01-02 v1.1 시간축] 기준 시각은 진입 시점(scan_ts_utc)이다:
        - 신규 행(scan_ts_utc 보유): window_start_ms = scan_ts_utc 이상 첫 1H 봉 경계(_ceil_1h_ms).
          예) 00:10 UTC 스캔 → 01:00 UTC 봉부터 SL/청산 판정 → 진입 전(00:00~01:00) 봉의 고가가 SL 을 오발동시키지 않는다(진입 전 봉 0개).
          펀딩 수집 창 = [scan_ts_utc ms, exit_ts_ms). 만기 = now_utc >= window_start + 72h.
        - 레거시 행(scan_ts_utc 없음 · 2026-12-31~2027-01-02 기록): 기존처럼 date d 00:00 UTC 창 · 만기 d+72h 그대로 재현.
      [2027-01-02 v1.2 5m 선검사] 신규 행이 정시 경계가 아니면(scan_ts_utc < window_start_ms) 스캔 직후~첫 1H 봉 경계
        [ceil_5m(scan_ts_utc), window_start_ms) 구간을 OKX 공개 5m 봉(정확히 300000ms 연속 · 갭 0)으로 72개 1H 봉보다 먼저 SL 검사한다.
        - 5m 봉 high >= entry*1.15 → 그 5m 봉에서 max(open, SL) 체결 · exit_reason="SL" · exit_source="okx_5m_then_1h" · exit_h=0 ·
          score_exit_ts_utc = 그 5m 봉 시각 · 펀딩은 [scan_ts_utc, exit_ts_ms).
        - 5m 봉 결측/갭 → score_status="DATA_MISSING" (조용히 건너뛰지 않고 다음 실행 재시도).
        - scan_ts_utc 정시 정각(또는 ceil_5m(scan_ts_utc) == window_start_ms)이면 5m 조회 없음.
        - 레거시 행(scan_ts_utc 없음)은 5m 조회 없음 · 기존 00:00 UTC 창 그대로.
      1H 경로: 72개 1H 봉(인덱스 0..71) high >= entry*1.15 → 그 봉에서 max(open, SL) 체결(갭 보수), 아니면 bars[71] 종가.
      1H 72봉이 정확히 연속(is_contiguous_1h)이 아니면 일봉 폴백 없이 score_status="DATA_MISSING" 만 반환하고
      status="open" 을 유지해 다음 실행에서 재시도한다(일봉 고가 폴백은 진입 전·만기 후 가격이 섞일 수 있어 제거).
      펀딩: OKX 공개 funding-rate-history 실제 정산 이력 [진입 시각, 청산) · 숏 기준 양수=수취·음수=지불.
            funding_source="okx_public" 이면 pnl_pct = net_with_funding_pct (수수료+펀딩),
            이력을 못 구하면 funding_source="unavailable" · funding_pct=None · net_with_funding_pct=None · pnl_pct=net_ex_funding_pct.
      감사 필드: score_window_basis("scan_ts_first_full_1h" | "legacy_day_00utc") · score_window_start_utc ·
                score_window_end_utc(= window_start + 72h, 계획된 72h 창 끝) · score_funding_start_utc · score_exit_ts_utc(실제 청산 시각) ·
                score_prehour_5m_bars(검사한 5m 봉 수 · 0=5m 미사용).
    반환: 채점 완료 시 status="closed" · exit_date/exit_price/hit_sl/exit_h/exit_reason/exit_source/score_status="SCORED" + 펀딩·수익률 필드,
          1H 결측/갭이면 {"score_status":"DATA_MISSING", ...}(status 키 없음 → open 유지),
          아직 72h 미경과·타 통화 레거시 행이면 None."""
    entry_dt = _parse_date(row.get("date") or "")
    if entry_dt is None:
        return None
    if (row.get("price_currency") or CURRENCY) != CURRENCY:
        return None   # 통화 단위가 다른(레거시 KRW) 기록은 USDT 캔들로 채점하지 않는다
    try:
        p0 = float(row.get("entry_price") or 0.0)
    except Exception:
        return None
    if p0 <= 0:
        return None

    # ---- 시간축 결정: 신규(scan_ts_utc) vs 레거시(date 00:00 UTC) ----
    scan_dt = _parse_iso_utc(row.get("scan_ts_utc"))
    if scan_dt is not None:
        scan_ms = int(scan_dt.timestamp() * 1000)
        window_start_ms = _ceil_1h_ms(scan_ms)      # scan_ts_utc 이상 첫 정시 봉 경계
        funding_start_ms = scan_ms                  # 펀딩은 정확히 스캔 시각부터
        window_basis = "scan_ts_first_full_1h"
        use_scan_window = True
    else:
        scan_ms = None
        window_start_ms = int(entry_dt.timestamp() * 1000)   # 레거시: date 00:00 UTC 그대로
        funding_start_ms = window_start_ms
        window_basis = "legacy_day_00utc"
        use_scan_window = False
    window_start_dt = datetime.fromtimestamp(window_start_ms / 1000, tz=timezone.utc)
    window_end_ms = window_start_ms + HOLD_H * 3600 * 1000
    window_end_dt = datetime.fromtimestamp(window_end_ms / 1000, tz=timezone.utc)
    if now_utc < window_end_dt:
        return None   # 아직 72h 창 미경과 (만기 = window_start + 72h)

    sl_px = p0 * (1.0 + SL_PCT / 100.0)
    hit_sl = False
    exit_h = HOLD_H
    exit_source = "okx_1h"
    exit_px = None
    exit_ts_ms = None
    exit_date = window_end_dt.strftime("%Y-%m-%d")
    prehour_5m_bars = 0

    # ---- v1.2: 5분봉 SL 선검사 (스캔 직후 ~ 첫 1H 봉 경계 블라인드 스팟 제거) ----
    if use_scan_window and scan_ms < window_start_ms:
        start_5m_ms = _ceil_5m_ms(scan_ms)
        if start_5m_ms < window_start_ms:
            pre_5m = get_okx_5m_bars_ms(row.get("sym"), start_5m_ms, window_start_ms)
            if not pre_5m:
                # 5m 결측/갭 → 갭을 조용히 건너뛰지 않는다 · DATA_MISSING 표시만 남기고 status="open" 유지(다음 실행 재시도)
                return {
                    "score_status": "DATA_MISSING",
                    "score_checked_at": now_utc.isoformat(),
                    "score_note": "OKX 5m pre-hour window missing or gapped; retry next run (SL blind spot not skipped)",
                    "score_window_basis": window_basis,
                    "score_window_start_utc": window_start_dt.isoformat(),
                    "score_window_end_utc": window_end_dt.isoformat(),
                    "score_funding_start_utc": datetime.fromtimestamp(funding_start_ms / 1000, tz=timezone.utc).isoformat(),
                }
            prehour_5m_bars = len(pre_5m)
            for b in pre_5m:
                if b[2] >= sl_px:
                    hit_sl = True
                    exit_h = 0
                    exit_px = max(b[1], sl_px)   # 보수적: 봉 시가가 이미 SL 위면 시가 체결(갭)
                    exit_ts_ms = int(b[0])
                    exit_date = datetime.fromtimestamp(exit_ts_ms / 1000, tz=timezone.utc).strftime("%Y-%m-%d")
                    exit_source = "okx_5m_then_1h"
                    break

    if not hit_sl:
        if use_scan_window:
            bars = get_okx_1h_bars_ms(row.get("sym"), window_start_ms)
        else:
            bars = get_okx_1h_bars(row.get("sym"), row.get("date"))
        if not is_contiguous_1h(bars, window_start_ms, HOLD_H):
            # 1H 결측/갭 → 일봉 폴백 금지 · DATA_MISSING 표시만 남기고 status="open" 유지(다음 실행 재시도)
            return {
                "score_status": "DATA_MISSING",
                "score_checked_at": now_utc.isoformat(),
                "score_note": "OKX 1H 72-bar window missing or gapped; retry next run (daily fallback removed)",
                "score_window_basis": window_basis,
                "score_window_start_utc": window_start_dt.isoformat(),
                "score_window_end_utc": window_end_dt.isoformat(),
                "score_funding_start_utc": datetime.fromtimestamp(funding_start_ms / 1000, tz=timezone.utc).isoformat(),
            }
        exit_px = bars[HOLD_H - 1][4]   # 72h 종가(bars[71].close)
        exit_date = window_end_dt.strftime("%Y-%m-%d")
        for h in range(HOLD_H):
            o, hi = bars[h][1], bars[h][2]
            if hi >= sl_px:
                hit_sl = True
                exit_h = h
                exit_px = max(o, sl_px)   # 보수적: 봉 시가가 이미 SL 위면 시가 체결(갭)
                exit_date = datetime.fromtimestamp(bars[h][0] / 1000, tz=timezone.utc).strftime("%Y-%m-%d")
                break
        exit_ts_ms = window_start_ms + exit_h * 3600 * 1000

    net_ex = (1.0 - exit_px / p0) * 100.0 - FEE_PCT

    # ---- 실제 정산 펀딩비 (숏: 양수 rate = 롱→숏 지급 → 수취) ----
    ev = get_okx_funding_events(row.get("sym"), funding_start_ms, exit_ts_ms)
    if ev is None or (len(ev) == 0 and exit_ts_ms > funding_start_ms):
        # 펀딩 이력 미확보 → 추정하지 않는다(가짜 fallback 금지)
        funding_pct = None
        funding_source = "unavailable"
        funding_events = 0
    else:
        funding_pct = round(sum(float(e["rate"]) for e in ev) * 100.0, 4)
        funding_source = "okx_public"
        funding_events = len(ev)
    net_with = round(net_ex + funding_pct, 2) if funding_pct is not None else None
    pnl_pct = net_with if net_with is not None else round(net_ex, 2)

    return {
        "status": "closed",
        "score_status": "SCORED",
        "exit_date": exit_date,
        "exit_price": round(exit_px, 8),
        "hit_sl": bool(hit_sl),
        "exit_h": exit_h,
        "exit_reason": "SL" if hit_sl else "EXPIRY",
        "exit_source": exit_source,
        "fee_pct": FEE_PCT,
        "net_ex_funding_pct": round(net_ex, 2),
        "funding_pct": funding_pct,
        "funding_source": funding_source,
        "funding_events": funding_events,
        "net_with_funding_pct": net_with,
        "pnl_pct": pnl_pct,
        "score_window_basis": window_basis,
        "score_window_start_utc": window_start_dt.isoformat(),
        "score_window_end_utc": window_end_dt.isoformat(),
        "score_funding_start_utc": datetime.fromtimestamp(funding_start_ms / 1000, tz=timezone.utc).isoformat(),
        "score_exit_ts_utc": datetime.fromtimestamp(exit_ts_ms / 1000, tz=timezone.utc).isoformat(),
        "score_prehour_5m_bars": prehour_5m_bars,
    }

def build_scan_fields(entry_price, scan_price_usd, scan_at_utc):
    """스캔 시점 실측가·시각 동결(규칙 동결 · 전진 검증 무결성용).
    scan_ts_utc      : 스캔 완료 직후 기록 시각 (ISO-8601 UTC)
    entry_price_scan : 스캔 완료 시점 OKX SWAP 실시간 last (신규 행 entry_price 와 동일값)
    scan_at_utc / scan_price_usd / entry_gap_pct : 옛 필드명(하위호환) · 신규 행은 entry_price==scan_price_usd 라 gap 0.0
    """
    gap = None
    if scan_price_usd is not None and entry_price:
        gap = round((float(scan_price_usd) / float(entry_price) - 1.0) * 100.0, 3)
    sp = round(float(scan_price_usd), 8) if scan_price_usd is not None else None
    return {
        "scan_ts_utc": scan_at_utc,
        "scan_at_utc": scan_at_utc,
        "entry_price_scan": sp,
        "scan_price_usd": sp,
        "entry_gap_pct": gap,
    }

def regime_from_daily(candles, now_utc=None):
    """확정 전일 UTC 종가 vs 전일까지의 MA50 — 당일 진행 중 봉은 절대 쓰지 않는다.
    candles: okx_daily_candles() 결과 {'YYYY-MM-DD': (open, close, high, low)} (당일 진행 중 봉 포함 가능).
    today(UTC) 이상 날짜의 봉을 제외하고, 남은 마지막 확정일 d-1 의 close < MA50(d-50..d-1) 이면 BEAR.
    반환: (confirmed_date, confirmed_close, ma50, is_bear)."""
    today = (now_utc or _now_utc()).strftime("%Y-%m-%d")
    rows = sorted((d, c) for d, c in (candles or {}).items() if d < today)
    if len(rows) < 50:
        raise RuntimeError("OKX BTC confirmed daily candles < 50 (before %s)" % today)
    closes = [c[1] for _, c in rows]
    last_date, last_close = rows[-1][0], closes[-1]
    ma50 = statistics.mean(closes[-50:])
    return last_date, last_close, ma50, (last_close < ma50)

def get_btc_regime():
    """OKX BTC-USDT 1Dutc 일봉 — 전일 확정 종가 vs 전일까지의 50일선(당일 진행 중 봉 제외 · lookahead 0)."""
    candles = okx_daily_candles(OKX_BTC_INST, limit=60)
    return regime_from_daily(candles, _now_utc())

# ---------- 52종 시그널 보드용 분류 로직 (0 크레딧, 순수 계산) ----------

def baseline_hit(ex_inflow_usd, ex_ratio):
    """동결 원규칙(레거시 기준선): ex > +$100k AND ex_ratio > 2.0x. 기록·비교용으로 계속 유지."""
    ex = float(ex_inflow_usd or 0.0)
    r = float(ex_ratio or 0.0)
    return ex > MIN_INFLOW_USD and r > MIN_RATIO

def watch_candidate(ex_inflow_usd, ex_ratio):
    """WATCH(관찰 구간): 레거시 기준선 직전. 기준선을 이미 충족하면 해당 없음."""
    ex = float(ex_inflow_usd or 0.0)
    r = float(ex_ratio or 0.0)
    if baseline_hit(ex, r):
        return False
    return (ex > WATCH_INFLOW_USD and r > WATCH_RATIO) or ex > MIN_INFLOW_USD or r > MIN_RATIO

def hyp_a_pass(ex_inflow_usd, ex_ratio, r24_prior_pct):
    """가설 A: ex >= $300k AND ex_ratio > 2.0 AND r24_prior_pct > -5.0%.
    r24_prior_pct 가 None 이면 (다른 조건은 충족하는데 24h 값이 없는 경우) None — 추정해서 채우지 않는다.
    그 외에는 bool."""
    ex = float(ex_inflow_usd or 0.0)
    r = float(ex_ratio or 0.0)
    if ex < HYP_A_INFLOW_USD or r <= MIN_RATIO:
        return False
    if r24_prior_pct is None:
        return None
    return float(r24_prior_pct) > HYP_A_R24_MIN_PCT

def classify_tier(ex_inflow_usd, ex_ratio, r24_prior_pct=None):
    """HYP_A(가설 A 통과) > LEGACY_ONLY(레거시 기준선만) > WATCH(관찰) > NONE(관망)."""
    if hyp_a_pass(ex_inflow_usd, ex_ratio, r24_prior_pct) is True:
        return "HYP_A"
    if baseline_hit(ex_inflow_usd, ex_ratio):
        return "LEGACY_ONLY"
    if watch_candidate(ex_inflow_usd, ex_ratio):
        return "WATCH"
    return "NONE"

def proximity_score(ex_inflow_usd, ex_ratio):
    """유입($100k 기준) 50점 + 배수(2.0x 기준) 50점, 0~100 캡."""
    ex = max(0.0, float(ex_inflow_usd or 0.0))
    r = max(0.0, float(ex_ratio or 0.0))
    score = min(1.0, ex / MIN_INFLOW_USD) * 50.0 + min(1.0, r / MIN_RATIO) * 50.0
    return round(min(100.0, score), 1)

def _fmt_short_usd(v):
    v = float(v or 0.0)
    if v >= 1000:
        return f"+${round(v / 1000):.0f}k"
    return f"+${max(0, round(v)):.0f}"

def missing_hint(ex_inflow_usd, ex_ratio):
    """WATCH 종목이 가설 A(유입 ≥$300k & 2.0배↑, 24h -5% 이내)까지 얼마나 부족한지 한 줄 힌트."""
    ex = float(ex_inflow_usd or 0.0)
    r = float(ex_ratio or 0.0)
    d_in = max(0.0, HYP_A_INFLOW_USD - ex)
    d_r = max(0.0, MIN_RATIO - r)
    if d_in > 0 and d_r > 0:
        if d_in <= 25_000 and d_r <= 0.25:
            return "둘 다 턱밑"
        return f"유입 {_fmt_short_usd(d_in)} · 배수 {d_r:.1f}x 부족"
    if d_in > 0:
        return f"유입 {_fmt_short_usd(d_in)} 부족"
    if d_r > 0:
        return f"배수 {d_r:.1f}x 부족"
    return ""

def okx_prev_day_return(sym, date_utc):
    """직전 UTC 일봉(d-1 00:00 → d 00:00) open→close 수익률(%).
    백테스트(bear3y_study)의 r24_prior_pct 와 같은 정의. 09:10 KST 스캔 시점엔 d-1 일봉이 이미 마감(09:00 KST)
    돼 있어 확정값이다. OKX 공개 일봉 · 무료 · 0 Nansen 크레딧."""
    try:
        p1 = (datetime.strptime(date_utc, "%Y-%m-%d") - timedelta(days=1)).strftime("%Y-%m-%d")
        day = get_okx_candles(sym, limit=5).get(p1)
        if day and day[0] and day[0] > 0:
            return round((day[1] / day[0] - 1.0) * 100.0, 3)
    except Exception:
        pass
    return None

def _parse_date(date_utc):
    try:
        return datetime.strptime(date_utc, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except Exception:
        return None

def counted_in_portfolio(row):
    """이 행이 실제 모의 포트폴리오(활성 포지션·성과 요약)에 포함되는지.
    counted_in_portfolio=False 또는 is_repeat_open=True(중복 진입)인 행은 제외한다.
    counted_in_portfolio 필드가 없는 레거시 행은 is_repeat_open 이 False 일 때만 포함(True)한다."""
    if not isinstance(row, dict):
        return False
    if row.get("counted_in_portfolio") is False:
        return False
    if row.get("is_repeat_open") is True:
        return False
    if row.get("counted_in_portfolio") is None:
        return not bool(row.get("is_repeat_open"))
    return True

def is_repeat_open(rows, sym, date_utc, window_h=REPEAT_OPEN_WINDOW_H):
    """같은 종목에 72h 안 더 이른 날짜의 status == "open" '실제 포트폴리오' 기록이 이미 있으면 True.
    중복 진입 행(is_repeat_open=True / counted_in_portfolio=False)은 포지션이 아니므로 판정에서 건너뜀."""
    d = _parse_date(date_utc)
    if d is None:
        return False
    for r in rows:
        if not isinstance(r, dict) or r.get("sym") != sym or r.get("status") != "open":
            continue
        if r.get("is_repeat_open") is True or r.get("counted_in_portfolio") is False:
            continue
        rd = _parse_date(r.get("date") or "")
        if rd is None or rd >= d:
            continue
        delta = (d - rd).total_seconds()
        if 0 < delta <= window_h * 3600:
            return True
    return False

def tag_log_row(row, r24_prior_pct=None, r24_source=None, rows=None):
    """로그 행에 가설 A 태그(r24_prior_pct / hyp_a_pass / tier)와 is_repeat_open · counted_in_portfolio 를 부착한다.
    기존 필드값(진입가·수익률·원본 유동값 등)은 건드리지 않고 파생 태그만 갱신한다.
    r24 값이 없으면 추정하지 않고 None 그대로 둔다 — 기준선을 통과한 행은 tier=DATA_MISSING."""
    if r24_prior_pct is not None:
        r24 = r24_prior_pct
        src = r24_source
    else:
        r24 = row.get("r24_prior_pct")
        src = row.get("r24_source")
    row["r24_prior_pct"] = round(float(r24), 3) if r24 is not None else None
    row["r24_source"] = src if row["r24_prior_pct"] is not None else None
    row["hyp_a_pass"] = hyp_a_pass(row.get("ex_inflow_usd"), row.get("ex_ratio"), row["r24_prior_pct"])
    if row["r24_prior_pct"] is None and baseline_hit(row.get("ex_inflow_usd"), row.get("ex_ratio")):
        row["tier"] = TIER_DATA_MISSING   # 확정 r24 미확보 → 추정하지 않고 DATA_MISSING
    else:
        row["tier"] = classify_tier(row.get("ex_inflow_usd"), row.get("ex_ratio"), row["r24_prior_pct"])
    if "is_repeat_open" not in row:
        row["is_repeat_open"] = is_repeat_open(rows or [], row.get("sym"), row.get("date"))
    if "counted_in_portfolio" not in row:
        row["counted_in_portfolio"] = not bool(row.get("is_repeat_open"))
    return row

def tag_log_rows(rows, snapshot=None):
    """기존 로그 전체에 파생 태그를 소급 부착(이미 r24 가 있으면 유지).
    2027-01-02 최종 동결: 스냅샷 change_24h_pct 롤링 프록시 폴백을 완전히 제거 — r24_prior_pct 가 없으면
    추정하지 않는다(기준선 통과 행은 DATA_MISSING 유지). snapshot 인자는 호환용으로만 받고 사용하지 않는다."""
    for r in rows:
        tag_log_row(r, rows=rows)
    return rows

def make_token(sym, chain, group, price_usd=None, change_24h_pct=None, ex_inflow_usd=None, ex_avg_usd=None,
               ex_ratio=None, r24_prior_pct=None, entry_price=None, sl_price=None, exit_due=None,
               failed=False, is_repeat_open=False, tier_override=None,
               raw_ex_usd=None, raw_ex_ratio=None, raw_netflow_frozen_at=None, entry_price_scan=None):
    has_data = ex_inflow_usd is not None
    hyp = hyp_a_pass(ex_inflow_usd, ex_ratio, r24_prior_pct) if has_data else False
    tier = (tier_override if tier_override else (classify_tier(ex_inflow_usd, ex_ratio, r24_prior_pct) if has_data else "NONE"))
    tok = {
        "sym": sym,
        "group": group,
        "chain": chain,
        "inst_id": okx_inst_id(sym),
        "price_usd": round(float(price_usd), 8) if price_usd else None,
        "change_24h_pct": round(float(change_24h_pct), 2) if change_24h_pct is not None else None,
        "r24_prior_pct": round(float(r24_prior_pct), 3) if r24_prior_pct is not None else None,
        "ex_inflow_usd": round(float(ex_inflow_usd), 0) if has_data else None,
        "ex_avg_usd": round(float(ex_avg_usd), 0) if ex_avg_usd is not None else None,
        "ex_ratio": round(float(ex_ratio), 2) if ex_ratio is not None else None,
        "hyp_a_pass": hyp,
        "tier": tier,
        "is_repeat_open": bool(is_repeat_open),
        "counted_in_portfolio": not bool(is_repeat_open),
        "score": proximity_score(ex_inflow_usd, ex_ratio) if has_data else 0.0,
        "missing_hint": None,
    }
    if raw_ex_usd is not None:
        tok["raw_ex_usd"] = round(float(raw_ex_usd), 4)
        tok["raw_ex_ratio"] = round(float(raw_ex_ratio), 4) if raw_ex_ratio is not None else None
        tok["raw_netflow_frozen_at"] = raw_netflow_frozen_at
    if tier in ("HYP_A", "LEGACY_ONLY", TIER_DATA_MISSING):   # 기준선(ex > $100k & 2.0x↑) 통과 = 기록 대상
        px = entry_price if entry_price is not None else price_usd
        if px:
            tok["entry_price"] = round(float(px), 8)
            tok["price_currency"] = CURRENCY
        if entry_price_scan is not None:
            tok["entry_price_scan"] = round(float(entry_price_scan), 8)
        if sl_price is None and px:
            sl_price = float(px) * (1.0 + SL_PCT / 100.0)
        tok["sl_price"] = round(float(sl_price), 8) if sl_price else None
        tok["exit_due"] = exit_due
    if tier == "WATCH":
        tok["missing_hint"] = missing_hint(ex_inflow_usd, ex_ratio)
    if failed:
        tok["failed"] = True
        tok["pending_first_scan"] = False
    return tok

def load_universe():
    with open(UNIVERSE_PATH, encoding="utf-8") as f:
        swap_only = json.load(f)
    return [(s, c, a, "swap_only") for s, c, a in swap_only] + [(s, c, a, "eth_major") for s, c, a in ETH_MAJORS]

def seeded_tokens():
    """첫 스캔 전 초기 스냅샷: 52종 전부 NONE + 스캔 대기."""
    return [{
        "sym": s, "group": g, "chain": c, "inst_id": okx_inst_id(s),
        "price_usd": None, "change_24h_pct": None, "r24_prior_pct": None,
        "ex_inflow_usd": None, "ex_avg_usd": None, "ex_ratio": None,
        "hyp_a_pass": False, "tier": "NONE", "is_repeat_open": False, "counted_in_portfolio": True,
        "score": 0.0, "missing_hint": None, "pending_first_scan": True,
    } for s, c, a, g in load_universe()]

def counts_of(tokens):
    """스냅샷 tier 카운트. counted_in_portfolio=False/is_repeat_open=True 토큰은 HYP_A·LEGACY_ONLY 활성 카운트에서
    제외하고 별도 repeat_open_* 키로 분리한다(원본 토큰에는 is_repeat_open·counted_in_portfolio 로 보존)."""
    hyp_a = sum(1 for t in tokens if t.get("tier") == "HYP_A" and counted_in_portfolio(t))
    legacy = sum(1 for t in tokens if t.get("tier") == "LEGACY_ONLY" and counted_in_portfolio(t))
    hyp_a_rep = sum(1 for t in tokens if t.get("tier") == "HYP_A" and not counted_in_portfolio(t))
    legacy_rep = sum(1 for t in tokens if t.get("tier") == "LEGACY_ONLY" and not counted_in_portfolio(t))
    return {
        "hyp_a": hyp_a,
        "legacy_only": legacy,
        "watch": sum(1 for t in tokens if t.get("tier") == "WATCH"),
        "data_missing": sum(1 for t in tokens if t.get("tier") == TIER_DATA_MISSING),
        "none": sum(1 for t in tokens if t.get("tier") not in ("HYP_A", "LEGACY_ONLY", "WATCH", TIER_DATA_MISSING)),
        "repeat_open_hyp_a": hyp_a_rep,
        "repeat_open_legacy_only": legacy_rep,
        "hyp_a_incl_repeat": hyp_a + hyp_a_rep,
    }

def read_snapshot():
    snap = load_json(SNAPSHOT_PATH, None)
    return snap if isinstance(snap, dict) else {}

def seed_snapshot_if_missing():
    """shadow_snapshot.json 이 없을 때만 우주(52종)에서 초기 스냅샷을 심는다. Nansen 호출 0."""
    if os.path.exists(SNAPSHOT_PATH):
        return False
    tokens = seeded_tokens()
    snap = {
        "updated_at": None,
        "currency": CURRENCY,
        "price_source": "OKX",
        "sl_pct": SL_PCT,
        "btc_inst": OKX_BTC_INST,
        "btc_date": None,
        "btc_close_usd": None,
        "btc_ma50_usd": None,
        "regime": None,
        "credits_remaining": None,
        "scanned_today": 0,
        "pending_first_scan": True,
        "counts": counts_of(tokens),
        "tokens": tokens,
    }
    atomic_write_json(SNAPSHOT_PATH, snap)
    return True

def build_summary(base, tokens, log_rows, new_hits, scored_now, score_missing_now=None):
    """shadow_summary.json 본문 생성(스캔 런과 --reclassify 가 공유).
    base: updated_at/btc_*/credits_remaining/scanned_today/scan_status 등 스캔 메타.
    활성 포트폴리오(open_count·open_rows·hyp_a_open_count·closed 통계 등)는 counted_in_portfolio 행만 센다 —
    is_repeat_open=True(중복 진입) 행은 로그·new_hits 원본에는 남기되 여기서는 제외한다.
    score_missing_now: 1H 결측/갭으로 score_status=DATA_MISSING 을 받고 open 유지 중인(재시도 대기) 행 목록."""
    score_missing_now = score_missing_now or []
    open_all = [r for r in log_rows if r.get("status") == "open"]
    closed_all = [r for r in log_rows if r.get("status") == "closed"]
    open_pos = [r for r in open_all if counted_in_portfolio(r)]
    closed = [r for r in closed_all if counted_in_portfolio(r)]
    new_hits_counted = [h for h in new_hits if counted_in_portfolio(h)]
    wr = (sum(1 for r in closed if float(r.get("pnl_pct") or 0.0) > 0) / len(closed) * 100.0) if closed else 0.0
    avg_pnl = statistics.mean(float(r.get("pnl_pct") or 0.0) for r in closed) if closed else 0.0

    watch_tokens = [t for t in tokens if t.get("tier") == "WATCH"]
    watch_tokens.sort(key=lambda t: (-float(t.get("score") or 0.0), -float(t.get("ex_inflow_usd") or 0.0), t.get("sym") or ""))

    def open_key(r):
        return (0 if r.get("tier") == "HYP_A" else 1, -(float(r.get("ex_ratio") or 0.0)), r.get("sym") or "")

    return {
        "updated_at": base.get("updated_at"),
        "currency": base.get("currency"),
        "price_source": base.get("price_source"),
        "sl_pct": base.get("sl_pct"),
        "btc_inst": base.get("btc_inst"),
        "btc_date": base.get("btc_date"),
        "btc_close_usd": base.get("btc_close_usd"),
        "btc_ma50_usd": base.get("btc_ma50_usd"),
        "btc_gap_pct": base.get("btc_gap_pct"),
        "regime": base.get("regime"),
        "credits_remaining": base.get("credits_remaining"),
        "scanned_today": base.get("scanned_today"),
        "scan_status": base.get("scan_status"),
        "scan_warnings": base.get("scan_warnings") or [],
        "scan_failed_count": base.get("scan_failed_count"),
        "scan_ok_count": base.get("scan_ok_count"),
        "scan_existing_count": base.get("scan_existing_count"),
        "same_day_rerun": base.get("same_day_rerun"),
        "logger_version": LOGGER_VERSION,
        "entry_price_rule": ENTRY_PRICE_RULE,
        "tier_rule": TIER_RULE,
        "hyp_a_rule": "ex >= 300000 and ex_ratio > 2.0 and r24_prior_pct > -5.0",
        "new_hits_today": len(new_hits),
        "new_hits_today_counted": len(new_hits_counted),
        "hyp_a_hits_today": sum(1 for h in new_hits_counted if h.get("hyp_a_pass") is True),
        "legacy_only_hits_today": sum(1 for h in new_hits_counted if h.get("tier") == "LEGACY_ONLY"),
        "data_missing_hits_today": sum(1 for h in new_hits_counted if h.get("tier") == TIER_DATA_MISSING),
        "repeat_open_today": sum(1 for h in new_hits if h.get("is_repeat_open")),
        "scored_today": len(scored_now),
        "score_data_missing_today": len(score_missing_now),
        "score_data_missing_rows": [
            {"date": r.get("date"), "sym": r.get("sym"), "score_checked_at": r.get("score_checked_at")}
            for r in score_missing_now
        ],
        "open_count": len(open_pos),
        "open_count_incl_repeat": len(open_all),
        "repeat_open_open_count": len(open_all) - len(open_pos),
        "closed_count": len(closed),
        "repeat_open_closed_count": len(closed_all) - len(closed),
        "hyp_a_open_count": sum(1 for r in open_pos if r.get("tier") == "HYP_A"),
        "legacy_only_open_count": sum(1 for r in open_pos if r.get("tier") == "LEGACY_ONLY"),
        "data_missing_open_count": sum(1 for r in open_pos if r.get("tier") == TIER_DATA_MISSING),
        "win_rate_pct": round(wr, 1),
        "avg_pnl_pct": round(avg_pnl, 2),
        "counts": counts_of(tokens),
        "watch_count": len(watch_tokens),
        "top_watch": watch_tokens[:5],
        "new_hits": new_hits,
        "new_hits_counted": new_hits_counted,
        "scored_now": scored_now,
        "open_rows": sorted(open_pos, key=open_key),
        "closed_rows": sorted(closed, key=lambda r: (r.get("exit_date") or r.get("date") or ""), reverse=True),
    }

def reclassify_local():
    """로컬 파일(shadow_log.jsonl · shadow_snapshot.json · shadow_summary.json)만으로
    가설 A 태그(r24_prior_pct / hyp_a_pass / tier / is_repeat_open)를 소급 부착하고 스냅샷·요약을
    재생성한다. 외부 호출 없음 (OKX·Nansen 모두 호출 안 함 · Nansen 크레딧 0).
    기존 스캔 시각(updated_at)과 기록값은 그대로 보존한다.
    2027-01-02 동결: 스냅샷 change_24h_pct 롤링 프록시 폴백 삭제 — r24_prior_pct 가 없는 토큰/행은 추정하지 않고
    기준선 통과 시 tier=DATA_MISSING 으로 둔다."""
    now_iso = datetime.now(timezone.utc).isoformat()
    log_rows = load_log()
    snap = read_snapshot()
    summ = load_json(SUMMARY_PATH, {}) or {}

    # 1. 로그 행 소급 태그 (기존 기록값 유지 · 파생 태그만 · 프록시 금지)
    snap_date = (snap.get("updated_at") or "")[:10]
    tag_log_rows(log_rows)

    # 2. 스냅샷 토큰 재분류 — 저장된 r24_prior_pct 만 사용(프록시 없음 · 미보유 시 DATA_MISSING)
    tokens = snap.get("tokens") or []
    for t in tokens:
        sym = t.get("sym")
        r24 = t.get("r24_prior_pct")
        has_data = t.get("ex_inflow_usd") is not None
        t["r24_prior_pct"] = round(float(r24), 3) if r24 is not None else None
        t["r24_source"] = t.get("r24_source") if t["r24_prior_pct"] is not None else None
        t["hyp_a_pass"] = hyp_a_pass(t.get("ex_inflow_usd"), t.get("ex_ratio"), t["r24_prior_pct"]) if has_data else False
        if not has_data:
            t["tier"] = "NONE"
        elif t["r24_prior_pct"] is None and baseline_hit(t.get("ex_inflow_usd"), t.get("ex_ratio")):
            t["tier"] = TIER_DATA_MISSING      # 확정 r24 미확보 → 추정하지 않고 DATA_MISSING
        else:
            t["tier"] = classify_tier(t.get("ex_inflow_usd"), t.get("ex_ratio"), t["r24_prior_pct"])
        if t["tier"] == "WATCH":
            t["missing_hint"] = missing_hint(t.get("ex_inflow_usd"), t.get("ex_ratio"))
        else:
            t["missing_hint"] = None
        t["is_repeat_open"] = bool(
            is_repeat_open(log_rows, sym, snap_date) if t["tier"] in ("HYP_A", "LEGACY_ONLY", TIER_DATA_MISSING) else False
        )
        t["counted_in_portfolio"] = not t["is_repeat_open"]
    snap["tokens"] = tokens
    snap["counts"] = counts_of(tokens)
    snap["tier_rule"] = TIER_RULE
    snap["reclassified_at"] = now_iso
    atomic_write_json(SNAPSHOT_PATH, snap)

    # 3. 요약 재생성 (스캔 메타는 기존 요약/스냅샷 값 그대로 · updated_at 은 실제 스캔 시각 유지)
    new_hits = [r for r in log_rows if r.get("date") == snap_date]
    scored_now = []
    for r in summ.get("scored_now") or []:
        match = next((x for x in log_rows if x.get("date") == r.get("date") and x.get("sym") == r.get("sym")), None)
        scored_now.append(match or r)
    base = {
        "updated_at": summ.get("updated_at") or snap.get("updated_at"),
        "currency": summ.get("currency") or snap.get("currency") or CURRENCY,
        "price_source": summ.get("price_source") or snap.get("price_source") or "OKX",
        "sl_pct": summ.get("sl_pct", snap.get("sl_pct", SL_PCT)),
        "btc_inst": summ.get("btc_inst") or snap.get("btc_inst") or OKX_BTC_INST,
        "btc_date": summ.get("btc_date") or snap.get("btc_date"),
        "btc_close_usd": summ.get("btc_close_usd", snap.get("btc_close_usd")),
        "btc_ma50_usd": summ.get("btc_ma50_usd", snap.get("btc_ma50_usd")),
        "btc_gap_pct": summ.get("btc_gap_pct", snap.get("btc_gap_pct")),
        "regime": summ.get("regime") or snap.get("regime"),
        "credits_remaining": summ.get("credits_remaining", snap.get("credits_remaining")),
        "scanned_today": summ.get("scanned_today", snap.get("scanned_today", 0)),
        "scan_status": summ.get("scan_status") or snap.get("scan_status"),
        "scan_warnings": summ.get("scan_warnings") or snap.get("scan_warnings") or [],
        "scan_failed_count": summ.get("scan_failed_count"),
        "scan_ok_count": summ.get("scan_ok_count"),
        "scan_existing_count": summ.get("scan_existing_count"),
        "same_day_rerun": summ.get("same_day_rerun"),
    }
    summary = build_summary(base, tokens, log_rows, new_hits, scored_now)
    summary["reclassified_at"] = now_iso
    atomic_write_json(SUMMARY_PATH, summary)
    save_log(log_rows)
    return summary

def main():
    args = sys.argv[1:]
    dry_run = "--dry-run" in args
    allow_early = "--allow-early" in args

    # 초기 스냅샷 시드 전용 모드 (Nansen 호출 없음, 로그/요약 건드리지 않음)
    if "--seed-snapshot" in args:
        created = False
        if not dry_run:
            with shadow_file_lock():
                created = seed_snapshot_if_missing()
        snap = read_snapshot() or {"tokens": seeded_tokens(), "counts": counts_of(seeded_tokens())}
        print(json.dumps({
            "seeded": created,
            "snapshot_path": SNAPSHOT_PATH,
            "token_count": len(snap.get("tokens") or []),
            "counts": snap.get("counts"),
            "pending_first_scan": snap.get("pending_first_scan"),
            "dry_run": dry_run,
        }, ensure_ascii=False, indent=2))
        return

    # 가설 A 소급 재분류 전용 모드 (로컬 파일만 · 외부 호출 0 · Nansen 크레딧 0)
    if "--reclassify" in args:
        with shadow_file_lock():
            summary = reclassify_local()
        print(json.dumps({
            "reclassified_at": summary.get("reclassified_at"),
            "updated_at": summary.get("updated_at"),
            "tier_rule": summary.get("tier_rule"),
            "counts": summary.get("counts"),
            "hyp_a": [t["sym"] for t in (read_snapshot().get("tokens") or []) if t.get("tier") == "HYP_A"],
            "legacy_only": [t["sym"] for t in (read_snapshot().get("tokens") or []) if t.get("tier") == "LEGACY_ONLY"],
            "new_hits_today": summary.get("new_hits_today"),
            "hyp_a_hits_today": summary.get("hyp_a_hits_today"),
            "legacy_only_hits_today": summary.get("legacy_only_hits_today"),
            "repeat_open_today": summary.get("repeat_open_today"),
            "open_count": summary.get("open_count"),
            "hyp_a_open_count": summary.get("hyp_a_open_count"),
            "legacy_only_open_count": summary.get("legacy_only_open_count"),
        }, ensure_ascii=False, indent=2))
        return

    now_utc = _now_utc()
    ok, msg = check_execution_time(now_utc, allow_early=allow_early)
    if not ok and not dry_run:
        # 00:05 UTC 이전에는 UTC 일봉 00:00 이 아직 마감되지 않아 스캔 시점이 부정확 → 기록 거부
        print("REFUSED: " + msg, file=sys.stderr)
        sys.exit(2)

    if dry_run:
        _run_scan(True, now_utc)   # dry-run 은 아무것도 쓰지 않는다 (락 불필요)
        return
    with shadow_file_lock():
        _run_scan(False, _now_utc())


def _run_scan(dry_run, now_utc):
    today_utc = now_utc.strftime("%Y-%m-%d")
    frm = (now_utc - timedelta(days=3)).strftime("%Y-%m-%dT00:00:00Z")
    to  = now_utc.strftime("%Y-%m-%dT00:00:00Z")

    btc_date, btc_close, btc_ma50, is_bear = get_btc_regime()
    st_acct, acct = nansen_req("GET", "/api/v1/account")
    credits_before = (acct or {}).get("credits_remaining") if st_acct == 200 else None
    has_key = bool(os.environ.get("NANSEN_API_KEY", ""))

    log_rows = load_log()
    existing_keys = {(r["date"], r["sym"]) for r in log_rows}
    existing_by_key = {(r["date"], r["sym"]): r for r in log_rows}
    # 같은 UTC 날짜의 기존 행이 이미 있으면 '같은 날 재실행' — 기존 행은 재사용하고, 새 행도 00:00 UTC 시가가 아닌
    # 스캔 시점 실시간 ticker(entry_price_scan)로만 기록한다.
    same_day_rerun = any(r.get("date") == today_utc for r in log_rows)

    # 1. Score matured open shadow trades (0 Nansen credits! · OKX 무료 공개 캔들)
    #    검증 표준과 동일 규칙: 정확히 72h · SL +15%는 1H 고가 터치 → max(open, SL) · 수수료 0.20% · 실제 펀딩.
    #    시간축(v1.1): 신규 행(scan_ts_utc 보유)은 scan_ts_utc 이상 첫 1H 봉 경계부터(진입 전 봉 0개) · 레거시 행은 d 00:00 UTC 기준.
    #    1H 72봉이 연속이 아니면 일봉 폴백 없이 score_status="DATA_MISSING" 만 남기고 open 유지 → 다음 실행 재시도.
    scored_now = []
    score_missing_now = []
    for r in log_rows:
        if r.get("status") != "open":
            continue
        scored = score_open_row_72h(r, now_utc)
        if scored is None:
            continue
        if scored.get("score_status") == "DATA_MISSING":
            r.update(scored)          # status="open" 유지 → 다음 실행에서 재시도
            score_missing_now.append(r)
            continue
        r.pop("score_note", None)
        r.update(scored)
        scored_now.append(r)

    # 기존 스냅샷(또는 첫 시드) 확보 — 09:14 첫 스캔 전에도 52종이 보이도록.
    if not dry_run:
        seed_snapshot_if_missing()
    prev_snapshot = read_snapshot()
    # 기존 로그 행에 가설 A 태그 소급 부착 (로컬 계산만 · 0 크레딧 · 기존 필드 유지)
    tag_log_rows(log_rows, prev_snapshot)

    # 2. Scan Nansen ONLY when BTC < 50MA (0 credits during bull regime!)
    new_hits = []
    scanned = 0
    scan_status = "dry_run"
    scan_warnings = []
    scan_failed_count = None
    scan_ok_count = None
    scan_existing_count = None
    scan_tokens = None
    if dry_run:
        scan_status = "dry_run"
    elif not is_bear:
        scan_status = "bull_off"
    elif not has_key:
        scan_status = "no_api_key"
    elif credits_before is not None and credits_before < MIN_SCAN_CREDITS:
        scan_status = "low_credits"
    else:
        scan_status = "scanned"
        universe = load_universe()
        okx_tickers = get_okx_tickers()

        def scan_one(item):
            sym, ch, addr, grp = item
            tk = okx_tickers.get(sym) or {}
            px = float(tk.get("price_usd") or 0.0)
            chg = tk.get("change_24h_pct")
            # 이미 오늘 숏으로 기록된 종목은 Nansen 재호출 없이 로그 값 재사용(크레딧 절약 · 같은날 재실행 중복 append 방지)
            if (today_utc, sym) in existing_keys:
                return ("existing", {"sym": sym, "chain": ch, "group": grp, "px": px, "chg": chg})
            st, j = nansen_req("POST", "/api/v1/tgm/historical-token-flow-summary", {
                "chain": ch, "token_address": addr,
                "date_range": {"from": frm, "to": to},
            })
            if st != 200 or not isinstance(j, dict) or not j.get("data"):
                return ("failed", {"sym": sym, "chain": ch, "group": grp, "px": px, "chg": chg, "status": st})
            x = j["data"][0]
            ex = x.get("exchange_net_flow_usd") or 0.0
            ea = x.get("exchange_avg_flow_usd") or 0.0
            ratio = (ex / ea) if ea and ea > 0 else 0.0
            return ("ok", {"sym": sym, "chain": ch, "group": grp, "px": px, "chg": chg, "ex": ex, "ea": ea, "ratio": ratio})

        scanned = len(universe)
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(scan_one, universe))

        # ---- all-API-fail guard (Nansen 호출 실패율 > 50% 또는 OKX 가격 호출 전부 실패 → scan_status="FAILED") ----
        scan_ok_count = sum(1 for k, _ in results if k == "ok")
        scan_failed_count = sum(1 for k, _ in results if k == "failed")
        scan_existing_count = sum(1 for k, _ in results if k == "existing")
        n_called = scan_ok_count + scan_failed_count
        fail_ratio = (scan_failed_count / float(n_called)) if n_called else 0.0
        price_ok = bool(okx_tickers)
        if not price_ok:
            scan_warnings.append("OKX ticker price call failed: 0 prices returned (100% price failure)")
        if n_called and fail_ratio > SCAN_FAIL_RATIO:
            scan_warnings.append("Nansen flow calls failed %d/%d (%.1f%% > 50%%)" % (scan_failed_count, n_called, fail_ratio * 100.0))
        if (not price_ok) or (n_called and fail_ratio > SCAN_FAIL_RATIO):
            scan_status = "FAILED"
            print("WARNING scan_status=FAILED " + json.dumps({
                "warnings": scan_warnings, "n_failed": scan_failed_count, "n_called": n_called,
                "price_ok": price_ok, "date": today_utc}, ensure_ascii=False), file=sys.stderr)

        if scan_status == "FAILED":
            # 실패한 스캔은 부분 시그널 행을 shadow_log.jsonl 에 절대 append 하지 않는다.
            # 실패 상태만 snapshot/summary + stderr 경고에 남기고, 스냅샷 토큰은 직전 것을 유지한다.
            scan_tokens = None
        else:
            # 스캔 완료 직후 실측가·시각 동결(유료 API 0 · OKX SWAP 벌크 티커 1회)
            scan_ts_utc = datetime.now(timezone.utc).isoformat()
            post_tickers = get_okx_tickers()

            exit_due = (now_utc + timedelta(days=HOLD_DAYS)).strftime("%Y-%m-%d")
            tokens = []
            for kind, d in results:
                sym, ch, grp, px, chg = d["sym"], d["chain"], d["group"], d["px"], d.get("chg")
                if kind == "ok" and (today_utc, sym) in existing_keys:
                    kind = "existing"     # 같은 날 재실행 중복 (date, sym) append 금지
                if kind == "existing":
                    row = existing_by_key.get((today_utc, sym))
                    if row is None:
                        tokens.append(make_token(sym, ch, grp, price_usd=px, change_24h_pct=chg, failed=True))
                        continue
                    tokens.append(make_token(
                        sym, ch, grp, price_usd=px, change_24h_pct=chg,
                        ex_inflow_usd=row.get("ex_inflow_usd"), ex_avg_usd=row.get("ex_avg_usd"),
                        ex_ratio=row.get("ex_ratio"), r24_prior_pct=row.get("r24_prior_pct"),
                        entry_price=row.get("entry_price"), entry_price_scan=row.get("entry_price_scan"),
                        sl_price=row.get("sl_price"), exit_due=row.get("exit_due"),
                        is_repeat_open=bool(row.get("is_repeat_open")),
                        tier_override=row.get("tier"),
                        raw_ex_usd=row.get("raw_ex_usd"), raw_ex_ratio=row.get("raw_ex_ratio"),
                        raw_netflow_frozen_at=row.get("raw_netflow_frozen_at"),
                    ))
                    continue
                if kind == "failed":
                    tokens.append(make_token(sym, ch, grp, price_usd=px, change_24h_pct=chg, failed=True))
                    continue
                ex, ea, ratio = d["ex"], d["ea"], d["ratio"]
                # 기존 기준선(ex > $100k & 2.0x↑) 통과만 기록 대상 — 원규칙 로깅 그대로 유지
                if baseline_hit(ex, ratio) and px > 0:
                    # 가설 A 판정: 직전 24h 수익률 = '마감된' 전일 UTC 일봉 open→close (백테스트 r24_prior_pct 와 같은 정의 · OKX 무료).
                    # 스캔 시점 롤링 change_24h_pct 폴백은 룩어헤드라서 제거 — 미확보 시 r24=None, tier=DATA_MISSING (통과 판정 금지).
                    r24 = okx_prev_day_return(sym, today_utc)
                    if r24 is None:
                        r24_src = None
                        row_tier = TIER_DATA_MISSING
                    else:
                        r24_src = "okx_1dutc_prev_day_open_close"
                        row_tier = "HYP_A" if hyp_a_pass(ex, ratio, r24) is True else "LEGACY_ONLY"
                    hyp = hyp_a_pass(ex, ratio, r24)
                    repeat = is_repeat_open(log_rows, sym, today_utc)
                    # entry_price = 스캔 완료 시점 OKX SWAP 실시간 ticker last (entry_price_scan).
                    # 00:00 UTC 일봉 시가는 진입가로 쓰지 않는다(같은 날 늦은 재실행 포함).
                    tk_post = post_tickers.get(sym) or {}
                    scan_px = float(tk_post.get("price_usd") or 0.0) or None
                    if scan_px is None and px > 0:
                        scan_px = px   # 스캔 직후 티커 조회 실패 시 스캔 전 실시간 ticker last로 대체(일봉 시가 아님)
                    if scan_px is None or scan_px <= 0:
                        tokens.append(make_token(
                            sym, ch, grp, price_usd=px, change_24h_pct=chg, ex_inflow_usd=ex, ex_avg_usd=ea, ex_ratio=ratio,
                            r24_prior_pct=r24, is_repeat_open=repeat, tier_override=row_tier,
                        ))
                        continue
                    entry_px = scan_px
                    raw_ex = round(float(ex), 4)
                    raw_ratio = round(float(ratio), 4)
                    hit = {
                        "date": today_utc, "sym": sym, "group": grp, "chain": ch,
                        "ex_inflow_usd": round(ex, 0), "ex_avg_usd": round(ea, 0),
                        "ex_ratio": round(ratio, 2),
                        "raw_ex_usd": raw_ex,
                        "raw_ex_ratio": raw_ratio,
                        "raw_netflow_frozen_at": scan_ts_utc,
                        "entry_price": round(entry_px, 8), "sl_price": round(entry_px * (1 + SL_PCT / 100.0), 8),
                        "sl_pct": SL_PCT,
                        "price_currency": CURRENCY, "inst_id": okx_inst_id(sym),
                        "exit_due": exit_due,
                        "entry_basis": "OKX SWAP ticker last at scan completion (entry_price = entry_price_scan; 00:00 UTC open NOT used)",
                        **build_scan_fields(entry_px, scan_px, scan_ts_utc),
                        "r24_prior_pct": r24,
                        "r24_source": r24_src,
                        "hyp_a_pass": hyp,
                        "tier": row_tier,
                        "is_repeat_open": repeat,
                        "counted_in_portfolio": not repeat,
                        "status": "open",
                    }
                    if (today_utc, sym) in existing_keys:
                        continue     # 방어: 같은 (date, sym) 중복 append 금지
                    log_rows.append(hit)
                    new_hits.append(hit)
                    existing_keys.add((today_utc, sym))
                    existing_by_key[(today_utc, sym)] = hit
                    tokens.append(make_token(
                        sym, ch, grp, price_usd=px, change_24h_pct=chg, ex_inflow_usd=ex, ex_avg_usd=ea, ex_ratio=ratio,
                        r24_prior_pct=r24, entry_price=entry_px, entry_price_scan=entry_px,
                        sl_price=hit["sl_price"], exit_due=exit_due,
                        is_repeat_open=repeat, tier_override=row_tier,
                        raw_ex_usd=raw_ex, raw_ex_ratio=raw_ratio, raw_netflow_frozen_at=scan_ts_utc,
                    ))
                else:
                    tokens.append(make_token(
                        sym, ch, grp, price_usd=px, change_24h_pct=chg, ex_inflow_usd=ex, ex_avg_usd=ea, ex_ratio=ratio,
                    ))
            scan_tokens = tokens

    if not dry_run:
        save_log(log_rows)

    st_a2, acct2 = nansen_req("GET", "/api/v1/account")
    credits_after = (acct2 or {}).get("credits_remaining") if st_a2 == 200 else credits_before

    # 3. shadow_snapshot.json (52종 전 종목)
    if scan_tokens is not None:
        snap_tokens = scan_tokens
    else:
        snap_tokens = prev_snapshot.get("tokens") or seeded_tokens()

    snapshot = {
        "updated_at": now_utc.isoformat(),
        "currency": CURRENCY,
        "price_source": "OKX",
        "sl_pct": SL_PCT,
        "btc_inst": OKX_BTC_INST,
        "btc_date": btc_date,
        "btc_close_usd": round(btc_close, 2),
        "btc_ma50_usd": round(btc_ma50, 2),
        "btc_gap_pct": round((btc_close / btc_ma50 - 1.0) * 100.0, 2) if btc_ma50 else 0.0,
        "regime": "BEAR_SHORT_ON" if is_bear else "BULL_OFF",
        "regime_basis": "confirmed prior-day UTC close < prior-day MA50 (today's in-progress candle excluded)",
        "credits_remaining": credits_after,
        "scanned_today": scanned,
        "scan_status": scan_status,
        "scan_warnings": scan_warnings,
        "scan_failed_count": scan_failed_count,
        "scan_ok_count": scan_ok_count,
        "scan_existing_count": scan_existing_count,
        "same_day_rerun": same_day_rerun,
        "logger_version": LOGGER_VERSION,
        "entry_price_rule": ENTRY_PRICE_RULE,
        "tier_rule": TIER_RULE,
        "pending_first_scan": all(bool(t.get("pending_first_scan")) for t in snap_tokens) if snap_tokens else True,
        "counts": counts_of(snap_tokens),
        "tokens": snap_tokens,
    }
    if not dry_run:
        atomic_write_json(SNAPSHOT_PATH, snapshot)

    base = {
        "updated_at": now_utc.isoformat(),
        "currency": CURRENCY,
        "price_source": "OKX",
        "sl_pct": SL_PCT,
        "btc_inst": OKX_BTC_INST,
        "btc_date": btc_date,
        "btc_close_usd": round(btc_close, 2),
        "btc_ma50_usd": round(btc_ma50, 2),
        "btc_gap_pct": round((btc_close / btc_ma50 - 1.0) * 100.0, 2) if btc_ma50 else 0.0,
        "regime": "BEAR_SHORT_ON" if is_bear else "BULL_OFF",
        "credits_remaining": credits_after,
        "scanned_today": scanned,
        "scan_status": scan_status,
        "scan_warnings": scan_warnings,
        "scan_failed_count": scan_failed_count,
        "scan_ok_count": scan_ok_count,
        "scan_existing_count": scan_existing_count,
        "same_day_rerun": same_day_rerun,
    }
    summary = build_summary(base, snap_tokens, log_rows, new_hits, scored_now, score_missing_now)
    if not dry_run:
        atomic_write_json(SUMMARY_PATH, summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2))

if __name__ == "__main__":
    main()
