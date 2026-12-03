"""Rules that answer Google Business reviews: the ``review`` trigger, its star filter and its canvas.

Adding a column with a constant database default is a catalogue change in
PostgreSQL 16 (no table rewrite), so it holds the rules table's lock for an
instant; lock_timeout makes the deploy fail fast instead of queueing behind a
long transaction. Existing rules get an empty list and an empty canvas through the columns'
defaults, and so does old code inserting during the deploy. The trigger type's
new choice changes no SQL.
"""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("automations", "0005_seed_flow_templates"),
    ]

    operations = [
        migrations.RunSQL("SET LOCAL lock_timeout = '2s'", reverse_sql=migrations.RunSQL.noop),
        migrations.AddField(
            model_name="automationrule",
            name="review_ratings",
            field=models.JSONField(blank=True, db_default=models.Value([], models.JSONField()), default=list),
        ),
        migrations.AddField(
            model_name="automationrule",
            name="graph",
            field=models.JSONField(blank=True, db_default=models.Value({}, models.JSONField()), default=dict),
        ),
        migrations.AlterField(
            model_name="automationrule",
            name="trigger_type",
            field=models.CharField(
                choices=[("comment", "Comment on post"), ("review", "Review")], default="comment", max_length=20
            ),
        ),
    ]
