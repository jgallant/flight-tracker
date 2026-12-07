"""Rules every itinerary must pass: allowed airlines, max total time, no US connection.

SerpApi's own filters (include_airlines, max_duration, exclude_conns) are applied too,
but they are re-checked here so a filter Google ignores can't let a bad itinerary in.
"""

from __future__ import annotations

from pathlib import Path

US_AIRPORTS_FILE = Path(__file__).with_name("us_airports.txt")


def load_us_airports(path: Path = US_AIRPORTS_FILE) -> frozenset:
    codes = set()
    for line in path.read_text().splitlines():
        line = line.split("#", 1)[0]
        codes.update(c.strip().upper() for c in line.split() if c.strip())
    return frozenset(codes)


US_AIRPORTS = load_us_airports()


def connection_airports(itinerary: dict) -> list:
    """IATA codes of every airport the traveller connects through."""
    codes = [l.get("id") for l in itinerary.get("layovers") or []]
    segments = itinerary.get("flights") or []
    # Also derive connections from the segments themselves, in case layovers is incomplete.
    codes += [s.get("arrival_airport", {}).get("id") for s in segments[:-1]]
    return sorted({c.upper() for c in codes if c})


def check_itinerary(itinerary: dict, airline_names, max_minutes: int, us_airports=US_AIRPORTS):
    """Return (True, "") if the itinerary is acceptable, else (False, reason)."""
    segments = itinerary.get("flights") or []
    if not segments:
        return False, "no segments"

    allowed = tuple(n.lower() for n in airline_names)
    for seg in segments:
        airline = (seg.get("airline") or "").strip()
        if not airline.lower().startswith(allowed):
            return False, f"segment flown by {airline or 'unknown airline'}"

    total = itinerary.get("total_duration")
    if not isinstance(total, (int, float)):
        total = sum(seg.get("duration") or 0 for seg in segments) + sum(
            l.get("duration") or 0 for l in itinerary.get("layovers") or []
        )
    if total > max_minutes:
        return False, f"total time {total // 60}h{total % 60:02d} over limit"

    us = [c for c in connection_airports(itinerary) if c in us_airports]
    if us:
        return False, f"connects in the US ({', '.join(us)})"

    if not isinstance(itinerary.get("price"), (int, float)):
        return False, "no price"
    return True, ""


def summarize(itinerary: dict) -> dict:
    """Flatten an itinerary into the fields stored in the database."""
    segments = itinerary["flights"]
    airports = [segments[0]["departure_airport"]["id"]] + [s["arrival_airport"]["id"] for s in segments]
    legroom = [s.get("legroom") for s in segments if s.get("legroom")]
    return {
        "price": itinerary["price"],
        "route": "–".join(airports),
        "airlines": ", ".join(sorted({s.get("airline", "") for s in segments})),
        "flight_numbers": ", ".join(s.get("flight_number", "") for s in segments),
        "total_minutes": itinerary.get("total_duration")
        or sum(s.get("duration") or 0 for s in segments),
        "legroom": " / ".join(legroom),
    }
