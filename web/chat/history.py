"""Check history: each full rule-check run is kept (compact), so the app can show whether findings are new,
resolved or lingering over time. Stored per project; holds finding titles and resource names (the same text the
Checks tab shows) but no secrets, and only the newest MAX_RUNS runs per project."""

from __future__ import annotations

import logging
import os
from datetime import timedelta
from typing import Any

from django.utils import timezone

from finops_agent.notify import fingerprint

from .models import CheckRun

logger = logging.getLogger("finops.web")

MAX_RUNS = 200  # kept per project; older runs are deleted
MAX_FINDINGS_PER_RUN = 200
DEFAULT_MIN_MINUTES = 60  # dashboard runs closer together than this are not stored again
SHOWN_RUNS = 30


def _min_interval() -> timedelta:
    try:
        minutes = int(os.environ.get("FINOPS_HISTORY_MIN_MINUTES", DEFAULT_MIN_MINUTES))
    except ValueError:
        minutes = DEFAULT_MIN_MINUTES
    return timedelta(minutes=min(max(minutes, 0), 1440))


def record_run(project_id: str, result: dict[str, Any], source: str, *, force: bool = False) -> CheckRun | None:
    """Store one successful full check run; None when skipped (not a full run, or one was stored very recently).

    Never raises: history is a convenience and must not break the page or the scheduled job that calls it.
    """
    try:
        if not result.get("ok") or result.get("check_group") != "all":
            return None  # a partial run would make the other groups' findings look resolved
        last = CheckRun.objects.filter(project_id=project_id).order_by("-ran_at").first()
        if not force and last is not None and timezone.now() - last.ran_at < _min_interval():
            return None
        findings = [
            {
                "fp": fingerprint(f),
                "rule_id": f["rule_id"],
                "severity": f["severity"],
                "title": str(f["title"])[:200],
                "resource": str(f["resource"])[:200] if f["resource"] else None,
            }
            for f in result["findings"][:MAX_FINDINGS_PER_RUN]
        ]
        run = CheckRun.objects.create(
            project_id=project_id,
            source=source,
            findings=findings,
            skipped_rules=sorted({r for s in result["skipped"] for r in s["rule_ids"]}),
        )
        stale = CheckRun.objects.filter(project_id=project_id).order_by("-ran_at")[MAX_RUNS:]
        CheckRun.objects.filter(pk__in=[r.pk for r in stale]).delete()
        return run
    except Exception:
        logger.exception("could not record check history")
        return None


def summarize(project_id: str) -> list[dict[str, Any]]:
    """The newest runs, newest first, each with counts and what is new or resolved against the run before it.

    A rule that could not run in a run says nothing about its findings, so those are left out of new/resolved.
    """
    runs = list(CheckRun.objects.filter(project_id=project_id).order_by("-ran_at")[: SHOWN_RUNS + 1])
    if not runs:
        return []
    runs.reverse()  # oldest first, plus one extra to compare the oldest shown run against
    out: list[dict[str, Any]] = []
    for prev, run in zip([None, *runs[:-1]], runs, strict=True):
        counts = {s: sum(1 for f in run.findings if f["severity"] == s) for s in ("high", "medium", "low")}
        entry: dict[str, Any] = {
            "id": run.pk,
            "ran_at": run.ran_at.isoformat(),
            "source": run.source,
            "counts": counts,
            "total": len(run.findings),
            "skipped_rules": run.skipped_rules,
            "new": None,
            "resolved": None,
        }
        if prev is not None:
            now = {f["fp"]: f for f in run.findings}
            before = {f["fp"]: f for f in prev.findings}
            blind = set(run.skipped_rules) | set(prev.skipped_rules)
            entry["new"] = sum(1 for fp, f in now.items() if fp not in before and f["rule_id"] not in blind)
            entry["resolved"] = sum(1 for fp, f in before.items() if fp not in now and f["rule_id"] not in blind)
        out.append(entry)
    out.reverse()
    return out[:SHOWN_RUNS]
