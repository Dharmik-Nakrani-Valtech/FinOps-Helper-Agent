from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("chat", "0006_finding_workflow"),
    ]

    operations = [
        migrations.CreateModel(
            name="Budget",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("project_id", models.CharField(db_index=True, max_length=63)),
                ("currency", models.CharField(max_length=3)),
                ("amount", models.FloatField()),
                ("updated_by", models.CharField(blank=True, max_length=150)),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
            options={
                "constraints": [models.UniqueConstraint(fields=("project_id", "currency"), name="uniq_budget")],
            },
        ),
    ]
