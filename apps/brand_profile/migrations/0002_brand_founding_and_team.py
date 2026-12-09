"""The year a brand was founded and the size of its team, shown at the top of its profile.

Both are catalogue changes in PostgreSQL 16 (a nullable column, and one with a
constant database default: no table rewrite), so they hold the table's lock for
an instant; lock_timeout makes the deploy fail fast instead of queueing behind
a long transaction. Old code inserting during the deploy leaves the year empty
and gets the team's default from the column.
"""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("brand_profile", "0001_initial"),
    ]

    operations = [
        migrations.RunSQL("SET LOCAL lock_timeout = '2s'", reverse_sql=migrations.RunSQL.noop),
        migrations.AddField(
            model_name="brandprofile",
            name="founded_year",
            field=models.PositiveSmallIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="brandprofile",
            name="team_size",
            field=models.CharField(blank=True, db_default="", default="", max_length=60),
        ),
    ]
