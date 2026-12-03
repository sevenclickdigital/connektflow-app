"""Let a conversation hold several opportunities, one of them current.

"One opportunity per conversation" becomes "one current opportunity per
conversation". Both new indexes are built concurrently, so writes go on, and the
old constraint is dropped only after the new one stands: every row is current at
this point, so the two say the same and the conversation is never unguarded.
Dropping the constraint takes a brief ACCESS EXCLUSIVE lock, under lock_timeout.
Old code during the deploy keeps inserting one row per conversation, current by
the column's default, which the new index accepts.

Reversing needs every conversation back to a single opportunity; with history
written the old constraint cannot be built and the reverse fails, on purpose.
"""

from django.contrib.postgres.operations import AddIndexConcurrently
from django.db import migrations, models

TABLE = "funnels_opportunity"
KEY = "workspace_id, social_account_id, message_type, thread_sender, thread_post"
OLD = "opportunity_one_per_conversation"
NEW = "opportunity_one_current"
KEY_FIELDS = ("workspace", "social_account", "message_type", "thread_sender", "thread_post")


class Migration(migrations.Migration):
    atomic = False

    dependencies = [
        ("funnels", "0002_opportunity_is_current"),
    ]

    operations = [
        AddIndexConcurrently(
            model_name="opportunity",
            index=models.Index(fields=list(KEY_FIELDS), name="opportunity_conversation"),
        ),
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.AddConstraint(
                    model_name="opportunity",
                    constraint=models.UniqueConstraint(
                        condition=models.Q(("is_current", True)), fields=KEY_FIELDS, name=NEW
                    ),
                ),
                migrations.RemoveConstraint(model_name="opportunity", name=OLD),
            ],
            database_operations=[
                migrations.RunSQL(
                    f"CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS {NEW} ON {TABLE} ({KEY}) WHERE is_current;",
                    reverse_sql=f"DROP INDEX CONCURRENTLY IF EXISTS {NEW};",
                ),
                migrations.RunSQL(
                    f"SET LOCAL lock_timeout = '2s'; ALTER TABLE {TABLE} DROP CONSTRAINT IF EXISTS {OLD};",
                    reverse_sql=f"SET LOCAL lock_timeout = '2s'; ALTER TABLE {TABLE} ADD CONSTRAINT {OLD} UNIQUE ({KEY});",
                ),
            ],
        ),
    ]
