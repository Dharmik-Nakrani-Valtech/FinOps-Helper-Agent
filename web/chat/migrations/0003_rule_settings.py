from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("chat", "0002_shared_connection"),
    ]

    operations = [
        migrations.CreateModel(
            name="RuleSettings",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("project_id", models.CharField(max_length=63, unique=True)),
                ("overrides", models.JSONField(default=dict)),
                ("updated_by", models.CharField(blank=True, max_length=150)),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
        ),
    ]
