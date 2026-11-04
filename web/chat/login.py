"""Sign-in with brute-force lockout, for when the Cloud Run URL is reachable from the internet.

Failures are counted per username (not per IP: behind Cloud Run the client address is not reliably available, and a
spoofed X-Forwarded-For would defeat an IP key). After MAX_FAILURES wrong attempts inside LOCK_SECONDS the username
is locked until the window ends, even for the right password, and no password check is made while locked.
The counter lives in the per-instance cache, so an attacker spreading requests over several instances gets a few
more tries; long random passwords (the bootstrap admin's is 64 characters) are what really stop guessing.
A known username can be locked for a few minutes by someone else; that is the cost of this design.
"""

import hashlib
from typing import Any

from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.views import LoginView
from django.core.cache import cache
from django.http import HttpRequest, HttpResponse

MAX_FAILURES = 5
LOCK_SECONDS = 300


def _key(username: str) -> str:
    digest = hashlib.sha256(username.strip().lower().encode()).hexdigest()[:32]
    return f"login-failures:{digest}"


class LockoutLoginView(LoginView):
    """Login that locks an account for a while after repeated failed attempts."""

    def _username(self, request: HttpRequest) -> str:
        return request.POST.get("username", "")[:150]

    def post(self, request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
        if cache.get(_key(self._username(request)), 0) >= MAX_FAILURES:
            form = AuthenticationForm(request)  # unbound on purpose: the password is not checked while locked
            message = f"Too many failed sign-in attempts. Try again in {LOCK_SECONDS // 60} minutes."
            return self.render_to_response(self.get_context_data(form=form, lockout_message=message), status=429)
        return super().post(request, *args, **kwargs)

    def form_invalid(self, form: AuthenticationForm) -> HttpResponse:
        key = _key(self._username(self.request))
        cache.add(key, 0, LOCK_SECONDS)  # starts the window on the first failure only
        try:
            cache.incr(key)
        except ValueError:  # the window expired between add and incr
            cache.set(key, 1, LOCK_SECONDS)
        return super().form_invalid(form)

    def form_valid(self, form: AuthenticationForm) -> HttpResponse:
        cache.delete(_key(self._username(self.request)))
        return super().form_valid(form)
