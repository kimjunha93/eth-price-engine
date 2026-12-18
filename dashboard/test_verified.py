import math
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
from datetime import datetime, timedelta
import verified as v


def sample(n=500, hour=9):
    end = datetime(2026, 1, 1, hour, tzinfo=v.KST)
    return [
        [
            (end - (n - i) * v.DAY).isoformat(),
            100,
            100 + 20 * math.sin(i / 9),
            130,
            70,
            10 + i % 7,
        ]
        for i in range(n)
    ]


class Checks(unittest.TestCase):
    def test_cutoff(self):
        for c in ([100] * 100, [r[2] for r in sample()], list(range(200, 100, -1))):
            for eps, target in ((-0.0001, "CASH"), (0.0001, "LONG")):
                self.assertEqual(
                    v.v7.v7_signal_series(list(enumerate(c + [v.boundary(c) + eps])))[
                        -1
                    ],
                    target,
                )
        self.assertEqual(v.boundary([100] * 40), 100)

    def test_clocks(self):
        for h in (0, 9):
            rows = sample(2, h)
            t = datetime(2026, 1, 1, h, tzinfo=v.KST)
            self.assertEqual(v.validate(rows, 2, t), rows)
            for now in (t - timedelta(seconds=1), t + v.DAY):
                with self.assertRaises(ValueError):
                    v.validate(rows, 2, now)

    def test_invalid(self):
        for idx, val in (
            (1, 0),
            (2, float("nan")),
            (3, 1),
            (5, None),
            (0, sample(2)[1][0]),
        ):
            rows = sample(2)
            rows[0][idx] = val
            with self.assertRaises((ValueError, TypeError)):
                v.validate(rows, 2, datetime(2026, 1, 1, 9, tzinfo=v.KST))

    def test_execution(self):
        b = sample(5)
        b[2][1] = 120
        r = v.simulate(b, 1, 0, 0, signals=["LONG", "CASH", "LONG", "CASH", "LONG"])
        self.assertEqual(r["trades"], 2)
        self.assertFalse(r["open"])
        self.assertEqual(sum(x["n"] for x in r["buckets"].values()), 1)
        self.assertEqual(r["cagr"], round(100 * (1.2 ** (365.25 / 4) - 1), 2))
        self.assertLess(v.ratio(100, 100, 0.0004, 0.0005), 1)

    def test_purge(self):
        b = sample()
        matches = v.analogs(b, b)
        starts = sorted([r[0] for r in b].index(m["start"]) for m in matches)
        self.assertTrue(starts)
        self.assertLessEqual(starts[-1] + 120, len(b) - 60)
        self.assertTrue(all(j - i >= 120 for i, j in zip(starts, starts[1:])))

    def test_stats(self):
        self.assertIsNone(v.rate([])["interval"])
        self.assertEqual(v.rate([1] * 8 + [-1])["interval"], [56.5, 98.0])
        b = sample()
        for r in b[250:340]:
            r[2] = 1
        self.assertEqual(v.distress("BTC", b)["n"], 1)

    def test_paging_cache(self):
        now = datetime(2026, 1, 1, 9, tzinfo=v.KST)
        raw = [
            dict(
                market="KRW-SOL",
                candle_date_time_kst=t[:19],
                candle_date_time_utc=(
                    datetime.fromisoformat(t) - timedelta(hours=9)
                ).isoformat()[:19],
                opening_price=o,
                trade_price=c,
                high_price=h,
                low_price=l,
                candle_acc_trade_volume=q,
            )
            for t, o, c, h, l, q in reversed(sample(400))
        ]
        with tempfile.TemporaryDirectory() as d, patch.object(
            v, "CACHE", Path(d)
        ), patch.object(v, "page", side_effect=[raw[:200], raw[200:]]) as req:
            (Path(d) / "SOL.json").write_text("{")
            rows = v.history("SOL", now)
            self.assertEqual(
                req.call_args.args[0]["to"], raw[199]["candle_date_time_kst"]
            )
            self.assertEqual(v.history("SOL", now), rows)
            self.assertEqual(req.call_count, 2)

    def test_retry(self):
        with patch.object(v.time, "sleep"), patch.object(
            v.v7, "fetch_json", side_effect=[TimeoutError(), [1]]
        ) as f:
            self.assertEqual(v.page({}), [1])
            self.assertEqual(f.call_count, 2)

    def test_api(self):
        client = v.app.test_client()
        with client.get("/") as res:
            self.assertEqual(res.status_code, 200)
        with patch.object(v, "record"), patch.object(
            v, "ASSETS", ["SOL", "LINK"]
        ), patch.object(
            v, "history", side_effect=lambda s, t: sample() if s == "SOL" else []
        ), patch.object(
            v, "datetime", wraps=datetime
        ) as dt, patch.object(
            v.logging, "exception"
        ):
            dt.now.return_value = datetime(2026, 1, 1, 10, tzinfo=v.KST)
            res = client.get("/api/verified")
            self.assertEqual(res.json["failed"], ["LINK"])
            self.assertEqual(len(res.json["cards"]), 1)
            self.assertEqual(res.headers["Cache-Control"], "no-store")
        with v.LOCK:
            self.assertEqual(client.get("/api/verified").status_code, 503)

    def test_record(self):
        import sqlite3
        from contextlib import closing

        with tempfile.TemporaryDirectory() as d, patch.object(v, "CACHE", Path(d)):
            for n in (1, 2):
                v.record(
                    [dict(sym="BTC", closed="x", close=n)], [], datetime.now(v.KST)
                )
            with closing(sqlite3.connect(Path(d) / "forward.sqlite3")) as db:
                values = db.execute("select payload from observations").fetchall()
                self.assertEqual(len(values), 1)
                self.assertEqual(v.json.loads(values[0][0])["close"], 1)
