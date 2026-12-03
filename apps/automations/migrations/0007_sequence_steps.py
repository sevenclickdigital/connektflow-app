"""Flow steps that take their outputs in order: where each step stopped, and the output each comment got.

Both columns are added with a constant database default, a catalogue change in
PostgreSQL 16 (no table rewrite) even on the log table, which is the large one.
Each takes its table's lock for an instant; lock_timeout makes the deploy fail
fast instead of queueing behind a long transaction. Existing rows read as an
empty object, and so do rows the previous release inserts during the deploy.
"""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("automations", "0006_rule_review_trigger"),
    ]

    operations = [
        migrations.RunSQL("SET LOCAL lock_timeout = '2s'", reverse_sql=migrations.RunSQL.noop),
        migrations.AddField(
            model_name="automationrule",
            name="sequence_cursors",
            field=models.JSONField(blank=True, db_default=models.Value({}, models.JSONField()), default=dict),
        ),
        migrations.AddField(
            model_name="automationlog",
            name="paths",
            field=models.JSONField(blank=True, db_default=models.Value({}, models.JSONField()), default=dict),
        ),
    ]
