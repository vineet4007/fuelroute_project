import unittest
from .polyline import decode_polyline6


def encode(points):
    out = []
    previous = [0, 0]
    for point in points:
        for i, coordinate in enumerate(point):
            value = round(coordinate * 1e6)
            delta = value - previous[i]
            previous[i] = value
            n = ~(delta << 1) if delta < 0 else delta << 1
            while n >= 32:
                out.append(chr((n & 31 | 32) + 63))
                n >>= 5
            out.append(chr(n + 63))
    return ''.join(out)


class PolylineTests(unittest.TestCase):
    def test_roundtrip(self):
        points = [[34.05223,-118.24368],[34.123456,-118.234567],[40.755397,-73.982856],[40.755397,-73.982856]]
        self.assertEqual(decode_polyline6(encode(points)), points)

    def test_known_zero_and_microdegree(self):
        self.assertEqual(decode_polyline6('??A@'), [[0,0],[0.000001,-0.000001]])

    def test_bad_encoding(self):
        for value in ['?', '~', '!!', '~~~~~~~~~~', None]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                decode_polyline6(value)

    def test_bounds(self):
        with self.assertRaises(ValueError):
            decode_polyline6(encode([[91,0]]))
