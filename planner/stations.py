import functools
from pathlib import Path
from uuid import uuid4
from django.conf import settings

_generation = uuid4().hex

def dataset_version():
    # SQLite file changes invalidate in-process caches, including CLI imports.
    path = Path(settings.DATABASES["default"]["NAME"])
    try:
        st = path.stat()
        disk = (st.st_ino, st.st_size, st.st_mtime_ns)
    except OSError:
        disk = None
    return (_generation, disk)

import numpy as np

from .geo import to_xyz
from .models import Station


class StationIndex:
    def __init__(self):
        qs = list(Station.objects.values_list("opis_id", "name", "address", "city", "state", "price", "latitude", "longitude", "coordinate_accuracy"))
        self.rows = qs
        self.price = np.array([float(r[5]) for r in qs]) if qs else np.array([])
        self.lat = np.array([r[6] for r in qs])
        self.lon = np.array([r[7] for r in qs])
        self.xyz = to_xyz(self.lat, self.lon) if qs else np.empty((0, 3))
        self.avg_price = float(self.price.mean()) if qs else 0.0


def get_index():
    return _get_index(dataset_version())


@functools.lru_cache(maxsize=1)
def _get_index(version):
    return StationIndex()


def clear_cache():
    global _generation
    _generation = uuid4().hex
    _get_index.cache_clear()
