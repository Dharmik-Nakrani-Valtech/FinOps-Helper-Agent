"""Page and JSON endpoints: connect a project, chat, recommendations and the dashboard data."""

import logging
import os
import uuid
from typing import Any

from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from google.genai.errors import ClientError
from rest_framework.permissions import BasePermission
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle
from rest_framework.views import APIView

from finops_agent import budget, rules
from finops_agent.audit import mask_project_id
from finops_agent.config import Settings, load_settings, make_settings, model_name, use_settings
from finops_agent.onboarding import check_connectivity
from finops_agent.report import build_executive_summary
from finops_agent.tools.assets import find_resources, get_inventory
from finops_agent.tools.billing import get_cost_trend, get_top_cost_drivers
from finops_agent.tools.checks import run_finops_checks
from finops_agent.tools.forecast import forecast_month_end
from finops_agent.tools.metrics import get_resource_metrics
from finops_agent.tools.recommender import NO_COMPUTE_NOTE, list_all_recommendations

from . import agent_client, history, workflow
from .models import Budget, RuleSettings, SharedConnection
from .serializers import (
    ChatSerializer,
    ChecksQuerySerializer,
    FindingStateSerializer,
    ForecastQuerySerializer,
    InventoryQuerySerializer,
    MetricsQuerySerializer,
    OnboardSerializer,
    ReportQuerySerializer,
    ResourcesQuerySerializer,
    SpendQuerySerializer,
    TrendQuerySerializer,
)

logger = logging.getLogger("finops.web")


def _chat_failure_message(exc: Exception) -> str:
    """What to tell the user when the model call fails. Only the error type and HTTP code are logged."""
    code = exc.code if isinstance(exc, ClientError) else None
    logger.error("chat failed: %s code=%s", type(exc).__name__, code)
    if code == 404:
        return (
            f"The AI model '{model_name()}' is not available to this project in location "
            f"'{os.environ.get('GOOGLE_CLOUD_LOCATION', 'global')}'. Ask an admin to set a model that works "
            "(deploy option -Model); scripts/check_model.ps1 lists the ones this project can call."
        )
    if code == 403:
        return (
            "Access to the AI model was denied. Check that the Vertex AI API is enabled and that the app's "
            "service account has roles/aiplatform.user."
        )
    if code == 429:
        return "The AI model is rate limited right now. Try again in a minute."
    return "The agent failed to answer. Try again."


def requires(permission: str) -> type[BasePermission]:
    """DRF permission: the signed-in user must hold this Django permission (superusers always do)."""

    class _Requires(BasePermission):
        message = "You do not have permission to use this. Ask an administrator for access."

        def has_permission(self, request: Request, view: Any) -> bool:
            user = request.user
            return bool(user and user.is_authenticated and user.has_perm(permission))

    return _Requires


CanViewDashboard = requires("chat.view_dashboard")
CanChat = requires("chat.use_chat")
CanConnect = requires("chat.connect_project")
CanTriage = requires("chat.triage_findings")


class OnboardThrottle(UserRateThrottle):
    """Rate limit for connecting a project."""

    scope = "onboard"


class ChatThrottle(UserRateThrottle):
    """Rate limit for chat messages."""

    scope = "chat"


class RecommendationsThrottle(UserRateThrottle):
    """Rate limit for the recommendations list."""

    scope = "recommendations"


class DashboardThrottle(UserRateThrottle):
    """Rate limit for dashboard data."""

    scope = "dashboard"


class ChecksThrottle(UserRateThrottle):
    """Rate limit for rule checks: each run makes several billing, inventory and monitoring calls."""

    scope = "checks"


class ReportThrottle(UserRateThrottle):
    """Rate limit for the executive summary: each one runs every dashboard data source."""

    scope = "report"


def _default_connection() -> Settings | None:
    """The project this deployment was set up for (non-secret, set by Terraform); None if not configured or invalid.

    It makes the connection survive sign-out, session expiry and restarts: a user only has to connect by hand
    to analyse a different project.
    """
    project = os.environ.get("FINOPS_DEFAULT_PROJECT_ID", "")
    sa_email = os.environ.get("FINOPS_DEFAULT_SA_EMAIL", "")
    table = os.environ.get("FINOPS_DEFAULT_BILLING_TABLE", "")
    if not (project and sa_email and table):
        return None
    try:
        return make_settings(project, sa_email, table)
    except ValueError:
        return None


def _shared_connection() -> Settings | None:
    """The project an administrator connected in the app, shared with every user; None if none or invalid."""
    row = SharedConnection.objects.filter(pk=1).first()
    if row is None:
        return None
    try:
        return make_settings(row.project_id, row.sa_email, row.billing_table)
    except ValueError:
        return None


