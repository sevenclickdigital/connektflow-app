"""Which of a conversation's opportunities places it in the funnel.

Adding a column with a constant database default is a catalogue change in
PostgreSQL 16 (no table rewrite), so it holds the table's lock for an instant;
lock_timeout makes the deploy fail fast instead of queueing behind a long
transaction. Every existing opportunity is its conversation's only one, so it
is the current one through the column's default; old code inserting during the
deploy gets it too.
"""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("funnels", "0001_initial"),
    ]

    operations = [
        migrations.RunSQL("SET LOCAL lock_timeout = '2s'", reverse_sql=migrations.RunSQL.noop),
        migrations.AddField(
            model_name="opportunity",
            name="is_current",
            field=models.BooleanField(db_default=True, default=True),
        ),
    ]
