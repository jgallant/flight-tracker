"""Minimal SerpApi Google Flights client (standard library only)."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request

SEARCH_URL = "https://serpapi.com/search.json"
ACCOUNT_URL = "https://serpapi.com/account.json"
NO_RESULTS_MARKER = "hasn't returned any results"


class SerpApiError(RuntimeError):
    pass


class SerpApiClient:
    def __init__(self, api_key: str, timeout: int = 90, retries: int = 3):
        self.api_key = api_key
        self.timeout = timeout
        self.retries = retries

    def _get(self, url: str, params: dict) -> dict:
        query = urllib.parse.urlencode({**params, "api_key": self.api_key})
        last_err = None
        for attempt in range(self.retries):
            try:
                with urllib.request.urlopen(f"{url}?{query}", timeout=self.timeout) as resp:
                    return json.load(resp)
            except urllib.error.HTTPError as e:
                body = e.read().decode("utf-8", "replace")
                try:
                    data = json.loads(body)
                except ValueError:
                    data = {"error": body[:300]}
                if e.code in (429, 500, 502, 503, 504) and attempt + 1 < self.retries:
                    last_err = data.get("error", str(e))
                    time.sleep(5 * (attempt + 1))
                    continue
                return data  # 4xx with a JSON error body: let the caller interpret it
            except (urllib.error.URLError, TimeoutError) as e:
                last_err = str(e)
                time.sleep(5 * (attempt + 1))
        raise SerpApiError(f"request failed after {self.retries} attempts: {last_err}")

    def search(self, params: dict) -> dict:
        """Run one google_flights search. Returns the JSON, with "_empty": True when
        Google has no flights for the query (e.g. dates not on sale yet)."""
        data = self._get(SEARCH_URL, {"engine": "google_flights", **params})
        err = data.get("error")
        if err:
            if NO_RESULTS_MARKER in err:
                return {**data, "_empty": True}
            raise SerpApiError(err)
        return data

    def searches_left(self) -> int | None:
        """Searches remaining on the SerpApi plan this month (free call), or None."""
        try:
            data = self._get(ACCOUNT_URL, {})
        except SerpApiError:
            return None
        left = data.get("total_searches_left", data.get("plan_searches_left"))
        return int(left) if isinstance(left, (int, float)) else None
