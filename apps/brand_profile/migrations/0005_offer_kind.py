"""Whether an offer is a product or a service.

A catalogue change in PostgreSQL 16 (a column with a constant database default:
no table rewrite), so it holds the table's lock for an instant; lock_timeout
makes the deploy fail fast instead of queueing behind a long transaction. Old
code inserting during the deploy gets the empty default from the column.
"""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("brand_profile", "0004_extra_fonts"),
    ]

    operations = [
        migrations.RunSQL("SET LOCAL lock_timeout = '2s'", reverse_sql=migrations.RunSQL.noop),
        migrations.AddField(
            model_name="brandoffer",
            name="kind",
            field=models.CharField(
                blank=True,
                choices=[("product", "Product"), ("service", "Service")],
                db_default="",
                default="",
                max_length=10,
            ),
        ),
    ]
