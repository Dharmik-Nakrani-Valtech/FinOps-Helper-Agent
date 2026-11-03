from urllib.parse import urlencode

from chat.login import LockoutLoginView
from django.conf import settings
from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.http import HttpRequest, HttpResponse, HttpResponseRedirect
from django.urls import include, path
from django.utils.http import url_has_allowed_host_and_scheme


def healthz(_request: HttpRequest) -> HttpResponse:
    return HttpResponse("ok")


def admin_login(request: HttpRequest) -> HttpResponseRedirect:
    """One sign-in page (with lockout) for the app and for /admin/, so the admin has no unprotected login form."""
    target = request.GET.get("next", "/admin/")
    if not url_has_allowed_host_and_scheme(
        target, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        target = "/admin/"
    return HttpResponseRedirect(f"{settings.LOGIN_URL}?{urlencode({'next': target})}")


urlpatterns = [
    path("healthz", healthz),
    path("admin/login/", admin_login),
    path("admin/", admin.site.urls),
    path("accounts/login/", LockoutLoginView.as_view(), name="login"),
    path("accounts/logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("", include("chat.urls")),
]
