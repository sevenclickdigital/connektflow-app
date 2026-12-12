"""What the user approved for an upload besides its bytes, kept on the pending upload.

A nullable column with no default is a catalogue change in PostgreSQL (no
table rewrite), so it holds the table's lock for an instant; lock_timeout
makes the deploy fail fast instead of queueing behind a long transaction.
Old code inserting during the deploy leaves the column null, which is what a
row without details holds.
"""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("media_library", "0010_rename_audio_folder"),
    ]

    operations = [
        migrations.RunSQL("SET LOCAL lock_timeout = '2s'", reverse_sql=migrations.RunSQL.noop),
        migrations.AddField(
            model_name="pendingupload",
            name="details",
            field=models.JSONField(blank=True, null=True),
        ),
    ]
