"""Run the standard FinOps checks for the deployment's project and notify a chat webhook of NEW findings.

Meant for a scheduler (for example weekly). Without --send it only prints what it would send (dry run) and changes
nothing. With --send it posts to FINOPS_NOTIFY_WEBHOOK_URL and then remembers what it reported, so the next run
mentions only findings that were not already reported.
"""

from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from chat import history, workflow
from chat.models import NotifyState
from chat.views import _deployment_connection, _rule_overrides, _stored_budgets
from finops_agent import budget, notify, rules
from finops_agent.audit import mask_project_id
from finops_agent.config import use_settings
from finops_agent.tools.checks import run_finops_checks
from finops_agent.tools.forecast import forecast_month_end


class Command(BaseCommand):
    help = "Notify a chat webhook of new FinOps rule findings (dry run unless --send)."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--send", action="store_true", help="Post to the webhook and remember what was reported.")

    def handle(self, *args: Any, **options: Any) -> None:
        send = bool(options["send"])
        try:
            cfg = notify.load_config()
            if send:
                if not cfg.webhook_url:
                    raise notify.NotifyError("FINOPS_NOTIFY_WEBHOOK_URL is not set")
                notify.validate_webhook(cfg.webhook_url, cfg.allowed_hosts)
        except notify.NotifyError as exc:
            raise CommandError(str(exc)) from None
        settings = _deployment_connection()
        if settings is None:
            raise CommandError("No project is connected for this deployment (set FINOPS_DEFAULT_* or connect one).")
        project = settings.customer_project_id
        with use_settings(settings), rules.use_threshold_overrides(_rule_overrides(settings)):
            result = run_finops_checks("all")
        if not result.get("ok"):
            raise CommandError(f"Checks failed: {result.get('error_code')}: {result.get('message')}")

        state = NotifyState.objects.filter(project_id=project).first()
        previous = set(state.fingerprints) if state else set()
        # A finding someone accepted as a risk is not announced again (it still shows on the Checks tab).
        accepted = workflow.accepted_fingerprints(project)
        reportable = [f for f in result["findings"] if notify.fingerprint(f) not in accepted]
        new, current = notify.select_new(reportable, previous, cfg.min_severity)
        # A rule that could not run reports nothing; keep what it reported before, or it would look new next time.
        skipped = {r for s in result["skipped"] for r in s["rule_ids"]}
        current |= {fp for fp in previous if fp.split(":", 1)[0] in skipped}

        label = mask_project_id(project)
        new_alerts, alert_keys, month = self._budget_alerts(settings, project, previous)
        current |= alert_keys
        if not new and not new_alerts:
            self.stdout.write(f"No new findings for {label} at severity {cfg.min_severity} or higher.")
        else:
            parts = []
            if new:
                parts.append(notify.format_message(project, new, cfg))
            if new_alerts:
                parts.append(budget.format_alert(label, month, new_alerts, cfg.include_titles))
            message = "\n\n".join(parts)
            if not send:
                self.stdout.write("Dry run (use --send to post). Message:\n" + message)
                return
            try:
                notify.post_webhook(cfg, message)
            except notify.NotifyError as exc:
                raise CommandError(str(exc)) from None
            extra = f" and {len(new_alerts)} budget alert(s)" if new_alerts else ""
            self.stdout.write(f"Sent {len(new)} new finding(s){extra} for {label}.")
        if send:
            history.record_run(project, result, "scheduled", force=True)
            NotifyState.objects.update_or_create(project_id=project, defaults={"fingerprints": sorted(current)})

    def _budget_alerts(
        self, settings: Any, project: str, previous: set[str]
    ) -> tuple[list[dict[str, Any]], set[str], str]:
        """Budget alerts not sent yet this month, the keys of all current alerts, and the month.

        Without budgets nothing is read. If the forecast fails, the alerts already sent are kept (not forgotten),
        so a billing outage does not make them look new next time.
        """
        budgets = _stored_budgets(project)
        if not budgets:
            return [], set(), ""
        with use_settings(settings):
            fc = forecast_month_end()
        if not fc.get("ok"):
            self.stderr.write(f"Budget check skipped: {fc.get('error_code')}.")
            return [], {k for k in previous if k.startswith("BUDGET:")}, ""
        alerts = budget.alerting(budget.evaluate(fc, budgets))
        keys = {budget.alert_key(fc["month"], e) for e in alerts}
        return [e for e in alerts if budget.alert_key(fc["month"], e) not in previous], keys, str(fc["month"])
