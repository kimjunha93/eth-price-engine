"""V6-USDT daily shadow logger.

Records, once per published daily bar, what the V6-USDT challenger would have said next
to the operational V5.0 output. Nothing here touches the V5.0 code path or its
files: market_confluence_v50.py and market-data-v42/confluence_latest.json
are only read.

V6-USDT (calibration fixed by the V6 experiment, not re-fitted here):
  * same confluence engine (market_confluence_v50.Model) on Binance
    BTCUSDT/ETHUSDT daily closes instead of Upbit KRW closes,
  * DAMPING=0.25 and MIN_SUPPORT=2 (no dynamic damping),
  * the MVRV series V5.0 just maintained is reused as-is,
  * the USDT-space target is converted to KRW with the issue-day rate
    KRW/USDT = Upbit KRW close / Binance USDT close.

Policy: shadow only, no automatic promotion. Review opens after 20 independent
forward observations, counted by distinct daily_utc so a re-run cannot inflate it.

Writes market-data-v42/shadow_v6_usdt_log.jsonl (one line per daily_utc,
idempotent upsert) and market-data-v42/shadow_v6_usdt_latest.json.
Never fails the workflow: an unavailable challenger is recorded as such and the
process exits 0.

Alongside it the same daily record carries `eth_funding_90d`: the ETHUSDT 8h
perpetual funding rate measured against its own previous 90 days (3-day average,
P80/P90 thresholds, z-score, Q80 overheating flag). It is read from the funding feeds in
precedence order (Binance futures, OKX, Bybit, Gate, then the Binance Vision archive) and,
like the challenger, is recorded as unavailable instead of ever failing the run.
"""
import hashlib, io, json, math, pathlib, sys, tempfile, time, traceback, urllib.error, urllib.request, zipfile
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

REPO = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(REPO))
import market_engine_v43 as b
import market_confluence_v50 as v5

DATA = REPO / "market-data-v42"
UTC = timezone.utc
DAY = timedelta(days=1)
SCHEMA = "v6-usdt-shadow/1"
LOG_NAME = "shadow_v6_usdt_log.jsonl"
LATEST_NAME = "shadow_v6_usdt_latest.json"
BINANCE_KLINES = "https://data-api.binance.vision/api/v3/klines"
V6_DAMPING = 0.25
V6_MIN_SUPPORT = 2
MIN_FORWARD_OBSERVATIONS = 20
RETRY_SLEEP_S = 15
COINS = ("BTC", "ETH")
FUNDING_SYMBOL = "ETHUSDT"
FUNDING_INTERVAL_H = 8          # both Binance ETHUSDT and OKX ETH-USDT-SWAP settle every 8h
FUNDING_PER_DAY = 24 // FUNDING_INTERVAL_H
FUNDING_COVER_DAYS = 96         # 90 reference days + the 3-day window + trailing padding
FUNDING_REF_DAYS = 90
FUNDING_AVG_DAYS = 3
FUNDING_MIN_SAMPLE_DAYS = 60    # below this the 90-day distribution is not a distribution
BP = 10000.0                    # 1 basis point = 0.0001 in rate space
BINANCE_FAPI_FUNDING = "https://fapi.binance.com/fapi/v1/fundingRate"
OKX_FUNDING = "https://www.okx.com/api/v5/public/funding-rate-history"
BYBIT_FUNDING = "https://api.bybit.com/v5/market/funding/history"
GATE_FUNDING = "https://api.gateio.ws/api/v4/futures/usdt/funding_rate"
VISION_FUNDING = ("https://data.binance.vision/data/futures/um/monthly/fundingRate/"
                  "ETHUSDT/ETHUSDT-fundingRate-%s.zip")
PROTECTED = ("market_confluence_v50.py", "market_engine_v43.py", "market_research_v44.py",
             "market-data-v42/confluence_latest.json", "market-data-v42/latest_analysis.json",
             "market-data-v42/confluence_history_v50.json",
             "market-data-v42/confluence_backtest_v50.json")


# --------------------------------------------------------------------------- io
def http_json(url, timeout=30, attempts=3):
    """GET a JSON document with bounded retries; raises RuntimeError when exhausted."""
    err = None
    for i in range(attempts):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "v6-usdt-shadow/1.0",
                                                       "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=timeout) as f:
                return json.loads(f.read().decode())
        except urllib.error.HTTPError as exc:
            err = exc
            if 400 <= exc.code < 500 and exc.code != 429:
                break  # a geo block or a bad request answers the same way every time
        except Exception as exc:  # network, HTTP and JSON failures are one thing here
            err = exc
        if i + 1 < attempts:
            time.sleep(2 ** i)
    raise RuntimeError("%s: %s: %s" % (url.split("?")[0], type(err).__name__, err))


def http_bytes(url, timeout=60, attempts=3):
    """GET a binary document (the archive ships zipped csv) with bounded retries."""
    err = None
    for i in range(attempts):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "v6-usdt-shadow/1.0"})
            with urllib.request.urlopen(req, timeout=timeout) as f:
                return f.read()
        except urllib.error.HTTPError as exc:
            err = exc
            if exc.code == 404:
                break  # that month is simply not published yet
        except Exception as exc:
            err = exc
        if i + 1 < attempts:
            time.sleep(2 ** i)
    raise RuntimeError("%s: %s: %s" % (url.split("?")[0], type(err).__name__, err))


