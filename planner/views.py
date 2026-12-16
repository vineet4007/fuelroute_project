import math
import hashlib
import json
from django.conf import settings
from django.core.cache import cache
from .stations import dataset_version
from time import perf_counter
from threading import Lock

from django.shortcuts import render
from rest_framework import serializers, status
from rest_framework.response import Response
from rest_framework.views import APIView

from .geocode import GeocodeError, resolve_location
from .optimizer import InfeasibleRoute
from .routing import RoutingError, fetch_route, external_calls
from .service import build_plan


# Bounded lock striping prevents simultaneous identical cache misses from
# repeating provider calls in this single-process deployment.
_plan_locks = tuple(Lock() for _ in range(64))


class LocationField(serializers.Field):
    def to_internal_value(self, data):
        if not isinstance(data, (str, dict)) or not data:
            raise serializers.ValidationError("Required.")
        return data

    def to_representation(self, v):
        return v


class RouteRequestSerializer(serializers.Serializer):
    start = LocationField()
    finish = LocationField()
    range_miles = serializers.FloatField(required=False, min_value=50, max_value=2000)
    mpg = serializers.FloatField(required=False, min_value=1, max_value=100)
    corridor_miles = serializers.FloatField(required=False, min_value=0.5, max_value=50)
    start_tank_percent = serializers.FloatField(required=False, min_value=0, max_value=100, default=100)
    start_price = serializers.FloatField(required=False, min_value=0)


class RouteView(APIView):
    """GET/POST /api/route/  ->  route geometry, optimal fuel stops, total fuel cost.
    Add ?view=map (GET) to get an interactive Leaflet map instead of JSON."""

    def get(self, request):
        return self._handle(request, request.query_params.dict())

    def post(self, request):
        return self._handle(request, request.data)

    def _handle(self, request, payload):
        s = RouteRequestSerializer(data=payload)
        s.is_valid(raise_exception=True)
        d = s.validated_data
        if any(isinstance(v, float) and not math.isfinite(v) for v in d.values()):
            return Response({"error": "Numeric inputs must be finite."}, status=400)
        external_calls.set(0)
        started = perf_counter()
        key_data = [d, dataset_version(), settings.VEHICLE_RANGE_MILES,
                    settings.VEHICLE_MPG, settings.CORRIDOR_MILES, settings.OSRM_BASE_URL,
                    settings.NOMINATIM_URL]
        key = 'plan:final:' + hashlib.sha256(json.dumps(key_data, sort_keys=True).encode()).hexdigest()
        with _plan_locks[int(key[-8:], 16) % len(_plan_locks)]:
            return self._compute(request, d, key, started)

    def _compute(self, request, d, key, started):
        def respond(body, hit):
            body = {**body, 'metadata': {**body['metadata'],
                'external_api_calls': external_calls.get(),
                'processing_ms': round((perf_counter()-started)*1000, 2),
                'response_cache_hit': hit}}
            if request.method == 'GET' and request.query_params.get('view') == 'map':
                page = render(request, 'planner/map.html', {'geojson': body['map'],
                    'summary': body, 'stops': body['fuel_stops_detail']})
                # Tile provider requires a Referer. Send only the origin cross-site.
                page['Referrer-Policy'] = 'strict-origin-when-cross-origin'
                return page
            return Response(body)
        if (cached := cache.get(key)) is not None:
            return respond(cached, True)
        try:
            s_lat, s_lon, s_label = resolve_location(d["start"])
            f_lat, f_lon, f_label = resolve_location(d["finish"])
            origin, destination = (s_lat, s_lon), (f_lat, f_lon)
            geocode_ms = (perf_counter()-started)*1000
            phase = perf_counter()
            coords, osrm_miles, _ = fetch_route(origin, destination)
            base_route_ms = (perf_counter()-phase)*1000
            phase = perf_counter()
            if osrm_miles > (d.get("range_miles") or settings.VEHICLE_RANGE_MILES) * d["start_tank_percent"] / 100 and external_calls.get() >= 3:
                raise GeocodeError("Routing call budget exhausted before fuel-stop verification. Use city/state or coordinates for at least one endpoint.")
            verify = (lambda via: fetch_route(origin, destination, via))
            plan = build_plan(coords, osrm_miles, d.get("range_miles"), d.get("mpg"), d.get("corridor_miles"),
                              d["start_tank_percent"], d.get("start_price"), verify=verify,
                              compare_verified=external_calls.get() <= 1)
        except GeocodeError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except RoutingError as e:
            return Response({"error": str(e)}, status=status.HTTP_502_BAD_GATEWAY)
        except InfeasibleRoute as e:
            return Response({"error": str(e)}, status=status.HTTP_422_UNPROCESSABLE_ENTITY)

        plan_ms = (perf_counter()-phase)*1000
        # ~1 point per 2 miles is plenty for drawing and keeps the payload small
        step = 4
        line = [[round(float(lo), 5), round(float(la), 5)] for la, lo in zip(plan["lats"][::step], plan["lons"][::step])]
        if line[-1] != [round(float(plan["lons"][-1]), 5), round(float(plan["lats"][-1]), 5)]:
            line.append([round(float(plan["lons"][-1]), 5), round(float(plan["lats"][-1]), 5)])
        if len(line) == 1:
            line.append(line[0])
        features = [
            {"type": "Feature", "properties": {"kind": "route"}, "geometry": {"type": "LineString", "coordinates": line}},
            {"type": "Feature", "properties": {"kind": "start", "label": s_label},
             "geometry": {"type": "Point", "coordinates": [s_lon, s_lat]}},
            {"type": "Feature", "properties": {"kind": "finish", "label": f_label},
             "geometry": {"type": "Point", "coordinates": [f_lon, f_lat]}},
        ] + [
            {"type": "Feature", "properties": {"kind": "fuel_stop" if st["gallons_purchased"] > 0 else "waypoint", "order": i + 1, **{k: v for k, v in st.items() if k not in ("latitude", "longitude")}},
             "geometry": {"type": "Point", "coordinates": [st["longitude"], st["latitude"]]}}
            for i, st in enumerate(plan["waypoints"])
        ]
        body = {
            "start": {"query": d["start"], "resolved": s_label, "lat": s_lat, "lon": s_lon},
            "finish": {"query": d["finish"], "resolved": f_label, "lat": f_lat, "lon": f_lon},
            **plan["summary"],
            "fuel_stops_detail": plan["stops"],
            "route_waypoints": plan["waypoints"],
            "metadata": {"original_phase_ms": {"geocoding": round(geocode_ms,2), "base_route": round(base_route_ms,2), "planning_including_verification": round(plan_ms,2)}},
            "map": {"type": "FeatureCollection", "features": features},
        }
        cache.set(key, body, 3600)
        return respond(body, False)
