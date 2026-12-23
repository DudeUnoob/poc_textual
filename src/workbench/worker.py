from __future__ import annotations

import time
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import joinedload

from extract import DEFAULT_MODEL, extract_with_review_data
from provider_config import require_credentials

from . import checkpoint, storage
from .config import RUNS_DIR, ensure_directories
from .db import Artifact, ExtractionRun, FieldCandidate, Page, SessionLocal, begin_write, engine, write_tx
from .migrations import wait_for_head
from .progress import classify_failure, now_iso, progress_data, update_progress
from .schema import SCHEMAS, schema_for
from .services import persist_extraction, verified_scan
from .sheet import page_fields
from .worker_health import WorkerBusy, worker_owner


class RunCancelled(Exception):
    pass


def recover_interrupted_runs() -> int:
    with worker_owner():
        return _recover_interrupted_runs()


def _output(run_id, page_id):
    return RUNS_DIR / f"run_{run_id}" / f"page_{page_id}.json"


def _recover_interrupted_runs() -> int:
    """Called only under the process lock, before accepting new work."""
    with SessionLocal() as session, write_tx(session):
        runs = session.scalars(select(ExtractionRun).where(
            ExtractionRun.status.in_(("running", "cancel_requested")))).all()
        for run in runs:
            progress = progress_data(run)
            pending = progress.get("pending_page_id")
            output = _output(run.id, pending)
            interrupted = pending or progress.get("phase") in {"extracting", "retry_wait"}
            saved = (session.get(Artifact, ("run", run.id, output.name)) is not None if storage.CLOUD
                     else output.exists() or output.with_suffix(".tmp").exists())
            uncertain = bool(interrupted and not saved)
            if run.status == "cancel_requested":
                run.status, run.finished_at = "cancelled", datetime.utcnow()
                update_progress(run, phase="cancelled", message="Worker stopped after a cancellation request.",
                                uncertain_billing=uncertain)
                continue
            if uncertain:
                run.status, run.finished_at = "failed", datetime.utcnow()
                run.error = "Uncertain provider charge. The worker stopped before saving a response."
                update_progress(run, phase="failed", message=run.error, uncertain_billing=True,
                                event={"type": "worker_recovery", "message": run.error})
                continue
            run.status = "queued"
            update_progress(
                run,
                phase="queued",
                message="Worker restarted; safely resuming from the last committed page",
                event={"type": "worker_recovery", "message": "Interrupted run re-queued"},
            )
        return len(runs)


def process_next_run() -> bool:
    """Single-poll entry point with the same ownership guard as the daemon."""
    with worker_owner():
        return _process_next_run()


