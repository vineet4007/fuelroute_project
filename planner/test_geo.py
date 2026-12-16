import unittest
import numpy as np
from .geo import scale_route_progress
from .dag import select_stations


class RouteProgressTests(unittest.TestCase):
    def test_endpoint_rounding_cannot_exceed_road_distance(self):
        road = 1000.12345
        raw = np.array([0., 300., 600., 900.])
        self.assertGreater(raw[-1] * (road / raw[-1]), road)
        scaled = scale_route_progress(raw, road)
        self.assertEqual(scaled[-1], road)
        self.assertTrue(np.all(np.diff(scaled) >= 0))
        self.assertTrue(np.all(scaled <= road))
        candidates = [(float(p), 3., 0., i) for i, p in enumerate(scaled)]
        self.assertTrue(select_stations(road, candidates, 500., 10., 500.).indices)

    def test_zero_length(self):
        np.testing.assert_array_equal(scale_route_progress([0.], 0.), [0.])