def binance_daily(symbol, start_day, now, fetcher=http_json):
    """Complete 1d klines for `symbol` in the engine's own row format, keyed by UTC date."""
    coin = symbol[:-4]
    rows = {}
    st = int(datetime(start_day.year, start_day.month, start_day.day, tzinfo=UTC).timestamp() * 1000)
    en = int(now.timestamp() * 1000)
    seen = set()
    while st < en and len(seen) <= 60:
        if st in seen:
            break
        seen.add(st)
        data = fetcher("%s?symbol=%s&interval=1d&startTime=%d&limit=1000"
                       % (BINANCE_KLINES, symbol, st))
        if not isinstance(data, list) or not data:
            break
        for k in data:
            if int(k[0]) + 86400000 > en:
                continue  # bar still forming
            day = datetime.fromtimestamp(int(k[0]) / 1000, UTC).date().isoformat()
            rows[day] = dict(market="KRW-" + coin, candle_date_time_utc=day + "T00:00:00",
                             opening_price=float(k[1]), high_price=float(k[2]),
                             low_price=float(k[3]), trade_price=float(k[4]),
                             candle_acc_trade_volume=float(k[5]))
        st = int(data[-1][0]) + 86400000
        time.sleep(0.15)
    return rows


def read_json(path, default=None):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return default


def read_log(path):
    """Existing log lines keyed by daily_utc; unreadable lines are reported, not kept."""
    records, bad = {}, 0
    try:
        text = path.read_text()
    except OSError:
        return records, bad
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
            records[rec["daily_utc"][:10]] = rec
        except (ValueError, KeyError, TypeError):
            bad += 1
    return records, bad


def write_log(path, records):
    lines = [json.dumps(records[k], ensure_ascii=False, separators=(",", ":"), allow_nan=False)
             for k in sorted(records)]
    path.write_text("\n".join(lines) + "\n")


# ----------------------------------------------------------------------- policy
def policy_block(observations, issued):
    return dict(
        mode="shadow_only",
        automatic_promotion=False,
        promotion_rule="no automatic promotion; the challenger is reviewed only after at least %d "
                       "independent forward observations have been logged" % MIN_FORWARD_OBSERVATIONS,
        minimum_independent_forward_observations=MIN_FORWARD_OBSERVATIONS,
        independent_forward_observations=observations,
        observations_with_issued_target=issued,
        eligible_for_review=observations >= MIN_FORWARD_OBSERVATIONS,
        operational_model="5.0-confluence-provisional (unchanged, still the published forecast)",
        challenger="V6-USDT",
        challenger_rule="same confluence engine on Binance BTC/ETH-USDT daily closes, DAMPING=%.2f, "
                        "MIN_SUPPORT=%d, target converted to KRW at the issue-day KRW/USDT rate"
                        % (V6_DAMPING, V6_MIN_SUPPORT),
        caveat="one observation per daily_utc; a re-run replaces it instead of adding a row",
    )


# ------------------------------------------------------------------------ model
@contextmanager
def challenger_constants():
    """Hold the engine at the challenger's registered constants for this call only."""
    old = (v5.DAMPING, v5.MIN_SUPPORT)
    v5.DAMPING, v5.MIN_SUPPORT = V6_DAMPING, V6_MIN_SUPPORT
    try:
        yield
    finally:
        v5.DAMPING, v5.MIN_SUPPORT = old


def to_krw(value, fx):
    return None if value is None or fx is None else value * fx


def load_mvrv(data_dir, coin, day):
    """The MVRV series V5.0 maintains, reused as-is; no separate network fetch."""
    cache = read_json(data_dir / ("%s_mvrv_verified.json" % coin)) or {}
    vals = cache.get("values") or {}
    latest = max(vals) if vals else None
    day_date = datetime.fromisoformat(day).date() if isinstance(day, str) else day.date()
    lag = (day_date - datetime.fromisoformat(latest).date()).days if latest else None
    usable = lag is not None and lag <= v5.MV_MAX_LAG
    return vals, dict(status="cached_shared_with_v5", method=cache.get("method"),
                      source=cache.get("source"), latest=latest, lag_days=lag,
                      usable_for_prediction=usable)


def engine_series(coin, rows, day):
    """Build the engine's Series from rows that are not in the repository data dir."""
    with tempfile.TemporaryDirectory(prefix="v6usdt-") as td:
        (pathlib.Path(td) / ("%s_days.json" % coin)).write_text(json.dumps(rows))
        old = b.ROOT
        b.ROOT = pathlib.Path(td)
        try:
            return b.Series(coin, datetime(day.year, day.month, day.day, tzinfo=UTC) + DAY)
        finally:
            b.ROOT = old


def prepare(data_dir, day, now, fetcher):
    """KRW grid + Binance USDT bars + models for both coins. Raises on any gap."""
    plan, series, models, mvrv = {}, {}, {}, {}
    key = day.isoformat()
    for coin in COINS:
        rows = read_json(data_dir / ("%s_days.json" % coin)) or []
        dates = [r["candle_date_time_utc"][:10] for r in rows]
        if key not in dates:
            raise RuntimeError("%s: KRW daily feed has no bar for %s" % (coin, key))
        keep = [r for r, d in zip(rows, dates) if d <= key]
        grid = [d for d in dates if d <= key]
        usdt = binance_daily(coin + "USDT", datetime.fromisoformat(grid[0]), now, fetcher)
        missing = [d for d in grid if d not in usdt]
        if missing:  # one retry: the newest USDT bar can lag the KRW close by seconds
            time.sleep(RETRY_SLEEP_S)
            usdt = binance_daily(coin + "USDT", datetime.fromisoformat(grid[0]), now, fetcher)
            missing = [d for d in grid if d not in usdt]
        if missing:
            raise RuntimeError("%s: Binance USDT feed missing %d of %d KRW dates (first: %s)"
                               % (coin, len(missing), len(grid), ", ".join(missing[:3])))
        usdt_close = float(usdt[key]["trade_price"])
        krw_close = float(keep[-1]["trade_price"])
        plan[coin] = dict(grid=grid, bars=len(usdt), krw_close=krw_close, usdt_close=usdt_close,
                          fx=krw_close / usdt_close)
        series[coin] = engine_series(coin, [usdt[d] for d in grid], day)
    for coin in COINS:
        mvrv[coin] = load_mvrv(data_dir, coin, key)
        models[coin] = v5.Model(series[coin], mvrv[coin][0], mvrv[coin][1])
    return plan, series, models, mvrv


