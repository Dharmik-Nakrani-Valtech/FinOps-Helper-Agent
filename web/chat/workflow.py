"""Finding workflow: people record what they decided about a rule finding (in progress, accepted risk, fixed) with an
owner, a note and a ticket link. The rules still decide which findings exist and how severe they are on every run;
this only annotates them, and an annotation never hides or re-rates a finding. Stored per project, keyed by the
finding fingerprint (rule ID plus resource, or the digit-free title; see finops_agent.notify.fingerprint)."""

from __future__ import annotations

import logging
import re
from typing import Any
from urllib.parse import urlparse

from django.utils import timezone

from finops_agent.notify import fingerprint

from .models import CheckRun, FindingState

logger = logging.getLogger("finops.web")

STATUSES = ("open", "in_progress", "accepted", "fixed")  # "open" means no decision: it removes the stored row
FINGERPRINT_RE = re.compile(r"^[A-Z]{2,6}-\d{3}:[0-9a-f]{16}$")
MAX_URL = 300
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def clean_text(value: str) -> str:
    """Single-line text without control characters (shown only through textContent, never as HTML)."""
    return " ".join(_CONTROL.sub(" ", value).split())


def validate_ticket_url(url: str) -> str:
    """An https link to a ticket or page, or ''. Rejects other schemes, credentials in the URL and odd characters."""
    url = url.strip()
    if not url:
        return ""
    parsed = urlparse(url)
    if len(url) > MAX_URL or parsed.scheme != "https" or not parsed.hostname:
        raise ValueError("the ticket link must be an https URL")
    if parsed.username or parsed.password or re.search(r"[\s<>\"'\\]", url) or _CONTROL.search(url):
        raise ValueError("the ticket link must not contain credentials, spaces or special characters")
    return url


def _view(row: FindingState, present: bool) -> dict[str, Any]:
    return {
        "status": row.status,
        "owner": row.owner,
        "note": row.note,
        "ticket_url": row.ticket_url,
        "updated_by": row.updated_by,
        "updated_at": row.updated_at.isoformat(),
        "changed_at": row.status_changed_at.isoformat(),
        # Marked fixed, yet the rules still flag it. Billing and 14-day CPU data lag, so for a few days this can be
        # normal; if it persists the fix did not work.
        "still_detected": present and row.status == "fixed",
    }


def annotate(project_id: str, result: dict[str, Any]) -> dict[str, Any] | None:
    """Add `fp` and `workflow` to every finding of a check result; return the found-versus-actioned summary.

    The summary is only built for a full run (a partial run cannot tell fixed from not checked). Never raises:
    the workflow is an add-on and must not break the checks page.
    """
    findings = result["findings"]
    try:
        for f in findings:
            f["fp"] = fingerprint(f)
        rows = {r.fingerprint: r for r in FindingState.objects.filter(project_id=project_id)}
        present = {f["fp"] for f in findings}
        for f in findings:
            row = rows.get(f["fp"])
            f["workflow"] = _view(row, True) if row else None
        if result.get("check_group") != "all":
            return None
        blind = {r for s in result["skipped"] for r in s["rule_ids"]}  # a rule that did not run says nothing
        counts = {"open": 0, "in_progress": 0, "accepted": 0, "still_detected": 0, "confirmed_fixed": 0, "gone": 0}
        for f in findings:
            w = f["workflow"]
            key = "open" if w is None else "still_detected" if w["still_detected"] else w["status"]
            counts[key] += 1
        for fp, row in rows.items():
            if fp in present or row.rule_id in blind:
                continue
            counts["confirmed_fixed" if row.status == "fixed" else "gone"] += 1
        return counts
    except Exception:
        logger.exception("could not read the finding workflow")
        for f in findings:
            f.setdefault("workflow", None)
        return None


def accepted_fingerprints(project_id: str) -> set[str]:
    """Findings a person accepted as a risk; notifications skip them (they still show on the Checks tab)."""
    try:
        return set(
            FindingState.objects.filter(project_id=project_id, status="accepted").values_list("fingerprint", flat=True)
        )
    except Exception:
        logger.exception("could not read accepted findings")
        return set()


def _snapshot(project_id: str, fp: str) -> dict[str, str] | None:
    """Title and resource of a finding as the newest stored full run recorded it."""
    run = CheckRun.objects.filter(project_id=project_id).order_by("-ran_at").first()
    for f in run.findings if run else []:
        if f["fp"] == fp:
            return {"title": f["title"], "resource": f["resource"] or ""}
    return None


def set_state(
    project_id: str,
    fp: str,
    status: str,
    *,
    owner: str,
    note: str,
    ticket_url: str,
    user: str,
    fallback: dict[str, str],
) -> dict[str, Any] | None:
    """Create or update the decision for one finding; 'open' clears it. Raises ValueError with a plain message.

    Accepting a risk needs a written reason. Title and resource come from the newest stored run when it has the
    finding, else from `fallback` (what the page showed), so a row is never an empty label.
    """
    if not FINGERPRINT_RE.match(fp):
        raise ValueError("not a finding fingerprint")
    if status not in STATUSES:
        raise ValueError(f"status must be one of {list(STATUSES)}")
    if status == "open":
        FindingState.objects.filter(project_id=project_id, fingerprint=fp).delete()
        return None
    owner, note = clean_text(owner)[:100], clean_text(note)[:500]
    ticket = validate_ticket_url(ticket_url)
    if status == "accepted" and not note:
        raise ValueError("write a short reason in the note to accept a risk")
    snap = _snapshot(project_id, fp) or fallback
    existing = FindingState.objects.filter(project_id=project_id, fingerprint=fp).first()
    changed = existing is None or existing.status != status
    row, _ = FindingState.objects.update_or_create(
        project_id=project_id,
        fingerprint=fp,
        defaults={
            "status": status,
            "rule_id": fp.split(":", 1)[0],
            "title": clean_text(snap.get("title", ""))[:200],
            "resource": clean_text(snap.get("resource", ""))[:200],
            "owner": owner,
            "note": note,
            "ticket_url": ticket,
            "updated_by": user[:150],
            **({"status_changed_at": timezone.now()} if changed else {}),
        },
    )
    return _view(row, False)
