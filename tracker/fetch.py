"""Daily fare check: search a few date pairs per cabin, store compliant itineraries,
then rebuild the web page. Meant to run from cron (see README.md).

    python3 -m tracker.fetch                       # live run
    python3 -m tracker.fetch --limit 1             # live, one date pair only
    python3 -m tracker.fetch --dry-run             # fake data, scratch DB, no API calls
    python3 -m tracker.fetch --dry-run --simulate-days 45
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from . import db, filters, render
from .serpapi_client import SerpApiClient, SerpApiError

ROOT = Path(__file__).resolve().parent.parent
CONFIG_FILE = ROOT / "config.json"
DB_FILE = ROOT / "fares.db"
DRY_DB_FILE = ROOT / "dry-run.db"
ENV_FILE = ROOT / ".env"


def load_env(path: Path):
    """Minimal KEY=VALUE .env loader; real environment variables take precedence."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def load_config(path: Path = CONFIG_FILE) -> dict:
    return json.loads(path.read_text())


def date_grid(cfg: dict) -> list:
    """All (depart, return) pairs to track, as ISO date strings."""
    start, end = date.fromisoformat(cfg["depart_from"]), date.fromisoformat(cfg["depart_to"])
    pairs, d = [], start
    while d <= end:
        for n in cfg["trip_lengths_days"]:
            pairs.append((d.isoformat(), (d + timedelta(days=n)).isoformat()))
        d += timedelta(days=cfg["depart_step_days"])
    return pairs


def choose_pairs(conn, grid: list, count: int, since_ts: str) -> list:
    """Re-check the current cheapest pair, then continue round-robin through the grid."""
    chosen = []
    best = db.cheapest_recent_pair(conn, since_ts)
    if best in grid:
        chosen.append(best)
    cursor = int(db.get_state(conn, "grid_cursor", 0)) % len(grid)
    while len(chosen) < count and len(chosen) < len(grid):
        pair = grid[cursor]
        cursor = (cursor + 1) % len(grid)
        if pair not in chosen:
            chosen.append(pair)
    db.set_state(conn, "grid_cursor", cursor)
    return chosen


def base_params(cfg: dict, depart: str, ret: str, travel_class: int) -> dict:
    params = {
        "departure_id": cfg["origin"],
        "arrival_id": ",".join(cfg["destinations"]),
        "type": 1,
        "outbound_date": depart,
        "return_date": ret,
        "travel_class": travel_class,
        "include_airlines": ",".join(cfg["airlines"]),
        "max_duration": cfg["max_total_minutes"],
        "exclude_conns": ",".join(cfg["exclude_connections"]),
        "currency": cfg["currency"],
        "gl": "ca",
        "hl": "en",
    }
    if cfg.get("deep_search"):
        params["deep_search"] = "true"
    return params


def compliant(results: dict, cfg: dict) -> list:
    """Itineraries that pass every rule, cheapest first."""
    names = list(cfg["airlines"].values())
    ok = []
    for it in (results.get("best_flights") or []) + (results.get("other_flights") or []):
        good, _ = filters.check_itinerary(it, names, cfg["max_total_minutes"])
        if good:
            ok.append(it)
    return sorted(ok, key=lambda it: it["price"])