def _deployment_connection() -> Settings | None:
    """What a user without a connection of their own gets: the shared connection, else the deployment default."""
    return _shared_connection() or _default_connection()


@login_required
def chat_page(request: HttpRequest) -> HttpResponse:
    """The single page: dashboard tabs, chat and connection form."""
    default = _deployment_connection()
    onboarded = "customer" in request.session or default is not None
    user = request.user
    can_dashboard = user.has_perm("chat.view_dashboard")
    can_chat = user.has_perm("chat.use_chat")
    can_connect = user.has_perm("chat.connect_project")
    can_triage = user.has_perm("chat.triage_findings")
    # First tab the user may open: the dashboard if connected, else Connection if they can connect.
    if can_dashboard and (onboarded or not can_connect):
        start = "overview"
    elif can_connect:
        start = "connection"
    elif can_chat:
        start = "chat"
    else:
        start = ""
    context = {
        "onboarded": onboarded,
        "default_project": default.customer_project_id if default and "customer" not in request.session else "",
        # dataset.table only (the project is shown separately): lets an admin spot a wrong default at a glance
        "default_table": default.billing_table.split(".", 1)[1]
        if default and "customer" not in request.session
        else "",
        "start_tab": start,
        "can_triage": can_triage,
        "has_access": bool(start),
    }
    return render(request, "chat/chat.html", context)


def _session_settings(request: Request) -> Settings | None:
    """The project the user connected in this session, else the deployment's default; None if neither."""
    cfg = request.session.get("customer")
    if cfg:
        return make_settings(cfg["project_id"], cfg["sa_email"], cfg["billing_table"])
    return _deployment_connection()


def _rule_overrides(settings: Settings) -> dict[str, Any]:
    """The threshold overrides saved for this project; empty when none, or when a stored value no longer validates."""
    row = RuleSettings.objects.filter(project_id=settings.customer_project_id).first()
    if row is None:
        return {}
    try:
        return rules.parse_overrides(row.overrides)
    except ValueError:
        logger.warning("ignoring invalid stored rule settings for %s", mask_project_id(settings.customer_project_id))
        return {}


def _stored_budgets(project_id: str) -> list[dict[str, Any]]:
    """The monthly budgets saved for this project; empty if none or if the database cannot be read."""
    try:
        rows = Budget.objects.filter(project_id=project_id).order_by("currency")
        return [{"currency": b.currency, "amount": b.amount} for b in rows]
    except Exception:
        logger.exception("could not read budgets")
        return []


class OnboardView(APIView):
    """Check the connection to a project and keep it in the user's session."""

    permission_classes = [CanConnect]
    throttle_classes = [OnboardThrottle]

    def post(self, request: Request) -> Response:
        ser = OnboardSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        try:
            settings = make_settings(d["project_id"], d["sa_email"], d["billing_table"])
        except ValueError as exc:
            return Response({"ok": False, "message": str(exc)}, status=400)
        result = check_connectivity(settings)
        if result["ok"]:
            request.session["customer"] = {
                "project_id": d["project_id"],
                "sa_email": d["sa_email"],
                "billing_table": d["billing_table"],
            }
            request.session["chat_session_id"] = str(uuid.uuid4())
            # Shared with everyone who cannot connect themselves (Viewers and Analysts), and kept across restarts.
            SharedConnection.objects.update_or_create(
                pk=1,
                defaults={
                    "project_id": d["project_id"],
                    "sa_email": d["sa_email"],
                    "billing_table": d["billing_table"],
                    "updated_by": request.user.get_username(),
                },
            )
        return Response(result, status=200 if result["ok"] else 422)


class ChatView(APIView):
    """Send a chat message to the agent team."""

    permission_classes = [CanChat]
    throttle_classes = [ChatThrottle]

    def post(self, request: Request) -> Response:
        ser = ChatSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        settings = _session_settings(request)
        if settings is None:
            return Response(
                {
                    "ok": False,
                    "message": "No project is connected. Ask an administrator to connect one (Connection tab).",
                },
                status=409,
            )
        session_id = request.session.setdefault("chat_session_id", str(uuid.uuid4()))
        try:
            with rules.use_threshold_overrides(_rule_overrides(settings)):
                answer = agent_client.ask(settings, str(request.user.pk), session_id, ser.validated_data["message"])
        except Exception as exc:
            return Response({"ok": False, "message": _chat_failure_message(exc)}, status=502)
        return Response({"ok": True, "answer": answer.text, "sources": answer.sources, "agent": answer.agent})