def _process_next_run() -> bool:
    # An idle worker should not contend with a large upload for the writer lock.
    with SessionLocal() as session:
        if not session.scalar(select(ExtractionRun.id).where(ExtractionRun.status == "queued").limit(1)):
            return False
    with SessionLocal() as session, write_tx(session):
        run = session.scalar(select(ExtractionRun).where(ExtractionRun.status == "queued").order_by(ExtractionRun.created_at))
        if run is None:
            return False
        run.status, run.started_at, run.finished_at = "running", datetime.utcnow(), None
        total_pages = session.scalar(select(func.count(Page.id)).where(
            Page.batch_id == run.batch_id, Page.kind == "census"
        )) or 0
        completed_pages = session.scalar(select(func.count(func.distinct(FieldCandidate.page_id))).where(
            FieldCandidate.run_id == run.id
        )) or 0
        prior = progress_data(run)
        update_progress(
            run,
            phase="starting",
            message="Worker claimed this run and is preparing the next page",
            total_pages=total_pages,
            completed_pages=completed_pages,
            job_attempt=int(prior.get("job_attempt") or 0) + 1,
            current_page=None,
            current_filename=None,
            event={"type": "run_started", "message": "Worker started processing"},
        )
        run_id, batch_id, model = run.id, run.batch_id, run.model
    try:
        with SessionLocal() as session:
            run = session.get(ExtractionRun, run_id)
            all_pages = session.scalars(select(Page).where(Page.batch_id == batch_id)
                                        .options(joinedload(Page.batch)).order_by(Page.page_number)).all()
            manifest = (run.config or {}).get("manifest")
            if manifest is not None and manifest != {
                str(p.id): {"sha256": p.sha256, "number": p.page_number, "kind": p.kind} for p in all_pages
            }:
                raise ValueError("The batch manifest changed after this run was queued. Start a new run.")
            pages = [p for p in all_pages if p.kind == "census"]
            if not pages:
                raise ValueError("No pages to read remain for this run.")
            completed_pages = session.scalar(select(func.count(func.distinct(FieldCandidate.page_id))).where(
                FieldCandidate.run_id == run.id
            )) or 0
            session.commit()
            for page in pages:
                begin_write(session)
                session.refresh(run)
                if run.status == "cancel_requested":
                    raise RunCancelled()
                data = verified_scan(page)
                # A resumed run preserves candidates already committed before a
                # transient API failure, rather than duplicating field tasks.
                if session.scalar(select(func.count(FieldCandidate.id)).where(
                    FieldCandidate.run_id == run.id, FieldCandidate.page_id == page.id
                )):
                    session.commit()
                    continue

                update_progress(
                    run,
                    phase="preparing_page",
                    message=f"Preparing page {page.page_number} of {len(pages)}",
                    current_page=page.page_number,
                    current_filename=page.original_filename,
                    current_pass="preprocessing",
                    api_attempt=None,
                    max_api_attempts=None,
                    event={"type": "page_started", "page": page.page_number,
                           "message": f"Started {page.original_filename}"},
                )
                session.commit()

                def on_extraction_event(event: dict) -> None:
                    begin_write(session)
                    session.refresh(run)
                    if run.status == "cancel_requested":
                        raise RunCancelled("Fast extraction requested")
                    current = progress_data(run)
                    retry_count = int(current.get("retry_count") or 0)
                    if event.get("type") == "api_error" and event.get("retry_in_seconds") is not None:
                        retry_count += 1
                    update_progress(
                        run,
                        phase="retry_wait" if event.get("retry_in_seconds") else "extracting",
                        message=event.get("message", "Extracting page"),
                        current_pass=event.get("source"),
                        api_attempt=event.get("attempt"),
                        max_api_attempts=event.get("max_attempts"),
                        retry_count=retry_count,
                        event=event,
                    )
                    session.commit()

                schema = (run.config or {}).get("page_schemas", {}).get(str(page.id))
                if schema and schema["sha256"] != page.sha256:
                    raise ValueError("Layout belongs to a different scan.")
                path = None if storage.CLOUD else _output(run_id, page.id)
                payload = checkpoint.load(path, run, page, schema)
                session.commit()
                recovered = payload is not None
                if not recovered:
                    if progress_data(run).get("pending_page_id") == page.id and not progress_data(run).get("uncertain_billing"):
                        raise RuntimeError("Uncertain provider charge. The expected checkpoint is missing.")
                    require_credentials(model)
                    if path is not None:
                        path.parent.mkdir(parents=True, exist_ok=True)
                    begin_write(session)
                    session.refresh(run)
                    if run.status == "cancel_requested":
                        raise RunCancelled()
                    # Durable intent before any billable request. A crash without a
                    # response pauses the run for an explicit decision to retry.
                    update_progress(run, pending_page_id=page.id, uncertain_billing=False)
                    session.commit()
                    config = run.config or {}
                    # The columns this run was queued with, even if the form's or the batch's changed since.
                    asked, known = page_fields(run, page), SCHEMAS.get(page.batch.census_year)
                    with storage.scan_path(page, data) as image:
                        records, diagnostics, candidates = extract_with_review_data(
                            image, page.batch.census_year, model=model,
                            event_callback=on_extraction_event,
                            use_crops=bool((run.config or {}).get("use_crops", True)),
                            expected_lines=schema_for(page.batch).expected_lines,
                            strategy=(run.config or {}).get("strategy", "adaptive_full_page"),
                            n_blocks=int((run.config or {}).get("n_blocks", 3)),
                            parallelism=int((run.config or {}).get("parallelism", 3)),
                            **({"mapped_fields": asked} if schema or not known or asked != known.fields else {}),
                            **({"record": config["record"]} if config.get("record") else {}),
                        )
                    if schema:
                        diagnostics["page_schema"] = schema
                    payload = checkpoint.save(path, {
                        **checkpoint.identity(run, page), "records": records,
                        "diagnostics": diagnostics, "field_candidates": candidates,
                    }, run, page, schema)
                begin_write(session)
                verified_scan(page)
                session.refresh(run)
                persist_extraction(session, run, page, payload)
                completed_pages += 1
                update_progress(
                    run,
                    phase="page_completed",
                    message=f"Completed page {page.page_number} of {len(pages)}",
                    completed_pages=completed_pages,
                    current_pass=None,
                    api_attempt=None,
                    max_api_attempts=None,
                    last_saved_page=page.page_number, last_saved_at=now_iso(),
                    pending_page_id=None, uncertain_billing=False,
                    event={"type": "page_recovered" if recovered else "page_completed",
                           "page": page.page_number,
                           "message": f"Committed {len(payload['field_candidates'])} review fields"},
                )
                session.commit()
            with write_tx(session):
                session.refresh(run)
                if run.status == "cancel_requested":
                    raise RunCancelled()
                run.status, run.finished_at = "completed", datetime.utcnow()
                update_progress(
                    run,
                    phase="completed",
                    message=f"Completed all {len(pages)} pages",
                    completed_pages=len(pages),
                    current_page=None,
                    current_filename=None,
                    current_pass=None,
                    api_attempt=None,
                    max_api_attempts=None,
                    event={"type": "run_completed", "message": "Extraction run completed"},
                )
    except RunCancelled:
        with SessionLocal() as session, write_tx(session):
            run = session.get(ExtractionRun, run_id)
            run.status, run.error, run.finished_at = "cancelled", None, datetime.utcnow()
            update_progress(
                run, phase="cancelled",
                message="Stopped safely; completed pages are preserved",
                event={"type": "run_cancelled", "message": "Old extraction stopped safely"},
            )
        return True
    except Exception as exc:
        with SessionLocal() as session, write_tx(session):
            run = session.get(ExtractionRun, run_id)
            run.status, run.error, run.finished_at = "failed", str(exc) or type(exc).__name__, datetime.utcnow()
            failure = classify_failure(run.error)
            uncertain = bool(progress_data(run).get("pending_page_id")) and (
                isinstance(exc, (OSError, checkpoint.CheckpointError))
                or failure["kind"] in ("network", "checkpoint", "uncertain_billing"))
            update_progress(
                run,
                phase="failed",
                message=failure["message"], pending_page_id=None, uncertain_billing=uncertain,
                event={"type": "run_failed", "error": str(exc)[:500],
                       "message": "Run paused; completed pages are preserved"},
            )
        return True
    return True


def main() -> None:
    ensure_directories()
    wait_for_head(engine, timeout=30 if storage.CLOUD else None)
    storage.check()
    try:
        with worker_owner():
            recovered = _recover_interrupted_runs()
            print(f"Review worker started (checked {recovered} interrupted runs)")
            while True:
                if not _process_next_run():
                    time.sleep(2)
    except WorkerBusy as exc:
        raise SystemExit(str(exc)) from None


if __name__ == "__main__":
    main()
