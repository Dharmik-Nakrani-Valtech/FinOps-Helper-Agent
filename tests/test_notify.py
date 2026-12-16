"""Findings notification: URL validation, new-finding selection, message content, and the management command."""

import io
import urllib.error
from unittest.mock import MagicMock, patch

import pytest
from chat.models import NotifyState
from django.core.management import call_command
from django.core.management.base import CommandError

from fakes import installed_fakes
from finops_agent import notify

HOSTS = ("example.com",)
GOOD = "https://hooks.example.com/services/T000/B000/SECRETTOKEN"


def _f(rule="LBL-001", severity="low", resource=None, title="3 of 5 Instance resources lack required labels"):
    return {"rule_id": rule, "severity": severity, "resource": resource, "title": title}


# ---- URL validation


@pytest.mark.parametrize(
    ("url", "hosts", "why"),
    [
        (GOOD, (), "not set"),
        ("http://hooks.example.com/x", HOSTS, "https"),
        ("https://hooks.example.org/x", HOSTS, "not in"),
        ("https://evilexample.com/x", HOSTS, "not in"),  # a suffix must match on a dot boundary
        ("https://user:pw@hooks.example.com/x", HOSTS, "credentials"),
        ("https://hooks.example.com:8443/x", HOSTS, "custom port"),
        ("https://127.0.0.1/x", ("127.0.0.1",), "IP address"),
        ("https://example.com.evil.io/x", HOSTS, "not in"),
        ("", HOSTS, "https"),
    ],
)
def test_validate_webhook_rejects_unsafe_urls(url, hosts, why):
    with pytest.raises(notify.NotifyError, match=why):
        notify.validate_webhook(url, hosts)


def test_validate_webhook_accepts_the_domain_and_its_subdomains():
    notify.validate_webhook(GOOD, HOSTS)
    notify.validate_webhook("https://example.com/x", HOSTS)


def test_config_defaults_to_sending_nothing_and_validates_values(monkeypatch):
    for name in (
        "FINOPS_NOTIFY_WEBHOOK_URL",
        "FINOPS_NOTIFY_ALLOWED_HOSTS",
        "FINOPS_NOTIFY_MIN_SEVERITY",
        "FINOPS_NOTIFY_INCLUDE_TITLES",
        "FINOPS_APP_URL",
    ):
        monkeypatch.delenv(name, raising=False)
    cfg = notify.load_config()
    assert cfg.webhook_url == "" and cfg.allowed_hosts == () and cfg.min_severity == "medium"
    assert cfg.include_titles is False
    monkeypatch.setenv("FINOPS_NOTIFY_MIN_SEVERITY", "urgent")
    with pytest.raises(notify.NotifyError, match="MIN_SEVERITY"):
        notify.load_config()
    monkeypatch.setenv("FINOPS_NOTIFY_MIN_SEVERITY", "low")
    monkeypatch.setenv("FINOPS_NOTIFY_ALLOWED_HOSTS", "not a host")
    with pytest.raises(notify.NotifyError, match="ALLOWED_HOSTS"):
        notify.load_config()
    monkeypatch.setenv("FINOPS_NOTIFY_ALLOWED_HOSTS", ".Example.com, other.org")
    monkeypatch.setenv("FINOPS_APP_URL", "http://app")
    with pytest.raises(notify.NotifyError, match="APP_URL"):
        notify.load_config()


# ---- selection and message


def test_fingerprint_ignores_numbers_that_change_between_runs():
    a = _f(title="3 of 5 Instance resources lack required labels")
    b = _f(title="4 of 6 Instance resources lack required labels")
    assert notify.fingerprint(a) == notify.fingerprint(b)
    assert notify.fingerprint(_f(rule="UTIL-001", resource="vm-1")) != notify.fingerprint(
        _f(rule="UTIL-001", resource="vm-2")
    )


def test_select_new_filters_by_severity_and_remembers_what_was_seen():
    findings = [_f(severity="low"), _f(rule="SPEND-001", severity="medium", resource="Run")]
    new, current = notify.select_new(findings, set(), "medium")
    assert [f["rule_id"] for f in new] == ["SPEND-001"] and len(current) == 1
    new_again, _ = notify.select_new(findings, current, "medium")
    assert new_again == []
    new_low, current_low = notify.select_new(findings, current, "low")
    assert [f["rule_id"] for f in new_low] == ["LBL-001"] and len(current_low) == 2


def test_message_has_counts_and_rule_ids_but_no_resource_names_by_default():
    new = [_f(rule="UTIL-001", severity="medium", resource="secret-vm", title="Low CPU utilization on VM secret-vm")]
    text = notify.format_message("demo-sandbox-0001", new, notify.NotifyConfig())
    assert "1 new finding(s)" in text and "UTIL-001 x1" in text and "1 medium" in text
    assert "secret-vm" not in text and "demo-sandbox-0001" not in text  # the project ID is masked
    with_titles = notify.format_message("demo-sandbox-0001", new, notify.NotifyConfig(include_titles=True))
    assert "Low CPU utilization on VM secret-vm" in with_titles