def _recommendation_notes(result: dict[str, Any], inventory: dict[str, Any] | None) -> list[str]:
    """Plain-language reasons shown next to the table: what could not be checked, and why it may be empty."""
    notes = list(result["warnings"])
    if not result["compute_resources_found"]:
        notes.append(NO_COMPUTE_NOTE)
    blocked = [r for r in result["recommenders"] if r["status"] == "no_permission"]
    if blocked:
        listed = "; ".join(f"{r['label']} ({r['detail'] or 'permission denied'})" for r in blocked)
        notes.append(
            f"Not checked, the read-only account lacks permission: {listed}. "
            "Grant the matching recommender viewer role (deploy option -RecommenderRoles; "
            "scripts/find_recommender_roles.ps1 finds the role for a permission) to include them."
        )
    if not result["recommendations"]:
        answered = [r for r in result["recommenders"] if r["status"] == "ok"]
        notes.append(
            f"No active recommendations were returned by the {len(answered)} recommender(s) that answered."
            if answered
            else "No recommender answered for this project's locations."
        )
        if inventory and inventory.get("ok") and inventory["by_type"]:
            top = ", ".join(
                f"{t['count']} {t['asset_type'].replace('.googleapis.com/', ' / ')}" for t in inventory["by_type"][:6]
            )
            suffix = f" (first {inventory['total']} resources)" if inventory["truncated"] else ""
            notes.append(f"What this project does contain{suffix}: {top}.")
    return notes


class RecommendationsView(APIView):
    """Every active recommendation from every supported recommender, straight from the API (no LLM)."""

    permission_classes = [CanViewDashboard]
    throttle_classes = [RecommendationsThrottle]

    def get(self, request: Request) -> Response:
        settings = _session_settings(request)
        if settings is None:
            return Response(
                {
                    "ok": False,
                    "message": "No project is connected. Ask an administrator to connect one (Connection tab).",
                },
                status=409,
            )
        with use_settings(settings):
            result = list_all_recommendations()
            # Nothing to list: show what the project does contain, so an empty tab is explained.
            inventory = get_inventory(500) if result.get("ok") and not result["recommendations"] else None
        if not result.get("ok"):
            return Response({"ok": False, "message": result.get("message", "Recommendations unavailable.")}, status=502)
        return Response(
            {
                "ok": True,
                "recommendations": result["recommendations"],
                "total_estimated_monthly_savings": result["total_estimated_monthly_savings"],
                "unquantified_count": result["unquantified_count"],
                "truncated": result["truncated"],
                "recommenders": result["recommenders"],
                "partial_errors": [
                    {"recommender_type": r["recommender_id"], "error_code": "ERROR"}
                    for r in result["recommenders"]
                    if r["status"] == "error"
                ],
                "notes": _recommendation_notes(result, inventory),
                "sources": [result["data_source"]],
            }
        )


# Tool error codes that mean "bad request" or "nothing to show"; anything else is an upstream failure.
_BAD_REQUEST_CODES = {"INVALID_PARAM", "RANGE_TOO_LARGE"}


def _tool_error(result: dict[str, Any]) -> Response:
    code = str(result.get("error_code", ""))
    status = 400 if code in _BAD_REQUEST_CODES else 200 if code == "NO_DATA" else 502
    return Response(
        {"ok": False, "error_code": code, "message": result.get("message", "The data source failed.")}, status=status
    )


