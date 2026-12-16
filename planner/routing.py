import hashlib
import math
from .polyline import decode_polyline6
import threading
from time import monotonic, sleep
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar
import requests
from django.conf import settings
from django.core.cache import cache

class RoutingError(Exception):
    pass

external_calls = ContextVar('external_calls', default=0)

_local = threading.local()
_rate_lock = threading.Lock()
_last_start = 0.0
_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix='route-verify')


def public_backend():
    from urllib.parse import urlsplit
    return urlsplit(settings.OSRM_BASE_URL).hostname in {
        'router.project-osrm.org', 'routing.openstreetmap.de'}


def session():
    if not hasattr(_local, 'session'):
        _local.session = requests.Session()
    return _local.session


def throttle():
    global _last_start
    if public_backend():
        with _rate_lock:
            sleep(max(0., 1.0 - (monotonic() - _last_start)))
            _last_start = monotonic()


def verify_many(verify, paths):
    """Return results in input order; aggregate worker-local call counters."""
    def run(path):
        token = external_calls.set(0)
        try:
            try:
                result = verify(path)
            except RoutingError as exc:
                result = exc
            return result, external_calls.get()
        finally:
            external_calls.reset(token)
    keys = [tuple(tuple(point) for point in path) for path in paths]
    unique = dict(zip(keys, paths))
    paths = list(unique.values())
    if settings.OSRM_PARALLEL_VERIFY and not public_backend() and len(paths) > 1:
        futures = [_pool.submit(run, path) for path in paths]
        pairs = [f.result() for f in futures]
    else:
        pairs = [run(path) for path in paths]
    external_calls.set(external_calls.get() + sum(n for _, n in pairs))
    by_path = dict(zip(unique, (result for result, _ in pairs)))
    return [by_path[key] for key in keys]


def fetch_route(start, finish, via=()):
    """Return coordinates, road mileage, and per-leg road distances in miles."""
    points = (start, *via, finish)
    key = 'route:v5:' + hashlib.sha256(repr((settings.OSRM_BASE_URL, points, bool(via))).encode()).hexdigest()
    if (hit := cache.get(key)) is not None:
        return hit
    path = ';'.join(f'{lon},{lat}' for lat,lon in points)
    external_calls.set(external_calls.get()+1)
    try:
        throttle()
        r = session().get(f'{settings.OSRM_BASE_URL}/route/v1/driving/{path}',
                         params={'overview':'simplified' if via else 'full','geometries':'polyline6','steps':'false','annotations':'false','alternatives':'false'},
                         timeout=15, headers={'User-Agent':settings.HTTP_USER_AGENT})
        r.raise_for_status()
        data = r.json()
        route = data['routes'][0]
        if data['code'] != 'Ok':
            raise ValueError('No route')
        coords = decode_polyline6(route['geometry'])
        miles = route['distance']/1609.344
        legs = [leg['distance']/1609.344 for leg in route['legs']]
        if len(legs) != len(points)-1 or len(coords)<2 or not all(math.isfinite(x) and x >= 0 for x in [miles, *legs]):
            raise ValueError('Invalid route geometry or legs')
    except (requests.RequestException, ValueError, KeyError, IndexError, TypeError) as exc:
        raise RoutingError('Routing service unavailable or no drivable route found.') from exc
    result = (coords,miles,legs)
    cache.set(key,result,86400)
    return result
