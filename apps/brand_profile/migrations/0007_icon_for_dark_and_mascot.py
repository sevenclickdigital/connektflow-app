"""The icon for dark backgrounds and the mascot's reference images, as image roles.

Only the field's choices change, which live in Python: no SQL runs.
"""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('brand_profile', '0006_focus_period'),
    ]

    operations = [
        migrations.AlterField(
            model_name='brandprofileasset',
            name='role',
            field=models.CharField(choices=[('logo_light', 'Logo for light backgrounds'), ('logo_dark', 'Logo for dark backgrounds'), ('icon', 'Icon for light backgrounds'), ('icon_dark', 'Icon for dark backgrounds'), ('logo', 'Logo variation'), ('reference', 'Visual reference'), ('mascot', 'Mascot reference')], max_length=10),
        ),
    ]
