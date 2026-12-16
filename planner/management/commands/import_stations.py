import csv
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from math import isfinite
from django.conf import settings
from django.db import transaction
from django.core.management.base import BaseCommand, CommandError
from planner.geocode import US_STATES, lookup_city, in_usa, norm
from planner.models import Station


class Command(BaseCommand):
    help = 'Import assessment CSV with optional independently resolved OPIS coordinates.'

    def add_arguments(self, parser):
        parser.add_argument('--csv', default=str(settings.FUEL_CSV_PATH))
        parser.add_argument('--coordinates', help='Optional CSV: opis_id,latitude,longitude (station-level coordinates)')

    def handle(self, *args, **opts):
        rows = defaultdict(list)
        exact = {}
        invalid = non_us = conflicts = price_conflicts = unmatched = 0
        try:
            if opts.get('coordinates'):
                with open(opts['coordinates'], newline='', encoding='utf-8-sig') as f:
                    for r in csv.DictReader(f):
                        sid = int(r['opis_id']); lat = float(r['latitude']); lon = float(r['longitude'])
                        if sid in exact or not (isfinite(lat) and isfinite(lon) and in_usa(lat,lon)):
                            raise ValueError(f'Invalid or duplicate coordinates for {sid}')
                        exact[sid] = (lat,lon)
            with open(opts['csv'], newline='', encoding='utf-8-sig') as f:
                for r in csv.DictReader(f):
                    try:
                        sid = int(r['OPIS Truckstop ID']); price = Decimal(r['Retail Price'])
                        if not price.is_finite() or not (Decimal('0') < price <= Decimal('999.999')):
                            raise ValueError('Invalid price')
                        state = r['State'].strip().upper()
                        if state not in US_STATES:
                            non_us += 1; continue
                        rows[sid].append((r,price))
                    except (InvalidOperation, ValueError, KeyError, TypeError):
                        invalid += 1
        except (OSError, KeyError, ValueError) as exc:
            raise CommandError(str(exc)) from exc
        stations = []
        for sid, group in rows.items():
            # Exclude cross-city/state identities; conservative maximum of valid supplied prices.
            if len({(norm(r['City']),r['State'].strip().upper()) for r,p in group}) > 1:
                conflicts += 1; continue
            if len({p for r,p in group}) > 1:
                price_conflicts += 1
            best, price = max(group, key=lambda x: (x[1], x[0]['Address'], x[0]['Truckstop Name']))
            state = best['State'].strip().upper()
            loc = exact.get(sid) or lookup_city(best['City'],state)
            if not loc:
                unmatched += 1; continue
            stations.append(Station(opis_id=sid, name=best['Truckstop Name'].strip(), address=best['Address'].strip(),
                city=best['City'].strip(), state=state, price=price.quantize(Decimal('0.001')),
                latitude=loc[0], longitude=loc[1],
                coordinate_accuracy='station_supplied' if sid in exact else 'city_or_zip_centroid'))
        if not stations:
            raise CommandError('No usable stations; existing data preserved.')
        with transaction.atomic():
            Station.objects.all().delete()
            Station.objects.bulk_create(stations,batch_size=1000)
        from planner.stations import clear_cache
        clear_cache()
        self.stdout.write(self.style.SUCCESS(f'Imported {len(stations)} stations; non-US rows={non_us}; invalid rows={invalid}; '
            f'cross-city identity conflicts={conflicts}; conflicting prices={price_conflicts}; unmatched={unmatched}; '
            f'station-supplied coordinates={sum(s.coordinate_accuracy=="station_supplied" for s in stations)}.'))
