from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from math import cos, floor, radians, remainder

MPG = Decimal("10")
CAPACITY = Decimal("50")
RANGE_MILES = float(MPG * CAPACITY)
CORRIDOR_MILES = 5.0
GRID_DEGREES = 0.25
MILES_PER_DEGREE = 69.0934
EPSILON = Decimal("0.000000001")


class InsufficientCoverage(Exception):
    def __init__(self, start_mile, end_mile):
        self.start_mile = round(start_mile, 2)
        self.end_mile = round(end_mile, 2)
        super().__init__("The supplied price catalog cannot cover a gap within the 500-mile range.")


@dataclass(frozen=True)
class Candidate:
    station: object
    mile: float
    offset: float


@dataclass(frozen=True)
class Purchase:
    candidate: Candidate
    gallons: Decimal

    @property
    def cost(self):
        return money(self.gallons * self.candidate.station.price)


def money(value):
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def measure(start, finish):
    scale = MILES_PER_DEGREE * cos(radians((start[1] + finish[1]) / 2))
    return (remainder(finish[0] - start[0], 360) * scale,
            (finish[1] - start[1]) * MILES_PER_DEGREE)


def find_candidates(route, stations):
    if route.distance_miles <= 0:
        return []
    # Agrupamos las estaciones por celdas para revisar sólo las cercanas a cada
    # segmento. Así evitamos cruzar todos los segmentos con todo el catálogo.
    grid = defaultdict(list)
    for station in stations:
        lon, lat = station.place.coordinates
        grid[floor(lon / GRID_DEGREES), floor(lat / GRID_DEGREES)].append(station)

    segments = list(zip(route.coordinates, route.coordinates[1:]))
    edge_miles = route.edge_miles
    if len(edge_miles) != len(segments):
        # Si las distancias no coinciden con la geometría, repartimos el total
        # de OSRM en proporción a la longitud aproximada de cada segmento.
        edge_miles = [(dx ** 2 + dy ** 2) ** 0.5 for dx, dy in (measure(a, b) for a, b in segments)]
    total = sum(edge_miles)
    if total <= 0:
        return []
    distance_scale = route.distance_miles / total
    closest = {}
    mile = 0.0

    for (start, finish), edge_distance in zip(segments, edge_miles):
        length = edge_distance * distance_scale
        dx, dy = measure(start, finish)
        length_squared = dx * dx + dy * dy
        if length_squared > 0:
            lat_padding = CORRIDOR_MILES / MILES_PER_DEGREE
            lon_padding = lat_padding / max(0.01, cos(radians(max(abs(start[1]), abs(finish[1])) + lat_padding)))
            end_lon = start[0] + remainder(finish[0] - start[0], 360)
            for x in range(floor((min(start[0], end_lon) - lon_padding) / GRID_DEGREES),
                           floor((max(start[0], end_lon) + lon_padding) / GRID_DEGREES) + 1):
                wrapped_x = (x + 720) % 1440 - 720
                for y in range(floor((min(start[1], finish[1]) - lat_padding) / GRID_DEGREES),
                               floor((max(start[1], finish[1]) + lat_padding) / GRID_DEGREES) + 1):
                    for station in grid.get((wrapped_x, y), ()):
                        sx, sy = measure(start, station.place.coordinates)
                        # La proyección nos da la altura de la estación en la ruta.
                        # El desvío real hasta el surtidor queda fuera de este cálculo.
                        fraction = max(0.0, min(1.0, (sx * dx + sy * dy) / length_squared))
                        offset = ((sx - dx * fraction) ** 2 + (sy - dy * fraction) ** 2) ** 0.5
                        previous = closest.get(station)
                        if offset <= CORRIDOR_MILES and (previous is None or offset < previous.offset):
                            closest[station] = Candidate(station, mile + length * fraction, offset)
        mile += length

    return sorted((item for item in closest.values() if 0 <= item.mile < route.distance_miles),
                  key=lambda item: (item.mile, item.station.price, item.station.identifier))


def optimize(candidates, distance_miles):
    positions = [Decimal(str(candidate.mile)) for candidate in candidates]
    destination = Decimal(str(distance_miles))
    prices = [candidate.station.price for candidate in candidates]
    # Recorremos los precios desde el final con una pila. Cada parada entra y
    # sale como máximo una vez, así que encontrar la próxima más barata es O(n).
    next_cheaper = [len(prices)] * len(prices)
    stack = []
    for index in reversed(range(len(prices))):
        while stack and prices[stack[-1]] >= prices[index]:
            stack.pop()
        if stack:
            next_cheaper[index] = stack[-1]
        stack.append(index)

    previous = Decimal(0)
    capacity_miles = CAPACITY * MPG
    # Si hay un hueco de más de 500 millas entre dos puntos consecutivos,
    # ni saliendo con el tanque lleno se puede cruzar ese tramo.
    for position in [*positions, destination]:
        if position - previous > capacity_miles + EPSILON:
            raise InsufficientCoverage(float(previous), float(position))
        previous = position

    purchases = []
    # Si llegás a una parada más barata, comprá acá sólo lo que haga falta
    # para alcanzarla. Si queda fuera de alcance, cargá hasta el límite del
    # tanque o hasta el destino. Los galones que ya tenés se descuentan.
    remaining = CAPACITY
    previous = Decimal(0)
    for index, (candidate, position) in enumerate(zip(candidates, positions)):
        remaining -= (position - previous) / MPG
        cheaper = next_cheaper[index]
        target = destination if cheaper == len(positions) else positions[cheaper]
        desired = min(CAPACITY, (target - position) / MPG)
        gallons = desired - remaining
        if gallons > EPSILON:
            purchases.append(Purchase(candidate, gallons))
            remaining = desired
        previous = position
    return purchases


def origin_price(start, stations):
    # Estimamos el valor del combustible del tanque inicial con el precio de la
    # ciudad más cercana al origen para la que tenemos un precio en el CSV.
    return min(stations, key=lambda station: sum(component ** 2 for component in
                                                measure(start.coordinates, station.place.coordinates)))
