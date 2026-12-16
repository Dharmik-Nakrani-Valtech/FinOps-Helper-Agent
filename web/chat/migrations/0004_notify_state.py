from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("chat", "0003_rule_settings"),
    ]

    operations = [
        migrations.CreateModel(
            name="NotifyState",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("project_id", models.CharField(max_length=63, unique=True)),
                ("fingerprints", models.JSONField(default=list)),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
        ),
    ]
