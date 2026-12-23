from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import distinct, func, select
from sqlalchemy.orm import Session

from .db import ExtractionRun, FieldCandidate, Page

TERMINAL_STATUSES = {"completed", "failed", "cancelled"}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def progress_data(run: ExtractionRun) -> dict:
    return dict((run.config or {}).get("progress") or {})


def update_progress(run: ExtractionRun, *, event: dict | None = None, **changes) -> dict:
    config = dict(run.config or {})
    progress = dict(config.get("progress") or {})
    progress.update(changes)
    progress["last_update"] = now_iso()
    if event:
        entry = {**event, "at": now_iso()}
        progress["last_event"] = entry
        progress["events"] = [*(progress.get("events") or []), entry][-20:]
    config["progress"] = progress
    run.config = config
    return progress


def run_snapshot(session: Session, run: ExtractionRun) -> dict:
    progress = progress_data(run)
    total_pages = progress.get("total_pages") or session.scalar(
        select(func.count(Page.id)).where(Page.batch_id == run.batch_id, Page.kind == "census")
    ) or 0
    committed_pages = session.scalar(
        select(func.count(distinct(FieldCandidate.page_id))).where(FieldCandidate.run_id == run.id)
    ) or 0
    completed_pages = max(int(progress.get("completed_pages") or 0), committed_pages)
    review_items = session.scalar(
        select(func.count(FieldCandidate.id)).where(FieldCandidate.run_id == run.id)
    ) or 0
    review_rows = session.scalar(select(func.count()).select_from(
        select(FieldCandidate.page_id, FieldCandidate.line_number)
        .where(FieldCandidate.run_id == run.id)
        .group_by(FieldCandidate.page_id, FieldCandidate.line_number)
        .subquery()
    )) or 0
    queue_position = None
    if run.status == "queued":
        queue_position = 1 + (session.scalar(
            select(func.count(ExtractionRun.id)).where(
                ExtractionRun.status == "queued",
                ExtractionRun.created_at < run.created_at,
            )
        ) or 0)
    percent = round((completed_pages / total_pages) * 100) if total_pages else 0
    if run.status == "completed":
        percent = 100
    failure = classify_failure(run.error)
    terminal = run.status in TERMINAL_STATUSES
    last_update = progress.get("last_update")
    step_elapsed_seconds = None
    if last_update and not terminal:
        try:
            updated_at = datetime.fromisoformat(last_update)
            step_elapsed_seconds = max(0, int((datetime.now(timezone.utc) - updated_at).total_seconds()))
        except (TypeError, ValueError):
            pass
    elapsed_seconds = None
    if run.started_at:
        end = run.finished_at or datetime.now(timezone.utc).replace(tzinfo=None)
        elapsed_seconds = max(0, int((end - run.started_at).total_seconds()))
    return {
        "run_id": run.id,
        "batch_id": run.batch_id,
        "status": run.status,
        "phase": progress.get("phase", run.status),
        "message": failure["message"] if run.status == "failed" and failure else (progress.get("message") or _default_message(run.status, queue_position)),
        "total_pages": total_pages,
        "completed_pages": completed_pages,
        "percent": percent,
        "current_page": progress.get("current_page"),
        "last_saved_page": progress.get("last_saved_page"),
        "last_saved_at": progress.get("last_saved_at"),
        "uncertain_billing": bool(progress.get("uncertain_billing")),
        "current_filename": progress.get("current_filename"),
        "current_pass": progress.get("current_pass"),
        "api_attempt": progress.get("api_attempt"),
        "max_api_attempts": progress.get("max_api_attempts"),
        "retry_count": int(progress.get("retry_count") or 0),
        "job_attempt": int(progress.get("job_attempt") or 0),
        "queue_position": queue_position,
        "review_items": review_items,
        "review_rows": review_rows,
        "last_update": last_update,
        "server_time": now_iso(),
        "step_elapsed_seconds": step_elapsed_seconds,
        "elapsed_seconds": elapsed_seconds,
        "possibly_stalled": run.status == "running" and (step_elapsed_seconds or 0) > 600,
        "events": progress.get("events") or [],
        "error": run.error,
        "failure_kind": failure["kind"] if failure else None,
        "action_required": failure["action_required"] if failure else None,
        "can_resume": run.status == "failed",
        "terminal": terminal,
    }


