"""Build site/index.html from the database: headline cards, price history, best options."""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from . import db

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE = ROOT / "templates" / "index.html"
OUT = ROOT / "site" / "index.html"
CABIN_LABELS = {"economy": "Economy", "premium_economy": "Premium economy"}
MIN_HISTORY_DAYS = 14  # before this, "near all-time low" means little


def _best_known_by_day(conn, cabin: str, stale_days: int) -> dict:
    """For each day, the cheapest compliant fare known at end of day: each date pair's
    price from its most recent search, ignoring pairs not searched for `stale_days`."""
    rows = conn.execute(
        """SELECT run_id, ts, depart_date, return_date, MIN(price_cad) AS price
           FROM observations WHERE cabin = ? AND COALESCE(return_verified, 1) = 1
           GROUP BY run_id, depart_date, return_date ORDER BY ts""",
        (cabin,),
    ).fetchall()
    latest, by_day = {}, {}
    for r in rows:
        latest[(r["depart_date"], r["return_date"])] = (r["price"], r["ts"][:10])
        day = r["ts"][:10]
        cutoff = (date.fromisoformat(day) - timedelta(days=stale_days)).isoformat()
        live = [p for p, seen in latest.values() if seen >= cutoff]
        if live:
            by_day[day] = min(live)
    return by_day


def _typical_by_day(conn, cabin: str) -> dict:
    rows = conn.execute(
        """SELECT substr(ts, 1, 10) AS day, AVG(typical_low) AS lo, AVG(typical_high) AS hi
           FROM insights WHERE cabin = ? AND typical_low IS NOT NULL GROUP BY day""",
        (cabin,),
    ).fetchall()
    return {r["day"]: [round(r["lo"]), round(r["hi"])] for r in rows}


def _signal(price, atl, level, history_days, margin):
    if price is None:
        return {"tone": "none", "text": "No fares yet"}
    if level == "high":
        return {"tone": "bad", "text": "Wait — Google rates this high"}
    near_low = atl is not None and history_days >= MIN_HISTORY_DAYS and price <= atl * (1 + margin)
    if near_low or level == "low":
        why = "at/near all-time low" if near_low else "Google rates this low"
        return {"tone": "good", "text": f"Good time to book — {why}"}
    if history_days < MIN_HISTORY_DAYS:
        return {"tone": "neutral", "text": f"Building history ({history_days} of {MIN_HISTORY_DAYS} days)"}
    return {"tone": "neutral", "text": "Typical — keep watching"}


def build_data(conn, cfg: dict, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    stale = cfg["stale_after_days"]
    since = (now - timedelta(days=stale)).strftime("%Y-%m-%dT%H:%M:%SZ")
    current = db.latest_per_pair(conn, since)

    cabins, series = [], {}
    for cabin in cfg["cabins"]:
        daily = _best_known_by_day(conn, cabin, stale)
        series[cabin] = {"best": daily, "typical": _typical_by_day(conn, cabin)}
        rows = [r for r in current if r["cabin"] == cabin]
        best = dict(rows[0]) if rows else None
        atl_row = conn.execute(
            """SELECT price_cad, depart_date, return_date, substr(ts,1,10) AS day FROM observations
               WHERE cabin = ? AND COALESCE(return_verified, 1) = 1 ORDER BY price_cad, ts LIMIT 1""",
            (cabin,),
        ).fetchone()
        insight = None
        if best:
            insight = conn.execute(
                """SELECT price_level, typical_low, typical_high FROM insights
                   WHERE cabin=? AND depart_date=? AND return_date=? ORDER BY ts DESC LIMIT 1""",
                (cabin, best["depart_date"], best["return_date"]),
            ).fetchone()
        days = sorted(daily)
        week_ago = None
        if days:
            target = (date.fromisoformat(days[-1]) - timedelta(days=7)).isoformat()
            older = [d for d in days if d <= target]
            week_ago = daily[older[-1]] if older else None
        price = best["price_cad"] if best else None
        level = insight["price_level"] if insight else None
        cabins.append({
            "key": cabin,
            "label": CABIN_LABELS.get(cabin, cabin),
            "best": best,
            "atl": dict(atl_row) if atl_row else None,
            "level": level,
            "typical": [insight["typical_low"], insight["typical_high"]] if insight else None,
            "change7": (price - week_ago) if (price is not None and week_ago is not None) else None,
            "history_days": len(days),
            "signal": _signal(price, atl_row["price_cad"] if atl_row else None, level,
                              len(days), cfg["good_deal_margin"]),
        })

    pairs = defaultdict(dict)
    for r in current:
        pairs[(r["depart_date"], r["return_date"])][r["cabin"]] = dict(r)
    table = sorted(
        ({"depart": d, "return": rt, **{c: v for c, v in by.items()}} for (d, rt), by in pairs.items()),
        key=lambda row: min(v["price_cad"] for k, v in row.items() if isinstance(v, dict)),
    )[:20]

    month = now.strftime("%Y-%m")
    last_run = conn.execute("SELECT * FROM runs ORDER BY id DESC LIMIT 1").fetchone()
    first = conn.execute("SELECT MIN(ts) AS ts FROM runs").fetchone()["ts"]
    return {
        "generated": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "route": {"origin": cfg["origin"], "destinations": cfg["destinations"],
                  "airlines": list(cfg["airlines"].values()),
                  "window": [cfg["depart_from"], cfg["depart_to"]],
                  "trip_lengths": cfg["trip_lengths_days"],
                  "max_hours": cfg["max_total_minutes"] // 60},
        "cabins": cabins,
        "series": series,
        "table": table,
        "runs": {
            "last": dict(last_run) if last_run else None,
            "first_ts": first,
            "calls_month": db.calls_this_month(conn, month),
            "budget": cfg["monthly_call_budget"],
            "pairs_tracked": len(pairs),
        },
    }


def render(conn, cfg: dict, out: Path = OUT, now: datetime | None = None) -> Path:
    data = build_data(conn, cfg, now)
    blob = json.dumps(data, default=str).replace("</", "<\\/")
    html = TEMPLATE.read_text().replace("/*__DATA__*/null", blob)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp")
    tmp.write_text(html)
    tmp.replace(out)  # atomic, so the web server never serves a half-written page
    return out
