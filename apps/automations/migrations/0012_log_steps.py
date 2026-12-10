from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("automations", "0011_seed_message_flow_templates"),
    ]

    operations = [
        # ADD COLUMN takes an ACCESS EXCLUSIVE lock, brief for a constant
        # default: fail fast instead of queueing behind a long transaction.
        migrations.RunSQL("SET LOCAL lock_timeout = '2s'", reverse_sql=migrations.RunSQL.noop),
        migrations.AddField(
            model_name="automationlog",
            name="steps",
            field=models.JSONField(blank=True, db_default=models.Value([], models.JSONField()), default=list),
        ),
    ]
