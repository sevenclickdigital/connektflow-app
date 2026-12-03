"""Where a flow run keeps the waits it is sitting out (the ``delay`` step).

Adding a column with a constant database default is a catalogue change in
PostgreSQL 16 (no table rewrite), so it holds the runs table's lock for an
instant; lock_timeout makes the deploy fail fast instead of queueing behind a
long transaction. Existing runs get an empty object through the column's
default, and so does old code inserting during the deploy.
"""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("automations", "0007_sequence_steps"),
    ]

    operations = [
        migrations.RunSQL("SET LOCAL lock_timeout = '2s'", reverse_sql=migrations.RunSQL.noop),
        migrations.AddField(
            model_name="flowrun",
            name="timers",
            field=models.JSONField(blank=True, db_default=models.Value({}, models.JSONField()), default=dict),
        ),
    ]
