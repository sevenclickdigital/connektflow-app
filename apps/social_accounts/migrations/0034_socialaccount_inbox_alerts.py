"""Per account, which new inbox entries alert whoever has the inbox open.

Adding a column with a constant database default is a catalogue change in
PostgreSQL 16 (no table rewrite), so it holds the accounts table's lock for an
instant; lock_timeout makes the deploy fail fast instead of queueing behind a
long transaction. Existing accounts get the empty object, which means "the
defaults"; old code inserting during the deploy gets it too.
"""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("social_accounts", "0033_socialaccount_position"),
    ]

    operations = [
        migrations.RunSQL("SET LOCAL lock_timeout = '2s'", reverse_sql=migrations.RunSQL.noop),
        migrations.AddField(
            model_name="socialaccount",
            name="inbox_alerts",
            field=models.JSONField(blank=True, db_default=models.Value({}, models.JSONField()), default=dict),
        ),
    ]