def classify_failure(error: str | None) -> dict | None:
    if not error:
        return None
    lowered = error.casefold()
    if lowered.startswith("uncertain provider charge"):
        return {"kind": "uncertain_billing", "message": "No saved response confirms whether this page was billed.",
                "action_required": "Check provider history for this page before resuming. Retrying can incur another charge."}
    if lowered.startswith("invalid checkpoint"):
        return {"kind": "checkpoint", "message": "The saved page could not be verified.",
                "action_required": "Have an administrator inspect the saved response and provider history before retrying. "
                                   "A damaged or mismatched file blocks automatic retries."}
    if lowered.startswith("the batch manifest changed"):
        return {"kind": "manifest", "message": "The scan list or numbering changed.",
                "action_required": "Check the current page order and start a new run."}
    if 'no census records returned' in lowered or 'no rows returned' in lowered:
        return {"kind": "empty_page", "message": "No rows were found on this scan.",
                "action_required": "Open the current file in the page manifest. If it is a title or blank page, "
                                   "mark it Cover, check the remaining numbers and save before resuming. "
                                   "For a populated page, check scan quality or try a different model."}
    if 'transcription pearl' in lowered:
        return {'kind': 'pearl_output', 'message': 'Transcription Pearl could not produce a usable page.',
                'action_required': ('The Pearl pass or its structuring step returned unusable output (see Failure '
                                    'details). Resume to retry the page, or start a default-pipeline run. '
                                    'Completed pages are preserved.')}
    if 'portkey' in lowered:
        kind = ('billing' if 'http 402' in lowered else 'credentials' if any(x in lowered for x in ('http 401','http 403','api_key','not configured'))
                else 'rate_limit' if '429' in lowered else 'network' if 'network' in lowered or 'timeout' in lowered else 'provider_error')
        return {'kind':kind,'message':'Portkey extraction paused.',
                'action_required':('Check the Portkey API key and catalog permissions, restart the worker and resume.' if kind=='credentials' else
                                   'Check the Portkey workspace billing or quota, then resume.' if kind in ('billing','rate_limit') else
                                   'Check the Portkey failure details and connection, then resume. Completed pages are preserved.')}
    if "prepayment credits are depleted" in lowered:
        return {
            "kind": "billing",
            "message": "Extraction paused because the Gemini project has no prepaid credits remaining.",
            "action_required": "Add prepaid credits in Google AI Studio, then use Resume remaining pages. Completed pages are preserved.",
        }
    if "api key not valid" in lowered or "permission_denied" in lowered or "permission denied" in lowered:
        return {
            "kind": "credentials",
            "message": "Extraction paused because Gemini rejected the API credentials.",
            "action_required": "Replace or authorize the API key, restart the worker, then resume. Completed pages are preserved.",
        }
    if "429" in lowered or "resource_exhausted" in lowered:
        return {
            "kind": "rate_limit",
            "message": "Extraction paused after Gemini rate limits exhausted the automatic retries.",
            "action_required": "Wait for the quota window to reset, then resume. Completed pages are preserved.",
        }
    if "json" in lowered or "unterminated string" in lowered or "expecting ',' delimiter" in lowered:
        return {
            "kind": "invalid_response",
            "message": "Extraction paused after Gemini repeatedly returned an incomplete structured response.",
            "action_required": "Resume to retry the unfinished page with the adaptive output budget. Completed pages are preserved.",
        }
    if "timeout" in lowered or "disconnected" in lowered or "connection" in lowered:
        return {
            "kind": "network",
            "message": "Extraction paused after repeated network failures.",
            "action_required": "Check connectivity, then resume. Completed pages are preserved.",
        }
    return {
        "kind": "provider_error",
        "message": "Extraction paused after all automatic recovery attempts failed.",
        "action_required": "Open Failure details, resolve the reported problem, then resume. Completed pages are preserved.",
    }


def _default_message(status: str, queue_position: int | None) -> str:
    if status == "queued":
        return f"Waiting for the worker (queue position {queue_position or 1})"
    if status == "running":
        return "Extraction is running"
    if status == "cancel_requested":
        return "Finishing the current API call, then stopping safely"
    if status == "completed":
        return "Extraction completed"
    if status == "failed":
        return "Extraction stopped after a recoverable failure"
    return status.replace("_", " ").capitalize()
