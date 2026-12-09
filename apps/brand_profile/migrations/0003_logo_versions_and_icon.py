"""The logo's named versions (for light and for dark backgrounds) and the icon, as image roles.

Only the field's choices change, which live in Python: no SQL runs.
"""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("brand_profile", "0002_brand_founding_and_team"),
    ]

    operations = [
        migrations.AlterField(
            model_name="brandprofileasset",
            name="role",
            field=models.CharField(
                choices=[
                    ("logo_light", "Logo for light backgrounds"),
                    ("logo_dark", "Logo for dark backgrounds"),
                    ("icon", "Icon"),
                    ("logo", "Logo variation"),
                    ("reference", "Visual reference"),
                ],
                max_length=10,
            ),
        ),
    ]
