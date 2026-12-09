"""The focus's first day and the calendar campaign it shows as.

Two nullable columns with no default, constraint or index (the campaign is a
plain pointer): a catalogue change that holds the table's lock for an instant;
lock_timeout makes the deploy fail fast instead of queueing behind a long
transaction. Old code neither reads nor writes them.
"""

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('brand_profile', '0005_offer_kind'),
        ('calendar', '0011_seed_more_date_segments'),
    ]

    operations = [
        migrations.RunSQL("SET LOCAL lock_timeout = '2s'", reverse_sql=migrations.RunSQL.noop),
        migrations.AddField(
            model_name='brandprofile',
            name='focus_event',
            field=models.ForeignKey(blank=True, db_constraint=False, db_index=False, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='calendar.customcalendarevent'),
        ),
        migrations.AddField(
            model_name='brandprofile',
            name='focus_from',
            field=models.DateField(blank=True, null=True),
        ),
    ]