def test_message_lists_at_most_five_titles():
    new = [_f(rule="UTIL-001", severity="low", resource=f"vm-{i}", title=f"Low CPU on vm-{i}") for i in range(8)]
    text = notify.format_message("demo-sandbox-0001", new, notify.NotifyConfig(include_titles=True))
    assert text.count("- [low]") == 5 and "and 3 more" in text


# ---- delivery


def _cfg():
    return notify.NotifyConfig(webhook_url=GOOD, allowed_hosts=HOSTS)


def test_post_sends_fixed_json_to_the_validated_url_without_redirects():
    response = MagicMock(status=200)
    opener = MagicMock()
    opener.open.return_value.__enter__.return_value = response
    with patch.object(notify.urllib.request, "build_opener", return_value=opener) as build:
        notify.post_webhook(_cfg(), "hello")
    request = opener.open.call_args.args[0]
    assert request.full_url == GOOD and request.data == b'{"text": "hello"}' and request.get_method() == "POST"
    assert opener.open.call_args.kwargs["timeout"] == notify.TIMEOUT_SECONDS
    assert any(h is notify._NoRedirect for h in build.call_args.args)


@pytest.mark.parametrize(
    "error",
    [
        urllib.error.HTTPError(GOOD, 404, "nope", None, io.BytesIO()),
        urllib.error.URLError("dns"),
        TimeoutError(),
    ],
)
def test_delivery_errors_never_leak_the_url(error):
    opener = MagicMock()
    opener.open.side_effect = error
    with patch.object(notify.urllib.request, "build_opener", return_value=opener):
        with pytest.raises(notify.NotifyError) as exc:
            notify.post_webhook(_cfg(), "x")
    assert "SECRETTOKEN" not in str(exc.value) and "hooks.example.com" not in str(exc.value)


def test_post_refuses_an_unvalidated_url_before_any_network_call():
    with patch.object(notify.urllib.request, "build_opener") as build:
        with pytest.raises(notify.NotifyError):
            notify.post_webhook(notify.NotifyConfig(webhook_url="http://x.example.com", allowed_hosts=HOSTS), "x")
    build.assert_not_called()


def test_a_redirect_is_not_followed():
    assert notify._NoRedirect().redirect_request() is None


# ---- command


@pytest.fixture
def env(monkeypatch, db):
    monkeypatch.setenv("FINOPS_DEFAULT_PROJECT_ID", "demo-sandbox-0001")
    monkeypatch.setenv("FINOPS_DEFAULT_SA_EMAIL", "finops-ro@demo-sandbox-0001.iam.gserviceaccount.com")
    monkeypatch.setenv("FINOPS_DEFAULT_BILLING_TABLE", "demo-sandbox-0001.billing.tbl")
    monkeypatch.setenv("FINOPS_RECOMMENDER_LOCATIONS", "us-central1-a")
    monkeypatch.setenv("FINOPS_NOTIFY_WEBHOOK_URL", GOOD)
    monkeypatch.setenv("FINOPS_NOTIFY_ALLOWED_HOSTS", "example.com")
    monkeypatch.setenv("FINOPS_NOTIFY_MIN_SEVERITY", "low")
    with installed_fakes():
        yield monkeypatch


def _run(*args):
    out = io.StringIO()
    call_command("notify_findings", *args, stdout=out)
    return out.getvalue()


def test_dry_run_prints_the_message_and_changes_nothing(env):
    with patch.object(notify, "post_webhook") as post:
        text = _run()
    post.assert_not_called()
    assert "Dry run" in text and "LBL-001 x3" in text
    assert NotifyState.objects.count() == 0 and "SECRETTOKEN" not in text


def test_send_posts_once_then_only_new_findings(env):
    with patch.object(notify, "post_webhook") as post:
        assert "Sent 3 new finding(s)" in _run("--send")
        assert "No new findings" in _run("--send")  # the same findings are not repeated
    assert post.call_count == 1
    assert NotifyState.objects.get(project_id="demo-sandbox-0001").fingerprints


def test_a_failed_send_keeps_the_findings_new_for_the_next_run(env):
    with patch.object(notify, "post_webhook", side_effect=notify.NotifyError("the webhook answered HTTP 500")):
        with pytest.raises(CommandError, match="HTTP 500"):
            _run("--send")
    assert NotifyState.objects.count() == 0


def test_send_needs_a_webhook_on_an_allowed_host(env):
    env.setenv("FINOPS_NOTIFY_ALLOWED_HOSTS", "other.org")
    with pytest.raises(CommandError, match="not in FINOPS_NOTIFY_ALLOWED_HOSTS"):
        _run("--send")
    env.delenv("FINOPS_NOTIFY_WEBHOOK_URL")
    with pytest.raises(CommandError, match="WEBHOOK_URL is not set"):
        _run("--send")


def test_findings_of_a_skipped_rule_are_remembered_not_forgotten(env):
    with patch.object(notify, "post_webhook"):
        _run("--send")
        before = set(NotifyState.objects.get(project_id="demo-sandbox-0001").fingerprints)
        failing = {"ok": False, "error_code": "PERMISSION_DENIED", "message": "no access"}
        env.setattr("finops_agent.tools.checks.get_inventory", lambda limit: failing)
        _run("--send")
    after = set(NotifyState.objects.get(project_id="demo-sandbox-0001").fingerprints)
    assert before and before <= after  # LBL-001 could not run, so what it reported before is kept
