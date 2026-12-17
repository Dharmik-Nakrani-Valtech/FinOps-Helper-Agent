from django.db import models
from django.utils import timezone


class Access(models.Model):
    """Holds the app's custom permissions only; it has no table (managed = False) and no rows.

    Roles (groups) in roles.py bundle these permissions. Superusers have all of them.
    """

    class Meta:
        managed = False
        default_permissions = ()
        permissions = [
            ("view_dashboard", "Can view the dashboard tabs (spend, recommendations, resources, metrics)"),
            ("use_chat", "Can use the AI chat (each question costs model calls)"),
            ("connect_project", "Can connect the app to a different GCP project"),
            (
                "triage_findings",
                "Can set the status, owner and note of rule findings (accept risk, mark fixed)",
            ),
        ]


class SharedConnection(models.Model):
    """The project an administrator last connected. Users without a connection of their own (Viewers, for
    example, who cannot connect) use it. Single row, primary key 1; holds no secrets."""

    project_id = models.CharField(max_length=63)
    sa_email = models.CharField(max_length=128)
    billing_table = models.CharField(max_length=255)
    updated_by = models.CharField(max_length=150, blank=True)
    updated_at = models.DateTimeField(auto_now=True)


class RuleSettings(models.Model):
    """Rule thresholds one customer project overrides (validated by finops_agent.rules.parse_overrides).
    Keys not present fall back to the deployment's FINOPS_* variables and then the defaults. No secrets."""

    project_id = models.CharField(max_length=63, unique=True)
    overrides = models.JSONField(default=dict)
    updated_by = models.CharField(max_length=150, blank=True)
    updated_at = models.DateTimeField(auto_now=True)


class NotifyState(models.Model):
    """Which findings the last notification run already reported, so only new ones are sent again.
    Holds fingerprints (rule ID plus a hash), not resource names; no secrets."""

    project_id = models.CharField(max_length=63, unique=True)
    fingerprints = models.JSONField(default=list)
    updated_at = models.DateTimeField(auto_now=True)


class CheckRun(models.Model):
    """One stored full rule-check run (see history.py). `findings` is a compact list: fingerprint, rule ID,
    severity, title and resource name. No secrets."""

    project_id = models.CharField(max_length=63, db_index=True)
    ran_at = models.DateTimeField(auto_now_add=True, db_index=True)
    source = models.CharField(max_length=20)  # "dashboard" or "scheduled"
    findings = models.JSONField(default=list)
    skipped_rules = models.JSONField(default=list)


class FindingState(models.Model):
    """What people decided about one rule finding of one project (see workflow.py). The finding itself is still
    decided by code on every run; this only annotates it. Keyed by the finding fingerprint. No secrets."""

    project_id = models.CharField(max_length=63, db_index=True)
    fingerprint = models.CharField(max_length=40)
    status = models.CharField(max_length=20)  # in_progress, accepted or fixed; "open" is the absence of a row
    rule_id = models.CharField(max_length=20)
    title = models.CharField(max_length=200)
    resource = models.CharField(max_length=200, blank=True)
    owner = models.CharField(max_length=100, blank=True)
    note = models.CharField(max_length=500, blank=True)
    ticket_url = models.CharField(max_length=300, blank=True)
    updated_by = models.CharField(max_length=150, blank=True)
    updated_at = models.DateTimeField(auto_now=True)
    status_changed_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["project_id", "fingerprint"], name="uniq_finding_state")]


class Budget(models.Model):
    """A monthly budget for one project and currency; the forecast is compared with it (finops_agent.budget)."""

    project_id = models.CharField(max_length=63, db_index=True)
    currency = models.CharField(max_length=3)
    amount = models.FloatField()
    updated_by = models.CharField(max_length=150, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["project_id", "currency"], name="uniq_budget")]
