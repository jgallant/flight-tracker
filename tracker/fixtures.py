"""Fake SerpApi client for --dry-run: returns realistic google_flights responses
without spending API calls. Prices vary by date pair, cabin and simulated day."""

from __future__ import annotations

import hashlib


def _seg(dep, arr, airline, number, minutes, legroom="31 in"):
    return {
        "departure_airport": {"id": dep, "name": dep, "time": "2027-09-15 07:00"},
        "arrival_airport": {"id": arr, "name": arr, "time": "2027-09-15 10:00"},
        "duration": minutes,
        "airline": airline,
        "flight_number": number,
        "legroom": legroom,
        "travel_class": "Economy",
    }


def _itin(segments, layovers, price, token):
    total = sum(s["duration"] for s in segments) + sum(l["duration"] for l in layovers)
    return {
        "flights": segments,
        "layovers": layovers,
        "total_duration": total,
        "price": price,
        "type": "Round trip",
        "departure_token": token,
    }


def _lay(code, minutes):
    return {"id": code, "name": code, "duration": minutes}


class FixtureClient:
    def __init__(self, day_index: int = 0, not_on_sale: bool = False):
        self.day_index = day_index  # lets --simulate-days produce a price history
        self.not_on_sale = not_on_sale
        self.calls = 0

    def _wiggle(self, *parts) -> float:
        h = int(hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest(), 16)
        return (h % 1000) / 1000.0  # 0..1, deterministic

    def searches_left(self):
        return 250

    def search(self, params: dict) -> dict:
        self.calls += 1
        if self.not_on_sale:
            return {"error": "Google Flights hasn't returned any results for this query.", "_empty": True}

        pe = str(params.get("travel_class")) == "2"
        leg = "31 in" if not pe else "38 in"
        base = 2900 if pe else 1650
        # Slow downward drift with noise, so the simulated history has a trend.
        trend = -4 * self.day_index + 120 * self._wiggle(self.day_index, pe)
        pair = 300 * self._wiggle(params.get("outbound_date"), params.get("return_date"), pe)
        price = int(base + pair + trend)
        meta = {"google_flights_url": "https://www.google.com/travel/flights?hl=en"}

        if params.get("departure_token"):  # return-leg selection
            return {
                "search_metadata": meta,
                "best_flights": [
                    _itin([_seg("HND", "YYZ", "Air Canada", "AC 2", 750, leg),
                           _seg("YYZ", "YHZ", "Air Canada", "AC 610", 120, leg)],
                          [_lay("YYZ", 110)], price, None),
                ],
                "other_flights": [
                    _itin([_seg("HND", "SEA", "Delta", "DL 166", 560),
                           _seg("SEA", "YHZ", "Delta", "DL 900", 330)],
                          [_lay("SEA", 120)], price - 150, None),
                ],
            }

        return {
            "search_metadata": meta,
            "best_flights": [
                _itin([_seg("YHZ", "YYZ", "Air Canada", "AC 605", 135, leg),
                       _seg("YYZ", "HND", "Air Canada", "AC 1", 805, leg)],
                      [_lay("YYZ", 150)], price, "tok-ac-yyz"),
                _itin([_seg("YHZ", "YYC", "WestJet", "WS 251", 330, leg),
                       _seg("YYC", "NRT", "WestJet", "WS 80", 640, leg)],
                      [_lay("YYC", 180)], price + 85, "tok-ws-yyc"),
            ],
            "other_flights": [
                _itin([_seg("YHZ", "YUL", "Air Canada", "AC 663", 105, leg),
                       _seg("YUL", "HND", "Air Canada", "AC 5", 820, leg)],
                      [_lay("YUL", 1210)], price - 120, "tok-ac-yul-long"),   # >24h, rejected
                _itin([_seg("YHZ", "EWR", "United", "UA 4310", 140),
                       _seg("EWR", "NRT", "United", "UA 79", 845)],
                      [_lay("EWR", 125)], price - 260, "tok-ua-ewr"),          # US + United, rejected
            ],
            "price_insights": {
                "lowest_price": price,
                "price_level": "low" if self.day_index > 20 else "typical",
                "typical_price_range": [base - 50, base + 450],
            },
        }