def run(cfg: dict, client, conn, now: datetime | None = None, limit: int | None = None,
        log=print) -> dict:
    now = now or datetime.now(timezone.utc)
    ts = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    cabins = cfg["cabins"]
    per_pair = len(cabins)
    verify_calls = len(cabins) if cfg.get("verify_return") else 0

    remaining = cfg["monthly_call_budget"] - db.calls_this_month(conn, now.strftime("%Y-%m"))
    account_left = client.searches_left()
    if account_left is not None:
        remaining = min(remaining, account_left)

    want = limit or cfg["pairs_per_run"]
    affordable = max(0, (remaining - verify_calls) // per_pair)
    n_pairs = min(want, affordable)

    run_id = conn.execute(
        "INSERT INTO runs(ts, calls_used, status) VALUES (?, 0, 'running')", (ts,)
    ).lastrowid
    if n_pairs == 0:
        note = f"monthly budget reached ({remaining} calls left)"
        conn.execute("UPDATE runs SET status='budget', note=? WHERE id=?", (note, run_id))
        conn.commit()
        log(note)
        return {"status": "budget", "calls": 0}

    since = (now - timedelta(days=cfg["stale_after_days"])).strftime("%Y-%m-%dT%H:%M:%SZ")
    pairs = choose_pairs(conn, date_grid(cfg), n_pairs, since)
    calls, errors, found_any, empties = 0, [], False, 0
    cheapest = {}  # cabin -> (itinerary, params, observation id)

    for depart, ret in pairs:
        for cabin, travel_class in cabins.items():
            params = base_params(cfg, depart, ret, travel_class)
            try:
                calls += 1
                results = client.search(params)
            except SerpApiError as e:
                errors.append(f"{cabin} {depart}/{ret}: {e}")
                log(f"error {cabin} {depart}->{ret}: {e}")
                continue
            if results.get("_empty"):
                empties += 1
                log(f"{cabin:16} {depart} -> {ret}: no flights (not on sale yet?)")
                continue

            ins = results.get("price_insights") or {}
            rng = ins.get("typical_price_range") or [None, None]
            conn.execute(
                "INSERT INTO insights VALUES (?,?,?,?,?,?,?,?,?)",
                (run_id, ts, cabin, depart, ret, ins.get("lowest_price"), ins.get("price_level"),
                 rng[0], rng[1] if len(rng) > 1 else None),
            )

            good = compliant(results, cfg)
            url = (results.get("search_metadata") or {}).get("google_flights_url")
            log(f"{cabin:16} {depart} -> {ret}: {len(good)} compliant"
                + (f", best ${good[0]['price']} {filters.summarize(good[0])['route']}" if good else ""))
            for i, it in enumerate(good[: cfg["keep_per_search"]]):
                s = filters.summarize(it)
                obs_id = conn.execute(
                    """INSERT INTO observations(run_id, ts, cabin, depart_date, return_date,
                           price_cad, route, airlines, flight_numbers, total_minutes, legroom,
                           search_url)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (run_id, ts, cabin, depart, ret, s["price"], s["route"], s["airlines"],
                     s["flight_numbers"], s["total_minutes"], s["legroom"], url),
                ).lastrowid
                found_any = True
                if i == 0 and (cabin not in cheapest or it["price"] < cheapest[cabin][0]["price"]):
                    cheapest[cabin] = (it, params, obs_id)

    # The first response only details the outbound leg; check the return leg of the best
    # itinerary per cabin too (same 24h / no-US rules), using its departure_token.
    if cfg.get("verify_return"):
        for cabin, (it, params, obs_id) in cheapest.items():
            token = it.get("departure_token")
            if not token:
                continue
            try:
                calls += 1
                results = client.search({**params, "departure_token": token})
            except SerpApiError as e:
                errors.append(f"return {cabin}: {e}")
                continue
            returns = compliant(results, cfg) if not results.get("_empty") else []
            if returns:
                r = filters.summarize(returns[0])
                conn.execute(
                    """UPDATE observations SET return_verified=1, return_route=?,
                           return_minutes=?, price_cad=? WHERE id=?""",
                    (r["route"], r["total_minutes"], r["price"], obs_id),
                )
                log(f"{cabin:16} return verified: ${r['price']} {r['route']}")
            else:
                conn.execute("UPDATE observations SET return_verified=0 WHERE id=?", (obs_id,))
                log(f"{cabin:16} no compliant return for the best outbound")

    if errors and not found_any:
        status = "error"
    elif errors:
        status = "partial"
    elif not found_any and empties:
        status = "not_on_sale"
    else:
        status = "ok"
    conn.execute(
        "UPDATE runs SET calls_used=?, status=?, note=? WHERE id=?",
        (calls, status, "; ".join(errors)[:1000] or None, run_id),
    )
    conn.commit()
    return {"status": status, "calls": calls}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true", help="fake API, scratch database")
    ap.add_argument("--simulate-days", type=int, default=1, help="with --dry-run: days of history to fake")
    ap.add_argument("--limit", type=int, help="date pairs to search this run")
    ap.add_argument("--db", type=Path, help="database path")
    ap.add_argument("--no-render", action="store_true")
    args = ap.parse_args(argv)

    cfg = load_config()
    if args.dry_run:
        from .fixtures import FixtureClient

        path = args.db or DRY_DB_FILE
        if path.resolve() == DB_FILE.resolve():
            print("refusing to overwrite the real database with fake data", file=sys.stderr)
            return 2
        path.unlink(missing_ok=True)
        conn = db.connect(path)
        start = datetime.now(timezone.utc) - timedelta(days=args.simulate_days - 1)
        for day in range(args.simulate_days):
            run(cfg, FixtureClient(day_index=day), conn, now=start + timedelta(days=day),
                limit=args.limit, log=print if args.simulate_days == 1 else (lambda *_: None))
        print(f"dry run: {args.simulate_days} day(s) simulated into {path}")
    else:
        load_env(ENV_FILE)
        key = os.environ.get("SERPAPI_KEY")
        if not key:
            print("SERPAPI_KEY is not set (put it in .env)", file=sys.stderr)
            return 2
        conn = db.connect(args.db or DB_FILE)
        result = run(cfg, SerpApiClient(key), conn, limit=args.limit)
        print(f"{datetime.now():%Y-%m-%d %H:%M} run {result['status']}, {result['calls']} API calls")

    if not args.no_render:
        site = Path(cfg.get("site_dir", "site"))
        site = site if site.is_absolute() else ROOT / site
        out = render.render(conn, cfg, out=site / ("dry-run.html" if args.dry_run else "index.html"))
        print(f"page written to {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
