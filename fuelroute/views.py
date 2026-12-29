from decimal import Decimal
from time import perf_counter
from urllib.parse import urlencode

from django.conf import settings
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import render
from django.urls import path, reverse
from django.views.decorators.http import require_GET

from .catalog import resolve, stations
from .planner import CAPACITY, CORRIDOR_MILES, MPG, RANGE_MILES, InsufficientCoverage
from .planner import find_candidates, money, optimize, origin_price
from .routing import RouteNotFound, RoutingError, get_route


def error(code, message, status, **details):
    return JsonResponse({"error": {"code": code, "message": message, **details}}, status=status)


def point(coordinates, **properties):
    return {"type": "Feature", "geometry": {"type": "Point", "coordinates": coordinates},
            "properties": properties}


@require_GET
def plan(request):
    started = perf_counter()
    try:
        start = resolve(request.GET.get("start"))
        finish = resolve(request.GET.get("finish"))
    except ValueError as exc:
        return error("invalid_location", str(exc), 400)
    except (OSError, UnicodeError, KeyError):
        return error("location_catalog_unavailable", "The place catalog could not be loaded.", 503)

    try:
        inventory, coverage = stations()
    except (OSError, UnicodeError, ValueError):
        return error("fuel_catalog_unavailable", "Configure a valid fuel price CSV on the server.", 503)

    try:
        route = get_route(start.coordinates, finish.coordinates)
    except RouteNotFound as exc:
        return error("route_not_found", str(exc), 422)
    except RoutingError as exc:
        return error("routing_unavailable", str(exc), 502)

    # Si el viaje entra en el tanque inicial, podemos saltear la búsqueda de estaciones.
    candidates = find_candidates(route, inventory) if route.distance_miles > RANGE_MILES else []
    try:
        purchases = optimize(candidates, route.distance_miles)
    except InsufficientCoverage as exc:
        return error("insufficient_fuel_coverage", str(exc), 422,
                     gap_start_mile=exc.start_mile, gap_end_mile=exc.end_mile)

    stops = []
    for purchase in purchases:
        candidate = purchase.candidate
        station = candidate.station
        stops.append({
            "station_id": station.identifier,
            "name": station.name,
            "address": station.address,
            "city": station.place.name,
            "state": station.place.state,
            "coordinates": station.place.coordinates,
            "route_mile": round(candidate.mile, 2),
            "city_center_offset_miles": round(candidate.offset, 2),
            "price_per_gallon_usd": float(station.price),
            "gallons": round(float(purchase.gallons), 4),
            "cost_usd": str(purchase.cost),
        })
    # Mostramos por separado cuánto se paga en el camino y cuánto cuesta toda
    # la nafta consumida, incluida la que ya estaba en el tanque al salir.
    gallons_used = Decimal(str(route.distance_miles)) / MPG
    reference = origin_price(start, inventory)
    starting_fuel_cost = money(min(CAPACITY, gallons_used) * reference.price)
    fuel_spend = sum((purchase.cost for purchase in purchases), Decimal("0.00"))
    start_label = f"{start.name}, {start.state}"
    finish_label = f"{finish.name}, {finish.state}"
    # El mapa usa este mismo GeoJSON para dibujar la línea y los marcadores.
    features = [{"type": "Feature", "geometry": {"type": "LineString", "coordinates": route.coordinates},
                 "properties": {"kind": "route"}}]
    features.extend([point(route.coordinates[0], kind="start", label=start_label),
                     point(route.coordinates[-1], kind="finish", label=finish_label)])
    features.extend(point(stop["coordinates"], kind="fuel", stop_number=index, **{
        key: value for key, value in stop.items() if key != "coordinates"
    }) for index, stop in enumerate(stops, start=1))

    map_query = urlencode({"start": request.GET["start"], "finish": request.GET["finish"]})
    response = JsonResponse({
        "start": start_label,
        "finish": finish_label,
        "distance_miles": round(route.distance_miles, 2),
        "duration_minutes": round(route.duration_seconds / 60, 1),
        "fuel": {
            "mpg": float(MPG),
            "max_range_miles": RANGE_MILES,
            "starting_gallons": float(CAPACITY),
            "gallons_used": round(float(gallons_used), 4),
            "total_spent_en_route_usd": str(fuel_spend),
            "estimated_total_fuel_cost_usd": str(starting_fuel_cost + fuel_spend),
            "estimated_starting_fuel_used_cost_usd": str(starting_fuel_cost),
            "starting_fuel_price_reference": {"city": reference.place.name, "state": reference.place.state,
                                               "price_per_gallon_usd": float(reference.price)},
            "stops": stops,
        },
        "map_url": f"{reverse('map')}?{map_query}",
        "map": {"type": "FeatureCollection", "features": features},
        "station_location_precision": "census_city_center",
        "station_corridor_miles": CORRIDOR_MILES,
        "station_access_detours_included": False,
        "catalog": coverage,
        "attribution": {"routing": "OSRM / FOSSGIS", "road_data": "© OpenStreetMap contributors",
                        "coordinates": "U.S. Census Bureau Gazetteer Files"},
    }, json_dumps_params={"separators": (",", ":")})
    response["Server-Timing"] = f"plan;dur={(perf_counter() - started) * 1000:.1f}"
    return response


@require_GET
def map_view(request):
    return render(request, "map.html")


MAP_ASSETS = {
    "basemap.geojson": "application/geo+json",
    "leaflet.css": "text/css",
    "leaflet.js": "text/javascript",
    "images/layers.png": "image/png",
    "images/layers-2x.png": "image/png",
    "images/marker-icon.png": "image/png",
    "images/marker-icon-2x.png": "image/png",
    "images/marker-shadow.png": "image/png",
}


@require_GET
def map_asset(request, filename):
    # El cliente recibe sólo los archivos del mapa que están versionados acá.
    if filename not in MAP_ASSETS:
        raise Http404
    asset = settings.BASE_DIR / "map_assets" / filename
    response = FileResponse(asset.open("rb"), content_type=MAP_ASSETS[filename])
    response["Cache-Control"] = "public, max-age=3600"
    return response


urlpatterns = [
    path("", map_view, name="map"),
    path("api/v1/plan/", plan, name="plan"),
    path("map-assets/<path:filename>", map_asset, name="map-asset"),
]
