import csv
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from io import TextIOWrapper
from zipfile import ZipFile

from django.conf import settings


@dataclass(frozen=True)
class Place:
    name: str
    state: str
    coordinates: tuple[float, float]


@dataclass(frozen=True)
class Station:
    identifier: str
    name: str
    address: str
    place: Place
    price: Decimal


def normalize(value):
    ascii_value = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]", "", ascii_value.lower())


@lru_cache(maxsize=1)
def places():
    # El catálogo del Census se lee una vez por proceso. Con la clave
    # (ciudad normalizada, estado) resolvemos los extremos sin llamar a una API.
    result = defaultdict(list)
    with ZipFile(settings.BASE_DIR / "data/census-places.zip") as archive:
        with TextIOWrapper(archive.open(archive.namelist()[0]), encoding="utf-8-sig") as stream:
            for row in csv.DictReader(stream, delimiter="|"):
                row = {key.strip(): value.strip() for key, value in row.items()}
                if row["USPS"] == "PR":
                    continue
                name = re.sub(r" (city and borough|consolidated government(?: \(balance\))?|"
                              r"metropolitan government(?: \(balance\))?|"
                              r"unified government(?: \(balance\))?|urban county government(?: \(balance\))?|"
                              r"city \(balance\)|city|town|village|borough|municipality|CDP)$", "", row["NAME"])
                place = Place(name, row["USPS"], (float(row["INTPTLONG"]), float(row["INTPTLAT"])))
                # Guardamos también el nombre oficial para distinguir lugares ambiguos.
                for key in {normalize(name), normalize(row["NAME"])}:
                    result[key, place.state].append(place)
    return result


def resolve(value):
    if not isinstance(value, str) or len(value) > 120 or value.count(",") != 1:
        raise ValueError("Use City, ST for each endpoint, for example Los Angeles, CA.")
    city, state = value.split(",")
    candidates = places().get((normalize(city), state.strip().upper()), ())
    if len(candidates) != 1:
        raise ValueError(f"Unknown or ambiguous U.S. city: {value}. Use City, ST or the full Census place name.")
    return candidates[0]


@lru_cache(maxsize=1)
def stations():
    cheapest = {}
    unmatched = 0
    invalid = 0
    with settings.FUEL_PRICES_CSV.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        required = {"OPIS Truckstop ID", "Truckstop Name", "Address", "City", "State", "Retail Price"}
        if not required.issubset(reader.fieldnames or []):
            raise ValueError("The fuel CSV does not have the required columns.")
        for row in reader:
            try:
                price = Decimal(row["Retail Price"])
                if not price.is_finite() or not 0 < price <= 100:
                    raise InvalidOperation
            except (InvalidOperation, TypeError):
                invalid += 1
                continue
            # El CSV trae la dirección, pero no coordenadas. Usamos el punto de
            # referencia de la ciudad y contamos las filas sin una coincidencia única.
            candidates = places().get((normalize(row["City"]), row["State"].strip().upper()), ())
            if len(candidates) != 1:
                unmatched += 1
                continue
            place = candidates[0]
            station = Station(row["OPIS Truckstop ID"], row["Truckstop Name"], row["Address"], place, price)
            # Las estaciones de una misma ciudad comparten posición en este modelo.
            # Por eso alcanza con guardar la más barata, junto con su dirección real.
            previous = cheapest.get(place)
            if previous is None or (price, station.identifier, station.name) < (previous.price, previous.identifier, previous.name):
                cheapest[place] = station
    if not cheapest:
        raise ValueError("No usable prices were found in the fuel CSV.")
    return tuple(cheapest.values()), {"matched_station_cities": len(cheapest), "unmatched_rows": unmatched,
                                      "invalid_price_rows": invalid}
