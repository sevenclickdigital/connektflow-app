"""The audio media type. A new choice changes nothing in the database."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("media_library", "0008_group_asset_versions"),
    ]

    operations = [
        migrations.AlterField(
            model_name="mediaasset",
            name="media_type",
            field=models.CharField(
                choices=[
                    ("image", "Image"),
                    ("video", "Video"),
                    ("gif", "GIF"),
                    ("document", "Document"),
                    ("audio", "Audio"),
                ],
                max_length=20,
            ),
        ),
    ]
