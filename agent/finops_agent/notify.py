"""Outbound notification of new rule findings to a chat webhook (Slack-style incoming webhook).

This is the app's only outbound write path, so it is deliberately narrow:
- the webhook URL is a secret read from the environment only (never stored in the database, shown or logged);
- HTTPS to an explicitly allowed host only (no default allow-list, so nothing is sent until one is configured);
- no redirects, a short timeout, a fixed JSON body of plain text built here from rule findings;
- by default only counts and rule IDs leave the app; finding titles (which name resources) are opt-in.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import re
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

from .audit import mask_text

SEVERITY_RANK = {"low": 0, "medium": 1, "high": 2}
MAX_LISTED = 5
MAX_TEXT = 1500
TIMEOUT_SECONDS = 10


class NotifyError(Exception):
    """A configuration or delivery problem. The message never contains the webhook URL."""


@dataclass(frozen=True)
class NotifyConfig:
    webhook_url: str = ""
    allowed_hosts: tuple[str, ...] = ()
    min_severity: str = "medium"
    include_titles: bool = False
    app_url: str = ""


def validate_webhook(url: str, allowed_hosts: tuple[str, ...]) -> None:
    """Raise NotifyError unless the URL is https, on an allowed host, without credentials or a custom port."""
    if not allowed_hosts:
        raise NotifyError("FINOPS_NOTIFY_ALLOWED_HOSTS is not set; nothing is sent until allowed hosts are listed")
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or not host:
        raise NotifyError("the webhook URL must be an https URL")
    if parsed.username or parsed.password or parsed.port not in (None, 443):
        raise NotifyError("the webhook URL must not carry credentials or a custom port")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        raise NotifyError("the webhook host must be a name, not an IP address")
    if not any(host == h or host.endswith("." + h) for h in allowed_hosts):
        raise NotifyError("the webhook host is not in FINOPS_NOTIFY_ALLOWED_HOSTS")


def load_config() -> NotifyConfig:
    """Notification settings from FINOPS_NOTIFY_* variables. Raises NotifyError for invalid values."""
    hosts = tuple(
        h.strip().lower().lstrip(".")
        for h in os.environ.get("FINOPS_NOTIFY_ALLOWED_HOSTS", "").split(",")
        if h.strip()
    )
    if not all("." in h and re.fullmatch(r"[a-z0-9.-]+", h) for h in hosts):
        raise NotifyError("FINOPS_NOTIFY_ALLOWED_HOSTS must be comma-separated domain names such as example.com")
    severity = os.environ.get("FINOPS_NOTIFY_MIN_SEVERITY", "medium").strip().lower()
    if severity not in SEVERITY_RANK:
        raise NotifyError("FINOPS_NOTIFY_MIN_SEVERITY must be low, medium or high")
    app_url = os.environ.get("FINOPS_APP_URL", "").strip()
    if app_url and urlparse(app_url).scheme != "https":
        raise NotifyError("FINOPS_APP_URL must be an https URL")
    return NotifyConfig(
        webhook_url=os.environ.get("FINOPS_NOTIFY_WEBHOOK_URL", "").strip(),
        allowed_hosts=hosts,
        min_severity=severity,
        include_titles=os.environ.get("FINOPS_NOTIFY_INCLUDE_TITLES", "").strip().lower() in {"1", "true", "yes"},
        app_url=app_url,
    )


def fingerprint(finding: dict[str, Any]) -> str:
    """Stable identity of a finding across runs: the rule plus the resource, or the digit-free title for group findings.

    Numbers are left out on purpose: a percentage or count that moves week to week is the same finding.
    """
    key = finding["resource"] or re.sub(r"\d+", "#", finding["title"])
    digest = hashlib.sha256(f"{finding['rule_id']}|{key}".encode()).hexdigest()[:16]
    return f"{finding['rule_id']}:{digest}"


def select_new(
    findings: list[dict[str, Any]], previous: set[str], min_severity: str
) -> tuple[list[dict[str, Any]], set[str]]:
    """The reportable findings not seen on the last run, and the fingerprints of all reportable findings now."""
    floor = SEVERITY_RANK[min_severity]
    reportable = [f for f in findings if SEVERITY_RANK[f["severity"]] >= floor]
    current = {fingerprint(f) for f in reportable}
    new = [f for f in reportable if fingerprint(f) not in previous]
    new.sort(key=lambda f: -SEVERITY_RANK[f["severity"]])
    return new, current


def format_message(project: str, new: list[dict[str, Any]], cfg: NotifyConfig) -> str:
    """Plain-text message. Counts and rule IDs only unless titles are enabled; no savings figures are ever included."""
    by_sev = {s: sum(1 for f in new if f["severity"] == s) for s in ("high", "medium", "low")}
    counts = ", ".join(f"{n} {s}" for s, n in by_sev.items() if n)
    lines = [f"FinOps Helper: {len(new)} new finding(s) for {mask_text(project)} ({counts})."]
    if cfg.include_titles:
        for f in new[:MAX_LISTED]:
            lines.append(f"- [{f['severity']}] {f['rule_id']}: {mask_text(' '.join(str(f['title']).split()))}")
        if len(new) > MAX_LISTED:
            lines.append(f"- and {len(new) - MAX_LISTED} more")
    else:
        rule_counts: dict[str, int] = {}
        for f in new:
            rule_counts[f["rule_id"]] = rule_counts.get(f["rule_id"], 0) + 1
        lines.append("Rules: " + ", ".join(f"{r} x{n}" for r, n in sorted(rule_counts.items())) + ".")
    lines.append(f"Details: {cfg.app_url} (Checks tab)." if cfg.app_url else "Details: open the Checks tab.")
    return "\n".join(lines)[:MAX_TEXT]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None  # a redirect would send the body to a host that was never validated


def post_webhook(cfg: NotifyConfig, text: str) -> None:
    """POST {"text": ...} to the validated webhook. Raises NotifyError without the URL in the message."""
    validate_webhook(cfg.webhook_url, cfg.allowed_hosts)
    request = urllib.request.Request(  # noqa: S310 (scheme and host validated above)
        cfg.webhook_url,
        data=json.dumps({"text": text}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.build_opener(_NoRedirect).open(request, timeout=TIMEOUT_SECONDS) as response:
            status = response.status
    except urllib.error.HTTPError as exc:
        raise NotifyError(f"the webhook answered HTTP {exc.code}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise NotifyError(f"the webhook call failed ({type(exc).__name__})") from None
    if not 200 <= status < 300:
        raise NotifyError(f"the webhook answered HTTP {status}")
