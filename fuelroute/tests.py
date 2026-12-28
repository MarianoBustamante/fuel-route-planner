from decimal import Decimal
from unittest.mock import patch

from django.test import SimpleTestCase

from .catalog import Place, Station
from .planner import Candidate, InsufficientCoverage, optimize
from .routing import Route


def candidate(mile, price):
    place = Place(f"City {mile}", "TX", (-100, 30))
    return Candidate(Station(str(mile), "Truck Stop", "Main Street", place, Decimal(price)), mile, 0)


class OptimizerTests(SimpleTestCase):
    def test_one_tank_covers_500_miles(self):
        self.assertEqual(optimize([], 500), [])

    def test_buys_just_enough_to_reach_cheaper_fuel(self):
        stops = optimize([candidate(400, "4"), candidate(550, "2"), candidate(800, "5")], 900)
        self.assertEqual([(stop.candidate.mile, stop.gallons) for stop in stops], [(400, 5), (550, 35)])
        self.assertEqual(sum(stop.cost for stop in stops), Decimal("90.00"))

    def test_fills_tank_with_no_cheaper_fuel_in_range(self):
        stops = optimize([candidate(500, "2"), candidate(950, "4")], 1200)
        self.assertEqual([(stop.candidate.mile, stop.gallons) for stop in stops], [(500, 50), (950, 20)])

    def test_reports_the_first_unreachable_gap(self):
        with self.assertRaises(InsufficientCoverage) as result:
            optimize([candidate(50, "2"), candidate(551, "2")], 800)
        self.assertEqual((result.exception.start_mile, result.exception.end_mile), (50, 551))


class PlanTests(SimpleTestCase):
    def test_rejects_location_without_a_state(self):
        result = self.client.get("/api/v1/plan/", {"start": "Boston", "finish": "New York, NY"})
        self.assertEqual(result.status_code, 400)
        self.assertEqual(result.json()["error"]["code"], "invalid_location")

    @patch("fuelroute.views.stations")
    @patch("fuelroute.views.get_route")
    def test_returns_geojson_and_cost_with_one_route_lookup(self, get_route, stations):
        get_route.return_value = Route([[-71, 42], [-74, 40]], [220], 220, 14000)
        stations.return_value = ((candidate(0, "3.25").station,), {})
        result = self.client.get("/api/v1/plan/", {"start": "Boston, MA", "finish": "New York, NY"})
        self.assertEqual(result.status_code, 200)
        get_route.assert_called_once()
        data = result.json()
        self.assertEqual(data["map"]["features"][0]["geometry"]["type"], "LineString")
        self.assertEqual(data["fuel"]["gallons_used"], 22)
        self.assertEqual(data["fuel"]["total_spent_en_route_usd"], "0.00")
        self.assertEqual(data["fuel"]["estimated_total_fuel_cost_usd"], "71.50")
        self.assertEqual(data["fuel"]["stops"], [])
