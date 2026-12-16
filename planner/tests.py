from unittest import mock

import numpy as np
from django.core.cache import cache
from django.test import TestCase
from rest_framework.test import APIClient

from .models import Station
from .optimizer import InfeasibleRoute, plan_stops
from .stations import clear_cache


class OptimizerTests(TestCase):
    def test_short_trip_needs_no_stops(self):
        self.assertEqual(plan_stops(300, [100, 200], [3.0, 2.0]), [])

    def test_buys_only_what_is_needed_at_cheap_station(self):
        # 800 mi trip, full start. Cheap stop at mile 400 (price 2), expensive at 450 (4). Need 300 mi after 400.
        p = plan_stops(800, [400, 450], [2.0, 4.0])
        self.assertEqual(len(p), 1)
        self.assertAlmostEqual(p[0].gallons, 30.0)   # arrive at 400 with 100 mi left, need 400 to finish -> buy 300 mi = 30 gal
        self.assertAlmostEqual(p[0].price, 2.0)

    def test_fills_up_at_cheap_station_when_everything_ahead_is_pricier(self):
        p = plan_stops(1200, [300, 700], [2.0, 5.0])
        # at mile 300 (arrive with 200 left) fill to 500 -> reaches 800; mile 700 must buy to reach 1200
        self.assertEqual([x.miles_from_start for x in p], [300, 700])
        self.assertAlmostEqual(p[0].gallons, 30.0)

    def test_infeasible_gap(self):
        with self.assertRaises(InfeasibleRoute):
            plan_stops(1500, [100, 700], [3.0, 3.0])

    def test_matches_brute_force_on_random_cases(self):
        rng = np.random.default_rng(1)
        for _ in range(40):
            n = rng.integers(2, 7)
            L = float(rng.integers(600, 1800))
            pos = sorted(rng.uniform(0, L, n).round(1))
            pr = rng.uniform(2, 5, n).round(2)
            try:
                got = sum(x.cost for x in plan_stops(L, pos, pr))
            except InfeasibleRoute:
                with self.assertRaises(InfeasibleRoute):
                    self._lp(L, pos, pr)
                continue
            dp = self._lp(L, pos, pr)   # Independent continuous LP oracle
            self.assertLessEqual(got, dp + 1e-6)
            self.assertAlmostEqual(dp, got, places=5)

    @staticmethod
    def _lp(L, pos, pr, R=500, mpg=10):
        # Independent continuous linear programming oracle: cumulative fuel bounds.
        from scipy.optimize import linprog
        n = len(pos)
        points = np.array([*pos, L])
        # For each station, arrival fuel >= 0; departure fuel <= R.
        A, b = [], []
        for i, point in enumerate(points):
            row = np.zeros(n); row[:i] = 1
            A.append(-row); b.append(R-point)
            if i < n:
                row = row.copy(); row[i] = 1
                A.append(row); b.append(point)
        result = linprog(np.asarray(pr)/mpg, A_ub=A, b_ub=b, bounds=(0,None), method="highs")
        if not result.success:
            raise InfeasibleRoute("LP infeasible")
        return result.fun

    def test_partial_tank_skips_unreachable_later_stops(self):
        p = plan_stops(700, [100, 400], [3, 2], start_fuel_miles=150)
        self.assertTrue(p)
        self.assertAlmostEqual(sum(x.gallons for x in p), 55)

    def test_partial_tank_cannot_reach_first_stop(self):
        with self.assertRaises(InfeasibleRoute):
            plan_stops(300, [200], [3], start_fuel_miles=100)

    def test_exact_capacity(self):
        p = plan_stops(1000, [500], [3])
        self.assertAlmostEqual(p[0].gallons, 50)


class ApiTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        # straight east-west line at lat 40 from lon -100 to lon -85 (~800 mi)
        for i, (lon, price) in enumerate([(-97, 3.9), (-94, 3.1), (-91, 3.5), (-88, 3.0)]):
            Station.objects.create(opis_id=i, name=f"S{i}", address="x", city="c", state="KS", price=price,
                                   latitude=40.02, longitude=lon)
        Station.objects.create(opis_id=99, name="FarAway", address="x", city="c", state="KS", price=0.5,
                               latitude=45, longitude=-91)

    def setUp(self):
        cache.clear(); clear_cache()
        self.coords = [[40.0, lon] for lon in np.linspace(-100, -85, 40)]

    def _mock_route(self, start, finish, via=()):
        if not via:
            return self.coords, 800.0, [800.0]
        # Make legs proportional to longitude progression; adds 10 miles for detours.
        points = [start, *via, finish]
        legs = [abs(b[1]-a[1])/15*810 for a,b in zip(points,points[1:])]
        return points, sum(legs), legs

    def test_unreachable_verified_route_rejected(self):
        def route(start, finish, via=()):
            if not via:
                return self.coords, 800.0, [800.0]
            return [start,*via,finish], 600.0*(len(via)+1), [600.0]*(len(via)+1)
        with mock.patch("planner.views.fetch_route", side_effect=route):
            r = APIClient().post("/api/route/", {"start":"40,-100", "finish":"40,-85"}, format="json")
        self.assertEqual(r.status_code, 422)

    def test_route_endpoint(self):
        with mock.patch("planner.views.fetch_route", side_effect=self._mock_route) as m:
            r = APIClient().post("/api/route/", {"start": "40.0,-100.0", "finish": "40.0,-85.0"}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertIn(m.call_count, (2, 3))
        d = r.json()
        self.assertGreater(d["total_fuel_cost_usd"], 0)
        self.assertNotIn("FarAway", [s["name"] for s in d["fuel_stops_detail"]])
        self.assertEqual(d["map"]["features"][0]["geometry"]["type"], "LineString")
        self.assertAlmostEqual(d["total_gallons"], d["distance_miles"] / 10, places=1)

    def test_map_view(self):
        with mock.patch("planner.views.fetch_route", side_effect=self._mock_route):
            r = self.client.get("/api/route/?start=40.0,-100.0&finish=40.0,-85.0&view=map")
        self.assertContains(r, "leaflet")
        self.assertEqual(r["Referrer-Policy"], "strict-origin-when-cross-origin")
        self.assertContains(r, "OpenStreetMap contributors")

    def test_rejects_non_usa(self):
        r = APIClient().post("/api/route/", {"start": "51.5,-0.12", "finish": "40.0,-85.0"}, format="json")
        self.assertEqual(r.status_code, 400)

    def test_city_state_needs_no_network(self):
        from .geocode import resolve_location
        with mock.patch("planner.geocode.requests.get", side_effect=AssertionError("network!")):
            lat, lon, _ = resolve_location("Dallas, TX")
        self.assertAlmostEqual(lat, 32.78, delta=0.3)

    def test_dag_comparison_metadata(self):
        with mock.patch("planner.views.fetch_route", side_effect=self._mock_route) as m:
            r = APIClient().post("/api/route/", {"start":"40,-100", "finish":"40,-85"}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        d=r.json(); opt=d['optimization']
        self.assertIn(opt['selected_algorithm'], ('dag','greedy_baseline'))
        self.assertLessEqual(m.call_count,3)
        self.assertEqual(d['total_fuel_cost_usd'], min(opt['verified_costs_usd'].values()))
        for stop in d['fuel_stops_detail']:
            self.assertGreaterEqual(stop['arrival_gallons'],0)
            self.assertLessEqual(stop['departure_gallons'],50)

    def test_response_cache_skips_planning_and_refreshes_metadata(self):
        payload = {'start': '40,-100', 'finish': '40,-85'}
        with mock.patch('planner.views.fetch_route', side_effect=self._mock_route) as route:
            first = APIClient().post('/api/route/', payload, format='json')
            self.assertEqual(first.status_code, 200)
            self.assertFalse(first.json()['metadata']['response_cache_hit'])
            count = route.call_count
            with mock.patch('planner.views.build_plan', side_effect=AssertionError('cache missed')):
                second = APIClient().post('/api/route/', payload, format='json')
            self.assertTrue(second.json()['metadata']['response_cache_hit'])
            self.assertEqual(second.json()['metadata']['external_api_calls'], 0)
            self.assertEqual(route.call_count, count)
            self.assertEqual(first.json()['total_fuel_cost_usd'], second.json()['total_fuel_cost_usd'])
            clear_cache()
            third = APIClient().post('/api/route/', payload, format='json')
            self.assertFalse(third.json()['metadata']['response_cache_hit'])
            self.assertGreater(route.call_count, count)


    def test_short_route_only_one_call(self):
        with mock.patch('planner.views.fetch_route', return_value=(self.coords, 300., [300.])) as route:
            r = APIClient().post('/api/route/', {'start':'40,-100','finish':'40,-85'}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(route.call_count, 1)
        self.assertEqual(r.json()['fuel_stops'], 0)

    def test_budget_exhaustion_never_returns_unverified_long_route(self):
        from .routing import external_calls
        def resolve(value):
            external_calls.set(external_calls.get() + 1)
            return (40., -100. if value == 'A' else -85., value)
        def route(*args):
            external_calls.set(external_calls.get() + 1)
            return self.coords, 800., [800.]
        with mock.patch('planner.views.resolve_location', side_effect=resolve), mock.patch('planner.views.fetch_route', side_effect=route) as provider:
            r = APIClient().post('/api/route/', {'start':'A','finish':'B'}, format='json')
        self.assertEqual(r.status_code, 400, r.content)
        self.assertEqual(provider.call_count, 1)
        self.assertIn('budget', r.json()['error'])

class VerificationConcurrencyTests(TestCase):
    def test_identical_waypoints_are_verified_once(self):
        from .routing import verify_many, external_calls
        path = [(40, -90)]
        def verify(points):
            external_calls.set(external_calls.get() + 1)
            return points
        token = external_calls.set(1)
        try:
            with mock.patch('planner.routing.public_backend', return_value=True):
                wrapped = mock.Mock(side_effect=verify)
                self.assertEqual(verify_many(wrapped, [path, path]), [path, path])
            self.assertEqual(wrapped.call_count, 1)
            self.assertEqual(external_calls.get(), 2)
        finally:
            external_calls.reset(token)

    def test_parallel_calls_and_context_accounting(self):
        from threading import Barrier
        from django.test import override_settings
        from .routing import verify_many, external_calls
        barrier = Barrier(2, timeout=3)
        def verify(path):
            external_calls.set(external_calls.get() + 1)
            barrier.wait()
            return path
        token = external_calls.set(1)
        try:
            with override_settings(OSRM_BASE_URL='http://localhost:5000', OSRM_PARALLEL_VERIFY=True):
                paths = [[(40, -90)], [(41, -91)], [(40, -90)]]
                self.assertEqual(verify_many(verify, paths), paths)
                self.assertEqual(external_calls.get(), 3)
        finally:
            external_calls.reset(token)

    def test_public_backend_never_uses_parallel_pool(self):
        from django.test import override_settings
        from .routing import verify_many, external_calls, RoutingError
        token = external_calls.set(1)
        def verify(path):
            external_calls.set(external_calls.get() + 1)
            if path[0][0] == 40:
                raise RoutingError('failed')
            return path
        try:
            with override_settings(OSRM_BASE_URL='https://router.project-osrm.org', OSRM_PARALLEL_VERIFY=True):
                with mock.patch('planner.routing._pool.submit', side_effect=AssertionError('parallel public request')):
                    results = verify_many(verify, [[(40, -90)], [(41, -91)]])
                self.assertIsInstance(results[0], RoutingError)
                self.assertEqual(results[1], [(41, -91)])
                self.assertEqual(external_calls.get(), 3)
        finally:
            external_calls.reset(token)


class CompactRoutingTests(TestCase):
    def test_encoded_geometry_and_leg_distances(self):
        from .routing import fetch_route, external_calls
        from .test_polyline import encode
        points = [(40,-100),(40,-95),(40,-90)]
        response = mock.Mock()
        response.json.return_value = {'code':'Ok','routes':[{'geometry':encode(points),
            'distance': 804672, 'legs':[{'distance':402336},{'distance':402336}]}]}
        cache.clear()
        token = external_calls.set(0)
        try:
            with mock.patch('planner.routing.session') as sess, mock.patch('planner.routing.throttle'):
                sess.return_value.get.return_value = response
                coords, miles, legs = fetch_route(points[0], points[-1], points[1:-1])
                self.assertEqual(coords, [list(p) for p in points])
                self.assertEqual(miles, 500)
                self.assertEqual(legs, [250,250])
                params = sess.return_value.get.call_args.kwargs['params']
                self.assertEqual(params['geometries'], 'polyline6')
                self.assertEqual(params['overview'], 'simplified')
                self.assertEqual(params['annotations'], 'false')
                fetch_route(points[0], points[-1], points[1:-1])
                self.assertEqual(external_calls.get(), 1)
                self.assertEqual(sess.return_value.get.call_count, 1)
        finally:
            external_calls.reset(token)

