"""Whether a person's direct replies from the inbox go out signed with their name.

Adding a column with a constant database default is a catalogue change in
PostgreSQL 16 (no table rewrite), so it holds the users table's lock for an
instant; lock_timeout makes the deploy fail fast instead of queueing behind a
long transaction. Existing accounts get "unsigned" through the column's
default; old code inserting during the deploy gets it too.
"""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0009_user_language"),
    ]

    operations = [
        migrations.RunSQL("SET LOCAL lock_timeout = '2s'", reverse_sql=migrations.RunSQL.noop),
        migrations.AddField(
            model_name="user",
            name="sign_inbox_replies",
            field=models.BooleanField(db_default=False, default=False),
        ),
    ]
