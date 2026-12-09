"""The brand's typefaces beyond the two for titles and texts.

A column with a constant database default is a catalogue change in PostgreSQL
16 (no table rewrite), so it holds the table's lock for an instant;
lock_timeout makes the deploy fail fast instead of queueing behind a long
transaction. Old code inserting during the deploy gets the empty list from the
column's default.
"""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("brand_profile", "0003_logo_versions_and_icon"),
    ]

    operations = [
        migrations.RunSQL("SET LOCAL lock_timeout = '2s'", reverse_sql=migrations.RunSQL.noop),
        migrations.AddField(
            model_name="brandprofile",
            name="extra_fonts",
            field=models.JSONField(blank=True, db_default=[], default=list),
        ),
    ]
