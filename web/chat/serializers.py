"""Request validation for the JSON endpoints."""

from rest_framework import serializers

from finops_agent.config import PROJECT_ID_RE, SA_EMAIL_RE, TABLE_RE
from finops_agent.tools.assets import ASSET_TYPES, MAX_INVENTORY
from finops_agent.tools.billing import PERIODS, WINDOWS
from finops_agent.tools.checks import CHECK_GROUPS
from finops_agent.tools.metrics import MAX_DAYS, METRICS

from .workflow import FINGERPRINT_RE, STATUSES

MAX_MESSAGE_LEN = 1000


class OnboardSerializer(serializers.Serializer):
    project_id = serializers.CharField(max_length=30)
    sa_email = serializers.CharField(max_length=100, allow_blank=True, default="")
    billing_table = serializers.CharField(max_length=250)

    def validate_project_id(self, value: str) -> str:
        if not PROJECT_ID_RE.match(value):
            raise serializers.ValidationError("Not a valid GCP project ID.")
        return value

    def validate_sa_email(self, value: str) -> str:
        if value and not SA_EMAIL_RE.match(value):
            raise serializers.ValidationError("Not a valid service account email.")
        return value

    def validate_billing_table(self, value: str) -> str:
        if not TABLE_RE.match(value):
            raise serializers.ValidationError("Must look like <project>.<dataset>.<table>.")
        return value


class ChatSerializer(serializers.Serializer):
    message = serializers.CharField(max_length=MAX_MESSAGE_LEN, trim_whitespace=True)


GROUP_BY_CHOICES = ["service", "project", "sku"]  # label grouping needs a key; chat covers it


class SpendQuerySerializer(serializers.Serializer):
    period = serializers.ChoiceField(choices=list(PERIODS), default="last_30_days")
    group_by = serializers.ChoiceField(choices=GROUP_BY_CHOICES, default="service")
    n = serializers.IntegerField(min_value=1, max_value=25, default=10)


class TrendQuerySerializer(serializers.Serializer):
    window = serializers.ChoiceField(choices=sorted(WINDOWS), default="week_over_week")
    group_by = serializers.ChoiceField(choices=GROUP_BY_CHOICES, default="service")


class ResourcesQuerySerializer(serializers.Serializer):
    asset_type = serializers.ChoiceField(choices=list(ASSET_TYPES), default="compute_instance")
    limit = serializers.IntegerField(min_value=1, max_value=50, default=25)
    label_key = serializers.CharField(max_length=63, required=False, allow_blank=True, default="")
    label_value = serializers.CharField(max_length=63, required=False, allow_blank=True, default="")


class InventoryQuerySerializer(serializers.Serializer):
    limit = serializers.IntegerField(min_value=1, max_value=MAX_INVENTORY, default=MAX_INVENTORY)


class ChecksQuerySerializer(serializers.Serializer):
    check_group = serializers.ChoiceField(choices=list(CHECK_GROUPS), default="all")


class MetricsQuerySerializer(serializers.Serializer):
    metric = serializers.ChoiceField(choices=list(METRICS), default="vm_cpu")
    days = serializers.IntegerField(min_value=1, max_value=MAX_DAYS, default=7)
    limit = serializers.IntegerField(min_value=1, max_value=50, default=20)


class ReportQuerySerializer(serializers.Serializer):
    """The summary takes no parameters: it always covers the same fixed sections."""


class ForecastQuerySerializer(serializers.Serializer):
    """The forecast takes no parameters."""


class FindingStateSerializer(serializers.Serializer):
    """One decision about a finding. Title and resource are a fallback label; the server prefers its stored run."""

    fingerprint = serializers.RegexField(FINGERPRINT_RE, max_length=40)
    status = serializers.ChoiceField(choices=list(STATUSES))
    owner = serializers.CharField(max_length=100, required=False, allow_blank=True, default="")
    note = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")
    ticket_url = serializers.CharField(max_length=300, required=False, allow_blank=True, default="")
    title = serializers.CharField(max_length=200, required=False, allow_blank=True, default="")
    resource = serializers.CharField(max_length=200, required=False, allow_blank=True, allow_null=True, default="")