def v6_view(coin, plan, series, model, other):
    """One V6-USDT prediction at the last daily bar, converted to KRW at that day's rate."""
    with challenger_constants():
        pred = model.predict(series.n - 1, other)
    fx = plan[coin]["fx"]
    target, level = pred.get("target"), pred.get("level")
    target_krw = to_krw(target, fx)
    return dict(
        version="6.0-usdt-shadow",
        basis="Binance %sUSDT 1d close -> KRW at the issue-day KRW/USDT rate" % coin,
        target=target_krw,
        target_usdt=target,
        level_krw=to_krw(level, fx),
        level_usdt=level,
        direction=pred.get("direction"),
        support=pred.get("support"),
        status="issued" if target is not None else "no_target",
        status_detail=pred.get("status_detail"),
        fx_krw_per_usdt=fx,
        close_usdt=plan[coin]["usdt_close"],
        close_krw=plan[coin]["krw_close"],
        target_delta_pct=(target_krw / plan[coin]["krw_close"] - 1) * 100 if target_krw else None,
        damping=pred.get("dampening"),
        horizon_days=pred.get("horizon_days"),
        cluster=[x.get("name") for x in pred.get("cluster") or []],
        quote_basis="daily_close",
    )


def v5_side(row):
    if not row:
        return dict(status="unavailable", note="no entry in confluence_latest.json")
    fresh = row.get("fresh_calculation") or {}
    return dict(
        version=row.get("version"),
        target=row.get("target"),
        direction=row.get("direction"),
        support=row.get("support"),
        status=row.get("status"),
        status_detail=row.get("status_detail"),
        horizon_days=row.get("horizon_days"),
        forecast_id=row.get("forecast_id"),
        close_krw=row.get("close"),
        current_krw=row.get("current"),
        quote_basis="operational output as published (live ticker feasibility gate)",
        fresh_calculation={k: fresh.get(k) for k in ("direction", "target", "support",
                                                     "status_detail")} if fresh else None,
    )


def comparison(v5s, v6s):
    """Compare on the same daily bar. V5.0's published target may be a forecast carried over
    from an earlier session, so the fresh calculation is the like-for-like side."""
    t5, t6 = v5s.get("target"), v6s.get("target")
    tf = (v5s.get("fresh_calculation") or {}).get("target")
    return dict(
        direction_agree=None if v5s.get("direction") is None or v6s.get("direction") is None
        else v5s["direction"] == v6s["direction"],
        v6_vs_v5_fresh_target_pct=(t6 / tf - 1) * 100 if t6 and tf else None,
        v6_vs_v5_published_target_pct=(t6 / t5 - 1) * 100 if t6 and t5 else None,
        published_target_issued_same_bar=v5s.get("status") in ("new", "changed"),
        note="a maintained V5.0 target came from an earlier session; compare V6-USDT to "
             "the fresh calculation, never to that carry-over",
    )


# --------------------------------------------------------------------- funding
def _iso(ms):
    return datetime.fromtimestamp(ms / 1000, UTC).isoformat() if ms else None


