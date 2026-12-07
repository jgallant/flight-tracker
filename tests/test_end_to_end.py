import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from tracker import db, fetch, render
from tracker.fixtures import FixtureClient


class DryRun(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.cfg = fetch.load_config()
        self.conn = db.connect(self.tmp / "t.db")

    def run_days(self, n, **kw):
        start = datetime(2026, 11, 1, 12, tzinfo=timezone.utc)
        for d in range(n):
            fetch.run(self.cfg, FixtureClient(day_index=d, **kw), self.conn,
                      now=start + timedelta(days=d), log=lambda *_: None)
        return start + timedelta(days=n - 1)

    def test_only_compliant_itineraries_stored(self):
        self.run_days(1)
        routes = {r["route"] for r in self.conn.execute("SELECT route FROM observations")}
        self.assertEqual(routes, {"YHZ–YYZ–HND", "YHZ–YYC–NRT"})  # YUL (>24h) and EWR (US) dropped

    def test_calls_per_run_and_return_verified(self):
        self.run_days(1)
        run = self.conn.execute("SELECT * FROM runs").fetchone()
        # 2 pairs x 2 cabins + 1 return check per cabin
        self.assertEqual(run["calls_used"], 6)
        self.assertEqual(run["status"], "ok")
        verified = self.conn.execute("SELECT COUNT(*) FROM observations WHERE return_verified=1").fetchone()[0]
        self.assertEqual(verified, 2)
        route = self.conn.execute("SELECT return_route FROM observations WHERE return_verified=1").fetchone()[0]
        self.assertEqual(route, "HND–YYZ–YHZ")  # the SEA return was rejected

    def test_budget_stops_runs(self):
        self.cfg["monthly_call_budget"] = 13
        self.run_days(3)
        statuses = [r["status"] for r in self.conn.execute("SELECT status FROM runs ORDER BY id")]
        self.assertEqual(statuses, ["ok", "ok", "budget"])
        self.assertLessEqual(db.calls_this_month(self.conn, "2026-11"), 13)

    def test_not_on_sale(self):
        self.run_days(1, not_on_sale=True)
        self.assertEqual(self.conn.execute("SELECT status FROM runs").fetchone()[0], "not_on_sale")
        data = render.build_data(self.conn, self.cfg)
        self.assertIsNone(data["cabins"][0]["best"])

    def test_rotation_covers_grid(self):
        grid = fetch.date_grid(self.cfg)
        seen = set()
        self.cfg["monthly_call_budget"] = 10_000
        start = datetime(2026, 11, 1, tzinfo=timezone.utc)
        for d in range(len(grid)):
            fetch.run(self.cfg, FixtureClient(day_index=d), self.conn, now=start + timedelta(hours=d),
                      log=lambda *_: None)
        for r in self.conn.execute("SELECT DISTINCT depart_date, return_date FROM observations"):
            seen.add((r[0], r[1]))
        self.assertEqual(seen, set(grid))

    def test_render_writes_page_with_data(self):
        now = self.run_days(20)
        out = render.render(self.conn, self.cfg, out=self.tmp / "index.html", now=now)
        html = out.read_text()
        self.assertNotIn("/*__DATA__*/null", html)
        data = render.build_data(self.conn, self.cfg, now=now)
        self.assertEqual(len(data["cabins"]), 2)
        eco = data["cabins"][0]
        self.assertIsNotNone(eco["best"])
        self.assertGreaterEqual(eco["history_days"], 14)
        self.assertIn(eco["signal"]["tone"], {"good", "neutral", "bad"})
        self.assertTrue(data["table"])
        json.dumps(data, default=str)


if __name__ == "__main__":
    unittest.main()
