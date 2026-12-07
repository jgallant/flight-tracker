import unittest

from tracker import filters

NAMES = ["Air Canada", "WestJet"]


def seg(dep, arr, airline, minutes):
    return {"departure_airport": {"id": dep}, "arrival_airport": {"id": arr},
            "airline": airline, "flight_number": "XX 1", "duration": minutes}


def itin(segments, layovers, price=1500):
    total = sum(s["duration"] for s in segments) + sum(d for _, d in layovers)
    return {"flights": segments, "layovers": [{"id": c, "duration": d} for c, d in layovers],
            "total_duration": total, "price": price}


class CheckItinerary(unittest.TestCase):
    def check(self, it):
        return filters.check_itinerary(it, NAMES, 1440)

    def test_valid_air_canada_via_toronto(self):
        it = itin([seg("YHZ", "YYZ", "Air Canada", 135), seg("YYZ", "HND", "Air Canada", 805)], [("YYZ", 150)])
        self.assertEqual(self.check(it), (True, ""))

    def test_valid_westjet_via_calgary(self):
        it = itin([seg("YHZ", "YYC", "WestJet", 330), seg("YYC", "NRT", "WestJet", 640)], [("YYC", 180)])
        self.assertTrue(self.check(it)[0])

    def test_air_canada_express_and_rouge_allowed(self):
        it = itin([seg("YHZ", "YUL", "Air Canada Express", 100), seg("YUL", "HND", "Air Canada Rouge", 800)], [("YUL", 120)])
        self.assertTrue(self.check(it)[0])

    def test_us_layover_rejected(self):
        it = itin([seg("YHZ", "ORD", "Air Canada", 180), seg("ORD", "HND", "Air Canada", 780)], [("ORD", 120)])
        ok, why = self.check(it)
        self.assertFalse(ok)
        self.assertIn("ORD", why)

    def test_us_connection_found_from_segments_when_layovers_missing(self):
        it = itin([seg("YHZ", "SEA", "Air Canada", 400), seg("SEA", "HND", "Air Canada", 600)], [])
        it["layovers"] = []
        self.assertFalse(self.check(it)[0])

    def test_over_24_hours_rejected(self):
        it = itin([seg("YHZ", "YUL", "Air Canada", 105), seg("YUL", "HND", "Air Canada", 820)], [("YUL", 600)])
        self.assertEqual(it["total_duration"], 1525)
        ok, why = self.check(it)
        self.assertFalse(ok)
        self.assertIn("over limit", why)

    def test_exactly_24_hours_allowed(self):
        it = itin([seg("YHZ", "YYZ", "Air Canada", 140), seg("YYZ", "HND", "Air Canada", 800)], [("YYZ", 500)])
        self.assertEqual(it["total_duration"], 1440)
        self.assertTrue(self.check(it)[0])

    def test_codeshare_operated_by_other_airline_rejected(self):
        it = itin([seg("YHZ", "YYZ", "Air Canada", 135), seg("YYZ", "NRT", "ANA", 790)], [("YYZ", 150)])
        ok, why = self.check(it)
        self.assertFalse(ok)
        self.assertIn("ANA", why)

    def test_united_rejected(self):
        it = itin([seg("YHZ", "EWR", "United", 140), seg("EWR", "NRT", "United", 845)], [("EWR", 125)])
        self.assertFalse(self.check(it)[0])

    def test_missing_price_rejected(self):
        it = itin([seg("YHZ", "YYZ", "Air Canada", 135), seg("YYZ", "HND", "Air Canada", 805)], [("YYZ", 150)])
        del it["price"]
        self.assertFalse(self.check(it)[0])

    def test_us_list_covers_hubs_and_skips_canada(self):
        for code in ("SEA", "SFO", "LAX", "ORD", "JFK", "HNL", "ANC", "DTW"):
            self.assertIn(code, filters.US_AIRPORTS)
        for code in ("YYZ", "YUL", "YVR", "YYC", "YHZ", "HND", "NRT"):
            self.assertNotIn(code, filters.US_AIRPORTS)


if __name__ == "__main__":
    unittest.main()
