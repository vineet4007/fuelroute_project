from django.db import models


class Station(models.Model):
    """A truck stop, de-duplicated by OPIS id and geocoded once at import time."""
    opis_id = models.IntegerField(unique=True)
    name = models.CharField(max_length=200)
    address = models.CharField(max_length=200)
    city = models.CharField(max_length=100)
    state = models.CharField(max_length=2)
    price = models.DecimalField(max_digits=6, decimal_places=3)  # USD / gallon
    latitude = models.FloatField()
    longitude = models.FloatField()
    coordinate_accuracy = models.CharField(max_length=32, default="city_or_zip_centroid")

    def __str__(self):
        return f"{self.name} ({self.city}, {self.state}) ${self.price}"
