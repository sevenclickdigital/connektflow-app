"""The brand's mascot as a character, in a table of its own.

Creating a table touches no existing row and no table the running code reads,
so it is safe while the previous release still serves traffic.
"""

import django.db.models.deletion
import uuid
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("brand_profile", "0007_icon_for_dark_and_mascot"),
    ]

    operations = [
        migrations.CreateModel(
            name="BrandMascot",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("name", models.CharField(blank=True, default="", max_length=80)),
                ("tagline", models.TextField(blank=True, default="", max_length=500)),
                ("concept", models.TextField(blank=True, default="", max_length=3000)),
                ("origin", models.TextField(blank=True, default="", max_length=3000)),
                ("mania", models.TextField(blank=True, default="", max_length=1000)),
                ("motivation", models.TextField(blank=True, default="", max_length=1000)),
                ("mission", models.TextField(blank=True, default="", max_length=1000)),
                ("comic_fear", models.TextField(blank=True, default="", max_length=1000)),
                ("traits", models.JSONField(blank=True, default=list)),
                ("flaws", models.JSONField(blank=True, default=list)),
                ("humor", models.JSONField(blank=True, default=list)),
                ("humor_avoid", models.JSONField(blank=True, default=list)),
                ("signature_phrase", models.TextField(blank=True, default="", max_length=500)),
                ("phrases", models.JSONField(blank=True, default=list)),
                ("usage", models.TextField(blank=True, default="", max_length=3000)),
                ("expressions", models.JSONField(blank=True, default=list)),
                ("series", models.JSONField(blank=True, default=list)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "profile",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="mascot",
                        to="brand_profile.brandprofile",
                    ),
                ),
            ],
            options={
                "db_table": "brand_profile_mascot",
            },
        ),
    ]
