"""Live smoke/regression checks against a running server; no extra dependencies."""
import argparse
import json
import math
import time
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from urllib.error import HTTPError

ROUTES = [
    ('Los Angeles, CA', 'New York, NY'), ('Boston, MA', 'New York, NY'),
    ('Dallas, TX', 'Austin, TX'), ('Chicago, IL', 'Denver, CO'),
    ('Seattle, WA', 'Portland, OR'), ('Miami, FL', 'Atlanta, GA'),
    ('San Francisco, CA', 'Los Angeles, CA'), ('Phoenix, AZ', 'Dallas, TX'),
    ('Minneapolis, MN', 'St. Louis, MO'), ('Philadelphia, PA', 'Pittsburgh, PA'),
]


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def validate(d):
    require(d['route_verification'] in ('road_distances_to_selected_waypoints', 'base_route_no_stops'), 'unverified road distances')
    require(0 <= d['metadata']['external_api_calls'] <= 3, 'external call budget')
    require(d['assumptions']['range_miles'] == 500 and d['assumptions']['mpg'] == 10, 'vehicle defaults')
    fuel, previous, purchased, cost = 50., 0., 0., 0.
    for s in d['route_waypoints']:
        leg = s['miles_from_start'] - previous
        require(-.02 <= leg <= 500.02, 'invalid leg distance')
        fuel -= leg / 10
        require(fuel >= -.02, 'ran out of fuel before waypoint')
        require(abs(fuel - s['arrival_gallons']) <= .02, 'arrival balance')
        q = s['gallons_purchased']
        require(q >= 0, 'negative purchase')
        purchased += q
        cost += q * s['price_per_gallon']
        fuel += q
        require(-.02 <= fuel <= 50.02, 'tank capacity')
        require(abs(fuel - s['departure_gallons']) <= .02, 'departure balance')
        previous = s['miles_from_start']
    leg = d['distance_miles'] - previous
    require(-.02 <= leg <= 500.02, 'final leg distance')
    fuel -= leg / 10
    require(fuel >= -.02 and abs(fuel-d['remaining_gallons']) <= .02, 'destination fuel balance')
    require(abs(d['total_gallons'] - d['distance_miles']/10) <= .002, 'MPG')
    require(abs(cost - d['cost_of_fuel_bought_en_route_usd']) <= .03 + .01*len(d['route_waypoints']), 'purchase cost')
    require(abs(d['total_fuel_cost_usd'] - d['cost_of_starting_tank_usd'] - d['cost_of_fuel_bought_en_route_usd']) <= .02, 'total cost')
    require(d['fuel_stops'] == len(d['fuel_stops_detail']), 'stop count')
    verified = d['optimization']['verified_costs_usd']
    require(verified and abs(min(verified.values())-d['total_fuel_cost_usd']) <= .01, 'verified comparison')
    features = d['map']['features']
    require(d['map']['type'] == 'FeatureCollection', 'GeoJSON type')
    line = features[0]['geometry']
    require(line['type'] == 'LineString' and len(line['coordinates']) >= 2, 'route geometry')
    for lon, lat in line['coordinates']:
        require(math.isfinite(lat) and math.isfinite(lon) and -90 <= lat <= 90 and -180 <= lon <= 180, 'map coordinates')
    require(sum(f['properties']['kind']=='fuel_stop' for f in features)==d['fuel_stops'], 'map fuel markers')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--base-url', default='http://127.0.0.1:8888')
    args = parser.parse_args()
    endpoint = args.base_url.rstrip('/') + '/api/route/'
    failures = []
    for start, finish in ROUTES:
        try:
            payload = json.dumps({'start':start,'finish':finish}).encode()
            def call():
                req = Request(endpoint, data=payload, headers={'Content-Type':'application/json'})
                t = time.perf_counter()
                with urlopen(req, timeout=65) as response:
                    d = json.load(response)
                return d, (time.perf_counter()-t)*1000
            first, latency = call(); validate(first)
            second, cached_latency = call(); validate(second)
            require(second['metadata']['response_cache_hit'] and second['metadata']['external_api_calls']==0, 'response caching')
            for key in ('total_fuel_cost_usd','distance_miles','fuel_stops','route_waypoints','map'):
                require(first[key]==second[key], 'cache changed '+key)
            print(f'PASS {start} -> {finish}: ${first["total_fuel_cost_usd"]:.2f}, {first["fuel_stops"]} stops, {first["metadata"]["external_api_calls"]} calls, {latency:.1f} ms / {cached_latency:.1f} ms cached', flush=True)
        except Exception as exc:
            failures.append((start,finish,str(exc)))
            print(f'FAIL {start} -> {finish}: {exc}', flush=True)
        time.sleep(1.1)
    try:
        query = urlencode({'start':'Los Angeles, CA','finish':'New York, NY','view':'map'})
        with urlopen(endpoint+'?'+query, timeout=65) as response:
            html=response.read().decode()
            require(response.headers.get('Referrer-Policy') == 'strict-origin-when-cross-origin', 'tile referrer policy')
        require('leaflet' in html and 'id="geo"' in html and 'L.geoJSON' in html, 'map HTML')
        print('PASS map HTML (open in browser for visual confirmation)')
    except Exception as exc:
        failures.append(('map','',str(exc)))
        print(f'FAIL map HTML: {exc}', flush=True)
    print(f'\n{len(ROUTES)} route cases attempted; {len(failures)} failures.')
    raise SystemExit(bool(failures))


if __name__ == '__main__':
    main()
