import django.utils.timezone
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("chat", "0005_check_run"),
    ]

    operations = [
        migrations.AlterModelOptions(
            name="access",
            options={
                "default_permissions": (),
                "managed": False,
                "permissions": [
                    ("view_dashboard", "Can view the dashboard tabs (spend, recommendations, resources, metrics)"),
                    ("use_chat", "Can use the AI chat (each question costs model calls)"),
                    ("connect_project", "Can connect the app to a different GCP project"),
                    (
                        "triage_findings",
                        "Can set the status, owner and note of rule findings (accept risk, mark fixed)",
                    ),
                ],
            },
        ),
        migrations.CreateModel(
            name="FindingState",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("project_id", models.CharField(db_index=True, max_length=63)),
                ("fingerprint", models.CharField(max_length=40)),
                ("status", models.CharField(max_length=20)),
                ("rule_id", models.CharField(max_length=20)),
                ("title", models.CharField(max_length=200)),
                ("resource", models.CharField(blank=True, max_length=200)),
                ("owner", models.CharField(blank=True, max_length=100)),
                ("note", models.CharField(blank=True, max_length=500)),
                ("ticket_url", models.CharField(blank=True, max_length=300)),
                ("updated_by", models.CharField(blank=True, max_length=150)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("status_changed_at", models.DateTimeField(default=django.utils.timezone.now)),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(fields=("project_id", "fingerprint"), name="uniq_finding_state")
                ],
            },
        ),
    ]
