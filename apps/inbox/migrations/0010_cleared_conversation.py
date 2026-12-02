"""The conversations a team deleted from the inbox, so a poll does not file them again.

A new, empty table: nothing the previous release reads or writes. Its foreign
key takes a brief lock on the accounts table to register the constraint (no
scan, the table is empty); lock_timeout makes the deploy fail fast instead of
queueing behind a long transaction.
"""

import uuid

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("inbox", "0009_reply_extra"),
        ("social_accounts", "0033_socialaccount_position"),
    ]

    operations = [
        migrations.RunSQL("SET LOCAL lock_timeout = '2s'", reverse_sql=migrations.RunSQL.noop),
        migrations.CreateModel(
            name="ClearedConversation",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("message_type", models.CharField(max_length=20)),
                ("sender", models.CharField(max_length=255)),
                ("post", models.CharField(blank=True, default="", max_length=255)),
                ("cleared_at", models.DateTimeField()),
                (
                    "social_account",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="cleared_conversations",
                        to="social_accounts.socialaccount",
                    ),
                ),
            ],
            options={
                "db_table": "inbox_cleared_conversation",
                "constraints": [
                    models.UniqueConstraint(
                        fields=("social_account", "message_type", "sender", "post"),
                        name="uniq_inbox_cleared_conversation",
                    )
                ],
            },
        ),
    ]
