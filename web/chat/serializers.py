from rest_framework import serializers

from finops_agent.config import PROJECT_ID_RE, SA_EMAIL_RE, TABLE_RE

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
