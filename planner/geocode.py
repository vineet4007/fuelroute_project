"""Offline city-level geocoding (geonamescache) + endpoint resolution.

Station rows in the CSV have no coordinates and addresses like 'I-44, EXIT 283' that street geocoders
can't resolve, so stations are placed at their city centroid at import time. At request time we only
need to resolve the user's start/finish; 'City, ST' and 'lat,lon' resolve with zero network calls.
"""
import functools
import math
from django.core.cache import cache
from .routing import external_calls
import re

import requests
from django.conf import settings

US_STATES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California", "CO": "Colorado",
    "CT": "Connecticut", "DE": "Delaware", "DC": "District of Columbia", "FL": "Florida", "GA": "Georgia",
    "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois", "IN": "Indiana", "IA": "Iowa", "KS": "Kansas",
    "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine", "MD": "Maryland", "MA": "Massachusetts",
    "MI": "Michigan", "MN": "Minnesota", "MS": "Mississippi", "MO": "Missouri", "MT": "Montana",
    "NE": "Nebraska", "NV": "Nevada", "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico",
    "NY": "New York", "NC": "North Carolina", "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma",
    "OR": "Oregon", "PA": "Pennsylvania", "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota",
    "TN": "Tennessee", "TX": "Texas", "UT": "Utah", "VT": "Vermont", "VA": "Virginia", "WA": "Washington",
    "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming",
}
STATE_NAME_TO_CODE = {v.lower(): k for k, v in US_STATES.items()}


class GeocodeError(ValueError):
    pass


def norm(name):
    n = name.lower().strip()
    n = re.sub(r"\bsaint\b", "st", n)
    n = re.sub(r"\bmount\b", "mt", n)
    n = re.sub(r"\bfort\b", "ft", n)
    n = re.sub(r"[^a-z0-9 ]", "", n.replace("-", " "))
    return re.sub(r"\s+", " ", n)


@functools.lru_cache(maxsize=1)
def city_index():
    import geonamescache
    idx = {}
    for c in geonamescache.GeonamesCache(min_city_population=500).get_cities().values():
        if c["countrycode"] != "US":
            continue
        key = (norm(c["name"]), c["admin1code"])
        # On collisions keep the most populous city.
        if key not in idx or c["population"] > idx[key][2]:
            idx[key] = (c["latitude"], c["longitude"], c["population"])
    return idx


@functools.lru_cache(maxsize=1)
def zip_index():
    """Secondary index: average centroid of all ZIPs per (city, state). Covers small towns geonames omits."""
    import zipcodes
    acc = {}
    for z in zipcodes.list_all():
        if not z.get("lat") or not z.get("long"):
            continue
        for name in [z["city"]] + z.get("acceptable_cities", []):
            a = acc.setdefault((norm(name), z["state"]), [0.0, 0.0, 0])
            a[0] += float(z["lat"]); a[1] += float(z["long"]); a[2] += 1
    return {k: (v[0] / v[2], v[1] / v[2]) for k, v in acc.items()}


def lookup_city(city, state):
    key = (norm(city), state.upper())
    hit = city_index().get(key)
    if hit:
        return hit[0], hit[1]
    return zip_index().get(key)


_LATLON = re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*$")


def in_usa(lat, lon):
    return (24.0 <= lat <= 49.6 and -125.5 <= lon <= -66.5) or (51 <= lat <= 71.6 and -171 <= lon <= -129) \
        or (18.5 <= lat <= 22.5 and -160.5 <= lon <= -154.5)


def resolve_location(value):
    """Accepts {'lat':..,'lon':..}, 'lat,lon', 'City, ST', 'City, State Name' or a free-text US address.
    Returns (lat, lon, label). Only the free-text fallback touches the network."""
    if isinstance(value, dict):
        try:
            lat, lon = float(value["lat"]), float(value.get("lon", value.get("lng")))
        except (KeyError, TypeError, ValueError) as exc:
            raise GeocodeError("Expected numeric lat and lon.") from exc
        label = f"{lat:.4f},{lon:.4f}"
    elif (m := _LATLON.match(str(value))):
        lat, lon = float(m.group(1)), float(m.group(2))
        label = f"{lat:.4f},{lon:.4f}"
    else:
        text = str(value).strip()
        parts = [p.strip() for p in text.split(",")]
        found = None
        if len(parts) >= 2:
            st = parts[-1].upper() if parts[-1].upper() in US_STATES else STATE_NAME_TO_CODE.get(parts[-1].lower())
            if st and len(parts) == 2:
                found = lookup_city(parts[0], st)
        if found:
            lat, lon = found
            label = text
        else:
            lat, lon, label = _nominatim(text)
    if not (math.isfinite(lat) and math.isfinite(lon) and in_usa(lat, lon)):
        raise GeocodeError(f"'{value}' is not inside the USA")
    return lat, lon, label


def _nominatim(text):
    import hashlib
    key = "geo:" + hashlib.sha256(text.strip().lower().encode()).hexdigest()
    if (hit := cache.get(key)) is not None:
        return hit
    external_calls.set(external_calls.get()+1)
    try:
        r = requests.get(settings.NOMINATIM_URL, timeout=8, headers={"User-Agent": settings.HTTP_USER_AGENT},
                         params={"q": text, "format": "jsonv2", "limit": 1, "countrycodes": "us"})
        r.raise_for_status()
        data = r.json()
    except (requests.RequestException, ValueError) as e:
        raise GeocodeError(f"Could not geocode '{text}': {e}")
    if not data:
        raise GeocodeError(f"Could not find '{text}' in the USA")
    result = float(data[0]["lat"]), float(data[0]["lon"]), data[0].get("display_name", text)
    cache.set(key, result, 86400)
    return result


def preload_indexes():
    """Warm immutable offline indexes before accepting HTTP requests."""
    city_index()
    zip_index()