def _slots(pairs):
    """Funding events keyed by their hour slot: the archive stamps carry millisecond jitter
    on the same settlement time, so two feeds of one event collapse onto one slot."""
    out = {}
    for ts, rate in pairs:
        if rate is None:
            continue
        try:
            out[int(ts) // 3600000] = float(rate)
        except (TypeError, ValueError):
            continue
    return [(slot * 3600000, rate) for slot, rate in sorted(out.items())]


def funding_binance(start_ms, end_ms, fetcher=http_json, byte_fetcher=None):
    """Binance USD-M futures funding history. 451 outside its allowed regions."""
    pairs, cursor, pages = [], start_ms, 0
    while cursor <= end_ms and pages < 6:
        data = fetcher("%s?symbol=%s&startTime=%d&endTime=%d&limit=1000"
                       % (BINANCE_FAPI_FUNDING, FUNDING_SYMBOL, cursor, end_ms))
        if not isinstance(data, list) or not data:
            break
        pairs += [(int(r["fundingTime"]), float(r["fundingRate"])) for r in data]
        nxt = int(data[-1]["fundingTime"]) + 1
        if nxt <= cursor:
            break
        cursor, pages = nxt, pages + 1
        time.sleep(0.2)
    return _slots([(t, r) for t, r in pairs if start_ms <= t <= end_ms])


def funding_okx(start_ms, end_ms, fetcher=http_json, byte_fetcher=None):
    """OKX ETH-USDT-SWAP realised funding, 100 rows a page going back through `after`."""
    pairs, cursor, pages = [], None, 0
    while pages < 8:
        url = "%s?instId=ETH-USDT-SWAP&limit=100" % OKX_FUNDING
        if cursor:
            url += "&after=%d" % cursor
        doc = fetcher(url)
        if not isinstance(doc, dict) or str(doc.get("code")) != "0":
            raise RuntimeError("okx answered %s" % (doc if not isinstance(doc, dict)
                                                    else doc.get("msg")))
        rows = doc.get("data") or []
        if not rows:
            break
        pairs += [(int(r["fundingTime"]), float(r.get("realizedRate") or r["fundingRate"]))
                  for r in rows]
        oldest = min(int(r["fundingTime"]) for r in rows)
        if oldest <= start_ms or (cursor is not None and oldest >= cursor):
            break
        cursor, pages = oldest, pages + 1
        time.sleep(0.2)
    return _slots([(t, r) for t, r in pairs if start_ms <= t <= end_ms])


def funding_bybit(start_ms, end_ms, fetcher=http_json, byte_fetcher=None):
    """Bybit linear funding history, 200 rows a page going back through `endTime`."""
    pairs, cursor, pages = [], None, 0
    while pages < 8:
        url = "%s?category=linear&symbol=%s&limit=200" % (BYBIT_FUNDING, FUNDING_SYMBOL)
        if cursor:
            url += "&endTime=%d" % cursor
        doc = fetcher(url)
        rows = ((doc or {}).get("result") or {}).get("list") if isinstance(doc, dict) else None
        if not rows:
            break
        pairs += [(int(r["fundingRateTimestamp"]), float(r["fundingRate"])) for r in rows]
        oldest = min(int(r["fundingRateTimestamp"]) for r in rows)
        if oldest <= start_ms or (cursor is not None and oldest >= cursor):
            break
        cursor, pages = oldest - 1, pages + 1
    return _slots([(t, r) for t, r in pairs if start_ms <= t <= end_ms])


def funding_gate(start_ms, end_ms, fetcher=http_json, byte_fetcher=None):
    """Gate.io USDT-margined funding; one page is as far back as it goes."""
    doc = fetcher("%s?contract=ETH_USDT&limit=1000" % GATE_FUNDING)
    rows = doc if isinstance(doc, list) else []
    return _slots([(int(r["t"]) * 1000, float(r["r"])) for r in rows
                   if start_ms <= int(r["t"]) * 1000 <= end_ms])


def funding_vision(start_ms, end_ms, fetcher=http_json, byte_fetcher=http_bytes):
    """Binance Vision monthly funding archives; the newest month publishes late."""
    pairs, unreadable = [], []
    month = datetime.fromtimestamp(start_ms / 1000, UTC).replace(day=1, hour=0, minute=0,
                                                                 second=0, microsecond=0)
    last = datetime.fromtimestamp(end_ms / 1000, UTC)
    while month <= last:
        try:
            blob = byte_fetcher(VISION_FUNDING % month.strftime("%Y-%m"))
            with zipfile.ZipFile(io.BytesIO(blob)) as z:
                for name in z.namelist():
                    if not name.endswith(".csv"):
                        continue
                    for line in z.read(name).decode().splitlines():
                        parts = line.split(",")
                        if len(parts) < 3 or not parts[0].strip().isdigit():
                            continue
                        pairs.append((int(parts[0]), float(parts[2])))
        except Exception as exc:
            unreadable.append("%s %s" % (month.strftime("%Y-%m"), type(exc).__name__))
        month = (month + timedelta(days=32)).replace(day=1)
    if not pairs and unreadable:
        raise RuntimeError("archive unreadable: " + ", ".join(unreadable[:4]))
    return _slots([(t, r) for t, r in pairs if start_ms <= t <= end_ms])


FUNDING_PROVIDERS = (
    ("binance-fapi", funding_binance),
    ("okx:ETH-USDT-SWAP", funding_okx),
    ("bybit:ETHUSDT", funding_bybit),
    ("gate:ETH_USDT", funding_gate),
    ("binance-vision-archive", funding_vision),
)


def funding_coverage(events, start_ms, end_ms):
    """A feed is complete when it reaches the window start and the bar close."""
    if not events:
        return dict(complete=False, first_ms=None, last_ms=None, first_utc=None, last_utc=None)
    first, last = events[0][0], events[-1][0]
    slack = 60000
    complete = (first <= start_ms + DAY.total_seconds() * 1000
                and last >= end_ms - FUNDING_INTERVAL_H * 3600000 - slack)
    return dict(complete=complete, first_ms=first, last_ms=last,
                first_utc=_iso(first), last_utc=_iso(last))


def funding_events(close, fetcher=http_json, byte_fetcher=http_bytes):
    """Funding events for [close - 96d, close], merged from the feeds in precedence order.

    A feed that answers completely ends the search (one request on a normal day). When none
    does - Binance futures refuses the request, OKX keeps only about three months - the
    remaining feeds fill the head gap onto the slots the better feeds already set, so the
    90-day reference window stays 90 days instead of shrinking to whatever one venue keeps.
    """
    start_ms = int((close - timedelta(days=FUNDING_COVER_DAYS)).timestamp() * 1000)
    end_ms = int(close.timestamp() * 1000)
    attempts, merged, used = [], {}, []
    for name, fn in FUNDING_PROVIDERS:
        try:
            events = fn(start_ms, end_ms, fetcher=fetcher, byte_fetcher=byte_fetcher)
        except Exception as exc:
            attempts.append(dict(provider=name, status="error",
                                 detail=("%s: %s" % (type(exc).__name__, exc))[:200]))
            continue
        fresh = {}
        for ts, rate in events:
            slot = int(ts) // 3600000
            if slot not in merged:
                fresh[slot] = rate
        merged.update(fresh)
        if fresh:
            used.append(dict(provider=name, events=len(events), events_added=len(fresh)))
        merged_events = [(slot * 3600000, rate) for slot, rate in sorted(merged.items())]
        cover = funding_coverage(merged_events, start_ms, end_ms)
        attempts.append(dict(provider=name, status="ok" if events else "empty",
                             events=len(events), events_added=len(fresh),
                             merged_events=len(merged_events), complete=cover["complete"],
                             first_utc=cover["first_utc"], last_utc=cover["last_utc"]))
        if cover["complete"]:
            break
    return [(slot * 3600000, rate) for slot, rate in sorted(merged.items())], used, attempts


def percentile(values, q):
    """Linear-interpolated percentile, the same definition numpy's default uses."""
    s = sorted(values)
    n = len(s)
    if n == 1:
        return s[0]
    pos = (n - 1) * q / 100.0
    lo = int(math.floor(pos))
    hi = min(lo + 1, n - 1)
    return s[lo] + (s[hi] - s[lo]) * (pos - lo)


def funding_metrics(close_day, events):
    """The 90-day relative funding picture at one bar close.

    The bar of `close_day` closes at the next UTC midnight, so only funding settlements
    at or before that instant are used: the metric of day i and its two predecessors for
    the current value, and the same 3-day average measured on each of the 90 days before
    that for the distribution. Nothing from a later bar enters either side.
    """
    close = datetime(close_day.year, close_day.month, close_day.day, tzinfo=UTC) + DAY
    start_ms, close_ms = (close - timedelta(days=FUNDING_COVER_DAYS)).timestamp() * 1000, \
                         close.timestamp() * 1000
    usable = [(ts, r) for ts, r in events if start_ms <= ts <= close_ms]
    days = {}
    for ts, r in usable:
        days.setdefault(datetime.fromtimestamp(ts / 1000, UTC).date(), []).append(r)
    day_mean = {d: sum(v) / len(v) for d, v in days.items() if len(v) >= 2}

    def trailing(day, k):
        vals = [day_mean.get(day - timedelta(days=i)) for i in range(k)]
        return None if any(v is None for v in vals) else sum(vals) / k

    current = trailing(close_day, FUNDING_AVG_DAYS)
    ref = [trailing(close_day - timedelta(days=FUNDING_AVG_DAYS + i), FUNDING_AVG_DAYS)
           for i in range(FUNDING_REF_DAYS)]
    ref = [x for x in ref if x is not None]
    ref_first = close_day - timedelta(days=FUNDING_REF_DAYS + FUNDING_AVG_DAYS - 1)
    ref_last = close_day - timedelta(days=FUNDING_AVG_DAYS)
    raw = [r for d in sorted(days) if ref_first <= d <= ref_last for r in days[d]]
    span = [close_day - timedelta(days=i) for i in range(FUNDING_COVER_DAYS)]
    missing = [d.isoformat() for d in span if d not in days]
    ok = current is not None and len(ref) >= FUNDING_MIN_SAMPLE_DAYS
    block = dict(
        status="ok" if ok else "insufficient",
        distribution_metric="trailing_%dd_avg" % FUNDING_AVG_DAYS,
        rule="funding_3d_avg_bp is the mean 8h ETHUSDT funding rate over the bar day and the "
             "two days before it; p80/p90 and the z-score are measured on the same 3-day "
             "average of each of the previous 90 days, so the value is compared with its own "
             "kind and no later bar is used",
        funding_3d_avg_bp=None,
        funding_3d_avg_bp_per_day=None,
        p80_threshold_bp=None,
        p90_threshold_bp=None,
        z_score=None,
        overheated_q80=None,
        signal=None,
        sample_days=len(ref),
        mean_bp=None,
        stdev_bp=None,
        raw_p80_bp=None,
        raw_p90_bp=None,
        current_window=dict(start_utc=(close - timedelta(days=FUNDING_AVG_DAYS)).isoformat(),
                            end_utc=close.isoformat()),
        reference_window=dict(start_utc=(close - timedelta(days=FUNDING_REF_DAYS + FUNDING_AVG_DAYS)).isoformat(),
                              end_utc=(close - timedelta(days=FUNDING_AVG_DAYS)).isoformat(),
                              days=FUNDING_REF_DAYS),
        coverage=dict(events=len(usable), days=len(days),
                      first_utc=_iso(usable[0][0]) if usable else None,
                      last_utc=_iso(usable[-1][0]) if usable else None,
                      missing_days=len(missing), missing_first=missing[:3],
                      stale_days=((close_day - max(d for d in days if d <= close_day)).days
                                  if any(d <= close_day for d in days) else None)),
        as_of_utc=_iso(usable[-1][0]) if usable else None,
        errors=[],
    )
    if not ok:
        block["errors"].append(
            "current 3-day window incomplete or only %d of %d reference days" % (len(ref), FUNDING_REF_DAYS))
    if current is not None:
        block["funding_3d_avg_bp"] = round(current * BP, 4)
        block["funding_3d_avg_bp_per_day"] = round(current * BP * FUNDING_PER_DAY, 4)
    if current is not None and len(ref) >= 2:
        mean = sum(ref) / len(ref)
        var = sum((x - mean) ** 2 for x in ref) / (len(ref) - 1)
        sd = math.sqrt(var)
        p80 = percentile(ref, 80)
        block.update(
            mean_bp=round(mean * BP, 4), stdev_bp=round(sd * BP, 4),
            p80_threshold_bp=round(p80 * BP, 4), p90_threshold_bp=round(percentile(ref, 90) * BP, 4),
            z_score=round((current - mean) / sd, 4) if sd > 0 else None,
            overheated_q80=bool(current > p80),
            signal="funding_above_p80" if current > p80 else "funding_normal",
        )
    if len(raw) >= 2:
        block["raw_p80_bp"] = round(percentile(raw, 80) * BP, 4)
        block["raw_p90_bp"] = round(percentile(raw, 90) * BP, 4)
    return block


def funding_block(close_day, fetcher=http_json, byte_fetcher=http_bytes):
    """The ETH 90-day relative funding block, or a recorded 'unavailable'. Never raises."""
    block = dict(status="unavailable", symbol=FUNDING_SYMBOL, interval_hours=FUNDING_INTERVAL_H,
                 funding_3d_avg_bp=None, funding_3d_avg_bp_per_day=None, p80_threshold_bp=None,
                 p90_threshold_bp=None, z_score=None, overheated_q80=None, signal=None,
                 sample_days=0, source=None, sources_used=[], as_of_utc=None, coverage=None,
                 sources_tried=[], note="positive funding means longs pay shorts; the Q80 flag "
                                        "marks crowded longs against the pair's own 90 days",
                 errors=[])
    try:
        close = datetime(close_day.year, close_day.month, close_day.day, tzinfo=UTC) + DAY
        events, used, attempts = funding_events(close, fetcher, byte_fetcher)
        block["sources_tried"] = attempts
        block["sources_used"] = used
        block["source"] = "+".join(u["provider"] for u in used) or None
        if not events:
            block["errors"].append("no funding feed answered within the window")
            return block
        block.update(funding_metrics(close_day, events))
        block["sources_used"] = used
        block["source"] = "+".join(u["provider"] for u in used) or None
        return block
    except Exception as exc:
        block["errors"].append("%s: %s" % (type(exc).__name__, exc))
        return block


# ---------------------------------------------------------------------- record
def collect(now=None, fetcher=http_json, data_dir=None, byte_fetcher=http_bytes):
    """Build one day's shadow record. Never raises; failures land in the record."""
    data_dir = pathlib.Path(data_dir or DATA)
    now = now or datetime.now(UTC)
    v5rows = read_json(data_dir / "confluence_latest.json") or {}
    day = day_of(v5rows, now)
    prod = dict(production_damping=v5.DAMPING, production_min_support=v5.MIN_SUPPORT,
                challenger_damping=V6_DAMPING, challenger_min_support=V6_MIN_SUPPORT,
                engine_version=b.VERSION, confluence_version=v5.VERSION,
                binance_endpoint=BINANCE_KLINES,
                v5_source="market-data-v42/confluence_latest.json",
                mvrv_source="market-data-v42/{coin}_mvrv_verified.json (V5.0 cache, shared)")
    rec = dict(schema=SCHEMA, daily_utc=day.isoformat() + "T00:00:00+00:00",
               logged_utc=now.isoformat(), coins={}, fx_krw_per_usdt={},
               errors=[], run=prod)
    try:
        rec["eth_funding_90d"] = funding_block(day, fetcher, byte_fetcher)
    except Exception as exc:  # funding_block swallows its own errors; never let it reach V6
        rec["eth_funding_90d"] = dict(status="unavailable", symbol=FUNDING_SYMBOL,
                                      errors=["%s: %s" % (type(exc).__name__, exc)])
    try:
        plan, series, models, mvrv = prepare(data_dir, day, now, fetcher)
    except Exception as exc:
        msg = "%s: %s" % (type(exc).__name__, exc)
        rec["errors"].append(msg)
        for coin in COINS:
            rec["coins"][coin] = dict(v5=v5_side(v5rows.get(coin)), fx_krw_per_usdt=None,
                                      v6_usdt=dict(status="unavailable", error=msg),
                                      comparison=None)
        rec["run"]["v6_status"] = "unavailable"
        return rec
    rec["run"].update(bars={c: plan[c]["bars"] for c in COINS},
                      krw_bars={c: len(plan[c]["grid"]) for c in COINS},
                      mvrv={c: mvrv[c][1] for c in COINS}, v6_status="ok")
    for coin in COINS:
        other = models["ETH" if coin == "BTC" else "BTC"]
        v6s = v6_view(coin, plan, series[coin], models[coin], other)
        v5s = v5_side(v5rows.get(coin))
        rec["coins"][coin] = dict(v5=v5s, v6_usdt=v6s, fx_krw_per_usdt=plan[coin]["fx"],
                                  comparison=comparison(v5s, v6s))
        rec["fx_krw_per_usdt"][coin] = plan[coin]["fx"]
    return rec


def day_of(v5rows, now):
    stamp = None
    for coin in COINS:
        stamp = (v5rows.get(coin) or {}).get("daily_utc") or stamp
        if stamp:
            break
    if stamp:
        return datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone(UTC).date()
    return (now - DAY).date()


def store(out_dir, record, now=None):
    """Upsert the record with its observation counts and refresh the latest snapshot."""
    out_dir = pathlib.Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    log_path, latest_path = out_dir / LOG_NAME, out_dir / LATEST_NAME
    now = now or datetime.now(UTC)
    records, bad = read_log(log_path)
    key = record["daily_utc"][:10]
    replaced = key in records
    records[key] = record
    issued = sum(1 for r in records.values()
                 if any((c.get("v6_usdt") or {}).get("status") == "issued"
                        for c in (r.get("coins") or {}).values()))
    record["policy"] = policy_block(len(records), issued)
    write_log(log_path, records)
    last = records[max(records)]
    latest = dict(schema=SCHEMA, generated_utc=now.isoformat(), daily_utc=last["daily_utc"],
                  policy=last["policy"], coins=last["coins"],
                  eth_funding_90d=last.get("eth_funding_90d"),
                  fx_krw_per_usdt=last.get("fx_krw_per_usdt"), run=last.get("run"),
                  errors=last.get("errors") or [],
                  history=dict(observations=len(records), first_daily_utc=min(records),
                               last_daily_utc=max(records), unreadable_lines=bad))
    latest_path.write_text(json.dumps(latest, indent=2, ensure_ascii=False, allow_nan=False) + "\n")
    return dict(records=len(records), replaced=replaced, issued=issued,
                log_path=str(log_path), latest_path=str(latest_path))


def fallback_record(now, error):
    """A record that still logs V5.0 when even the challenger setup could not start."""
    msg = "%s: %s" % (type(error).__name__, error)
    day = (now - DAY).date()
    return dict(schema=SCHEMA, daily_utc=day.isoformat() + "T00:00:00+00:00",
                logged_utc=now.isoformat(), coins={c: dict(v5=dict(status="unavailable"),
                                                           v6_usdt=dict(status="unavailable", error=msg),
                                                           fx_krw_per_usdt=None, comparison=None)
                                                   for c in COINS},
                fx_krw_per_usdt={}, errors=[msg], run=dict(v6_status="unavailable"),
                eth_funding_90d=dict(status="unavailable", symbol=FUNDING_SYMBOL,
                                     errors=["record build failed: " + msg]))


# ------------------------------------------------------------------------ tests
def _sha(path):
    p = REPO / path
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None


def tests():
    """Local checks: idempotent upsert, V5.0 files untouched, graceful API failure."""
    import shutil
    out = {}
    box = pathlib.Path(tempfile.mkdtemp(prefix="shadow-tests-"))
    now = datetime(2026, 12, 8, 12, tzinfo=UTC)
    try:
        rec = dict(daily_utc="2026-12-07T00:00:00+00:00", coins={
            "BTC": dict(v5=dict(target=100.0), v6_usdt=dict(target=101.0, status="issued")),
            "ETH": dict(v5=dict(target=10.0), v6_usdt=dict(target=9.5, status="issued"))})
        store(box, json.loads(json.dumps(rec)), now)
        first = (box / LOG_NAME).read_text()
        store(box, json.loads(json.dumps(rec)), now)
        out["upsert_is_idempotent"] = first == (box / LOG_NAME).read_text() and len(first.splitlines()) == 1
        rec2 = json.loads(json.dumps(rec))
        rec2["coins"]["BTC"]["v6_usdt"]["target"] = 102.0
        store(box, rec2, now)
        lines = [json.loads(x) for x in (box / LOG_NAME).read_text().splitlines()]
        out["upsert_replaces_same_day"] = (len(lines) == 1
                                          and lines[0]["coins"]["BTC"]["v6_usdt"]["target"] == 102.0)
        for d in ("2026-12-08", "2026-12-09"):
            r = json.loads(json.dumps(rec))
            r["daily_utc"] = d + "T00:00:00+00:00"
            store(box, r, now)
        store(box, json.loads(json.dumps(rec)), now)
        latest = read_json(box / LATEST_NAME)
        out["observations_not_inflated"] = (latest["history"]["observations"] == 3
                                            and latest["policy"]["independent_forward_observations"] == 3
                                            and latest["policy"]["eligible_for_review"] is False)
        out["policy_blocks_promotion"] = (policy_block(0, 0)["automatic_promotion"] is False
                                          and policy_block(20, 4)["eligible_for_review"] is True
                                          and policy_block(0, 0)["minimum_independent_forward_observations"] == 20)
        out["fx_conversion"] = to_krw(1000.0, 1318.4) == 1318400.0 and to_krw(None, 1300) is None
        # A dead Binance feed is recorded as unavailable, never raised, and V5.0 is untouched.
        before = {p: _sha(p) for p in PROTECTED}
        def boom(url, **kw):
            raise RuntimeError("simulated Binance outage")
        failed = collect(now=now, fetcher=boom, data_dir=DATA, byte_fetcher=boom)
        after = {p: _sha(p) for p in PROTECTED}
        out["api_failure_recorded_not_raised"] = (
            failed["coins"]["BTC"]["v6_usdt"]["status"] == "unavailable"
            and failed["coins"]["ETH"]["v6_usdt"]["status"] == "unavailable"
            and failed["coins"]["BTC"]["v5"]["status"] != "unavailable"
            and bool(failed["errors"]))
        out["v5_files_unchanged"] = before == after and all(v is not None for v in before.values())

        # ---- eth_funding_90d: source fallback, no lookahead, safe failure
        close = datetime(2026, 12, 8, tzinfo=UTC)          # close of the 2026-12-07 bar
        day = datetime(2026, 12, 7).date()
        rows_all = sorted((int((close - timedelta(hours=8 * k)).timestamp() * 1000),
                           0.00005 + 0.00001 * ((k % 7) - 3)) for k in range(100 * 3))

        def okx_only(url, **kw):
            """Binance futures refuses, OKX serves the same settlements 100 rows a page."""
            if "fapi.binance.com" in url:
                raise urllib.error.HTTPError(url, 451, "restricted location", None, None)
            if "funding-rate-history" not in url:
                raise RuntimeError("unexpected url " + url)
            after = int(url.split("&after=")[1].split("&")[0]) if "&after=" in url else None
            page = [r for r in reversed(rows_all) if after is None or r[0] < after][:100]
            return {"code": "0", "data": [dict(fundingTime=str(t), fundingRate=repr(r),
                                                realizedRate=repr(r)) for t, r in page]}

        fb = funding_block(day, okx_only, byte_fetcher=boom)
        out["funding_falls_back_and_flags_the_block"] = (
            fb["status"] == "ok" and fb["source"] == "okx:ETH-USDT-SWAP"
            and fb["sources_tried"][0]["provider"] == "binance-fapi"
            and fb["sources_tried"][0]["status"] == "error")
        win = {day - timedelta(days=i) for i in range(3)}
        last9 = [r for t, r in rows_all if datetime.fromtimestamp(t / 1000, UTC).date() in win]
        out["funding_3d_avg_is_the_manual_mean"] = (
            len(last9) == 9
            and abs(fb["funding_3d_avg_bp"] - sum(last9) / len(last9) * BP) < 1e-3)
        out["funding_uses_90_reference_days"] = (fb["sample_days"] == 90
                                                 and fb["coverage"]["missing_days"] == 0)
        out["funding_thresholds_ordered"] = (
            fb["p80_threshold_bp"] <= fb["p90_threshold_bp"]
            and fb["overheated_q80"] == (fb["funding_3d_avg_bp"] > fb["p80_threshold_bp"]))
        m1 = funding_metrics(day, rows_all)
        m2 = funding_metrics(day, rows_all + [(int(close.timestamp() * 1000) + 3600000, 0.05)])
        out["funding_ignores_later_bars"] = m1 == m2
        stale = funding_metrics(day, rows_all[:-30])       # feed stops 10 days before the close
        out["funding_reports_staleness"] = (stale["status"] == "insufficient"
                                           and stale["funding_3d_avg_bp"] is None
                                           and stale["overheated_q80"] is None)

        def dead(url, **kw):
            raise RuntimeError("no route")
        fin = funding_block(day, dead, dead)
        out["funding_failure_recorded_not_raised"] = (
            fin["status"] == "unavailable" and fin["funding_3d_avg_bp"] is None
            and fin["sample_days"] == 0 and len(fin["sources_tried"]) == 5
            and all(a["status"] == "error" for a in fin["sources_tried"]))
        withfund = json.loads(json.dumps(rec))
        withfund["daily_utc"] = "2026-12-10T00:00:00+00:00"
        withfund["eth_funding_90d"] = dict(fb)
        store(box, withfund, now)
        out["funding_reaches_the_latest_snapshot"] = (
            read_json(box / LATEST_NAME)["eth_funding_90d"]["status"] == "ok")
    finally:
        shutil.rmtree(box, ignore_errors=True)
    return out


# ------------------------------------------------------------------------- main
def main(argv):
    if "--selftest" in argv:
        results = tests()
        for k, v in results.items():
            print(("PASS " if v else "FAIL ") + k)
        ok = all(results.values())
        print("%d/%d checks passed" % (sum(results.values()), len(results)))
        return 0 if ok else 1
    out_dir = pathlib.Path(argv[argv.index("--out-dir") + 1]) if "--out-dir" in argv else DATA
    now = datetime.now(UTC)
    try:
        record = collect(now=now)
    except Exception as exc:
        traceback.print_exc()
        record = fallback_record(now, exc)
    try:
        summary = store(out_dir, record, now)
    except Exception:
        traceback.print_exc()
        print("SHADOW V6-USDT: could not write shadow files; workflow continues")
        return 0
    for coin in COINS:
        c = record["coins"][coin]
        v5s, v6s = c["v5"], c["v6_usdt"]
        print("%s %s v5=%s sup=%s target=%s | v6=%s sup=%s fx=%.2f target=%s"
              % (coin, record["daily_utc"][:10], v5s.get("status"), v5s.get("support"),
                 v5s.get("target"), v6s.get("status"), v6s.get("support"),
                 c.get("fx_krw_per_usdt") or 0, v6s.get("target")))
    f = record.get("eth_funding_90d") or {}
    if f.get("status") == "ok":
        print("FUNDING ETH %s src=%s 3d_avg=%s bp p80=%s p90=%s z=%s overheated_q80=%s "
              "samples=%s as_of=%s"
              % (record["daily_utc"][:10], f.get("source"), f.get("funding_3d_avg_bp"),
                 f.get("p80_threshold_bp"), f.get("p90_threshold_bp"), f.get("z_score"),
                 f.get("overheated_q80"), f.get("sample_days"), f.get("as_of_utc")))
    else:
        print("FUNDING ETH %s status=%s samples=%s tried=%s notes=%s"
              % (record["daily_utc"][:10], f.get("status"), f.get("sample_days"),
                 [a.get("provider") + "=" + str(a.get("status"))
                  for a in f.get("sources_tried") or []], " | ".join(f.get("errors") or [])))
    print(json.dumps(summary, indent=2))
    if record.get("errors"):
        print("notes: " + " | ".join(record["errors"]))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