class _DashboardView(APIView):
    """Read-only dashboard data straight from the fixed-SQL / API tools. No LLM, so no model cost."""

    permission_classes = [CanViewDashboard]
    throttle_classes = [DashboardThrottle]
    query_serializer: type[Any]
    project_id = ""  # set by get() for decorate(), which runs after the settings block ends

    def fetch(self, params: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError

    def decorate(self, result: dict[str, Any]) -> dict[str, Any]:
        return result

    def get(self, request: Request) -> Response:
        ser = self.query_serializer(data=request.query_params)
        ser.is_valid(raise_exception=True)
        settings = _session_settings(request)
        if settings is None:
            return Response(
                {
                    "ok": False,
                    "message": "No project is connected. Ask an administrator to connect one (Connection tab).",
                },
                status=409,
            )
        self.project_id = settings.customer_project_id
        with use_settings(settings), rules.use_threshold_overrides(_rule_overrides(settings)):
            result = self.fetch(dict(ser.validated_data))
        if not result.get("ok"):
            return _tool_error(result)
        result = self.decorate(result)
        return Response(result)


class SpendView(_DashboardView):
    """Spend grouped by service, project, SKU or label."""

    query_serializer = SpendQuerySerializer

    def fetch(self, params: dict[str, Any]) -> dict[str, Any]:
        return get_top_cost_drivers(params["period"], params["n"], params["group_by"])

    def decorate(self, result: dict[str, Any]) -> dict[str, Any]:
        # Totals cover only the returned rows; `truncated` tells the UI when that is less than everything.
        totals: dict[str, dict[str, float]] = {}
        for r in result["rows"]:
            t = totals.setdefault(r["currency"], {"gross": 0.0, "credits": 0.0, "net": 0.0})
            t["gross"] += r["gross_cost"]
            t["credits"] += r["credits"]
            t["net"] += r["net_cost"]
        result["totals"] = [{"currency": c, **t} for c, t in sorted(totals.items())]
        return result


class TrendView(_DashboardView):
    """Spend change against the previous period."""

    query_serializer = TrendQuerySerializer

    def fetch(self, params: dict[str, Any]) -> dict[str, Any]:
        return get_cost_trend(params["group_by"], params["window"])

    def decorate(self, result: dict[str, Any]) -> dict[str, Any]:
        totals: dict[str, dict[str, float]] = {}
        for r in result["rows"]:
            t = totals.setdefault(r["currency"], {"current": 0.0, "previous": 0.0})
            t["current"] += r["current_cost"]
            t["previous"] += r["previous_cost"]
        result["totals"] = [
            {"currency": c, **t, "change": t["current"] - t["previous"]} for c, t in sorted(totals.items())
        ]
        return result


class ResourcesView(_DashboardView):
    """Resources of one type, with labels."""

    query_serializer = ResourcesQuerySerializer

    def fetch(self, params: dict[str, Any]) -> dict[str, Any]:
        return find_resources(
            params["asset_type"],
            limit=params["limit"],
            label_key=params["label_key"],
            label_value=params["label_value"],
        )


class InventoryView(_DashboardView):
    """Every resource in the project, counted by type."""

    query_serializer = InventoryQuerySerializer

    def fetch(self, params: dict[str, Any]) -> dict[str, Any]:
        return get_inventory(params["limit"])


class MetricsView(_DashboardView):
    """Utilisation metrics for VMs, Cloud SQL and buckets."""

    query_serializer = MetricsQuerySerializer

    def fetch(self, params: dict[str, Any]) -> dict[str, Any]:
        return get_resource_metrics(params["metric"], params["days"], params["limit"])


class ChecksView(_DashboardView):
    """Standard FinOps rule findings (labels, low utilization, spend spikes), computed in code. No LLM."""

    throttle_classes = [ChecksThrottle]
    query_serializer = ChecksQuerySerializer

    def fetch(self, params: dict[str, Any]) -> dict[str, Any]:
        result = run_finops_checks(params["check_group"])
        history.record_run(load_settings().customer_project_id, result, "dashboard")
        return result

    def decorate(self, result: dict[str, Any]) -> dict[str, Any]:
        counts = {"high": 0, "medium": 0, "low": 0}
        for finding in result["findings"]:
            counts[finding["severity"]] += 1
        result["counts"] = counts
        result["workflow_summary"] = workflow.annotate(self.project_id, result)
        return result


class FindingStateView(APIView):
    """Record what was decided about one finding of the connected project (status, owner, note, ticket link).

    Needs the triage permission. It never changes what the rules find; the next run flags the finding as before.
    """

    permission_classes = [CanTriage]
    throttle_classes = [DashboardThrottle]

    def put(self, request: Request) -> Response:
        ser = FindingStateSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        settings = _session_settings(request)
        if settings is None:
            return Response({"ok": False, "message": "No project is connected."}, status=409)
        project = settings.customer_project_id
        try:
            state = workflow.set_state(
                project,
                d["fingerprint"],
                d["status"],
                owner=d["owner"],
                note=d["note"],
                ticket_url=d["ticket_url"],
                user=request.user.get_username(),
                fallback={"title": d["title"], "resource": d["resource"] or ""},
            )
        except ValueError as exc:
            return Response({"ok": False, "message": str(exc)}, status=400)
        logger.info(
            "finding workflow project=%s user=%s finding=%s status=%s",
            mask_project_id(project),
            request.user.pk,
            d["fingerprint"],
            d["status"],
        )
        return Response({"ok": True, "workflow": state})


class ReportView(_DashboardView):
    """Executive summary as markdown, assembled in code from spend, trend, rule findings and recommendations."""

    throttle_classes = [ReportThrottle]
    query_serializer = ReportQuerySerializer

    def fetch(self, params: dict[str, Any]) -> dict[str, Any]:
        return build_executive_summary()


class RuleSettingsView(APIView):
    """Rule thresholds for the connected project. Anyone with dashboard access reads; connecting a project is
    required to change them, because they decide what the checks flag for every user of that project."""

    throttle_classes = [DashboardThrottle]

    def get_permissions(self) -> list[BasePermission]:
        return [(CanConnect if self.request.method == "PUT" else CanViewDashboard)()]

    def _fields(self, overrides: dict[str, Any]) -> list[dict[str, Any]]:
        base = rules.base_thresholds().as_dict()
        return [
            {"key": k, "default": base[k], "value": overrides.get(k), "overridden": k in overrides}
            for k in rules.OVERRIDABLE
        ]

    def get(self, request: Request) -> Response:
        settings = _session_settings(request)
        if settings is None:
            return Response({"ok": False, "message": "No project is connected."}, status=409)
        try:
            return Response({"ok": True, "fields": self._fields(_rule_overrides(settings))})
        except ValueError as exc:  # the deployment's own FINOPS_* variables are invalid
            return Response({"ok": False, "message": str(exc)}, status=502)

    def put(self, request: Request) -> Response:
        settings = _session_settings(request)
        if settings is None:
            return Response({"ok": False, "message": "No project is connected."}, status=409)
        try:
            overrides = rules.parse_overrides(request.data.get("overrides") if hasattr(request.data, "get") else None)
        except ValueError as exc:
            return Response({"ok": False, "message": str(exc)}, status=400)
        if overrides:
            RuleSettings.objects.update_or_create(
                project_id=settings.customer_project_id,
                defaults={"overrides": overrides, "updated_by": request.user.get_username()},
            )
        else:
            RuleSettings.objects.filter(project_id=settings.customer_project_id).delete()
        logger.info(
            "rule settings changed project=%s user=%s keys=%s",
            mask_project_id(settings.customer_project_id),
            request.user.pk,
            sorted(overrides),
        )
        return Response({"ok": True, "fields": self._fields(overrides)})


class ForecastView(_DashboardView):
    """Straight-line month-end projection computed in code from the billing export. No LLM."""

    query_serializer = ForecastQuerySerializer

    def fetch(self, params: dict[str, Any]) -> dict[str, Any]:
        return forecast_month_end()

    def decorate(self, result: dict[str, Any]) -> dict[str, Any]:
        result["budgets"] = budget.evaluate(result, _stored_budgets(self.project_id))
        return result


class HistoryView(APIView):
    """Stored check runs for the connected project, newest first, with what is new or resolved in each."""

    permission_classes = [CanViewDashboard]
    throttle_classes = [DashboardThrottle]

    def get(self, request: Request) -> Response:
        settings = _session_settings(request)
        if settings is None:
            return Response({"ok": False, "message": "No project is connected."}, status=409)
        return Response({"ok": True, "runs": history.summarize(settings.customer_project_id)})


class BudgetView(APIView):
    """Monthly budgets for the connected project, per currency. Anyone with dashboard access reads; connecting a
    project is required to change them, because they decide which alerts every user and the notification see."""

    throttle_classes = [DashboardThrottle]

    def get_permissions(self) -> list[BasePermission]:
        return [(CanConnect if self.request.method == "PUT" else CanViewDashboard)()]

    def get(self, request: Request) -> Response:
        settings = _session_settings(request)
        if settings is None:
            return Response({"ok": False, "message": "No project is connected."}, status=409)
        return Response({"ok": True, "budgets": _stored_budgets(settings.customer_project_id)})

    def put(self, request: Request) -> Response:
        settings = _session_settings(request)
        if settings is None:
            return Response({"ok": False, "message": "No project is connected."}, status=409)
        try:
            budgets = budget.parse_budgets(request.data.get("budgets") if hasattr(request.data, "get") else None)
        except ValueError as exc:
            return Response({"ok": False, "message": str(exc)}, status=400)
        project = settings.customer_project_id
        with transaction.atomic():  # replace the whole set, or change nothing
            Budget.objects.filter(project_id=project).delete()
            user = request.user.get_username()
            Budget.objects.bulk_create(
                Budget(project_id=project, currency=b["currency"], amount=b["amount"], updated_by=user)
                for b in budgets
            )
        logger.info(
            "budgets changed project=%s user=%s currencies=%s",
            mask_project_id(project),
            request.user.pk,
            [b["currency"] for b in budgets],
        )
        return Response({"ok": True, "budgets": budgets})
