# Fuel Route Planner

Django 6.1.4 API for driving routes and cost-optimized fuel purchases in the United States. It returns GeoJSON, an interactive map, fuel stops in driving order, cash spent at those stops, and estimated total fuel cost.

## Run locally

Use Python 3.12 or newer. Create a virtual environment and install the pinned dependency.

```sh
python -m venv .venv
# PowerShell
.\.venv\Scripts\Activate.ps1
# Bash
# source .venv/bin/activate
python -m pip install -r requirements.txt
```

Copy the original assessment CSV to `data/fuel-prices-for-be-assessment.csv`, or set `FUEL_PRICES_CSV` to its path. The assessment input is distributed separately. The Census place catalog is included. No geocoding key or database setup is required.

Run `python manage.py runserver`. Open [the local planner](http://127.0.0.1:8000/) or import [the Postman collection](Fuel-Route.postman_collection.json) to exercise a multistop trip, a short trip, and a validation error.

## API

```sh
curl --get http://127.0.0.1:8000/api/v1/plan/ --data-urlencode "start=Los Angeles, CA" --data-urlencode "finish=Dallas, TX"
```

Use `City, ST` for both endpoints. The `map` field is a GeoJSON FeatureCollection. The `map_url` field opens the interactive view. `fuel.stops` lists names, CSV addresses, estimated map coordinates, route mileage, unit prices, gallons and costs. `fuel.total_spent_en_route_usd` is the cash paid along the route. `fuel.estimated_total_fuel_cost_usd` adds the value of starting fuel consumed. Purchase costs are rounded to cents before summing. Totals are returned as USD decimal strings.

Invalid locations return HTTP 400. Unroutable pairs and gaps that exceed the fuel range return HTTP 422. Provider issues return HTTP 502. Missing or invalid local data returns HTTP 503.

## Design

- Origin and destination resolve locally using Census place coordinates. The fuel CSV has street addresses but no coordinates. The importer keeps the lowest-priced row per uniquely matched city and reports unmatched and invalid rows. Fuel markers represent Census city centers and the response retains each selected truck stop's street address.
- One OSRM Directions request returns route geometry, length and segment distances on a cache miss. Routes are cached for one hour. The public service is limited to one outbound request per second per app process. The browser loads the Natural Earth vector basemap and Leaflet from Django. Set `OSRM_BASE_URL` to a dedicated OSRM instance for production.
- A spatial grid limits station projection to nearby cells. A city center can become a candidate when its projection is within five miles of the route. OSRM edge distances give candidates their mile markers.
- The vehicle starts with 50 gallons, gets 10 mpg and can cover up to 500 miles per tank. A greedy pass buys enough to reach the next cheaper candidate if it is in range. Otherwise it fills the tank or buys only enough to reach the destination. A monotonic stack finds the next cheaper candidate in a single pass. Extra gallons before reachable cheaper fuel would cost more. When cheaper fuel is out of reach, buying earlier is at least as cheap as buying at the intervening stops. This minimizes purchases on the fixed route under the model. Starting fuel used is valued at the price in the nearest priced city.
- Station access detours and live prices are outside the model. The range limit uses base-route miles and the marker locates the city. Use the CSV address to locate the actual pump.

Run `python manage.py test` for offline tests of the optimizer, range boundary, gap handling, input validation and response contract. `Server-Timing` reports elapsed server time.

## Sources

- [Django downloads](https://www.djangoproject.com/download/)
- [OSRM API documentation](https://project-osrm.org/docs/v5.24.0/api/)
- [FOSSGIS routing service and usage policy](https://routing.openstreetmap.de/about.html)
- [2026 U.S. Census Gazetteer Files](https://www.census.gov/geographies/reference-files/2026/geo/gazetter-file.html)
- [OpenStreetMap attribution](https://www.openstreetmap.org/copyright)
- [Natural Earth](https://www.naturalearthdata.com/) provides the public-domain country, state and lake geometry.
- [Leaflet](https://leafletjs.com/) 1.9.4 renders the map. Its license is included in `map_assets/LEAFLET-LICENSE.txt`.
