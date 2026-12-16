"""
WSGI config for config project.

It exposes the WSGI callable as a module-level variable named ``application``.

For more information on this file, see
https://docs.djangoproject.com/en/6.1/howto/deployment/wsgi/
"""

import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')

application = get_wsgi_application()

# Preload only in serving processes, not migrations or management commands.
if os.environ.get("PRELOAD_GEOCODING", "1") == "1":
    from planner.geocode import preload_indexes
    preload_indexes()
