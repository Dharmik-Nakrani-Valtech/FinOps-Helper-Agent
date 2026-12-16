from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("chat", "0004_notify_state"),
    ]

    operations = [
        migrations.CreateModel(
            name="CheckRun",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("project_id", models.CharField(db_index=True, max_length=63)),
                ("ran_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                ("source", models.CharField(max_length=20)),
                ("findings", models.JSONField(default=list)),
                ("skipped_rules", models.JSONField(default=list)),
            ],
        ),
    ]
