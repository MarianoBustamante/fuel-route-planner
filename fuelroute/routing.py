import hashlib
import json
import time
from dataclasses import dataclass
from threading import Lock
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from django.conf import settings
from django.core.cache import cache


class RoutingError(Exception):
    pass


class RouteNotFound(RoutingError):
    pass


@dataclass(frozen=True)
class Route:
    coordinates: list
    edge_miles: list
    distance_miles: float
    duration_seconds: float


_request_lock = Lock()
_last_request = 0.0
METERS_PER_MILE = 1609.344


def get_route(start, finish):
    global _last_request
    coordinates = ";".join(f"{lon:.6f},{lat:.6f}" for lon, lat in (start, finish))
    # Pedimos la geometría completa y las distancias por segmento en la misma
    # consulta. Una ruta en caché se devuelve sin consultar de nuevo a OSRM.
    query = urlencode({"geometries": "geojson", "overview": "full", "annotations": "distance",
                       "generate_hints": "false", "radiuses": "5000;5000"})
    url = f"{settings.OSRM_BASE_URL}/route/v1/driving/{coordinates}?{query}"
    key = "route:" + hashlib.sha256(url.encode()).hexdigest()
    result = cache.get(key)
    if result is not None:
        return result

    with _request_lock:
        # Otro pedido pudo haber guardado la ruta mientras esperábamos el bloqueo.
        # Si todavía falta, dejamos pasar al menos un segundo entre consultas del proceso.
        result = cache.get(key)
        if result is not None:
            return result
        time.sleep(max(0.0, 1.0 - (time.monotonic() - _last_request)))
        request = Request(url, headers={"User-Agent": "FuelRouteAssessment/1.0", "Accept": "application/json"})
        try:
            _last_request = time.monotonic()
            with urlopen(request, timeout=10) as response:
                payload = json.load(response)
        except HTTPError as exc:
            if exc.code == 400:
                try:
                    if json.load(exc).get("code") in {"NoRoute", "NoSegment"}:
                        raise RouteNotFound("No drivable route was found between these locations.") from exc
                except (ValueError, AttributeError):
                    pass
            raise RoutingError(f"The routing provider returned HTTP {exc.code}.") from exc
        except (URLError, TimeoutError, OSError, ValueError) as exc:
            raise RoutingError("The routing provider is temporarily unavailable.") from exc

        if payload.get("code") in {"NoRoute", "NoSegment"}:
            raise RouteNotFound("No drivable route was found between these locations.")
        try:
            route = payload["routes"][0]
            # OSRM usa metros; el planificador trabaja en millas para aplicar la autonomía.
            result = Route(
                route["geometry"]["coordinates"],
                [distance / METERS_PER_MILE for leg in route["legs"] for distance in leg["annotation"]["distance"]],
                route["distance"] / METERS_PER_MILE,
                route["duration"],
            )
        except (KeyError, IndexError, TypeError) as exc:
            raise RoutingError("The routing provider returned an unexpected response.") from exc
        cache.set(key, result, timeout=3600)
        return result
