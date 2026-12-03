"""What a rule that answers private messages keeps: which messages, and whether only a person's first.

Adding a column with a constant database default is a catalogue change in
PostgreSQL 16 (no table rewrite), so it holds the rules table's lock for an
instant; lock_timeout makes the deploy fail fast instead of queueing behind a
long transaction. Existing rules get the defaults through the columns, and so
does old code inserting during the deploy. The new ``trigger_type`` choice
changes nothing in the database.
"""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("automations", "0009_templates_wait_and_end"),
    ]

    operations = [
        migrations.RunSQL("SET LOCAL lock_timeout = '2s'", reverse_sql=migrations.RunSQL.noop),
        migrations.AddField(
            model_name="automationrule",
            name="first_message_only",
            field=models.BooleanField(db_default=False, default=False),
        ),
        migrations.AddField(
            model_name="automationrule",
            name="message_source",
            field=models.CharField(
                blank=True,
                choices=[
                    ("story_reply", "Reply to a story"),
                    ("story_mention", "Mention in a story"),
                    ("share", "Post shared in a message"),
                    ("ad", "Click on an ad that opens a conversation"),
                ],
                db_default="",
                default="",
                max_length=20,
            ),
        ),
        migrations.AlterField(
            model_name="automationrule",
            name="trigger_type",
            field=models.CharField(
                choices=[("comment", "Comment on post"), ("review", "Review"), ("message", "Direct message")],
                default="comment",
                max_length=20,
            ),
        ),
    ]
