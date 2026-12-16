"""Run the standard FinOps checks for the deployment's project and notify a chat webhook of NEW findings.

Meant for a scheduler (for example weekly). Without --send it only prints what it would send (dry run) and changes
nothing. With --send it posts to FINOPS_NOTIFY_WEBHOOK_URL and then remembers what it reported, so the next run
mentions only findings that were not already reported.
"""

from typing import Any

from chat import history
from chat.models import NotifyState
from chat.views import _deployment_connection, _rule_overrides
from django.core.management.base import BaseCommand, CommandError, CommandParser

from finops_agent import notify, rules
from finops_agent.audit import mask_project_id
from finops_agent.config import use_settings
from finops_agent.tools.checks import run_finops_checks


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
        new, current = notify.select_new(result["findings"], previous, cfg.min_severity)
        # A rule that could not run reports nothing; keep what it reported before, or it would look new next time.
        skipped = {r for s in result["skipped"] for r in s["rule_ids"]}
        current |= {fp for fp in previous if fp.split(":", 1)[0] in skipped}

        label = mask_project_id(project)
        if not new:
            self.stdout.write(f"No new findings for {label} at severity {cfg.min_severity} or higher.")
        else:
            message = notify.format_message(project, new, cfg)
            if not send:
                self.stdout.write("Dry run (use --send to post). Message:\n" + message)
                return
            try:
                notify.post_webhook(cfg, message)
            except notify.NotifyError as exc:
                raise CommandError(str(exc)) from None
            self.stdout.write(f"Sent {len(new)} new finding(s) for {label}.")
        if send:
            history.record_run(project, result, "scheduled", force=True)
            NotifyState.objects.update_or_create(project_id=project, defaults={"fingerprints": sorted(current)})
