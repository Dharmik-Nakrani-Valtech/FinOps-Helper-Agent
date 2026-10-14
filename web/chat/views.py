import uuid

from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle
from rest_framework.views import APIView

from finops_agent.config import Settings, backend_is_fake, load_settings, make_settings
from finops_agent.onboarding import check_connectivity

from . import agent_client
from .serializers import ChatSerializer, OnboardSerializer


class OnboardThrottle(UserRateThrottle):
    scope = "onboard"


class ChatThrottle(UserRateThrottle):
    scope = "chat"


@login_required
def chat_page(request: HttpRequest) -> HttpResponse:
    context = {"onboarded": "customer" in request.session, "fake_backend": backend_is_fake()}
    return render(request, "chat/chat.html", context)


def _session_settings(request: Request) -> Settings | None:
    """Per-session customer config (non-secret). In fake mode, env defaults are used without onboarding."""
    cfg = request.session.get("customer")
    if cfg:
        return make_settings(cfg["project_id"], cfg["sa_email"], cfg["billing_table"])
    if backend_is_fake():
        return load_settings()
    return None


class OnboardView(APIView):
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
        return Response(result, status=200 if result["ok"] else 422)


class ChatView(APIView):
    throttle_classes = [ChatThrottle]

    def post(self, request: Request) -> Response:
        ser = ChatSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        settings = _session_settings(request)
        if settings is None:
            return Response(
                {"ok": False, "message": "Onboard a customer project first (POST /api/onboard)."}, status=409
            )
        session_id = request.session.setdefault("chat_session_id", str(uuid.uuid4()))
        try:
            answer = agent_client.ask(settings, str(request.user.pk), session_id, ser.validated_data["message"])
        except Exception:
            return Response({"ok": False, "message": "The agent failed to answer. Try again."}, status=502)
        return Response({"ok": True, "answer": answer.text, "sources": answer.sources})
