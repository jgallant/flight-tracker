"""SQLite storage for runs, fare observations and Google price insights."""

from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id          INTEGER PRIMARY KEY,
    ts          TEXT NOT NULL,          -- UTC ISO timestamp
    calls_used  INTEGER NOT NULL DEFAULT 0,
    status      TEXT NOT NULL,          -- ok | partial | not_on_sale | budget | error
    note        TEXT
);

CREATE TABLE IF NOT EXISTS observations (
    id              INTEGER PRIMARY KEY,
    run_id          INTEGER NOT NULL REFERENCES runs(id),
    ts              TEXT NOT NULL,
    cabin           TEXT NOT NULL,      -- economy | premium_economy
    depart_date     TEXT NOT NULL,
    return_date     TEXT NOT NULL,
    price_cad       INTEGER NOT NULL,   -- round-trip total
    route           TEXT NOT NULL,      -- outbound, e.g. YHZ–YYZ–HND
    airlines        TEXT,
    flight_numbers  TEXT,
    total_minutes   INTEGER,
    legroom         TEXT,
    return_verified INTEGER,            -- NULL = not checked, 1 = compliant return found, 0 = none
    return_route    TEXT,
    return_minutes  INTEGER,
    search_url      TEXT
);
CREATE INDEX IF NOT EXISTS obs_pair ON observations(cabin, depart_date, return_date, ts);

CREATE TABLE IF NOT EXISTS insights (
    run_id        INTEGER NOT NULL REFERENCES runs(id),
    ts            TEXT NOT NULL,
    cabin         TEXT NOT NULL,
    depart_date   TEXT NOT NULL,
    return_date   TEXT NOT NULL,
    lowest_price  INTEGER,
    price_level   TEXT,                 -- low | typical | high
    typical_low   INTEGER,
    typical_high  INTEGER
);

CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT);
"""


def connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def get_state(conn, key, default=None):
    row = conn.execute("SELECT value FROM state WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def set_state(conn, key, value):
    conn.execute(
        "INSERT INTO state(key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, str(value)),
    )


def calls_this_month(conn, month_prefix: str) -> int:
    row = conn.execute(
        "SELECT COALESCE(SUM(calls_used), 0) AS n FROM runs WHERE ts LIKE ?", (month_prefix + "%",)
    ).fetchone()
    return row["n"]


def latest_per_pair(conn, since_ts: str):
    """Cheapest compliant itinerary from the most recent run that searched each
    (cabin, depart, return) pair, for pairs searched since `since_ts`."""
    return conn.execute(
        """WITH last AS (
               SELECT cabin, depart_date, return_date, MAX(run_id) AS run_id
               FROM observations WHERE ts >= ?
               GROUP BY cabin, depart_date, return_date
           ),
           ranked AS (
               SELECT o.*, ROW_NUMBER() OVER (
                   PARTITION BY o.cabin, o.depart_date, o.return_date
                   ORDER BY o.price_cad) AS rn
               FROM observations o JOIN last l
                 ON o.cabin = l.cabin AND o.depart_date = l.depart_date
                AND o.return_date = l.return_date AND o.run_id = l.run_id
               WHERE COALESCE(o.return_verified, 1) = 1
           )
           SELECT * FROM ranked WHERE rn = 1 ORDER BY price_cad""",
        (since_ts,),
    ).fetchall()


def cheapest_recent_pair(conn, since_ts: str):
    """The (depart, return) pair with the lowest current compliant price, any cabin."""
    rows = latest_per_pair(conn, since_ts)
    return (rows[0]["depart_date"], rows[0]["return_date"]) if rows else None
