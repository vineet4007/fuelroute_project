from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("planner", "0001_initial")]
    operations = [migrations.AddField(model_name="station", name="coordinate_accuracy",
        field=models.CharField(max_length=32, default="city_or_zip_centroid"))]
