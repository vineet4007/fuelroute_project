"""
ASGI config for config project.

It exposes the ASGI callable as a module-level variable named ``application``.

For more information on this file, see
https://docs.djangoproject.com/en/6.1/howto/deployment/asgi/
"""

import os

from django.core.asgi import get_asgi_application

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')

application = get_asgi_application()

# Preload only in serving processes, not migrations or management commands.
if os.environ.get("PRELOAD_GEOCODING", "1") == "1":
    from planner.geocode import preload_indexes
    preload_indexes()
