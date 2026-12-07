# Halifax → Tokyo fare tracker

Tracks round-trip fares from Halifax (YHZ) to Tokyo (HND/NRT) for fall 2027 and builds a web page showing price history and whether now looks like a good time to book.

Itineraries are kept only if they meet every rule:
- All segments are flown by **Air Canada** (including Express and Rouge) or **WestJet**.
- Total travel time, layovers included, is **24 hours or less**.
- There are **no US connections**.

Economy and premium economy are tracked side by side, so you can see what the extra legroom costs.

Fares come from Google Flights through [SerpApi](https://serpapi.com/google-flights-api). History is stored in SQLite (`fares.db`). The page is a single static file (`site/index.html`), rebuilt after each run. It uses only the Python standard library, so there's nothing to `pip install`. Python 3.9+ is required.

## Setup (Ubuntu server)

```sh
sudo git clone <this repo> /opt/flight-tracker      # or copy the folder there
cd /opt/flight-tracker
cp .env.example .env && chmod 600 .env              # paste your SerpApi key
python3 -m tracker.fetch --dry-run                  # fake data, no API calls -> site/dry-run.html
python3 -m tracker.fetch --limit 1                  # real run, ~3 API calls
```

### Schedule it (cron)

`crontab -e` as the user that owns `/opt/flight-tracker`:

```cron
17 7 * * * cd /opt/flight-tracker && /usr/bin/python3 -m tracker.fetch >> fetch.log 2>&1
```

### Serve the page (nginx)

```nginx
server {
    listen 80;
    server_name flights.lan;          # or your server's name/IP
    root /opt/flight-tracker/site;
    index index.html;
    location = /dry-run.html { return 404; }
}
```

The nginx user needs read access to `/opt/flight-tracker/site` (`chmod o+rx /opt/flight-tracker /opt/flight-tracker/site`). Alternatively, set `"site_dir": "/var/www/flights"` in `config.json`.

Avoid exposing the page to the internet. It holds nothing secret, but there's no reason for anyone else to see it. Keep it on your LAN or behind your VPN.

## How it works

Each run does the following:
1. **Picks date pairs.** It takes the departure window and trip lengths from `config.json` (default: Sep 15–Oct 31 2027, every 3rd day, 12/14/16-night trips, 48 pairs). It always re-checks the pair that's currently cheapest, then moves round-robin through the rest. With 2 pairs per run, every pair gets refreshed about every 3–4 weeks.
2. **Searches each pair in both cabins.** It asks SerpApi for AC/WS only, with a 24h maximum and the big US hubs excluded. Every result is then **re-checked locally** (`tracker/filters.py`) against the airline, the 24h limit and a full US-airport list. A filter Google ignores therefore can't slip a bad itinerary through.
3. **Checks the return leg.** The first response only details the outbound flights. For the cheapest itinerary in each cabin, one more call fetches the return options. The best compliant return is recorded, and so is its exact round-trip price. If no compliant return exists, that fare is dropped from the "best price" figures.
4. **Stores Google's price insights.** These are Google's own "low / typical / high" rating and typical price range for the dates.
5. **Rebuilds the page.**

### Buy signal (per cabin)

- **Good time to book**: the current best fare is within 5% of the all-time low (once there are 14+ days of history), or Google rates it *low*.
- **Wait**: Google rates it *high*.
- **Typical / Building history**: anything else.

## API budget

| Setting (`config.json`) | Default | Effect |
|---|---|---|
| `pairs_per_run` | 2 | 2 pairs × 2 cabins + 2 return checks = **6 calls/run** |
| `monthly_call_budget` | 240 | Runs stop calling the API once this month's total is reached |

One run a day uses about 180 calls a month. SerpApi's free plan allows 250 searches a month. Each run also checks your remaining SerpApi quota, which is a free call. If you're on a paid plan, raise `pairs_per_run` and `monthly_call_budget` to cover the grid faster.

## Things to know

- **Fall 2027 isn't on sale yet.** Air Canada and WestJet open bookings about 330–355 days out. Until then, runs log `not_on_sale` and the page says so. September dates should appear around October–November 2026, and late-October dates by about December 2026.
- **Legroom seats aren't priced.** Paid extra-legroom seats (AC Preferred, WestJet Extended Comfort) aren't in any search API. The economy fares here exclude them. Premium economy is the cabin that guarantees more legroom, and the page charts what upgrading costs. The `Legroom` field shows seat pitch where Google provides it.
- **Prices** are per person in CAD and include taxes, as shown on Google Flights.

## Development

```sh
python3 -m unittest discover -s tests -t .           # filters + end-to-end against fake data
python3 -m tracker.fetch --dry-run --simulate-days 45 # 45 days of fake history -> site/dry-run.html
```

| File | Purpose |
|---|---|
| `tracker/fetch.py` | Cron entry point: budget, date rotation, searches, return check |
| `tracker/filters.py` | Airline / 24h / no-US rules (`tracker/us_airports.txt`) |
| `tracker/serpapi_client.py` | SerpApi HTTP client with retries |
| `tracker/db.py` | SQLite schema and queries |
| `tracker/render.py` + `templates/index.html` | The web page |
| `tracker/fixtures.py` | Fake SerpApi responses for dry runs and tests |
