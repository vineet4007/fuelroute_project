"""Small, dependency-light geo helpers (vectorised with numpy)."""
import numpy as np

EARTH_RADIUS_MI = 3958.7613


def to_xyz(lat, lon):
    """lat/lon degrees -> unit-sphere cartesian (N,3). Chord distance is monotonic with arc distance,
    which lets us use a KD-tree for 'nearest route point' queries."""
    lat = np.radians(np.asarray(lat, dtype=float))
    lon = np.radians(np.asarray(lon, dtype=float))
    return np.column_stack((np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat)))


def miles_to_chord(miles):
    return 2 * np.sin(miles / (2 * EARTH_RADIUS_MI))


def haversine_miles(lat1, lon1, lat2, lon2):
    lat1, lon1, lat2, lon2 = map(np.radians, (lat1, lon1, lat2, lon2))
    a = np.sin((lat2 - lat1) / 2) ** 2 + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2) ** 2
    return 2 * EARTH_RADIUS_MI * np.arcsin(np.sqrt(np.clip(a, 0, 1)))


def cumulative_miles(lats, lons):
    seg = haversine_miles(lats[:-1], lons[:-1], lats[1:], lons[1:])
    return np.concatenate(([0.0], np.cumsum(seg)))


def resample(lats, lons, step_miles=0.5):
    """Densify a polyline so vertices are at most ~step_miles apart (OSRM leaves long gaps on highways).
    Returns (lats, lons, cumulative_miles)."""
    cum = cumulative_miles(lats, lons)
    total = cum[-1]
    targets = np.unique(np.append(np.arange(0, total, step_miles), total))
    return np.interp(targets, cum, lats), np.interp(targets, cum, lons), targets


def scale_route_progress(cumulative, road_miles):
    """Scale projected route positions without crossing either endpoint by rounding."""
    cumulative = np.asarray(cumulative, dtype=float)
    if cumulative[-1] <= 0:
        return cumulative.copy()
    scaled = np.clip(cumulative * (road_miles / cumulative[-1]), 0., road_miles)
    scaled[0] = 0.
    scaled[-1] = road_miles
    return scaled
